"""Ricerca automatica del fotogramma in una scansione di negativo.

Cosa cerca: il rettangolo dell'immagine vera e propria, senza supporto, fori,
bordi della pellicola e pezzi dei fotogrammi vicini.

Come ragiona (tutto su una copia ridotta a circa 1500 pixel sul lato lungo):

1. PELLICOLA: i pixel arancioni come la base. Il supporto (nero o di plastica),
   i fori e la luce parassita non sono arancioni e restano fuori.
2. RADDRIZZAMENTO GROSSOLANO: il rettangolo più piccolo che contiene la
   pellicola dà l'inclinazione della striscia; giriamo la copia per averla dritta.
3. STRISCE DI BASE: una colonna (o una riga) è "base" se è piatta, cioè varia
   solo quanto il rumore, e ha il livello della base. Così sono gli spazi tra
   i fotogrammi e le fasce lungo i fori. Il fotogramma, anche dove è chiaro
   quanto la base, ha sempre qualche dettaglio da un capo all'altro: non è piatto.
   Il fotogramma è la fascia più lunga tra due strisce di base. Se da un lato
   non c'è una striscia ma finisce la pellicola, quel lato è TAGLIATO: il
   fotogramma continua sotto il supporto.
4. BORDI PRECISI: lungo ogni lato cerchiamo, in tanti punti, dove la luminosità
   cambia di colpo, e facciamo passare una retta per quei punti (scartando
   quelli sbagliati). Le 4 rette danno i 4 angoli: inclinazione e prospettiva
   insieme. Se i punti disegnano una curva, la sua "freccia" è la curvatura.

Va usato sul negativo lineare, prima della divisione per la base e dopo il
campo piatto (quando c'è): con la luce uniforme le strisce di base si
riconoscono meglio.

Limiti noti:
- serve la base arancione: per i negativi in bianco e nero non funziona ancora;
- se una riga intera del fotogramma è identica alla base (per esempio un cielo
  notturno nero che tocca il bordo), quella riga viene presa per base e il
  ritaglio risulta un po' più stretto.
"""

from __future__ import annotations

import json
import math
import warnings
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from importlib import resources

import cv2
import numpy as np

from camera_oscura.core import native
from camera_oscura.core.color import camera_neutral
from camera_oscura.core.film_base import FilmBase
from camera_oscura.core.film_base_auto import average_blocks, find_base_auto

ANALYSIS_LONG_SIDE = 1500  # lato lungo della copia ridotta su cui si lavora
ORANGE_TOLERANCE = 0.35  # la pellicola può essere un po' meno arancione della base (log)
# Stop sotto la base: più scuro di così è supporto, non pellicola. Le zone più dense
# di un negativo stanno di solito 3-5 stop sotto la base; il supporto 7 o più.
MAX_FILM_DENSITY = 5.5
# Fori e luce parassita: più chiari della base di almeno mezzo stop e non arancioni.
# Nessuna parte dell'immagine può essere più chiara della base (pellicola non esposta).
DIRECT_LIGHT = 0.5
HOLE_MARGIN = 3  # pixel esclusi attorno ai fori (la loro penombra)
BAND_LEVEL_TOLERANCE = 0.15  # stop: una striscia di base ha il livello della base ±0,15
FLAT_FACTOR = 2.5  # "piatta": varia meno di 2,5 volte il solo rumore
MIN_FLAT_SPREAD = 0.10  # stop: limite minimo della variazione "piatta"
OUTLIER_SIGMAS = 6.0  # un pixel è "anomalo" se si allontana più di 6 volte il rumore
MAX_OUTLIERS = 0.03  # una striscia di base ha meno del 3% di pixel anomali
MIN_BAND_WIDTH = 3  # pixel della copia ridotta: strisce più sottili non contano
MIN_FILM_COVER = 0.3  # una colonna è "pellicola" se almeno il 30% lo è
TREND_WINDOW = 0.06  # finestra dell'andamento lento della luce (frazione del lato lungo)
MIN_FRAME_FRACTION = 0.1  # il fotogramma occupa almeno il 10% del lato dell'immagine
INNER_TRIM = 0.05  # per i profili si usa il fotogramma senza il 5% sui bordi
EDGE_POINTS = 48  # punti cercati lungo ogni lato
EDGE_SEARCH = 0.03  # i bordi si cercano entro ±3% della dimensione del fotogramma
MIN_EDGE_POINTS = 12  # meno punti buoni di così: lato incerto
BEYOND_PIXELS = 2  # un bordo verso la base deve avere la base 2 pixel più in fuori
# Stop: un bordo verso il supporto cala almeno così in 5 pixel, e oltre non torna mai
# più chiaro di metà calo (fascia grigia della finestra o supporto nero, non un ramo
# scuro dentro la foto).
CUT_MIN_DROP = 1.5
# Seconda prova, solo se con 1,5 stop i punti non bastano: con un cielo
# denso al bordo il salto verso la fascia grigia della finestra del porta-strisce è solo
# di 1,0-1,4 stop. Non si usa sempre: con il bordo scuro di un soggetto, con sotto
# solo zone scure, verrebbe preso per il bordo della finestra.
CUT_MIN_DROP_WEAK = 1.0
CUT_SEARCH_FACTOR = 3  # sui lati tagliati il bordo si cerca 3 volte più all'interno
# (l'ombra del supporto è ancora pellicola, quindi la stima grossolana sta troppo in fuori)
SMOOTH_TOLERANCE = 1.5  # pixel: un punto "sta sulla curva" se è entro questa distanza
SMOOTH_FRACTION = 0.6  # un bordo è "liscio" se il 60% dei punti sta sulla curva
MIN_EDGE_STEP = 0.02  # stop per pixel: pendenza minima di un bordo
MIN_BOW_PIXELS = 0.5  # curvature più piccole (copia ridotta) sono rumore
MAX_BOW = 0.03  # curvature oltre il 3% sono quasi certamente errori di misura
# Controllo di plausibilità del fotogramma trovato. Sulle scansioni di prova i
# fotogrammi giusti hanno proporzioni tra 1,47 e 1,51 e curvature fino allo 0,35%
# (fino all'1%). Un risultato fuori da questi limiti fa pensare a una
# falsa striscia di base dentro la foto (per esempio uno sfondo chiaro e sfocato).
FILM_135_ASPECT = 1.5  # proporzioni del fotogramma 24x36
ASPECT_TOLERANCE = 0.08  # proporzioni accettate: 1,42..1,58
MAX_PLAUSIBLE_BOW = 0.015  # curvature oltre l'1,5% non sono credibili
# Una striscia si ingloba nel fotogramma solo se arriva (quasi) alla fine della pellicola
# (oltre resta al massimo il 3% del fotogramma) oppure se è troppo sottile per essere uno
# spazio vero: nel 35 mm lo spazio tra due fotogrammi e la fascia verso i fori sono circa
# il 5% del fotogramma; una falsa striscia dentro la foto è circa l'1%. Una striscia larga con oltre
# altra immagine è uno spazio vero tra due fotogrammi (per esempio 4,5%).
MAX_FILM_BEYOND_BAND = 0.03
MIN_REAL_BAND = 0.02
# Avviso "fotogramma tagliato". Sulle scansioni di prova i fotogrammi interi,
# coperti un po' dalla finestra del porta-strisce, hanno proporzioni tra 1,47 e 1,51: oltre ±0,04
# dal 3:2 il taglio è anomalo. I fotogrammi di fine striscia tagliati allo sviluppo
# stanno a 1,47-1,48: li riconosce la luce diretta oltre il bordo.
CUT_ASPECT_TOLERANCE = 0.04
# Un 6x6 non si confronta con il 3:2: vale la più vicina delle due proporzioni.
SQUARE_ASPECT = 1.0
# Pellicola che finisce su almeno 3 lati: è tenuta per i bordi, non tagliata a fine striscia.
FILM_HELD_BY_EDGES_SIDES = 3
# Pellicola vuota: se dentro il "fotogramma" trovato almeno il 75% dei pixel
# sta al livello della base (±0,15 stop), non c'è nessuna foto. Sulle scansioni di prova la
# coda d'inizio rullino (solo base) arriva al 91%; i fotogrammi veri al massimo
# al 44% (cieli chiari quasi al livello della base).
MAX_BASE_FRACTION = 0.75
FILM_END_SEARCH = 0.03  # la luce si cerca entro il 3% del fotogramma oltre il bordo
FILM_END_FRACTION = 0.5  # pellicola finita: luce in almeno metà dei punti lungo il lato

