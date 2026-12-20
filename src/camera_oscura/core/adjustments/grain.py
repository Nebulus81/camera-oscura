"""Effetti: la grana. La sezione "Effects" contiene SOLO questa:
nessun look creativo.

Tre cursori come in Lightroom (verificati in Lightroom: interi 0..100, partenza
0 / 25 / 50): Quantità (crs:GrainAmount), Dimensione (crs:GrainSize), Ruvidezza
(crs:GrainFrequency). Nel DNG restano metadati e la grana la disegna Lightroom con la sua
regola, molto probabilmente in pixel; qui la nostra, per anteprima, JPEG e TIFF. La resa può
differire.

Come funziona, scritta da zero:
- Un "campo" di rumore in bianco e nero, uguale per i tre canali (la grana non cambia i
  colori), moltiplica il positivo LINEARE prima del profilo di resa: è uniforme in stop e la
  curva del profilo la attenua da sola in ombre e luci, come sulla pellicola.
- La grandezza dei granelli è una frazione del lato lungo dell'immagine (in proporzione alla
  foto): anteprima ed export rimpiccioliti alla stessa misura si somigliano. Se i granelli
  sono più piccoli di un pixel (anteprime piccole), un pixel è la media di più granelli: il
  rumore si genera direttamente per pixel, più debole nella stessa proporzione (la media di
  k x k numeri a caso ha lo scarto diviso per k). Nella bozza a 512 px la grana quasi sparisce.
- Ruvidezza: si mescola uno strato di granelli due volte più grandi (fino a metà); a 0
  granelli regolari.
- Seme fisso, uguale per ogni fotogramma (come Lightroom quando GrainSeed non c'è): la grana
  non cambia muovendo gli altri cursori, né tra un ricalcolo e l'altro.
- La media della luminosità non cambia (correzione del valore atteso dell'esponenziale).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from functools import lru_cache

import cv2
import numpy as np

from camera_oscura.core import native
from camera_oscura.core.adjustments.registry import (
    PANEL_EFFECTS,
    STAGE_DEVELOPMENT,
    XMP_INTEGER,
    Module,
    Parameter,
    Region,
)

GRAIN_SEED = 1000  # fisso: stesso disegno della grana in ogni fotogramma e a ogni calcolo
# Valori della resa della grana:
MAX_STOPS = 0.5  # scarto della grana in stop, a Quantità 100, alla scala del granello
CELLS_AT_DEFAULT = 1800  # granelli lungo il lato lungo a Dimensione 25 (circa 2 px a 3700 px)
COARSE_RATIO = 2  # i granelli dello strato "ruvido" sono 2 volte più grandi
COARSE_MAX = 0.5  # peso dello strato ruvido a Ruvidezza 100 (con 1 e 3 volte: chiazze, non grana)


def cells_on_long_side(size: float) -> float:
    """Quanti granelli stanno sul lato lungo: Dimensione 0 -> 3600, 25 -> 1800, 50 -> 900,
    100 -> 225 (ogni 25 punti il doppio della grandezza)."""
    return CELLS_AT_DEFAULT * 2.0 ** (1.0 - size / 25.0)


def _layer(height: int, width: int, cells: float, seed: int) -> np.ndarray:
    """Uno strato di rumore con scarto 1 alla scala del granello (meno se il granello è più
    piccolo di un pixel)."""
    long_side = max(height, width)
    rng = np.random.default_rng(seed)
    if cells >= long_side:
        return rng.standard_normal((height, width), dtype=np.float32) * np.float32(long_side / cells)
    grid_h = max(2, round(height * cells / long_side))
    grid_w = max(2, round(width * cells / long_side))
    grid = rng.standard_normal((grid_h, grid_w), dtype=np.float32)
    layer = cv2.resize(grid, (width, height), interpolation=cv2.INTER_CUBIC)
    return native.run("grain_normalize", normalize_layer, layer)


def normalize_layer(layer: np.ndarray) -> np.ndarray:
    """Lo strato (contiguo) diviso per il suo scarto. Gemella di `grain_normalize` in Rust."""
    std = float(layer.std(dtype=np.float64))
    return layer / np.float32(std) if std > 0 else layer


def combine_field(fine: np.ndarray, coarse: np.ndarray | None, fine_weight: float, coarse_weight: float,
                  norm: float) -> tuple[np.ndarray, float]:
    """I due strati (contigui) mescolati e la varianza del campo. Gemella di `grain_combine`."""
    field = np.float32(fine_weight) * fine
    if coarse is not None:
        field += np.float32(coarse_weight) * coarse
    field /= np.float32(norm)
    return field, float(np.mean(np.square(field, dtype=np.float64)))


# maxsize 2: l'anteprima e un export a piena misura (circa 36 MB) senza ricalcolare a ogni
# movimento di Quantità o a ogni striscia dell'anteprima.
@lru_cache(maxsize=2)
def grain_field(height: int, width: int, size: float, roughness: float) -> tuple[np.ndarray, float]:
    """Il campo della grana per un'immagine intera (sola lettura) e la sua varianza."""
    r = roughness / 100.0
    fine_weight, coarse_weight = 1.0 - COARSE_MAX * r, COARSE_MAX * r
    cells = cells_on_long_side(size)
    fine = _layer(height, width, cells, GRAIN_SEED)
    coarse = _layer(height, width, cells / COARSE_RATIO, GRAIN_SEED + 1) if coarse_weight > 0 else None
    field, variance = native.run("grain_combine", combine_field, fine, coarse, fine_weight, coarse_weight,
                                 math.hypot(fine_weight, coarse_weight))
    field.setflags(write=False)
    return field, variance


