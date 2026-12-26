"""La finestra che divide in due un rullino con due pellicole: mostra i due gruppi
trovati dal colore della base, l'utente sposta le foto messe nel gruppo sbagliato e conferma.
Qui non cambia nulla: `second` dà le foto del rullino nuovo a chi ha aperto la finestra."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem, QPushButton,
    QVBoxLayout,
)

from camera_oscura.core.mixed_rolls import TwoFilms
from camera_oscura.ui.window_place import fit_dialog

THUMB = 120  # px, lato della miniatura
CELL = QSize(142, 164)


def _label(text: str, name: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)  # il nome del rullino lo scrive l'utente
    return label


class SplitRollDialog(QDialog):
    def __init__(self, parent, names: tuple[str, str], films: TwoFilms, order,
                 image_path: Callable[[str], Path]) -> None:
        """`names`: i nomi dei due rullini; `order`: i fotogrammi nell'ordine del rullino;
        `image_path`: fotogramma -> miniatura."""
        from camera_oscura.ui.library.page import load_pixmap  # page importa questa finestra

        super().__init__(parent)
        self.setWindowTitle(self.tr("Split the Roll"))
        self.setMinimumSize(760, 480)
        self.resize(1060, 660)
        fit_dialog(self)  # schermi stretti
        col = QVBoxLayout(self)
        col.setContentsMargins(22, 18, 22, 18)
        col.setSpacing(12)
        col.addWidget(_label(self.tr("Split “{0}” into two rolls").format(names[0]), "dialogTitle"))
        col.addWidget(_label(self.tr("Frames are grouped by the color of the film base. If one is in the wrong "
                                     "group, select it and move it."), "hint"))

        row = QHBoxLayout()
        row.setSpacing(12)
        self.lists: list[QListWidget] = []
        self.counts: list[QLabel] = []
        for side, title in enumerate(names):
            box = QVBoxLayout()
            box.setSpacing(6)
            box.addWidget(_label(title, "cardTitle"))
            count = _label("", "hint")
            box.addWidget(count)
            view = QListWidget()
            view.setAccessibleName(title)
            view.setViewMode(QListView.IconMode)
            view.setMovement(QListView.Static)
            view.setResizeMode(QListView.Adjust)
            view.setIconSize(QSize(THUMB, THUMB))
            view.setGridSize(CELL)
            view.setWordWrap(True)
            view.setSelectionMode(QAbstractItemView.ExtendedSelection)
            view.itemSelectionChanged.connect(self._update)
            box.addWidget(view, 1)
            self.lists.append(view)
            self.counts.append(count)
            if side == 1:
                row.addLayout(self._build_moves())
            row.addLayout(box, 1)
        col.addLayout(row, 1)

        # Ordine del rullino: una foto spostata torna al suo posto, non in fondo
        self._order = {name: k for k, name in enumerate(order)}
        ratio = self.devicePixelRatioF()
        for side, group in enumerate((films.first, films.second)):
            for name in group:
                item = QListWidgetItem(name + ("\n" + self.tr("! to check") if name in films.unsure else ""))
                item.setData(Qt.UserRole, name)
                pixmap = load_pixmap(image_path(name))
                if pixmap is not None:
                    pixmap = pixmap.scaled(QSize(THUMB, THUMB) * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    pixmap.setDevicePixelRatio(ratio)
                    item.setIcon(QIcon(pixmap))
                self.lists[side].addItem(item)

        if films.unsure:
            col.addWidget(_label(self.tr("“! to check”: the film base of this frame was not found, or it matches "
                                         "neither group, so the group is a guess."), "hint"))
        col.addWidget(_label(self.tr(
            "Edits, picks and crops stay. Both rolls keep the film profile: check it afterwards. The app then "
            "re-measures the two rolls. Your scans are not touched. A split roll cannot be joined again."), "hint"))
        foot = QHBoxLayout()
        foot.addStretch(1)
        cancel = QPushButton(self.tr("Cancel"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.split_button = QPushButton(self.tr("Split into two rolls"))
        self.split_button.setObjectName("accentButton")
        self.split_button.setAutoDefault(False)  # non si torna indietro: mai con un Invio per sbaglio
        self.split_button.clicked.connect(self.accept)
        foot.addWidget(cancel)
        foot.addWidget(self.split_button)
        col.addLayout(foot)
        cancel.setFocus()
        self._update()

    def _build_moves(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.addStretch(1)
        self.moves: list[QPushButton] = []
        for side, (text, name) in enumerate(((self.tr("Move →"), self.tr("Move to the second roll")),
                                             (self.tr("← Move"), self.tr("Move to the first roll")))):
            button = QPushButton(text)
            button.setAccessibleName(name)
            button.setAutoDefault(False)  # se no si accende come il pulsante principale
            button.clicked.connect(lambda _on=False, s=side: self.move_selected(s))
            column.addWidget(button)
            self.moves.append(button)
        column.addStretch(1)
        return column

    def move_selected(self, side: int) -> None:
        """Le foto scelte nel gruppo `side` passano nell'altro e restano scelte: si possono
        rimandare indietro subito. Spostata a mano = controllata, il segno sparisce."""
        source, target = self.lists[side], self.lists[1 - side]
        target.clearSelection()
        for item in source.selectedItems():
            item = source.takeItem(source.row(item))
            name = item.data(Qt.UserRole)
            item.setText(name)
            place = next((r for r in range(target.count())
                          if self._order[target.item(r).data(Qt.UserRole)] > self._order[name]), target.count())
            target.insertItem(place, item)
            item.setSelected(True)
            target.scrollToItem(item)
        target.setFocus()
        self._update()

    def _update(self) -> None:
        for view, count, move in zip(self.lists, self.counts, self.moves):
            frames = view.count()
            count.setText(self.tr("1 frame") if frames == 1 else self.tr("{0} frames").format(frames))
            move.setEnabled(bool(view.selectedItems()))
        self.split_button.setEnabled(all(view.count() for view in self.lists))  # mai un rullino vuoto

    @property
    def second(self) -> list[str]:
        """Le foto del rullino nuovo."""
        view = self.lists[1]
        return [view.item(r).data(Qt.UserRole) for r in range(view.count())]
