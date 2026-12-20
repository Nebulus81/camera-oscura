"""Ricerca automatica della base della pellicola (negativi colore C-41).

Come ragiona, in tre filtri e una regola:
1. Divide l'immagine in quadratini (circa 150 sul lato lungo) e per ognuno
   misura colore e uniformità.
2. Scarta i quadratini che non possono essere base:
   - troppo scuri: fuori dalla pellicola (il supporto, il porta-negativi);
   - non uniformi: pezzi di immagine, bordi, graffi;
   - non arancioni: per esempio i fori della pellicola, da cui passa la luce
     bianca del pannello. "Arancione" si misura rispetto al bianco della
     fotocamera (luce diurna), quindi non dipende dalla marca di fotocamera.
3. Tiene i più chiari: la base è la pellicola meno densa di tutte. Per la
   misura solo quelli entro il 3% dai più chiari: con una fascia più larga
   entrano le ombre della foto e la base esce troppo scura.
REGOLA DELLA STRISCIA: la base vera forma una striscia dritta che attraversa
tutta la pellicola (lo spazio tra due fotogrammi, o il bordo). Le ombre di una
foto hanno lo stesso colore della base ma quasi mai formano una linea così.
Questo conta, perché con la luce del pannello più forte al centro le ombre
possono risultare più chiare della base vera ai bordi.

Se non trova strisce (per esempio un fotogramma ritagliato stretto) ripiega
sui quadratini più chiari e lo segnala come "incerto": l'interfaccia potrà
chiedere all'utente di indicare la zona a mano.

In alternativa, find_base_in_file misura la base su un file dedicato: uno
scatto di pellicola non esposta (coda del rullino) della stessa sessione.

Limite noto: i negativi in bianco e nero hanno la base grigia, non arancione,
quindi per ora non vengono riconosciuti (arriveranno con i profili B/N).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from camera_oscura.core import native
from camera_oscura.core.color import camera_neutral
from camera_oscura.core.film_base import FilmBase, Region, measure_base

TILES_ON_LONG_SIDE = 150  # quanti quadratini sul lato lungo
ANALYSIS_LONG_SIDE = 2000  # le immagini più grandi vengono ridotte: basta e avanza
MIN_FILM_GREEN = 0.02  # sotto: non è pellicola (supporto, porta-negativi)
MAX_TILE_VARIATION = 0.06  # sopra: il quadratino non è uniforme
MIN_ORANGE = 0.7  # "arancione": rosso/blu almeno 2 volte quello del bianco (log 2 = 0,7)
BRIGHT_FRACTION = 0.8  # per le strisce: quadratini chiari almeno l'80% del più chiaro
BAND_FRACTION = 0.8  # una striscia: almeno l'80% della sua pellicola è "base"
MIN_BAND_TILES = 10  # una striscia deve essere lunga almeno 10 quadratini
# Per MISURARE la base: solo i quadratini entro il 3% dal 99° percentile
BRIGHTEST_PERCENTILE = 99
BRIGHTEST_WINDOW = 0.97
# File dedicato: almeno un quarto della pellicola al livello della base (±0,15 stop).
# Pellicola non esposta: 69% con il campo piatto, 41% senza (luce non uniforme); fotogrammi veri 4-6%.
FILE_BASE_TOLERANCE_STOPS = 0.15
MIN_FILE_BLANK_FRACTION = 0.25

METHOD_BANDS = "bands"  # trovate strisce di base: risultato affidabile
METHOD_BRIGHTEST = "brightest"  # nessuna striscia: quadratini più chiari, incerto
METHOD_UNIFORM = "uniform"  # scansione con campo piatto: quadratini più chiari, affidabile
METHOD_FILE = "file"  # base da un file dedicato (pellicola non esposta)
METHOD_NONE = "none"  # niente di adatto: serve il campione a mano

WARN_UNCERTAIN = "auto_uncertain"
WARN_NOT_FOUND = "auto_not_found"
WARN_FILE_NOT_BLANK = "base_file_not_blank"  # il file dedicato sembra un fotogramma vero


@dataclass(frozen=True)
class AutoBase:
    """Risultato della ricerca automatica (o della misura su un file dedicato)."""

    base: FilmBase | None  # None se non è stato trovato niente
    method: str  # METHOD_BANDS, METHOD_BRIGHTEST, METHOD_FILE o METHOD_NONE
    regions: list[Region] = field(default_factory=list)  # dove ha campionato (per mostrarlo)
    blank_fraction: float | None = None  # solo file dedicato: quota di pellicola al livello della base

    def warnings(self) -> list[str]:
        if self.method == METHOD_NONE or self.base is None:
            return [WARN_NOT_FOUND]
        found = [WARN_UNCERTAIN] if self.method == METHOD_BRIGHTEST else []
        if self.method == METHOD_FILE and (self.blank_fraction or 0) < MIN_FILE_BLANK_FRACTION:
            found.append(WARN_FILE_NOT_BLANK)
        return found + self.base.warnings()


def find_base_auto(
    pixels: np.ndarray,
    xyz_to_camera: np.ndarray,
    *,
    uniform_light: bool = False,
    wide: bool = False,
) -> AutoBase:
    """Cerca da sola la base della pellicola in un'immagine lineare (negativo).

    uniform_light: True se la scansione è già corretta dal campo piatto. Con la luce
        uniforme le ombre della foto non possono essere più chiare della base, quindi
        la regola della striscia non serve; anzi, su un porta-strisce con finestra (spazi tra i
        fotogrammi sotto le barre nere) trova false strisce più scure della base
        (fino a −0,18 stop). Si misurano i quadratini più chiari di tutta la scansione.
    wide: misura "larga" (mediana dei quadratini almeno all'80%
        del più chiaro). Serve SOLO al rilevamento del fotogramma, che è tarato su
        questa misura (la geometria è tarata su questa): con la misura precisa
        un fotogramma perdeva il 13% in alto e uno scatto di pellicola vuota "trovava" un
        fotogramma. Per i colori usare sempre la misura precisa (wide=False).
    """
    # 1. Riduzione a circa 2000 pixel sul lato lungo, facendo la MEDIA dei
    # pixel vicini: così il rumore cala e il risultato è lo stesso qualunque
    # sia la risoluzione di partenza (anteprima, metà, piena).
    factor = max(1, math.ceil(max(pixels.shape[:2]) / ANALYSIS_LONG_SIDE))
    small = average_blocks(pixels, factor)
    h, w, _ = small.shape

    # 2. Quadratini: per ognuno mediana e variazione
    tiles, median, variation, size = _tiles(small)

    # 3. Quanto è arancione ogni quadratino rispetto al bianco della fotocamera
    orange = _orange(median, xyz_to_camera)

    green = median[..., 1]
    is_film = green > MIN_FILM_GREEN
    candidate = is_film & (variation < MAX_TILE_VARIATION) & (orange > MIN_ORANGE)
    if not candidate.any():
        return AutoBase(base=None, method=METHOD_NONE)
    # Per cercare le strisce si tiene una fascia larga (80% del più chiaro): senza
    # campo piatto la luce varia del 20% e la base di una striscia con lei.
    base_like = candidate & (green >= BRIGHT_FRACTION * green[candidate].max())

    # Dimensione di un quadratino in coordinate relative (0..1)
    tile_w, tile_h = size / w, size / h

    # Luce uniforme (campo piatto applicato): i più chiari di tutta la scansione
    if uniform_light:
        chosen = _brightest(candidate, green)
        base = measure_base(tiles[chosen].reshape(-1, 3))
        return AutoBase(base=base, method=METHOD_UNIFORM, regions=_tile_regions(chosen, tile_w, tile_h))

    # 4. Regola della striscia: colonne (strisce verticali) e righe (orizzontali)
    band_columns = _bands(base_like, is_film, axis=0)
    band_rows = _bands(base_like, is_film, axis=1)
    in_band = base_like & (band_columns[np.newaxis, :] | band_rows[:, np.newaxis])

    if in_band.any():
        measured = in_band if wide else _brightest(in_band, green)
        base = measure_base(tiles[measured].reshape(-1, 3))
        regions = _band_regions(base_like, band_columns, tile_w, tile_h, vertical=True)
        regions += _band_regions(base_like, band_rows, tile_w, tile_h, vertical=False)
        return AutoBase(base=base, method=METHOD_BANDS, regions=regions)

    # Nessuna striscia: ripiego sui quadratini più chiari (risultato incerto)
    chosen = base_like if wide else _brightest(candidate, green)
    base = measure_base(tiles[chosen].reshape(-1, 3))
    return AutoBase(base=base, method=METHOD_BRIGHTEST, regions=_tile_regions(chosen, tile_w, tile_h))


def find_base_in_file(pixels: np.ndarray, xyz_to_camera: np.ndarray) -> AutoBase:
    """Base da un FILE DEDICATO: lo scatto di un pezzo di pellicola non esposta
    (la coda d'inizio o di fine rullino), fatto con la stessa luce e lo stesso
    obiettivo dei fotogrammi. Qui quasi tutta la pellicola è base, quindi la misura
    è più sicura di quella tra i fotogrammi.

    Si tengono i quadratini uniformi, arancioni e più chiari (come nel ripiego della
    ricerca automatica): così restano fuori i fori bruciati (non arancioni), le
    scritte (non uniformi) e le zone velate, più dense e quindi più scure.
    Avviso WARN_FILE_NOT_BLANK se la base copre meno di un quarto della pellicola:
    probabilmente è un fotogramma vero e non un pezzo di pellicola vuota.

    Il colore vale SOLO per la sessione in cui è stato scattato (come il campo
    piatto): con obiettivi e tubi diversi la base di una sessione di scansione ha i
    rapporti tra i canali diversi di circa il 2% da quella di un'altra
    (RF 35 macro), con o senza campo piatto, e un livello del tutto diverso."""
    small = average_blocks(pixels, max(1, math.ceil(max(pixels.shape[:2]) / ANALYSIS_LONG_SIDE)))
    tiles, median, variation, size = _tiles(small)
    green = median[..., 1]
    is_film = green > MIN_FILM_GREEN
    candidate = is_film & (variation < MAX_TILE_VARIATION) & (_orange(median, xyz_to_camera) > MIN_ORANGE)
    if not candidate.any():
        return AutoBase(base=None, method=METHOD_NONE)
    chosen = _brightest(candidate, green)
    base = measure_base(tiles[chosen].reshape(-1, 3))
    # Quanta pellicola è al livello della base (±0,15 stop, come nel rilevamento del fotogramma)
    level = np.abs(np.log2(np.maximum(green, 1e-9) / base.rgb[1])) < FILE_BASE_TOLERANCE_STOPS
    blank = (level & is_film).sum() / max(is_film.sum(), 1)
    h, w, _ = small.shape
    regions = _tile_regions(chosen, size / w, size / h)
    return AutoBase(base=base, method=METHOD_FILE, regions=regions, blank_fraction=float(blank))


def average_blocks(pixels: np.ndarray, factor: int) -> np.ndarray:
    """Riduce l'immagine facendo la media di blocchi factor x factor pixel.
    La fascia finale che non riempie un blocco intero viene ignorata."""
    if factor == 1:
        return pixels
    # Rust solo su float32 contiguo: altrove numpy può sommare in un altro ordine
    if native.rgb_float32(pixels) and pixels.flags.c_contiguous:
        return native.run("block_average", _average_blocks, pixels, factor)
    return _average_blocks(pixels, factor)


def _average_blocks(pixels: np.ndarray, factor: int) -> np.ndarray:
    """Gemella Python di `block_average` (rust/src/measure.rs)."""
    h, w = pixels.shape[0] // factor, pixels.shape[1] // factor
    blocks = pixels[: h * factor, : w * factor].reshape(h, factor, w, factor, 3)
    return blocks.mean(axis=(1, 3), dtype=np.float32)


def _tiles(small: np.ndarray):
    """Divide l'immagine ridotta in quadratini: (pixel di ogni quadratino, mediana,
    variazione, lato del quadratino in pixel)."""
    h, w, _ = small.shape
    size = max(4, max(h, w) // TILES_ON_LONG_SIDE)
    rows, cols = h // size, w // size
    tiles = (
        small[: rows * size, : cols * size]
        .reshape(rows, size, cols, size, 3)
        .transpose(0, 2, 1, 3, 4)
        .reshape(rows, cols, size * size, 3)
    )
    if tiles.dtype == np.float32:
        median, p10, p90 = native.run("tile_stats", _tile_stats, tiles)
    else:
        median, p10, p90 = _tile_stats(tiles)
    variation = np.max((p90 - p10) / 2.563 / np.maximum(median, 1e-9), axis=2)
    return tiles, median, variation, size


def _tile_stats(tiles: np.ndarray):
    """Mediana, 10° e 90° percentile di ogni quadratino (gemella di `tile_stats`, rust/src/measure.rs)."""
    median = np.median(tiles, axis=2)
    p10, p90 = np.percentile(tiles, [10, 90], axis=2)
    return median, p10, p90


def _orange(median: np.ndarray, xyz_to_camera: np.ndarray) -> np.ndarray:
    """Quanto è arancione ogni quadratino (log rosso/blu rispetto al bianco della fotocamera)."""
    relative = median / camera_neutral(xyz_to_camera)
    return np.log(np.maximum(relative[..., 0], 1e-9) / np.maximum(relative[..., 2], 1e-9))


def _brightest(selection: np.ndarray, green: np.ndarray) -> np.ndarray:
    """Tra i quadratini scelti tiene solo i più chiari: entro il 3% (circa 0,04 stop)
    dal 99° percentile. Il percentile e non il massimo, perché qualche quadratino
    isolato può essere più chiaro della base (penombra dei fori, riflessi).

    Perché così stretto: con il vecchio 80% del più chiaro la mediana
    finiva sulle zone un po' più dense (ombre della foto quasi al livello della base)
    e la base risultava fino a 0,17 stop troppo scura. Con il 3%
    l'errore sul rullino resta entro ±0,05 stop."""
    reference = np.percentile(green[selection], BRIGHTEST_PERCENTILE)
    chosen = selection & (green >= BRIGHTEST_WINDOW * reference)
    return chosen if chosen.any() else selection