SIDES = ("top", "right", "bottom", "left")

WARN_NOT_FOUND = "frame_not_found"  # nessun fotogramma: si usa l'immagine intera
WARN_CUT = "frame_cut"  # il fotogramma è tagliato più del normale (vedi FrameDetection.warnings)
WARN_EDGE_UNCERTAIN = "frame_edge_uncertain"  # un bordo non si vede bene: posizione stimata
# La pellicola riempie il sensore (circa 1:1): bordi non visibili, nessun ritaglio
# automatico né raddrizzamento automatico; si ritaglia e si raddrizza a mano.
WARN_EDGES_NOT_VISIBLE = "frame_edges_not_visible"
# Ritaglio con il margine fisso di resources/geometry_defaults.json.
WARN_FIXED_MARGIN = "frame_fixed_margin"
# Il fotogramma trovato non è credibile (proporzioni lontane da ogni formato vero o
# troppa pellicola tolta): ritaglio scartato, si usa la scansione intera.
WARN_CROP_REJECTED = "frame_crop_rejected"
# Ritaglio trovato dal secondo tentativo (interruttore second_attempt nei dati, acceso): da controllare.
WARN_SECOND_ATTEMPT = "frame_second_attempt"
# Tutti gli avvisi sul ritaglio automatico: con un ritaglio manuale non servono
CROP_WARNINGS = (WARN_NOT_FOUND, WARN_CUT, WARN_EDGE_UNCERTAIN, WARN_EDGES_NOT_VISIBLE, WARN_FIXED_MARGIN,
                 WARN_CROP_REJECTED, WARN_SECOND_ATTEMPT)

# Scansioni circa 1:1: la pellicola riempie il sensore se nella cornice esterna
# dell'immagine (FILL_RING del lato lungo) OGNI lato ha almeno FILL_MIN_FILM di pixel di
# pellicola. Misura: nelle scansioni di prova almeno un lato è
# sempre a 0 (supporto nero, luce dei fori); nelle 1:1 il lato peggiore è a 0,71 (ombra
# della finestra del porta-strisce).
FILL_RING = 0.01
FILL_MIN_FILM = 0.5

# Extra A: una striscia di base "arriva al bordo" se comincia entro il 3% del lato dal bordo
# dell'immagine; prima può esserci l'ombra della finestra del porta-strisce (fino al 2,25%).
EDGE_BAND_REACH = 0.03

GEOMETRY_DEFAULTS_SCHEMA = 2
MAX_FILLS_SENSOR_MARGIN = 0.1
# Limiti di buon senso dei valori della regola di sicurezza: fuori da questi il file
# è rovinato e si rifiuta, non si "aggiusta".
MAX_ASPECT_TOLERANCE = 0.25
MAX_FORMAT_ASPECT = 10.0


class GeometryDefaultsError(ValueError):
    """resources/geometry_defaults.json non valido."""


@dataclass(frozen=True)
class GeometryDefaults:
    """I valori di partenza della geometria, letti da resources/geometry_defaults.json.

    fills_sensor_margin: quando la pellicola riempie il sensore (scansioni circa 1:1) il
    fotogramma è l'immagine meno questa frazione per lato (0,015 = 1,5%). Poi, come per ogni
    fotogramma, si toglie anche il margine normale (GeometrySettings.inset, 1%): in tutto
    circa il 2,5% per lato, quanto basta per la fascia chiara dell'ombra della finestra
    (fino a circa 90 px su 4000).
    format_aspects, aspect_tolerance, min_kept_film: la regola di sicurezza del ritaglio
    (vedi _crop_is_credible); i motivi dei valori sono scritti nel file.
    second_attempt: con il primo ritaglio scartato, si prova _second_candidate."""

    fills_sensor_margin: float
    format_aspects: tuple[float, ...]  # lato lungo / lato corto dei formati veri
    aspect_tolerance: float  # scarto relativo accettato dalle proporzioni di un formato
    min_kept_film: float  # frazione minima della pellicola visibile tenuta dal ritaglio
    second_attempt: bool  # interruttore del secondo tentativo


def _fraction(value, name: str, low: float, high: float, low_included: bool = True) -> float:
    """Un numero con la virgola tra low e high (estremo alto escluso), altrimenti errore."""
    ok = isinstance(value, float) and math.isfinite(value) and value < high
    ok = ok and (value >= low if low_included else value > low)
    if not ok:
        raise GeometryDefaultsError(f"{name} (da {low} a {high})")
    return value


def geometry_defaults_from_dict(data: dict) -> GeometryDefaults:
    """Controlla i valori di partenza della geometria: un valore mancante o assurdo è un
    errore (mai una soglia inventata nel codice)."""
    if not isinstance(data, dict) or data.get("schema_version") != GEOMETRY_DEFAULTS_SCHEMA:
        raise GeometryDefaultsError("schema_version")
    if set(data) - {"schema_version", "fills_sensor_margin", "crop_safety"}:
        raise GeometryDefaultsError("voce sconosciuta")
    margin = _fraction(data.get("fills_sensor_margin"), "fills_sensor_margin", 0.0, MAX_FILLS_SENSOR_MARGIN)
    safety = data.get("crop_safety")
    if not isinstance(safety, dict):
        raise GeometryDefaultsError("crop_safety")
    known = {"note", "formats_note", "formats", "aspect_tolerance", "min_kept_film",
             "second_attempt_note", "second_attempt"}
    if set(safety) - known:
        raise GeometryDefaultsError("crop_safety: voce sconosciuta")
    formats = safety.get("formats")
    if not isinstance(formats, dict) or not formats:
        raise GeometryDefaultsError("crop_safety.formats")
    aspects = []
    for name, size in formats.items():
        valid = (isinstance(size, list) and len(size) == 2
                 and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                         and math.isfinite(v) and v > 0 for v in size))
        aspect = max(size) / min(size) if valid else 0.0
        if not valid or aspect > MAX_FORMAT_ASPECT:
            raise GeometryDefaultsError(f"crop_safety.formats.{name}")
        aspects.append(aspect)
    tolerance = _fraction(safety.get("aspect_tolerance"), "crop_safety.aspect_tolerance", 0.0,
                          MAX_ASPECT_TOLERANCE, low_included=False)
    kept = _fraction(safety.get("min_kept_film"), "crop_safety.min_kept_film", 0.0, 1.0, low_included=False)
    second = safety.get("second_attempt")
    if not isinstance(second, bool):
        raise GeometryDefaultsError("crop_safety.second_attempt (true o false)")
    return GeometryDefaults(margin, tuple(aspects), tolerance, kept, second)


@lru_cache(maxsize=1)
def geometry_defaults() -> GeometryDefaults:
    """I valori di partenza della geometria (dal file incluso nell'app)."""
    path = resources.files("camera_oscura") / "resources" / "geometry_defaults.json"
    return geometry_defaults_from_dict(json.loads(path.read_text(encoding="utf-8")))


