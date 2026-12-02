"""Ritaglio, raddrizzamento, rotazione e Rifletti come METADATI del DNG.

L'idea in parole semplici
-------------------------
Nel DNG i pixel sono l'intera scansione (bordi veri compresi), corretta solo da
prospettiva e curvatura (transform.CanvasPlan). Tutto il resto della geometria diventa
istruzioni per Lightroom, che si possono cambiare o annullare come per un RAW:

- ROTAZIONE a 90° e RIFLETTI -> tag Orientation (274) del DNG, valori 1–8 dello standard
  TIFF/EXIF (2, 4, 5, 7 = specchiati);
- "SOLO FOTOGRAMMA" (ritaglio) e RADDRIZZAMENTO -> campi XMP crs:HasCrop, crs:CropTop,
  crs:CropLeft, crs:CropBottom, crs:CropRight, crs:CropAngle.

Il ritaglio descritto è lo stesso rettangolo che nei JPEG/TIFF diventa l'immagine (la
"zona campionata" di GeometryPlan, con il margine `inset` e il restringimento dopo la
rotazione), ma nelle coordinate della scansione corretta.

Come si leggono i numeri (modello verificato in Lightroom):
- coordinate relative 0..1 dell'immagine così com'è salvata nel file (PRIMA di
  Orientation): x diviso per la larghezza, y per l'altezza;
- (CropLeft, CropTop) è l'angolo in alto a sinistra del rettangolo di ritaglio,
  (CropRight, CropBottom) quello in basso a destra; con un angolo sono gli angoli del
  rettangolo RUOTATO di CropAngle attorno al suo centro;
- CropAngle in gradi; il verso è la costante CROP_ANGLE_SIGN (oggi +1: positivo = il
  rettangolo è girato in senso orario sulla scansione, cioè la foto va girata in senso
  antiorario per raddrizzarla). Confermato in Lightroom: Taglierina +2,12 in Lightroom,
  CropAngle −2,12 nel file.

Senza la spunta "solo fotogramma" non c'è ritaglio (crs:HasCrop="False") e nemmeno
raddrizzamento (CropAngle 0): raddrizzare l'intera scansione taglierebbe gli angoli,
cioè proprio i bordi che si vogliono tenere. Rotazione e Rifletti valgono sempre.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from camera_oscura.core.adjustments import XMP_BOOLEAN, XMP_REAL
from camera_oscura.core.geometry.transform import GeometryPlan

# Il verso di crs:CropAngle rispetto al nostro (confermato in Lightroom).
CROP_ANGLE_SIGN = 1.0

# Sotto queste soglie il ritaglio è "tutta l'immagine, dritta": niente ritaglio.
_FULL_TOLERANCE = 1e-6  # in coordinate relative
_ANGLE_TOLERANCE = 1e-6  # gradi

# Tag Orientation (TIFF/EXIF) per (quarti di giro in senso orario, Rifletti dopo la
# rotazione). Ricavati dalla definizione: dove finiscono la prima riga e la prima
# colonna del file nell'immagine mostrata (verificato nei test con Pillow).
ORIENTATION_CODES: dict[tuple[int, bool], int] = {
    (0, False): 1,  # normale
    (0, True): 2,  # specchio orizzontale
    (1, False): 6,  # 90° in senso orario
    (1, True): 5,  # trasposta
    (2, False): 3,  # 180°
    (2, True): 4,  # specchio verticale
    (3, False): 8,  # 90° in senso antiorario
    (3, True): 7,  # trasversa
}

# I campi XMP della geometria e il formato del loro numero (come per i cursori nel
# registro: core/export/xmp.py li scrive in modo generico). Ordine = quello di Lightroom.
XMP_HAS_CROP = "crs:HasCrop"
XMP_FIELDS: dict[str, str] = {
    "crs:CropTop": XMP_REAL,
    "crs:CropLeft": XMP_REAL,
    "crs:CropBottom": XMP_REAL,
    "crs:CropRight": XMP_REAL,
    "crs:CropAngle": XMP_REAL,
    XMP_HAS_CROP: XMP_BOOLEAN,
}


@dataclass(frozen=True)
class Framing:
    """La geometria "di sviluppo" di un fotogramma, da scrivere nei metadati del DNG."""

    orientation: int  # tag Orientation, 1–8
    has_crop: bool
    top: float = 0.0  # coordinate relative 0..1 dell'immagine salvata
    left: float = 0.0
    bottom: float = 1.0
    right: float = 1.0
    angle: float = 0.0  # gradi, già nel verso di Lightroom (CROP_ANGLE_SIGN)

    def xmp_values(self) -> dict[str, float]:
        """{campo XMP: valore}; HasCrop come 1.0 / 0.0 (scritto "True" / "False")."""
        return {
            "crs:CropTop": self.top,
            "crs:CropLeft": self.left,
            "crs:CropBottom": self.bottom,
            "crs:CropRight": self.right,
            "crs:CropAngle": self.angle,
            XMP_HAS_CROP: 1.0 if self.has_crop else 0.0,
        }


def orientation_code(quarter_turns: int, flip: bool) -> int:
    return ORIENTATION_CODES[(quarter_turns % 4, bool(flip))]


def crop_corners(plan: GeometryPlan) -> tuple[tuple[float, float], tuple[float, float], float]:
    """Il rettangolo di ritaglio nella scansione corretta (pixel): angolo in alto a
    sinistra, angolo in basso a destra (del rettangolo ruotato) e angolo in gradi
    (positivo = senso orario)."""
    angle = plan.frame_angle + plan.delta
    half_w, half_h = plan.sample_size[0] / 2, plan.sample_size[1] / 2
    cos, sin = math.cos(angle), math.sin(angle)
    cx, cy = plan.frame_center

    def corner(dx: float, dy: float) -> tuple[float, float]:
        return cx + cos * dx - sin * dy, cy + sin * dx + cos * dy

    return corner(-half_w, -half_h), corner(half_w, half_h), math.degrees(angle)


def framing_from_plan(plan: GeometryPlan, width: int, height: int, frame_only: bool) -> Framing:
    """I metadati della geometria per un DNG di width x height pixel (la scansione
    corretta da prospettiva e curvatura, transform.plan_canvas)."""
    orientation = orientation_code(plan.quarter_turns, plan.flip)
    if not frame_only:
        return Framing(orientation, has_crop=False)
    (x0, y0), (x1, y1), degrees = crop_corners(plan)
    left, top, right, bottom = x0 / width, y0 / height, x1 / width, y1 / height
    full = (abs(left) < _FULL_TOLERANCE and abs(top) < _FULL_TOLERANCE
            and abs(right - 1) < _FULL_TOLERANCE and abs(bottom - 1) < _FULL_TOLERANCE)
    if full and abs(degrees) < _ANGLE_TOLERANCE:
        return Framing(orientation, has_crop=False)  # nulla da ritagliare
    return Framing(orientation, has_crop=True, top=top, left=left, bottom=bottom, right=right,
                   angle=CROP_ANGLE_SIGN * degrees)
