"""La finestra Importa un rullino.

Una colonna a scorrimento, che si apre larga (circa 1000 px):
1 · Scansioni: la cartella (ogni sottocartella con dei RAW è una sessione) e il nome del rullino.
2 · Pellicola e fotocamera: il profilo pellicola, le pose (24/36) e la fotocamera (metadati).
3 · Sessioni di scansione: per ognuna, campo piatto e scatto di base facoltativi, scelti con
    "Choose file…" (Esplora file sulla cartella della sessione, miniatura incorporata nel RAW).
    Quei due file NON diventano fotogrammi.

La finestra produce solo il file del rullino (core/roll_batch.import_roll_data): niente
conversione; dei RAW si legge solo l'anteprima incorporata dei due file scelti.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton, QScrollArea, QToolButton,
    QToolTip, QVBoxLayout, QWidget,
)

from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.raw_io import embedded_preview
from camera_oscura.core.roll_batch import (
    EXPOSURES, RAW_SUFFIXES, ImportSession, duplicate_frame_names, find_sessions, import_roll_data, raw_files,
)
from camera_oscura.ui.widgets.name_field import NameField
from camera_oscura.ui.themes.theme import svg_icon
from camera_oscura.ui.widgets.notes import step_title
from camera_oscura.ui.widgets.segments import equal_segments
from camera_oscura.ui.window_place import fit_dialog


def _key(text: str) -> QLabel:
    """Etichetta a sinistra di un campo, come in Esporta."""
    label = QLabel(text)
    label.setObjectName("settingsKey")
    label.setFixedWidth(110)
    return label


def _form() -> QFormLayout:
    form = QFormLayout()
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(8)
    form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return form


def _repolish(widget: QWidget, name: str) -> None:
    """Cambia lo stile di un'etichetta (objectName nel foglio di stile del tema)."""
    if widget.objectName() != name:
        widget.setObjectName(name)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def info_button(text: str) -> QToolButton:
    """Il pallino ⓘ: spiegazione al passaggio del mouse e, da tastiera, con Invio/Spazio."""
    button = QToolButton()
    button.setObjectName("infoButton")
    button.setText("i")
    button.setToolTip(text)
    button.setAccessibleName(text)
    button.clicked.connect(lambda: QToolTip.showText(button.mapToGlobal(QPoint(0, button.height())), text, button))
    return button


