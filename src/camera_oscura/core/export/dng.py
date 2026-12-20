"""Scrittura di DNG lineari ("Linear DNG").

Un DNG è un file TIFF con alcune etichette (tag) in più, definite da Adobe.
Un DNG "lineare" contiene un'immagine già a colori pieni (non il mosaico del
sensore), ma ancora lineare: senza curve. Per questo Lightroom lo tratta come
un RAW, e temperatura, tinta, esposizione e recupero funzionano bene.

I tag che contano di più per i colori:
- ColorMatrix1: come passare da XYZ ai colori del file (sotto una certa luce);
- CalibrationIlluminant1: quale luce (D65, D50...) vale per quella matrice;
- AsShotNeutral: che valori ha un oggetto grigio nel file. Da qui Lightroom
  ricava la temperatura e la tinta "Come scattato".

Il profilo di resa (core/rendering_profiles.py) è incorporato nel file:
ProfileName (il nome nel menu Profilo di Lightroom), ProfileToneCurve (la curva dei
toni, campionata), ProfileEmbedPolicy, ProfileCopyright, DefaultBlackRender (nessuna
sottrazione automatica del nero: la curva è già tutta nel profilo).

Rotazione a 90° e Rifletti vanno nel tag Orientation (1–8, come nelle foto
delle fotocamere): i pixel restano nel verso della scansione, Lightroom li gira.

Regola del progetto: nel DNG non scriviamo MAI il modello di una fotocamera
digitale reale. La fotocamera per i profili (UniqueCameraModel) è sempre quella dell'app;
Make/Model, se ci sono, sono la fotocamera a PELLICOLA scritta dall'utente
(core/export/metadata.make_model).
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np
import tifffile

from camera_oscura.core import native
from camera_oscura.core.color import XYZ_D50_TO_PROPHOTO
from camera_oscura.core.export.metadata import RollMetadata, make_model
from camera_oscura.core.export.xmp import development_xmp
from camera_oscura.core.rendering_profiles import (
    DEFAULT_BLACK_RENDER_NONE,
    EMBED_POLICY_ALLOW_COPYING,
    RenderingProfile,
)

# Codici delle luci di riferimento secondo lo standard EXIF/DNG.
ILLUMINANT_D65 = 21
ILLUMINANT_D50 = 23

# Codici dei tag DNG (dalla specifica Adobe DNG 1.4).
_TAG_ORIENTATION = 274
_TAG_XMP = 700
_TAG_DNG_VERSION = 50706
_TAG_DNG_BACKWARD_VERSION = 50707
_TAG_UNIQUE_CAMERA_MODEL = 50708
_TAG_WHITE_LEVEL = 50717
_TAG_COLOR_MATRIX_1 = 50721
_TAG_AS_SHOT_NEUTRAL = 50728
_TAG_BASELINE_EXPOSURE = 50730
_TAG_CALIBRATION_ILLUMINANT_1 = 50778
_TAG_PROFILE_NAME = 50936
_TAG_PROFILE_TONE_CURVE = 50940
_TAG_PROFILE_EMBED_POLICY = 50941
_TAG_PROFILE_COPYRIGHT = 50942
_TAG_DEFAULT_BLACK_RENDER = 51110

# "Interpretazione fotometrica" che dice: immagine lineare a colori pieni.
_PHOTOMETRIC_LINEAR_RAW = 34892

APP_CAMERA_NAME = "Camera Oscura"

_ROWS_PER_STRIP = 32


@dataclass(frozen=True)
class DngColor:
    """Le informazioni di colore da scrivere nel DNG."""

    color_matrix: np.ndarray  # 3x3, da XYZ ai colori del file
    illuminant: int  # ILLUMINANT_D65 o ILLUMINANT_D50
    as_shot_neutral: tuple[float, float, float]  # valori di un grigio nel file
    baseline_exposure: float = 0.0  # correzione di esposizione di base, in stop


def write_rendered_dng(path: str | Path, rendered, compress: bool = False,
                       metadata: RollMetadata | None = None) -> None:
    """Scrive il DNG di `render(..., DEST_DNG)` (core/render.py `Rendered`): pixels ProPhoto
    lineari, esposizione di base, profilo di resa, sviluppo, ritaglio e metadati del rullino
    (None = nessuno) nell'XMP, rotazione e Rifletti nel tag Orientation."""
    profile = rendered.rendering_profile
    framing = rendered.framing
    color = DngColor(XYZ_D50_TO_PROPHOTO, ILLUMINANT_D50, (1.0, 1.0, 1.0),
                     baseline_exposure=rendered.baseline_exposure)
    xmp = development_xmp(rendered.xmp, profile.name if profile is not None else None, framing, metadata)
    make, model = make_model(metadata) if metadata is not None else (None, None)
    write_linear_dng(path, rendered.pixels, color, xmp=xmp, rendering_profile=profile,
                     orientation=framing.orientation if framing is not None else 1, compress=compress,
                     make=make, model=model)


