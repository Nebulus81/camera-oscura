"""Il pannello Base: i 10 cursori classici, nello stesso ordine di Lightroom.

    Temperatura, Tinta            -> modulo "white_balance"
    Esposizione                   -> modulo "exposure"
    Contrasto, Luci, Ombre,
    Bianchi, Neri                 -> modulo "tone" (curve misurate in Lightroom)
    Vividezza, Saturazione        -> modulo "presence"

Regole comuni
-------------
- Si lavora sul positivo LINEARE in ProPhoto RGB (proporzionale alla luce),
  con nero = 0 e bianco = 1 come esce dall'inversione.
- Niente viene tagliato: le luci oltre il bianco (sopra 1) restano tali,
  così potranno ancora essere recuperate in Lightroom. Il limite a 0..1 si
  fa solo alla fine, quando si scrive un JPEG o si mostra l'anteprima.
- Con tutti i cursori al valore di partenza l'immagine esce identica (per quasi
  tutti è 0; per temperatura e tinta è il "come scattato", 5002 K e +10).
- Sono tutti di SVILUPPO: nel DNG non toccano i pixel ma diventano campi XMP
  (`crs:` di Lightroom), con lo stesso numero e la stessa direzione.
  Il campo di ogni cursore è scritto accanto alla sua definizione, in fondo.
- Ogni funzione `apply_*` riceve l'immagine (ProPhoto lineare, float32, altezza x larghezza
  x 3) e i valori dei suoi cursori, e restituisce l'immagine regolata. Può modificare sul
  posto l'immagine ricevuta (il registro ne passa sempre una copia). Nessuno stato nascosto:
  le curve dei toni e la tabella della Vividezza si possono passare (`tables`); senza, sono
  quelle incluse nell'app (resources/tone_sliders.json).
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from camera_oscura.core.adjustments.registry import (
    PANEL_BASIC,
    STAGE_DEVELOPMENT,
    XMP_INTEGER,
    XMP_SIGNED_2_DECIMALS,
    Module,
    Parameter,
)
from camera_oscura.core.adjustments.tone_tables import (
    METHOD_BRIGHTEST,
    METHOD_MEAN,
    METHOD_RGB_TONE,
    METHODS,
    SLIDERS,
    ToneTables,
    builtin_tone_tables,
)
from camera_oscura.core import native
from camera_oscura.core.color import PROPHOTO_LUMINANCE, apply_matrix, channel_max, channel_min
from camera_oscura.core.rendering_profiles import MIDDLE_GREY
from camera_oscura.core.white_balance import (
    DEFAULT_KELVIN,
    DEFAULT_TINT,
    MAX_KELVIN,
    MAX_TINT,
    MIN_KELVIN,
    white_balance_matrix,
)

# ---------------------------------------------------------------------------
# Temperatura e tinta
# ---------------------------------------------------------------------------
# L'idea: diciamo all'app "la luce della scena era di N kelvin" e lei la
# neutralizza, come fa l'occhio. Se diciamo che la luce era più fredda
# (più kelvin, più blu), l'app toglie blu: la foto diventa più calda.
# Quindi, come in Lightroom: cursore a destra = più caldo (giallo); tinta a
# destra = più magenta.
#
# I numeri sono quelli di Lightroom: temperatura in kelvin, tinta
# sulla sua scala, e i conti sono quelli del formato DNG (core/white_balance.py),
# così l'anteprima coincide con Lightroom. Il valore di partenza è il "come
# scattato" del nostro DNG: la luce D50, che Lightroom mostra come 5002 K, +10.
# Come in Lightroom, cambiando la temperatura cambia anche un po' la luminosità.
def apply_white_balance(image: np.ndarray, values: Mapping[str, float]) -> np.ndarray:
    return apply_matrix(image, white_balance_matrix(values["temperature"], values["tint"]))


# ---------------------------------------------------------------------------
# Esposizione
# ---------------------------------------------------------------------------
def apply_exposure(image: np.ndarray, values: Mapping[str, float]) -> np.ndarray:
    """+1 = il doppio della luce (uno stop), -1 = la metà. Su dati lineari
    è una semplice moltiplicazione."""
    image *= np.float32(2.0 ** values["exposure"])
    return image


# ---------------------------------------------------------------------------
# Toni: contrasto, luci, ombre, bianchi, neri
# ---------------------------------------------------------------------------
# Tutti e cinque seguono le curve misurate in Lightroom (DATI in
# resources/tone_sliders.json, core/adjustments/tone_tables.py). Tono = stop rispetto al
# grigio medio (18%): 0 = grigio medio, +1 = il doppio, -1 = la metà. Il file dice per ogni
# cursore e segno di quanti stop si sposta ogni tono e COME si applica la curva:
# "brightest" o "mean" (un fattore uguale sui tre canali, dal canale più alto o dalla media dei
# tre: la saturazione non cambia) o "rgb_tone" (curva sul canale più alto e sul più basso,
# quello di mezzo in proporzione: la saturazione cambia con la pendenza, come in Lightroom).
# Più cursori nello stesso gruppo: gli spostamenti si sommano (misurato con Contrasto +42 e
# Bianchi +81). I gruppi si applicano uno dopo l'altro: "brightest", "mean", "rgb_tone".
# Niente viene tagliato: oltre la tabella lo spostamento resta quello dell'estremo (pendenza 1).
_MIN_LEVEL = 1e-6  # sotto questo valore un pixel è "nero": evita log(0) e divisioni per zero
# Toni in cui si calcola lo spostamento totale: tabella a passo regolare, così la posizione di
# un pixel si calcola invece di cercarla (np.interp la cerca: 2,5 volte più lento).
_LUT_START, _LUT_STOP, _LUT_POINTS = -20.0, 8.0, 4096
_SHIFT_LUT = np.linspace(_LUT_START, _LUT_STOP, _LUT_POINTS)
_LUT_SCALE = (_LUT_POINTS - 1) / (_LUT_STOP - _LUT_START)


def apply_tone(image: np.ndarray, values: Mapping[str, float], tables: ToneTables | None = None) -> np.ndarray:
    sliders = (tables if tables is not None else builtin_tone_tables()).sliders
    groups: dict[str, list] = {method: [] for method in METHODS}
    for slider in SLIDERS:
        if values[slider] != 0:
            table = sliders[slider]
            groups[table.method(values[slider])].append((table, values[slider]))
    # Le tabelle (piccole) qui, il lavoro sui pixel nella gemella (in Rust, se si può)
    shifts = [_shift_table(groups[m]) if groups[m] else None for m in (METHOD_BRIGHTEST, METHOD_MEAN, METHOD_RGB_TONE)]
    if native.rgb_float32(image):
        return native.run("tone_pixels", tone_pixels, np.ascontiguousarray(image), _LUT_START, _LUT_SCALE, *shifts)
    return tone_pixels(image, _LUT_START, _LUT_SCALE, *shifts)



def tone_pixels(image: np.ndarray, start: float, scale: float, brightest: np.ndarray | None,
                mean: np.ndarray | None, rgb: np.ndarray | None) -> np.ndarray:
    """Gemella Python di `tone_pixels` in rust/src/develop.rs. Gli spostamenti (stop) di ogni gruppo
    sui toni della tabella a passo regolare che parte da `start` (None = gruppo assente), nell'ordine
    "brightest", "mean", "rgb_tone"."""
    for shift, tone_of in ((brightest, _brightest), (mean, _mean)):
        if shift is not None:  # un fattore uguale sui tre canali, dal tono del metodo
            stops = np.log2(np.maximum(tone_of(image), np.float32(_MIN_LEVEL)) / np.float32(MIDDLE_GREY))
            image *= np.exp2(_lookup(shift, stops, start, scale))[..., None]
            del stops
    if rgb is not None:
        image = _rgb_tone(image, rgb, start, scale)
    return image


_brightest, _darkest = channel_max, channel_min


def _mean(image: np.ndarray) -> np.ndarray:
    return (image[..., 0] + image[..., 1] + image[..., 2]) * np.float32(1.0 / 3.0)


def _shift_table(shifts: list) -> np.ndarray:
    """Spostamento (stop) sui toni di _SHIFT_LUT: la somma degli spostamenti delle tabelle,
    resa monotona."""
    total = _SHIFT_LUT.astype(np.float64)
    for table, value in shifts:
        total = total + table.shift(value, _SHIFT_LUT)
    # Sommando due curve monotone il risultato può tornare indietro di poco: un tono più
    # chiaro deve restare più chiaro.
    total = np.maximum.accumulate(total)
    return total - _SHIFT_LUT


def _lookup(shift: np.ndarray, stops: np.ndarray, start: float = _LUT_START, scale: float = _LUT_SCALE) -> np.ndarray:
    """Lo spostamento nei toni `stops`, interpolato in linea retta sulla tabella; fuori dalla
    tabella resta quello dell'estremo. Posizione in float64: in float32 sbaglierebbe l'ultima
    cifra della frazione sulle 4096 caselle. Un tono NaN dà IndexError (posizione non valida)."""
    points = len(shift)
    position = (stops.astype(np.float64) - start) * scale
    np.clip(position, 0.0, points - 1, out=position)
    index = np.minimum(position.astype(np.int32), points - 2)
    position -= index
    return (shift[index] + np.diff(shift)[index] * position).astype(np.float32)


def _rgb_tone(image: np.ndarray, shift: np.ndarray, start: float = _LUT_START, scale: float = _LUT_SCALE) -> np.ndarray:
    """Curva sul canale più alto e sul più basso, quello di mezzo alla stessa distanza relativa
    (il metodo "RGB tone" del formato DNG, come il profilo Neutro). Sui grigi è la curva."""
    def curve(channel: np.ndarray) -> np.ndarray:
        stops = np.log2(np.maximum(channel, np.float32(_MIN_LEVEL)) / np.float32(MIDDLE_GREY))
        return channel * np.exp2(_lookup(shift, stops, start, scale))

    high, low = _brightest(image), _darkest(image)
    high_t, low_t = curve(high), curve(low)
    span = high - low
    # un fattore per pixel al posto di una divisione per canale; grigi (span 0): resta low_t
    scale = np.divide(high_t - low_t, span, out=np.zeros_like(span), where=span > 0)
    image -= low[..., None]
    image *= scale[..., None]
    image += low_t[..., None]
    return image


# ---------------------------------------------------------------------------
# Vividezza e saturazione
# ---------------------------------------------------------------------------
# Ogni colore è "un grigio + uno scostamento"; tutti e due i cursori moltiplicano lo
# scostamento. Saturazione: grigio della stessa luminosità, stesso fattore per tutti i
# colori (0 = bianco e nero, 2 = il doppio). Vividezza: grigio = media
# dei tre canali e fattore dalla tabella misurata in Lightroom sulla saturazione di partenza
# (molto sui colori tenui, poco su quelli già saturi), più lo spostamento di luminosità misurato.
#
# Protezione: aumentando la saturazione un canale non scende mai sotto lo
# zero (sarebbe un colore impossibile, da tagliare): il pixel si ferma prima.
def apply_presence(image: np.ndarray, values: Mapping[str, float], tables: ToneTables | None = None) -> np.ndarray:
    # Le tabelle (piccole) qui, il lavoro sui pixel nella gemella (in Rust, se si può)
    vibrance = None
    if values["vibrance"] != 0:
        table = (tables if tables is not None else builtin_tone_tables()).vibrance
        vibrance = (table.saturation, *table.rows(values["vibrance"]))
    saturation = None if values["saturation"] == 0 else float(np.float32(1.0 + values["saturation"] / 100.0))
    weights = PROPHOTO_LUMINANCE.astype(np.float32)
    if native.rgb_float32(image):
        return native.run("presence_pixels", presence_pixels, np.ascontiguousarray(image), vibrance, saturation, weights)
    return presence_pixels(image, vibrance, saturation, weights)


def presence_pixels(image: np.ndarray, vibrance: tuple | None, saturation: float | None,
                    weights: np.ndarray) -> np.ndarray:
    """Gemella Python di `presence_pixels` in rust/src/develop.rs. `vibrance`: (griglia della
    saturazione di partenza, guadagno, spostamento in stop) o None; `saturation`: il fattore della
    Saturazione (float32) o None; `weights`: la luminanza ProPhoto in float32."""
    if vibrance is not None:
        # Vividezza: tabella misurata in Lightroom (resources/tone_sliders.json)
        # sulla saturazione di partenza del pixel; lo scostamento si allarga attorno alla MEDIA dei
        # canali, come Lightroom (sul cielo azzurro la luminanza scende, sulle foglie gialle sale),
        # poi il pixel si sposta della luminosità misurata.
        grid, gain_row, shift_row = vibrance
        brightest, darkest = _brightest(image), _darkest(image)
        saturation_now = np.clip((brightest - darkest) / np.maximum(brightest, np.float32(_MIN_LEVEL)), 0.0, 1.0)
        del brightest, darkest
        gain = np.interp(saturation_now, grid, gain_row).astype(np.float32)
        shift = np.interp(saturation_now, grid, shift_row).astype(np.float32)
        del saturation_now
        image = _scale_chroma(image, gain, _mean(image))
        image *= np.exp2(shift)[..., None]
    if saturation is not None:
        amount = np.full(image.shape[:2], saturation, dtype=np.float32)
        luminance = np.einsum("hwc,c->hw", image, weights)
        image = _scale_chroma(image, amount, luminance)
    return image


def _scale_chroma(image: np.ndarray, amount: np.ndarray, centre: np.ndarray) -> np.ndarray:
    """Ogni canale si allontana (amount > 1) o si avvicina (< 1) al grigio `centre` del pixel."""
    image -= centre[..., None]  # ora l'immagine è lo "scostamento dal grigio"

    # Limite che tiene ogni canale sopra lo zero: centro + amount × scostamento ≥ 0.
    # Si limita solo l'aumento: un pixel già fuori gamma non viene peggiorato. Se nessun pixel
    # aumenta (es. saturazione negativa) il limite non serve e non si calcola.
    grows = amount > 1.0
    if grows.any():
        negative = np.minimum(channel_min(image), np.float32(0.0))
        with np.errstate(divide="ignore", invalid="ignore"):
            limit = np.where(negative < 0, centre / -negative, np.inf)
        np.minimum(amount, np.maximum(limit, 1.0), out=amount, where=grows)
        del negative, limit
    del grows

    image *= amount[..., None]
    image += centre[..., None]
    return image


# ---------------------------------------------------------------------------
# I moduli, come li vede l'interfaccia
# ---------------------------------------------------------------------------
def _slider(id: str, label: str, xmp: str, help: str) -> Parameter:
    """Un cursore classico da -100 a +100, partenza 0, con il suo campo XMP."""
    return Parameter(id=id, label=label, minimum=-100, maximum=100, xmp=xmp, help=help)


# I campi XMP sono quelli pubblici di Camera Raw / Lightroom (documento
# vedi core/export/xmp.py). Formato del numero: intero con il segno per tutti
# ("+20", "-15", "0"), tranne la temperatura (intero senza segno, "6500") e l'esposizione
# (due decimali con il segno, "+0.50", "0.00"), come li scrive Lightroom.
# Temperatura e tinta: stessi intervalli di Lightroom per i RAW
# (2000–50000 K, tinta ±150) e il valore del campo XMP è il numero del cursore.
WHITE_BALANCE = Module(
    id="white_balance",
    label="White balance",
    panel=PANEL_BASIC,
    stage=STAGE_DEVELOPMENT,
    order=20,
    parameters=(
        Parameter(id="temperature", label="Temperature", minimum=MIN_KELVIN,
                  maximum=MAX_KELVIN, default=DEFAULT_KELVIN, step=50, unit="K",
                  xmp="crs:Temperature", xmp_format=XMP_INTEGER,
                  help="The colour of the light in kelvin, as in Lightroom. Higher makes "
                       "the photo warmer (more yellow), lower makes it cooler (more blue)."),
        Parameter(id="tint", label="Tint", minimum=-MAX_TINT, maximum=MAX_TINT,
                  default=DEFAULT_TINT, xmp="crs:Tint",
                  help="Corrects a green (left) or magenta (right) cast, as in Lightroom."),
    ),
    apply=apply_white_balance,
)

EXPOSURE = Module(
    id="exposure",
    label="Exposure",
    panel=PANEL_BASIC,
    stage=STAGE_DEVELOPMENT,
    order=30,
    parameters=(
        Parameter(id="exposure", label="Exposure", minimum=-5, maximum=5, step=0.01,
                  unit="EV", xmp="crs:Exposure2012", xmp_format=XMP_SIGNED_2_DECIMALS,
                  help="Overall brightness in stops: +1 doubles the light, -1 halves it."),
    ),
    apply=apply_exposure,
)

TONE = Module(
    id="tone",
    label="Tone",
    panel=PANEL_BASIC,
    stage=STAGE_DEVELOPMENT,
    order=40,
    parameters=(
        _slider("contrast", "Contrast", "crs:Contrast2012",
                "Spreads the tones apart (right) or brings them closer (left). "
                "Middle grey stays where it is."),
        _slider("highlights", "Highlights", "crs:Highlights2012",
                "Brightens or darkens the bright areas. Move left to bring back "
                "detail in skies and light surfaces."),
        _slider("shadows", "Shadows", "crs:Shadows2012",
                "Brightens or darkens the dark areas. Move right to open up shadows."),
        _slider("whites", "Whites", "crs:Whites2012",
                "Sets how bright the brightest tones are."),
        _slider("blacks", "Blacks", "crs:Blacks2012",
                "Sets how deep the darkest tones are."),
    ),
    apply=apply_tone,
)

PRESENCE = Module(
    id="presence",
    label="Presence",
    panel=PANEL_BASIC,
    stage=STAGE_DEVELOPMENT,
    order=50,
    parameters=(
        _slider("vibrance", "Vibrance", "crs:Vibrance",
                "Strengthens muted colours more than colours that are already "
                "strong. Gentler than Saturation."),
        _slider("saturation", "Saturation", "crs:Saturation",
                "Strengthens (right) or weakens (left) all colours equally. "
                "Fully left gives black and white."),
    ),
    apply=apply_presence,
)

MODULES = (WHITE_BALANCE, EXPOSURE, TONE, PRESENCE)
