"""Base della pellicola (maschera arancione): campionamento e divisione.

Cos'è la "base": la pellicola dove non è arrivata luce, per esempio la striscia
tra un fotogramma e l'altro. Nei negativi colore (C-41) è arancione, perché
contiene una "maschera" colorata che serve alla pellicola per correggere i
propri colori in stampa.

Perché dividere per la base: dopo la divisione la pellicola non esposta vale
esattamente (1, 1, 1) e tutto il resto è misurato rispetto a lei. In un colpo
solo togliamo tre cose:
- la maschera arancione;
- il colore della luce usata per scansionare (pannello LED, flash...);
- la "sensibilità" diversa dei canali della fotocamera.

Le zone si indicano con coordinate relative (da 0 a 1) e non in pixel: così
lo stesso rettangolo vale sia sull'anteprima ridotta sia sul file completo.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from camera_oscura.core import native

# Soglie per gli avvisi sul campione (valori ragionevoli, da affinare con l'uso).
MAX_VARIATION = 0.10  # oltre il 10% di variazione la zona non è uniforme
MIN_GREEN = 0.02  # base così scura: probabilmente non è pellicola (o scatto troppo scuro)
MAX_CLIPPED = 0.001  # oltre lo 0,1% di pixel saturi il colore della base è falsato
MIN_PIXELS = 100  # zona troppo piccola per una misura affidabile

# Codici degli avvisi: l'interfaccia li tradurrà in frasi (inglese/italiano).
WARN_NOT_UNIFORM = "not_uniform"
WARN_TOO_DARK = "too_dark"
WARN_CLIPPED = "clipped"
WARN_TOO_SMALL = "too_small"


@dataclass(frozen=True)
class Region:
    """Un rettangolo in coordinate relative: 0 = bordo sinistro/alto, 1 = destro/basso."""

    left: float
    top: float
    right: float
    bottom: float

    def __post_init__(self) -> None:
        if not (0.0 <= self.left < self.right <= 1.0 and 0.0 <= self.top < self.bottom <= 1.0):
            raise ValueError(f"Rettangolo non valido: {self}")

    def crop(self, pixels: np.ndarray) -> np.ndarray:
        """Ritaglia la zona dall'immagine (qualunque sia la sua risoluzione)."""
        h, w = pixels.shape[:2]
        y0, y1 = round(self.top * h), max(round(self.bottom * h), round(self.top * h) + 1)
        x0, x1 = round(self.left * w), max(round(self.right * w), round(self.left * w) + 1)
        return pixels[y0:y1, x0:x1]


@dataclass(frozen=True)
class FilmBase:
    """Il colore della base misurato in una zona, con qualche dato di qualità."""

    rgb: tuple[float, float, float]  # colore della base (lineare, R G B)
    variation: float  # quanto varia la zona (0.03 = 3%); piccolo = buono
    clipped_fraction: float  # frazione di pixel saturi nella zona
    pixel_count: int

    def warnings(self) -> list[str]:
        """Elenco dei problemi del campione (vuoto = tutto a posto)."""
        found = []
        if self.pixel_count < MIN_PIXELS:
            found.append(WARN_TOO_SMALL)
        if self.variation > MAX_VARIATION:
            found.append(WARN_NOT_UNIFORM)
        if self.rgb[1] < MIN_GREEN:
            found.append(WARN_TOO_DARK)
        if self.clipped_fraction > MAX_CLIPPED:
            found.append(WARN_CLIPPED)
        return found


def sample_base(pixels: np.ndarray, region: Region) -> FilmBase:
    """Misura il colore della base nella zona indicata.

    Usa la mediana (il valore "di mezzo") invece della media: così un granello
    di polvere o un graffio nella zona non sposta il risultato.
    """
    return measure_base(region.crop(pixels).reshape(-1, 3))


def measure_base(values: np.ndarray) -> FilmBase:
    """Misura il colore della base da un elenco di pixel (N x 3).

    È il cuore di sample_base, separato così lo può usare anche la ricerca
    automatica, che raccoglie pixel da più zone.
    """
    patch = values.astype(np.float64)
    median = np.median(patch, axis=0)

    # Variazione "robusta": guardiamo la distanza tra il 10% più scuro e il
    # 10% più chiaro dei pixel. Così fino al 10% di pixel anomali (polvere,
    # graffi) non conta, ma una zona a cavallo tra base e immagine sì.
    # Il fattore 2.563 rende il numero confrontabile con una normale
    # deviazione standard (0.03 = circa 3% di rumore).
    p10, p90 = np.percentile(patch, [10, 90], axis=0)
    spread = (p90 - p10) / 2.563
    variation = float(np.max(spread / np.maximum(median, 1e-9)))

    clipped = float(np.any(patch >= 1.0, axis=1).mean())
    return FilmBase(
        rgb=(float(median[0]), float(median[1]), float(median[2])),
        variation=variation,
        clipped_fraction=clipped,
        pixel_count=patch.shape[0],
    )


def divide_by_base(pixels: np.ndarray, base: FilmBase) -> np.ndarray:
    """Divide ogni canale per il colore della base: la base diventa (1, 1, 1).

    Non taglia nulla: zone più chiare della base (per esempio i fori della
    pellicola, dove la luce passa diretta) restano sopra 1.
    """
    divisor = np.array(base.rgb, dtype=np.float32)
    if np.any(divisor <= 0):
        raise ValueError("La base deve avere valori maggiori di zero")
    if native.rgb_float32(pixels):  # anche una vista non contigua (ritaglio semplice)
        return native.run("divide_base", divide_base, pixels, divisor)
    return divide_base(pixels, divisor)


def divide_base(pixels: np.ndarray, divisor: np.ndarray) -> np.ndarray:
    """Gemella Python di `divide_base` in rust/src/convert.rs."""
    return pixels / divisor
