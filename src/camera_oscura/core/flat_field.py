"""Campo piatto: correzione della luce non uniforme e della vignettatura.

Cos'è: uno scatto fatto SENZA pellicola, con lo stesso pannello luminoso, la
stessa fotocamera, lo stesso obiettivo e la stessa messa a fuoco delle
scansioni. Dovrebbe essere un'immagine perfettamente uniforme; invece è più
chiara al centro e più scura ai bordi, perché:
- il pannello LED non illumina allo stesso modo ovunque;
- l'obiettivo raccoglie meno luce ai bordi (vignettatura).
Entrambe le cose colpiscono allo stesso modo anche le scansioni: dividendo la
scansione per la "forma" del campo piatto, la pellicola torna a essere
illuminata in modo uniforme.

Cosa prendiamo dal campo piatto: SOLO la forma della luce, per canale.
- Si riduce l'immagine facendo la MEDIANA di blocchi di pixel: via il rumore e
  i granelli di polvere sul diffusore (la polvere non deve finire nelle foto).
- Si smussa ancora con una sfocatura che ignora le zone buie (il corpo del
  supporto ai bordi dell'inquadratura), così il nero non "sbava" nella luce.
- Si normalizza: nel punto più luminoso (di solito il centro) la forma vale 1,
  per ogni canale. Così il tempo di scatto diverso (campo piatto a 1/40, fotogrammi
  a 1/6) non conta, e il colore della luce al centro resta quello di prima:
  la correzione schiarisce solo verso i bordi, dove la luce era più debole.
  Per canale, perché la luce ai bordi cambia un po' anche di colore (fino al
  2-5% sul campo piatto di una scansione di prova).

Come si applica: scansione / forma, per primo, sulla scansione intera e sui
dati lineari, prima di cercare la base e prima dell'inversione.
ECCEZIONE: il FOTOGRAMMA si cerca ancora
sulla scansione non corretta, con la sua base. Sulla scansione corretta le ombre
della foto vicino ai bordi arrivano al livello della base e il rilevamento le
prende per spazi tra i fotogrammi. Gli angoli sono
in coordinate relative, quindi valgono anche sulla scansione corretta.
La forma è piccola
(circa 300 pixel sul lato lungo) e si ingrandisce alla risoluzione della
scansione: vale per anteprima, metà risoluzione e originale.

Dove il campo piatto è buio (il corpo del supporto ai bordi) non si può
correggere: lì la forma si ferma a MIN_SHAPE, per non moltiplicare il nero
all'infinito.

Un campo piatto per sessione di scansione: se cambia la messa a fuoco cambia
l'ingrandimento e la forma non coincide più.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from camera_oscura.core import native
from camera_oscura.core.raw_io import load_linear

SHAPE_LONG_SIDE = 300  # la forma salvata: circa 300 pixel sul lato lungo
SMOOTH_SIGMA = 0.015  # sfocatura della forma: 1,5% del lato lungo
LIT_FRACTION = 0.25  # sotto il 25% del massimo: zona buia, non usata per la forma
MIN_SHAPE = 0.2  # la correzione non moltiplica mai più di 5 volte (zone buie)

# Soglie per gli avvisi
MIN_PEAK = 0.05  # campo piatto troppo scuro: troppo rumore per una forma affidabile
MAX_PEAK = 0.95  # vicino alla saturazione: la forma al centro sarebbe "tagliata"
MIN_LIT_AREA = 0.5  # meno della metà dell'inquadratura illuminata: forse non è un campo piatto

WARN_TOO_DARK = "flat_too_dark"
WARN_CLIPPED = "flat_clipped"
WARN_SMALL_LIT_AREA = "flat_small_lit_area"
# Il "campo piatto" ha la trama di una foto (per errore nella finestra Importa era stato scelto
# un fotogramma). Misura: scarto dalla forma smussata nella zona illuminata, 95° percentile.
# Campi piatti veri 0,008-0,031 (con luce parassita 0,13);
# fotogrammi 0,24-0,50. Un campo piatto così NON si usa (core/roll_batch.measure_roll).
MAX_TEXTURE = 0.15
WARN_NOT_BLANK = "flat_not_blank"


@dataclass(frozen=True)
class FlatField:
    """La forma della luce ricavata da un campo piatto."""

    # Matrice piccola (circa 300 px sul lato lungo) x 3 canali, float32.
    # Vale 1 nel punto più luminoso; mai sopra 1, mai sotto MIN_SHAPE.
    shape: np.ndarray
    # Il campo piatto (smussato) nel punto più luminoso, per canale (R, G, B):
    # serve solo per i controlli e per mostrarlo.
    peak: tuple[float, float, float]
    lit_fraction: float  # parte dell'inquadratura illuminata (0..1)
    clipped_fraction: float  # parte dei pixel saturi
    # Parte dell'inquadratura (larghezza, altezza) coperta dalla forma: i blocchi
    # della riduzione sono interi, l'ultima fascia sottile resta fuori (es. 0,998).
    coverage: tuple[float, float] = (1.0, 1.0)
    source: str = ""  # nome del file, per i messaggi
    texture: float = 0.0  # trama della zona illuminata (vedi MAX_TEXTURE)

    @property
    def aspect(self) -> float:
        """Proporzioni larghezza/altezza dell'inquadratura intera del campo piatto."""
        sh, sw = self.shape.shape[:2]
        return (sw / self.coverage[0]) / (sh / self.coverage[1])

    def warnings(self) -> list[str]:
        """Problemi del campo piatto (vuoto = tutto a posto). Codici, tradotti dall'interfaccia."""
        found = []
        if self.peak[1] < MIN_PEAK:
            found.append(WARN_TOO_DARK)
        if self.clipped_fraction > 0.001 or max(self.peak) > MAX_PEAK:
            found.append(WARN_CLIPPED)
        if self.lit_fraction < MIN_LIT_AREA:
            found.append(WARN_SMALL_LIT_AREA)
        if self.texture > MAX_TEXTURE:
            found.append(WARN_NOT_BLANK)
        return found


