"""Geometria del fotogramma: trovarlo e raddrizzarlo.

Uso tipico, sul negativo lineare (prima della divisione per la base):

    detection = detect_frame(negativo, info.xyz_to_camera, base)
    ritagliato = transform(negativo, detection, GeometrySettings())

- detection.py: dove sta il fotogramma (angoli, curvatura dei lati, lati tagliati);
- transform.py: ritaglio, prospettiva, curvatura, raddrizzamento, rotazione a 90°
  e Rifletti, ognuno con la sua spunta o regolazione in GeometrySettings; per il DNG
  anche prospettiva e curvatura sull'intera scansione (plan_canvas);
- framing.py: ritaglio, raddrizzamento, rotazione e Rifletti come metadati del DNG.
"""

from camera_oscura.core.geometry.detection import (
    SIDES,
    WARN_CUT,
    WARN_EDGE_UNCERTAIN,
    WARN_EDGES_NOT_VISIBLE,
    WARN_NOT_FOUND,
    FrameDetection,
    detect_frame,
)
from camera_oscura.core.geometry.transform import (
    CanvasPlan,
    GeometryPlan,
    GeometrySettings,
    apply_canvas,
    apply_geometry,
    plan_canvas,
    plan_geometry,
    transform,
    turn_and_flip,
)
from camera_oscura.core.geometry.framing import Framing, framing_from_plan, orientation_code

__all__ = [
    "SIDES",
    "WARN_CUT",
    "WARN_EDGE_UNCERTAIN",
    "WARN_EDGES_NOT_VISIBLE",
    "WARN_NOT_FOUND",
    "CanvasPlan",
    "FrameDetection",
    "Framing",
    "GeometryPlan",
    "GeometrySettings",
    "apply_canvas",
    "apply_geometry",
    "detect_frame",
    "framing_from_plan",
    "orientation_code",
    "plan_canvas",
    "plan_geometry",
    "transform",
    "turn_and_flip",
]