def fills_sensor_margin() -> float:
    """Il margine fisso per lato delle scansioni che riempiono il sensore (dai dati)."""
    return geometry_defaults().fills_sensor_margin


@dataclass(frozen=True)
class FrameDetection:
    """Dove sta il fotogramma nella scansione.

    Coordinate relative 0..1 (0 = bordo sinistro/alto dell'immagine, 1 = destro/basso),
    così valgono a qualunque risoluzione (anteprima o originale).
    """

    # Angoli in ordine: alto-sinistra, alto-destra, basso-destra, basso-sinistra
    # (come si vedono nella scansione). None se il fotogramma non è stato trovato.
    corners: tuple[tuple[float, float], ...] | None
    # Curvatura dei lati (alto, destra, basso, sinistra): freccia al centro del lato
    # in frazione della dimensione del fotogramma; positiva = lato gonfio verso l'esterno.
    bows: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    # Inclinazione del fotogramma in gradi (positiva = girato in senso orario).
    angle: float = 0.0
    cut_sides: tuple[str, ...] = ()  # lati coperti dal supporto (il fotogramma continua)
    uncertain_sides: tuple[str, ...] = ()  # lati con il bordo poco visibile
    # Lati tagliati dove la pellicola finisce dentro la finestra del supporto: subito
    # oltre il bordo passa la luce diretta (fine striscia tagliata allo sviluppo).
    film_end_sides: tuple[str, ...] = ()
    # Distanza delle proporzioni da quelle attese o dal quadrato, la minore (None = proporzioni non controllate).
    aspect_error: float | None = None
    # La pellicola riempie il sensore (scansioni circa 1:1): bordi e fori non si vedono.
    # Senza strisce di base visibili il fotogramma è l'immagine meno il margine fisso
    # (fixed_margin); altrimenti nessun fotogramma (corners None), ritaglio a mano.
    fills_sensor: bool = False
    fixed_margin: bool = False
    # Un fotogramma è stato trovato ma non è credibile (_crop_is_credible): corners
    # è None e nessuna correzione automatica usa i suoi bordi.
    crop_rejected: bool = False
    # Il ritaglio viene dal secondo tentativo (il primo era stato scartato)
    second_attempt: bool = False

    @property
    def found(self) -> bool:
        return self.corners is not None

    @property
    def cut_is_anomalous(self) -> bool:
        """Il taglio dei lati è fuori dal normale?

        Un supporto con la finestra copre sempre un po' i bordi del
        fotogramma: è normale e non merita un avviso. È anomalo se la pellicola
        finisce dentro la finestra, o se il fotogramma ha perso abbastanza da avere
        proporzioni diverse da quelle attese. Se la pellicola finisce su 3 o 4 lati
        è tenuta per i bordi e si vede tutta: normale. Senza controllo delle
        proporzioni ogni lato tagliato è segnalato, per prudenza.
        """
        if not self.cut_sides or len(self.film_end_sides) >= FILM_HELD_BY_EDGES_SIDES:
            return False
        if self.film_end_sides or self.aspect_error is None:
            return True
        return self.aspect_error > CUT_ASPECT_TOLERANCE

    def warnings(self) -> list[str]:
        """Codici dei problemi (l'interfaccia li traduce); vuoto = tutto a posto."""
        if self.fills_sensor:
            return [WARN_EDGES_NOT_VISIBLE] + ([WARN_FIXED_MARGIN] if self.fixed_margin else [])
        if self.crop_rejected:
            return [WARN_CROP_REJECTED]
        if not self.found:
            return [WARN_NOT_FOUND]
        found = [WARN_SECOND_ATTEMPT] if self.second_attempt else []
        if self.cut_is_anomalous:
            found.append(WARN_CUT)
        if self.uncertain_sides:
            found.append(WARN_EDGE_UNCERTAIN)
        return found

    def to_dict(self) -> dict:
        """Dizionario semplice per il JSON delle misure del rullino."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> FrameDetection:
        """L'inverso di to_dict (liste JSON → tuple); una voce sconosciuta è un errore."""
        tuples = {"bows", "cut_sides", "uncertain_sides", "film_end_sides"}
        values = {key: tuple(value) if key in tuples else value for key, value in data.items()}
        if values.get("corners") is not None:
            values["corners"] = tuple(tuple(point) for point in values["corners"])
        return cls(**values)

    def corners_px(self, width: int, height: int) -> np.ndarray:
        """Gli angoli in pixel (coordinate continue: il pixel i va da i a i+1)."""
        if self.corners is None:
            raise ValueError("Fotogramma non trovato")
        return np.array(self.corners, dtype=np.float64) * (width, height)


NOT_FOUND = FrameDetection(corners=None)
FILLS_SENSOR = FrameDetection(corners=None, fills_sensor=True)


def detect_frame(
    pixels: np.ndarray,
    xyz_to_camera: np.ndarray,
    base: FilmBase | None = None,
    expected_aspect: float | None = FILM_135_ASPECT,
) -> FrameDetection:
    """Trova il fotogramma in un negativo lineare (colori della fotocamera).

    base: il colore della base già misurato con find_base_auto(..., wide=True) sulla
        stessa scansione; se manca lo cerca da sola. Le soglie sono tarate su quella
        misura, NON sulla base precisa usata per i colori.
    expected_aspect: proporzioni attese del fotogramma (lato lungo / lato corto),
        1,5 per il 35 mm; None = nessun controllo delle proporzioni (resta quello
        della curvatura).
    """
    if base is None:
        # Misura "larga": le soglie del rilevamento sono tarate su questa
        base = find_base_auto(pixels, xyz_to_camera, wide=True).base
        if base is None:
            return NOT_FOUND
    height, width = pixels.shape[:2]
    factor = max(1, math.ceil(max(height, width) / ANALYSIS_LONG_SIDE))
    small = average_blocks(pixels, factor)

    maps = _Maps.build(small, base, xyz_to_camera)
    if maps is None:
        return NOT_FOUND

    if maps.fills_sensor:
        # Nessun bordo da cercare. Il controllo "pellicola vuota" qui non si fa: senza campo
        # piatto la vignettatura a 1:1 sposta la base fino a circa 0,8 stop.
        # Margine fisso: se nemmeno la prova delle strisce trova una striscia di base
        # su un lato, il fotogramma riempie davvero il sensore -> margine fisso dai dati.
        # Con una striscia (o tutta base) resta tutto come prima.
        if not _no_base_strip(maps):
            return FILLS_SENSOR
        m = fills_sensor_margin()
        return FrameDetection(corners=((m, m), (1 - m, m), (1 - m, 1 - m), (m, 1 - m)),
                              fills_sensor=True, fixed_margin=True)

    found = _find_frame(maps, expected_aspect)
    if found is None:
        return NOT_FOUND
    defaults = geometry_defaults()
    second_attempt = False
    if not _crop_is_credible(maps, found[0], defaults):
        # Bordi sbagliati. Se l'interruttore è acceso si prova il secondo candidato,
        # con la STESSA regola. Altrimenti niente ritaglio, e per prudenza nemmeno
        # raddrizzamento, prospettiva, curvatura o rotazione automatica, dagli stessi bordi.
        second = _second_candidate(maps) if defaults.second_attempt else None
        if second is None or not _crop_is_credible(maps, second[0], defaults):
            return FrameDetection(corners=None, crop_rejected=True)
        # I bordi del secondo candidato sono quelli veri della pellicola (non zone della foto):
        # raddrizzamento e il resto restano accesi come per un fotogramma trovato al primo colpo.
        found, second_attempt = second, True
    corners_d, bows_px, cut_sides, uncertain, film_end = found

    # Dalla copia raddrizzata alla copia ridotta originale, poi in coordinate relative.
    inverse = cv2.invertAffineTransform(maps.rotation)
    corners_small = corners_d @ inverse[:, :2].T + inverse[:, 2]
    # Il pixel i della copia ridotta copre i pixel originali da i*factor a (i+1)*factor.
    corners_rel = (corners_small + 0.5) * factor / (width, height)

    bows = _relative_bows(corners_d, bows_px)

    top = corners_small[1] - corners_small[0]
    bottom = corners_small[2] - corners_small[3]
    angle = math.degrees((math.atan2(top[1], top[0]) + math.atan2(bottom[1], bottom[0])) / 2)

    return FrameDetection(
        corners=tuple((float(x), float(y)) for x, y in corners_rel),
        bows=bows,  # type: ignore[arg-type]
        angle=angle,
        cut_sides=cut_sides,
        uncertain_sides=uncertain,
        film_end_sides=film_end,
        aspect_error=None if expected_aspect is None else min(_aspect_error(found, expected_aspect),
                                                             _aspect_error(found, SQUARE_ASPECT)),
        second_attempt=second_attempt,
    )


