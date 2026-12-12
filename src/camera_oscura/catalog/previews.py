"""Le anteprime ridotte in cache.

Un'anteprima è la CONVERSIONE di una scansione ridotta (`render.convert` verso l'anteprima):
lo sviluppo (cursori Base, profilo di resa nei pixel) si applica sopra a ogni movimento con
`render.develop(anteprima.pixels, settings, DEST_PREVIEW, anteprima.baseline_exposure)`.
Ridurre la scansione prima di convertire è ciò che la rende veloce; senza riduzione
(`long_side=None`) l'anteprima è a piena risoluzione (anteprime ottimizzate spente).

La chiave dipende da tutto ciò che cambia quei pixel, così un'anteprima vecchia non si
usa mai:
- la scansione originale: percorso assoluto, dimensione e data di modifica;
- le impostazioni della conversione (`settings_io.conversion_dict`: tutto tranne i
  cursori di sviluppo);
- la versione dell'app;
- `inputs`: le misure che vengono da fuori (livelli del rullino, base della sessione,
  campo piatto...), come dati JSON; chi le cambia passa i valori nuovi.
Per ogni originale resta in cartella una sola anteprima: la nuova cancella le altre.

I file stanno nella cartella della cache, accanto al catalogo, mai accanto agli originali.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import numpy as np

from camera_oscura.catalog.errors import ERR_MISSING_ORIGINAL, CatalogError
from camera_oscura.core.color import PROPHOTO_TO_SRGB, apply_matrix, srgb_encode
from camera_oscura.core.export.files import resize_long_side
from camera_oscura.core.histogram import MAX_PIXELS, Histogram, compute_histogram, histogram_of_srgb
from camera_oscura.version import APP_PACKAGE
from camera_oscura.core.render import DEST_PREVIEW, HighlightStats, Scan, Settings, convert, negative_view
from camera_oscura.core.settings_io import conversion_dict

# Lato lungo della scansione ridotta: il fotogramma ne occupa circa i due terzi (~1700 px)
PREVIEW_SCAN_LONG_SIDE = 2560


@dataclass(frozen=True)
class PreviewImage:
    pixels: np.ndarray  # positivo ProPhoto lineare della conversione (float32)
    baseline_exposure: float
    # Le luci del solo fotogramma (Converted.highlights): per il pannello
    # dell'istogramma. Dipendono dalla conversione, non dai cursori di sviluppo.
    highlights: HighlightStats | None = None


def make_preview(scan: Scan, settings: Settings, long_side: int | None = PREVIEW_SCAN_LONG_SIDE
                 ) -> PreviewImage:
    """Converte la scansione ridotta (fotogramma e campo piatto sono in coordinate
    relative: valgono uguali sulla copia ridotta)."""
    converted = convert(_reduced(scan, long_side), settings, DEST_PREVIEW)
    return PreviewImage(converted.pixels, converted.baseline_exposure, converted.highlights)


def _reduced(scan: Scan, long_side: int | None) -> Scan:
    return Scan(resize_long_side(scan.pixels, long_side), scan.xyz_to_camera, scan.detection,
                scan.base, flat=scan.flat, roll=scan.roll)


def make_negative(scan: Scan, settings: Settings, long_side: int | None = PREVIEW_SCAN_LONG_SIDE
                  ) -> np.ndarray:
    """Il negativo del confronto prima/dopo (render.negative_view) sulla stessa scansione
    ridotta dell'anteprima: stesse dimensioni del positivo di make_preview."""
    return negative_view(_reduced(scan, long_side), settings)


def display_srgb(prophoto: np.ndarray) -> np.ndarray:
    """ProPhoto lineare → sRGB 8 bit per lo schermo (come i JPEG, senza nitidezza)."""
    srgb = apply_matrix(np.ascontiguousarray(prophoto, dtype=np.float32), PROPHOTO_TO_SRGB)
    encoded = srgb_encode(srgb)
    del srgb
    return _to_bytes(encoded)


def _to_bytes(encoded: np.ndarray) -> np.ndarray:
    """sRGB codificato 0..1 → 8 bit (sul posto: `encoded` non si usa più dopo)."""
    np.clip(encoded, 0.0, 1.0, out=encoded)  # sul posto: stesse operazioni, meno copie
    encoded *= 255
    return np.round(encoded, out=encoded).astype(np.uint8)


