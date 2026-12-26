"""La striscia dei fotogrammi in basso nello Sviluppo: le stesse
celle del provino della Libreria (fori, segni a matita, "!"), più piccole e su una riga sola."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QAbstractItemView, QListView, QListWidget, QWidget

from camera_oscura.ui.library.contact_sheet import MIN_WIDTH, ContactSheetDelegate, paint_wax

STRIP_FRAME_WIDTH = MIN_WIDTH  # lato lungo della foto nella striscia
STRIP_PAD = 6  # px sopra e sotto la pellicola: la barra del tema la incornicia anche se è piena


class Filmstrip(QListWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("filmstrip")
        self.strip_delegate = ContactSheetDelegate(self)
        self.strip_delegate.width = STRIP_FRAME_WIDTH
        self.strip_delegate.row_gap = 0  # una sola striscia
        self.strip_delegate.columns_from_x = False  # scritte del bordo ogni 6 fotogrammi, dall'indice
        self.setItemDelegate(self.strip_delegate)
        self.setViewMode(QListView.IconMode)
        self.setFlow(QListView.LeftToRight)
        self.setWrapping(False)
        self.setMovement(QListView.Static)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        # Come nel provino: Ctrl+clic e Maiusc+clic per scegliere più fotogrammi (P/X/U e il
        # tasto destro agiscono su tutti); l'anteprima segue il fotogramma corrente
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setHorizontalScrollMode(QListView.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        hint = self.strip_delegate.sizeHint(None, None)
        self.setFixedHeight(hint.height() + self.horizontalScrollBar().sizeHint().height() + 4 + 2 * STRIP_PAD)
        self.setAccessibleName(self.tr("Filmstrip"))
        self.picked = False  # l'ultima scelta è stata fatta ritagliando: non ha seguito la foto mostrata
        self._swallow = False  # pulsante premuto per scegliere: movimento e rilascio non arrivano a Qt
        self.pick_for(None)

    def pick_for(self, keeper: QWidget | None) -> None:
        """Mentre si ritaglia (`keeper` = il ritaglio, che si riprende la tastiera) Ctrl+clic e
        Maiusc+clic scelgono i fotogrammi e basta: in Qt cambierebbero anche il corrente, cioè la foto."""
        self._keeper = keeper
        self._anchor, self._kept = self.currentRow(), self._selected_rows()

    def _selected_rows(self) -> set[int]:
        return {row for row in range(self.count()) if self.item(row).isSelected()}

    def mousePressEvent(self, event) -> None:
        if not self._picks(event):
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if not self._picks(event):  # ritagliando, due clic veloci sono due scelte
            super().mouseDoubleClickEvent(event)

    def _picks(self, event) -> bool:
        """Il pulsante premuto sceglie e basta (True), o ci pensa Qt."""
        self._swallow = (self._keeper is not None and event.button() == Qt.LeftButton
                         and bool(event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)))
        self.picked = self._swallow
        if self._swallow:
            item = self.itemAt(event.position().toPoint())
            if item is not None:
                self._pick(self.row(item), bool(event.modifiers() & Qt.ShiftModifier))
            self._keeper.setFocus(Qt.MouseFocusReason)
        return self._swallow

    def mouseMoveEvent(self, event) -> None:
        if not self._swallow:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if not self._swallow:
            super().mouseReleaseEvent(event)
        self._swallow = False

    def _pick(self, row: int, to_here: bool) -> None:
        """Ctrl: aggiunge o toglie. Maiusc: aggiunge da dove si è scelto l'ultima volta fin qui."""
        if not to_here:
            self.item(row).setSelected(not self.item(row).isSelected())
            self._anchor, self._kept = row, self._selected_rows()
            return
        between = range(min(self._anchor, row), max(self._anchor, row) + 1)
        for r in range(self.count()):
            self.item(r).setSelected((r in between or r in self._kept) and not self.item(r).isHidden())

    def set_colors(self, colors: dict[str, str]) -> None:
        self.strip_delegate.colors = colors
        self.viewport().update()

    def set_film(self, film: str) -> None:
        """Il nome della pellicola stampato sul bordo, come nel provino della Libreria."""
        self.strip_delegate.film = film.upper()
        self.viewport().update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        paint_wax(self, self.strip_delegate)  # i segni a gessetto sopra le celle accanto

    def sizeHint(self) -> QSize:
        return QSize(600, self.height())

    def center_current(self) -> None:
        """La striscia al centro se è più corta dell'area, altrimenti il
        fotogramma corrente al centro. Contano solo i fotogrammi VISIBILI: con il filtro della
        striscia (es. 4 scelti su 36) quelli nascosti non occupano posto."""
        cell = self.strip_delegate.sizeHint(None, None).width()
        shown = sum(not self.item(row).isHidden() for row in range(self.count()))
        margins = self.viewportMargins()
        # area = viewport + margini di adesso (frameWidth() vale 2 ma il tema ha il bordo solo in alto)
        free = self.viewport().width() + margins.left() + margins.right() - cell * shown
        side = max(0, free // 2)
        self.setViewportMargins(side, STRIP_PAD, side, STRIP_PAD)
        item = self.currentItem()
        if item is not None:
            self.scrollToItem(item, QAbstractItemView.PositionAtCenter)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.center_current()
