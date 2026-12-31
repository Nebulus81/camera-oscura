"""Una ricetta, più uscite: dalla scansione al file (DNG, TIFF, JPEG) o all'anteprima.

L'idea in parole semplici
-------------------------
Il lavoro si divide in due fasi:

1. CONVERSIONE — dal negativo al positivo lineare, il nostro "sensore": campo
   piatto, geometria, divisione per la base, livelli (rullino o fotogramma),
   inversione, profilo pellicola, passaggio a ProPhoto lineare e i moduli di
   regolazione di conversione (bilanciamento canali). Va SEMPRE nei pixel.
2. SVILUPPO — l'esposizione di base, i cursori del pannello Base (temperatura,
   esposizione, toni...) e il profilo di resa (Neutro), in quest'ordine.
   Nei JPEG, nei TIFF e nell'anteprima va nei pixel; nel DNG diventa METADATI
   (BaselineExposure, campi XMP, profilo incorporato) e i pixel restano quelli della
   conversione, come in un RAW.

Esposizione di base
----------------------------------
Con i livelli del rullino il bianco è la luce più forte di tutto il rullino, quindi il
positivo è scuro (la mediana dei fotogrammi è circa 2 stop sotto il grigio medio). Come la
BaselineExposure di una fotocamera, un'esposizione UGUALE per tutto il rullino lo riporta
alla luminosità giusta: è scelta in modo che la densità mediana del rullino, dopo il profilo
di resa, diventi il grigio medio (EXPOSURE_TARGET). In Lightroom il cursore Esposizione
resta a 0; le differenze tra i fotogrammi restano come in un RAW. Senza i livelli del
rullino (spunta tolta) si usa la mediana del fotogramma.

Quale fase va dove, per ogni destinazione, è la tabella ROUTES qui sotto: aggiungere
una destinazione è una riga. Quale modulo appartiene a quale fase, e in quale campo
XMP si scrive, lo dichiara ogni modulo nel registro (core/adjustments/registry.py):
aggiungere un cursore non richiede di toccare questo file.

Uso:

    scan = Scan(pixels, info.xyz_to_camera, detection, base, flat=flat, roll=roll)
    settings = Settings(profile, adjustments={"exposure": 0.5})
    dng = render(scan, settings, DEST_DNG)        # pixel della conversione + campi XMP
    jpeg = render(scan, settings, DEST_JPEG)      # tutto nei pixel, nessun campo XMP

Per l'anteprima (cursori mossi tante volte) conviene convertire una volta sola:

    converted = convert(scan, settings)
    preview = develop(converted.pixels, settings, DEST_PREVIEW)

Geometria
------------------------
Prospettiva e curvatura sono conversione: sempre nei pixel. Ritaglio, raddrizzamento,
rotazione e Rifletti sono sviluppo e seguono la stessa riga di ROUTES:
- nei pixel (JPEG, TIFF, anteprima): con la spunta "solo fotogramma"
  (Settings.frame_only) il fotogramma ritagliato e raddrizzato, come prima; senza, la
  scansione intera corretta da prospettiva e curvatura, girata e riflessa, bordi compresi;
- nei metadati (DNG): i pixel sono SEMPRE la scansione intera corretta (bordi veri), e
  ritaglio, raddrizzamento, rotazione e Rifletti vanno in Rendered.framing (tag
  Orientation e campi crs:Crop*, core/geometry/framing.py), annullabili in Lightroom.
Per questo la conversione dipende dalla destinazione: convert(scan, settings, DEST_DNG).
Livelli del fotogramma ed esposizione di base si misurano sempre sul solo fotogramma
(i bordi e il supporto falserebbero le misure).

Ritaglio manuale
--------------------------
Prende il posto del ritaglio automatico nei pixel e nei metadati, e le luci si misurano lì
dentro. NON cambia i colori: livelli ed esposizione di base si misurano come se non ci fosse.
Fa eccezione il fotogramma che il rilevamento non trova o scarta, ma con il ritaglio che c'era
all'ultima misura del rullino (Scan.measured_crop): i colori cambiano solo rimisurando.

Fotogramma non trovato e nessun ritaglio
----------------------------------------
Livelli, esposizione di base e margine delle luci si misurano sulla parte CENTRALE della
scansione (CENTER, se Scan.center_levels). Su tutta la scansione comanda il supporto nero,
che invertito è la luce più forte: la foto diventa azzurra e nel DNG scende così in basso
che nei 16 bit le restano poche decine di livelli (a chiazze in Lightroom).

Luci oltre il bianco
-------------------------------
Il positivo non ha tagli: le luci possono superare il bianco (1), ma i 16 bit del DNG
arrivano solo fino a 1. Per il DNG i pixel si dividono per 2^k (k stop interi: divisione
esatta, reversibile bit per bit) e la BaselineExposure cresce di k: Lightroom vede la
stessa foto con le luci dentro il file. k è il minimo che lascia fuori al massimo
LOST_BUDGET_PERCENT dei pixel del FOTOGRAMMA (il rettangolo del ritaglio, mai i bordi:
il supporto nero invertito è bianco pieno). Non si usa il massimo: in ogni fotogramma
qualche granello di polvere arriva al tetto dell'inversione (circa 20 volte il bianco) e
costerebbe 5 bit a tutta la foto. Ogni stop di margine costa un bit nelle ombre.
La stessa misura dà la stima delle luci in due numeri (Converted.highlights), uguale per
tutte le destinazioni.

Cosa NON fa: scrivere i file (core/export/), cercare fotogramma e base (si fanno prima, una
volta per rullino: core/roll_batch.py, measure_roll).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

import numpy as np

from camera_oscura.core import adjustments
from camera_oscura.core.adjustments import STAGE_CONVERSION, STAGE_DEVELOPMENT, STAGES
from camera_oscura.core.color import PROPHOTO_LUMINANCE, apply_matrix, balanced_camera_to_prophoto, channel_max
from camera_oscura.core.film_base import FilmBase, divide_by_base
from camera_oscura.core.film_profiles import FilmProfile, apply_film_color
from camera_oscura.core.flat_field import FlatField, apply_flat_field
from camera_oscura.core.geometry import (
    FrameDetection,
    Framing,
    GeometryPlan,
    GeometrySettings,
    ManualCrop,
    apply_canvas,
    apply_geometry,
    framing_from_plan,
    plan_canvas,
    plan_geometry,
    turn_and_flip,
)
from camera_oscura.core.inversion import Levels, invert
from camera_oscura.core import highlight_shoulder
from camera_oscura.core.rendering_profiles import (
    MIDDLE_GREY,
    RenderingProfile,
    default_rendering_profile,
)
from camera_oscura.core.roll_analysis import RollAnalysis, choose_levels, median_density

# Destinazioni
DEST_DNG = "dng"
DEST_TIFF = "tiff"
DEST_JPEG = "jpeg"
DEST_PREVIEW = "preview"

# Dove finisce una fase
PIXELS = "pixels"
METADATA = "metadata"

# ---------------------------------------------------------------------------
# La tabella: per ogni destinazione, dove va ogni fase.
# ---------------------------------------------------------------------------
# La geometria segue le stesse righe: prospettiva e curvatura con la conversione, ritaglio,
# raddrizzamento, rotazione e Rifletti con lo sviluppo.
ROUTES: dict[str, dict[str, str]] = {
    #               conversione                sviluppo
    DEST_DNG:     {STAGE_CONVERSION: PIXELS, STAGE_DEVELOPMENT: METADATA},
    DEST_TIFF:    {STAGE_CONVERSION: PIXELS, STAGE_DEVELOPMENT: PIXELS},
    DEST_JPEG:    {STAGE_CONVERSION: PIXELS, STAGE_DEVELOPMENT: PIXELS},
    # L'anteprima mostra il risultato finale, come lo vedrà Lightroom.
    DEST_PREVIEW: {STAGE_CONVERSION: PIXELS, STAGE_DEVELOPMENT: PIXELS},
}

ERR_UNKNOWN_DESTINATION = "unknown_destination"

# La densità mediana del rullino, dopo esposizione di base e profilo di resa, diventa
# questo valore lineare (il grigio medio), come in Lightroom.
EXPOSURE_TARGET = MIDDLE_GREY

# Percentuale massima dei pixel del fotogramma che può restare oltre il massimo
# del DNG (polvere e punti neri del negativo, bianchi comunque). Scelta di partenza.
LOST_BUDGET_PERCENT = 0.01
# Fotogramma non trovato: la parte della scansione su cui si misura (centrata, stessa quota sui
# due lati). Sulle scansioni provate tra 70% e 90% il risultato è quasi lo stesso.
CENTER = ManualCrop(0.5, 0.5, 0.8, 0.8)
# Stop di margine in più per le luci che stanno fuori dalla parte centrale
CENTER_EXTRA_HEADROOM = 1
# Campione per misurare le luci: circa un milione di pixel del fotogramma
_SAMPLE_PIXELS = 1_000_000


def _check_routes() -> None:
    """La tabella deve dire dove va OGNI fase, e la conversione è sempre nei pixel."""
    for destination, route in ROUTES.items():
        if set(route) != set(STAGES) or route[STAGE_CONVERSION] != PIXELS:
            raise ValueError(f"Tabella ROUTES sbagliata per {destination}")
        if any(where not in (PIXELS, METADATA) for where in route.values()):
            raise ValueError(f"Tabella ROUTES sbagliata per {destination}")


_check_routes()


@dataclass(frozen=True)
class Scan:
    """Una scansione e ciò che si è già misurato su di lei (una volta per file).

    - pixels: il RAW lineare (core/raw_io.py), colori della fotocamera; non si tocca mai.
    - detection: il fotogramma, cercato sulla scansione NON corretta
      (core/flat_field.py); None = non trovato, si usa tutta la scansione.
    - base: la base pellicola misurata sulla scansione come verrà convertita (cioè
      corretta dal campo piatto, se il campo piatto si usa): della sessione,
      automatica o da file.
    - flat: la forma della luce della sessione (campo piatto), se c'è.
    - roll: l'analisi del rullino, se c'è.
    - measured_crop: il ritaglio manuale usato dalla misura del rullino al posto del
      fotogramma non trovato; mai quello che l'utente sta cambiando.
    - center_levels: fotogramma non trovato e senza ritaglio, si misura sulla parte centrale.
      Falso nei rullini misurati prima: restano com'erano fino alla rimisura.
    """

    pixels: np.ndarray
    xyz_to_camera: np.ndarray
    detection: FrameDetection | None
    base: FilmBase
    flat: FlatField | None = None
    roll: RollAnalysis | None = None
    measured_crop: ManualCrop | None = None
    center_levels: bool = False


@dataclass(frozen=True)
class Settings:
    """La "ricetta" di una foto: una sola struttura per tutte le uscite."""

    profile: FilmProfile
    adjustments: Mapping[str, float] = field(default_factory=dict)  # {id cursore: valore}
    geometry: GeometrySettings = field(default_factory=GeometrySettings)
    use_flat_field: bool = True  # spunta del campo piatto (usata solo se c'è)
    use_roll_levels: bool = True  # spunta dell'analisi del rullino
    # Profilo di resa: il Neutro; None = nessuna curva (positivo lineare)
    rendering_profile: RenderingProfile | None = field(default_factory=default_rendering_profile)
    # Spunta unica "solo fotogramma" per tutti i formati. Tolta = si esporta
    # tutta la scansione, bordi compresi. Nel DNG i bordi ci sono sempre: la spunta decide
    # solo se il ritaglio (annullabile in Lightroom) è attivo.
    frame_only: bool = True


@dataclass(frozen=True)
class Converted:
    """Il risultato della conversione: il positivo lineare ProPhoto e i livelli usati."""

    # altezza x larghezza x 3, float32, nero 0, bianco 1, nessun taglio sopra. Nel DNG
    # divisi per 2^highlights.headroom_stops: bianco = 2^-k, luci entro 1.
    pixels: np.ndarray
    levels: Levels
    # Esposizione di base in stop (uguale per il rullino); nel DNG comprende i k stop della
    # scala delle luci (è il valore del tag BaselineExposure).
    baseline_exposure: float = 0.0
    # Solo se la geometria di sviluppo va nei metadati (DNG): ritaglio, raddrizzamento,
    # rotazione e Rifletti da scrivere nel file. None = già nei pixel.
    framing: Framing | None = None
    # Le luci del solo fotogramma; None solo se costruito a mano
    highlights: HighlightStats | None = None


@dataclass(frozen=True)
class Rendered:
    """Ciò che va scritto in un file (o mostrato)."""

    destination: str
    pixels: np.ndarray  # ProPhoto lineare; i limiti 0..1 li mette chi scrive JPEG/anteprima
    xmp: dict[str, float]  # campi XMP dello sviluppo (vuoto se lo sviluppo è nei pixel)
    # Da scrivere nei metadati (DNG): tag BaselineExposure e profilo incorporato.
    # Se lo sviluppo è nei pixel sono già applicati: 0 e None.
    baseline_exposure: float = 0.0
    rendering_profile: RenderingProfile | None = None
    # Ritaglio, raddrizzamento, rotazione e Rifletti da scrivere (DNG); None se
    # sono già nei pixel.
    framing: Framing | None = None


def convert(scan: Scan, settings: Settings, destination: str = DEST_PREVIEW) -> Converted:
    """La conversione: dal negativo al positivo lineare ProPhoto. Sempre nei pixel.

    La destinazione decide solo la geometria: per l'anteprima, i JPEG e i TIFF
    con "solo fotogramma" il fotogramma ritagliato come prima; per il DNG (e senza la
    spunta) la scansione intera corretta da prospettiva e curvatura."""
    _check_destination(destination)
    pixels, plan = _corrected(scan, settings)
    height, width = pixels.shape[:2]
    framing_in_pixels = ROUTES[destination][STAGE_DEVELOPMENT] == PIXELS
    framing = None
    is_frame = framing_in_pixels and settings.frame_only  # l'uscita è il solo fotogramma
    measure_geometry = _measure_geometry(scan, settings)
    frame = None  # il fotogramma su cui si misurano livelli e mediana, se servono
    if is_frame:
        divided = divide_by_base(apply_geometry(pixels, plan), scan.base)  # come prima
        if measure_geometry == settings.geometry:
            frame = divided
    else:
        whole = _whole_scan(pixels, scan, settings)
        if framing_in_pixels:
            whole = turn_and_flip(whole, plan)  # tutta la scansione, girata e riflessa
        else:
            framing = framing_from_plan(plan, width, height, settings.frame_only)
        divided = divide_by_base(whole, scan.base)
        del whole
    if frame is None and _measures_the_frame(scan, settings):  # senza i livelli del rullino
        measure_plan = plan_geometry(scan.detection, measure_geometry, width, height)
        frame = divide_by_base(apply_geometry(pixels, measure_plan), scan.base)
    del pixels
    levels = choose_levels(frame, scan.roll, use_roll_levels=settings.use_roll_levels)
    profile = settings.profile
    exposure = baseline_exposure(frame, scan.roll, levels, settings, scan.xyz_to_camera)
    del frame
    positive = apply_film_color(invert(divided, levels, film_gamma=profile.film_gamma), profile)
    del divided
    prophoto = apply_matrix(positive, balanced_camera_to_prophoto(scan.xyz_to_camera))
    del positive
    np.maximum(prophoto, 0.0, out=prophoto)  # sotto il nero c'è solo rumore: lo azzeriamo
    # I moduli di regolazione della fase "conversione" (es. bilanciamento canali)
    prophoto = adjustments.apply(prophoto, settings.adjustments, stage=STAGE_CONVERSION)
    # Luci del solo fotogramma, poi la scala del DNG
    if is_frame:
        step = _sample_step(prophoto.shape[0] * prophoto.shape[1])
        top = channel_max(prophoto[::step, ::step]).ravel()
    else:
        top = _frame_top(prophoto, plan, framing_in_pixels)
    highlights = _highlight_stats(top, exposure)
    if measure_geometry.manual_crop is CENTER and settings.geometry.manual_crop is None:
        # Mai più margine che su tutta la scansione: senza bordi neri la scala resta quella
        center = _center_top(prophoto)
        k = _highlight_stats(center, exposure).headroom_stops + CENTER_EXTRA_HEADROOM
        highlights = _highlight_stats(center, exposure, min(k, highlights.headroom_stops))
    if not framing_in_pixels and highlights.headroom_stops:
        k = highlights.headroom_stops
        prophoto *= np.float32(2.0**-k)  # potenza di 2: esatta
        exposure += k
    return Converted(pixels=prophoto, levels=levels, baseline_exposure=exposure, framing=framing,
                     highlights=highlights)


# Colore della base nel "prima" (ProPhoto lineare): un arancione tipico della maschera C-41.
# Solo per guardare: i colori nativi della fotocamera sotto il LED, senza un bilanciamento
# sulla luce (che non misuriamo), facevano sembrare il negativo verdastro.
NEGATIVE_BASE_COLOR = (0.70, 0.33, 0.12)


def negative_view(scan: Scan, settings: Settings) -> np.ndarray:
    """Il negativo per il confronto prima/dopo dello Sviluppo: stessa geometria e
    stesso campo piatto della conversione verso l'anteprima (stesse dimensioni, si sovrappone
    pixel per pixel al positivo), NON invertito. Ogni canale diviso per la base della sessione
    (come nella conversione) e moltiplicato per NEGATIVE_BASE_COLOR: la base appare arancione,
    le zone dense più scure. ProPhoto lineare 0..1; NON è una misura di colore."""
    pixels, plan = _corrected(scan, settings)
    if settings.frame_only:
        framed = apply_geometry(pixels, plan)
    else:
        framed = turn_and_flip(_whole_scan(pixels, scan, settings), plan)
    del pixels
    gains = np.array(NEGATIVE_BASE_COLOR, np.float32) / np.array(scan.base.rgb, np.float32)
    return np.clip(framed * gains, 0.0, 1.0).astype(np.float32)


def _corrected(scan: Scan, settings: Settings) -> tuple[np.ndarray, GeometryPlan]:
    """La scansione corretta dal campo piatto (una copia, se c'è e la spunta è accesa; se no
    la scansione stessa, da non modificare) e il piano della geometria per le sue dimensioni."""
    pixels = scan.pixels
    if scan.flat is not None and settings.use_flat_field:
        pixels = apply_flat_field(pixels, scan.flat)  # restituisce una copia
    height, width = pixels.shape[:2]
    return pixels, plan_geometry(scan.detection, settings.geometry, width, height)


def _whole_scan(pixels: np.ndarray, scan: Scan, settings: Settings) -> np.ndarray:
    """La scansione intera corretta da prospettiva e curvatura (bordi compresi)."""
    height, width = pixels.shape[:2]
    return apply_canvas(pixels, plan_canvas(scan.detection, settings.geometry, width, height))


def _frame_top(image: np.ndarray, plan: GeometryPlan, turned: bool) -> np.ndarray:
    """Il canale più alto dei pixel del fotogramma (il rettangolo del ritaglio) in
    un'immagine con la scansione intera corretta (girata e riflessa se `turned`), su un
    campione di circa un milione di pixel."""
    if turned:  # si torna al verso della scansione (viste, nessuna copia)
        if plan.flip:
            image = image[:, ::-1]
        image = np.rot90(image, k=plan.quarter_turns)
    step = _sample_step(plan.sample_size[0] * plan.sample_size[1])
    ys, xs = np.mgrid[0:image.shape[0]:step, 0:image.shape[1]:step]
    # Centro dei pixel nel sistema del rettangolo (ruotato di frame_angle + delta)
    angle = plan.frame_angle + plan.delta
    dx = xs + 0.5 - plan.frame_center[0]
    dy = ys + 0.5 - plan.frame_center[1]
    u = np.cos(angle) * dx + np.sin(angle) * dy
    v = -np.sin(angle) * dx + np.cos(angle) * dy
    inside = (np.abs(u) < plan.sample_size[0] / 2) & (np.abs(v) < plan.sample_size[1] / 2)
    return channel_max(image[::step, ::step])[inside]


def _center_top(image: np.ndarray) -> np.ndarray:
    """Il canale più alto dei pixel della parte centrale (CENTER) della scansione intera.
    Centrata e con la stessa quota sui due lati: rotazione e Rifletti non la cambiano."""
    height, width = image.shape[:2]
    y, x = round(height * (1 - CENTER.height) / 2), round(width * (1 - CENTER.width) / 2)
    part = image[y:height - y, x:width - x]
    step = _sample_step(part.shape[0] * part.shape[1])
    return channel_max(part[::step, ::step]).ravel()


def _measure_geometry(scan: Scan, settings: Settings) -> GeometrySettings:
    """La geometria del fotogramma su cui si misurano i livelli: senza il ritaglio manuale
    dell'utente, così ritagliare non cambia i colori."""
    found = scan.detection is not None and scan.detection.found
    unfound = scan.measured_crop or (CENTER if scan.center_levels else None)
    return replace(settings.geometry, manual_crop=None if found else unfound)