def screen_and_histogram(prophoto: np.ndarray) -> tuple[np.ndarray, Histogram]:
    """`(display_srgb(prophoto), compute_histogram(prophoto))`, identici al byte.

    Quando l'istogramma usa tutti i pixel (fino a MAX_PIXELS: la bozza durante il
    trascinamento) i suoi conti sRGB sono gli stessi dello schermo: si fanno una volta sola.
    Sulle immagini più grandi l'istogramma prende un pixel ogni tanto e resta a parte."""
    if prophoto.shape[0] * prophoto.shape[1] > MAX_PIXELS:
        return display_srgb(prophoto), compute_histogram(prophoto)
    linear = apply_matrix(np.ascontiguousarray(prophoto, dtype=np.float32), PROPHOTO_TO_SRGB)
    encoded = srgb_encode(linear)
    histogram = histogram_of_srgb(linear, encoded)
    del linear
    return _to_bytes(encoded), histogram


def preview_key(original: str | Path, settings: Settings, app_version: str | None = None,
                inputs: Mapping | None = None) -> str:
    """La chiave dell'anteprima (vedi la spiegazione in cima al file)."""
    path = Path(original).absolute()
    try:
        stat = path.stat()
    except OSError as error:
        raise CatalogError(ERR_MISSING_ORIGINAL, str(path)) from error
    content = {
        "file": str(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
        "conversion": conversion_dict(settings),
        "app": app_version if app_version is not None else version(APP_PACKAGE),
        "inputs": inputs or {},
    }
    text = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class PreviewCache:
    """La cartella delle anteprime; si crea alla prima anteprima salvata."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder)

    def files(self) -> list[Path]:
        """Le anteprime salvate (solo i .npz e i .tmp di questa cartella: MAI le miniature e le
        misure nella sottocartella thumbnails, che servono ai rullini)."""
        if not self.folder.is_dir():
            return []
        return [p for p in self.folder.iterdir() if p.is_file() and p.suffix in (".npz", ".tmp")]

    def size(self) -> int:
        """Byte occupati dalle anteprime salvate."""
        total = 0
        for path in self.files():
            try:
                total += path.stat().st_size
            except OSError:
                pass
        return total

    def clear(self) -> int:
        """"Empty the cache": cancella le anteprime salvate, che si rifanno da sole
        aprendo i fotogrammi. Un file bloccato (antivirus) resta e si riprova la volta dopo.
        Restituisce quanti file sono stati cancellati."""
        removed = 0
        for path in self.files():
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
        return removed

    def preview(self, original: str | Path, settings: Settings, make: Callable[[], PreviewImage],
                inputs: Mapping | None = None) -> PreviewImage:
        """L'anteprima dalla cache se la chiave è la stessa, altrimenti `make()` (e la salva)."""
        key = preview_key(original, settings, inputs=inputs)
        prefix = hashlib.sha256(str(Path(original).absolute()).encode("utf-8")).hexdigest()[:16]
        path = self.folder / f"{prefix}_{key}.npz"
        cached = _read(path)
        if cached is not None:
            return cached
        made = make()
        # shortcut: float16 (metà spazio; errore relativo ~0,05%, di più solo vicino al nero
        # sotto 6e-5), basta per guardare; float32 se servisse misurare sull'anteprima
        image = PreviewImage(made.pixels.astype(np.float16).astype(np.float32), made.baseline_exposure,
                             made.highlights)
        self.folder.mkdir(parents=True, exist_ok=True)
        for old in self.folder.glob(f"{prefix}_*.npz"):
            old.unlink(missing_ok=True)
        temporary = path.with_suffix(".tmp")
        lights = image.highlights or HighlightStats(0.0, 0.0, 0)
        with temporary.open("wb") as f:  # prima un file temporaneo: mai un'anteprima a metà
            np.savez(f, pixels=image.pixels.astype(np.float16),
                     baseline_exposure=np.float64(image.baseline_exposure),
                     highlights=np.array([lights.recoverable_percent, lights.lost_percent,
                                          lights.headroom_stops], np.float64))
        temporary.replace(path)
        return image  # uguale a quella che si rileggerà dalla cache


def _read(path: Path) -> PreviewImage | None:
    """L'anteprima salvata, o None se manca, è rovinata o è di una versione vecchia (senza le
    luci): si rigenera."""
    if not path.is_file():
        return None
    try:
        with np.load(path, allow_pickle=False) as data:
            recoverable, lost, headroom = (float(v) for v in data["highlights"])
            return PreviewImage(data["pixels"].astype(np.float32), float(data["baseline_exposure"]),
                                HighlightStats(recoverable, lost, int(headroom)))
    except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
        return None
