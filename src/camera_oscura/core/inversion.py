"""Inversione del negativo: dal negativo (già diviso per la base) al positivo lineare.

L'idea in parole semplici
-------------------------
Una pellicola negativa "scurisce" in modo regolare: ogni volta che la luce
della scena raddoppia, la pellicola diventa più densa di una quantità fissa.
Per questo conviene lavorare con la DENSITÀ, una scala logaritmica:
    densità = -log10(trasmissione)
dove trasmissione = quanta luce passa rispetto alla base (dopo la divisione per la base,
base = 1). Densità 0 = pellicola vuota, densità 1 = passa 1/10 della luce.

Il legame tra scena e pellicola è (nella parte "dritta" della curva):
    densità = gamma × log10(luce della scena)
La gamma della pellicola (circa 0,6 per i negativi colore) dice quanto è
"contrastata" la pellicola. Quindi, per tornare alla luce della scena:
    luce della scena = 10 ^ (densità / gamma)

Punti di nero e di bianco per canale
------------------------------------
- Nero = la densità più bassa nell'immagine (le ombre: poca luce = poca densità).
- Bianco = la densità più alta (le luci più forti).
Ogni canale (R, G, B) ha i suoi, perché i tre strati colorati della pellicola
non hanno esattamente lo stesso contrasto. Allineando nero con nero e bianco
con bianco su tutti e tre, ombre e luci diventano neutre (niente dominanti).

Il risultato è un positivo LINEARE (proporzionale alla luce della scena):
nero = 0, bianco = 1. Niente viene tagliato: le zone oltre il punto di bianco
restano sopra 1 e potranno essere recuperate in Lightroom.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from camera_oscura.core.film_base import Region

# Contrasto tipico dei negativi colore C-41, se non si passa quello del profilo pellicola
# (FilmProfile.film_gamma, core/film_profiles.py).
DEFAULT_FILM_GAMMA = 0.6

# Percentuali di pixel lasciati fuori dai punti automatici di nero e bianco:
# così un pixel di rumore o un graffio non decide da solo i livelli.
DEFAULT_BLACK_PERCENTILE = 0.1
DEFAULT_WHITE_PERCENTILE = 99.9

# Trasmissione minima considerata: evita il logaritmo di zero
# (fuori dalla pellicola, dove non passa luce).
_MIN_TRANSMISSION = 1e-6

# Tetto delle luci: al massimo 16 volte il punto di bianco (4 stop sopra).
# Non è un taglio delle luci vere (stanno entro una frazione di stop sopra il
# bianco): ferma solo i pixel che non sono immagine. Un granello di polvere o un
# punto nero della scansione ha densità altissima e, invertito, diventerebbe
# miliardi di volte più chiaro del bianco (un granello di polvere: 10^10), rovinando export e
# statistiche. Oltre 4 stop Lightroom non recupera comunque nulla.
MAX_OVER_WHITE = 16.0


@dataclass(frozen=True)
class Levels:
    """Punti di nero e di bianco, espressi in densità, per R, G, B."""

    black: tuple[float, float, float]  # densità che diventa nero
    white: tuple[float, float, float]  # densità che diventa bianco

    def __post_init__(self) -> None:
        for b, w in zip(self.black, self.white):
            if not w > b:
                raise ValueError(f"Il bianco deve avere densità maggiore del nero: {self}")


def to_density(divided: np.ndarray) -> np.ndarray:
    """Dalla trasmissione (immagine divisa per la base) alla densità (un'immagine nuova)."""
    density = np.maximum(divided, _MIN_TRANSMISSION, dtype=np.float32)
    np.log10(density, out=density)  # sul posto: niente copie intermedie a piena risoluzione
    return np.negative(density, out=density)


def auto_levels(
    divided: np.ndarray,
    region: Region,
    black_percentile: float = DEFAULT_BLACK_PERCENTILE,
    white_percentile: float = DEFAULT_WHITE_PERCENTILE,
) -> Levels:
    """Trova automaticamente nero e bianco di ogni canale.

    region: la zona dell'immagine vera e propria (senza bordi della pellicola,
    fori o supporto), perché sono loro a falsare i livelli.
    """
    patch = region.crop(divided)
    # Per le statistiche basta circa un milione di pixel: sulle immagini grandi
    # ne prendiamo uno ogni tanto, è molto più veloce e il risultato non cambia.
    step = max(1, min(patch.shape[:2]) // 1000)
    density = to_density(patch[::step, ::step]).reshape(-1, 3)
    black = np.percentile(density, black_percentile, axis=0)
    white = np.percentile(density, white_percentile, axis=0)
    return Levels(
        black=(float(black[0]), float(black[1]), float(black[2])),
        white=(float(white[0]), float(white[1]), float(white[2])),
    )


def invert(
    divided: np.ndarray,
    levels: Levels,
    film_gamma: float = DEFAULT_FILM_GAMMA,
) -> np.ndarray:
    """Inverte il negativo e restituisce il positivo lineare (float32).

    Passaggi per ogni canale:
    1. densità normalizzata: 0 al punto di nero, 1 al punto di bianco;
    2. tutti i canali usano la stessa estensione della scena, calcolata
       dalla media delle tre escursioni di densità e dalla gamma;
    3. ritorno alla luce della scena (10 ^ ...), con nero = 0 e bianco = 1.
    """
    if film_gamma <= 0:
        raise ValueError("La gamma della pellicola deve essere positiva")

    black = np.array(levels.black, dtype=np.float32)
    white = np.array(levels.white, dtype=np.float32)

    # Estensione della scena in "decadi" di luce (1 decade = 10 volte, circa 3,3 stop).
    scene_range = float(np.mean(white - black)) / film_gamma

    # Tutto sul posto, nella stessa immagine (le immagini complete sono grandi)
    normalized = to_density(divided)
    normalized -= black
    normalized /= white - black  # 0 = nero, 1 = bianco

    # Tetto (vedi MAX_OVER_WHITE): la densità normalizzata che dà 16 volte il bianco.
    # Si limita qui, prima della potenza, così non si arriva mai a numeri enormi.
    ceiling = np.log10(1.0 + MAX_OVER_WHITE * (10.0**scene_range - 1.0)) / scene_range
    np.minimum(normalized, np.float32(ceiling), out=normalized)

    # 10^(range × d): vale 1 al nero e 10^range al bianco.
    # Togliendo 1 e dividendo, nero -> 0 e bianco -> 1, e in mezzo resta lineare.
    normalized *= np.float32(scene_range)
    positive = np.power(np.float32(10.0), normalized, out=normalized)
    positive -= 1.0
    positive /= np.float32(10.0**scene_range - 1.0)
    return positive