def _measures_the_frame(scan: Scan, settings: Settings) -> bool:
    """Servono misure sul fotogramma? Sì, se livelli o mediana non vengono dal rullino."""
    roll = scan.roll
    from_roll = settings.use_roll_levels and roll is not None and roll.levels is not None
    return not (from_roll and roll.median is not None)


def baseline_exposure(divided: np.ndarray, roll: RollAnalysis | None, levels: Levels,
                      settings: Settings, xyz_to_camera: np.ndarray) -> float:
    """L'esposizione di base in stop: porta la densità mediana del rullino (o del
    fotogramma, senza i livelli del rullino) al grigio medio dopo il profilo di resa.

    La mediana (R, G, B) passa per la stessa catena dei pixel (inversione, profilo
    pellicola, ProPhoto) e se ne prende la LUMINANZA: la mediana di un rullino Kodak Gold 200 è
    calda (foglie gialle) e il solo verde la darebbe 0,18 stop più scura di come appare."""
    use_roll = settings.use_roll_levels and roll is not None and roll.levels == levels
    median = roll.median if use_roll and roll.median is not None else median_density(divided)
    luminance = median_luminance(median, levels, settings.profile, xyz_to_camera)
    if not luminance > 0:
        return 0.0
    profile = settings.rendering_profile
    target = profile.inverse(EXPOSURE_TARGET) if profile is not None else EXPOSURE_TARGET
    return float(np.log2(target / luminance))


