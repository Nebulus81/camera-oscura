"""La finestra Esporta (un "ordine di stampa":
intestazione con il filo tratteggiato, passi numerati, a destra l'anteprima del JPEG con il
bordo e la nota su rumore e nitidezza; avviso del DNG compresso solo con la casella spuntata).

A sinistra una colonna a scorrimento, nell'ordine:
1 · Quali fotogrammi: il corrente, i selezionati, gli scelti (P) o il rullino intero; gli
    scartati (X) restano fuori, a meno della spunta (il corrente si esporta sempre).
2 · Formato principale: DNG (consigliato), TIFF 16 bit, solo JPEG; profilo di resa (Neutro).
3 · Dimensione e bordi: lato lungo (originale / 2160 / 1080, non per il DNG) e "solo fotogramma".
4 · JPEG: "anche un JPEG", qualità, spazio colore, cornice pellicola con anteprima.
5 · Metadati e destinazione: dati del rullino, cartella, compressione del DNG.

Le scelte che non valgono per il formato scelto restano visibili ma spente (spente e
attenuate, non nascoste). Gli errori stanno sotto il loro campo.
Le scelte si ricordano nelle preferenze (QSettings, chiavi "export/…"); un valore rovinato
nelle preferenze torna a quello di partenza. La finestra non scrive file: dà le scelte.
"""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QProgressBar, QPushButton, QRadioButton, QScrollArea, QSpinBox, QToolButton,
    QVBoxLayout, QWidget,
)

from camera_oscura.catalog.catalog import CatalogFrame, REJECT
from camera_oscura.core.export.defaults import QUALITY_CHOICES, builtin_export_defaults
from camera_oscura.core.export.files import SPACE_ADOBE_RGB, SPACE_SRGB
from camera_oscura.core.export.film_frame import (
    ERR_FORMAT, ERR_NO_HOLES, ERR_NO_WINDOW, ERR_TOO_SMALL, ERR_TRANSPARENT, FilmFrame, FilmFrameError,
    apply_film_frame, builtin_available, builtin_film_frame, frame_data, load_film_frame, scaled,
    user_frame_mismatch,
)
from camera_oscura.core.export.files import ExportError
from camera_oscura.core.export.frame_export import (
    DEFAULT_TEMPLATE, ERR_FILE_NAME_TOO_LONG, ERR_UNKNOWN_PLACEHOLDER, FORMAT_DNG, FORMAT_JPEG,
    FORMAT_TIFF, LONG_SIDES, MAIN_FORMATS, STEP_CONVERT, STEP_CONVERT_DNG, STEP_WRITE, SUFFIXES, ExportOptions,
    file_stems,
)
from camera_oscura.ui.dialogs.import_roll import _repolish, info_button
from camera_oscura.ui.export_job import CANCEL_AFTER_FRAME, CANCEL_NOW
from camera_oscura.ui.prefs import pref_bool
from camera_oscura.ui.themes.theme import svg_icon
from camera_oscura.ui.widgets.notes import step_title, warning_box
from camera_oscura.ui.widgets.segments import equal_segments
from camera_oscura.ui.window_place import fit_dialog

SCOPE_CURRENT, SCOPE_SELECTED, SCOPE_PICKED, SCOPE_ROLL = "current", "selected", "picked", "roll"
SCOPES = (SCOPE_CURRENT, SCOPE_SELECTED, SCOPE_PICKED, SCOPE_ROLL)
QUALITY_CUSTOM = "custom"
BORDER_NONE, BORDER_STANDARD, BORDER_CUSTOM = "none", "standard", "file"  # valori unici tra i segmenti
BORDERS = (BORDER_NONE, BORDER_STANDARD, BORDER_CUSTOM)
PREVIEW_SIDE = 260  # pixel dell'anteprima della cornice
CARD_W, CARD_H = 180, 84  # schede del formato principale, misura fissa
MIN_W, START_W = 880, 1020  # larghezza minima e di partenza della finestra
LONG_SIDE_WIDTH = 160  # pixel del menu "Long side"
LABEL_WIDTH = 110  # colonna delle etichette
PREVIEW_ARROW = 22  # larghezza delle frecce ai lati dell'anteprima
FILES_GAP = 22  # spazio in più tra "2 / 4 · nome" e "Files that will be created"
PREVIEW_W, PREVIEW_H = 284 - 2 * PREVIEW_ARROW, 220  # l'anteprima del JPEG nella colonna di destra
PREVIEW_FRAME_SIDE = 1000  # l'anteprima compone su una copia ridotta della cornice

KEY = "export/"


def _choice(settings: QSettings, key: str, choices, default):
    value = settings.value(KEY + key)
    return value if value in choices else default


def _flag(settings: QSettings, key: str, default: bool) -> bool:
    return pref_bool(settings, KEY + key, default)


def stored_compress(settings: QSettings) -> bool:
    """"Compress the DNG": UNA sola preferenza per la finestra Esporta e le Impostazioni, spenta di
    partenza; acceso solo con un "true" vero (preferenze vecchie o rovinate = spento)."""
    return _flag(settings, "compress_dng", False)


def stored_template(settings: QSettings) -> str:
    """Il modello del nome dei file dalle preferenze. Vuoto = il nome della scansione; un "{name}"
    da solo diventa vuoto: stesso risultato."""
    value = settings.value(KEY + "file_name")
    if not isinstance(value, str) or value.strip() == "{name}":
        return DEFAULT_TEMPLATE
    return value.strip()


def file_name_tip(widget) -> str:
    """Il pallino ⓘ del nome dei file (Esporta e Impostazioni): le regole e i segnaposto."""
    return QCoreApplication.translate("ExportDialog",
        "Empty: every file keeps the name of its scan. A name you write: with one frame the file gets "
        "exactly that name, with several a number is added (_01, _02…). Placeholders, used exactly as "
        "written: {name} = name of the scan, {roll} = roll name, {n} = frame number in the roll. The "
        "extension is added for you.")


def _int(settings: QSettings, key: str, default: int | None, valid) -> int | None:
    """Un intero dalle preferenze; testo non numerico o fuori dai valori validi → default."""
    value = settings.value(KEY + key)
    if value in (None, "", "original"):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if valid(number) else default


def writable_folder(folder: Path) -> str | None:
    """None se nella cartella si può scrivere, altrimenti il motivo (codice)."""
    if not folder.is_dir():
        return "folder_missing"
    try:
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError:
        return "folder_not_writable"
    return None


