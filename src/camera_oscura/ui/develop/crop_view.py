"""Il ritaglio a mano sull'anteprima dello Sviluppo.

Copre l'anteprima e mostra la scansione INTERA, già corretta e sviluppata dal motore: spostare il
ritaglio è solo disegno, nessun ricalcolo. Come in Lightroom il rettangolo resta dritto e la foto
gli gira sotto.

- **Mouse**: angoli e lati ridimensionano, dentro si sposta, fuori si gira; con il righello una
  linea tirata lungo un orizzonte o un muro raddrizza la foto.
- **Tastiera** (il trascinamento non è mai l'unico modo): frecce = sposta, Ctrl + frecce = lato
  destro e lato basso, con Maiusc passi più grandi; l'angolo ha il suo cursore nel pannello.
  Invio conferma, Esc annulla, Ctrl+Z torna indietro di un gesto.
- **Linee per comporre** (`crop_lines`): menu nella barra o O; Maiusc+O gira triangoli e spirale.

Coordinate: `crop` è il rettangolo come si vede (dopo rotazione a 90° e Rifletti), `engine_crop()`
lo stesso nelle coordinate del motore (core/geometry/manual_crop.py). Rettangoli `(sinistra, alto,
destra, basso)` in pixel della scansione, dal suo centro, lungo gli assi del ritaglio.
"""

from __future__ import annotations

import math
import time
from dataclasses import replace

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap, QShortcut, QTransform
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QWidget

from camera_oscura.core.controls import GEOMETRY_SLIDERS
from camera_oscura.core.geometry.manual_crop import MAX_CROP_ANGLE, ManualCrop
from camera_oscura.ui.develop.crop_lines import ICON_SIZE, LINE_KEYS, TURNS, composition, line_names
from camera_oscura.ui.develop.panels import format_value
from camera_oscura.ui.keys import native_keys
from camera_oscura.ui.themes.theme import FONT_TEXT, svg_icon

# Proporzioni bloccate: lato lungo / lato corto (None = quelle del ritaglio automatico, o nessuna)
ASPECTS = (("original", None), ("3:2", 3 / 2), ("1:1", 1.0), ("4:5", 5 / 4), ("16:9", 16 / 9), ("free", None))
FREE = len(ASPECTS) - 1
ASPECT_TOLERANCE = 0.005
MIN_SIDE = 64  # px sullo schermo: un ritaglio più piccolo non si riuscirebbe più ad afferrare
CORNER, HANDLE = 26, 5  # maniglie: lunghezza e spessore
GRAB_CORNER, GRAB_SIDE = 22, 12  # quanto lontano dal bordo si afferra
RULER_MIN = 12  # px: una linea più corta è un clic per sbaglio
KEY_STEP, KEY_BIG = 0.002, 10  # frecce: parte del lato lungo della scansione; per KEY_BIG con Maiusc
MERGE_S = 1.0  # movimenti del cursore dell'angolo più vicini di così = un solo passo di Ctrl+Z
ARROWS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
CURSORS = {"l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor, "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor,
           "lt": Qt.SizeFDiagCursor, "rb": Qt.SizeFDiagCursor, "rt": Qt.SizeBDiagCursor, "lb": Qt.SizeBDiagCursor,
           "move": Qt.SizeAllCursor}
RULER_COLOR = "#e8913c"
ANGLE = next(s.parameter for s in GEOMETRY_SLIDERS if s.parameter.id == "angle")  # si scrive come nel pannello