def build_flat_field(pixels: np.ndarray, source: str = "") -> FlatField:
    """Ricava la forma della luce da un campo piatto lineare (altezza x larghezza x 3)."""
    h, w, _ = pixels.shape
    # 1. Riduzione con la MEDIANA dei blocchi: via rumore e polvere.
    factor = max(1, math.ceil(max(h, w) / SHAPE_LONG_SIDE))
    small = _median_blocks(pixels, factor).astype(np.float64)
    sh, sw, _ = small.shape

    # 2. Zona illuminata: il verde oltre il 25% del massimo (percentile 99.9, non
    # il singolo pixel più chiaro).
    green = small[..., 1]
    top = float(np.percentile(green, 99.9))
    lit = green > LIT_FRACTION * top
    lit_fraction = float(lit.mean())

    # 3. Sfocatura "normalizzata": media dei soli pixel illuminati vicini.
    # (sfocatura di valore x maschera) / (sfocatura della maschera)
    sigma = max(1.0, SMOOTH_SIGMA * max(sh, sw))
    mask = lit.astype(np.float64)
    weight = cv2.GaussianBlur(mask, (0, 0), sigma, borderType=cv2.BORDER_REPLICATE)
    smooth = np.empty_like(small)
    for c in range(3):
        blurred = cv2.GaussianBlur(small[..., c] * mask, (0, 0), sigma, borderType=cv2.BORDER_REPLICATE)
        smooth[..., c] = blurred / np.maximum(weight, 1e-6)

    # Trama: un campo piatto vero è liscio, una foto no (WARN_NOT_BLANK)
    residual = np.abs(green / np.maximum(smooth[..., 1], 1e-9) - 1.0)[lit]
    texture = float(np.percentile(residual, 95)) if residual.size else 0.0

    # 4. Riferimento: il punto più luminoso della forma smussata, canale per canale
    # (di solito il centro). Con il massimo la forma non supera mai 1, quindi la
    # correzione non abbassa mai un pixel: un pixel saturo resta riconoscibile.
    peak = np.array([smooth[..., c][lit].max() for c in range(3)])

    # 5. Forma normalizzata per canale; nelle zone buie si ferma a MIN_SHAPE.
    shape = np.clip(smooth / peak, MIN_SHAPE, 1.0)
    # Se la sfocatura non arriva in un angolo buio (peso quasi zero), resta MIN_SHAPE
    shape[weight < 1e-3] = MIN_SHAPE

    # Saturazione: misurata sui pixel originali (prima della mediana)
    step = max(1, factor // 2)
    clipped = float(np.any(pixels[::step, ::step] >= 0.999, axis=2).mean())
    return FlatField(
        shape=shape.astype(np.float32),
        peak=tuple(float(v) for v in peak),
        lit_fraction=lit_fraction,
        clipped_fraction=clipped,
        coverage=(sw * factor / w, sh * factor / h),
        source=source,
        texture=texture,
    )


def load_flat_field(path: str | Path) -> FlatField:
    """Apre un campo piatto RAW e ne ricava la forma (a metà risoluzione: basta)."""
    image = load_linear(path, half_size=True)
    return build_flat_field(image.pixels, source=Path(path).name)


STRIP_ROWS = 256  # la correzione si applica a strisce: poca memoria anche a piena risoluzione


def apply_flat_field(pixels: np.ndarray, flat: FlatField) -> np.ndarray:
    """Divide la scansione per la forma della luce. Restituisce una copia.

    La scansione deve avere la stessa inquadratura del campo piatto (stessa
    fotocamera, stesso orientamento): si controllano le proporzioni.
    Non taglia nulla: i valori possono superare 1 verso i bordi.
    """
    h, w, _ = pixels.shape
    if abs(math.log((w / h) / flat.aspect)) > 0.02:
        raise ValueError(
            f"Il campo piatto ha proporzioni diverse dalla scansione "
            f"({flat.aspect:.3f} contro {w / h:.3f}): fotocamera o orientamento diversi?"
        )
    small = flat.shape
    x0, x1, tx = _axis(w, small.shape[1], w * flat.coverage[0])
    i0, i1, ty = _axis(h, small.shape[0], h * flat.coverage[1])
    if native.rgb_float32(pixels) and native.rgb_float32(small):
        return native.run("flat_field_divide", flat_field_divide, np.ascontiguousarray(pixels),
                          np.ascontiguousarray(small), x0, x1, tx, i0, i1, ty)
    return flat_field_divide(pixels, small, x0, x1, tx, i0, i1, ty)


def flat_field_divide(pixels: np.ndarray, small: np.ndarray, x0: np.ndarray, x1: np.ndarray, tx: np.ndarray,
                      i0: np.ndarray, i1: np.ndarray, ty: np.ndarray) -> np.ndarray:
    """Gemella Python di `flat_field_divide` in rust/src/convert.rs: la scansione divisa
    per la forma `small` ingrandita (interpolazione lineare: per colonna x0, x1, tx e per riga i0,
    i1, ty, da `_axis`), a strisce di STRIP_ROWS righe. Restituisce una copia float32."""
    h = pixels.shape[0]
    out = np.empty(pixels.shape, dtype=np.float32)
    tx = tx[None, :, None]
    for y0 in range(0, h, STRIP_ROWS):
        y1 = min(h, y0 + STRIP_ROWS)
        t = ty[y0:y1, None, None]
        rows = small[i0[y0:y1]] * (1 - t) + small[i1[y0:y1]] * t  # (righe richieste) x sw x 3
        np.divide(pixels[y0:y1], rows[:, x0] * (1 - tx) + rows[:, x1] * tx, out=out[y0:y1])
    return out


def _axis(size: int, small_size: int, covered: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per ogni pixel di un lato: i due campioni vicini della forma piccola e il peso del secondo.

    La forma copre la parte di inquadratura divisa in blocchi interi (flat.coverage); l'ultima
    fascia, più sottile di un blocco, prende il valore del bordo."""
    pos = _positions(size, small_size, covered)
    first = np.floor(pos).astype(np.int64)
    return first, np.minimum(first + 1, small_size - 1), (pos - first).astype(np.float32)


def _positions(size: int, small_size: int, covered: float) -> np.ndarray:
    """Per ogni pixel (0..size-1), la posizione corrispondente nella forma piccola
    (centri dei pixel allineati), limitata ai suoi bordi."""
    pos = (np.arange(size) + 0.5) * small_size / covered - 0.5
    return np.clip(pos, 0, small_size - 1)


def _median_blocks(pixels: np.ndarray, factor: int) -> np.ndarray:
    """Riduce facendo la mediana di blocchi factor x factor. La fascia finale che
    non riempie un blocco intero viene ignorata (vedi FlatField.coverage)."""
    if factor == 1:
        return pixels.astype(np.float32)
    h, w = pixels.shape[0] // factor, pixels.shape[1] // factor
    blocks = pixels[: h * factor, : w * factor].reshape(h, factor, w, factor, 3)
    return np.median(blocks.transpose(0, 2, 4, 1, 3).reshape(h, w, 3, factor * factor), axis=3)