def apply_grain(image: np.ndarray, values: Mapping[str, float], region: Region | None = None) -> np.ndarray:
    """Moltiplica il positivo lineare per la grana. `region`: l'immagine è la striscia
    (prima riga, righe totali) di una più grande: si usa la parte giusta del campo intero."""
    amount = values["grain_amount"]
    if amount == 0:  # Quantità 0 = nessuna grana, anche con Dimensione e Ruvidezza mosse
        return image
    rows = image.shape[0]
    first, total = region if region is not None else (0, rows)
    if first < 0 or first + rows > total:
        raise ValueError(f"Striscia fuori dall'immagine: righe {first}+{rows} di {total}")
    field, variance = grain_field(total, image.shape[1], values["grain_size"], values["grain_roughness"])
    sigma = MAX_STOPS * amount / 100.0 * math.log(2.0)  # in unità naturali
    rows_field = field[first:first + rows]
    offset = sigma * sigma * variance / 2
    if native.rgb_float32(image):
        return native.run("grain_pixels", grain_pixels, image, rows_field, sigma, offset)
    return grain_pixels(image, rows_field, sigma, offset)


def grain_pixels(image: np.ndarray, field: np.ndarray, sigma: float, offset: float) -> np.ndarray:
    """`image` (sul posto) per `exp(sigma · field − offset)`, in float32; `field` ha le righe e le
    colonne dell'immagine. Gemella di `grain_pixels` in Rust."""
    gain = np.exp(np.float32(sigma) * field - np.float32(offset))
    image *= gain[..., None]
    return image


MODULE = Module(
    id="grain",
    label="Grain",
    panel=PANEL_EFFECTS,
    stage=STAGE_DEVELOPMENT,
    order=60,  # dopo il pannello Base, prima del profilo di resa (che applica core/render.py)
    parameters=(
        Parameter(id="grain_amount", label="Amount", minimum=0, maximum=100, default=0,
                  xmp="crs:GrainAmount", xmp_format=XMP_INTEGER,
                  help="How much film grain to add. 0 = none. In the DNG Lightroom draws its own "
                       "grain from this number, so it can look slightly different."),
        Parameter(id="grain_size", label="Size", minimum=0, maximum=100, default=25,
                  xmp="crs:GrainSize", xmp_format=XMP_INTEGER,
                  help="How big the grains are, in proportion to the photo. "
                       "No effect while Amount is 0."),
        Parameter(id="grain_roughness", label="Roughness", minimum=0, maximum=100, default=50,
                  xmp="crs:GrainFrequency", xmp_format=XMP_INTEGER,
                  help="Left: even, regular grain. Right: uneven, clumpy grain. "
                       "No effect while Amount is 0."),
    ),
    apply=apply_grain,
    uses_region=True,
)