def resized(rect: tuple, zone: str, dx: float, dy: float, locked: bool, minimum: float) -> tuple:
    """`rect` dopo aver trascinato `zone` ("l", "rb", ...) di dx, dy: il lato o l'angolo opposto
    resta fermo; `locked` = stesse proporzioni; mai più piccolo di `minimum` (o di com'era)."""
    left, top, right, bottom = rect
    w0, h0 = right - left, bottom - top
    w = w0 + (dx if "r" in zone else -dx if "l" in zone else 0.0)
    h = h0 + (dy if "b" in zone else -dy if "t" in zone else 0.0)
    w, h = max(w, min(minimum, w0)), max(h, min(minimum, h0))
    if locked:
        if zone in ("l", "r"):
            h = w * h0 / w0
        elif zone in ("t", "b"):
            w = h * w0 / h0
        else:
            w = max(w, h * w0 / h0)
            h = w * h0 / w0
        grow = max(1.0, min(minimum, w0) / w, min(minimum, h0) / h)
        w, h = w * grow, h * grow
    x = right - w if "l" in zone else left if "r" in zone else (left + right - w) / 2
    y = bottom - h if "t" in zone else top if "b" in zone else (top + bottom - h) / 2
    return x, y, x + w, y + h


def kept_inside(old: tuple, new: tuple, angle: float, width: float, height: float) -> tuple:
    """Da `old` (dentro la scansione) verso `new`, fermandosi dove un angolo arriva al bordo."""
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def reach(rect: tuple) -> tuple:  # quanto arriva a destra, sinistra, basso, alto della scansione
        u, v = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        x, y = cos * u - sin * v, sin * u + cos * v
        half_x, half_y = (w * cos + h * abs(sin)) / 2, (w * abs(sin) + h * cos) / 2
        return x + half_x, half_x - x, y + half_y, half_y - y

    part = 1.0
    for before, after, limit in zip(reach(old), reach(new), (width / 2, width / 2, height / 2, height / 2)):
        if after > limit and after > before:
            part = min(part, max(0.0, (limit - before) / (after - before)))
    return tuple(a + (b - a) * part for a, b in zip(old, new))


def straightening(a: QPointF, b: QPointF) -> float:
    """L'inclinazione in gradi della linea del righello, dalla più vicina tra orizzontale e
    verticale (−45…45, positiva = scende verso destra)."""
    angle = math.degrees(math.atan2(b.y() - a.y(), b.x() - a.x()))
    return angle - round(angle / 90) * 90


class _BarMenu(QComboBox):
    """Un menu della barra: chiusa la lista la tastiera torna alla foto, se no ↑ e ↓ cambierebbero la
    voce invece di spostare il ritaglio. Da chiuso, raggiunto con Tab, si usa con le frecce."""

    def __init__(self, view: QWidget) -> None:
        super().__init__()
        self._photo = view
        self.view().installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Hide:  # comunque si chiuda: con Esc Qt non passa da hidePopup
            self._photo.setFocus(Qt.OtherFocusReason)
        return super().eventFilter(obj, event)