def median_luminance(median: tuple[float, float, float], levels: Levels, film: FilmProfile,
                     xyz_to_camera: np.ndarray) -> float:
    """Luminanza (ProPhoto lineare) del positivo di una densità (R, G, B), con la stessa
    catena della conversione."""
    transmission = np.power(10.0, -np.array(median, dtype=np.float32)).reshape(1, 1, 3)
    positive = apply_film_color(invert(transmission, levels, film_gamma=film.film_gamma), film)
    prophoto = apply_matrix(positive.astype(np.float32), balanced_camera_to_prophoto(xyz_to_camera))
    return float(np.maximum(prophoto[0, 0], 0.0) @ PROPHOTO_LUMINANCE)


def develop(converted: np.ndarray, settings: Settings, destination: str,
            baseline_exposure: float = 0.0, framing: Framing | None = None,
            region: tuple[int, int] | None = None) -> Rendered:
    """Lo sviluppo, nei pixel o nei metadati secondo la tabella ROUTES.

    `converted` è il positivo della conversione (Converted.pixels), `baseline_exposure`
    la sua esposizione di base (Converted.baseline_exposure), `framing` la geometria da
    scrivere nei metadati (Converted.framing, solo DNG); il positivo non viene
    modificato. Per il DNG i pixel restituiti sono proprio quelli (nessuna copia).
    `region` (prima riga, righe totali): `converted` è una striscia di un'immagine più grande
    (anteprima a strisce); serve alla grana, che dipende dall'immagine intera.

    Nei pixel, in ordine: esposizione di base, cursori di sviluppo, profilo di resa
    (come Lightroom: l'esposizione prima, la curva del profilo alla fine). Le luci sopra il
    bianco non si tagliano: passano per la spalla misurata in Lightroom
    (core/highlight_shoulder.py) prima della curva."""
    _check_destination(destination)
    profile = settings.rendering_profile
    if ROUTES[destination][STAGE_DEVELOPMENT] == METADATA:
        return Rendered(destination, converted, adjustments.xmp_values(settings.adjustments),
                        baseline_exposure=baseline_exposure, rendering_profile=profile,
                        framing=framing)
    pixels = converted
    if baseline_exposure != 0.0:
        pixels = converted * np.float32(2.0**baseline_exposure)
    pixels = adjustments.apply(pixels, settings.adjustments, stage=STAGE_DEVELOPMENT, region=region)
    if profile is not None:
        # La spalla delle luci come Lightroom, solo nei pixel: il DNG non cambia
        pixels = profile.apply(pixels, highlights=highlight_shoulder.compress)
    return Rendered(destination, pixels, {})


