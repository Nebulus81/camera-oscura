"""Il provino a contatto: le miniature numerate di un rullino in un JPEG sRGB.

Ogni casella: la miniatura (dal JPEG esportato), sotto il numero, il nome del file con
l'etichetta e, in rosso, gli avvisi. Le miniature verticali restano verticali.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from camera_oscura.core.export.jpeg import save_srgb_jpeg

BACKGROUND = (28, 28, 30)  # come il tema "Camera Oscura"
TEXT = (225, 225, 225)
WARNING = (255, 110, 100)
MISSING = (70, 70, 74)


@dataclass(frozen=True)
class Cell:
    image: Path | None  # None o file mancante = casella vuota (fotogramma fallito)
    title: str
    warnings: list[str] = field(default_factory=list)


def contact_sheet(cells: list[Cell], path: str | Path, columns: int = 6, size: int = 360) -> None:
    """Salva il provino: `size` è il lato lungo di ogni miniatura in pixel."""
    font = ImageFont.load_default(size=max(12, size // 22))
    line = font.size + 6
    cell_w, cell_h = size + 20, size + 20 + 2 * line
    rows = max(1, -(-len(cells) // columns))
    sheet = Image.new("RGB", (columns * cell_w, rows * cell_h), BACKGROUND)
    draw = ImageDraw.Draw(sheet)
    for i, cell in enumerate(cells):
        x, y = (i % columns) * cell_w + 10, (i // columns) * cell_h + 10
        if cell.image is not None and Path(cell.image).exists():
            with Image.open(cell.image) as image:
                thumb = image.convert("RGB")
                thumb.thumbnail((size, size))
            sheet.paste(thumb, (x + (size - thumb.width) // 2, y + (size - thumb.height) // 2))
        else:
            draw.rectangle((x, y, x + size, y + size * 2 // 3), fill=MISSING)
        draw.text((x, y + size + 4), cell.title, font=font, fill=TEXT)
        if cell.warnings:
            draw.text((x, y + size + 4 + line), ", ".join(cell.warnings), font=font, fill=WARNING)
    save_srgb_jpeg(sheet, path, quality=88)