@dataclass
class _Maps:
    """Le mappe di lavoro, già raddrizzate (striscia di pellicola dritta)."""

    level: np.ndarray  # luminosità in stop (log2), float32
    detail_rows: np.ndarray  # luminosità meno il suo andamento lento lungo le righe
    detail_cols: np.ndarray  # luminosità meno il suo andamento lento lungo le colonne
    film: np.ndarray  # True dentro la pellicola, esclusi fori e luce diretta
    region: np.ndarray  # True dentro il contorno della pellicola
    orange: np.ndarray  # True dove il colore è arancione come la pellicola
    base_level: float  # luminosità della base in stop
    noise: float  # rumore della luminosità (deviazione standard, in stop)
    rotation: np.ndarray  # matrice 2x3: copia ridotta -> copia raddrizzata
    fills_sensor: bool = False  # pellicola su tutti i lati della cornice (circa 1:1)

    @classmethod
    def build(cls, small: np.ndarray, base: FilmBase, xyz_to_camera: np.ndarray) -> _Maps | None:
        base_rgb = np.asarray(base.rgb, dtype=np.float64)
        level = np.log2(np.maximum(small.mean(axis=2), 1e-7)).astype(np.float32)
        level = cv2.GaussianBlur(level, (0, 0), 0.7)  # toglie un po' di rumore
        base_level = math.log2(float(base_rgb.mean()))

        # "Arancione" rispetto al bianco della fotocamera, come nella base automatica.
        neutral = camera_neutral(xyz_to_camera)
        relative = small / neutral.astype(np.float32)
        orange = np.log(np.maximum(relative[..., 0], 1e-7) / np.maximum(relative[..., 2], 1e-7))
        base_relative = base_rgb / neutral
        base_orange = math.log(base_relative[0] / base_relative[2])

        is_orange = orange > base_orange - ORANGE_TOLERANCE
        film = is_orange & (level > base_level - MAX_FILM_DENSITY)
        ring = max(2, round(FILL_RING * max(film.shape)))
        fills_sensor = min(film[:ring].mean(), film[-ring:].mean(),
                           film[:, :ring].mean(), film[:, -ring:].mean()) >= FILL_MIN_FILM
        direct_light = ~is_orange & (level > base_level + DIRECT_LIGHT)
        # I bordi dei fori sono sfumati (penombra): allarghiamo un po' la zona esclusa,
        # altrimenti le righe dei fori sembrano "immagine" invece che base.
        grow = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * HOLE_MARGIN + 1, 2 * HOLE_MARGIN + 1))
        direct_light = cv2.dilate(direct_light.astype(np.uint8), grow).astype(bool)

        # La pellicola è il pezzo arancione più grande (tolti i puntini isolati del rumore).
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        film_u8 = cv2.morphologyEx(film.astype(np.uint8), cv2.MORPH_OPEN, kernel)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(film_u8, connectivity=8)
        if count < 2:
            return None
        biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        if stats[biggest, cv2.CC_STAT_AREA] < 0.02 * film.size:
            return None
        points = cv2.findNonZero((labels == biggest).astype(np.uint8))
        hull = cv2.convexHull(points)
        region = np.zeros(film.shape, dtype=np.uint8)
        cv2.fillConvexPoly(region, hull, 1)

        # Inclinazione della striscia: il lato del rettangolo minimo più vicino all'orizzontale.
        box = cv2.boxPoints(cv2.minAreaRect(hull))
        tilt = 0.0
        for i in range(4):
            dx, dy = box[(i + 1) % 4] - box[i]
            a = math.degrees(math.atan2(dy, dx))
            a = (a + 45) % 90 - 45  # riportato tra -45 e +45 gradi
            tilt = a if i == 0 or abs(a) < abs(tilt) else tilt
        h, w = level.shape
        # In OpenCV un angolo positivo gira in senso antiorario: annulla l'inclinazione oraria.
        rotation = cv2.getRotationMatrix2D((w / 2, h / 2), tilt, 1.0)

        def rotate(image: np.ndarray, nearest: bool) -> np.ndarray:
            flags = cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR
            border = cv2.BORDER_CONSTANT if nearest else cv2.BORDER_REPLICATE
            return cv2.warpAffine(image, rotation, (w, h), flags=flags, borderMode=border)

        level_d = rotate(level, nearest=False)
        region_d = rotate(region, nearest=True).astype(bool)
        # Pixel utili per le statistiche: dentro la pellicola e arancioni (la plastica
        # del supporto può stare dentro il contorno ma non è arancione), tolti la luce
        # diretta dei fori e il supporto troppo scuro.
        usable = region & film & ~direct_light
        film_d = rotate(usable.astype(np.uint8), nearest=True).astype(bool)
        orange_d = rotate(is_orange.astype(np.uint8), nearest=True).astype(bool)

        # Rumore: differenze tra pixel vicini nella pellicola (la mediana ignora i bordi veri).
        both = film_d[:, 1:] & film_d[:, :-1]
        diffs = np.abs(np.diff(level_d, axis=1))[both]
        noise = 1.4826 * float(np.median(diffs)) / math.sqrt(2) if diffs.size else 0.05

        # Il "dettaglio": luminosità meno il suo andamento lento lungo la riga (o la
        # colonna). Con la luce non uniforme anche una riga di sola base cambia
        # lentamente da un capo all'altro; togliendo l'andamento resta solo il rumore.
        window = max(15, int(TREND_WINDOW * max(h, w)))
        detail_rows = level_d - _masked_blur(level_d, film_d, (window, 1))
        detail_cols = level_d - _masked_blur(level_d, film_d, (1, window))

        return cls(level_d, detail_rows, detail_cols, film_d, region_d, orange_d, base_level, noise, rotation,
                   fills_sensor)


