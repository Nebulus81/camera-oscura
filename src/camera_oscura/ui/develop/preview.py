"""L'anteprima grande dello Sviluppo: positivo adattato
all'area, confronto prima/dopo a tendina, 5 sfondi neutri.

- **Sfondi**: gli stessi cinque in tutti e due i temi (l'area intorno all'anteprima
  resta neutra per non falsare i colori), di partenza il grigio scuro.
- **Confronti**: di partenza solo il positivo. Con un confronto acceso, a sinistra
  della tendina il NEGATIVO (Negativo | Positivo) o il PRIMA (Prima | Dopo: la foto come
  importata, tutti i cursori al valore di partenza), a destra il positivo, sovrapposti pixel per
  pixel (stessa geometria). La tendina si trascina; da tastiera (con il focus sull'anteprima) Maiusc + frecce
  la spostano (le frecce da sole cambiano fotogramma, come in Lightroom), e `\\` (nella
  pagina) alterna il solo positivo e l'ultimo confronto: il trascinamento non è mai l'unico
  modo (WCAG 2.2).
- **Barra della vista**: Fit, sfondi, N | P e B | A in un
  pannellino che fluttua centrato in basso SOPRA lo sfondo dell'anteprima; la foto si calcola
  nello spazio sopra di lui, quindi non la copre mai. Se non ci sta, si stringe
  (`fit`) e si appoggia a sinistra: allargando i pulsanti il bordo sinistro resta fermo.
- **Calcolo in corso**: resta l'immagine mostrata (o il segnaposto della pagina: miniatura
  grande, immagine girata); una piccola etichetta "Computing…" compare solo dopo 300 ms.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QSizePolicy, QToolButton, QWidget

from camera_oscura.ui import motion
from camera_oscura.ui.develop.preview_job import COMPARE_BEFORE, COMPARE_NEGATIVE, COMPARE_NONE
from camera_oscura.ui.themes.theme import FONT_MONO, FONT_TEXT, keyboard_focus

# (id, nome, colore): uguali nei due temi
BACKGROUNDS = (
    ("white", "Paper white", "#f4f1ea"),
    ("light", "Light grey", "#9a958c"),
    ("mid", "Mid grey", "#55524c"),
    ("dark", "Dark grey", "#2b2925"),
    ("black", "Black", "#000000"),
)
DEFAULT_BACKGROUND = "dark"
MARGIN = 24  # spazio tra l'immagine e il bordo dell'area
# Fascia alta riservata al contafotogrammi: la foto non ci finisce mai sotto
COUNTER_BAND = 40
TOOLBAR_GAP = 10  # spazio sotto e sopra il pannellino della vista
# Livelli di zoom, in parti di 100% = un pixel dell'anteprima su uno dello schermo: gli stessi
# di Lightroom Classic, indipendenti da "Fit" (un
# livello più piccolo di "Fit" rimpicciolisce la foto). Oltre il 100% si ingrandisce l'anteprima
# (con "Optimized preview" accesa è più piccola della scansione: a 1600% si vedono i suoi pixel).
ZOOM_LEVELS = (1 / 16, 1 / 8, 1 / 4, 1 / 3, 1 / 2, 2 / 3, 1.0, 2.0, 3.0, 4.0, 8.0, 16.0)


def zoom_label(level: float) -> str:
    """"6%", "12%", "33%", "66%": come Lightroom, troncato (non arrotondato)."""
    return f"{int(level * 100 + 1e-6)}%"
BUSY_DELAY_MS = 300
SPLIT_STEP = 0.05  # frecce: 5% della larghezza


def to_qimage(pixels: np.ndarray | None) -> QImage | None:
    """sRGB 8 bit (altezza x larghezza x 3) → QImage con i suoi dati (copia)."""
    if pixels is None:
        return None
    pixels = np.ascontiguousarray(pixels)
    h, w = pixels.shape[:2]
    return QImage(pixels.data, w, h, 3 * w, QImage.Format_RGB888).copy()


class PreviewView(QWidget):
    splitChanged = Signal(float)
    zoomChanged = Signal(bool)  # True = ingrandita (non più "Fit")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("developPreview")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(self.tr("Preview"))
        self.setMinimumSize(320, 220)
        self.background = QColor(dict((b[0], b[2]) for b in BACKGROUNDS)[DEFAULT_BACKGROUND])
        self.positive: QImage | None = None
        self.left: QImage | None = None  # negativo o "prima", a sinistra della tendina
        self.compare = COMPARE_NONE  # quale confronto si disegna (COMPARE_* di preview_job)
        self.split = 0.5
        self.busy = False
        self.message = ""  # al centro, al posto dell'immagine (errori, misure mancanti)
        self.counter = ""  # "13A / 36", in alto a destra nella fascia riservata
        self.before_view = False  # `\`: tutta l'anteprima con il "prima" (self.left), cartellino "Before"
        self._dragging = False
        # Zoom: None = "Fit" (tutta la foto); altrimenti punti dello schermo per
        # pixel dell'anteprima e posizione dell'angolo in alto a sinistra della foto
        self.zoom: float | None = None
        self.offset = QPointF()
        self.last_level = 1.0  # Z alterna "Fit" e questo livello
        self.reference: QSize | None = None  # misura dell'anteprima intera (vedi _reference)
        self._wheel = 0  # rotellina accumulata (rotelline fini)
        self._pan_from: QPointF | None = None
        self._busy_timer = QTimer(self, singleShot=True, interval=BUSY_DELAY_MS)
        self._busy_timer.timeout.connect(self.update)
        self.action_button = QPushButton(self)  # es. "Re-measure the roll" sotto il messaggio
        self.action_button.setObjectName("accentButton")
        self.action_button.hide()
        self.toolbar: QWidget | None = None
        # Linguetta in basso al centro quando il pannellino è chiuso: un clic lo riapre.
        # Non c'è nell'anteprima a tutto schermo (F).
        self.reopen_tab = QToolButton(self)
        self.reopen_tab.setObjectName("viewTab")
        self.reopen_tab.setArrowType(Qt.UpArrow)
        self.reopen_tab.setFixedSize(44, 16)
        self.reopen_tab.setCursor(Qt.PointingHandCursor)
        self.reopen_tab.setToolTip(self.tr("Show the view bar (T)"))
        self.reopen_tab.setAccessibleName(self.tr("Show the view bar"))
        self.reopen_tab.hide()
        self._bar_drop = 0.0  # 0 = pannellino al suo posto, 1 = sceso fino al bordo in basso
        self._bar_animation = None

    def set_toolbar(self, toolbar: QWidget) -> None:
        """Il pannellino della vista, figlio dell'anteprima e centrato in basso. Se ha
        `fit(spazio)` si stringe quando la versione intera non ci sta."""
        self.toolbar = toolbar
        toolbar.setParent(self)
        toolbar.installEventFilter(self)  # cambia misura (pulsanti che si allargano): si riposiziona
        if hasattr(toolbar, "placer"):
            toolbar.placer = self._place_toolbar
        toolbar.show()
        self._place_toolbar()

    def set_toolbar_visible(self, on: bool, tab: bool = True, animated: bool = False) -> None:
        """Mostra o nasconde il pannellino (T): nascosto, la foto prende anche il suo spazio e in
        basso resta la linguetta per riaprirlo (`tab`; senza nell'anteprima a tutto schermo).

        `animated`: il pannellino scende in morbido fino
        alla linguetta e risale da lì (motion.PLATE_MS; niente durante i trascinamenti, con la
        riduzione del movimento di Windows e nei test). Mentre si muove non riceve il mouse e la
        fila N | P, B | A non ricalcola l'hover: il pannellino che scorre sotto il mouse non deve
        allargare o stringere i confronti (il tremolio del punto 1)."""
        bar = self.toolbar
        if bar is None:
            return
        motion.stop(self._bar_animation)
        self._bar_animation = None
        visible = not bar.isHidden()
        if not animated or not self.isVisible() or not motion.allowed() or visible == on:
            self._freeze_bar(False)
            self._bar_drop = 0.0
            bar.setVisible(on)
            if not on:
                self._compact_bar()
            self.reopen_tab.setVisible(not on and tab)
            self._place_toolbar()
            self.update()
            return
        self._freeze_bar(True)
        if on:  # si riapre dalla linguetta: la foto fa subito posto
            self.reopen_tab.hide()
            self._bar_drop = max(self._bar_drop, 1.0) if not visible else self._bar_drop
            bar.show()
            self._place_toolbar()
            self.update()

        def step(value: float) -> None:
            self._bar_drop = value
            self._place_toolbar()

        def done() -> None:
            self._bar_animation = None
            self._bar_drop = 0.0
            self._freeze_bar(False)
            if not on:
                bar.hide()
                self._compact_bar()
                self.reopen_tab.setVisible(tab)
            self._place_toolbar()
            self.update()

        self._bar_animation = motion.animate(self._bar_drop, 0.0 if on else 1.0, motion.PLATE_MS, step, done)

    def _freeze_bar(self, frozen: bool) -> None:
        bar = self.toolbar
        bar.setAttribute(Qt.WA_TransparentForMouseEvents, frozen)
        row = getattr(bar, "compare_row", None)
        if row is not None:
            row.frozen = frozen

    def _compact_bar(self) -> None:
        """Nascosto, il pannellino si riapre con i confronti compatti."""
        row = getattr(self.toolbar, "compare_row", None)
        if row is not None:
            row.inside = False
            row.settle()

    def _toolbar_band(self) -> int:
        if self.toolbar is None or self.toolbar.isHidden():
            return self.reopen_tab.height() + 6 if self.reopen_tab.isVisible() else MARGIN // 2
        return self.toolbar.height() + 2 * TOOLBAR_GAP

    def _place_toolbar(self) -> None:
        tab = self.reopen_tab
        tab.move((self.width() - tab.width()) // 2, self.height() - tab.height())
        bar = self.toolbar
        if bar is None or bar.isHidden():
            return
        room = self.width() - 2 * TOOLBAR_GAP
        compact = False
        if hasattr(bar, "fit"):  # la misura intera la sa il pannellino (mai cambiare stato per misurare)
            bar.fit(room)
            compact = bar.compact

        hint = bar.sizeHint()
        # Il centro si calcola sulla misura COMPATTA: mentre N | P e B | A si allargano il bordo
        # sinistro resta fermo e il pannellino cresce verso destra (nessun pulsante si sposta sotto
        # il mouse). Stretto: appoggiato a sinistra, per la stessa ragione.
        base = bar.compact_width() if hasattr(bar, "compact_width") else hint.width()
        room_right = bar.expand_room() if hasattr(bar, "expand_room") else 0
        # centrato, ma spostato a sinistra quanto serve perché allargandosi stia dentro: la
        # posizione non dipende mai dal mouse (si calcola sulla misura compatta)
        x = TOOLBAR_GAP if compact else max(TOOLBAR_GAP, min((self.width() - base) // 2,
                                                             self.width() - TOOLBAR_GAP - base - room_right))

        y = self.height() - hint.height() - TOOLBAR_GAP
        y += round(self._bar_drop * (self.height() - y))  # in movimento verso la linguetta
        bar.setGeometry(x, y, hint.width(), hint.height())

    def eventFilter(self, obj, event) -> bool:
        if obj is self.toolbar and event.type() == QEvent.LayoutRequest:
            self._place_toolbar()
        return False

    # ------------------------------------------------------------------ stato
    def set_background(self, color: str) -> None:
        self.background = QColor(color)
        self.update()

    def set_images(self, positive: QImage | None, left: QImage | None, compare: str | None = None,
                   draft: bool = False) -> None:
        """Il positivo e l'immagine del confronto (None = nessuna); `compare` = di quale
        confronto è (None = resta quello di prima, es. segnaposto)."""
        if positive is not None:
            ref = self.reference
            same_shape = ref is not None and ref.height() > 0 and positive.height() > 0 and abs(
                ref.width() / ref.height() - positive.width() / positive.height()) < 0.01
            if not draft or not same_shape or positive.width() > ref.width():
                # anteprima finale (anche più piccola: "Optimized preview" riaccesa), forma nuova o
                # immagine più grande: la nuova misura; bozze e segnaposti tengono quella di prima
                self.reference = positive.size()
        self.positive, self.left = positive, left
        if compare is not None:
            self.compare = compare
        self.message = ""
        self.action_button.hide()
        self.update()

    def set_message(self, text: str, action: str = "") -> None:
        """Un messaggio al posto dell'immagine; `action` = testo del pulsante (vuoto = nessuno)."""
        self.positive = self.left = None
        self.message = text
        self.action_button.setText(action)
        self.action_button.setVisible(bool(action))
        self._place_button()
        self.update()

    def set_counter(self, text: str) -> None:
        self.counter = text  # per i lettori di schermo il fotogramma è già nel titolo della barra
        self.update()

    def set_before_view(self, on: bool) -> None:
        self.before_view = on
        self.update()

    def _showing_before(self) -> bool:
        """Il "prima" intero è pronto (finché si calcola resta il "dopo", senza cartellino)."""
        return self.before_view and self.left is not None and self.compare == COMPARE_BEFORE

    def set_busy(self, busy: bool) -> None:
        """Durante il trascinamento di un cursore arriva a ogni movimento (circa 60 volte al
        secondo) quasi sempre uguale: si ridisegna solo se cambia ciò che si vede, cioè lo stato
        o la scritta "Computing…" (senza: tutta l'anteprima a ogni movimento)."""
        before = (self.busy, self._busy_label_shown())
        self.busy = busy
        if busy:
            self._busy_timer.start()  # come prima: la scritta solo dopo BUSY_DELAY_MS da fermi
        else:
            self._busy_timer.stop()
        if (busy, self._busy_label_shown()) == before:
            return
        self.setAccessibleDescription(self.tr("Computing the preview") if busy else "")
        self.update()

    def _busy_label_shown(self) -> bool:
        return self.busy and not self._busy_timer.isActive()

    def set_split(self, value: float) -> None:
        self.split = min(1.0, max(0.0, value))
        self.splitChanged.emit(self.split)
        self.update()

    # ------------------------------------------------------------------ geometria
    def _area(self) -> QRect:
        """Dove sta la foto: tra la fascia del contafotogrammi e il pannellino."""
        return self.rect().adjusted(MARGIN, COUNTER_BAND, -MARGIN, -self._toolbar_band())

    def image_rect(self) -> QRect:
        if self.positive is None:
            return QRect()
        ref = self._reference()
        if self.zoom is None:
            area = self._area()
            size = ref.scaled(area.size(), Qt.KeepAspectRatio)
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(area.center())
            return target
        self.offset = self._clamped(self.offset)
        w, h = ref.width() * self.zoom, ref.height() * self.zoom
        return QRect(round(self.offset.x()), round(self.offset.y()), round(w), round(h))

    def _reference(self) -> QSize:
        """La misura su cui si calcola lo zoom: quella dell'anteprima intera. Una bozza o un
        segnaposto più piccoli (stessa forma) si disegnano alla stessa misura, così lo zoom non
        "salta" mentre l'anteprima si calcola."""
        return self.reference if self.reference is not None else self.positive.size()

    # ------------------------------------------------------------------ zoom
    def one_to_one(self) -> float:
        """100% = un pixel dell'anteprima su un pixel dello schermo (anche con la scala di
        Windows). Con "Optimized preview" spenta l'anteprima è la scansione intera: 100% vero."""
        return 1.0 / max(1.0, self.devicePixelRatioF())

    def fit_scale(self) -> float:
        if self.positive is None:
            return 1.0
        ref, area = self._reference(), self._area()
        if ref.width() == 0 or ref.height() == 0:
            return 1.0
        return max(1e-6, min(area.width() / ref.width(), area.height() / ref.height()))

    def level(self) -> float | None:
        """Il livello mostrato (1.0 = 100%), None = "Fit"."""
        return None if self.zoom is None else self.zoom / self.one_to_one()

    def _clamped(self, offset: QPointF) -> QPointF:
        """Ingrandita, la foto si sposta in TUTTA l'area dell'anteprima (lo sfondo intero, anche
        sotto il contafotogrammi e il pannellino) ma non lascia un vuoto da un lato se è più grande; se è più piccola resta al centro."""
        area = QRectF(self.rect())
        ref = self._reference()
        w, h = ref.width() * self.zoom, ref.height() * self.zoom

        def axis(value: float, size: float, start: float, length: float) -> float:
            if size <= length:
                return start + (length - size) / 2
            return min(start, max(start + length - size, value))

        return QPointF(axis(offset.x(), w, area.left(), area.width()), axis(offset.y(), h, area.top(), area.height()))

    def set_zoom(self, scale: float | None, anchor: QPointF | None = None) -> None:
        """Cambia l'ingrandimento tenendo fermo il punto della foto sotto `anchor` (il mouse; di
        partenza il centro dell'area). Ogni misura tra il livello più piccolo e il più grande,
        anche sotto "Fit" (None = "Fit")."""
        if self.positive is None:  # senza foto (messaggio al centro): si può solo tornare a "Fit"
            if scale is None and self.zoom is not None:
                self.zoom = None
                self.zoomChanged.emit(False)
            return
        old = QRectF(self.image_rect())
        if scale is not None:
            scale = min(max(scale, ZOOM_LEVELS[0] * self.one_to_one()), ZOOM_LEVELS[-1] * self.one_to_one())
        before = self.zoom
        if scale is None:
            self.zoom = None
        else:
            point = QPointF(anchor) if anchor is not None else QPointF(self.rect().center())
            rel_x = (point.x() - old.left()) / old.width() if old.width() else 0.5
            rel_y = (point.y() - old.top()) / old.height() if old.height() else 0.5
            self.zoom = scale
            ref = self._reference()
            w, h = ref.width() * scale, ref.height() * scale
            self.offset = self._clamped(QPointF(point.x() - rel_x * w, point.y() - rel_y * h))
            level = self.level()
            if any(abs(level - x) < 1e-6 for x in ZOOM_LEVELS):
                self.last_level = level  # Z torna qui
        if before != self.zoom:
            self.zoomChanged.emit(self.zoom is not None)
        self.update()

    def set_level(self, level: float | None, anchor: QPointF | None = None) -> None:
        """Un livello del menu (0.25 = 25%; None = "Fit")."""
        self.set_zoom(None if level is None else level * self.one_to_one(), anchor)

    def toggle_zoom(self) -> None:
        """Z: "Fit" e l'ultimo livello usato (di partenza 100%), a turno."""
        self.set_level(None if self.zoom is not None else self.last_level)

    def step_level(self, steps: int, anchor: QPointF | None = None) -> None:
        """Ctrl + rotellina: un livello per scatto della stessa lista del menu (da "Fit" il primo
        livello più grande o più piccolo della sua misura); oltre i due estremi si resta lì."""
        if self.positive is None or steps == 0:
            return
        current = self.level() if self.zoom is not None else self.fit_scale() / self.one_to_one()
        for _ in range(abs(steps)):
            if steps > 0:
                bigger = [x for x in ZOOM_LEVELS if x > current * 1.001]
                current = bigger[0] if bigger else ZOOM_LEVELS[-1]
            else:
                smaller = [x for x in ZOOM_LEVELS if x < current * 0.999]
                current = smaller[-1] if smaller else ZOOM_LEVELS[0]
        self.set_level(current, anchor)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier and self.positive is not None:
            self._wheel += event.angleDelta().y()
            steps = int(self._wheel / 120)  # rotelline fini: si somma fino a uno scatto intero
            if steps:
                self._wheel -= steps * 120
                self.step_level(steps, event.position())
            event.accept()
            return
        super().wheelEvent(event)

    def _split_x(self, target: QRect) -> float:
        return target.left() + self.split * target.width()

    def _comparing(self) -> bool:
        return self.compare != COMPARE_NONE and self.left is not None and self.positive is not None

    def _place_button(self) -> None:
        hint = self.action_button.sizeHint()
        self.action_button.setGeometry(QRect((self.width() - hint.width()) // 2,
                                             self.height() // 2 + 36, hint.width(), hint.height()))

    def resizeEvent(self, event) -> None:
        self._place_button()
        self._place_toolbar()
        super().resizeEvent(event)

    # ------------------------------------------------------------------ disegno
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), self.background)
        light = self.background.lightnessF() > 0.5
        ink = QColor("#2b2925") if light else QColor("#e8e2d6")
        if self.positive is None:
            self._band(p)
            if self.message:
                p.setPen(ink)
                font = QFont(FONT_TEXT)
                font.setPixelSize(14)
                p.setFont(font)
                box = self.rect().adjusted(40, 0, -40, -40 if self.action_button.isVisible() else 0)
                p.drawText(box, Qt.AlignCenter | Qt.TextWordWrap, self.message)
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        target = self.image_rect()
        p.drawImage(target, self.left if self._showing_before() else self.positive)
        if self._comparing() and not self.before_view:
            x = self._split_x(target)
            p.save()
            p.setClipRect(QRectF(target.left(), target.top(), x - target.left(), target.height()))
            p.drawImage(target, self.left)
            p.restore()
            self._draw_handle(p, target, x)
        self._band(p)  # sopra la foto ingrandita, che ora passa anche sotto la fascia alta
        if self._busy_label_shown():
            # calcolo lungo: una piccola etichetta in alto, l'immagine (o il segnaposto) resta com'è
            self._label(p, QPointF(target.center().x(), target.top() + 18), self.tr("Computing…"), centered=True)
        if keyboard_focus(self):  # focus da tastiera: solo il contorno arancione (mai dopo un clic)
            p.setPen(QPen(self.palette().highlight().color(), 2))
            p.setBrush(Qt.NoBrush)  # altrimenti resta il nero delle etichette
            p.drawRect(self.rect().adjusted(1, 1, -2, -2))

    def _draw_handle(self, p: QPainter, target: QRect, x: float) -> None:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(255, 255, 255, 220), 1.5))
        p.drawLine(QPointF(x, target.top()), QPointF(x, target.bottom()))
        knob = QRectF(x - 14, target.center().y() - 14, 28, 28)
        p.setBrush(QColor(20, 18, 16, 200))
        p.drawEllipse(knob)
        p.setPen(QPen(QColor(255, 255, 255, 230), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        c = knob.center()
        for sign in (-1, 1):  # frecce < > ai lati della maniglia
            p.drawPolyline([QPointF(c.x() + sign * 3, c.y() - 4), QPointF(c.x() + sign * 7, c.y()),
                            QPointF(c.x() + sign * 3, c.y() + 4)])
        p.restore()
        negative = self.compare == COMPARE_NEGATIVE
        self._label(p, QPointF(target.left() + 10, target.bottom() - 10),
                    self.tr("NEGATIVE") if negative else self.tr("BEFORE"))
        self._label(p, QPointF(target.right() - 10, target.bottom() - 10),
                    self.tr("POSITIVE") if negative else self.tr("AFTER"), right=True)

    def _band_box(self, p: QPainter, text: str, right: int) -> int:
        """Un riquadro scuro con il testo nella fascia alta, appoggiato a `right`; restituisce
        il suo bordo sinistro."""
        p.save()
        font = QFont(FONT_MONO)
        font.setPixelSize(12)
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        rect = p.fontMetrics().boundingRect(text).adjusted(-8, -3, 8, 3)
        rect.moveTopRight(QPoint(right, 9))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 158))
        p.drawRoundedRect(rect, 4, 4)
        p.setPen(QColor("#f3ede2"))
        p.drawText(rect, Qt.AlignCenter, text)
        p.restore()
        return rect.left()

    def _band(self, p: QPainter) -> None:
        """Contafotogrammi e cartellino "Before" nella fascia alta."""
        counter_left = self._counter(p) if self.counter else self.width() - 4
        if self.positive is not None and self._showing_before():
            self._before_tag(p, counter_left)

    def _counter(self, p: QPainter) -> int:
        """Contafotogrammi "13A / 36" nella fascia alta (sempre fuori dalla foto)."""
        return self._band_box(p, self.counter, self.width() - 12)

    def _before_tag(self, p: QPainter, right: int) -> None:
        """Cartellino "Before" a sinistra del contafotogrammi, in un riquadro suo:
        mai sopra la foto; sul "dopo" non c'è nulla."""
        self._band_box(p, self.tr("Before"), right - 8)

    def _label(self, p: QPainter, at: QPointF, text: str, right: bool = False, centered: bool = False) -> None:
        p.save()  # pennello e penna di questa etichetta non restano al disegno dopo
        font = QFont(FONT_MONO)
        font.setPixelSize(11)
        font.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        p.setFont(font)
        rect = p.fontMetrics().boundingRect(text).adjusted(-6, -3, 6, 3)
        point = QPointF(at).toPoint()  # QPoint o QPointF (QPoint non ha toPoint)
        if centered:
            rect.moveCenter(point)
        elif right:
            rect.moveBottomRight(point)
        else:
            rect.moveBottomLeft(point)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        p.drawRoundedRect(rect, 3, 3)
        p.setPen(QColor("#f4f1ea"))
        p.drawText(rect, Qt.AlignCenter, text)
        p.restore()

    # ------------------------------------------------------------------ mouse e tastiera
    def _near_handle(self, x: float) -> bool:
        return self._comparing() and abs(x - self._split_x(self.image_rect())) <= 16

    def mousePressEvent(self, event) -> None:
        self.setFocus(Qt.MouseFocusReason)
        if event.button() != Qt.LeftButton:
            return
        inside = self.image_rect().contains(event.position().toPoint())
        # ingrandita: la tendina solo vicino alla maniglia, altrove si trascina la foto
        if self._comparing() and inside and (self.zoom is None or self._near_handle(event.position().x())):
            self._dragging = True  # clic in un punto qualsiasi dell'immagine: la tendina va lì
            self._drag_to(event.position().x())
        elif self.zoom is not None:  # ingrandita: si trascina da qualunque punto dell'area
            self._pan_from = event.position()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._drag_to(event.position().x())
        elif self._pan_from is not None:
            self.offset = self._clamped(self.offset + event.position() - self._pan_from)
            self._pan_from = event.position()
            self.update()
        elif self._near_handle(event.position().x()):
            self.setCursor(Qt.SplitHCursor)
        else:
            self.setCursor(Qt.OpenHandCursor if self.zoom is not None else Qt.ArrowCursor)

    def mouseReleaseEvent(self, _event) -> None:
        self._dragging = False
        if self._pan_from is not None:
            self._pan_from = None
            self.setCursor(Qt.OpenHandCursor)

    def _drag_to(self, x: float) -> None:
        target = self.image_rect()
        if target.width() > 0:
            self.set_split((x - target.left()) / target.width())

    def keyPressEvent(self, event) -> None:
        if self._comparing() and event.key() in (Qt.Key_Left, Qt.Key_Right) and event.modifiers() & Qt.ShiftModifier:
            step = SPLIT_STEP if event.key() == Qt.Key_Right else -SPLIT_STEP
            self.set_split(self.split + step)
            return
        super().keyPressEvent(event)