class CropView(QWidget):
    changed = Signal()  # il ritaglio è cambiato: l'angolo del pannello lo segue
    finished = Signal(bool)  # True = conferma, False = annulla
    rulerChanged = Signal(bool)
    lineChosen = Signal(str)  # linee per comporre scelte dal menu o con O: da ricordare
    lineTurned = Signal(str, int)  # e il loro verso, con Maiusc+O

    def __init__(self, preview: QWidget) -> None:
        super().__init__(preview)
        self.preview = preview  # per lo sfondo scelto
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName(self.tr("Crop"))
        self.image: QImage | None = None  # la scansione intera, girata e riflessa come si vede
        self.scan = (3, 2)  # misure della scansione prima di rotazione e Rifletti
        self.turns, self.flip = 0, False
        self.crop = self.original = ManualCrop(0.5, 0.5, 1.0, 1.0)
        self.ruler = False
        self._line: tuple[QPointF, QPointF] | None = None
        self._drag: tuple | None = None  # (zona, punto, rettangolo, ritaglio, centro) alla pressione
        self._history: list[tuple[ManualCrop, int]] = []
        self._angle_at = -math.inf
        self._aspect_index = 0  # la voce in uso (il menu, quando avvisa, è già su quella nuova)
        self.size_text = ""  # la misura del ritaglio, in alto a destra
        self.line_turns = dict.fromkeys(TURNS, 0)  # verso dei triangoli e della spirale
        self._line_icons: dict[str, QIcon] = {}
        self._build_plate()
        self.set_lines(LINE_KEYS, LINE_KEYS[0])
        # Valgono con il focus ovunque nella finestra, ma solo mentre il ritaglio si vede
        QShortcut("O", self, self.next_line)
        QShortcut("Shift+O", self, self.turn_line)
        self._rotate_cursor = QCursor(self._turn_pixmap(), 12, 12)
        preview.installEventFilter(self)
        self.hide()

    # ------------------------------------------------------------------ pannellino
    def _build_plate(self) -> None:
        self.plate = QFrame(self)
        self.plate.setObjectName("plate")
        self.plate.setCursor(Qt.ArrowCursor)
        row = QHBoxLayout(self.plate)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(8)
        self.aspect_label = QLabel(self.tr("Aspect ratio"))
        self.aspect_label.setObjectName("muted")
        row.addWidget(self.aspect_label)
        self.aspect = _BarMenu(self)
        for key, _ratio in ASPECTS:
            self.aspect.addItem({"original": self.tr("Original"), "free": self.tr("Free")}.get(key, key), key)
        self.aspect.setAccessibleName(self.tr("Aspect ratio"))
        self.aspect.activated.connect(self._aspect_chosen)
        row.addWidget(self.aspect)
        self.swap = QToolButton()
        self.swap.setObjectName("toolButton")
        self.swap.setIconSize(QSize(18, 18))
        self.swap.setToolTip(self.tr("Swap horizontal and vertical"))
        self.swap.setAccessibleName(self.tr("Swap horizontal and vertical"))
        self.swap.clicked.connect(self._swap)
        row.addWidget(self.swap)
        self.lines = _BarMenu(self)
        self.lines.setIconSize(QSize(*ICON_SIZE))
        self.lines.setSizeAdjustPolicy(QComboBox.AdjustToContents)  # le voci cambiano dalle Impostazioni
        self.lines.view().setSpacing(2)  # le icone sono alte quasi quanto una riga
        self.lines.setAccessibleName(self.tr("Composition lines"))
        self.lines.setToolTip(native_keys(self.tr("Lines to compose the photo. O: the next ones. "
                                                  "Shift+O: turns the triangles or the spiral")))
        self.lines.activated.connect(self._line_chosen)
        row.addWidget(self.lines)
        cancel, done = self.cancel_button, self.done_button = QPushButton(), QPushButton()  # nomi in _place_plate
        cancel.setAccessibleName(self.tr("Cancel (Esc)"))
        done.setAccessibleName(self.tr("Done (Enter)"))
        done.setObjectName("accentButton")
        done.setStyleSheet("padding: 0 14px;")
        for button, apply in ((cancel, False), (done, True)):
            button.setAutoDefault(True)  # con il focus sul pulsante, Invio preme quello
            button.clicked.connect(lambda _=False, a=apply: self.finished.emit(a))
            row.addWidget(button)

    def _place_plate(self) -> None:
        """Centrato in basso. Se è stretto spariscono prima la scritta, poi il nome delle linee (resta
        l'icona), poi i tasti sui pulsanti."""
        full = self.lines.sizeHint().width()
        self.lines.view().setMinimumWidth(full)  # nella lista aperta i nomi restano interi
        names = max(self.lines.fontMetrics().horizontalAdvance(self.lines.itemText(i)) for i in range(self.lines.count()))
        for label, name, keys in ((True, True, True), (False, True, True), (False, False, True), (False, False, False)):
            self.aspect_label.setVisible(label)
            self.lines.setFixedWidth(full if name else full - names)
            self.cancel_button.setText(self.tr("Cancel (Esc)") if keys else self.tr("Cancel"))
            self.done_button.setText(self.tr("Done (Enter)") if keys else self.tr("Done"))
            if self.plate.sizeHint().width() <= self.width() - 20:
                break
        hint = self.plate.sizeHint()
        self.plate.setGeometry((self.width() - hint.width()) // 2, self.height() - hint.height() - 12,
                               hint.width(), hint.height())

    def set_colors(self, colors: dict[str, str]) -> None:
        self.swap.setIcon(svg_icon("swap", colors["text"], 18))
        for key in LINE_KEYS:
            icon = self._line_icons[key] = svg_icon("lines_" + key, colors["text"], ICON_SIZE)
            chosen = svg_icon("lines_" + key, colors["hover_ink"], ICON_SIZE)  # sulla voce accesa della lista
            for size in chosen.availableSizes():
                icon.addPixmap(chosen.pixmap(size), QIcon.Selected)
        for index in range(self.lines.count()):
            self.lines.setItemIcon(index, self._line_icons[self.lines.itemData(index)])

    # ------------------------------------------------------------------ linee per comporre
    @property
    def line(self) -> str:
        return self.lines.currentData()

    def set_lines(self, keys: tuple[str, ...], line: str) -> None:
        """Le linee del menu (scelte nelle Impostazioni) e quella in uso."""
        names = line_names()
        self.lines.clear()
        for key in keys:
            self.lines.addItem(self._line_icons.get(key, QIcon()), names[key], key)
        self.lines.setCurrentIndex(keys.index(line))
        self._place_plate()
        self.update()

    def next_line(self) -> None:
        """O: le linee dopo, poi di nuovo le prime."""
        index = (self.lines.currentIndex() + 1) % self.lines.count()
        self.lines.setCurrentIndex(index)
        self._line_chosen(index)

    def turn_line(self) -> None:
        """Maiusc+O: l'altro verso dei triangoli, l'angolo dopo della spirale."""
        if self.line in TURNS:
            self.line_turns[self.line] = (self.line_turns[self.line] + 1) % TURNS[self.line]
            self.lineTurned.emit(self.line, self.line_turns[self.line])
            self.update()

    def _line_chosen(self, _index: int) -> None:
        self.lineChosen.emit(self.line)
        self.update()

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Resize and not self.isHidden():
            self.setGeometry(obj.rect())
        return False

    def resizeEvent(self, event) -> None:
        self._place_plate()
        super().resizeEvent(event)

    # ------------------------------------------------------------------ stato
    def start(self, scan: tuple[int, int], turns: int, flip: bool, crop: ManualCrop, automatic: ManualCrop) -> None:
        """Comincia: `crop` = da dove si parte, `automatic` = il ritaglio automatico (proporzioni
        "Original"), tutti e due nelle coordinate del motore."""
        self.image, self.scan, self.turns, self.flip = None, scan, turns, flip
        self.crop, self.original = self._seen(crop), self._seen(automatic)
        self._history.clear()
        self._angle_at = -math.inf
        self._drag = None
        self.set_ruler(False)
        self._show_aspect()
        self.setGeometry(self.preview.rect())
        self.show()
        self.raise_()
        self._place_plate()
        self.setFocus(Qt.OtherFocusReason)
        self._refresh()

    def set_image(self, image: QImage) -> None:
        self.image = image
        self.update()

    def set_orientation(self, turns: int, flip: bool) -> None:
        """Rotazione o Rifletti cambiati ritagliando: il rettangolo resta sulla stessa parte
        della scansione, l'immagine si gira subito (poi arriva quella del motore)."""
        if (turns, flip) == (self.turns, self.flip):
            return
        crop, original = self._engine(self.crop), self._engine(self.original)
        history = [(self._engine(old), index) for old, index in self._history]
        if self.image is not None:
            image = self.image.flipped(Qt.Horizontal) if self.flip else self.image
            image = image.transformed(QTransform().rotate(90 * (turns - self.turns)))
            self.image = image.flipped(Qt.Horizontal) if flip else image
        self.turns, self.flip = turns, flip
        self.crop, self.original = self._seen(crop), self._seen(original)
        self._history = [(self._seen(old), index) for old, index in history]
        self._drag = None
        self._refresh()

    def _seen(self, crop: ManualCrop) -> ManualCrop:
        crop = crop.turned(self.turns)
        return crop.mirrored() if self.flip else crop

    def _engine(self, crop: ManualCrop) -> ManualCrop:
        return (crop.mirrored() if self.flip else crop).turned(-self.turns)

    def engine_crop(self) -> ManualCrop:
        return self._engine(self.fitted())

    @property
    def touched(self) -> bool:
        return bool(self._history)

    @property
    def dragging(self) -> bool:
        return self._drag is not None or self._line is not None

    def shown_angle(self) -> float:
        """Come nel pannello: positivo = foto girata in senso orario."""
        return 0.0 - self.crop.angle

    def set_angle(self, angle: float) -> None:
        """L'angolo dal cursore del pannello: un trascinamento è un solo passo di Ctrl+Z."""
        now = time.monotonic()
        if now - self._angle_at > MERGE_S:
            self._remember()
        self._angle_at = now
        self.crop = replace(self.crop, angle=0.0 - angle)
        self._refresh()

    def set_ruler(self, on: bool) -> None:
        if on != self.ruler:
            self.ruler, self._line = on, None
            self.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)
            self.rulerChanged.emit(on)
            self.update()

    def undo(self) -> None:
        if self._history and not self.dragging:
            self.crop, index = self._history.pop()
            self._set_aspect(index)
            self._angle_at = -math.inf
            self._refresh()

    def _remember(self) -> None:
        self._history.append((self.crop, self._aspect_index))
        self._angle_at = -math.inf

    def _refresh(self) -> None:
        crop, (width, height) = self.fitted(), self._size()
        self.size_text = f"{round(crop.width * width)} × {round(crop.height * height)} px"
        self.setAccessibleDescription(self.size_text + f", {self.shown_angle():.1f}°")
        self.changed.emit()
        self.update()

    # ------------------------------------------------------------------ geometria
    def _size(self) -> tuple[int, int]:
        return self.scan if self.turns % 2 == 0 else self.scan[::-1]

    def fitted(self) -> ManualCrop:
        """Il ritaglio come lo userà il motore: girandolo può dover rimpicciolire. `crop` resta
        com'è, così tornando indietro con l'angolo torna anche la misura."""
        return self.crop.fitted(*self._size())

    def _scale(self) -> float:
        """Pixel dello schermo per pixel della scansione: intera nello spazio sopra il
        pannellino, e più piccola solo se girata uscirebbe dall'anteprima."""
        width, height = self._size()
        angle = math.radians(self.crop.angle)
        cos, sin = math.cos(angle), abs(math.sin(angle))
        area, outer = self._area(), self._area().adjusted(-28, -30, 28, 6)
        return max(1e-6, min(0.97 * area.width() / width, 0.97 * area.height() / height,
                             outer.width() / (width * cos + height * sin),
                             outer.height() / (width * sin + height * cos)))

    def _area(self) -> QRectF:
        return QRectF(self.rect()).adjusted(40, 44, -40, -(self.plate.height() + 24))

    def _rect(self) -> tuple:
        crop, (width, height) = self.fitted(), self._size()
        x, y, angle = (crop.x - 0.5) * width, (crop.y - 0.5) * height, math.radians(crop.angle)
        u, v = math.cos(angle) * x + math.sin(angle) * y, math.cos(angle) * y - math.sin(angle) * x
        w, h = crop.width * width / 2, crop.height * height / 2
        return u - w, v - h, u + w, v + h

    def _set_rect(self, rect: tuple) -> None:
        (width, height), angle = self._size(), math.radians(self.crop.angle)
        u, v = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        x, y = math.cos(angle) * u - math.sin(angle) * v, math.sin(angle) * u + math.cos(angle) * v
        self.crop = ManualCrop(min(1.0, max(0.0, 0.5 + x / width)), min(1.0, max(0.0, 0.5 + y / height)),
                               (rect[2] - rect[0]) / width, (rect[3] - rect[1]) / height,
                               self.crop.angle).fitted(width, height)
        self._refresh()

    def screen_rect(self) -> QRectF:
        """Il rettangolo sullo schermo."""
        k, centre = self._scale(), self._area().center()
        left, top, right, bottom = self._rect()
        return QRectF(centre.x() + left * k, centre.y() + top * k, (right - left) * k, (bottom - top) * k)

    def zone_at(self, point: QPointF) -> str:
        """Che cosa si afferra lì: "l", "rb"..., "move" (dentro) o "turn" (fuori)."""
        r = self.screen_rect()
        near = {"l": abs(point.x() - r.left()), "r": abs(point.x() - r.right()),
                "t": abs(point.y() - r.top()), "b": abs(point.y() - r.bottom())}
        side_x, side_y = min("lr", key=near.get), min("tb", key=near.get)
        if near[side_x] <= GRAB_CORNER and near[side_y] <= GRAB_CORNER:
            return side_x + side_y
        if near[side_x] <= GRAB_SIDE and r.top() < point.y() < r.bottom():
            return side_x
        if near[side_y] <= GRAB_SIDE and r.left() < point.x() < r.right():
            return side_y
        return "move" if r.contains(point) else "turn"

    def _resize_from(self, rect: tuple, zone: str, dx: float, dy: float) -> None:
        size, locked = self._size(), self._aspect_index != FREE
        minimum = MIN_SIDE / self._scale()
        if locked:
            rect = kept_inside(rect, resized(rect, zone, dx, dy, True, minimum), self.crop.angle, *size)
        else:  # un asse alla volta: arrivato a un bordo, l'altro lato si muove ancora
            for step in ((dx, 0.0), (0.0, dy)):
                rect = kept_inside(rect, resized(rect, zone, *step, False, minimum), self.crop.angle, *size)
        self._set_rect(rect)

    # ------------------------------------------------------------------ proporzioni
    def _ratio(self, crop: ManualCrop) -> float:
        width, height = self._size()
        return crop.width * width / (crop.height * height)

    def _show_aspect(self) -> None:
        """La voce che corrisponde al ritaglio, in orizzontale o in verticale ("Free" = nessuna)."""
        ratio, original = self._ratio(self.fitted()), self._ratio(self.original)
        index = next((i for i, (key, value) in enumerate(ASPECTS[:FREE])
                      for target in (original if key == "original" else value,)
                      if min(abs(ratio / target - 1), abs(ratio * target - 1)) < ASPECT_TOLERANCE), FREE)
        self._set_aspect(index)

    def _set_aspect(self, index: int) -> None:
        self._aspect_index = index
        self.aspect.setCurrentIndex(index)

    def _aspect_chosen(self, index: int) -> None:
        key, ratio = ASPECTS[index]
        self._remember()
        self._set_aspect(index)
        if key == "original":
            ratio = self._ratio(self.original)
        elif ratio is not None and self._ratio(self.fitted()) < 1:
            ratio = 1 / ratio  # ritaglio verticale: resta verticale
        if ratio is not None:
            self._set_ratio(ratio)

    def _swap(self) -> None:
        self._remember()
        self._set_ratio(1 / self._ratio(self.fitted()))

    def _set_ratio(self, ratio: float) -> None:
        """Stesso centro e stessa superficie con queste proporzioni (ridotto se non ci sta)."""
        crop, (width, height) = self.fitted(), self._size()
        area = crop.width * width * crop.height * height
        w, h = math.sqrt(area * ratio) / width, math.sqrt(area / ratio) / height
        shrink = max(1.0, w, h)
        self.crop = replace(crop, width=w / shrink, height=h / shrink).fitted(width, height)
        self._refresh()

    # ------------------------------------------------------------------ mouse e tastiera
    def mousePressEvent(self, event) -> None:
        self.setFocus(Qt.MouseFocusReason)
        if event.button() != Qt.LeftButton:
            return
        at = event.position()
        if self.ruler:
            self._line = (at, at)
            return
        self.crop = self.fitted()
        self._remember()
        self._drag = (self.zone_at(at), at, self._rect(), self.crop, self.screen_rect().center())

    def mouseMoveEvent(self, event) -> None:
        at = event.position()
        if self._line is not None:
            self._line = (self._line[0], at)
            self.update()
            return
        if self._drag is None:
            if not self.ruler:
                zone = self.zone_at(at)
                self.setCursor(self._rotate_cursor if zone == "turn" else CURSORS[zone])
            return
        zone, start, rect, crop, centre = self._drag
        if zone == "turn":  # la foto segue il mouse attorno al centro del ritaglio
            turn = math.degrees(math.atan2(at.y() - centre.y(), at.x() - centre.x())
                                - math.atan2(start.y() - centre.y(), start.x() - centre.x()))
            self._turn_to(crop, crop.angle - ((turn + 180) % 360 - 180))
            return
        k = self._scale()
        dx, dy = (at.x() - start.x()) / k, (at.y() - start.y()) / k
        if zone == "move":
            self._set_rect((rect[0] + dx, rect[1] + dy, rect[2] + dx, rect[3] + dy))
        else:
            self._resize_from(rect, zone, dx, dy)

    def _turn_to(self, crop: ManualCrop, angle: float) -> None:
        self.crop = replace(crop, angle=round(min(MAX_CROP_ANGLE, max(-MAX_CROP_ANGLE, angle)), 2))
        self._refresh()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return
        if self._line is not None:
            (a, b), self._line = self._line, None
            if math.hypot(b.x() - a.x(), b.y() - a.y()) >= RULER_MIN:
                self._remember()
                self._turn_to(self.crop, self.crop.angle + straightening(a, b))
                self.set_ruler(False)
            self.update()
        elif self._drag is not None:
            before, self._drag = self._drag[3], None
            if self.crop == before:  # solo un clic: non è una modifica
                self._history.pop()

    def event(self, event) -> bool:
        # Le frecce qui muovono il ritaglio: non diventano "fotogramma precedente / successivo"
        if event.type() == QEvent.ShortcutOverride and event.key() in ARROWS:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.finished.emit(True)
        elif key == Qt.Key_Escape:
            self.finished.emit(False)
        elif key in ARROWS and not self.dragging:
            step = KEY_STEP * max(self._size()) * (KEY_BIG if event.modifiers() & Qt.ShiftModifier else 1)
            dx, dy = (step * way for way in ARROWS[key])
            self._remember()
            rect = self._rect()
            if event.modifiers() & Qt.ControlModifier:
                self._resize_from(rect, "r" if dx else "b", dx, dy)
            else:
                self._set_rect((rect[0] + dx, rect[1] + dy, rect[2] + dx, rect[3] + dy))
        else:
            super().keyPressEvent(event)

    # ------------------------------------------------------------------ disegno
    def _draw_photo(self, p: QPainter) -> None:
        (width, height), k, image = self._size(), self._scale(), self.image
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.translate(self._area().center())
        p.rotate(-self.crop.angle)
        p.drawImage(QRectF(-width * k / 2, -height * k / 2, width * k, height * k), image)
        p.restore()

    def cropped(self) -> QImage | None:
        """La foto ritagliata dall'immagine mostrata: il segnaposto finché il motore non dà la sua."""
        if self.image is None:
            return None
        rect = self.screen_rect()
        zoom = self.image.width() / (self._size()[0] * self._scale())
        out = QImage(max(1, round(rect.width() * zoom)), max(1, round(rect.height() * zoom)), QImage.Format_RGB888)
        p = QPainter(out)
        p.scale(zoom, zoom)
        p.translate(-rect.topLeft())
        self._draw_photo(p)
        p.end()
        return out

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        background = self.preview.background
        p.fillRect(self.rect(), background)
        if self.image is None:
            self._tag(p, self._area().center(), self.tr("Preparing the whole scan…"))
            return
        self._draw_photo(p)
        p.setRenderHint(QPainter.Antialiasing)
        rect = self.screen_rect()
        shade = QPainterPath()
        shade.setFillRule(Qt.OddEvenFill)
        shade.addRect(QRectF(self.rect()))
        shade.addRect(rect)
        dim = QColor(background)
        dim.setAlpha(165)
        p.fillPath(shade, dim)
        if not self.ruler:  # con il righello coprirebbero le linee della foto
            lines, light = composition(self.line, self.line_turns.get(self.line, 0), rect.width(), rect.height())
            for group, strength in ((light, 0.85), (lines, 1.0)):  # misurate: ≥ 3:1 su cielo, ombre, foglie
                for line in group:
                    self._thin(p, [rect.topLeft() + QPointF(*point) for point in line],
                               QColor(255, 255, 255, round(240 * strength)), 1.5, round(165 * strength))
        p.setBrush(Qt.NoBrush)
        for pen in (QPen(QColor(0, 0, 0, 120), 3), QPen(QColor("#ffffff"), 1.5)):
            p.setPen(pen)
            p.drawRect(rect)
        self._draw_handles(p, rect)
        self.preview.band_box(p, self.size_text, self.width() - 12)  # al posto del contafotogrammi
        if self.ruler:
            self._tag(p, QPointF(rect.center().x(), rect.top() + 32), self.tr(
                "Draw a line along a horizon or a wall: the photo straightens."))
        if self._line is not None:
            a, b = self._line
            self._thin(p, [a, b], QColor(RULER_COLOR), 2.5)
            p.setPen(QPen(QColor("#1b1209"), 1.5))
            p.setBrush(QColor(RULER_COLOR))
            for end in (a, b):
                p.drawEllipse(end, 5, 5)
            self._tag(p, b + QPointF(44, -22), format_value(ANGLE, straightening(a, b)))

    @staticmethod
    def _thin(p: QPainter, points: list[QPointF], color: QColor, width: float, dark: int = 90) -> None:
        """Una linea con un filo scuro attorno: si vede sul chiaro e sullo scuro."""
        for pen in (QPen(QColor(0, 0, 0, dark), width + 2), QPen(color, width)):
            p.setPen(pen)
            p.drawPolyline(points)

    @staticmethod
    def _draw_handles(p: QPainter, rect: QRectF) -> None:
        length = min(CORNER, rect.width() / 3, rect.height() / 3)
        half, centre = length / 2, rect.center()
        path = QPainterPath()
        for x, sx in ((rect.left(), 1), (rect.right(), -1)):
            for y, sy in ((rect.top(), 1), (rect.bottom(), -1)):
                path.moveTo(x + sx * length, y)
                path.lineTo(x, y)
                path.lineTo(x, y + sy * length)
            path.moveTo(x, centre.y() - half)
            path.lineTo(x, centre.y() + half)
        for y in (rect.top(), rect.bottom()):
            path.moveTo(centre.x() - half, y)
            path.lineTo(centre.x() + half, y)
        for color, width in ((QColor(0, 0, 0, 150), HANDLE + 3), (QColor("#ffffff"), HANDLE)):
            p.strokePath(path, QPen(color, width, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))

    @staticmethod
    def _tag(p: QPainter, centre: QPointF, text: str) -> None:
        p.save()
        font = QFont(FONT_TEXT)
        font.setPixelSize(13)
        p.setFont(font)
        box = QRectF(p.fontMetrics().boundingRect(text)).adjusted(-9, -5, 9, 5)
        box.moveCenter(centre)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(20, 18, 15, 225))
        p.drawRoundedRect(box, 5, 5)
        p.setPen(QColor("#f1e8d6"))
        p.drawText(box, Qt.AlignCenter, text)
        p.restore()

    @staticmethod
    def _turn_pixmap() -> QPixmap:
        """Il cursore "gira": la freccia curva bianca con il contorno scuro (Qt non ne ha uno)."""
        pixmap = QPixmap(24, 24)
        pixmap.fill(Qt.transparent)
        p = QPainter(pixmap)
        dark, light = (svg_icon("rotate_right", color, 20).pixmap(20, 20) for color in ("#000000", "#ffffff"))
        for x, y in ((1, 2), (3, 2), (2, 1), (2, 3)):
            p.drawPixmap(x, y, dark)
        p.drawPixmap(2, 2, light)
        p.end()
        return pixmap