def render(scan: Scan, settings: Settings, destination: str) -> Rendered:
    """Conversione + sviluppo per una destinazione (DEST_DNG, DEST_JPEG...)."""
    # Controlli prima della conversione, che è la parte lenta
    _check_destination(destination)
    adjustments.check(settings.adjustments)
    converted = convert(scan, settings, destination)
    return develop(converted.pixels, settings, destination, converted.baseline_exposure,
                   converted.framing)


@dataclass(frozen=True)
class HighlightStats:
    """Le luci del fotogramma in due numeri (percentuali di pixel, canale più alto), più
    la scala del DNG:
    - recoverable: sopra il bianco della curva dopo l'esposizione di base, ma nel file.
      Non sono bruciate: Lightroom le comprime con la sua spalla e il cursore Luci le
      recupera (su una foto con luci forti: 5,1%, e Lightroom ne mostra lo 0,5% al massimo);
    - lost: oltre il massimo del DNG anche dopo la scala: perse davvero (al massimo
      LOST_BUDGET_PERCENT, di solito polvere);
    - headroom_stops: k, gli stop di margine del DNG (pixel / 2^k, BaselineExposure + k).
    Misurate SOLO sul fotogramma, uguali in tutte le destinazioni."""

    recoverable_percent: float
    lost_percent: float
    headroom_stops: int = 0


