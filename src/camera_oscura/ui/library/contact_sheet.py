"""Il provino a contatto: celle su strisce di pellicola, segni a matita grassa.

Regole visive: cerchio bianco a matita per i fotogrammi scelti, un
colpo rosso di traverso per gli scartati (foto spenta), ambra per gli avvisi, arancione per
il fotogramma selezionato. Gli stati non dipendono solo dal colore (accessibilità): cerchio,
colpo di traverso e "!" hanno forme diverse, e ogni cella ha un testo per i lettori di schermo.

Il tratto della matita è più spesso al centro e ha la grana della cera: un poligono che segue
la linea, riempito con una texture di rumore del colore del segno.
"""

from __future__ import annotations

import math
import random
from functools import lru_cache

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import QListView, QListWidget, QStyle, QStyledItemDelegate

from camera_oscura.catalog.catalog import PICK, REJECT
from camera_oscura.ui.themes.theme import FONT_MONO

ROLE_NAME = Qt.UserRole  # nome del fotogramma (file senza estensione)
ROLE_PICK = Qt.UserRole + 1  # PICK / REJECT / UNFLAGGED
ROLE_WARN = Qt.UserRole + 2  # ha avvisi (bool)
ROLE_LABEL = Qt.UserRole + 3  # codice del fotogramma: etichetta del file del rullino ("13A") o numero
ROLE_EDITED = Qt.UserRole + 4  # impostazioni diverse da quelle di partenza (bool)

# Strisce di pellicola (.strip, .edge, .cells): misure in px
PER_STRIP = 6  # fotogrammi per striscia, come le strisce vere restituite dallo sviluppo
EDGE = 20  # bordo della pellicola sopra e sotto la foto: fori e scritte
SIDE = 6  # metà dello spazio tra due foto della stessa striscia
ROW_GAP = 18  # carta tra due strisce
EDGE_TEXT = "#e7a35a"  # scritte stampate sul bordo: arancioni, uguali nei due temi (la pellicola è scura)
DEFAULT_WIDTH = 132  # lato lungo della foto nella striscia dello Sviluppo
MIN_WIDTH = 96  # foto più piccola: la striscia dello Sviluppo
# Cursore Dimensione del provino: percentuale della larghezza disponibile (100 = le strisce la
# riempiono); sotto il 100% le strisce restano da 6, più strette e centrate
MIN_ZOOM, MAX_ZOOM, ZOOM_STEP = 50, 100, 10


ARROW_GAP = "  "  # spazio lasciato nel testo per la freccetta disegnata


def _arrow(p: QPainter, tip: QPointF, direction: int) -> None:
    """Freccetta piena (▸ se direction = 1, ◂ se -1) del colore delle scritte del bordo."""
    p.save()
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(EDGE_TEXT))
    d = 3.5 * direction
    p.drawPolygon(QPolygonF([QPointF(tip.x() + d, tip.y()), QPointF(tip.x() - d, tip.y() - 3.5),
                             QPointF(tip.x() - d, tip.y() + 3.5)]))
    p.restore()


def brand_label(film: str) -> str:
    """La marca stampata a destra sul bordo ("KODAK 5"): la prima parola della pellicola, solo
    se è una marca vera (non "Generic")."""
    word = film.split()[0].upper() if film.strip() else ""
    return f"{word} 5" if word and word not in ("GENERIC", "C-41") else ""


@lru_cache(maxsize=8)
def _grain(color: str) -> QPixmap:
    """Texture della cera: il colore con opacità a caso tra 55% e 100%."""
    rng = np.random.default_rng(29)
    alpha = rng.uniform(0.55, 1.0, (48, 48))
    c = QColor(color)
    rgba = np.empty((48, 48, 4), np.uint8)
    rgba[..., :3] = (c.red(), c.green(), c.blue())
    rgba[..., 3] = np.round(alpha * 255)
    image = QImage(rgba.data, 48, 48, 4 * 48, QImage.Format_RGBA8888).copy()  # copy: i dati restano a Qt
    return QPixmap.fromImage(image)


