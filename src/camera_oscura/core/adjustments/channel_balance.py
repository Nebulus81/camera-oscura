"""Bilanciamento canali: corregge una dominante nei toni medi.

Perché serve
------------
Dopo l'inversione, nero e bianco sono già neutri: i punti di nero e di bianco
sono stati allineati canale per canale (core/inversion.py). Ma i tre strati
colorati della pellicola non hanno esattamente lo stesso contrasto, quindi a
volte resta una dominante solo nei TONI MEDI (es. grigi un po' verdi, mentre
ombre e luci sono giuste). La temperatura e la tinta non bastano: spostano
tutto, anche il bianco e il nero.

Come funziona
-------------
Ogni canale riceve una piccola curva "a potenza" (come la gamma):
    uscita = ingresso ^ g
che lascia fermi il nero (0) e il bianco (1) e alza o abbassa solo i toni in
mezzo. Cursore a destra = più di quel colore nei toni medi.
Le luci oltre il bianco (sopra 1) restano sopra 1: niente viene tagliato.
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from camera_oscura.core import native
from camera_oscura.core.adjustments.registry import (
    PANEL_CHANNEL_BALANCE,
    STAGE_CONVERSION,
    Module,
    Parameter,
)

# Con il cursore a ±100 l'esponente va da 0,84 a 1,19: il grigio medio si
# sposta di circa mezzo stop in quel canale. Abbastanza per correggere una
# dominante, non per stravolgere (con ±1 stop, provato sul file di prova,
# l'immagine diventava tutta verde o magenta).
MAX_GAMMA_STOPS = 0.25

_CHANNELS = (("red", "Red", 0), ("green", "Green", 1), ("blue", "Blue", 2))


def channel_gamma(slider: float) -> float:
    """Dal valore del cursore (-100..100) all'esponente della curva.
    Cursore positivo = esponente minore di 1 = toni medi più chiari."""
    return float(2.0 ** (-MAX_GAMMA_STOPS * slider / 100.0))


def apply_channel_balance(image: np.ndarray, values: Mapping[str, float]) -> np.ndarray:
    # L'esponente di ogni canale in float32 (None = cursore a zero: il canale non si tocca)
    gammas = [None if values[f"balance_{key}"] == 0 else float(np.float32(channel_gamma(values[f"balance_{key}"])))
              for key, _, _ in _CHANNELS]
    if native.rgb_float32(image):
        return native.run("channel_balance_pixels", channel_balance_pixels, np.ascontiguousarray(image), gammas)
    return channel_balance_pixels(image, gammas)


def channel_balance_pixels(image: np.ndarray, gammas: list[float | None]) -> np.ndarray:
    """Gemella Python di `channel_balance_pixels` in rust/src/convert.rs: la curva a
    potenza di ogni canale con il suo esponente (None = canale invariato). Lavora sul posto
    (registry.apply passa già una copia) e restituisce l'immagine."""
    for index, gamma in enumerate(gammas):
        if gamma is None:
            continue
        channel = image[..., index]
        # I valori negativi (rumore sotto il nero) mantengono il segno.
        np.copyto(channel, np.sign(channel) * np.power(np.abs(channel), np.float32(gamma)))
    return image


MODULE = Module(
    id="channel_balance",
    label="Channel balance",
    panel=PANEL_CHANNEL_BALANCE,
    # Parte della conversione: sempre nei pixel, anche nel DNG.
    # Lightroom non ha un cursore equivalente.
    stage=STAGE_CONVERSION,
    order=10,  # per primo: corregge la conversione, prima delle scelte creative
    # Titoli con il solo colore principale: il complementare è scritto all'estremo della barra ("More
    # cyan") e la direzione nella spiegazione. Testi fissi, per la traduzione
    parameters=tuple(
        Parameter(
            id=f"balance_{key}",
            label=label,
            minimum=-100,
            maximum=100,
            help=help_text,
        )
        for (key, _, _), label, help_text in zip(_CHANNELS, (
            "Red", "Green", "Blue"), (
            "Towards + more red, towards − more cyan, in the midtones only: black and white stay "
            "neutral. Use it to fix a colour cast left in the greys after the conversion.",
            "Towards + more green, towards − more magenta, in the midtones only: black and white stay "
            "neutral. Use it to fix a colour cast left in the greys after the conversion.",
            "Towards + more blue, towards − more yellow, in the midtones only: black and white stay "
            "neutral. Use it to fix a colour cast left in the greys after the conversion."))),
    apply=apply_channel_balance,
)
