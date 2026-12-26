"""Il ritaglio manuale: un rettangolo, anche inclinato, scelto dall'utente.

Sta nelle coordinate della scansione INTERA corretta da prospettiva e curvatura
(transform.CanvasPlan), le stesse dei pixel del DNG e dei campi crs:Crop*: lo stesso
rettangolo diventa l'immagine nei JPEG/TIFF e un metadato annullabile nel DNG. È prima di
rotazione a 90° e Rifletti, quindi girare o specchiare la foto non lo cambia.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, fields, replace

MAX_CROP_ANGLE = 45.0  # gradi, come in Lightroom
MAX_CROP_SIZE = 2.0  # oltre 1 un lato si riduce da solo (fitted); oltre 2 è un valore sbagliato


@dataclass(frozen=True)
class ManualCrop:
    x: float  # centro, 0..1 della larghezza della scansione
    y: float  # centro, 0..1 dell'altezza
    width: float  # lunghezza dei lati (lungo il rettangolo inclinato): 1 = la larghezza della scansione
    height: float  # 1 = l'altezza della scansione
    angle: float = 0.0  # gradi; positivo = rettangolo girato in senso orario sulla scansione

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"Ritaglio manuale, {f.name} non è un numero: {value!r}")
        if not (0.0 <= self.x <= 1.0 and 0.0 <= self.y <= 1.0):
            raise ValueError(f"Ritaglio manuale, centro fuori dalla scansione: {self.x}, {self.y}")
        for size in (self.width, self.height):
            if not 0.0 < size <= MAX_CROP_SIZE:
                raise ValueError(f"Ritaglio manuale, lato non tra 0 e {MAX_CROP_SIZE}: {size}")
        if abs(self.angle) > MAX_CROP_ANGLE:
            raise ValueError(f"Ritaglio manuale, angolo da -{MAX_CROP_ANGLE} a {MAX_CROP_ANGLE}: {self.angle}")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data) -> ManualCrop:
        """Dal JSON: tutti e cinque i campi, nessuno in più (ValueError altrimenti)."""
        names = {f.name for f in fields(cls)}
        if not isinstance(data, dict) or set(data) != names:
            raise ValueError(f"Ritaglio manuale, campi attesi {sorted(names)}")
        return cls(**data)

    def turned(self, quarter_turns: int) -> ManualCrop:
        """Lo stesso rettangolo visto sulla scansione girata di quarti di giro in senso orario."""
        crop = self
        for _ in range(quarter_turns % 4):
            crop = replace(crop, x=1 - crop.y, y=crop.x, width=crop.height, height=crop.width)
        return crop

    def mirrored(self) -> ManualCrop:
        """Lo stesso rettangolo visto sulla scansione specchiata (Rifletti)."""
        return replace(self, x=1 - self.x, angle=0.0 - self.angle)

    def fitted(self, width: float, height: float) -> ManualCrop:
        """Lo stesso rettangolo portato dentro una scansione di width x height pixel: se è
        troppo grande si rimpicciolisce tenendo le proporzioni, poi si sposta quanto basta.
        Un rettangolo inclinato sta dentro se ci sta il riquadro dritto che lo contiene."""
        angle = math.radians(self.angle)
        cos, sin = math.cos(angle), abs(math.sin(angle))
        w, h = self.width * width, self.height * height
        box_w, box_h = (w * cos + h * sin) / width, (w * sin + h * cos) / height
        scale = min(1.0, 1 / box_w, 1 / box_h)
        half_x, half_y = min(0.5, box_w * scale / 2), min(0.5, box_h * scale / 2)
        return replace(self, x=min(max(self.x, half_x), 1 - half_x), y=min(max(self.y, half_y), 1 - half_y),
                       width=self.width * scale, height=self.height * scale)
