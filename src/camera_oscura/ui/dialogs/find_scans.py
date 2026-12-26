"""La finestra che conferma il ricollegamento delle scansioni spostate: compare quando in
una cartella se ne trova solo una parte, o quando non si può essere certi che siano quelle.
Qui non cambia nulla: `outcome` e `choice()` dicono a chi l'ha aperta cosa fare."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from camera_oscura.catalog.relink import RollFile, Search
from camera_oscura.ui.window_place import fit_dialog

NAMES_SHOWN = 12  # nomi scritti nella finestra, poi "e altre N"
CANCEL, ANOTHER, LINK = "cancel", "another", "link"


def breakable(path: str | Path) -> str:
    """Un percorso lungo può andare a capo dopo ogni cartella (spazi invisibili)."""
    return str(path).replace("\\", "\\\u200b").replace("/", "/\u200b")


class FindScansDialog(QDialog):
    def __init__(self, parent, folder: Path, result: Search) -> None:
        super().__init__(parent)
        self.result_, self.outcome = result, CANCEL
        self.setWindowTitle(self.tr("Find the folder"))
        self.setMinimumWidth(600)
        fit_dialog(self)  # schermi stretti
        col = QVBoxLayout(self)
        col.setContentsMargins(22, 18, 22, 18)
        col.setSpacing(12)
        found, total = len(result.found), len(result.found) + len(result.doubtful) + len(result.missing)
        where = breakable(folder)
        self._add(col, self.tr("Found {0} files out of {1}").format(found, total), "dialogTitle")
        if result.missing:
            self._add(col, self.tr("Missing from the folder {0} and its subfolders:").format(where))
            self.names = self._add(col, self._names(result.missing), "fileNames")
        if result.doubtful:
            self._add(col, self.tr("These have the same name but a different file size, so they may be other "
                                   "photos (cameras use the same names again):"))
            self._add(col, self._names(tuple(result.doubtful)), "fileNames")
        self.accept_doubtful = QCheckBox(self.tr("Link these too: they are the right scans"))
        self.accept_doubtful.setVisible(bool(result.doubtful))
        self.accept_doubtful.toggled.connect(self._update)
        col.addWidget(self.accept_doubtful)
        if result.unchecked:
            self._add(col, self.tr("This roll was imported with an earlier version, so the app can only compare the "
                                   "file names. Make sure that {0} is the folder of this roll.").format(where))
        if not result.complete:
            self._add(col, self.tr("The folder is very large and was searched only in part: choose one closer to "
                                   "the scans."))
        self._add(col, self.tr("Picks and edits stay. Your scans are not touched. You can look for the missing files "
                               "later.") if result.missing else
                  self.tr("Picks and edits stay. Your scans are not touched."), "hint")
        foot = QHBoxLayout()
        foot.addStretch(1)
        self.cancel_button = QPushButton(self.tr("Cancel"))
        self.another_button = QPushButton(self.tr("Choose another folder…"))
        self.link_button = QPushButton()
        self.link_button.setObjectName("accentButton")
        for button, outcome in ((self.cancel_button, CANCEL), (self.another_button, ANOTHER), (self.link_button, LINK)):
            button.setAutoDefault(False)  # se no si accende come il pulsante principale
            button.clicked.connect(lambda _on=False, o=outcome: self._close(o))
            foot.addWidget(button)
        col.addLayout(foot)
        self.cancel_button.setFocus()
        self._update()

    def showEvent(self, event) -> None:
        """Alta quanto i testi andati a capo: Qt da solo la apriva più bassa e tagliava l'ultima
        riga (il trattino basso dei nomi spariva). Qui lo stile e la larghezza sono già veri."""
        super().showEvent(event)
        self.layout().activate()
        self.setMinimumHeight(self.layout().totalHeightForWidth(self.width()))

    def _add(self, col: QVBoxLayout, text: str, name: str = "") -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)  # nomi di file e cartelle: testo dell'utente
        col.addWidget(label)
        return label

    def _names(self, files: tuple[RollFile, ...]) -> str:
        names = ", ".join(f.path.name for f in files[:NAMES_SHOWN])
        more = len(files) - NAMES_SHOWN
        return self.tr("{0} and {1} more").format(names, more) if more > 0 else names

    def _update(self) -> None:
        count = len(self.choice())
        self.link_button.setText(self.tr("Link the file found") if count == 1 else
                                 self.tr("Link the {0} files found").format(count))
        self.link_button.setVisible(bool(count))

    def _close(self, outcome: str) -> None:
        self.outcome = outcome
        self.done(QDialog.Rejected if outcome == CANCEL else QDialog.Accepted)

    def choice(self) -> dict[RollFile, Path]:
        """I file da collegare."""
        extra = self.result_.doubtful if self.accept_doubtful.isChecked() else {}
        return {**self.result_.found, **extra}