class _Card(QFrame):
    """Scheda del formato: un clic in qualunque punto sceglie il suo formato."""

    radio: QRadioButton

    def set_selected(self, on: bool) -> None:
        """Scheda scelta tutta evidenziata (proprietà "selected" nel foglio di stile)."""
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        event.accept()  # così il rilascio arriva qui

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.radio.setChecked(True)
        super().mouseReleaseEvent(event)


class ExportDialog(QDialog):
    """`exec()`; se accettata, `names()`, `options()` e `folder` dicono cosa esportare."""

    def __init__(self, parent, settings: QSettings, roll_name: str, frames: list[CatalogFrame],
                 current: str | None, selected: list[str], metadata_summary: str = "",
                 frame_text: str = "", thumbnail_of: Callable[[str], Path] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Export"))
        self.setMinimumSize(MIN_W, 600)
        self.prefs = settings
        self.frames = list(frames)  # nome, segno P/X e scansione presente
        self.current, self.selected = current, [n for n in selected if any(f.name == n for f in self.frames)]
        self.thumbnail_of = thumbnail_of  # fotogramma -> miniatura (già girata come nello Sviluppo)
        self.preview_index = 0  # quale foto del lotto mostra l'anteprima (frecce)
        self._preview_names: list[str] = []  # il lotto per cui vale l'indice
        self._preview_key: tuple | None = None  # l'anteprima si ricompone solo se cambia qualcosa
        self._preview_cache: dict[tuple, QPixmap] = {}  # la mostrata e la precedente: tornare indietro è subito
        self._shown_key: tuple | None = None
        self.custom_frame: FilmFrame | None = None
        self._small_frames: dict[int, tuple[FilmFrame, FilmFrame]] = {}  # id cornice -> (cornice, ridotta)
        self.border_path: Path | None = None
        self.folder: Path | None = None

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        head = QFrame()
        head.setObjectName("orderHeader")  # intestazione dell'ordine di stampa, filo tratteggiato sotto
        head_col = QHBoxLayout(head)
        head_col.setContentsMargins(22, 16, 22, 12)
        head_col.setSpacing(14)
        self.title = QLabel()
        self.title.setObjectName("orderTitle")
        self.subtitle = QLabel()
        self.subtitle.setObjectName("mono")
        self.subtitle.setMinimumWidth(80)
        self.roll_name = roll_name
        head_col.addWidget(self.title, 0, Qt.AlignBottom)
        head_col.addWidget(self.subtitle, 1, Qt.AlignBottom)
        col.addWidget(head)

        self.order_summary = QLabel()  # "ORDINE DI STAMPA / 6 DNG + 6 JPEG" in alto a destra
        self.order_summary.setObjectName("paperHead")
        self.order_summary.setAlignment(Qt.AlignRight | Qt.AlignBottom)
        head_col.addWidget(self.order_summary, 0, Qt.AlignBottom)

        body = QWidget()
        b = QVBoxLayout(body)
        b.setContentsMargins(22, 6, 22, 12)
        b.setSpacing(6)

        def labelled(text: str) -> QLabel:
            label = QLabel(text)
            label.setObjectName("settingsKey")
            label.setFixedWidth(LABEL_WIDTH)
            return label

        # 1 · fotogrammi
        b.addWidget(step_title(1, self.tr("Which frames")))
        self.scope = QComboBox()
        self.scope.setAccessibleName(self.tr("Frames to export"))
        self.scope.setMinimumWidth(240)
        self.include_rejected = QCheckBox(self.tr("Include rejected frames (X)"))
        self.include_rejected.setChecked(_flag(settings, "include_rejected", False))
        scope_row = QHBoxLayout()
        scope_row.addWidget(self.scope)
        scope_row.addSpacing(12)
        scope_row.addWidget(self.include_rejected)
        scope_row.addStretch(1)
        b.addLayout(scope_row)
        for scope in SCOPES:
            self.scope.addItem("", scope)
        self.scope.setCurrentIndex(SCOPES.index(_choice(settings, "scope", SCOPES, SCOPE_SELECTED)))
        self.scope.currentIndexChanged.connect(self.update_state)
        self.include_rejected.toggled.connect(self.update_state)
        self.missing_note = QLabel()
        self.missing_note.setObjectName("hint")
        self.missing_note.setWordWrap(True)
        b.addWidget(self.missing_note)

        # 2 · formato principale, poi le opzioni del JPEG (sezione piatta)
        b.addWidget(step_title(2, self.tr("Main format")))
        cards = QHBoxLayout()
        self.formats = QButtonGroup(self)
        no_sharpening = self.tr("No sharpening and no noise reduction from Camera Oscura: you set them in "
                                "Lightroom or Photoshop. Noise reduction is off everywhere, to keep the grain.")
        texts = {
            FORMAT_DNG: (self.tr("Linear DNG"), self.tr("For Lightroom: you edit it like a RAW"), no_sharpening),
            FORMAT_TIFF: (self.tr("16-bit TIFF"), self.tr("ProPhoto, for Photoshop"), no_sharpening),
            FORMAT_JPEG: (self.tr("JPEG only"), self.tr("Ready to share"), ""),
        }
        for index, fmt in enumerate(MAIN_FORMATS):
            title, sub, tip = texts[fmt]
            card = _Card()
            card.setObjectName("formatCard")
            card_col = QVBoxLayout(card)
            radio = QRadioButton(title)
            radio.setToolTip(tip)
            card.setToolTip(tip)
            note = QLabel(sub)
            note.setObjectName("hint")
            note.setWordWrap(True)
            card_col.addWidget(radio)
            card_col.addWidget(note)
            card.radio = radio
            radio.toggled.connect(card.set_selected)
            self.formats.addButton(radio, index)
            # Misura fissa: cambiando formato le schede non si stringono e
            # non si allargano, qualunque sia la larghezza della finestra
            card.setFixedSize(CARD_W, CARD_H)
            cards.addWidget(card)
        cards.addStretch(1)
        b.addLayout(cards)
        main = _choice(settings, "main_format", MAIN_FORMATS, FORMAT_DNG)
        self.formats.button(MAIN_FORMATS.index(main)).setChecked(True)
        self.formats.idToggled.connect(lambda _id, on: on and self.update_state())
        self.also_jpeg = QCheckBox(self.tr("Also a JPEG"))
        keep = self.also_jpeg.sizePolicy()
        keep.setRetainSizeWhenHidden(True)  # con "JPEG only" il suo spazio resta: Quality non si sposta
        self.also_jpeg.setSizePolicy(keep)
        self.also_jpeg.setChecked(_flag(settings, "also_jpeg", True))
        self.also_jpeg.toggled.connect(self.update_state)
        self.jpeg_options = QWidget()  # qualità e spazio colore: spenti senza JPEG
        jo = QVBoxLayout(self.jpeg_options)
        jo.setContentsMargins(0, 0, 0, 0)
        jo.setSpacing(6)
        quality_row = QHBoxLayout()
        quality_row.addWidget(self.also_jpeg)
        quality_row.addSpacing(16)
        quality_row.addWidget(QLabel(self.tr("Quality")))
        self.quality = self._segmented(quality_row, [
            (c, {"low": self.tr("Low"), "medium": self.tr("Medium"), "high": self.tr("High")}[c])
            for c in QUALITY_CHOICES] + [(QUALITY_CUSTOM, self.tr("Custom"))])
        defaults = builtin_export_defaults()
        self.quality_value = QSpinBox()
        self.quality_value.setRange(1, 100)
        self.quality_value.setAccessibleName(self.tr("Custom JPEG quality"))
        self.quality_value.setValue(_int(settings, "quality_custom", defaults.jpeg_quality["high"],
                                         lambda n: 1 <= n <= 100))
        quality_row.addWidget(self.quality_value)
        quality_row.addStretch(1)
        quality = _choice(settings, "quality", (*QUALITY_CHOICES, QUALITY_CUSTOM), "high")
        self.quality.button(self._ids[QUALITY_CUSTOM if quality == QUALITY_CUSTOM else quality]).setChecked(True)
        self.quality.idToggled.connect(lambda _id, on: on and self.update_state())
        b.addLayout(quality_row)
        space_row = QHBoxLayout()
        space_row.addWidget(labelled(self.tr("Color space")))
        self.space = self._segmented(space_row, [(SPACE_SRGB, self.tr("sRGB · web")),
                                                 (SPACE_ADOBE_RGB, self.tr("Adobe RGB · print"))])
        space_row.addStretch(1)
        self.space.button(self._ids[_choice(settings, "color_space", (SPACE_SRGB, SPACE_ADOBE_RGB),
                                            SPACE_SRGB)]).setChecked(True)
        jo.addLayout(space_row)
        b.addWidget(self.jpeg_options)

        # 3 · dimensione e bordo
        b.addWidget(step_title(3, self.tr("Size and border")))
        self.long_side = QComboBox()
        for side in LONG_SIDES:
            self.long_side.addItem(self.tr("Original") if side is None else self.tr("{0} px").format(side), side)
        saved = _int(settings, "long_side", None, lambda n: n in LONG_SIDES)
        self.long_side.setCurrentIndex(LONG_SIDES.index(saved))
        self.long_side.setAccessibleName(self.tr("Long side"))
        self.long_side_note = QLabel(self.tr("The DNG always keeps the original size."))
        self.long_side_note.setObjectName("hint")
        self.long_side_note.setWordWrap(True)  # va a capo invece di allargare la finestra
        # Larghezza fissa: uguale con DNG, TIFF e JPEG (la nota accanto compare solo con il DNG e
        # non deve allungare né accorciare il menu)
        self.long_side.setFixedWidth(LONG_SIDE_WIDTH)
        self.frame_only = QCheckBox(self.tr("Frame only"))
        self.frame_only.setChecked(_flag(settings, "frame_only", True))
        side_row = QHBoxLayout()
        side_row.addWidget(labelled(self.tr("Long side")))
        side_row.addWidget(self.long_side)
        side_row.addSpacing(12)
        side_row.addWidget(self.frame_only)
        side_row.addWidget(info_button(self.tr(
            "Crops the scan to the frame. In the DNG the borders stay in the file and the crop can be "
            "undone in Lightroom; in TIFF and JPEG the crop is final. Without it you export the whole "
            "scan, borders included.")))
        side_row.addSpacing(8)
        side_row.addWidget(self.long_side_note)
        side_row.addStretch(1)
        b.addLayout(side_row)
        # bordo del JPEG (cornice pellicola)
        border_row = QHBoxLayout()
        border_row.addWidget(labelled(self.tr("JPEG border")))
        self.border = self._segmented(border_row, [(BORDER_NONE, self.tr("None")),
                                                   (BORDER_STANDARD, self.tr("Film strip")),
                                                   (BORDER_CUSTOM, self.tr("My border…"))])
        border_row.addWidget(info_button(self.tr(
            "A film-strip border around the photo, only in the JPEG. The photo is not resized or "
            "touched: the border is scaled to it. “My border”: an image of yours with a solid black "
            "area (not transparent) where the photo goes.")))
        border_row.addStretch(1)
        b.addLayout(border_row)
        # Cornice incorporata: se il file manca la scelta si spegne
        self.builtin_ok = builtin_available()
        if not self.builtin_ok:
            strip = self.border.button(self._ids[BORDER_STANDARD])
            strip.setEnabled(False)
            strip.setToolTip(self.tr("The film-strip border is not included in this copy of Camera Oscura. "
                                     "You can use your own with “My border…”."))
            missing = QLabel(strip.toolTip())
            missing.setObjectName("hint")
            missing.setWordWrap(True)
            b.addWidget(missing)
        self.border_file = QPushButton(self.tr("Choose file…"))
        self.border_file.clicked.connect(self.choose_border)
        self.border_name = QLabel(self.tr("no file chosen"))
        self.border_name.setObjectName("mono")
        file_row = QHBoxLayout()
        file_row.addSpacing(LABEL_WIDTH + 6)
        file_row.addWidget(self.border_file)
        file_row.addWidget(self.border_name, 1)
        b.addLayout(file_row)
        self.border_error = QLabel()
        self.border_error.setObjectName("fieldError")
        self.border_error.setWordWrap(True)
        b.addWidget(self.border_error)
        # Cornice dell'utente con proporzioni diverse dalle foto (resta com'è): avviso
        # sempre visibile finché vale, non un suggerimento al passaggio del mouse
        self.border_shape_warning = warning_box(self.tr(
            "Your border has a different shape from some of these photos (for example square or "
            "panoramic): it stays as it is, with more black around those photos."), lambda: None)
        self.border_shape_warning.ok.hide()
        self.border_shape_warning.hide()
        b.addWidget(self.border_shape_warning)
        # Testo vuoto di partenza: il nome della pellicola è solo un suggerimento
        self.border_text = QLineEdit("")
        self.border_text.setMaxLength(frame_data().max_chars)
        self.border_text.setPlaceholderText(self.tr("e.g. {0}").format(frame_text) if frame_text
                                            else self.tr("e.g. the film name"))
        self.border_text.setAccessibleName(self.tr("Text on the border"))
        self.border_text.setToolTip(self.tr("Printed along the edge of the strip, like the film name on real "
                                            "film. Empty: no text, and the border shrinks to the holes."))
        self.border_text.textChanged.connect(self.update_preview)
        self.border_font = QComboBox()
        self.border_font.setAccessibleName(self.tr("Font of the text"))
        for font in frame_data().fonts:
            self.border_font.addItem(font.name, font.id)
        saved_font = settings.value(KEY + "border_font")
        index = self.border_font.findData(saved_font) if isinstance(saved_font, str) else -1
        self.border_font.setCurrentIndex(index if index >= 0 else self.border_font.findData(frame_data().default_font))
        self.border_font.currentIndexChanged.connect(self.update_preview)
        text_row = QHBoxLayout()
        text_row.addWidget(labelled(self.tr("Text")))
        text_row.addWidget(self.border_text, 1)
        text_row.addWidget(info_button(self.border_text.toolTip()))
        text_row.addSpacing(10)
        text_row.addWidget(QLabel(self.tr("Font")))
        text_row.addWidget(self.border_font)
        b.addLayout(text_row)
        saved_border = _choice(settings, "border", BORDERS, BORDER_NONE)
        border_path = settings.value(KEY + "border_file")
        if isinstance(border_path, str) and border_path:
            self._load_border(Path(border_path), quiet=True)
        if (saved_border == BORDER_CUSTOM and self.custom_frame is None) or (
                saved_border == BORDER_STANDARD and not self.builtin_ok):
            saved_border = BORDER_NONE  # file sparito o non più valido: si riparte senza cornice
        self.border.button(self._ids[saved_border]).setChecked(True)
        self.border.idToggled.connect(lambda _id, on: on and self.update_state())
        # nome dei file (modello con segnaposto)
        self.file_name = QLineEdit(stored_template(settings))
        self.file_name.setAccessibleName(self.tr("File name"))
        self.file_name.setPlaceholderText(self.tr("Name of the scan"))
        self.file_name.setToolTip(file_name_tip(self))
        self.file_name.textChanged.connect(self.update_state)
        self.file_name.setFixedWidth(240)
        name_row = QHBoxLayout()
        name_row.addWidget(labelled(self.tr("File names")))
        name_row.addWidget(self.file_name)
        name_row.addWidget(info_button(self.file_name.toolTip()))
        self.file_name_preview = QLabel()
        self.file_name_preview.setObjectName("mono")
        name_row.addWidget(self.file_name_preview, 1)
        b.addLayout(name_row)
        self.file_name_error = QLabel()
        self.file_name_error.setObjectName("fieldError")
        self.file_name_error.setWordWrap(True)
        b.addWidget(self.file_name_error)

        # 4 · dati e cartella
        b.addWidget(step_title(4, self.tr("Data and folder")))
        self.write_metadata = QCheckBox(self.tr("Write the roll data"))
        self.write_metadata.setChecked(_flag(settings, "write_metadata", True))
        meta_row = QHBoxLayout()
        meta_row.addWidget(self.write_metadata)
        if metadata_summary:
            summary = QLabel(f"({metadata_summary})")
            summary.setObjectName("hint")
            meta_row.addWidget(summary, 1)
        else:
            meta_row.addStretch(1)
        b.addLayout(meta_row)
        # Campo della cartella neutro (non arancione) con l'icona; "Browse…" a pillola piena
        self.folder_button = QPushButton()
        self.folder_button.setObjectName("folderField")
        self.folder_button.setAccessibleName(self.tr("Choose the destination folder"))
        self.folder_button.clicked.connect(self.choose_folder)
        box = QHBoxLayout(self.folder_button)
        box.setContentsMargins(10, 0, 10, 0)
        self.folder_icon = QLabel()
        self.folder_icon.setFixedSize(16, 16)
        self.folder_label = QLabel(self.tr("Choose the destination folder…"))
        self.folder_label.setObjectName("folderTitle")
        for widget in (self.folder_icon, self.folder_label):
            widget.setAttribute(Qt.WA_TransparentForMouseEvents)
        box.addWidget(self.folder_icon)
        box.addWidget(self.folder_label, 1)
        browse = QPushButton(self.tr("Browse…"))
        browse.setObjectName("pillButton")
        browse.clicked.connect(self.choose_folder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_button, 1)
        folder_row.addWidget(browse)
        b.addLayout(folder_row)
        self.folder_error = QLabel()
        self.folder_error.setObjectName("fieldError")
        self.folder_error.setWordWrap(True)
        b.addWidget(self.folder_error)
        self.show_folder = QCheckBox(self.tr("Show the folder at the end"))
        self.show_folder.setChecked(_flag(settings, "show_folder", True))
        self.show_folder.setToolTip(
            self.tr("Opens the folder in the Finder when the export has finished well.") if sys.platform == "darwin"
            else self.tr("Opens the folder in File Explorer when the export has finished well."))
        self.compress = QCheckBox(self.tr("Compress the DNG (lossless)"))
        self.compress.setChecked(stored_compress(settings))
        self.compress.setToolTip(self.tr("Smaller file, but some programs based on LibRaw may not open it."))
        # Una sola preferenza con le Impostazioni: salvata subito (anche con Annulla)
        self.compress.toggled.connect(lambda on: settings.setValue(KEY + "compress_dng", on))
        self.show_folder.toggled.connect(lambda on: settings.setValue(KEY + "show_folder", on))
        options_row = QHBoxLayout()
        options_row.addWidget(self.show_folder)
        options_row.addSpacing(20)
        options_row.addWidget(self.compress)
        options_row.addStretch(1)
        b.addLayout(options_row)
        # Avviso di compatibilità SOLO con la casella spuntata e il DNG; OK = preso visione, non
        # torna più. Un avviso, non un campo: bordo sottile ambra e "!"
        self.compress_warning = warning_box(self.tr(
            "Smaller DNG, but some programs based on LibRaw may not open it."), self._compress_seen)
        self.compress_ok = self.compress_warning.ok
        b.addWidget(self.compress_warning)
        self.compress.toggled.connect(self._show_compress_warning)
        hint = QLabel(self.tr("Tip: set this folder as an auto-import folder in Lightroom "
                              "(File › Auto Import): the files appear there by themselves."))
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        b.addWidget(hint)
        b.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("dialogBody")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # mai una barra orizzontale
        scroll.setWidget(body)
        self.scroll, self.body = scroll, body
        # A destra: tre anteprime del JPEG con il bordo, i file che verranno creati, la
        # nota su rumore e nitidezza
        side = QFrame()
        side.setObjectName("orderSide")
        side.setFixedWidth(320)
        s = QVBoxLayout(side)
        s.setContentsMargins(18, 16, 18, 16)
        s.setSpacing(8)
        self.preview_caption = QLabel(self.tr("JPEG preview").upper())
        self.preview_caption.setObjectName("sectionTitle")
        s.addWidget(self.preview_caption)
        # UNA anteprima alla volta: una foto del lotto
        # nel suo verso, con il bordo e la scritta scelti; con più foto frecce ai lati (e ← →
        # con il focus sull'anteprima), "2 / 4" e il nome del file sotto
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setFixedSize(PREVIEW_W, PREVIEW_H)
        self.preview.setFocusPolicy(Qt.StrongFocus)
        self.preview.installEventFilter(self)
        self.preview_prev = QToolButton()
        self.preview_next = QToolButton()
        for button, text, name, step in ((self.preview_prev, "‹", self.tr("Previous photo"), -1),
                                         (self.preview_next, "›", self.tr("Next photo"), 1)):
            button.setObjectName("previewArrow")
            button.setText(text)
            button.setFixedSize(PREVIEW_ARROW, PREVIEW_H)
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _=False, d=step: self.show_preview(self.preview_index + d))
        preview_row = QHBoxLayout()
        preview_row.setSpacing(0)
        preview_row.addWidget(self.preview_prev)
        preview_row.addWidget(self.preview, 0, Qt.AlignCenter)
        preview_row.addWidget(self.preview_next)
        s.addLayout(preview_row)
        self.preview_info = QLabel()  # "2 / 4 · nome.jpg"
        self.preview_info.setObjectName("mono")
        self.preview_info.setAlignment(Qt.AlignCenter)
        s.addWidget(self.preview_info)
        s.addSpacing(FILES_GAP)  # stacco dalla riga "2 / 4 · nome"
        files_caption = QLabel(self.tr("Files that will be created").upper())
        files_caption.setObjectName("sectionTitle")
        s.addWidget(files_caption)
        self.files_box = QLabel()
        self.files_box.setObjectName("filesBox")
        self.files_box.setTextFormat(Qt.PlainText)
        self.files_box.setWordWrap(True)
        s.addWidget(self.files_box)
        note_row = QHBoxLayout()
        note_row.setSpacing(6)
        note = QLabel(self.tr(
            "Camera Oscura reduces no noise, neither luminance nor colour: the grain and colour noise of the "
            "film stay intact in every file. Sharpening: in the DNG the Lightroom default, in the TIFF none, "
            "in the JPEG a light one of ours."))
        note.setObjectName("hint")
        note.setWordWrap(True)
        note_row.addWidget(note, 1)
        note_row.addWidget(info_button(self.tr(
            "Lightroom reduces colour noise on RAW files by itself: in our DNG it is set to 0 (luminance and "
            "colour noise reduction at 0, no sharpening value written, so Lightroom keeps its default "
            "sharpening). Everything can be changed in Lightroom. The JPEG gets a light sharpening after "
            "resizing; the TIFF none.")), 0, Qt.AlignTop)
        self.noise_note = note
        s.addLayout(note_row)
        s.addStretch(1)
        middle = QHBoxLayout()
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(0)
        middle.addWidget(scroll, 1)
        middle.addWidget(side)
        col.addLayout(middle, 1)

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
        self.export_button = QPushButton()
        self.export_button.setObjectName("accentButton")
        self.export_button.setDefault(True)
        self.export_button.clicked.connect(self.accept)
        foot_row.addWidget(cancel)
        foot_row.addWidget(self.export_button)
        col.addWidget(foot)

        self.folder_icon.setPixmap(svg_icon("folder", self.palette().color(QPalette.WindowText).name()).pixmap(16, 16))
        folder = settings.value(KEY + "folder")
        if isinstance(folder, str) and folder:
            self.set_folder(Path(folder))
        self.update_state()
        self._start_size(head, side, foot)

    # ------------------------------------------------------------------ pezzi

    def _start_size(self, head: QWidget, side: QWidget, foot: QWidget) -> None:
        """Larghezza minima = il contenuto più largo tra i tre formati (così non serve mai la barra
        orizzontale); dimensione di partenza = quella ricordata, altrimenti tutte e quattro le
        sezioni e i piedini senza scorrere, al massimo il 90% dello schermo (oltre si scorre)."""
        bar = self.scroll.verticalScrollBar().sizeHint().width()
        checked = self.formats.checkedId()
        widest = 0
        for index in range(len(MAIN_FORMATS)):
            self.formats.button(index).setChecked(True)
            self.body.adjustSize()
            widest = max(widest, self.body.minimumSizeHint().width())
        self.formats.button(checked).setChecked(True)
        self.setMinimumWidth(max(MIN_W, widest + side.width() + bar))
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        saved = self.prefs.value(KEY + "size")
        if isinstance(saved, QSize) and saved.isValid():
            size = saved
        else:
            height = head.sizeHint().height() + self.body.sizeHint().height() + foot.sizeHint().height() + 4
            size = QSize(max(START_W, self.minimumWidth()), height)
        self.resize(min(size.width(), screen.width()), max(self.minimumHeight(), min(size.height(),
                                                                                   int(screen.height() * 0.9))))
        fit_dialog(self)  # schermi stretti: minimo (600 px di altezza) compreso

    def done(self, result: int) -> None:
        self.prefs.setValue(KEY + "size", self.size())  # la misura scelta trascinando i bordi
        super().done(result)

    def _show_compress_warning(self) -> None:
        seen = _flag(self.prefs, "compress_warning_seen", False)
        self.compress_warning.setVisible(self.compress.isChecked() and self.compress.isEnabled() and not seen)

    def _compress_seen(self) -> None:
        self.prefs.setValue(KEY + "compress_warning_seen", True)
        self.compress_warning.hide()

    def _segmented(self, row: QHBoxLayout, items) -> QButtonGroup:
        """Pulsanti a segmenti come nella finestra Importa; `self._ids[valore]` = id del pulsante."""
        if not hasattr(self, "_ids"):
            self._ids: dict[str, int] = {}
            self._values: dict[int, str] = {}
        seg = QFrame()
        seg.setObjectName("segmented")
        seg_row = QHBoxLayout(seg)
        seg_row.setContentsMargins(2, 2, 2, 2)
        seg_row.setSpacing(2)
        group = QButtonGroup(self)
        for value, text in items:
            button = QToolButton()
            button.setObjectName("segment")
            button.setCheckable(True)
            button.setText(text)
            ident = len(self._ids)
            self._ids[value], self._values[ident] = ident, value
            group.addButton(button, ident)
            seg_row.addWidget(button)
        equal_segments(group.buttons())
        row.addWidget(seg)
        return group

    def _value(self, group: QButtonGroup) -> str:
        return self._values[group.checkedId()]

    def _scope_labels(self) -> None:
        """Ogni voce dice quanti fotogrammi esporta DAVVERO (scartati compresi o no)."""
        labels = {
            SCOPE_CURRENT: self.tr("Current frame ({0})"),
            SCOPE_SELECTED: self.tr("Selected frames ({0})"),
            SCOPE_PICKED: self.tr("Picked frames (P) ({0})"),
            SCOPE_ROLL: self.tr("Whole roll ({0})"),
        }
        for index, scope in enumerate(SCOPES):
            self.scope.setItemText(index, labels[scope].format(len(self.names(scope))))

    # ------------------------------------------------------------------ azioni

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self.tr("Destination folder"),
                                                  str(self.folder) if self.folder else "")
        if folder:
            self.set_folder(Path(folder))

    def set_folder(self, folder: Path) -> None:
        self.folder = Path(folder)
        metrics = self.folder_label.fontMetrics()
        self.folder_label.setText(metrics.elidedText(str(self.folder), Qt.ElideMiddle, 560))
        self.folder_button.setToolTip(str(self.folder))
        self.folder_error.setText("")
        self.update_state()

    def choose_border(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Border image"), "",
                                              self.tr("Images (*.png *.jpg *.jpeg *.tif *.tiff)"))
        if path:
            self._load_border(Path(path))
            if self.custom_frame is not None:
                self.border.button(self._ids[BORDER_CUSTOM]).setChecked(True)
            self.update_state()

    def _load_border(self, path: Path, quiet: bool = False) -> None:
        try:
            self.custom_frame = load_film_frame(path)
        except FilmFrameError as error:
            self.custom_frame = None
            self.border_path = None
            if not quiet:
                self.border_error.setText(self.border_message(error.code))
            return
        self.border_path = path
        self.border_name.setText(path.name)
        self.border_error.setText("")

    def border_message(self, code: str) -> str:
        return {
            ERR_TRANSPARENT: self.tr("This border has transparent areas: the area for the photo must be solid black."),
            ERR_NO_WINDOW: self.tr("No large black area found in this image: the photo goes in a solid black area."),
            ERR_TOO_SMALL: self.tr("This image is too small to be a border."),
            ERR_NO_HOLES: self.tr("This does not look like a film strip: it needs two rows of light holes, "
                                  "one on each side of the black area."),
            ERR_FORMAT: self.tr("Use a PNG, JPEG or TIFF image."),
        }.get(code, self.tr("This file cannot be opened as an image."))

    # ------------------------------------------------------------------ stato e risultato

    def names(self, scope: str | None = None) -> list[str]:
        """I fotogrammi da esportare, in ordine di rullino (per la voce scelta o per `scope`).
        Il corrente si esporta anche se scartato: l'utente l'ha chiesto lui."""
        scope = scope or self.scope.currentData()
        if scope == SCOPE_CURRENT:
            return [self.current] if self.current else []
        wanted = {SCOPE_SELECTED: set(self.selected),
                  SCOPE_PICKED: {f.name for f in self.frames if f.pick == "pick"},
                  SCOPE_ROLL: {f.name for f in self.frames}}[scope]
        keep_rejected = self.include_rejected.isChecked()
        return [f.name for f in self.frames if f.name in wanted and (keep_rejected or f.pick != REJECT)]

    def main_format(self) -> str:
        return MAIN_FORMATS[self.formats.checkedId()]

    def film_frame(self) -> FilmFrame | None:
        border = self._value(self.border)
        if border == BORDER_STANDARD:
            return builtin_film_frame() if self.builtin_ok else None
        return self.custom_frame if border == BORDER_CUSTOM else None

    def options(self) -> ExportOptions:
        quality = self._value(self.quality)
        main = self.main_format()
        return ExportOptions(
            main_format=main,
            also_jpeg=self.also_jpeg.isChecked(),
            frame_only=self.frame_only.isChecked(),
            long_side=self.long_side.currentData(),
            jpeg_quality=(self.quality_value.value() if quality == QUALITY_CUSTOM
                          else builtin_export_defaults().jpeg_quality[quality]),
            color_space=self._value(self.space),
            compress_dng=self.compress.isChecked() and main == FORMAT_DNG,
            write_metadata=self.write_metadata.isChecked(),
            film_frame=self.film_frame(),
            frame_text=self.border_text.text().strip(),
            frame_font=self.border_font.currentData(),
        )

    def stems(self) -> dict[str, str]:
        """{fotogramma: nome del file senza estensione} dal modello; ExportError se non valido."""
        numbers = {f.name: i for i, f in enumerate(self.frames, start=1)}
        return file_stems(self.file_name.text(), [(n, numbers[n]) for n in self.names()], self.roll_name,
                          len(self.frames))

    def file_name_message(self, code: str) -> str:
        return {
            ERR_UNKNOWN_PLACEHOLDER: self.tr("Unknown placeholder: use {name}, {roll} or {n}."),
            ERR_FILE_NAME_TOO_LONG: self.tr("This name is too long."),
        }.get(code, self.tr('This name cannot be used: characters like < > : " / \\ | ? * '
                            'and names like CON or NUL do not work on Windows.'))

    def jpeg_wanted(self) -> bool:
        return self.main_format() == FORMAT_JPEG or self.also_jpeg.isChecked()

    def update_state(self) -> None:
        main = self.main_format()
        names = self.names()
        count = len(names)
        self.title.setText(self.tr("Export {0} frames").format(count) if count != 1 else self.tr("Export 1 frame"))
        self.subtitle.setText(f"{self.roll_name} — {', '.join(names[:8])}{' …' if count > 8 else ''}")
        self.include_rejected.setEnabled(self.scope.currentData() != SCOPE_CURRENT)
        missing = [n for n in names if not next(f for f in self.frames if f.name == n).exists]
        self.missing_note.setText((self.tr("1 scan is missing and will be skipped: {1}") if len(missing) == 1 else self.tr(
            "{0} scans are missing and will be skipped: {1}")).format(len(missing), ", ".join(missing)) if missing else "")
        self.missing_note.setVisible(bool(missing))
        # Con "JPEG only" il JPEG c'è già: la voce "Also a JPEG" non si offre (spenta e spuntata
        # sembrerebbe un secondo JPEG)
        self.also_jpeg.setVisible(main != FORMAT_JPEG)
        self.also_jpeg.setEnabled(main != FORMAT_JPEG)
        self.jpeg_options.setEnabled(self.jpeg_wanted())
        self.quality.buttons()[0].parentWidget().setEnabled(self.jpeg_wanted())
        for button in self.border.buttons():
            button.setEnabled(self.jpeg_wanted() and (button is not self.border.button(self._ids[BORDER_STANDARD])
                                                      or self.builtin_ok))
        self.long_side_note.setVisible(main == FORMAT_DNG)
        self.long_side.setEnabled(main != FORMAT_DNG or self.also_jpeg.isChecked())
        self.compress.setEnabled(main == FORMAT_DNG)
        self._show_compress_warning()
        self.quality_value.setEnabled(self._value(self.quality) == QUALITY_CUSTOM)
        custom = self._value(self.border) == BORDER_CUSTOM
        self.border_file.setEnabled(custom)
        self.border_text.setEnabled(self._value(self.border) == BORDER_STANDARD)
        self.border_font.setEnabled(self._value(self.border) == BORDER_STANDARD)
        border_ok = not custom or self.custom_frame is not None
        if custom and self.custom_frame is None and not self.border_error.text():
            self.border_error.setText(self.tr("Choose an image for your border."))
        if not custom:
            self.border_error.setText("")
        self.border_shape_warning.setVisible(custom and self.jpeg_wanted() and self._border_mismatch())
        self.update_preview()
        self._scope_labels()
        formats = self.options().formats()
        names_ = {FORMAT_DNG: "DNG", FORMAT_TIFF: "TIFF", FORMAT_JPEG: "JPEG"}
        self.order_summary.setText(self.tr("PRINT ORDER") + "\n" + " + ".join(
            f"{count} {names_[f]}" for f in formats))
        name_ok = True
        try:
            stems = self.stems()
        except ExportError as error:
            name_ok = False
            self.file_name_error.setText(self.file_name_message(error.code))
            self.file_name_preview.setText("")
        else:
            self.file_name_error.setText("")
            first = next(iter(stems.values()), None)
            suffix = ", ".join(SUFFIXES[f] for f in self.options().formats())
            self.file_name_preview.setText(self.tr("First file: {0} ({1})").format(first, suffix) if first else "")
            # I file veri, dal modello del nome (le dimensioni no: nessuna stima inventata)
            files = [stem + SUFFIXES[f] for stem in stems.values() for f in formats]
            shown = files[:3]
            more = len(files) - len(shown)
            self.files_box.setText("\n".join(shown + ([(self.tr("… 1 more file") if more == 1 else self.tr("… {0} more files")).format(more)] if more else []))
                                   or self.tr("No files"))
        ready = count > 0 and self.folder is not None and (border_ok or not self.jpeg_wanted()) and name_ok
        self.export_button.setText(self.tr("Export {0} frames").format(count) if count != 1
                                   else self.tr("Export 1 frame"))
        self.export_button.setEnabled(ready)
        _repolish(self.count_hint, "hint")
        if count == 0:
            self.count_hint.setText(self.tr("No frames to export with this choice."))
        elif self.folder is None:
            self.count_hint.setText(self.tr("Choose the destination folder."))
        else:
            self.count_hint.setText("")

    def _border_mismatch(self) -> bool:
        """Qualche foto del lotto (dalla sua miniatura, già nel verso e col ritaglio) ha proporzioni
        diverse dalla zona nera della cornice dell'utente."""
        if self.custom_frame is None:
            return False
        for name in self.names():
            path = self._thumbnail(name)
            size = QImageReader(str(path)).size() if path is not None else None
            if size is not None and size.isValid() and min(size.width(), size.height()) > 0 and                     user_frame_mismatch(self.custom_frame, size.height(), size.width()):
                return True
        return False

    def _thumbnail(self, name: str) -> Path | None:
        path = self.thumbnail_of(name) if self.thumbnail_of is not None else None
        return path if path is not None and path.is_file() else None

    def show_preview(self, index: int) -> None:
        """La foto `index` del lotto (frecce e ← →), entro la prima e l'ultima."""
        self.preview_index = max(0, min(index, len(self._preview_names) - 1))
        self.update_preview()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.preview and event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Left, Qt.Key_Right):
            self.show_preview(self.preview_index + (1 if event.key() == Qt.Key_Right else -1))
            return True
        return super().eventFilter(obj, event)

    def update_preview(self) -> None:
        """UNA anteprima: la foto mostrata del lotto nel suo verso (dalla miniatura), con il bordo
        scelto (nessuno con "None") e la scritta se c'è. Si compone solo quella mostrata, e solo
        se cambia qualcosa che si vede; la mostrata e la precedente restano pronte."""
        # "My border" senza un file valido: nessuna anteprima (c'è l'errore sotto il campo)
        wanted = self.jpeg_wanted() and not (self._value(self.border) == BORDER_CUSTOM and self.custom_frame is None)
        names = self.names() or ([self.current] if self.current else [])
        if names != self._preview_names:  # lotto cambiato: si riparte dalla prima foto
            self._preview_names, self.preview_index = names, 0
        several = wanted and len(names) > 1
        for widget in (self.preview, self.preview_caption, self.preview_info):
            widget.setVisible(wanted)
        for button in (self.preview_prev, self.preview_next):
            button.setVisible(several)
        self.preview_prev.setEnabled(self.preview_index > 0)
        self.preview_next.setEnabled(self.preview_index < len(names) - 1)
        if not wanted:
            return
        name = names[self.preview_index] if names else None
        try:
            stem = self.stems().get(name, name) if name else None
        except ExportError:
            stem = name
        position = f"{self.preview_index + 1} / {len(names)}  ·  " if several else ""
        self.preview_info.setText(f"{position}{stem}.jpg" if stem else "")
        self.preview.setAccessibleName(self.tr("Preview of the JPEG: {0}").format(stem or ""))
        frame = self.film_frame()
        text = self.border_text.text().strip() if frame is not None else ""
        font = self.border_font.currentData()
        key = (name, id(frame), text, font, self._thumbnail(name) if name else None)
        if key == self._preview_key:
            return
        self._preview_key = key
        if key not in self._preview_cache:
            self._preview_cache = {k: v for k, v in self._preview_cache.items() if k == self._shown_key}
            self._preview_cache[key] = self._compose(name, frame, text, font)
        self._shown_key = key
        self.preview.setPixmap(self._preview_cache[key])

    def _compose(self, name: str | None, frame: FilmFrame | None, text: str, font) -> QPixmap:
        """L'anteprima di UNA foto: miniatura (o foto finta grigia) con il bordo e la scritta."""
        photo = None
        path = self._thumbnail(name) if name else None
        if path is not None:
            image = QImage(str(path)).convertToFormat(QImage.Format_RGB888)
            if not image.isNull():
                photo = np.frombuffer(image.constBits(), np.uint8).reshape(
                    image.height(), image.bytesPerLine())[:, :image.width() * 3].reshape(
                    image.height(), image.width(), 3).copy()
        if photo is None:
            photo = np.full((200, 300, 3), 128, np.uint8)  # foto finta: si vede solo la cornice
        scale = PREVIEW_SIDE * 2 / max(photo.shape[:2])
        if scale < 1:  # anteprima piccola: niente da 1280 px
            step = int(1 / scale)
            photo = np.ascontiguousarray(photo[::step, ::step])
        if frame is not None:
            if id(frame) not in self._small_frames:  # tenere la cornice tiene valido il suo id
                self._small_frames[id(frame)] = (frame, scaled(frame, PREVIEW_FRAME_SIDE))
            try:
                photo = np.ascontiguousarray(apply_film_frame(photo, self._small_frames[id(frame)][1], text, font))
            except FilmFrameError:
                pass  # proporzioni assurde o foto minuscola: l'esportazione lo dirà per quella foto
        image = QImage(photo.data, photo.shape[1], photo.shape[0], photo.strides[0], QImage.Format_RGB888)
        return QPixmap.fromImage(image).scaled(PREVIEW_W, PREVIEW_H, Qt.KeepAspectRatio, Qt.SmoothTransformation)

    def accept(self) -> None:
        if not self.export_button.isEnabled():
            return
        problem = writable_folder(self.folder) if self.folder is not None else "folder_missing"
        if problem:
            self.folder_error.setText(self.tr("This folder does not exist anymore.") if problem == "folder_missing"
                                      else self.tr("Camera Oscura cannot write in this folder."))
            return
        self.save()
        super().accept()

    def save(self) -> None:
        """Le scelte nelle preferenze, per la prossima volta."""
        s = self.prefs
        s.setValue(KEY + "scope", self.scope.currentData())
        s.setValue(KEY + "include_rejected", self.include_rejected.isChecked())
        s.setValue(KEY + "main_format", self.main_format())
        s.setValue(KEY + "also_jpeg", self.also_jpeg.isChecked())
        s.setValue(KEY + "frame_only", self.frame_only.isChecked())
        side = self.long_side.currentData()
        s.setValue(KEY + "long_side", "original" if side is None else side)
        s.setValue(KEY + "quality", self._value(self.quality))
        s.setValue(KEY + "quality_custom", self.quality_value.value())
        s.setValue(KEY + "color_space", self._value(self.space))
        s.setValue(KEY + "border", self._value(self.border))
        if self.border_path is not None:
            s.setValue(KEY + "border_file", str(self.border_path))
        s.setValue(KEY + "border_font", self.border_font.currentData())
        s.setValue(KEY + "write_metadata", self.write_metadata.isChecked())
        s.setValue(KEY + "compress_dng", self.compress.isChecked())
        s.setValue(KEY + "show_folder", self.show_folder.isChecked())
        s.setValue(KEY + "folder", str(self.folder))
        s.setValue(KEY + "file_name", self.file_name.text().strip())


