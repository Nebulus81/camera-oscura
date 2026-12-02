"""Istogramma: quanti pixel ci sono per ogni livello di luminosità.

Cosa mostra
-----------
L'istogramma si calcola sull'immagine COME APPARE A SCHERMO (sRGB, con la
sua curva), non sui dati lineari: così corrisponde all'anteprima che
l'utente sta guardando. A sinistra le ombre, a destra le luci.

Ci sono quattro curve: rosso, verde, blu e luminosità (come la percepisce
l'occhio). In più due percentuali per gli avvisi di taglio, come i
triangolini di Lightroom:
- luci tagliate: pixel con almeno un canale oltre il bianco a schermo;
- ombre tagliate: pixel neri in tutti e tre i canali.
Nel DNG i valori oltre il bianco sono conservati (Lightroom può recuperarli):
l'avviso dice solo che A SCHERMO, o in un JPEG, quelle zone sarebbero bruciate.

Per la velocità basta circa un milione di pixel: sulle immagini grandi se ne
prende uno ogni tanto, la forma dell'istogramma non cambia.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from camera_oscura.core.color import PROPHOTO_TO_SRGB, SRGB_TO_XYZ_D65, apply_matrix, channel_max, srgb_encode

DEFAULT_BINS = 256
MAX_PIXELS = 1_000_000
# Un pixel conta come "nero" se tutti i canali sono sotto mezzo livello di 8 bit.
_BLACK_LEVEL = 0.5 / 255


@dataclass(frozen=True)
class Histogram:
    red: np.ndarray  # conteggi per livello (lunghezza = bins), da scuro a chiaro
    green: np.ndarray
    blue: np.ndarray
    luminance: np.ndarray
    highlights_clipped: float  # frazione 0..1 di pixel con luci tagliate a schermo
    shadows_clipped: float  # frazione 0..1 di pixel neri

    @property
    def bins(self) -> int:
        return len(self.red)


def compute_histogram(prophoto: np.ndarray, bins: int = DEFAULT_BINS) -> Histogram:
    """Istogramma di un'immagine ProPhoto RGB lineare (es. dopo le regolazioni)."""
    pixels = prophoto.shape[0] * prophoto.shape[1]
    step = max(1, int(np.ceil(np.sqrt(pixels / MAX_PIXELS))))
    small = np.ascontiguousarray(prophoto[::step, ::step], dtype=np.float32)
    linear = apply_matrix(small, PROPHOTO_TO_SRGB)  # sRGB lineare, prima dei limiti
    del small

    top = channel_max(linear)
    highlights = float(np.mean(top > 1.0))
    shadows = float(np.mean(top < _BLACK_LEVEL))
    del top

    # Luminosità calcolata sui valori lineari (è la luce vera), poi codificata.
    luminance = linear @ SRGB_TO_XYZ_D65[1].astype(np.float32)
    encoded = srgb_encode(linear)
    encoded_luminance = srgb_encode(luminance)

    def count(values: np.ndarray) -> np.ndarray:
        counts, _ = np.histogram(values, bins=bins, range=(0.0, 1.0))
        return counts

    return Histogram(
        red=count(encoded[..., 0]),
        green=count(encoded[..., 1]),
        blue=count(encoded[..., 2]),
        luminance=count(encoded_luminance),
        highlights_clipped=highlights,
        shadows_clipped=shadows,
    )
