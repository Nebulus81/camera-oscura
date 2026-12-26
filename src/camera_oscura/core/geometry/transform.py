"""Applicazione della geometria al fotogramma.

Dal fotogramma trovato (detection.py) e dalle impostazioni dell'utente si
ottiene un "piano" (GeometryPlan): per ogni pixel dell'immagine finale dice
da quale punto della scansione va preso. Poi apply_geometry lo esegue.

In ordine, cosa succede:
1. RITAGLIO: si tiene solo il fotogramma, con un piccolo margine verso
   l'interno (inset) per non lasciare un filo di bordo.
2. PROSPETTIVA: il fotogramma visto un po' di traverso (un trapezio) torna
   un rettangolo.
3. CURVATURA: i lati curvi (pellicola non piatta, distorsione dell'obiettivo)
   tornano dritti.
4. RADDRIZZAMENTO: l'inclinazione si annulla; l'utente può aggiungere un
   angolo a mano. Dopo una rotazione l'immagine si restringe quanto basta
   per non mostrare angoli vuoti.
5. ROTAZIONE a passi di 90° e RIFLETTI (specchio orizzontale), sempre esatte,
   senza ricampionare.

Ogni correzione automatica ha la sua spunta in GeometrySettings. Con tutte
le correzioni spente (o senza fotogramma trovato) e nessun angolo a mano,
l'immagine esce identica.

RITAGLIO MANUALE (GeometrySettings.manual_crop): prende il posto di ritaglio
automatico, raddrizzamento, angolo a mano e margine, che non agiscono; prospettiva e
curvatura restano, come nella scansione intera del DNG (CanvasPlan).

Coordinate: "continue", cioè il pixel i va da i a i+1 e il suo centro sta in i+0,5.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, fields, replace

import cv2
import numpy as np

from camera_oscura.core import native
from camera_oscura.core.geometry.detection import FrameDetection
from camera_oscura.core.geometry.manual_crop import MAX_CROP_ANGLE, ManualCrop

MAX_ANGLE = 45.0  # gradi: raddrizzamento manuale massimo
MAX_INSET = 0.1  # margine massimo verso l'interno (10% per lato)
DEFAULT_INSET = 0.01  # 1% per lato: nasconde il bordo leggermente sfumato del fotogramma
STRIP_ROWS = 256  # righe ricampionate per volta (limita la memoria sulle immagini grandi)
PORTRAIT_RATIO = 1.05  # "verticale" se l'altezza supera la larghezza di almeno il 5%


@dataclass(frozen=True)
class GeometrySettings:
    """Le impostazioni di geometria di un fotogramma (salvate nel JSON delle modifiche)."""

    # Correzioni automatiche, ognuna con la sua spunta
    crop: bool = True  # trova e ritaglia il fotogramma
    straighten: bool = True  # raddrizza l'inclinazione
    perspective: bool = True  # corregge il trapezio
    curvature: bool = True  # raddrizza i lati curvi
    auto_rotate: bool = True  # fotogramma verticale nella scansione -> in orizzontale

    # Regolazioni manuali
    rotation: int = 0  # quarti di giro in senso orario (0, 1, 2, 3)
    flip: bool = False  # Rifletti: specchio orizzontale (scansione dal lato emulsione)
    angle: float = 0.0  # raddrizzamento a mano, gradi; positivo = gira in senso orario
    inset: float = DEFAULT_INSET  # margine tolto dentro il bordo del fotogramma (per lato)
    # Ritaglio dell'utente; None = quello automatico
    manual_crop: ManualCrop | None = None

    def __post_init__(self) -> None:
        if self.rotation not in (0, 1, 2, 3):
            raise ValueError(f"La rotazione va da 0 a 3 quarti di giro: {self.rotation}")
        if not -MAX_ANGLE <= self.angle <= MAX_ANGLE:
            raise ValueError(f"L'angolo va da -{MAX_ANGLE} a {MAX_ANGLE} gradi: {self.angle}")
        if not 0.0 <= self.inset <= MAX_INSET:
            raise ValueError(f"Il margine va da 0 a {MAX_INSET}: {self.inset}")

    def turned(self, quarter_turns: int) -> GeometrySettings:
        """Girata come si vede: +1 = un quarto di giro a destra. Rifletti viene DOPO la rotazione,
        quindi su una foto riflessa lo stesso giro si ottiene con la rotazione opposta."""
        return replace(self, rotation=(self.rotation + (-quarter_turns if self.flip else quarter_turns)) % 4)

    def to_dict(self) -> dict:
        data = asdict(self)
        if self.manual_crop is None:  # le modifiche senza ritaglio manuale si scrivono come prima
            del data["manual_crop"]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> GeometrySettings:
        """Legge le impostazioni; le voci mancanti prendono il valore di partenza."""
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Impostazioni di geometria sconosciute: {sorted(unknown)}")
        crop = data.get("manual_crop")
        return cls(**{**data, "manual_crop": None if crop is None else ManualCrop.from_dict(crop)})


@dataclass(frozen=True)
class GeometryPlan:
    """Il piano: dimensioni dell'immagine finale e da dove si prende ogni pixel."""

    width: int  # dimensioni PRIMA della rotazione a 90°
    height: int
    quarter_turns: int  # quarti di giro in senso orario, applicati alla fine
    flip: bool  # specchio orizzontale, applicato dopo la rotazione
    homography: np.ndarray  # 3x3: quadrato unitario (u, v) -> scansione (pixel)
    frame_size: tuple[float, float]  # larghezza e altezza del fotogramma raddrizzato (pixel)
    sample_size: tuple[float, float]  # dimensioni della zona campionata (pixel del fotogramma)
    delta: float  # rotazione della zona campionata nel fotogramma raddrizzato (radianti)
    bows: tuple[float, float, float, float]  # curvature (alto, destra, basso, sinistra)
    # Dove sta il fotogramma raddrizzato nella scansione corretta da prospettiva e
    # curvatura (CanvasPlan): centro in pixel e inclinazione (radianti, positiva = senso
    # orario). Senza fotogramma: il centro dell'immagine e 0.
    frame_center: tuple[float, float] = (0.0, 0.0)
    frame_angle: float = 0.0
    # Ritaglio manuale: la parte della scansione intera corretta che diventa
    # l'immagine; se c'è, i punti vengono da qui.
    canvas: CanvasPlan | None = None

    @property
    def output_size(self) -> tuple[int, int]:
        """Larghezza e altezza dell'immagine finale (dopo la rotazione a 90°)."""
        if self.quarter_turns % 2:
            return self.height, self.width
        return self.width, self.height

    def source_points(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Da punti dell'immagine finale (prima di rotazione e Rifletti) ai punti della scansione."""
        if self.canvas is not None:
            return self.canvas.source_points(x, y)
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        frame_w, frame_h = self.frame_size
        sample_w, sample_h = self.sample_size
        # 1. Nella zona campionata: centro, scala (quasi 1) e rotazione delta.
        dx = (x - self.width / 2) * (sample_w / self.width)
        dy = (y - self.height / 2) * (sample_h / self.height)
        cos, sin = math.cos(self.delta), math.sin(self.delta)
        px = frame_w / 2 + cos * dx - sin * dy
        py = frame_h / 2 + sin * dx + cos * dy
        # 2. Coordinate del fotogramma da 0 a 1.
        u, v = px / frame_w, py / frame_h
        # 3. Curvatura: i lati seguono le curve misurate, mescolate verso il centro.
        top, right, bottom, left = self.bows
        if any(self.bows):
            arch_u, arch_v = 4 * u * (1 - u), 4 * v * (1 - v)
            u, v = (
                u + (1 - u) * (-left * arch_v) + u * (right * arch_v),
                v + (1 - v) * (-top * arch_u) + v * (bottom * arch_u),
            )
        # 4. Prospettiva: dal quadrato unitario al quadrilatero del fotogramma.
        h = self.homography
        w = h[2, 0] * u + h[2, 1] * v + h[2, 2]
        sx = (h[0, 0] * u + h[0, 1] * v + h[0, 2]) / w
        sy = (h[1, 0] * u + h[1, 1] * v + h[1, 2]) / w
        return sx, sy

    def pure_crop(self) -> tuple[int, int] | None:
        """Se il piano è un semplice ritaglio (niente ricampionamento), l'angolo
        in alto a sinistra nella scansione; altrimenti None."""
        if any(self.bows):
            return None
        corners_x = np.array([0.0, self.width, 0.0, self.width])
        corners_y = np.array([0.0, 0.0, self.height, self.height])
        sx, sy = self.source_points(corners_x, corners_y)
        expected_x = sx[0] + corners_x
        expected_y = sy[0] + corners_y
        if np.max(np.abs(sx - expected_x)) > 0.01 or np.max(np.abs(sy - expected_y)) > 0.01:
            return None
        return int(round(sx[0])), int(round(sy[0]))


def plan_geometry(
    detection: FrameDetection | None,
    settings: GeometrySettings,
    width: int,
    height: int,
) -> GeometryPlan:
    """Prepara il piano per un'immagine di width x height pixel (qualunque risoluzione)."""
    if settings.manual_crop is not None:
        return _plan_manual(detection, settings, width, height)
    found = detection is not None and detection.found
    use_frame = settings.crop and found

    if use_frame:
        quad = detection.corners_px(width, height)
        bows = detection.bows if settings.curvature else (0.0, 0.0, 0.0, 0.0)
        if not settings.perspective:
            quad = _rectangle_like(quad)
        inset = settings.inset
    else:
        # Niente ritaglio: si lavora sull'immagine intera.
        quad = np.array([(0, 0), (width, 0), (width, height), (0, height)], dtype=np.float64)
        bows = (0.0, 0.0, 0.0, 0.0)
        inset = 0.0

    frame_w, frame_h = _quad_size(quad)
    quad_angle = _quad_angle(quad)

    # Inclinazione da annullare: quella del fotogramma (se il raddrizzamento è
    # attivo), meno l'angolo scelto a mano.
    measured = 0.0
    if settings.straighten and found:
        measured = quad_angle if use_frame else _quad_angle(detection.corners_px(width, height))
    target = math.radians(measured - settings.angle)
    delta = target - math.radians(quad_angle)
    if abs(delta) < 1e-9:
        delta = 0.0

    inner_w, inner_h = frame_w * (1 - 2 * inset), frame_h * (1 - 2 * inset)
    scale = _fit_scale(inner_w, inner_h, delta)
    sample_w, sample_h = inner_w * scale, inner_h * scale
    out_w, out_h = max(1, int(round(sample_w))), max(1, int(round(sample_h)))

    return GeometryPlan(
        width=out_w,
        height=out_h,
        quarter_turns=_quarter_turns(detection, settings, width, height),
        flip=settings.flip,
        homography=_unit_homography(quad),
        frame_size=(frame_w, frame_h),
        sample_size=(sample_w, sample_h),
        delta=delta,
        bows=tuple(float(b) for b in bows),  # type: ignore[arg-type]
        frame_center=(float(quad[:, 0].mean()), float(quad[:, 1].mean())),
        frame_angle=math.radians(quad_angle),
    )


def _quarter_turns(detection: FrameDetection | None, settings: GeometrySettings, width: int, height: int) -> int:
    turns = settings.rotation
    if settings.auto_rotate and detection is not None and detection.found:
        det_w, det_h = _quad_size(detection.corners_px(width, height))
        if det_h > det_w * PORTRAIT_RATIO:
            turns += 1  # fotogramma verticale nella scansione: lo mettiamo in orizzontale
    return turns % 4


def _plan_manual(detection: FrameDetection | None, settings: GeometrySettings, width: int, height: int
                 ) -> GeometryPlan:
    """Il piano con il ritaglio manuale: un rettangolo della scansione intera corretta."""
    crop = settings.manual_crop.fitted(width, height)
    angle = math.radians(crop.angle)
    cx, cy = crop.x * width, crop.y * height
    if angle == 0.0:  # sui pixel interi: se non c'è altro da correggere è una copia esatta
        out_w = min(width, max(1, round(crop.width * width)))
        out_h = min(height, max(1, round(crop.height * height)))
        cx = min(max(round(cx - out_w / 2), 0), width - out_w) + out_w / 2
        cy = min(max(round(cy - out_h / 2), 0), height - out_h) + out_h / 2
    else:  # per difetto: mai un pixel oltre il rettangolo
        out_w, out_h = max(1, int(crop.width * width)), max(1, int(crop.height * height))

    whole = plan_canvas(detection, settings, width, height)
    if whole.is_identity:
        quad = np.array([(0, 0), (width, 0), (width, height), (0, height)], dtype=np.float64)
        whole = CanvasPlan(width, height, _unit_homography(quad), center=(width / 2, height / 2),
                           frame_size=(float(width), float(height)))
    # Il ritaglio è la stessa scansione corretta vista da un altro sistema di assi: basta
    # spostare e girare il rettangolo del fotogramma, i calcoli (anche in Rust) sono gli stessi.
    cos, sin = math.cos(angle), math.sin(angle)
    dx, dy = cx - whole.center[0], cy - whole.center[1]
    canvas = replace(whole, width=out_w, height=out_h, angle=whole.angle - angle,
                     center=(out_w / 2 - (cos * dx + sin * dy), out_h / 2 - (-sin * dx + cos * dy)))
    return GeometryPlan(
        width=out_w, height=out_h, quarter_turns=_quarter_turns(detection, settings, width, height),
        flip=settings.flip, homography=canvas.homography, frame_size=canvas.frame_size,
        sample_size=(float(out_w), float(out_h)), delta=0.0, bows=canvas.bows,
        frame_center=(cx, cy), frame_angle=angle, canvas=canvas)


def automatic_crop(detection: FrameDetection | None, settings: GeometrySettings, width: int, height: int
                   ) -> ManualCrop:
    """Il ritaglio automatico come ritaglio manuale: il punto di partenza dell'utente. Senza
    fotogramma trovato, la scansione intera."""
    plan = plan_geometry(detection, replace(settings, crop=True, manual_crop=None), width, height)
    angle = math.degrees(plan.frame_angle + plan.delta)
    return ManualCrop(plan.frame_center[0] / width, plan.frame_center[1] / height,
                      plan.sample_size[0] / width, plan.sample_size[1] / height,
                      min(max(angle, -MAX_CROP_ANGLE), MAX_CROP_ANGLE)).fitted(width, height)


def apply_geometry(pixels: np.ndarray, plan: GeometryPlan) -> np.ndarray:
    """Esegue il piano. Funziona su qualunque immagine altezza x larghezza x canali.

    Se il piano è un semplice ritaglio l'uscita può condividere la memoria con
    l'entrata (nessuna copia): non va modificata sul posto.
    """
    height, width = pixels.shape[:2]
    corner = plan.pure_crop()
    if corner is not None:
        x0, y0 = corner
        if 0 <= x0 and 0 <= y0 and x0 + plan.width <= width and y0 + plan.height <= height:
            out = pixels[y0 : y0 + plan.height, x0 : x0 + plan.width]
            return turn_and_flip(out, plan)

    out = np.empty((plan.height, plan.width) + pixels.shape[2:], dtype=pixels.dtype)
    if plan.canvas is not None:  # come la scansione intera del DNG, bordi compresi
        _remap_strips(pixels, out, plan.canvas, cv2.BORDER_REPLICATE)
    else:
        _remap_strips(pixels, out, plan, cv2.BORDER_CONSTANT)
    return turn_and_flip(out, plan)


def transform(
    pixels: np.ndarray, detection: FrameDetection | None, settings: GeometrySettings
) -> np.ndarray:
    """Scorciatoia: piano + applicazione in un colpo solo."""
    plan = plan_geometry(detection, settings, pixels.shape[1], pixels.shape[0])
    return apply_geometry(pixels, plan)


# ---------------------------------------------------------------------------
# Prospettiva e curvatura sull'INTERA scansione, bordi compresi
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CanvasPlan:
    """Il piano per la scansione intera corretta da prospettiva e curvatura.

    È ciò che va nei pixel del DNG: stesse dimensioni e stesse coordinate della scansione,
    bordi della pellicola e supporto compresi. Il fotogramma diventa il rettangolo più
    simile al quadrilatero trovato (stesso centro, stessa inclinazione, stesse dimensioni
    medie): prospettiva e curvatura spariscono, ma l'inclinazione RESTA, perché il
    raddrizzamento nel DNG è un metadato (crs:CropAngle, core/geometry/framing.py).
    Fuori dal fotogramma la stessa correzione prosegue: la prospettiva continua da sola,
    la curvatura resta quella del lato più vicino (così i bordi seguono il fotogramma).
    """

    width: int
    height: int
    homography: np.ndarray | None  # quadrato unitario (u, v) -> scansione; None = identità
    center: tuple[float, float] = (0.0, 0.0)  # centro del rettangolo del fotogramma
    angle: float = 0.0  # inclinazione del rettangolo (radianti, positiva = senso orario)
    frame_size: tuple[float, float] = (1.0, 1.0)
    bows: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    @property
    def is_identity(self) -> bool:
        return self.homography is None

    def source_points(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Da punti della scansione corretta ai punti della scansione originale."""
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        if self.homography is None:
            return x, y
        # 1. Nel rettangolo del fotogramma: coordinate (u, v), 0..1 dentro il fotogramma.
        frame_w, frame_h = self.frame_size
        cos, sin = math.cos(self.angle), math.sin(self.angle)
        dx, dy = x - self.center[0], y - self.center[1]
        u = 0.5 + (cos * dx + sin * dy) / frame_w
        v = 0.5 + (-sin * dx + cos * dy) / frame_h
        # 2. Curvatura, come in GeometryPlan; fuori dal fotogramma resta quella del bordo.
        if any(self.bows):
            top, right, bottom, left = self.bows
            uc, vc = np.clip(u, 0.0, 1.0), np.clip(v, 0.0, 1.0)
            arch_u, arch_v = 4 * uc * (1 - uc), 4 * vc * (1 - vc)
            u, v = (
                u + (1 - uc) * (-left * arch_v) + uc * (right * arch_v),
                v + (1 - vc) * (-top * arch_u) + vc * (bottom * arch_u),
            )
        # 3. Prospettiva: dal quadrato unitario al quadrilatero trovato.
        h = self.homography
        w = h[2, 0] * u + h[2, 1] * v + h[2, 2]
        return (h[0, 0] * u + h[0, 1] * v + h[0, 2]) / w, (h[1, 0] * u + h[1, 1] * v + h[1, 2]) / w


def plan_canvas(
    detection: FrameDetection | None,
    settings: GeometrySettings,
    width: int,
    height: int,
) -> CanvasPlan:
    """Il piano della scansione intera corretta (stesse dimensioni: width x height).

    Senza fotogramma, con la spunta del ritaglio tolta e nessun ritaglio manuale (non c'è un
    fotogramma da correggere) o con prospettiva e curvatura spente, è l'identità: nessun
    ricampionamento, pixel identici alla scansione."""
    found = detection is not None and detection.found
    if not (found and (settings.crop or settings.manual_crop is not None)):
        return CanvasPlan(width, height, None)
    quad = detection.corners_px(width, height)
    bows = tuple(float(b) for b in detection.bows) if settings.curvature else (0.0, 0.0, 0.0, 0.0)
    rectangle = _rectangle_like(quad)
    if not settings.perspective:
        if not any(bows):
            return CanvasPlan(width, height, None)
        quad = rectangle
    center = rectangle.mean(axis=0)
    return CanvasPlan(
        width=width,
        height=height,
        homography=_unit_homography(quad),
        center=(float(center[0]), float(center[1])),
        angle=math.radians(_quad_angle(rectangle)),
        frame_size=_quad_size(rectangle),
        bows=bows,  # type: ignore[arg-type]
    )


def apply_canvas(pixels: np.ndarray, plan: CanvasPlan) -> np.ndarray:
    """Esegue il piano della scansione intera. Se è l'identità restituisce `pixels` stesso
    (nessuna copia: non va modificato sul posto). Oltre i bordi della scansione si ripete
    l'ultimo pixel: uno zero diventerebbe un bianco abbagliante dopo l'inversione."""
    height, width = pixels.shape[:2]
    if plan.is_identity:
        return pixels
    if (width, height) != (plan.width, plan.height):
        raise ValueError("Il piano è stato preparato per un'immagine di altre dimensioni")
    out = np.empty_like(pixels)
    _remap_strips(pixels, out, plan, cv2.BORDER_REPLICATE)
    return out


def _remap_strips(pixels: np.ndarray, out: np.ndarray, plan: GeometryPlan | CanvasPlan, border: int) -> None:
    """Riempie `out` campionando `pixels` (cubico) nei punti dati da `plan.source_points(x, y)`
    per i centri dei pixel di `out`, STRIP_ROWS righe per volta (memoria limitata). Le mappe
    di una striscia vengono da `remap_maps` (in Rust, se si può)."""
    height, width = out.shape[:2]
    name = "frame_maps" if isinstance(plan, GeometryPlan) else "canvas_maps"
    for start in range(0, height, STRIP_ROWS):
        stop = min(height, start + STRIP_ROWS)
        map_x, map_y = native.run(name, remap_maps, plan, width, start, stop)
        out[start:stop] = cv2.remap(
            pixels, map_x, map_y, interpolation=cv2.INTER_CUBIC, borderMode=border, borderValue=0,
        ).reshape(out[start:stop].shape)
    # L'interpolazione cubica può scendere appena sotto zero vicino ai bordi netti:
    # la luce negativa non esiste, quindi la fermiamo a zero (sopra, nessun limite).
    np.maximum(out, 0, out=out)


def remap_maps(plan: GeometryPlan | CanvasPlan, width: int, start: int, stop: int) -> tuple[np.ndarray, np.ndarray]:
    """Gemella Python di `frame_maps` / `canvas_maps` in rust/src/convert.rs: per i
    centri dei pixel delle righe start..stop (larghezza `width`) i punti della scansione da
    campionare, float32, nel sistema di OpenCV (centro del pixel i in i, non in i+0,5)."""
    # Una riga di x e una colonna di y al posto delle griglie intere: i conti sono
    # per punto, quindi gli stessi valori.
    xs = (np.arange(width, dtype=np.float64) + 0.5)[None, :]
    ys = (np.arange(start, stop, dtype=np.float64) + 0.5)[:, None]
    sx, sy = np.broadcast_arrays(*plan.source_points(xs, ys))
    return (sx - 0.5).astype(np.float32), (sy - 0.5).astype(np.float32)


def _unit_homography(quad: np.ndarray) -> np.ndarray:
    """L'omografia 3x3 che porta il quadrato unitario (u, v) sul quadrilatero `quad`."""
    unit = np.array([(0, 0), (1, 0), (1, 1), (0, 1)], dtype=np.float32)
    return cv2.getPerspectiveTransform(unit, quad.astype(np.float32)).astype(np.float64)


def turn_and_flip(image: np.ndarray, plan: GeometryPlan) -> np.ndarray:
    """Rotazione di un quarto di giro alla volta (senso orario) e Rifletti del piano: esatte, senza ricampionare
    (anche per le uscite senza "solo fotogramma")."""
    if plan.quarter_turns:
        image = np.rot90(image, k=-plan.quarter_turns)  # k negativo = senso orario
    if plan.flip:
        image = image[:, ::-1]
    return image


def _quad_size(quad: np.ndarray) -> tuple[float, float]:
    """Larghezza e altezza medie di un quadrilatero (alto-sx, alto-dx, basso-dx, basso-sx)."""
    width = (np.linalg.norm(quad[1] - quad[0]) + np.linalg.norm(quad[2] - quad[3])) / 2
    height = (np.linalg.norm(quad[3] - quad[0]) + np.linalg.norm(quad[2] - quad[1])) / 2
    return float(width), float(height)


def _quad_angle(quad: np.ndarray) -> float:
    """Inclinazione media dei 4 lati, in gradi (positiva = girato in senso orario)."""

    def direction(a, b):
        return math.atan2(b[1] - a[1], b[0] - a[0])

    angles = [
        direction(quad[0], quad[1]),  # alto
        direction(quad[3], quad[2]),  # basso
        direction(quad[0], quad[3]) - math.pi / 2,  # sinistra (verticale -> orizzontale)
        direction(quad[1], quad[2]) - math.pi / 2,  # destra
    ]
    return math.degrees(sum(angles) / 4)


def _rectangle_like(quad: np.ndarray) -> np.ndarray:
    """Il rettangolo (ruotato) più simile al quadrilatero: stesso centro,
    stessa inclinazione media, stesse dimensioni medie. Serve quando la
    correzione della prospettiva è spenta."""
    center = quad.mean(axis=0)
    width, height = _quad_size(quad)
    angle = math.radians(_quad_angle(quad))
    cos, sin = math.cos(angle), math.sin(angle)
    offsets = np.array([(-1, -1), (1, -1), (1, 1), (-1, 1)], dtype=np.float64) * (width / 2, height / 2)
    rotated = offsets @ np.array([[cos, sin], [-sin, cos]])
    return center + rotated


def _fit_scale(width: float, height: float, angle: float) -> float:
    """Di quanto rimpicciolire un rettangolo width x height ruotato di angle
    perché stia tutto dentro il rettangolo originale (niente angoli vuoti)."""
    cos, sin = abs(math.cos(angle)), abs(math.sin(angle))
    return min(1.0, width / (width * cos + height * sin), height / (width * sin + height * cos))
