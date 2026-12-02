"""I comandi dello Sviluppo che NON sono cursori del registro: spunte della
conversione e della geometria, Rifletti, angolo a mano e margine.

Come per i cursori del registro (core/adjustments/registry.py), l'interfaccia li disegna
da questo elenco: nessun comando scritto a mano nell'interfaccia. Qui solo dati: il campo
delle impostazioni che cambiano (`render.Settings` o `GeometrySettings`), etichetta e
spiegazione per il pallino ⓘ (in inglese, da tradurre), e per i cursori lo stesso
`Parameter` del registro.

I cursori della geometria mostrano il valore come lo legge l'utente (margine in %), il file
delle impostazioni lo salva come lo usa il motore (frazione): `scale` è il fattore.
"""

from __future__ import annotations

from dataclasses import dataclass

from camera_oscura.core.adjustments.registry import Parameter
from camera_oscura.core.geometry.transform import DEFAULT_INSET, MAX_ANGLE, MAX_INSET


@dataclass(frozen=True)
class Toggle:
    """Una spunta: un campo booleano delle impostazioni."""

    id: str  # campo di Settings (conversione) o di GeometrySettings (geometria)
    label: str
    help: str


@dataclass(frozen=True)
class Slider:
    """Un cursore di un campo numerico delle impostazioni."""

    parameter: Parameter  # id = campo di GeometrySettings; valori come li vede l'utente
    scale: float = 1.0  # valore salvato = valore del cursore × scale


# Pannello Conversion (campi di render.Settings)
CONVERSION_TOGGLES = (
    Toggle("use_flat_field", "Flat field",
           "Corrects uneven light and vignetting with the blank shot of the light panel "
           "taken in this session (flat field). Only available if the session has one."),
    Toggle("use_roll_levels", "Roll levels",
           "Uses the same black and white levels for the whole roll, so the exposure "
           "differences between frames stay as shot, like in a RAW. Off: levels measured "
           "on this frame only."),
)

# Pannello Geometry (campi di GeometrySettings): ogni correzione automatica ha la sua spunta
GEOMETRY_TOGGLES = (
    Toggle("crop", "Auto crop",
           "Finds the frame on the film strip and crops to it. Off: the whole scan."),
    Toggle("straighten", "Straighten",
           "Levels the frame if the strip was slightly tilted in the holder."),
    Toggle("perspective", "Perspective",
           "Corrects a frame that looks like a trapezoid (camera not parallel to the film)."),
    Toggle("curvature", "Curvature",
           "Straightens frame edges bent by the distortion of the scanning lens."),
    Toggle("auto_rotate", "Upright strip → landscape",
           "If the strip was photographed standing up, turns the frame a quarter clockwise. It does "
           "not detect portrait photos: turn those with the rotate buttons."),
)

FLIP = Toggle("flip", "Flip",
              "Mirrors the image left to right, for scans taken from the emulsion side.")

GEOMETRY_SLIDERS = (
    Slider(Parameter(id="angle", label="Manual angle", minimum=-MAX_ANGLE, maximum=MAX_ANGLE,
                     step=0.1, unit="°",
                     help="Straightens by hand, in degrees, on top of the automatic "
                          "straightening. Positive turns clockwise.")),
    Slider(Parameter(id="inset", label="Inset", minimum=0.0, maximum=100 * MAX_INSET,
                     default=100 * DEFAULT_INSET, step=0.1, unit="%",
                     help="How much is trimmed inside the frame edge on each side, to hide "
                          "the soft border of the frame."),
           scale=0.01),
)