def wax_path(points: list[QPointF], width: float) -> QPainterPath:
    """Il tratto a matita lungo `points`: largo `width` a metà, un terzo ai due capi."""
    n = len(points)
    left, right = [], []
    for i, point in enumerate(points):
        a, b = points[max(i - 1, 0)], points[min(i + 1, n - 1)]
        dx, dy = b.x() - a.x(), b.y() - a.y()
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length, dx / length
        half = width * (0.35 + 0.65 * math.sin(math.pi * i / (n - 1))) / 2
        left.append(QPointF(point.x() + nx * half, point.y() + ny * half))
        right.append(QPointF(point.x() - nx * half, point.y() - ny * half))
    path = QPainterPath()
    path.addPolygon(QPolygonF(left + right[::-1]))
    path.closeSubpath()
    return path


CIRCLE_GROW = 0.045  # la mano si allarga fino al 3,5% + 1% di tremolio in fondo al giro


def pick_circle(frame: QRectF, seed: str, stroke: float = 3.6) -> list[QPointF]:
    """Un cerchio fatto a mano attorno alla foto: parte in alto a destra, fa un po' più di un
    giro e non si chiude esattamente (sempre uguale per lo stesso fotogramma).

    Resta SEMPRE intero dentro la cella (sul primo e
    sull'ultimo fotogramma della striscia veniva tagliato): a destra e a sinistra è un po'
    schiacciato, tanto che il bordo esterno del tratto (`stroke` = sua larghezza) arriva al
    massimo a 1 px dal bordo della cella e può sovrapporsi un po' alla foto; sopra e sotto
    5 px fuori dalla foto, dentro il bordo della pellicola."""
    rng = random.Random(seed)
    cx, cy = frame.center().x(), frame.center().y()
    rx = (frame.width() / 2 + SIDE - 1 - stroke / 2) / (1 + CIRCLE_GROW)
    ry = frame.height() / 2 + 5
    start = math.radians(-35 + rng.uniform(-10, 10))
    points = []
    for i in range(97):
        t = i / 96
        angle = start + t * math.radians(375)
        grow = 1 + 0.035 * t + 0.01 * math.sin(7 * t + rng.random())  # la mano non ripassa uguale
        points.append(QPointF(cx + rx * grow * math.cos(angle), cy + ry * grow * math.sin(angle)))
    return points


def reject_stroke(frame: QRectF) -> list[QPointF]:
    """Un colpo di traverso, dal basso a sinistra all'alto a destra, appena curvo."""
    a = QPointF(frame.left() + frame.width() * 0.18, frame.bottom() - frame.height() * 0.12)
    b = QPointF(frame.right() - frame.width() * 0.18, frame.top() + frame.height() * 0.12)
    bend = QPointF(-(b.y() - a.y()) * 0.08, (b.x() - a.x()) * 0.08)
    points = []
    for i in range(41):
        t = i / 40
        curve = 4 * t * (1 - t)
        points.append(QPointF(a.x() + (b.x() - a.x()) * t + bend.x() * curve,
                              a.y() + (b.y() - a.y()) * t + bend.y() * curve))
    return points