def _no_base_strip(maps: _Maps) -> bool:
    """Con la pellicola che riempie il sensore: nessuna striscia di base visibile? (extra A)

    Le strisce di base tra un fotogramma e l'altro stanno sui lati corti del fotogramma (a
    sinistra e a destra, se la scansione è orizzontale): lì conta ogni striscia, anche con
    un pezzo del fotogramma vicino oltre. Sui lati lunghi ci sono i bordi con i fori (già
    esclusi dalla prova della cornice): conta solo una striscia che arriva al bordo
    dell'immagine (entro EDGE_BAND_REACH). Una fascia uniforme e densa DENTRO la foto
    (per esempio una zona scura sfocata dentro la foto, righe 74-128 su 670) sembra una striscia di base ma
    non lo è.
    Nessuna fascia di immagine (tutta base) -> False."""
    runs = _find_runs(maps)
    if runs is None:
        return False
    cols, rows = runs
    h, w = maps.level.shape
    short_sides = cols if w >= h else rows
    if short_sides.start_is_band or short_sides.stop_is_band:
        return False
    for run, length in ((cols, w), (rows, h)):
        if min(run.first_band, run.last_band_gap) < EDGE_BAND_REACH * length:
            return False
    return True


def _masked_blur(image: np.ndarray, mask: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Media mobile che considera solo i pixel dove mask è vero (size = larghezza, altezza)."""
    weight = mask.astype(np.float32)
    total = cv2.blur(image * weight, size, borderType=cv2.BORDER_CONSTANT)
    count = cv2.blur(weight, size, borderType=cv2.BORDER_CONSTANT)
    return total / np.maximum(count, 1e-3)


def _frame_size(corners: np.ndarray) -> tuple[float, float]:
    """Larghezza e altezza medie del fotogramma dai suoi 4 angoli."""
    width = (np.linalg.norm(corners[1] - corners[0]) + np.linalg.norm(corners[2] - corners[3])) / 2
    height = (np.linalg.norm(corners[3] - corners[0]) + np.linalg.norm(corners[2] - corners[1])) / 2
    return float(width), float(height)


def _relative_bows(corners: np.ndarray, bows_px) -> tuple[float, float, float, float]:
    """Curvature in frazione della dimensione del fotogramma perpendicolare a ogni lato."""
    width, height = _frame_size(corners)
    sizes = (height, width, height, width)  # alto, destra, basso, sinistra
    return tuple(float(b / s) for b, s in zip(bows_px, sizes))  # type: ignore[return-value]


def _aspect_error(found, expected_aspect: float | None) -> float:
    """Quanto le proporzioni del fotogramma si allontanano da quelle attese (0 = nessun controllo)."""
    if expected_aspect is None:
        return 0.0
    width, height = _frame_size(found[0])
    return abs(max(width, height) / max(min(width, height), 1e-6) - expected_aspect)


def _crop_is_credible(maps: _Maps, corners: np.ndarray, defaults: GeometryDefaults) -> bool:
    """Regola di sicurezza del ritaglio automatico.

    Il fotogramma trovato è credibile se (1) le sue proporzioni (lato lungo / lato corto, così
    vale anche in verticale) stanno entro aspect_tolerance da quelle di almeno un formato vero,
    e (2) tiene almeno min_kept_film della pellicola visibile (il contorno della pellicola nelle
    mappe). Un ritaglio che tiene poco della pellicola con proporzioni plausibili (un quadrato
    dentro un fotogramma che riempie la scansione) nasce da false strisce di base."""
    width, height = _frame_size(corners)
    aspect = max(width, height) / max(min(width, height), 1e-6)
    if not any(abs(aspect / f - 1) <= defaults.aspect_tolerance for f in defaults.format_aspects):
        return False
    film = float(maps.region.sum())
    return film > 0 and cv2.contourArea(corners.astype(np.float32)) / film >= defaults.min_kept_film


def _second_candidate(maps: _Maps):
    """Secondo tentativo: il fotogramma dalla prima all'ultima colonna e riga di
    immagine, scavalcando le zone uniformi della foto prese per strisce di base (la causa dei
    ritagli scartati sui CineStill 01, 10, 11, 13). Stesso formato di _find_frame, o None."""
    runs = _find_runs(maps, whole=True)
    if runs is None:
        return None
    found = _refine(maps, *runs)
    return None if _only_base(maps, found[0]) else found


def _plausible(found, expected_aspect: float | None) -> bool:
    """Il fotogramma trovato è credibile? Proporzioni vicine a quelle attese e lati poco curvi."""
    bows = _relative_bows(found[0], found[1])
    if max(abs(b) for b in bows) > MAX_PLAUSIBLE_BOW:
        return False
    return _aspect_error(found, expected_aspect) <= ASPECT_TOLERANCE


def _find_frame(maps: _Maps, expected_aspect: float | None):
    """Trova il fotogramma nella copia raddrizzata.

    Restituisce (angoli 4x2 nella copia raddrizzata, curvature in pixel,
    lati tagliati, lati incerti), oppure None.

    Se il risultato non è credibile (proporzioni o curvatura), probabilmente una
    parte uniforme della foto è stata presa per una striscia di base. Allora si
    prova, un lato alla volta, a ignorare la striscia e ad arrivare fino alla fine
    della pellicola (la finestra del supporto): lì il bordo si cerca come su un lato
    tagliato. Si tiene la prova credibile con le proporzioni più giuste; se nessuna
    lo è, resta il primo risultato.

    Alla fine si guarda il contenuto: se è quasi tutto al livello della base, la
    pellicola è vuota (per esempio la coda d'inizio rullino) e non c'è un fotogramma.
    """
    runs = _find_runs(maps)
    if runs is None:
        return None
    col_run, row_run = runs
    found = _refine(maps, col_run, row_run)
    if not _plausible(found, expected_aspect):
        attempts = []
        for side in SIDES:
            merged = _merge_band(col_run, row_run, side)
            if merged is not None:
                attempt = _refine(maps, *merged)
                if _plausible(attempt, expected_aspect):
                    attempts.append(attempt)
        if attempts:
            found = min(attempts, key=lambda a: _aspect_error(a, expected_aspect))
    if _only_base(maps, found[0]):
        return None
    return found


def _only_base(maps: _Maps, corners: np.ndarray) -> bool:
    """Dentro il fotogramma c'è solo base (pellicola non esposta)?

    Si guarda la parte interna (senza il 5% sui bordi) del rettangolo contenuto nei
    4 angoli, solo i pixel di pellicola utili. Una foto vera, anche con un cielo
    chiarissimo, ha sempre zone più dense della base; la pellicola vuota no.
    """
    x0, x1 = max(corners[0][0], corners[3][0]), min(corners[1][0], corners[2][0])
    y0, y1 = max(corners[0][1], corners[1][1]), min(corners[2][1], corners[3][1])
    mx, my = INNER_TRIM * (x1 - x0), INNER_TRIM * (y1 - y0)
    h, w = maps.level.shape
    c0, c1 = max(0, int(x0 + mx)), min(w, int(x1 - mx))
    r0, r1 = max(0, int(y0 + my)), min(h, int(y1 - my))
    if c1 - c0 < 2 or r1 - r0 < 2:
        return False
    usable = maps.film[r0:r1, c0:c1]
    if usable.sum() < 0.5 * usable.size:
        return False  # quasi niente pellicola utile: il controllo non si può fare
    level = maps.level[r0:r1, c0:c1][usable]
    at_base = np.abs(level - maps.base_level) < BAND_LEVEL_TOLERANCE
    return float(at_base.mean()) >= MAX_BASE_FRACTION


def _merge_band(cols: _Run, rows: _Run, side: str) -> tuple[_Run, _Run] | None:
    """Le fasce con la striscia di base di un lato inglobata nel fotogramma.

    Il lato arriva fino alla fine della pellicola e diventa "tagliato" (il bordo si
    cerca come su un lato senza base). None se da quel lato non c'è una striscia,
    o se è una striscia larga con oltre un bel pezzo di pellicola (un altro fotogramma).
    """
    run = rows if side in ("top", "bottom") else cols
    size = run.stop - run.start

    def believable_gap(width: int, beyond: int) -> bool:
        """Sembra uno spazio vero tra fotogrammi: largo, e oltre c'è altra pellicola."""
        return width >= MIN_REAL_BAND * size and beyond > MAX_FILM_BEYOND_BAND * size

    if side in ("top", "left"):
        if not run.start_is_band:
            return None
        if believable_gap(run.band_before, (run.start - run.band_before) - run.film_start):
            return None
        run = replace(run, start=run.film_start, start_is_band=False, band_before=0)
    else:
        if not run.stop_is_band:
            return None
        if believable_gap(run.band_after, run.film_stop - (run.stop + run.band_after)):
            return None
        run = replace(run, stop=run.film_stop, stop_is_band=False, band_after=0)
    return (cols, run) if side in ("top", "bottom") else (run, rows)


def _find_runs(maps: _Maps, whole: bool = False) -> tuple[_Run, _Run] | None:
    """Le fasce grossolane del fotogramma: (colonne, righe), oppure None. whole: vedi _find_run."""
    rows = np.nonzero(maps.region.any(axis=1))[0]
    if rows.size == 0:
        return None
    r0, r1 = int(rows[0]), int(rows[-1]) + 1
    span = r1 - r0
    # Primo tentativo: la fascia centrale della pellicola (lontana da fori e bordi).
    row_range = (r0 + int(0.3 * span), r1 - int(0.3 * span))

    col_run = row_run = None
    for _ in range(2):
        col_run = _find_run(maps, axis=0, cross=row_range, span=whole)
        if col_run is None:
            return None
        row_run = _find_run(maps, axis=1, cross=_trim(col_run), span=whole)
        if row_run is None:
            return None
        row_range = _trim(row_run)
    col_run = _find_run(maps, axis=0, cross=row_range, span=whole)
    if col_run is None:
        return None

    h, w = maps.level.shape
    if (col_run.stop - col_run.start) < MIN_FRAME_FRACTION * w or (
        row_run.stop - row_run.start
    ) < MIN_FRAME_FRACTION * h:
        return None
    return col_run, row_run


@dataclass(frozen=True)
class _Run:
    """Una fascia di colonne (o righe) di immagine: da start (compreso) a stop (escluso)."""

    start: int
    stop: int
    start_is_band: bool  # prima di start c'è una striscia di base (altrimenti: tagliato)
    stop_is_band: bool
    band_before: int  # larghezza della striscia (o della pellicola) prima di start
    band_after: int
    film_start: int  # dove comincia la pellicola attorno alla fascia (strisce comprese)
    film_stop: int  # dove finisce
    # Margine fisso: distanza dal bordo dell'immagine della prima striscia di base e
    # dell'ultima (in righe o colonne; la lunghezza intera se non ce ne sono)
    first_band: int
    last_band_gap: int


def _trim(run: _Run) -> tuple[int, int]:
    """La parte interna della fascia, senza il 5% su ogni lato."""
    margin = int(INNER_TRIM * (run.stop - run.start))
    return run.start + margin, run.stop - margin


def _find_run(maps: _Maps, axis: int, cross: tuple[int, int], span: bool = False) -> _Run | None:
    """La fascia più lunga di colonne (axis=0) o righe (axis=1) che non sono base.

    cross: l'intervallo di righe (o colonne) su cui si guarda ogni colonna (o riga).
    span (secondo tentativo): dalla prima all'ultima colonna (o riga) di immagine,
    scavalcando le strisce "di base" interne (zone uniformi della foto prese per base).
    """
    start, stop = cross
    if stop - start < 4:
        return None
    if axis == 0:
        level, detail, film = (m[start:stop, :] for m in (maps.level, maps.detail_cols, maps.film))
    else:
        level, detail, film = (m[:, start:stop].T for m in (maps.level, maps.detail_rows, maps.film))

    cover = film.mean(axis=0)
    # Pixel "anomali": lontani dalla mediana più di 6 volte il rumore. Nella base
    # non ce ne sono quasi; nelle parti chiare del fotogramma restano le macchioline
    # e i dettagli, che i percentili 10-90 ignorano.
    p50, p10, middle, p90, anomalous = native.run(
        "run_stats", _run_stats, level, detail, film, OUTLIER_SIGMAS * maps.noise)
    anomalous_fraction = anomalous / np.maximum(film.sum(axis=0), 1)

    flat_limit = max(MIN_FLAT_SPREAD, FLAT_FACTOR * 2.563 * maps.noise)  # 2,563 sigma = da p10 a p90
    has_film = cover >= MIN_FILM_COVER
    with np.errstate(invalid="ignore"):
        band = (
            has_film
            & (p90 - p10 < flat_limit)
            & (anomalous_fraction < MAX_OUTLIERS)
            & (np.abs(p50 - maps.base_level) < BAND_LEVEL_TOLERANCE)
        )
    # Strisce troppo sottili non contano: sono dettagli dell'immagine.
    for a, b in _runs(band):
        if b - a < MIN_BAND_WIDTH:
            band[a:b] = False
    image = has_film & ~band

    runs = _runs(image)
    if not runs:
        return None
    a, b = (runs[0][0], runs[-1][1]) if span else max(runs, key=lambda r: r[1] - r[0])
    before = band[:a][::-1]
    after = band[b:]
    return _Run(
        start=a,
        stop=b,
        start_is_band=a > 0 and bool(band[a - 1]),
        stop_is_band=b < len(band) and bool(band[b]),
        band_before=_leading_true(before) if a > 0 and band[a - 1] else _leading_true(has_film[:a][::-1]),
        band_after=_leading_true(after) if b < len(band) and band[b] else _leading_true(has_film[b:]),
        film_start=a - _leading_true(has_film[:a][::-1]),
        film_stop=b + _leading_true(has_film[b:]),
        first_band=int(np.argmax(band)) if band.any() else len(band),
        last_band_gap=int(np.argmax(band[::-1])) if band.any() else len(band),
    )


def _run_stats(level: np.ndarray, detail: np.ndarray, film: np.ndarray, threshold: float):
    """Per ogni colonna: mediana del livello, percentili 10/50/90 del dettaglio sulla pellicola e
    quanti dettagli distano dalla mediana più di `threshold` (gemella di `run_stats`,
    rust/src/measure.rs)."""
    detail = np.where(film, detail, np.nan)
    with warnings.catch_warnings():  # colonne senza pellicola: nessun valore, va bene così
        warnings.simplefilter("ignore", RuntimeWarning)
        p50 = np.nanmedian(np.where(film, level, np.nan), axis=0)
        p10, middle, p90 = np.nanpercentile(detail, [10, 50, 90], axis=0)
        anomalous = np.nansum(np.abs(detail - middle) > threshold, axis=0)
    return p50, p10, middle, p90, anomalous


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Gli intervalli [inizio, fine) dove mask è vero."""
    padded = np.concatenate([[False], mask, [False]])
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    return [(int(edges[i]), int(edges[i + 1])) for i in range(0, len(edges), 2)]


def _leading_true(mask: np.ndarray) -> int:
    """Quanti valori veri ci sono all'inizio."""
    false = np.flatnonzero(~mask)
    return int(false[0]) if false.size else len(mask)


def _refine(maps: _Maps, cols: _Run, rows: _Run):
    """Dai profili grossolani ai bordi precisi: una curva liscia per lato."""
    frame_w, frame_h = cols.stop - cols.start, rows.stop - rows.start
    # Il confine tra due pixel interi sta a metà (coordinate dei centri dei pixel).
    coarse = {
        "top": rows.start - 0.5,
        "bottom": rows.stop - 0.5,
        "left": cols.start - 0.5,
        "right": cols.stop - 0.5,
    }
    cut = {
        "top": not rows.start_is_band,
        "bottom": not rows.stop_is_band,
        "left": not cols.start_is_band,
        "right": not cols.stop_is_band,
    }
    outward_room = {
        "top": rows.band_before,
        "bottom": rows.band_after,
        "left": cols.band_before,
        "right": cols.band_after,
    }
    along = {
        "top": (cols.start, cols.stop),
        "bottom": (cols.start, cols.stop),
        "left": (rows.start, rows.stop),
        "right": (rows.start, rows.stop),
    }

    curves = {}
    uncertain = []
    for side in SIDES:
        size = frame_h if side in ("top", "bottom") else frame_w
        inward = max(4, int(EDGE_SEARCH * size))
        if not cut[side]:
            outward = max(1, min(inward, outward_room[side] - 1))
            found = _side_edge(maps, side, coarse[side], along[side], inward, outward, to_base=True)
        else:
            # Il lato sembra tagliato. Due ipotesi:
            # A) c'è una fascia di base troppo sottile per i profili (fotogramma
            #    attaccato al bordo della pellicola): allora lungo tutto il lato c'è
            #    un bordo fotogramma->base che disegna una linea liscia;
            # B) il fotogramma finisce davvero sul supporto.
            # Vince A solo se i suoi punti stanno quasi tutti su una linea liscia
            # (i dettagli dell'immagine danno punti sparsi) e oltre c'è davvero base.
            outward = outward_room[side] + 2
            to_base = _side_edge(maps, side, coarse[side], along[side], 2 * inward, outward, to_base=True)
            to_holder = _side_edge(
                maps, side, coarse[side], along[side], CUT_SEARCH_FACTOR * inward, outward, to_base=False
            )
            if (
                to_base is not None
                and to_base.smooth
                and _is_inside(side, to_base, to_holder, along[side])
                and _base_beyond(maps, side, to_base, along[side])
            ):
                found = to_base
                cut[side] = False
            else:
                found = to_holder
        if found is None:
            uncertain.append(side)
            curves[side] = np.array([0.0, 0.0, coarse[side]])  # retta ferma sulla stima grossolana
        else:
            curves[side] = found.coeffs

    corners, bows = _corners_and_bows(curves, along)
    cut_sides = tuple(s for s in SIDES if cut[s])
    film_end = tuple(
        s
        for s in cut_sides
        if _light_beyond(maps, s, curves[s], along[s], frame_h if s in ("top", "bottom") else frame_w)
    )
    return corners, bows, cut_sides, tuple(uncertain), film_end


def _light_beyond(maps: _Maps, side: str, coeffs: np.ndarray, along, size: int) -> bool:
    """Subito oltre il bordo passa luce diretta? Vuol dire che la pellicola finisce lì.

    Luce diretta = più chiara della base di mezzo stop e non arancione (come per i fori).
    Dietro la finestra di un supporto invece c'è il nero della plastica.
    """
    horizontal = side in ("top", "bottom")
    out_sign = -1 if side in ("top", "left") else 1
    level, orange = (maps.level, maps.orange) if horizontal else (maps.level.T, maps.orange.T)
    a, b = along
    t = np.arange(a + 0.1 * (b - a), b - 0.1 * (b - a)).astype(int)
    t = t[(t >= 0) & (t < level.shape[1])]
    if t.size == 0:
        return False
    edge = np.polyval(coeffs, t)
    seen = np.zeros(t.size, dtype=bool)
    for step in range(1, max(2, int(FILM_END_SEARCH * size)) + 1):
        n = np.rint(edge + out_sign * step).astype(int)
        inside = (n >= 0) & (n < level.shape[0])
        rows, cols = n[inside], t[inside]
        light = ~orange[rows, cols] & (level[rows, cols] > maps.base_level + DIRECT_LIGHT)
        seen[np.flatnonzero(inside)[light]] = True
    return float(seen.mean()) >= FILM_END_FRACTION


@dataclass(frozen=True)
class _SideEdge:
    """Il bordo trovato lungo un lato: la curva n = c2*t² + c1*t + c0."""

    coeffs: np.ndarray  # (c2, c1, c0), come np.polyfit
    smooth: bool  # quasi tutti i punti stanno sulla curva (entro 1,5 pixel)

    def at(self, t):
        return np.polyval(self.coeffs, t)


def _side_edge(maps, side, coarse, along, inward, outward, to_base: bool) -> _SideEdge | None:
    """Cerca i punti del bordo lungo un lato e ci fa passare una curva liscia."""
    t, n = _edge_points(maps, side, coarse, along, inward, outward, to_base)
    # Verso il supporto il bordo è quello del supporto, non del fotogramma:
    # la sua curvatura non conta, si usa una retta.
    coeffs = _fit_curve(t, n, along, degrees=(2, 1) if to_base else (1,))
    if coeffs is None and not to_base:
        # Troppo pochi punti: si riprova accettando cali più deboli (cielo denso al bordo).
        t, n = _edge_points(maps, side, coarse, along, inward, outward, to_base, CUT_MIN_DROP_WEAK)
        coeffs = _fit_curve(t, n, along, degrees=(1,))
    if coeffs is None:
        return None
    close = np.abs(n - np.polyval(coeffs, t)) <= SMOOTH_TOLERANCE
    smooth = int(close.sum()) >= SMOOTH_FRACTION * EDGE_POINTS
    return _SideEdge(coeffs, smooth)


def _fit_curve(t: np.ndarray, n: np.ndarray, along, degrees=(2, 1)) -> np.ndarray | None:
    """Parabola che ignora i punti sbagliati (minimi quadrati ripetuti).

    Se la parabola viene troppo curva (oltre MAX_BOW) è quasi certamente un
    errore di misura: si usa una retta. None se i punti buoni sono troppo pochi.
    """
    if t.size < MIN_EDGE_POINTS:
        return None
    length = along[1] - along[0]
    for degree in degrees:
        keep = np.ones(t.size, dtype=bool)
        for _ in range(5):
            coeffs = np.polyfit(t[keep], n[keep], degree)
            residual = n - np.polyval(coeffs, t)
            mad = 1.4826 * float(np.median(np.abs(residual[keep])))
            new_keep = np.abs(residual) <= max(1.0, 3 * mad)
            if new_keep.sum() < MIN_EDGE_POINTS:
                return None
            if np.array_equal(new_keep, keep):
                break
            keep = new_keep
        coeffs = np.polyfit(t[keep], n[keep], degree)
        if degree == 1:
            return np.concatenate([[0.0], coeffs])
        sag = abs(coeffs[0]) * length**2 / 4  # freccia della parabola sul lato
        if sag <= MAX_BOW * length:
            return coeffs
    return None  # non si arriva mai qui: con la retta si esce prima


def _is_inside(side: str, first: _SideEdge, second: _SideEdge | None, along) -> bool:
    """Il primo bordo sta più all'interno del fotogramma del secondo?"""
    if second is None:
        return True
    middle = (along[0] + along[1]) / 2
    out_sign = -1 if side in ("top", "left") else 1
    return (first.at(middle) - second.at(middle)) * out_sign < 0


def _base_beyond(maps: _Maps, side: str, edge: _SideEdge, along) -> bool:
    """Appena fuori dal bordo (1-2 pixel) c'è base: arancione, al livello della base?"""
    horizontal = side in ("top", "bottom")
    out_sign = -1 if side in ("top", "left") else 1
    a, b = along
    t = np.arange(a + 0.1 * (b - a), b - 0.1 * (b - a)).astype(int)
    n = np.rint(edge.at(t) + out_sign * 1.5).astype(int)
    level, orange = (maps.level, maps.orange) if horizontal else (maps.level.T, maps.orange.T)
    inside = (n >= 0) & (n < level.shape[0])
    if inside.sum() < 0.5 * t.size:
        return False
    rows, cols = n[inside], t[inside]
    near_base = abs(float(np.median(level[rows, cols])) - maps.base_level) < 2 * BAND_LEVEL_TOLERANCE
    return near_base and float(orange[rows, cols].mean()) > 0.7


def _edge_points(maps, side, coarse, along, inward, outward, to_base, min_drop=CUT_MIN_DROP):
    """Cerca il bordo in tanti punti lungo un lato.

    min_drop: calo minimo (stop) di un bordo verso il supporto; se è più basso di
    CUT_MIN_DROP è la "seconda prova", con i controlli in più.

    Restituisce le posizioni lungo il lato (t) e la posizione del bordo (n)
    nei punti dove il bordo si vede bene.
    """
    weak = min_drop < CUT_MIN_DROP
    level = maps.level if side in ("top", "bottom") else maps.level.T
    # Direzione verso l'esterno: -1 per alto/sinistra, +1 per basso/destra.
    out_sign = -1 if side in ("top", "left") else 1
    # Andando verso l'esterno la base è più chiara del fotogramma, il supporto più scuro.
    expected = 1.0 if to_base else -1.0

    a, b = along
    length = b - a
    t_values = np.linspace(a + 0.04 * length, b - 0.04 * length, EDGE_POINTS)
    half = max(1, int(0.92 * length / EDGE_POINTS / 2))
    center = int(round(coarse + 0.5))
    if out_sign < 0:
        lo, hi = center - outward, center + inward
    else:
        lo, hi = center - inward, center + outward
    lo, hi = max(0, lo), min(level.shape[0], hi)
    if hi - lo < 3:
        return np.empty(0), np.empty(0)
    # Il profilo si legge con qualche pixel in più per lato: servono per i controlli.
    extra = BEYOND_PIXELS + 1
    read_lo, read_hi = max(0, lo - extra), min(level.shape[0], hi + extra)

    # Il rumore della media su (2*half+1) pixel e quello della sua pendenza.
    profile_noise = maps.noise / math.sqrt(2 * half + 1)
    min_step = max(MIN_EDGE_STEP, 4 * profile_noise / math.sqrt(2))

    ts, ns = [], []
    for t in t_values:
        c0, c1 = max(0, int(t) - half), min(level.shape[1], int(t) + half + 1)
        profile = level[read_lo:read_hi, c0:c1].mean(axis=1, dtype=np.float64)
        slope = np.gradient(profile) * out_sign * expected  # positivo = il cambio atteso
        # Nel supporto nero il rumore crea salti finti: lì non si cerca.
        film_inner = profile > maps.base_level - MAX_FILM_DENSITY
        film = film_inner & np.roll(film_inner, 1) & np.roll(film_inner, -1)

        def acceptable(k: int) -> bool:
            if not (slope[k] >= min_step and slope[k] >= slope[k - 1] and slope[k] >= slope[k + 1]):
                return False
            if not to_base:
                # Verso il supporto (o la sua ombra): un calo forte che dura.
                before, after = k - 2 * out_sign, k + 3 * out_sign
                if not (0 <= before < len(profile) and 0 <= after < len(profile)):
                    return False
                drop = profile[before] - profile[after]
                if not weak:
                    return bool(film[k]) and drop >= min_drop
                # Seconda prova. Basta che sia pellicola il lato interno: un
                # fotogramma chiaro che finisce di colpo sul nero cala di 5-6 stop in 2
                # pixel, e il pixel del salto è già "supporto" (capita sul lato alto di un cielo denso).
                # Con un calo debole serve la conferma che duri: oltre non si torna più
                # chiari di metà calo (un ramo scuro dentro la foto ha di nuovo cielo dopo).
                if not (film_inner[before] and drop >= min_drop):
                    return False
                beyond = profile[after:] if out_sign > 0 else profile[: after + 1]
                return float(beyond.max()) <= profile[before] - drop / 2
            if not film[k]:
                return False
            # Un bordo fotogramma->base ha la base appena fuori.
            beyond = k + BEYOND_PIXELS * out_sign
            return (
                0 <= beyond < len(profile)
                and abs(profile[beyond] - maps.base_level) < 2 * BAND_LEVEL_TOLERANCE
            )

        first, last = lo - read_lo, hi - read_lo
        peaks = [k for k in range(max(1, first), min(last, len(slope) - 1)) if acceptable(k)]
        if not peaks:
            continue
        # Verso la base si prende il salto PIÙ ESTERNO: più all'interno ci sono i
        # dettagli dell'immagine, che a volte danno salti più forti.
        # Verso il supporto si prende il calo PIÙ INTERNO: più in fuori ci sono
        # l'ombra del supporto e i riflessi sul suo bordo.
        outermost = min(peaks) if out_sign < 0 else max(peaks)
        innermost = max(peaks) if out_sign < 0 else min(peaks)
        k = outermost if to_base else innermost
        # Posizione al decimo di pixel con una parabola sui tre valori attorno al picco.
        # Con un gradino netto tra i pixel j-1 e j la parabola dà j-0,5: il confine.
        y0, y1, y2 = slope[k - 1], slope[k], slope[k + 1]
        denom = y0 - 2 * y1 + y2
        offset = 0.5 * (y0 - y2) / denom if denom < 0 else 0.0
        ts.append(t)
        ns.append(read_lo + k + offset)
    return np.array(ts), np.array(ns)


def _corners_and_bows(curves: dict, along: dict):
    """Gli angoli e la curvatura dei lati.

    Gli angoli stanno dove si incontrano le curve: li troviamo con le corde
    (la retta tra le due estremità di ogni curva), ripetendo finché si fermano.
    La curvatura di un lato è la distanza tra la curva e la sua corda a metà lato.
    """

    def chord(side, t0, t1):
        n0, n1 = np.polyval(curves[side], t0), np.polyval(curves[side], t1)
        slope = (n1 - n0) / (t1 - t0)
        return float(n0 - slope * t0), float(slope)

    ranges = dict(along)
    lines = {side: chord(side, *ranges[side]) for side in SIDES}
    for _ in range(8):
        corners = _corners(lines)
        ranges = {
            "top": (corners[0][0], corners[1][0]),
            "bottom": (corners[3][0], corners[2][0]),
            "left": (corners[0][1], corners[3][1]),
            "right": (corners[1][1], corners[2][1]),
        }
        lines = {side: chord(side, *ranges[side]) for side in SIDES}
    corners = _corners(lines)

    bows = []
    for side in SIDES:
        t0, t1 = ranges[side]
        middle = (t0 + t1) / 2
        a, b = lines[side]
        out_sign = -1 if side in ("top", "left") else 1
        bow = (float(np.polyval(curves[side], middle)) - (a + b * middle)) * out_sign
        bows.append(bow if abs(bow) >= MIN_BOW_PIXELS else 0.0)
    return corners, tuple(bows)


def _corners(lines: dict) -> np.ndarray:
    """I 4 angoli dove si incontrano le rette (alto-sx, alto-dx, basso-dx, basso-sx).

    Lati alto/basso: y = a + b*x. Lati sinistro/destro: x = a + b*y.
    """

    def meet(horizontal, vertical):
        a, b = horizontal
        c, d = vertical
        y = (a + b * c) / (1 - b * d)
        return (c + d * y, y)

    return np.array(
        [
            meet(lines["top"], lines["left"]),
            meet(lines["top"], lines["right"]),
            meet(lines["bottom"], lines["right"]),
            meet(lines["bottom"], lines["left"]),
        ],
        dtype=np.float64,
    )
