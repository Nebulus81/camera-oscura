"""Un'etichetta di una riga che si accorcia con "…" quando lo spazio non basta (senza,
il nome del fotogramma nella barra dello Sviluppo, lungo, teneva il
centro troppo largo e il pannello di destra finiva tagliato fuori dalla finestra). Il testo
intero resta nel suggerimento e per i lettori di schermo."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QComboBox, QLabel, QSizePolicy, QStyle, QStyleOptionComboBox, QWidget


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", minimum: int = 0, parent=None) -> None:
        super().__init__(text, parent)
        self.minimum = minimum  # sotto questa larghezza non si stringe (0 = può sparire)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text)
        self.setAccessibleName(text)

    def minimumSizeHint(self) -> QSize:
        return QSize(self.minimum, super().minimumSizeHint().height())

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        rect = self.contentsRect()
        p.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft,
                   self.fontMetrics().elidedText(self.text(), Qt.ElideRight, rect.width()))


class SideZone(QWidget):
    """Zona sinistra o destra di una barra con un comando al centro (il menu "Roll"): chiede
    solo il suo minimo, così con lo stesso fattore di crescita le due zone ricevono lo stesso
    spazio e il centro resta davvero al centro finché c'è posto."""

    def sizeHint(self) -> QSize:
        return self.minimumSizeHint()


class FitCombo(QComboBox):
    """Menu a tendina largo quanto la voce scelta, entro `maximum` px (il menu "Roll":
    il nome del rullino si tagliava). Oltre: il testo si accorcia
    con "…" e il nome intero è nel suggerimento; nell'elenco aperto le voci si leggono intere
    (fino a una volta e mezza `maximum`)."""

    fitted = Signal()  # la larghezza voluta è cambiata (chi gli fa posto ricalcola)

    def __init__(self, maximum: int, parent=None) -> None:
        super().__init__(parent)
        self.maximum = maximum
        self.currentIndexChanged.connect(self.refit)

    def refit(self, _index: int = -1) -> None:
        """Dopo un cambio di voce o di elenco (anche a segnali fermi: si chiama a mano)."""
        self.setToolTip(self.currentText())
        widest = max((self.fontMetrics().horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        self.view().setMinimumWidth(min(widest + 40, self.maximum * 3 // 2))
        self.updateGeometry()
        self.fitted.emit()

    def _width_for(self, text: str) -> int:
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        size = QSize(self.fontMetrics().horizontalAdvance(text), super().sizeHint().height())
        width = self.style().sizeFromContents(QStyle.CT_ComboBox, option, size, self).width()
        return max(self.minimumSizeHint().width(), min(width, self.maximum))

    def sizeHint(self) -> QSize:
        return QSize(self._width_for(self.currentText()), super().sizeHint().height())

    def widest_width(self) -> int:
        """La larghezza con la voce più lunga dell'elenco (entro `maximum`): chi gli fa posto la
        usa per non spostare nulla cambiando voce."""
        return max((self._width_for(self.itemText(i)) for i in range(self.count())),
                   default=self.sizeHint().width())