class ContactSheetDelegate(QStyledItemDelegate):
    """Disegna una cella: il suo pezzo di striscia (fori e scritte del bordo), la foto, il codice
    sotto, "!" e il simbolo "modificato", la selezione. I segni a gessetto li disegna la vista
    SOPRA tutte le celle (paint_wax), perché il cerchio esce dalla cella."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.width = DEFAULT_WIDTH  # lato lungo della foto
        self.row_gap = ROW_GAP
        self.colors: dict[str, str] = {}
        self.film = ""  # nome della pellicola sul bordo, in maiuscolo
        self.columns_from_x = True  # provino: colonna dalla posizione; striscia dello Sviluppo: dall'indice

    def frame_size(self) -> QSize:
        return QSize(self.width, round(self.width * 2 / 3))

    def sizeHint(self, _option, _index) -> QSize:
        f = self.frame_size()
        return QSize(f.width() + 2 * SIDE, 2 * EDGE + f.height() + self.row_gap)

    def frame_rect(self, cell: QRect) -> QRect:
        f = self.frame_size()
        return QRect(cell.left() + SIDE, cell.top() + EDGE, f.width(), f.height())

    def column(self, option, index) -> int:
        if self.columns_from_x:
            return round(option.rect.left() / max(1, self.sizeHint(None, None).width())) % PER_STRIP
        return index.row() % PER_STRIP

    def paint(self, p: QPainter, option, index) -> None:
        c = self.colors
        if not c:
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        cell = option.rect
        strip = cell.adjusted(0, 0, 0, -self.row_gap)
        p.fillRect(strip, QColor(c["film"]))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["hole"]))
        p.setClipRect(strip)
        first = math.floor((strip.left() - 6) / 20) * 20 + 6  # fori allineati da una cella all'altra
        for y in (strip.top() + 3, strip.bottom() - 8):
            for x in range(first, strip.right() + 1, 20):
                p.drawRoundedRect(QRectF(x, y, 8, 6), 1.5, 1.5)

        frame = self.frame_rect(cell)
        code = str(index.data(ROLE_LABEL) or "")
        font = QFont(FONT_MONO)
        font.setPixelSize(10)
        font.setWeight(QFont.DemiBold)
        font.setLetterSpacing(QFont.AbsoluteSpacing, 1.0)
        p.setFont(font)
        metrics = p.fontMetrics()
        col = self.column(option, index)
        top = QRect(strip.left() + 4, strip.top(), strip.width() - 8, EDGE)
        bottom = QRect(frame.left(), frame.bottom() + 1, frame.width(), EDGE - 1)
        texts = []  # (rettangolo, allineamento, testo) sul bordo alto, come sulla pellicola vera
        if col == 0 and self.film:
            texts.append((top, Qt.AlignLeft, self.film))
        elif col == 1 and code:
            texts.append((top, Qt.AlignRight, code + ARROW_GAP))  # la freccia la disegna _arrow
        elif col == 4 and code:
            texts.append((top, Qt.AlignLeft, ARROW_GAP + code))
        elif col == PER_STRIP - 1 and brand_label(self.film):
            texts.append((top, Qt.AlignRight, brand_label(self.film)))
        texts.append((bottom, Qt.AlignLeft, code))  # il codice sotto ogni fotogramma
        for rect, align, text in texts:
            # fascia nera sotto la scritta: i fori non la attraversano
            width = min(rect.width(), metrics.horizontalAdvance(text) + 8)
            box = QRect(rect.left() if align == Qt.AlignLeft else rect.right() - width, rect.top() + 3, width,
                        rect.height() - 6)
            p.fillRect(box, QColor(c["film"]))
            p.setPen(QColor(EDGE_TEXT))
            p.drawText(box, Qt.AlignCenter, metrics.elidedText(text, Qt.ElideRight, box.width()))
            if text.endswith(ARROW_GAP):  # "13A ▸" come sul bordo vero (▸ e ◂ non ci sono in IBM Plex Mono)
                _arrow(p, QPointF(box.right() - 7, box.center().y() + 0.5), 1)
            elif text.startswith(ARROW_GAP):
                _arrow(p, QPointF(box.left() + 7, box.center().y() + 0.5), -1)
        p.setClipping(False)

        p.fillRect(frame, Qt.black)
        pixmap = index.data(Qt.DecorationRole)
        pick = index.data(ROLE_PICK)
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            # intera, mai ritagliata: le foto verticali restano verticali, con il nero ai lati
            size = pixmap.size().scaled(frame.size(), Qt.KeepAspectRatio)
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(frame.center())
            p.drawPixmap(target, pixmap)
            if pick == REJECT:  # foto spenta
                p.fillRect(target, QColor(0, 0, 0, 150))

        badge_font = QFont(FONT_MONO)
        badge_font.setPixelSize(12)
        badge_font.setWeight(QFont.Bold)
        if index.data(ROLE_WARN):  # "!" ambra in alto a destra
            badge = QRectF(frame.right() - 23, frame.top() + 4, 19, 19)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 175))
            p.drawEllipse(badge)
            p.setPen(QColor(c["warn"]))
            p.setFont(badge_font)
            p.drawText(badge, Qt.AlignCenter, "!")
        if index.data(ROLE_EDITED):  # modificato: due cursori nel pallino in basso a destra
            badge = QRectF(frame.right() - 23, frame.bottom() - 22, 19, 19)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 175))
            p.drawEllipse(badge)
            ink = QColor(c["wax_white"])
            p.setPen(QPen(ink, 1.3))
            cx, cy = badge.center().x(), badge.center().y()
            p.drawLine(QPointF(cx - 5, cy - 2.5), QPointF(cx + 5, cy - 2.5))
            p.drawLine(QPointF(cx - 5, cy + 2.5), QPointF(cx + 5, cy + 2.5))
            p.setBrush(ink)
            p.drawEllipse(QPointF(cx + 2, cy - 2.5), 1.6, 1.6)
            p.drawEllipse(QPointF(cx - 2, cy + 2.5), 1.6, 1.6)

        if option.state & QStyle.State_Selected:
            # film_accent: sulla pellicola nera l'arancione scuro del tema chiaro non si vedrebbe
            p.setPen(QPen(QColor(c["film_accent"]), 3))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(frame).adjusted(-3, -3, 3, 3))
            view = option.widget
            if view is not None and len(view.selectionModel().selectedIndexes()) > 1:
                # più fotogrammi selezionati: spunta arancione in alto a sinistra (non solo il colore)
                badge = QRectF(frame.left() + 4, frame.top() + 4, 19, 19)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(c["accent"]))
                p.drawEllipse(badge)
                p.setPen(QPen(QColor(c["accent_ink"]), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPolyline([QPointF(badge.left() + 5, badge.top() + 10), QPointF(badge.left() + 8.3, badge.top() + 13.3),
                                QPointF(badge.left() + 14, badge.top() + 6.5)])
        if option.state & QStyle.State_HasFocus:  # fotogramma corrente: tratteggio fuori dal contorno
            pen = QPen(QColor(c["film_accent"]), 1, Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(frame).adjusted(-5, -5, 5, 5))
        p.restore()


def paint_wax(view: QListWidget, delegate: ContactSheetDelegate) -> None:
    """I segni a gessetto (cerchio bianco = scelto, colpo rosso = scartato) SOPRA tutte le celle:
    il cerchio esce dalla foto e la cella accanto, disegnata dopo, lo coprirebbe."""
    if not delegate.colors:
        return
    p = QPainter(view.viewport())
    p.setRenderHint(QPainter.Antialiasing)
    scale = delegate.width / DEFAULT_WIDTH
    area = view.viewport().rect()
    for row in range(view.count()):
        item = view.item(row)
        if item.isHidden():
            continue
        cell = view.visualItemRect(item)
        if not cell.intersects(area.adjusted(-40, -40, 40, 40)):
            continue
        frame = QRectF(delegate.frame_rect(cell))
        pick = item.data(ROLE_PICK)
        if pick == PICK:
            stroke = 3.6 * scale
            path = wax_path(pick_circle(frame, str(item.data(ROLE_NAME)), stroke), stroke)
            p.fillPath(path, QBrush(_grain(delegate.colors["wax_white"])))
        elif pick == REJECT:
            p.fillPath(wax_path(reject_stroke(frame), 7 * scale), QBrush(_grain(delegate.colors["wax_red"])))
    p.end()


class ContactSheet(QListWidget):
    """Il provino: strisce da 6 fotogrammi che occupano la larghezza disponibile (con la
    finestra più larga strisce e foto crescono, sempre 6 per striscia); l'ultima anche
    incompleta. Il cursore Dimensione (`zoom`, %) le stringe al centro, mai oltre la larghezza."""

    # di classe: Qt chiama updateGeometries già nel costruttore
    bottom_room = 0  # spazio vuoto dopo l'ultima striscia (sotto il riquadro della misura)
    _keep = 0  # posizione di scorrimento da non perdere quando lo spazio si riduce

    zoomRequested = Signal(int)  # Ctrl + rotellina: +1 / -1 a ogni scatto

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.SelectAll):
            self.select_visible()
            return
        if event.key() == Qt.Key_Escape:
            # come un clic su una zona vuota:
            # nessun fotogramma selezionato, anche con uno solo; il corrente resta per le frecce
            self.clearSelection()
            return
        super().keyPressEvent(event)

    def select_visible(self) -> None:
        """Ctrl+A: solo i fotogrammi visibili (rispetta il filtro attivo)."""
        for row in range(self.count()):
            self.item(row).setSelected(not self.item(row).isHidden())

    def select_only_current(self) -> None:
        """Esc: resta selezionato solo il fotogramma corrente."""
        current = self.currentItem()
        self.clearSelection()
        if current is not None and not current.isHidden():
            current.setSelected(True)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            steps = event.angleDelta().y() // 120
            if steps:
                self.zoomRequested.emit(steps)
            event.accept()
            return
        super().wheelEvent(event)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("contactSheet")
        self.sheet_delegate = ContactSheetDelegate(self)
        self.setItemDelegate(self.sheet_delegate)
        self.setViewMode(QListView.IconMode)
        self.setFlow(QListView.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setUniformItemSizes(True)
        self.setSpacing(0)  # celle attaccate: la striscia è continua
        # Selezione come nei programmi di foto: clic, Ctrl+clic, Maiusc+clic, Maiusc+frecce
        self.setSelectionMode(QListView.ExtendedSelection)
        self.itemSelectionChanged.connect(self.viewport().update)  # la spunta compare anche sul primo
        self.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAccessibleName(self.tr("Contact sheet"))
        self.zoom = MAX_ZOOM

    def set_bottom_room(self, px: int) -> None:
        """Spazio vuoto in fondo al CONTENUTO mentre il riquadro della misura è visibile: in mezzo
        al rullino il riquadro fluttua sopra le foto; arrivati in fondo l'ultima striscia sale
        sopra di lui e si clicca intera."""
        if px != self.bottom_room:
            self._keep = self.verticalScrollBar().value()
            self.bottom_room = px
            self.updateGeometries()

    def updateGeometries(self) -> None:
        """Qt calcola l'altezza scorrevole dalle celle; qui si aggiunge `bottom_room` in fondo.
        Ridotto lo spazio con la vista già lì sotto, la vista resta dov'è (niente salto) finché
        l'utente non risale: solo allora lo spazio in più se ne va."""
        bar = self.verticalScrollBar()
        value = bar.value()
        super().updateGeometries()
        keep = max(0, min(value, self._keep) - bar.maximum())
        if not keep:
            self._keep = 0
        extra = max(self.bottom_room, keep)
        if extra:
            bar.setRange(0, bar.maximum() + extra)
            bar.setValue(value)

    def set_zoom(self, percent: int) -> None:
        self.zoom = max(MIN_ZOOM, min(MAX_ZOOM, int(percent)))
        self.fit_strips()

    def fit_strips(self) -> None:
        """Larghezza delle foto perché 6 celle riempiano (zoom % della) la larghezza; il resto
        diventa margine ai due lati, così nella riga non entra mai un settimo fotogramma. Lo
        spazio della barra di scorrimento è sempre tenuto: niente salti quando compare."""
        bar = self.verticalScrollBar().sizeHint().width()
        available = self.width() - 2 * self.frameWidth() - bar - 4
        cell = max(MIN_WIDTH // 2 + 2 * SIDE, available * self.zoom // 100 // PER_STRIP)
        width = cell - 2 * SIDE
        side = max(0, (available - cell * PER_STRIP) // 2)
        # niente margine extra per centrare quando la barra non c'è: Qt riserva il suo spazio nel
        # decidere l'a capo e la riga perderebbe il sesto fotogramma (5 per riga)
        if (width, side) != (self.sheet_delegate.width, self.viewportMargins().left()):
            self.sheet_delegate.width = width
            self.setViewportMargins(side, 0, side, 0)
            self.doItemsLayout()
        self.viewport().update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_strips()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        paint_wax(self, self.sheet_delegate)

    def set_film(self, film: str) -> None:
        self.sheet_delegate.film = film.upper()
        self.viewport().update()

    def set_colors(self, colors: dict[str, str]) -> None:
        self.sheet_delegate.colors = colors
        self.viewport().update()