class ExportProgress(QDialog):
    """L'avanzamento dell'export: barra per passi (conversione, scrittura di ogni formato),
    "Frame N of M · nome" e il passo in corso. Annulla mette in pausa e chiede (tre scelte):
    fermare subito cancellando ciò che questa esportazione ha creato (di partenza), finire il
    fotogramma in corso e fermarsi, o continuare. La X e Esc fanno come Annulla; la finestra si
    chiude da sola a lavoro finito."""

    def __init__(self, parent, job) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Export"))
        self.setModal(True)
        self.setMinimumWidth(480)
        self.job = job
        col = QVBoxLayout(self)
        col.setContentsMargins(18, 16, 18, 14)
        self.label = QLabel(self.tr("Preparing…"))
        self.step_label = QLabel("")
        self.step_label.setObjectName("hint")
        self.bar = QProgressBar()
        self.bar.setObjectName("jobProgress")
        self.bar.setRange(0, max(1, job.total_steps))
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_button = QPushButton(self.tr("Cancel"))
        self.cancel_button.clicked.connect(self.ask_cancel)
        row.addWidget(self.cancel_button)
        col.addWidget(self.label)
        col.addWidget(self.bar)
        col.addWidget(self.step_label)
        col.addLayout(row)
        self.steps = {STEP_CONVERT_DNG: self.tr("Converting for the DNG"), STEP_CONVERT: self.tr("Converting"),
                      STEP_WRITE[FORMAT_DNG]: self.tr("Writing the DNG"),
                      STEP_WRITE[FORMAT_TIFF]: self.tr("Writing the TIFF"),
                      STEP_WRITE[FORMAT_JPEG]: self.tr("Writing the JPEG")}
        job.progressed.connect(self.show_progress)
        job.done.connect(lambda *_: self.done(QDialog.Accepted))

    def show_progress(self, done: int, total: int, number: int, count: int, name: str, step: str) -> None:
        self.bar.setValue(done)
        if self.job.cancelling:
            return
        self.label.setText(self.tr("Frame {0} of {1} · {2}").format(number, count, name))
        self.step_label.setText(self.steps.get(step, ""))

    def ask_choice(self) -> str | None:
        """CANCEL_NOW, CANCEL_AFTER_FRAME o None (continua)."""
        box = QMessageBox(QMessageBox.Question, self.tr("Stop Export"),
                          self.tr("Do you want to stop the export?"), parent=self)
        delete = box.addButton(self.tr("Stop and delete what was exported"), QMessageBox.DestructiveRole)
        finish = box.addButton(self.tr("Finish the current frame, then stop"), QMessageBox.AcceptRole)
        keep = box.addButton(self.tr("Keep exporting"), QMessageBox.RejectRole)
        box.setDefaultButton(delete)
        box.setEscapeButton(keep)
        box.setInformativeText(self.tr(
            "“Stop and delete” removes only the files created by this export: files that were already "
            "in the folder are never deleted (a file you chose to replace stays replaced)."))
        box.exec()
        return {delete: CANCEL_NOW, finish: CANCEL_AFTER_FRAME}.get(box.clickedButton())

    def ask_cancel(self) -> None:
        if self.job.cancelling:
            return
        self.job.pause()  # niente si scrive mentre l'utente decide
        choice = self.ask_choice()
        if choice is None:
            self.job.resume()
            return
        self.job.cancel(choice)
        self.cancel_button.setEnabled(False)
        self.label.setText(self.tr("Stopping and deleting the new files…") if choice == CANCEL_NOW
                           else self.tr("Stopping after the current frame…"))

    def reject(self) -> None:  # Esc o la X: come Annulla, con la domanda
        self.ask_cancel()