def dng_data(pixels: np.ndarray) -> tuple[float, np.ndarray]:
    """Percentuale dei valori oltre 1 e 16 bit del DNG (valori limitati a 0..1)."""
    if pixels.dtype == np.float32 and pixels.ndim == 3 and pixels.flags.c_contiguous:
        # la gemella Rust copre il float32 contiguo (quello dell'app): il resto resta a numpy
        return native.run("dng_data", _dng_data, pixels)
    return _dng_data(pixels)


def _dng_data(pixels: np.ndarray) -> tuple[float, np.ndarray]:
    """Gemella Python di `dng_data` in rust/src/encode.rs (identica al byte in float32)."""
    return float((pixels > 1.0).mean() * 100), np.round(np.clip(pixels, 0.0, 1.0) * 65535).astype(np.uint16)


def write_linear_dng(
    path: str | Path,
    pixels: np.ndarray,
    color: DngColor,
    profile_name: str = APP_CAMERA_NAME,
    xmp: bytes | None = None,
    rendering_profile: RenderingProfile | None = None,
    orientation: int = 1,
    compress: bool = False,
    make: str | None = None,
    model: str | None = None,
) -> float:
    """Scrive un DNG lineare a 16 bit.

    pixels: immagine altezza x larghezza x 3 in float, con 0 = nero e
    1 = valore massimo. I valori oltre 1 non entrano nei 16 bit e vengono
    tagliati: la conversione deve evitarlo. La funzione restituisce la
    percentuale di valori tagliati, così chi la chiama può accorgersene.

    xmp: il pacchetto XMP con le impostazioni di sviluppo (core/export/xmp.py),
    scritto nel tag 700. None = nessun XMP: Lightroom parte dai suoi valori e
    da AsShotNeutral ("Come scattato").

    rendering_profile: il profilo di resa da incorporare (nome e curva dei toni); il suo
    nome sostituisce `profile_name`. None = solo il nome, senza curva (come prima del
    Lightroom usa allora la sua curva predefinita).

    orientation: il tag Orientation (1 = nessuna rotazione; `Framing.orientation`).

    compress: compressione senza perdita Deflate con predittore a differenza orizzontale
    (file circa a metà). Richiede DNG 1.4 per chi legge (DNGBackwardVersion).
    Spenta di partenza: Lightroom Classic 15.6 la apre
    identica, ma il rawpy installato (LibRaw 0.22) non legge il Deflate, quindi alcuni
    programmi basati su LibRaw potrebbero non aprire il file. Opzione all'export con avviso;
    da riprovare in v0.2.
    """
    if orientation not in range(1, 9):
        raise ValueError(f"Orientation va da 1 a 8: {orientation}")
    if pixels.ndim != 3 or pixels.shape[2] != 3:
        raise ValueError("Servono pixel nella forma altezza x larghezza x 3")

    clipped_percent, data = dng_data(pixels)

    tags = [
        (_TAG_ORIENTATION, "H", 1, orientation, True),  # 1 = nessuna rotazione
        (_TAG_DNG_VERSION, "B", 4, (1, 4, 0, 0), True),
        (_TAG_DNG_BACKWARD_VERSION, "B", 4, (1, 4, 0, 0) if compress else (1, 1, 0, 0), True),
        (_TAG_UNIQUE_CAMERA_MODEL, "s", 0, APP_CAMERA_NAME, True),
        (_TAG_WHITE_LEVEL, "I", 1, 65535, True),
        (_TAG_COLOR_MATRIX_1, "2i", 9, _srationals(color.color_matrix.flatten()), True),
        (_TAG_CALIBRATION_ILLUMINANT_1, "H", 1, color.illuminant, True),
        (_TAG_AS_SHOT_NEUTRAL, "2I", 3, _rationals(color.as_shot_neutral), True),
        (_TAG_BASELINE_EXPOSURE, "2i", 1, _srationals([color.baseline_exposure]), True),
    ]
    if rendering_profile is None:
        tags.append((_TAG_PROFILE_NAME, "s", 0, profile_name, True))
    else:
        curve = rendering_profile.curve_samples().astype(np.float32).flatten()
        tags += [
            (_TAG_PROFILE_NAME, "s", 0, rendering_profile.name, True),
            # Coppie (ingresso, uscita) lineari, dalla (0, 0) alla (1, 1), tipo FLOAT
            (_TAG_PROFILE_TONE_CURVE, "f", len(curve), tuple(curve.tolist()), True),
            (_TAG_PROFILE_EMBED_POLICY, "I", 1, EMBED_POLICY_ALLOW_COPYING, True),
            (_TAG_PROFILE_COPYRIGHT, "s", 0, rendering_profile.copyright, True),
            (_TAG_DEFAULT_BLACK_RENDER, "I", 1, DEFAULT_BLACK_RENDER_NONE, True),
        ]
    tags += camera_tags(make, model)
    if xmp is not None:
        # Il tag XMP è una sequenza di byte (tipo BYTE), come nei file di Adobe.
        tags.append((_TAG_XMP, "B", len(xmp), xmp, True))

    # tifffile non conosce il tipo "LinearRaw" e, se glielo chiediamo subito,
    # aggiunge un tag ExtraSamples sbagliato ("2 canali su 3 sono extra").
    # Quindi scriviamo un normale TIFF RGB e poi cambiamo solo l'etichetta
    # del tipo di immagine: i dati sono identici.
    tifffile.imwrite(
        path,
        data,
        photometric="rgb",
        planarconfig="contig",
        # Il kit DNG di Adobe (usato da Lightroom) riconosce l'immagine
        # principale solo se il tag NewSubFileType = 0 è scritto esplicitamente.
        subfiletype=0,
        # Immagine divisa in strisce da 32 righe invece di un unico blocco
        # enorme: è il modo in cui i DNG sono di solito organizzati.
        rowsperstrip=_ROWS_PER_STRIP,
        # Di partenza niente compressione: LibRaw non legge il Deflate
        compression="zlib" if compress else None,
        predictor=compress,
        software=APP_CAMERA_NAME,
        metadata=None,  # niente descrizione automatica di tifffile
        extratags=tags,
    )
    with tifffile.TiffFile(path, mode="r+b") as tif:
        tif.pages[0].tags["PhotometricInterpretation"].overwrite(_PHOTOMETRIC_LINEAR_RAW)
    return clipped_percent


def camera_tags(make: str | None, model: str | None) -> list[tuple]:
    """I tag Make (271) e Model (272) della fotocamera a pellicola, per tifffile; vuoti = nessuno."""
    return [(tag, "s", 0, text, True) for tag, text in ((271, make), (272, model)) if text]


def _srationals(values) -> tuple[int, ...]:
    """Numeri con virgola -> frazioni con segno (numeratore, denominatore)."""
    out: list[int] = []
    for v in values:
        f = Fraction(float(v)).limit_denominator(1_000_000)
        out += [f.numerator, f.denominator]
    return tuple(out)


def _rationals(values) -> tuple[int, ...]:
    """Numeri positivi con virgola -> frazioni (numeratore, denominatore)."""
    if any(v < 0 for v in values):
        raise ValueError("Qui servono solo valori positivi")
    return _srationals(values)
