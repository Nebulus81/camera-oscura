"""Controlli segmentati (Neutro / Standard / Vivido, filtri della Libreria, qualità del JPEG...):
voci di larghezza uguale con il testo al centro e lo stesso spazio ai due lati del contenitore."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QSizePolicy, QToolButton


def segmented(texts: list[str], parent) -> tuple[QFrame, QButtonGroup]:
    """Un controllo segmentato nuovo (stile "segmented" / "segment" del tema), una voce per testo,
    id = posizione; la prima scelta."""
    frame = QFrame()
    frame.setObjectName("segmented")
    row = QHBoxLayout(frame)
    row.setContentsMargins(2, 2, 2, 2)
    row.setSpacing(2)
    group = QButtonGroup(parent)
    for index, text in enumerate(texts):
        button = QToolButton()
        button.setObjectName("segment")
        button.setCheckable(True)
        button.setText(text)
        group.addButton(button, index)
        row.addWidget(button)
    group.button(0).setChecked(True)
    equal_segments(group.buttons())
    return frame, group


def equal_segments(buttons: list[QAbstractButton]) -> None:
    """Tutte le voci larghe quanto la più larga (testo compreso). Da richiamare se un testo
    cambia (es. i conteggi dei filtri)."""
    if not buttons:
        return
    _measure(buttons)
    if not buttons[0].isVisible() and buttons[0].property("segRemeasure") is not True:
        _RemeasureOnShow(buttons)


def _measure(buttons: list[QAbstractButton]) -> None:
    for button in buttons:
        button.setMinimumWidth(0)
        button.setMaximumWidth(16777215)
        button.ensurePolished()  # la misura con il foglio di stile (padding, grassetto della scelta)
    width = max(b.sizeHint().width() for b in buttons) + 6  # +6: il grassetto della voce scelta
    for button in buttons:
        button.setFixedWidth(width)
        button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    # Qt porta il nuovo minimo un solo contenitore più in su: avvisati tutti, il minimo sale fino
    # al pannello che li contiene (altrimenti il pannello destro al
    # minimo è più stretto del suo contenuto)
    widget = buttons[0].parentWidget()
    while widget is not None:
        widget.updateGeometry()
        widget = widget.parentWidget()


class _RemeasureOnShow(QObject):
    """Rimisura le voci quando si mostrano la prima volta. Alla creazione il foglio di stile del
    tema non vale ancora del tutto (le regole dipendono dai contenitori, che la voce non ha
    ancora): nella prima finestra "Standard" e "This frame" venivano 4-8 px più strette del loro
    testo, dalla seconda finestra in poi giuste (e il pannello destro veniva largo 319 invece di
    318)."""

    def __init__(self, buttons: list[QAbstractButton]) -> None:
        super().__init__(buttons[0])
        self.buttons = buttons
        buttons[0].setProperty("segRemeasure", True)
        buttons[0].installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Show:
            watched.removeEventFilter(self)
            watched.setProperty("segRemeasure", False)
            _measure(self.buttons)
            self.deleteLater()
        return False
