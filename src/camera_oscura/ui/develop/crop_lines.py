"""Le linee per comporre sopra il ritaglio a mano, come gli overlay di Lightroom.

Solo geometria, nomi e preferenze: le disegna `crop_view`. Una linea è una lista di punti in un
rettangolo largo `w` e alto `h`, dall'angolo in alto a sinistra."""

from __future__ import annotations

import math

from PySide6.QtCore import QCoreApplication, QSettings

LINE_KEYS = ("thirds", "grid", "diagonals", "triangles", "golden_ratio", "golden_spiral")
TURNS = {"triangles": 2, "golden_spiral": 4}  # versi di Maiusc+O; le altre linee ne hanno uno solo
ICON_SIZE = (22, 15)  # px di resources/icons/lines_*.svg: un fotogramma 3:2, linee sui pixel interi
LINES_KEY = "develop/crop_lines"  # quelle nel menu, separate da spazi (con le virgole l'INI fa un elenco)
LINE_KEY = "develop/crop_line"  # l'ultima scelta
TURN_KEY = "develop/crop_line_turn_{}"  # il verso di ogni linea di TURNS
PHI = (1 + math.sqrt(5)) / 2
GRID = 6  # caselle della griglia sul lato corto
SPIRAL_ARCS, ARC_STEPS = 9, 18  # quarti di giro della spirale, segmenti di ognuno

Line = list[tuple[float, float]]


def line_names() -> dict[str, str]:
    translate = QCoreApplication.translate
    return {"thirds": translate("CropLines", "Thirds"), "grid": translate("CropLines", "Grid"),
            "diagonals": translate("CropLines", "Diagonals"), "triangles": translate("CropLines", "Triangles"),
            "golden_ratio": translate("CropLines", "Golden ratio"),
            "golden_spiral": translate("CropLines", "Golden spiral")}


def stored_lines(prefs: QSettings) -> tuple[str, ...]:
    """Le linee del menu, sempre nello stesso ordine; testo rovinato o nessuna linea = tutte."""
    value = prefs.value(LINES_KEY)
    words = value.split() if isinstance(value, str) else ()
    return tuple(key for key in LINE_KEYS if key in words) or LINE_KEYS


def stored_line(prefs: QSettings) -> str:
    """L'ultima scelta, o la prima del menu se non c'è più."""
    lines, value = stored_lines(prefs), prefs.value(LINE_KEY)
    return value if value in lines else lines[0]


def stored_turns(prefs: QSettings) -> dict[str, int]:
    """Il verso di triangoli e spirale; testo rovinato o fuori intervallo = il primo."""
    turns = {}
    for key, count in TURNS.items():
        value = str(prefs.value(TURN_KEY.format(key)))  # QSettings rilegge i numeri dell'INI come testo
        turns[key] = int(value) if value in map(str, range(count)) else 0
    return turns


def composition(key: str, turn: int, w: float, h: float) -> tuple[list[Line], list[Line]]:
    """(linee, linee leggere) di `key`; `turn` = quante volte si è premuto Maiusc+O."""
    if key == "golden_spiral":
        return _spiral(turn % TURNS[key], w, h)
    if key == "grid":
        cells = max(GRID, round(GRID * max(w, h) / min(w, h)))
        columns, rows = (cells, GRID) if w >= h else (GRID, cells)
        return _cuts([i / columns for i in range(1, columns)], [i / rows for i in range(1, rows)], w, h), []
    if key == "diagonals":  # a 45° da ogni angolo, fino al lato opposto
        side = min(w, h)
        lines = [[(x, y), (x + dx * side, y + dy * side)] for x, dx in ((0, 1), (w, -1)) for y, dy in ((0, 1), (h, -1))]
        return lines[:2] if abs(w - h) < 1 else lines, []  # nel quadrato coincidono a due a due
    if key == "triangles":  # una diagonale e, dagli altri due angoli, le perpendicolari
        foot = w * w / (w * w + h * h)
        lines = [[(0, 0), (w, h)], [(w, 0), (w * foot, h * foot)], [(0, h), (w * (1 - foot), h * (1 - foot))]]
        return [[(w - x, y) for x, y in line] for line in lines] if turn % TURNS[key] else lines, []
    part = 1 / 3 if key == "thirds" else 1 - 1 / PHI
    return _cuts((part, 1 - part), (part, 1 - part), w, h), []


def _cuts(across, down, w: float, h: float) -> list[Line]:
    return [[(w * x, 0), (w * x, h)] for x in across] + [[(0, h * y), (w, h * y)] for y in down]


def _spiral(turn: int, w: float, h: float) -> tuple[list[Line], list[Line]]:
    """La spirale nel rettangolo aureo, adattata al ritaglio, e i tagli dei quadrati che la guidano."""
    x, y, a, b = 0.0, 0.0, PHI, 1.0  # ciò che resta del rettangolo dopo ogni quadrato
    curve, squares = [], []
    for arc in range(SPIRAL_ARCS):
        side = min(a, b)
        # quadrato a sinistra, in alto, a destra, in basso: centro dell'arco, taglio, ciò che resta
        if arc % 4 == 0:
            centre, cut, rest = (x + side, y + side), [(x + side, y), (x + side, y + b)], (x + side, y, a - side, b)
        elif arc % 4 == 1:
            centre, cut, rest = (x, y + side), [(x, y + side), (x + a, y + side)], (x, y + side, a, b - side)
        elif arc % 4 == 2:
            left = x + a - side
            centre, cut, rest = (left, y), [(left, y), (left, y + b)], (x, y, a - side, b)
        else:
            top = y + b - side
            centre, cut, rest = (x + a, top), [(x, top), (x + a, top)], (x, y, a, b - side)
        for step in range(ARC_STEPS + 1):
            angle = math.pi + (arc + step / ARC_STEPS) * math.pi / 2
            curve.append((centre[0] + side * math.cos(angle), centre[1] + side * math.sin(angle)))
        squares.append(cut)
        x, y, a, b = rest

    def placed(point: tuple[float, float]) -> tuple[float, float]:  # il centro gira sui 4 angoli
        u, v = point[0] / PHI, point[1]
        return w * (1 - u if turn in (1, 2) else u), h * (1 - v if turn in (2, 3) else v)
    return [[placed(p) for p in curve]], [[placed(p) for p in cut] for cut in squares[:-2]]
