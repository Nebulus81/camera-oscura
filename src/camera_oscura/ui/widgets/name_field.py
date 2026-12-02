"""Il nome del rullino (Importa e Rinomina): campo, contatore "12/40" a destra (ambra al limite)
e sotto il campo gli avvisi nello stile degli errori dell'app (`fieldError`, come la data
incompleta nello Sviluppo). L'avviso del limite
dentro il contatore sbordava dal riquadro; un nome vuoto o di soli spazi veniva ignorato in
silenzio. Gli spazi all'inizio e alla fine non fanno mai parte del nome."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget,
)

from camera_oscura.catalog.catalog import ROLL_NAME_MAX


def _restyle(widget: QWidget, name: str) -> None:
    if widget.objectName() != name:
        widget.setObjectName(name)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class NameField(QWidget):
    def __init__(self, accessible: str, limit: int = ROLL_NAME_MAX, parent=None) -> None:
        super().__init__(parent)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.edit = QLineEdit()
        self.edit.setAccessibleName(accessible)
        self.count = QLabel()
        self.count.setObjectName("hint")
        row.addWidget(self.edit, 1)
        row.addWidget(self.count)
        col.addLayout(row)
        self.error = QLabel()
        self.error.setObjectName("fieldError")
        self.error.setWordWrap(True)
        self.error.hide()
        col.addWidget(self.error)
        self.blank_seen = False  # l'errore del nome vuoto solo dopo che l'utente l'ha svuotato o confermato
        self.edit.textChanged.connect(self._changed)
        self.edit.textEdited.connect(self._edited)
        self.set_limit(limit)

    def set_limit(self, limit: int) -> None:
        """Lunghezza massima (anche un testo incollato più lungo si ferma lì)."""
        self.limit = limit
        self.edit.setMaxLength(limit)
        self._changed(self.edit.text())

    def name(self) -> str:
        return self.edit.text().strip()

    def check(self) -> bool:
        """Alla conferma: nome valido? Se no l'errore resta sotto il campo, con il focus lì."""
        self.blank_seen = True
        self._changed(self.edit.text())
        if not self.name():
            self.edit.setFocus()
        return bool(self.name())

    def _edited(self, text: str) -> None:
        if not text.strip():
            self.blank_seen = True
        self._changed(text)

    def _changed(self, text: str) -> None:
        full = len(text) >= self.limit
        self.count.setText(f"{len(text)}/{self.limit}")
        _restyle(self.count, "nameCountFull" if full else "hint")
        if self.blank_seen and not text.strip():
            message = self.tr("Write a name for the roll: it can't be empty or only spaces.")
        elif full:
            message = self.tr("Maximum length: {0} characters.").format(self.limit)
        else:
            message = ""
        self.error.setText(message)
        self.error.setVisible(bool(message))


class RenameDialog(QDialog):
    """La finestra della Rinomina: non si chiude con OK finché il nome non è valido."""

    def __init__(self, parent, old: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Rename Roll"))
        col = QVBoxLayout(self)
        col.addWidget(QLabel(self.tr("Roll name (up to {0} characters)").format(ROLL_NAME_MAX)))
        # un nome già salvato più lungo resta com'è se non lo si cambia (mai accorciato in silenzio)
        self.field = NameField(self.tr("Roll name"), max(ROLL_NAME_MAX, len(old)))
        self.field.edit.setText(old)
        self.field.edit.selectAll()
        self.field.edit.setMinimumWidth(320)
        col.addWidget(self.field)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        col.addWidget(buttons)

    def accept(self) -> None:
        if self.field.check():
            super().accept()


def ask_roll_name(parent, old: str) -> str | None:
    """Il nome nuovo (senza spazi ai bordi), None se annullata."""
    dialog = RenameDialog(parent, old)
    return dialog.field.name() if dialog.exec() == QDialog.Accepted else None
