"""Lettura dei file RAW come dati lineari.

"Lineare" significa che il numero di ogni pixel è proporzionale alla luce
arrivata sul sensore: il doppio della luce = il doppio del valore.
È il punto di partenza giusto per invertire un negativo, perché qui non c'è
ancora nessuna "interpretazione" (niente curve, niente bilanciamento del bianco,
niente conversione di colore).

Cosa fa LibRaw (tramite rawpy) per noi:
- toglie il livello del nero del sensore;
- ricostruisce i tre colori per ogni pixel (demosaicizzazione: Bayer o X-Trans);
- porta i valori nella scala 0..1, dove 1 = il sensore è saturo.

Cosa NON gli facciamo fare:
- bilanciamento del bianco (moltiplicatori tutti a 1);
- curva gamma o luminosità automatica;
- conversione nello spazio colore sRGB: restiamo nei colori "nativi" della
  fotocamera, dove la divisione per la maschera arancione ha più senso.
  La matrice per passare ad altri spazi colore la conserviamo in RawInfo.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rawpy

from camera_oscura.core import native

# Il valore massimo dei dati a 16 bit restituiti da LibRaw.
_MAX_16BIT = 65535.0


@dataclass(frozen=True)
class RawInfo:
    """Dati tecnici del file RAW, utili ai passi successivi della conversione."""

    width: int
    height: int
    sensor: str  # "bayer", "xtrans" oppure "other"
    black_level: tuple[int, ...]  # livello del nero per canale (valori grezzi)
    white_level: int  # valore grezzo in cui il sensore satura
    # Bilanciamento del bianco scelto dalla fotocamera allo scatto,
    # come moltiplicatori R, G, B con G = 1.
    as_shot_wb: tuple[float, float, float]
    # Matrice 3x3 da XYZ (luce D65) ai colori della fotocamera.
    # È la stessa informazione del tag "ColorMatrix" di un DNG.
    xyz_to_camera: np.ndarray


@dataclass
class LinearImage:
    """Un'immagine lineare nei colori nativi della fotocamera."""

    # Matrice altezza x larghezza x 3 (R, G, B) in float32.
    # 0 = nero, 1 = sensore saturo. Nessuna curva applicata.
    pixels: np.ndarray
    info: RawInfo


def read_info(path: str | Path) -> RawInfo:
    """Legge solo i dati tecnici, senza sviluppare l'immagine (veloce)."""
    with rawpy.imread(str(path)) as raw:
        return _info_from_raw(raw)


def scan_size(path: str | Path) -> tuple[int, int] | None:
    """Larghezza e altezza dell'immagine che darà `load_linear`, senza leggere i pixel (pochi
    millesimi di secondo). None = file mancante o che non si apre."""
    try:
        with rawpy.imread(str(path)) as raw:
            sizes = raw.sizes
    except (OSError, rawpy.LibRawError):
        return None
    # flip 5 e 6: LibRaw gira l'immagine di un quarto di giro durante lo sviluppo
    return (sizes.height, sizes.width) if sizes.flip in (5, 6) else (sizes.width, sizes.height)


def load_linear(path: str | Path, half_size: bool = False) -> LinearImage:
    """Apre un file RAW e restituisce l'immagine lineare.

    half_size=True dimezza larghezza e altezza: molto più veloce,
    utile per anteprime e test. Per l'export finale si usa False.
    """
    with rawpy.imread(str(path)) as raw:
        info = _info_from_raw(raw)
        rgb16 = raw.postprocess(
            # Niente curva: gamma 1 = dati lineari.
            gamma=(1, 1),
            # Niente luminosità automatica: vogliamo i valori veri del sensore.
            no_auto_bright=True,
            # Niente bilanciamento del bianco: tutti i moltiplicatori a 1.
            use_camera_wb=False,
            use_auto_wb=False,
            user_wb=[1.0, 1.0, 1.0, 1.0],
            # Restiamo nei colori nativi della fotocamera (nessuna matrice).
            output_color=rawpy.ColorSpace.raw,
            output_bps=16,
            half_size=half_size,
            # IMPORTANTE: LibRaw di solito "ritocca" il punto di saturazione
            # guardando i dati del singolo file. Lo disattiviamo, così ogni
            # fotogramma del rullino usa la stessa scala e resta confrontabile.
            adjust_maximum_thr=0.0,
        )
    if rgb16.dtype == np.uint16 and rgb16.ndim == 3 and rgb16.flags.c_contiguous:
        pixels = native.run("unit_float", _unit_float, rgb16)
    else:
        pixels = _unit_float(rgb16)
    return LinearImage(pixels=pixels, info=info)


def _unit_float(rgb16: np.ndarray) -> np.ndarray:
    """Dati a 16 bit -> float32 0..1 (gemella di `unit_float`, rust/src/measure.rs)."""
    pixels = rgb16.astype(np.float32)
    pixels /= np.float32(_MAX_16BIT)  # sul posto: una copia in meno a piena risoluzione
    return pixels


def embedded_preview(path: str | Path) -> bytes | None:
    """L'anteprima JPEG che la fotocamera mette dentro il RAW (per riconoscere il
    file scelto come campo piatto o base). None se non c'è o il file non si legge."""
    try:
        with rawpy.imread(str(path)) as raw:
            thumb = raw.extract_thumb()
    except (rawpy.LibRawError, OSError, ValueError):
        return None
    return bytes(thumb.data) if thumb.format == rawpy.ThumbFormat.JPEG else None


def _info_from_raw(raw: rawpy.RawPy) -> RawInfo:
    """Raccoglie i dati tecnici da un file RAW già aperto."""
    sizes = raw.sizes

    # Lo schema dei filtri colorati: 2x2 per Bayer, 6x6 per X-Trans (Fujifilm).
    pattern = raw.raw_pattern
    if pattern is None:
        sensor = "other"
    elif pattern.shape == (6, 6):
        sensor = "xtrans"
    elif pattern.shape == (2, 2):
        sensor = "bayer"
    else:
        sensor = "other"

    # Bilanciamento della fotocamera: LibRaw dà 4 valori (R, G, B, G2);
    # li normalizziamo con il verde = 1.
    r, g, b, _ = raw.camera_whitebalance
    if g > 0:
        as_shot_wb = (r / g, 1.0, b / g)
    else:
        as_shot_wb = (1.0, 1.0, 1.0)

    return RawInfo(
        width=sizes.width,
        height=sizes.height,
        sensor=sensor,
        black_level=tuple(int(v) for v in raw.black_level_per_channel),
        white_level=int(raw.white_level),
        as_shot_wb=as_shot_wb,
        xyz_to_camera=np.array(raw.rgb_xyz_matrix[:3], dtype=np.float64),
    )