def _tile_regions(chosen: np.ndarray, tile_w: float, tile_h: float) -> list[Region]:
    """Un rettangolo relativo per ogni quadratino scelto (per mostrarlo nell'interfaccia)."""
    return [
        Region(x * tile_w, y * tile_h, (x + 1) * tile_w, (y + 1) * tile_h)
        for y, x in zip(*np.nonzero(chosen))
    ]


def _bands(base_like: np.ndarray, is_film: np.ndarray, axis: int) -> np.ndarray:
    """Per ogni colonna (axis=0) o riga (axis=1): è una striscia di base?
    Sì se almeno l'80% della pellicola che attraversa è base."""
    film_count = is_film.sum(axis=axis)
    fraction = base_like.sum(axis=axis) / np.maximum(film_count, 1)
    return (fraction >= BAND_FRACTION) & (film_count >= MIN_BAND_TILES)


def _band_regions(base_like, bands, tile_w, tile_h, vertical: bool) -> list[Region]:
    """Un rettangolo relativo per ogni gruppo di strisce vicine, così
    l'interfaccia può mostrare dove ha campionato."""
    grid = base_like if vertical else base_like.T
    regions: list[Region] = []
    index = 0
    while index < len(bands):
        if not bands[index]:
            index += 1
            continue
        start = index
        while index < len(bands) and bands[index]:
            index += 1
        # Lungo la striscia: dal primo all'ultimo quadratino di base
        along = np.nonzero(grid[:, start:index].any(axis=1))[0]
        a0, a1 = along.min(), along.max() + 1
        if vertical:
            regions.append(Region(start * tile_w, a0 * tile_h, index * tile_w, a1 * tile_h))
        else:
            regions.append(Region(a0 * tile_w, start * tile_h, a1 * tile_w, index * tile_h))
    return regions