class FileChoice(QWidget):
    """"Choose file…" + miniatura + nome del file scelto, dentro la cartella della sessione.
    Niente menu a tendina: la rotellina aveva cambiato il campo piatto senza volerlo."""

    def __init__(self, folder: Path, title: str, on_change) -> None:
        super().__init__()
        self.folder, self.title, self.on_change = folder, title, on_change
        self.path: Path | None = None
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.button = QPushButton(self.tr("Choose file…"))
        self.button.setAccessibleName(title)
        self.button.clicked.connect(self.choose)
        self.thumb = QLabel()
        self.thumb.setObjectName("fileThumb")
        self.thumb.setFixedSize(66, 44)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.name = QLabel(self.tr("no file chosen"))
        self.name.setObjectName("mono")
        row.addWidget(self.button)
        row.addWidget(self.thumb)
        row.addWidget(self.name, 1)
        self.thumb.hide()

    def choose(self) -> None:
        pattern = " ".join(f"*{s}" for s in RAW_SUFFIXES)
        path, _ = QFileDialog.getOpenFileName(self, self.title, str(self.path or self.folder),
                                              self.tr("RAW files ({0})").format(pattern))
        if not path:
            return
        path = Path(path)
        if path.parent.resolve() != self.folder.resolve():
            QMessageBox.warning(self, self.title, self.tr(
                "Choose a file inside the folder of this session:\n{0}").format(self.folder))
            return
        self.set_file(path)

    def set_file(self, path: Path | None) -> None:
        self.path = None if path is None else self.folder / Path(path).name
        self.name.setText(self.path.name if self.path else self.tr("no file chosen"))
        data = embedded_preview(self.path) if self.path else None
        pixmap = QPixmap()
        if data and pixmap.loadFromData(data):
            self.thumb.setPixmap(pixmap.scaled(self.thumb.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.thumb.show()
        else:
            self.thumb.hide()
        self.on_change()


class SessionBox(QFrame):
    """Una sessione: i suoi file, il campo piatto e lo scatto di base."""

    def __init__(self, folder: Path, dialog: ImportDialog) -> None:
        super().__init__()
        self.setObjectName("sessionBox")
        self.folder = folder
        self.files = raw_files(folder)
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 10, 12, 10)
        col.setSpacing(6)
        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("sessionTitle")
        head.addWidget(self.title, 1)
        remove = QToolButton()
        remove.setObjectName("removeButton")
        remove.setText("×")
        remove.setToolTip(self.tr("Remove this session"))
        remove.setAccessibleName(self.tr("Remove this session"))
        remove.clicked.connect(lambda: dialog.remove_session(self))
        head.addWidget(remove)
        col.addLayout(head)
        self.subtitle = QLabel()
        self.subtitle.setObjectName("mono")
        col.addWidget(self.subtitle)

        self.flat_yes, self.flat = self._question(
            col, dialog, self.tr("Did you take a shot of the lit panel without film?"),
            self.tr("Flat field: a photo of the light panel with no film, taken with the same lens, "
                    "distance and light. It corrects uneven light and vignetting."),
            self.tr("Yes, this file:"), self.tr("No, skip"), self.tr("Flat field of the session"))
        self.base_yes, self.base = self._question(
            col, dialog, self.tr("Did you photograph a piece of unexposed film?"),
            self.tr("Film base: a shot of a blank piece of the same film (for example the start of the "
                    "roll). It gives a more precise colour of the orange mask; without it the base "
                    "is found automatically on the film border."),
            self.tr("Yes, this file (more precise):"), self.tr("No, automatic (from the film border)"),
            self.tr("Unexposed film of the session"))
        self.error = QLabel()
        self.error.setObjectName("warnNote")
        self.error.setWordWrap(True)
        self.error.hide()
        col.addWidget(self.error)

    def _question(self, col: QVBoxLayout, dialog, question: str, explanation: str, yes: str, no: str,
                  title: str):
        row = QHBoxLayout()
        label = QLabel(question)
        label.setWordWrap(True)
        row.addWidget(label, 1)
        row.addWidget(info_button(explanation))
        col.addLayout(row)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 4)
        yes_button, no_button = QRadioButton(yes), QRadioButton(no)
        group = QButtonGroup(self)
        group.addButton(yes_button)
        group.addButton(no_button)
        no_button.setChecked(True)
        choice = FileChoice(self.folder, title, dialog.update_state)
        choice.setEnabled(False)
        yes_button.toggled.connect(choice.setEnabled)
        yes_button.toggled.connect(dialog.update_state)
        grid.addWidget(yes_button, 0, 0)
        grid.addWidget(choice, 0, 1)
        grid.addWidget(no_button, 1, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        col.addLayout(grid)
        return yes_button, choice

    def session(self) -> ImportSession:
        return ImportSession(self.folder, self.flat.path if self.flat_yes.isChecked() else None,
                             self.base.path if self.base_yes.isChecked() else None)

    def frame_count(self) -> int:
        s = self.session()
        return len(self.files) - len({p for p in (s.flat, s.base_file) if p is not None})

    def valid(self) -> bool:
        """Sì senza file scelto, o lo stesso file per le due cose: non si importa."""
        s = self.session()
        problems = []
        if (self.flat_yes.isChecked() and s.flat is None) or (self.base_yes.isChecked() and s.base_file is None):
            problems.append(self.tr("Choose the file, or answer No."))
        if s.flat is not None and s.flat == s.base_file:
            problems.append(self.tr("Flat field and film base must be two different files."))
        self.error.setText("\n".join(problems))
        self.error.setVisible(bool(problems))
        return not problems

    def update_titles(self, number: int) -> None:
        self.title.setText(self.tr("Session {0} · {1}").format(number, self.folder.name or self.folder))
        first, last = self.files[0].stem, self.files[-1].stem
        self.subtitle.setText((self.tr("{0} – {1} · 1 file") if len(self.files) == 1 else self.tr(
            "{0} – {1} · {2} files")).format(first, last, len(self.files)))


class _LayoutButton(QPushButton):
    """Pulsante con un layout dentro (icona e due righe): alto quanto il suo contenuto. Un
    QPushButton misura solo il proprio testo e il `min-height` del foglio di stile (32 px) vince
    su `setMinimumHeight`: le due righe si sovrapporrebbero."""

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return hint.expandedTo(self.layout().sizeHint()) if self.layout() else hint

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return hint.expandedTo(self.layout().minimumSize()) if self.layout() else hint


class ImportDialog(QDialog):
    """`exec()`; se accettata, `root`, `roll_name` e `roll_data()` danno il rullino."""

    def __init__(self, parent=None, folder: Path | None = None, film_profile: str | None = None,
                 start_folder: Path | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Import a Roll"))
        self.setMinimumSize(900, 560)
        self.resize(1000, 700)  # una colonna, ma larga
        fit_dialog(self)  # schermi stretti
        self.root: Path | None = None
        self.start_folder = start_folder  # Impostazioni › General › Import from
        self.sessions: list[SessionBox] = []

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        head = QFrame()
        head.setObjectName("orderHeader")  # come Esporta: filo tratteggiato sotto
        head_col = QHBoxLayout(head)
        head_col.setContentsMargins(22, 16, 22, 12)
        head_col.setSpacing(14)
        title = QLabel(self.tr("Import a roll"))
        title.setObjectName("orderTitle")
        subtitle = QLabel(self.tr("Your scans stay where they are: Camera Oscura never changes them"))
        subtitle.setObjectName("mono")
        head_col.addWidget(title, 0, Qt.AlignBottom)
        head_col.addWidget(subtitle, 1, Qt.AlignBottom)
        col.addWidget(head)

        body = QWidget()
        body_col = QVBoxLayout(body)
        body_col.setContentsMargins(22, 6, 22, 12)
        body_col.setSpacing(8)

        body_col.addWidget(step_title(1, self.tr("Scans")))
        # Sempre visibile, non un suggerimento: un rullino misto falsa i livelli comuni
        self.mixed_note = QLabel(self.tr(
            "One roll = one film, developed together and scanned with the same light. Different films "
            "or scans: import them as separate rolls (or sessions)."))
        self.mixed_note.setObjectName("hint")
        self.mixed_note.setWordWrap(True)
        body_col.addWidget(self.mixed_note)
        # Campo della cartella neutro e "Browse…" a pillola, come in Esporta; il campo stesso è
        # un pulsante (clic = scegli la cartella)
        self.folder_button = _LayoutButton()
        self.folder_button.setObjectName("folderField")
        self.folder_button.setAccessibleName(self.tr("Choose the folder with the scans"))
        self.folder_button.clicked.connect(self.choose_folder)
        box = QHBoxLayout(self.folder_button)
        box.setContentsMargins(10, 8, 10, 8)
        box.setSpacing(10)
        icon = QLabel()
        icon.setPixmap(svg_icon("folder", QApplication.palette().color(QPalette.WindowText).name(), 20)
                       .pixmap(20, 20))
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.found_label = QLabel(self.tr("Choose the folder with your scans…"))
        self.found_label.setObjectName("folderTitle")
        self.folder_label = QLabel(self.tr("Each subfolder with RAW files is a session"))
        self.folder_label.setObjectName("mono")
        texts.addWidget(self.found_label)
        texts.addWidget(self.folder_label)
        self.change_label = QPushButton(self.tr("Browse…"))
        self.change_label.setObjectName("pillButton")
        self.change_label.clicked.connect(self.choose_folder)
        for widget in (icon, self.found_label, self.folder_label):
            widget.setAttribute(Qt.WA_TransparentForMouseEvents)
        box.addWidget(icon, 0, Qt.AlignTop)
        box.addLayout(texts, 1)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_button, 1)
        folder_row.addWidget(self.change_label, 0, Qt.AlignVCenter)
        body_col.addLayout(folder_row)
        form = _form()
        # campo, contatore "12/40" e avvisi sotto il campo
        self.name_field = NameField(self.tr("Roll name"))
        self.name_edit, self.name_count = self.name_field.edit, self.name_field.count
        form.addRow(_key(self.tr("Roll name")), self.name_field)
        body_col.addLayout(form)

        body_col.addWidget(step_title(2, self.tr("Film and camera")))
        form = _form()
        self.film_combo = QComboBox()
        for profile_id, profile in builtin_profiles().items():
            self.film_combo.addItem(profile.name, profile_id)
        # Ultimo profilo usato; la prima volta nessuno: va scelto
        self.film_combo.setPlaceholderText(self.tr("Choose the film…"))
        self.film_combo.setCurrentIndex(self.film_combo.findData(film_profile) if film_profile else -1)
        self.film_combo.setAccessibleName(self.tr("Film"))
        self.film_combo.currentIndexChanged.connect(self.update_state)
        film_row = QHBoxLayout()
        film_row.addWidget(self.film_combo, 1)
        film_row.addWidget(info_button(self.tr(
            "Choose the profile of the film you really used: it sets how the negative is inverted. "
            "If your film is not in the list, use the generic C-41 profile.")))
        form.addRow(_key(self.tr("Film")), film_row)
        seg = QFrame()
        seg.setObjectName("segmented")
        seg_row = QHBoxLayout(seg)
        seg_row.setContentsMargins(2, 2, 2, 2)
        seg_row.setSpacing(2)
        self.exposures = QButtonGroup(self)
        for count in EXPOSURES:
            button = QToolButton()
            button.setObjectName("segment")
            button.setCheckable(True)
            button.setText(self.tr("{0} exposures").format(count))
            self.exposures.addButton(button, count)
            seg_row.addWidget(button)
        equal_segments(self.exposures.buttons())
        self.exposures.button(36).setChecked(True)
        self.exposures.idClicked.connect(lambda _id: self.update_state())
        exp_row = QHBoxLayout()
        exp_row.addWidget(seg)
        exp_row.addStretch(1)
        form.addRow(_key(self.tr("Roll")), exp_row)
        self.camera_edit = QLineEdit()
        self.camera_edit.setPlaceholderText(self.tr("e.g. Canon AE-1 Program (optional)"))
        self.camera_edit.setAccessibleName(self.tr("Film camera"))
        form.addRow(_key(self.tr("Camera")), self.camera_edit)
        body_col.addLayout(form)
        hint = QLabel(self.tr("The camera is written in the metadata of the exported files. "
                              "The film profile can be changed later in Develop."))
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        body_col.addWidget(hint)

        session_head = QHBoxLayout()
        sessions_title = step_title(3, self.tr("Scan sessions"))
        session_head.addWidget(sessions_title)
        session_head.addWidget(info_button(self.tr(
            "A session is a group of shots taken without changing lens, distance or light. If you "
            "switched the camera off or moved something, it is a new session. Each subfolder of "
            "the scans folder is a session.")), 0, Qt.AlignBottom)
        session_head.addStretch(1)
        body_col.addLayout(session_head)
        optional = QLabel(self.tr("Flat field and film base are optional."))
        optional.setObjectName("hint")
        body_col.addWidget(optional)
        self.no_sessions = QLabel(self.tr("Choose a folder with RAW files: its sessions appear here."))
        self.no_sessions.setObjectName("placeholder")
        body_col.addWidget(self.no_sessions)
        self.sessions_col = QVBoxLayout()
        self.sessions_col.setSpacing(8)
        body_col.addLayout(self.sessions_col)
        self.add_button = QPushButton(self.tr("+  Add a session"))
        self.add_button.setToolTip(self.tr("Add another folder of scans of the same roll"))
        self.add_button.clicked.connect(self.add_session_folder)
        self.add_button.setObjectName("quietButton")
        body_col.addWidget(self.add_button, 0, Qt.AlignLeft)
        body_col.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("dialogBody")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        col.addWidget(scroll, 1)

        foot = QFrame()
        foot.setObjectName("dialogFooter")
        foot_row = QHBoxLayout(foot)
        foot_row.setContentsMargins(22, 12, 22, 12)
        self.count_hint = QLabel()
        self.count_hint.setObjectName("hint")
        self.count_hint.setWordWrap(True)
        foot_row.addWidget(self.count_hint, 1)
        cancel = QPushButton(self.tr("Cancel"))
        cancel.clicked.connect(self.reject)
        self.import_button = QPushButton()
        self.import_button.setObjectName("accentButton")
        self.import_button.setDefault(True)
        self.import_button.clicked.connect(self.accept)
        foot_row.addWidget(cancel)
        foot_row.addWidget(self.import_button)
        col.addWidget(foot)

        if folder is not None:
            self.set_folder(folder)
        self.update_state()


    # ------------------------------------------------------------------ cartelle e sessioni

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self.tr("Folder with the scans of the roll"),
                                                  str(self.start_folder or ""))
        if folder:
            self.set_folder(Path(folder))

    def set_folder(self, folder: Path) -> None:
        self.root = Path(folder)
        for box in list(self.sessions):
            self.remove_session(box, update=False)
        for session in find_sessions(self.root):
            self.add_session(session, update=False)
        # percorso accorciato al centro (una riga), intero nel suggerimento
        metrics = self.folder_label.fontMetrics()
        self.folder_label.setText(metrics.elidedText(str(self.root), Qt.ElideMiddle, 640))
        self.folder_button.setToolTip(str(self.root))
        self.change_label.setText(self.tr("Change…"))
        self.name_edit.setText(self.root.name)
        self.update_state()

    def add_session_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self.tr("Folder of another scan session"))
        if folder:
            if self.root is None:
                self.root = Path(folder)
                self.name_edit.setText(self.root.name)
            self.add_session(Path(folder))

    def add_session(self, folder: Path, update: bool = True) -> None:
        if not raw_files(folder) or any(b.folder == folder for b in self.sessions):
            return
        box = SessionBox(folder, self)
        self.sessions.append(box)
        self.sessions_col.addWidget(box)
        if update:
            self.update_state()

    def remove_session(self, box: SessionBox, update: bool = True) -> None:
        self.sessions.remove(box)
        box.setParent(None)
        box.deleteLater()
        if update:
            self.update_state()

    # ------------------------------------------------------------------ stato e risultato

    def frame_count(self) -> int:
        return sum(box.frame_count() for box in self.sessions)

    def update_state(self) -> None:
        for number, box in enumerate(self.sessions, start=1):
            box.update_titles(number)
        files = sum(len(box.files) for box in self.sessions)
        if self.root is not None:
            self.found_label.setText((self.tr("1 RAW file found") if files == 1 else self.tr("{0} RAW files found")).format(files))
        self.no_sessions.setVisible(not self.sessions)
        if self.root is not None and not self.sessions:  # cartella vuota o senza RAW
            self.no_sessions.setText(self.tr("No RAW files in this folder or in its subfolders "
                                             "(CR3, RAF, NEF, ARW, DNG, ORF…)."))
        count = self.frame_count()
        valid = all([box.valid() for box in self.sessions])  # lista: ogni sessione mostra il suo errore
        film = self.film_profile() is not None
        duplicates = duplicate_frame_names(self.roll_data()) if valid and self.sessions else []
        self.import_button.setText((self.tr("Import 1 scan") if count == 1 else self.tr("Import {0} scans")).format(count))
        self.import_button.setEnabled(count > 0 and valid and film and not duplicates)
        exposures = self.exposures.checkedId()
        _repolish(self.count_hint, "warnNote" if duplicates else "hint")
        if duplicates:  # il nome identifica il fotogramma: due file con lo stesso nome non si importano
            shown = ", ".join(duplicates[:5]) + (" …" if len(duplicates) > 5 else "")
            self.count_hint.setText(self.tr(
                "Some scans have the same name ({0}), for example a CR3 and a DNG of the same shot, or two "
                "sessions with the same file names. Keep only one file per name in these folders, or "
                "remove one of the sessions.").format(shown))
        elif not film:
            self.count_hint.setText(self.tr("Choose the film to import the roll."))
        elif count > exposures:
            self.count_hint.setText(self.tr("{0} scans for a {1}-exposure roll: maybe some frames were "
                                            "scanned twice. You can reject the copies with X.").format(count, exposures))
        else:
            self.count_hint.setText("")

    def accept(self) -> None:
        """Importa: con un nome vuoto o di soli spazi l'errore sotto il campo, la finestra resta."""
        if self.name_field.check():
            super().accept()

    @property
    def roll_name(self) -> str:
        return self.name_edit.text().strip()

    def film_profile(self) -> str | None:
        return self.film_combo.currentData()

    def roll_data(self) -> dict:
        """Il file del rullino delle scelte fatte (formato di core/roll_batch.py)."""
        return import_roll_data(self.root, [b.session() for b in self.sessions], self.film_profile(),
                                self.camera_edit.text(), self.exposures.checkedId())
