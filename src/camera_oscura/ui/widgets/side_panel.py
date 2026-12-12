"""Pannelli laterali chiudibili e ridimensionabili.

- `SidePanel`: intestazione con il nome (maiuscoletto) e il tasto per chiudere sul lato che
  guarda l'anteprima; chiuso diventa una striscia sottile con il nome in verticale (Fraunces
  grassetto) e il tasto per riaprire.
- `SideSplitter`: pannello sinistro | centro | pannello destro, con le maniglie da trascinare.
  I pannelli restano tra il loro minimo e massimo; allargando la finestra cresce solo il centro.

Larghezza e stato (aperto / chiuso) si ricordano nelle preferenze, `<chiave>/width` e
`<chiave>/open`. Valori illeggibili (testo, negativi, fuori dai limiti, file rovinato) non
fermano nulla: larghezza portata nei limiti o quella di partenza, pannello aperto.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QScrollArea, QSplitter, QSplitterHandle, QToolButton, QVBoxLayout, QWidget,
)

from camera_oscura.ui import motion
from camera_oscura.ui.prefs import pref_bool
from camera_oscura.ui.themes.theme import FONT_TITLE

RAIL_WIDTH = 34  # pannello chiuso
GRIP_WIDTH = 8  # maniglia da trascinare
LEFT, RIGHT = "left", "right"


def stored_width(prefs: QSettings, key: str, default: int, minimum: int, maximum: int) -> int:
    """La larghezza salvata, sempre dentro [minimo, massimo]; illeggibile → quella di partenza."""
    try:
        value = float(prefs.value(key + "/width", default))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value):
        return default
    return int(min(maximum, max(minimum, round(value))))


def stored_open(prefs: QSettings, key: str) -> bool:
    """Aperto, salvo un "false" scritto davvero."""
    return pref_bool(prefs, key + "/open", True)


class _Rail(QWidget):
    """Il pannello chiuso: tasto per riaprire in alto, nome in verticale, bordo verso il centro."""

    def __init__(self, title: str, side: str, button: QToolButton, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("panelRail")
        self.title, self.side = title, side
        self.ink = QColor("#ece5d8")
        self.setFixedWidth(RAIL_WIDTH)
        col = QVBoxLayout(self)
        col.setContentsMargins(4, 6, 4, 6)
        col.addWidget(button, 0, Qt.AlignHCenter)
        col.addStretch(1)
        self.setAttribute(Qt.WA_StyledBackground, True)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)  # il bordo verso l'anteprima lo disegna la maniglia
        font = QFont(FONT_TITLE)
        font.setPixelSize(19)  # grande abbastanza da leggersi bene in verticale
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        p.setPen(self.ink)
        p.translate(self.width() / 2, 46)
        # sinistra: si legge dal basso in alto; destra: dall'alto in basso
        p.rotate(-90 if self.side == LEFT else 90)
        width = p.fontMetrics().horizontalAdvance(self.title)
        box = p.fontMetrics().height()
        top = -box / 2
        if self.side == LEFT:
            p.drawText(QRectF(-width, top, width, box), Qt.AlignLeft | Qt.AlignVCenter, self.title)
        else:
            p.drawText(QRectF(0, top, width, box), Qt.AlignLeft | Qt.AlignVCenter, self.title)


class SidePanel(QWidget):
    """Un pannello laterale: `content` scorre in verticale sotto l'intestazione."""

    toggled = Signal(bool)  # aperto?

    def __init__(self, key: str, title: str, side: str, content: QWidget, prefs: QSettings,
                 default: int, minimum: int, maximum: int, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("sidePanel")
        self.key, self.side, self.prefs = key, side, prefs
        self.minimum, self.maximum = minimum, maximum
        self.width_value = stored_width(prefs, key, default, minimum, maximum)
        self.setAttribute(Qt.WA_StyledBackground, True)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        self.open_view = QWidget()
        open_col = QVBoxLayout(self.open_view)
        open_col.setContentsMargins(0, 0, 0, 0)
        open_col.setSpacing(0)
        head = QFrame()
        head.setObjectName("panelHead")
        head.setFixedHeight(40)
        row = QHBoxLayout(head)
        row.setContentsMargins(16 if side == LEFT else 10, 0, 10 if side == LEFT else 14, 0)
        row.setSpacing(8)
        self.name_label = QLabel(title.upper())
        self.name_label.setObjectName("panelName")
        self.close_button = self._button(self.tr("Hide the {0} panel").format(title), "‹" if side == LEFT else "›")
        self.close_button.clicked.connect(lambda: self.set_open(False))
        if side == LEFT:
            row.addWidget(self.name_label)
            row.addStretch(1)
            row.addWidget(self.close_button)
        else:
            row.addWidget(self.close_button)
            row.addWidget(self.name_label)
            row.addStretch(1)
        open_col.addWidget(head)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("sideScroll")
        self.scroll.setWidget(content)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content.installEventFilter(self)  # il minimo segue il contenuto (vedi eventFilter)
        open_col.addWidget(self.scroll, 1)
        col.addWidget(self.open_view)

        self.open_button = self._button(self.tr("Show the {0} panel").format(title), "›" if side == LEFT else "‹")
        self.open_button.clicked.connect(lambda: self.set_open(True))
        self.rail = _Rail(title, side, self.open_button)
        col.addWidget(self.rail)
        self.is_open = True
        self.animating = False  # durante l'apertura / chiusura animata le larghezze intermedie valgono
        self.set_open(stored_open(prefs, key), save=False)

    @staticmethod
    def _button(name: str, arrow: str) -> QToolButton:
        button = QToolButton()
        button.setObjectName("collapseButton")
        button.setText(arrow)
        button.setFixedSize(26, 26)
        button.setToolTip(name)
        button.setAccessibleName(name)
        button.setCursor(Qt.PointingHandCursor)
        return button

    def set_open(self, is_open: bool, save: bool = True) -> None:
        self.is_open = is_open
        self.open_view.setVisible(is_open)
        self.rail.setVisible(not is_open)
        self.constrain()
        if save:
            self.prefs.setValue(self.key + "/open", is_open)
            # il focus passa al tasto che riapre / richiude; con l'anello solo se si usava la tastiera
            keyboard = (self.open_button if is_open else self.close_button).property("kbd") is True
            (self.close_button if is_open else self.open_button).setFocus(
                Qt.TabFocusReason if keyboard else Qt.MouseFocusReason)
        self.toggled.emit(is_open)

    def content_minimum(self) -> int:
        """La larghezza sotto la quale il contenuto verrebbe tagliato a destra (la barra di
        scorrimento orizzontale non c'è): il suo minimo più la barra verticale. Senza la barra,
        alla larghezza minima i riquadri delle sezioni perdevano il
        bordo destro (contenuto di 285 px in 276)."""
        content = self.scroll.widget()
        bar = self.scroll.verticalScrollBar().sizeHint().width()
        return content.minimumSizeHint().width() + bar + 2 * self.scroll.frameWidth()

    def open_minimum(self) -> int:
        """La larghezza minima da aperto (anche se ora è chiuso)."""
        return max(self.minimum, self.content_minimum())

    def constrain(self) -> None:
        """Limiti di larghezza: aperto tra minimo e massimo, chiuso la sola striscia. Il minimo
        non scende mai sotto quello del contenuto."""
        if self.is_open:
            low = self.open_minimum()
            self.setMinimumWidth(low)
            self.setMaximumWidth(max(self.maximum, low))
        else:
            self.setFixedWidth(RAIL_WIDTH)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.constrain()  # il foglio di stile (caratteri, margini) è applicato: minimo vero

    def eventFilter(self, watched, event) -> bool:
        """Il contenuto chiede una nuova disposizione (un minimo è cambiato): il minimo del
        pannello si ricalcola. Nella prima finestra le voci segmentate si rimisurano DOPO la
        comparsa del pannello (widgets/segments.py) e il contenuto cresceva da 290 a 305 px senza
        che il pannello lo sapesse: al minimo erano tagliati "B", "WHITES", le luci, "Vivido"."""
        if event.type() == QEvent.LayoutRequest and self.is_open and not self.animating:
            if self.open_minimum() != self.minimumWidth():
                self.constrain()
        return False

    def remember_width(self, width: int) -> None:
        if self.is_open and self.minimum <= width <= self.maximumWidth():
            self.width_value = width
            self.prefs.setValue(self.key + "/width", width)

    def set_colors(self, colors: dict[str, str]) -> None:
        self.rail.ink = QColor(colors["text"])
        self.rail.update()

    def sizeHint(self) -> QSize:
        return QSize(self.width_value if self.is_open else RAIL_WIDTH, 400)


class _Grip(QSplitterHandle):
    """La maniglia tra pannello e centro: fondo del pannello, due fili e una riga puntinata."""

    def __init__(self, orientation, parent) -> None:
        super().__init__(orientation, parent)
        self.setCursor(Qt.SplitHCursor)
        self.pressed = False  # trascinamento in corso (SideSplitter.dragging)

    def mousePressEvent(self, event) -> None:
        self.pressed = event.button() == Qt.LeftButton
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        # Rilascio perso (Alt+Tab a metà trascinamento: il tasto si alza su un'altra finestra):
        # QSplitterHandle resta "premuto" e, con il mouse tracking del colore al passaggio, il bordo
        # seguiva il puntatore a tasto su. Il primo movimento senza tasto chiude il trascinamento.
        if self.pressed and not event.buttons() & Qt.LeftButton:
            release = QMouseEvent(QEvent.MouseButtonRelease, event.position(), event.globalPosition(),
                                  Qt.LeftButton, Qt.NoButton, event.modifiers())
            self.mouseReleaseEvent(release)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self.pressed = False
        super().mouseReleaseEvent(event)

    def closed_side(self) -> str | None:
        """Il pannello accanto a questa maniglia, se è chiuso (allora la maniglia non si trascina)."""
        splitter = self.splitter()
        panel = splitter.left if self is splitter.handle(1) else splitter.right
        return None if panel.is_open else panel.side

    def paintEvent(self, _event) -> None:
        splitter = self.splitter()
        p = QPainter(self)
        p.fillRect(self.rect(), splitter.panel)
        closed = self.closed_side()
        if closed is not None:  # solo il bordo della striscia, verso l'anteprima
            x = self.width() - 2 if closed == LEFT else 0
            p.fillRect(x, 0, 2, self.height(), splitter.edge)
            return
        if self.underMouse():
            hover = QColor(splitter.accent)
            hover.setAlpha(36)
            p.fillRect(self.rect(), hover)
        p.setPen(splitter.line)
        p.drawLine(0, 0, 0, self.height())
        p.drawLine(self.width() - 1, 0, self.width() - 1, self.height())
        p.setPen(QPen(splitter.accent if self.underMouse() else splitter.edge, 2, Qt.DotLine))
        x, y = self.width() // 2, self.height() // 2
        p.drawLine(x, y - 13, x, y + 13)


class SideSplitter(QSplitter):
    """Sinistra | centro | destra. Le maniglie accanto a un pannello chiuso spariscono."""

    def __init__(self, left: SidePanel, center: QWidget, right: SidePanel, parent=None) -> None:
        super().__init__(Qt.Horizontal, parent)
        self.setObjectName("sideSplitter")
        self.panel, self.line = QColor("#15120e"), QColor("#2b261f")
        self.edge, self.accent = QColor("#7d7363"), QColor("#e8913c")
        self.setHandleWidth(GRIP_WIDTH)
        self.setChildrenCollapsible(False)
        self.left, self.center, self.right = left, center, right
        for index, widget in enumerate((left, center, right)):
            self.addWidget(widget)
            self.setCollapsible(index, False)  # mai a zero trascinando: si chiude solo con il tasto
        self.setStretchFactor(0, 0)
        self.setStretchFactor(1, 1)
        self.setStretchFactor(2, 0)
        for handle in (1, 2):
            self.handle(handle).setMouseTracking(True)
        self.splitterMoved.connect(self._moved)
        self.room: int | None = None  # larghezza dello schermo (fit); None = nessun limite
        left.toggled.connect(lambda on: self._toggled(left, on))
        right.toggled.connect(lambda on: self._toggled(right, on))
        self._layout()

    def need(self, left_open: bool, right_open: bool) -> int:
        """La larghezza minima della pagina con i pannelli aperti o chiusi così."""
        def side(panel: SidePanel, is_open: bool) -> int:
            return panel.open_minimum() if is_open else RAIL_WIDTH
        return (side(self.left, left_open) + self.center.minimumSizeHint().width() + side(self.right, right_open)
                + 2 * self.handleWidth())

    def fit(self, room: int | None, opened: SidePanel | None = None) -> None:
        """Schermo stretto: se i due pannelli aperti non ci stanno in `room`, uno solo alla
        volta. Resta quello appena aperto, altrimenti il destro (il fotogramma nella Libreria, le
        regolazioni nello Sviluppo); l'altro si chiude senza salvarlo (su uno schermo largo si
        riapre). Si riapre con la sua striscia."""
        self.room = room
        if room is None or not (self.left.is_open and self.right.is_open) or self.need(True, True) <= room:
            return
        (self.left if (opened or self.right) is self.right else self.right).set_open(False, save=False)

    def _toggled(self, panel: SidePanel, is_open: bool) -> None:
        if is_open:
            self.fit(self.room, opened=panel)
        self._layout(animated=True)

    def createHandle(self) -> QSplitterHandle:
        return _Grip(self.orientation(), self)

    def dragging(self) -> bool:
        """Il bordo di un pannello si sta trascinando: lo Sviluppo intanto non prepara i vicini né
        le miniature, che gli toglievano tempo a ogni movimento."""
        # col tasto davvero giù: un rilascio perso (Alt+Tab a metà) non blocca il lavoro per sempre
        return bool(QApplication.mouseButtons() & Qt.LeftButton) and any(self.handle(i).pressed for i in (1, 2))

    def _layout(self, animated: bool = False) -> None:
        """Larghezze dei pannelli (aperti: quella ricordata; chiusi: la striscia); il resto al centro.
        `animated`: la larghezza scorre in PANEL_MS (apertura e chiusura con il tasto)."""
        # Accanto a un pannello chiuso la maniglia non si trascina e disegna solo il bordo
        # (nasconderla non basta: QSplitter la rimostra a ogni ridisposizione)
        for index, panel in ((1, self.left), (2, self.right)):
            handle = self.handle(index)
            handle.setEnabled(panel.is_open)
            handle.setCursor(Qt.SplitHCursor if panel.is_open else Qt.ArrowCursor)
            handle.update()
        widths = [p.width_value if p.is_open else RAIL_WIDTH for p in (self.left, self.right)]
        # senza le due maniglie: con la somma troppo grande QSplitter riscala tutto (319 per 318)
        total = max(self.width() - 2 * self.handleWidth(), sum(widths) + 400)
        target = [widths[0], total - sum(widths), widths[1]]
        if not (animated and self.isVisible() and motion.allowed()):
            self.setSizes(target)
            return
        start = self.sizes()
        for panel in (self.left, self.right):  # durante il movimento le larghezze intermedie sono ammesse
            panel.animating = True
            panel.setMinimumWidth(RAIL_WIDTH)
            panel.setMaximumWidth(max(panel.maximum, start[0], start[2]))

        def done() -> None:
            for panel in (self.left, self.right):
                panel.animating = False
                panel.constrain()
            self.setSizes(target)

        motion.animate(0.0, 1.0, motion.PANEL_MS,
                       lambda t: self.setSizes(motion.blend_sizes(start, target, t)), done)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not event.oldSize().isValid() or event.oldSize().width() <= 0:
            self._layout()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # ridisposto a splitter visibile (il 319 per 318 dei test veniva però dalle voci segmentate
        # misurate prima del foglio di stile: widgets/segments.py)
        self._layout()

    def _moved(self, _pos: int, _index: int) -> None:
        sizes = self.sizes()
        self.left.remember_width(sizes[0])
        self.right.remember_width(sizes[2])

    def set_colors(self, colors: dict[str, str]) -> None:
        self.panel, self.line = QColor(colors["panel"]), QColor(colors["line"])
        self.edge, self.accent = QColor(colors["edge"]), QColor(colors["accent"])
        for panel in (self.left, self.right):
            panel.set_colors(colors)
        for handle in (1, 2):
            self.handle(handle).update()