def highlight_stats(converted: Converted) -> HighlightStats:
    """La stima delle luci di una conversione (Converted.highlights, solo fotogramma).
    Per un Converted costruito a mano si misura su tutti i suoi pixel."""
    if converted.highlights is not None:
        return converted.highlights
    pixels = converted.pixels
    step = _sample_step(pixels.shape[0] * pixels.shape[1])
    return _highlight_stats(channel_max(pixels[::step, ::step]).ravel(), converted.baseline_exposure)


def _sample_step(area: float) -> int:
    return max(1, int(np.sqrt(area / _SAMPLE_PIXELS)))


def _highlight_stats(top: np.ndarray, exposure: float, headroom: int | None = None) -> HighlightStats:
    """Scala e stima delle luci dal canale più alto dei pixel del fotogramma (`top`, nella
    scala della conversione: bianco 1) e dall'esposizione di base. `headroom`: gli stop di
    margine, se già decisi."""
    if top.size == 0:
        return HighlightStats(0.0, 0.0, 0)
    if headroom is None:
        peak = float(np.percentile(top, 100 - LOST_BUDGET_PERCENT))
        headroom = max(0, math.ceil(math.log2(peak))) if peak > 1.0 else 0
    lost = top > np.float32(2.0**headroom)
    above_white = top * np.float32(2.0**exposure) > 1.0
    return HighlightStats(
        recoverable_percent=100 * float((above_white & ~lost).mean()),
        lost_percent=100 * float(lost.mean()),
        headroom_stops=headroom,
    )


def _check_destination(destination: str) -> None:
    if destination not in ROUTES:
        raise ValueError(f"{ERR_UNKNOWN_DESTINATION}: {destination}")
