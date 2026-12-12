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


def count_levels(values: np.ndarray, bins: int = DEFAULT_BINS) -> np.ndarray:
    """Come `np.histogram(values, bins=bins, range=(0, 1))[0]`, circa 4 volte più veloce.

    Con valori float32 e un numero di livelli potenza di 2 il conto è esatto: x × livelli non
    arrotonda (moltiplicare per una potenza di 2 cambia solo l'esponente) e i bordi dei livelli
    di np.histogram (i / livelli) sono gli stessi numeri; quindi il livello di x è la sua parte
    intera, con 1,0 nell'ultimo come in np.histogram. Fuori da 0..1 e NaN non contano. Negli
    altri casi si usa np.histogram."""
    if values.dtype != np.float32 or bins < 1 or bins & (bins - 1):
        return np.histogram(values, bins=bins, range=(0.0, 1.0))[0]
    inside = (values >= 0) & (values <= 1)
    if not inside.all():
        values = values[inside]
    index = (values * np.float32(bins)).astype(np.intp)
    index[index == bins] = bins - 1
    return np.bincount(index.ravel(), minlength=bins)


def compute_histogram(prophoto: np.ndarray, bins: int = DEFAULT_BINS) -> Histogram:
    """Istogramma di un'immagine ProPhoto RGB lineare (es. dopo le regolazioni)."""
    pixels = prophoto.shape[0] * prophoto.shape[1]
    step = max(1, int(np.ceil(np.sqrt(pixels / MAX_PIXELS))))
    small = np.ascontiguousarray(prophoto[::step, ::step], dtype=np.float32)
    linear = apply_matrix(small, PROPHOTO_TO_SRGB)  # sRGB lineare, prima dei limiti
    del small
    return histogram_of_srgb(linear, srgb_encode(linear), bins)


def histogram_of_srgb(linear: np.ndarray, encoded: np.ndarray, bins: int = DEFAULT_BINS) -> Histogram:
    """L'istogramma da un'immagine già portata in sRGB: `linear` lineare (prima dei limiti),
    `encoded` = srgb_encode(linear). Serve a chi ha già fatto questi conti per lo schermo
    (catalog.previews.screen_and_histogram): stesso risultato di compute_histogram."""
    top = channel_max(linear)
    highlights = float(np.mean(top > 1.0))
    shadows = float(np.mean(top < _BLACK_LEVEL))
    del top

    # Luminosità calcolata sui valori lineari (è la luce vera), poi codificata.
    luminance = linear @ SRGB_TO_XYZ_D65[1].astype(np.float32)
    encoded_luminance = srgb_encode(luminance)

    return Histogram(
        red=count_levels(encoded[..., 0], bins),
        green=count_levels(encoded[..., 1], bins),
        blue=count_levels(encoded[..., 2], bins),
        luminance=count_levels(encoded_luminance, bins),
        highlights_clipped=highlights,
        shadows_clipped=shadows,
    )
