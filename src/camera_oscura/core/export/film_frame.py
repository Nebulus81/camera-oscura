"""Cornice stile pellicola per i JPEG.

Una cornice è un'immagine (PNG, JPEG o TIFF) di una striscia di pellicola: due file di fori
chiari ai lati e, in mezzo, una zona nera piena (non trasparente) dove va la foto. Il programma
controlla il file (fori regolari su due lati, zona nera uniforme in mezzo: una foto qualsiasi
non passa), lo porta alla scala della foto e incolla la foto al centro della zona nera.
La foto non si ridimensiona e non si tocca: è la cornice che si adatta (nessun pixel della foto
cambia). La cornice si gira di un quarto di giro se la foto ha l'orientamento opposto.

Cornice incorporata (`resources/film_frames/standard.png`; se manca, `builtin_film_frame` dà
`frame_builtin_missing`). Per lei, dai
dati di `resources/film_frames/film_frame.json`:
- margine nero tra fori e foto e verso le estremità, in proporzione alla foto (anche per le
  cornici dell'utente);
- striscia stretta ai fori più un bordo nero sottile; con un testo, i due lati si allargano dello
  stesso spazio (la striscia resta simmetrica) e il testo, sul lato sinistro (scelto dall'utente: di solito il nome della pellicola; vuoto = niente)
  si scrive dal basso verso l'alto, nel colore delle scritte vere, con uno dei caratteri inclusi.
Nessun marchio reale. Il margine nero tra fori e foto e verso le estremità vale per tutte le
cornici (stesso dato); le cornici dell'utente non si stringono né ricevono il testo.
Mai nei DNG (restano dati, non immagine finale); in v0.1 solo nei JPEG.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

from camera_oscura.core.errors import CodedError

ERR_UNREADABLE = "frame_unreadable"     # file che non si apre come immagine (o rovinato)
ERR_FORMAT = "frame_format"             # formato non ammesso (solo PNG, JPEG, TIFF)
ERR_TRANSPARENT = "frame_transparent"   # con trasparenza: la zona della foto deve essere nera piena
ERR_TOO_SMALL = "frame_too_small"       # lato corto sotto MIN_SIDE pixel
ERR_NO_WINDOW = "frame_no_window"       # nessuna zona nera grande e uniforme
ERR_NO_HOLES = "frame_no_holes"         # mancano le due file di fori regolari ai lati
ERR_BUILTIN_MISSING = "frame_builtin_missing"  # cornice incorporata non presente (fuori da Git)
ERR_BAD_DATA = "frame_bad_data"         # film_frame.json non valido

FORMATS = ("PNG", "JPEG", "TIFF")
MIN_SIDE = 200          # pixel: sotto non è una cornice utilizzabile
DARK_LEVEL = 80         # 0..255: "nero" (il nero di una cornice fotografata arriva a ~45 con il rumore)
DARK_FRACTION = 0.98    # una riga/colonna è della zona nera se almeno il 98% dei pixel è nero
MIN_WINDOW = 0.2        # la zona nera deve coprire almeno il 20% della cornice
WINDOW_MAX_SPREAD = 14  # 0..255: scarto tipico massimo dentro la zona nera (una foto scura ne ha di più)
SEARCH_SIDE = 400       # la zona si cerca su una copia ridotta, poi si rifinisce a piena misura
HOLE_LEVEL = 190        # 0..255: i fori sono luce diretta, quasi bianchi
MIN_HOLES = 3           # fori per lato
HOLES_MAX_SPREAD = 0.35  # scarto relativo massimo tra le aree e tra le distanze dei fori


class FilmFrameError(CodedError):
    """Cornice non utilizzabile. `code` è uno dei codici ERR_*."""


@dataclass(frozen=True, eq=False)  # eq=False: confronto per identità (serve alla cache)
class FilmFrame:
    """La cornice in verticale (fori a sinistra e a destra), RGB 8 bit, con la zona nera
    (sinistra, alto, destra, basso; destra e basso esclusi) e le colonne dei fori
    ((inizio, fine) a sinistra, (inizio, fine) a destra). `builtin`: margini e testo dai dati."""
    pixels: np.ndarray
    window: tuple[int, int, int, int]
    holes: tuple[tuple[int, int], tuple[int, int]]
    builtin: bool = False


@dataclass(frozen=True)
class FrameFont:
    id: str
    name: str
    file: str
    axes: dict = field(default_factory=dict)


@dataclass(frozen=True)
class FrameData:
    """I dati di resources/film_frames/film_frame.json (controllati)."""
    holes_side: float
    ends: float
    edge: float
    color: tuple[int, int, int]
    height_vs_hole: float
    max_chars: int
    fonts: tuple[FrameFont, ...]
    default_font: str

    def font(self, font_id: str | None) -> FrameFont:
        return next((f for f in self.fonts if f.id == font_id),
                    next(f for f in self.fonts if f.id == self.default_font))


def data_from_dict(data: dict) -> FrameData:
    """Controlla i dati della cornice (già letti dal JSON)."""
    try:
        if data["schema_version"] != 1:
            raise FilmFrameError(ERR_BAD_DATA, "schema_version")
        m, text = data["margins"], data["text"]
        values = [float(m["holes_side"]), float(m["ends"]), float(m["edge"]), float(text["height_vs_hole"])]
        if not all(0 <= v <= 1 for v in values):
            raise FilmFrameError(ERR_BAD_DATA, "margini e altezza del testo tra 0 e 1")
        color = tuple(int(c) for c in text["color"])
        if len(color) != 3 or not all(0 <= c <= 255 for c in color):
            raise FilmFrameError(ERR_BAD_DATA, "text.color")
        fonts = tuple(FrameFont(f["id"], f["name"], f["file"], dict(f.get("axes", {}))) for f in data["fonts"])
        if not fonts or data["default_font"] not in {f.id for f in fonts}:
            raise FilmFrameError(ERR_BAD_DATA, "default_font")
        return FrameData(*values[:3], color, values[3], int(text["max_chars"]), fonts, data["default_font"])
    except (KeyError, TypeError, ValueError) as error:
        if isinstance(error, FilmFrameError):
            raise
        raise FilmFrameError(ERR_BAD_DATA, str(error)) from error


@lru_cache(maxsize=1)
def frame_data() -> FrameData:
    path = resources.files("camera_oscura") / "resources" / "film_frames" / "film_frame.json"
    return data_from_dict(json.loads(path.read_text(encoding="utf-8")))


# --------------------------------------------------------------------------- lettura e controlli
def _open(path: str | Path) -> np.ndarray:
    try:
        with Image.open(path) as image:
            image.load()
            if image.format not in FORMATS:
                raise FilmFrameError(ERR_FORMAT, str(image.format))
            if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
                alpha = np.asarray(image.convert("RGBA"))[..., 3]
                if (alpha < 255).any():
                    raise FilmFrameError(ERR_TRANSPARENT, str(path))
            pixels = np.asarray(image.convert("RGB"))
    except FilmFrameError:
        raise
    except (OSError, UnidentifiedImageError, ValueError, Image.DecompressionBombError) as error:
        raise FilmFrameError(ERR_UNREADABLE, f"{path}: {error}") from error
    if min(pixels.shape[:2]) < MIN_SIDE:
        raise FilmFrameError(ERR_TOO_SMALL, f"{pixels.shape[1]}×{pixels.shape[0]}")
    return pixels


def _largest_rectangle(mask: np.ndarray) -> tuple[int, int, int, int]:
    """Il rettangolo più grande tutto vero in una maschera (metodo dell'istogramma per righe)."""
    height, width = mask.shape
    heights = [0] * width
    best, box = 0, (0, 0, 0, 0)
    for y, row in enumerate(mask.tolist()):
        heights = [h + 1 if m else 0 for h, m in zip(heights, row)]
        stack: list[int] = []
        for x in range(width + 1):
            h = heights[x] if x < width else 0
            while stack and heights[stack[-1]] >= h:
                top = heights[stack.pop()]
                left = stack[-1] + 1 if stack else 0
                if top * (x - left) > best:
                    best, box = top * (x - left), (left, y - top + 1, x, y + 1)
            stack.append(x)
    return box


def find_window(pixels: np.ndarray) -> tuple[int, int, int, int]:
    """La zona nera dove va la foto: il rettangolo nero più grande, uniforme. FilmFrameError se manca."""
    dark = pixels.max(axis=2) < DARK_LEVEL
    height, width = dark.shape
    step = max(1, max(height, width) // SEARCH_SIDE)
    small_h, small_w = height // step, width // step
    blocks = dark[:small_h * step, :small_w * step].reshape(small_h, step, small_w, step)
    left, top, right, bottom = _largest_rectangle(blocks.mean(axis=(1, 3)) >= DARK_FRACTION)
    if right <= left:
        raise FilmFrameError(ERR_NO_WINDOW, "no dark area")
    left, top, right, bottom = left * step, top * step, right * step, bottom * step

    def dark_col(x: int) -> bool:
        return 0 <= x < width and dark[top:bottom, x].mean() >= DARK_FRACTION

    def dark_row(y: int) -> bool:
        return 0 <= y < height and dark[y, left:right].mean() >= DARK_FRACTION

    # a piena misura: ogni lato si allarga finché resta nero
    while dark_col(left - 1):
        left -= 1
    while dark_col(right):
        right += 1
    while dark_row(top - 1):
        top -= 1
    while dark_row(bottom):
        bottom += 1
    if (right - left) * (bottom - top) < MIN_WINDOW * height * width:
        raise FilmFrameError(ERR_NO_WINDOW, f"{right - left}×{bottom - top}")
    spread = float(pixels[top:bottom:4, left:right:4].max(axis=2).std())
    if spread > WINDOW_MAX_SPREAD:  # una foto scura (un cielo di notte, ombre) non è uniforme
        raise FilmFrameError(ERR_NO_WINDOW, f"zona non uniforme (scarto {spread:.1f})")
    return left, top, right, bottom


def _regular(values: list[float]) -> bool:
    values = np.asarray(values, dtype=float)
    return len(values) > 0 and float(values.std() / max(values.mean(), 1e-9)) <= HOLES_MAX_SPREAD


def _hole_column(bright: np.ndarray, x0: int, x1: int) -> tuple[int, int] | None:
    """Una fila di fori nella fascia di colonne x0..x1: almeno MIN_HOLES rettangoli chiari,
    di area simile, a distanze simili, allineati. Restituisce le colonne che occupano."""
    if x1 - x0 < 3:
        return None
    count, _labels, stats, centers = cv2.connectedComponentsWithStats(
        np.ascontiguousarray(bright[:, x0:x1]).astype(np.uint8), connectivity=8)
    area = stats[1:, cv2.CC_STAT_AREA]
    if len(area) == 0:
        return None
    keep = area >= max(20, 0.3 * np.median(area))  # via puntini e rumore
    boxes, centers = stats[1:][keep], centers[1:][keep]
    if len(boxes) < MIN_HOLES:
        return None
    ys = np.sort(centers[:, 1])
    widths = boxes[:, cv2.CC_STAT_WIDTH]
    aligned = float(centers[:, 0].std()) <= 0.35 * float(widths.mean())
    if not (aligned and _regular(boxes[:, cv2.CC_STAT_AREA].tolist()) and _regular(np.diff(ys).tolist())):
        return None
    starts = boxes[:, cv2.CC_STAT_LEFT] + x0
    return int(starts.min()), int((starts + widths).max())


def find_holes(pixels: np.ndarray, window) -> tuple[tuple[int, int], tuple[int, int]]:
    """Le due file di fori ai lati della zona nera (striscia verticale). FilmFrameError se mancano."""
    left, _top, right, _bottom = window
    bright = pixels.min(axis=2) > HOLE_LEVEL
    a = _hole_column(bright, 0, left)
    b = _hole_column(bright, right, pixels.shape[1])
    if a is None or b is None:
        raise FilmFrameError(ERR_NO_HOLES, "due file di fori regolari ai lati della zona nera")
    return a, b


def _checked(pixels: np.ndarray, builtin: bool = False) -> FilmFrame:
    """Zona nera + fori; una striscia in orizzontale (fori sopra e sotto) si gira in verticale."""
    window = find_window(pixels)
    try:
        return FilmFrame(pixels, window, find_holes(pixels, window), builtin)
    except FilmFrameError:
        turned = np.ascontiguousarray(np.rot90(pixels, k=-1))
        window = find_window(turned)
        return FilmFrame(turned, window, find_holes(turned, window), builtin)


def load_film_frame(path: str | Path) -> FilmFrame:
    """Una cornice dell'utente, controllata (vedi in cima al file). Il controllo (circa 1 s su
    una cornice grande) si rifà solo se il file cambia (dimensione, data al nanosecondo, identificativo),
    non a ogni apertura della finestra Esporta."""
    try:
        stat = Path(path).stat()
        stamp = (str(Path(path).resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ino)
    except OSError:
        return _checked(_open(path))  # file che non c'è: l'errore giusto lo dà _open
    return _load_checked(stamp)


@lru_cache(maxsize=1)  # una cornice dell'utente per volta
def _load_checked(stamp: tuple[str, int, int, int]) -> FilmFrame:
    return _checked(_open(stamp[0]))


@lru_cache(maxsize=1)
def builtin_film_frame() -> FilmFrame:
    """La cornice incorporata, con gli stessi controlli. `frame_builtin_missing` se il file non c'è."""
    path = resources.files("camera_oscura") / "resources" / "film_frames" / "standard.png"
    if not path.is_file():
        raise FilmFrameError(ERR_BUILTIN_MISSING, "resources/film_frames/standard.png")
    with resources.as_file(path) as file:
        return _checked(_open(file), builtin=True)


def builtin_available() -> bool:
    try:
        builtin_film_frame()
    except FilmFrameError:
        return False
    return True


# --------------------------------------------------------------------------- composizione
def _filler(pixels: np.ndarray, window, width: int) -> np.ndarray:
    """Una fascia di nero della pellicola larga `width` (copiata dal centro della zona nera)."""
    left, _top, right, _bottom = window
    source = pixels[:, left:right]
    reps = -(-width // source.shape[1])
    return np.tile(source, (1, reps, 1))[:, :width]


def _font(font: FrameFont, size: int) -> ImageFont.FreeTypeFont:
    path = resources.files("camera_oscura") / "resources" / "fonts" / font.file
    with resources.as_file(path) as file:
        result = ImageFont.truetype(str(file), size)
    if font.axes:
        result.set_variation_by_axes([font.axes.get(a["name"].decode() if isinstance(a["name"], bytes)
                                                    else a["name"], a["default"])
                                      for a in result.get_variation_axes()])
    return result


def scaled(frame: FilmFrame, long_side: int) -> FilmFrame:
    """Una copia ridotta della cornice (lato lungo `long_side`), per le anteprime: stessa
    composizione in proporzione (margini e testo dipendono da foto e colonne dei fori)."""
    height, width = frame.pixels.shape[:2]
    factor = long_side / max(height, width)
    if factor >= 1:
        return frame
    pixels = cv2.resize(frame.pixels, (round(width * factor), round(height * factor)), interpolation=cv2.INTER_AREA)
    s = lambda value: round(value * factor)  # noqa: E731
    left, top, right, bottom = frame.window
    (a0, a1), (b0, b1) = frame.holes
    return FilmFrame(pixels, (s(left), s(top), s(right), s(bottom)), ((s(a0), s(a1)), (s(b0), s(b1))), frame.builtin)


@lru_cache(maxsize=2)  # l'export usa una cornice e un testo per volta; 2 copie da circa 50 MB al massimo
def _prepared(frame: FilmFrame, text: str, font_id: str | None) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """La cornice incorporata stretta ai fori, con il bordo del testo se c'è e lo stesso spazio
    dall'altra parte (vedi in cima). Le cornici dell'utente restano come sono."""
    if not frame.builtin:
        return frame.pixels, frame.window
    data = frame_data()
    (a0, a1), (b0, b1) = frame.holes
    hole = a1 - a0
    edge = max(1, round(data.edge * hole))
    text = " ".join(text.split())[:data.max_chars]
    text_h = round(data.height_vs_hole * hole)
    band = text_h + 2 * edge if text else 0
    pixels, window = frame.pixels, frame.window
    height, width = pixels.shape[:2]
    x0, x1 = a0 - edge, b1 + edge
    # Il bordo del testo va a sinistra e lo STESSO spazio anche a destra: la striscia resta
    # simmetrica
    parts = [_filler(pixels, window, band + max(0, -x0))] if band or x0 < 0 else []
    parts.append(pixels[:, max(0, x0):min(width, x1)])
    if band or x1 > width:
        parts.append(_filler(pixels, window, band + max(0, x1 - width)))
    out = np.ascontiguousarray(np.concatenate(parts, axis=1))
    shift = band + max(0, -x0) - max(0, x0)  # di quanto si spostano le colonne
    left, top, right, bottom = window
    window = (left + shift, top, right + shift, bottom)
    if text:
        out = _draw_text(out, text, data, data.font(font_id), edge, text_h)
    return out, window


def _draw_text(pixels: np.ndarray, text: str, data: FrameData, font_spec: FrameFont, x: int, text_h: int) -> np.ndarray:
    """Il testo sul bordo sinistro, dal basso verso l'alto, centrato; troppo lungo: più piccolo."""
    height = pixels.shape[0]
    size = max(8, round(text_h / 0.72))  # 0,72: altezza delle maiuscole sul corpo del carattere
    font = _font(font_spec, size)
    while font.getlength(text) > 0.9 * height and size > 8:
        size = max(8, int(size * 0.9))
        font = _font(font_spec, size)
    x0, y0, x1, y1 = font.getbbox(text)
    label = Image.new("L", (x1 - x0, y1 - y0), 0)
    ImageDraw.Draw(label).text((-x0, -y0), text, font=font, fill=255)
    alpha = np.asarray(label.transpose(Image.Transpose.ROTATE_90), dtype=np.float32)[..., None] / 255
    h, w = alpha.shape[:2]
    left = x + max(0, (text_h - w) // 2)
    top = (height - h) // 2
    out = pixels.copy()
    area = out[top:top + h, left:left + w].astype(np.float32)
    out[top:top + h, left:left + w] = np.round(area * (1 - alpha) + np.array(data.color) * alpha).astype(np.uint8)
    return out


def _layout(frame: FilmFrame, photo_h: int, photo_w: int, text: str, font_id: str | None):
    """Pixel della cornice nel verso giusto, zona nera, scala e margini (in pixel della foto)."""
    pixels, (left, top, right, bottom) = _prepared(frame, text, font_id)
    long = max(photo_h, photo_w)
    data = frame_data()  # stessi margini per la cornice incorporata e per quelle dell'utente
    across = data.holes_side * long  # verso i fori
    along = data.ends * long         # verso le estremità della striscia
    margin_x, margin_y = across, along
    if (photo_w > photo_h) != (right - left > bottom - top) and photo_w != photo_h:
        height = pixels.shape[0]
        pixels = np.rot90(pixels, k=-1)  # un quarto di giro orario: (x, y) -> (altezza - 1 - y, x)
        left, top, right, bottom = height - bottom, left, height - top, right
        margin_x, margin_y = along, across
    scale = max((photo_w + 2 * margin_x) / (right - left), (photo_h + 2 * margin_y) / (bottom - top))
    return pixels, (left, top, right, bottom), scale


def framed_size(frame: FilmFrame, photo_h: int, photo_w: int, text: str = "", font_id: str | None = None):
    """Altezza e larghezza del JPEG con la cornice per una foto di questa misura."""
    pixels, _window, scale = _layout(frame, photo_h, photo_w, text, font_id)
    return round(pixels.shape[0] * scale), round(pixels.shape[1] * scale)


def photo_long_side(frame: FilmFrame, photo_h: int, photo_w: int, long_side: int | None, text: str = "",
                    font_id: str | None = None) -> int | None:
    """Il lato lungo che deve avere la foto perché il JPEG CON la cornice abbia al massimo
    `long_side` pixel (None = foto originale)."""
    if long_side is None:
        return None
    framed = max(framed_size(frame, photo_h, photo_w, text, font_id))
    if framed <= long_side:
        return None
    return max(1, int(max(photo_h, photo_w) * long_side / framed))


def apply_film_frame(photo: np.ndarray, frame: FilmFrame, text: str = "", font_id: str | None = None) -> np.ndarray:
    """La foto (RGB 8 bit) incollata al centro della zona nera della cornice portata alla sua
    scala, con i margini. I pixel della foto restano identici."""
    photo_h, photo_w = photo.shape[:2]
    pixels, (left, top, right, bottom), scale = _layout(frame, photo_h, photo_w, text, font_id)
    out_h, out_w = round(pixels.shape[0] * scale), round(pixels.shape[1] * scale)
    method = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    canvas = cv2.resize(np.ascontiguousarray(pixels), (out_w, out_h), interpolation=method)
    x = round(left * scale + ((right - left) * scale - photo_w) / 2)
    y = round(top * scale + ((bottom - top) * scale - photo_h) / 2)
    x = min(max(x, 0), out_w - photo_w)  # arrotondamenti: la foto resta sempre tutta dentro
    y = min(max(y, 0), out_h - photo_h)
    canvas[y:y + photo_h, x:x + photo_w] = photo
    return canvas
