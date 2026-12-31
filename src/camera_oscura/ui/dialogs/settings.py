"""La finestra Impostazioni (otto pagine: Generale, Aspetto, Sviluppo, Importazione ed
esportazione, Catalogo e dati, Scorciatoie, Avanzate, Informazioni).

Regola: SOLO comandi che funzionano già o costano poco, niente
comandi finti o spenti. Le voci che arrivano con le loro funzioni (un solo pannello aperto,
formato della data, lingua, svuota la cache, anteprima ottimizzata, mostra suggerimenti...) si
aggiungono qui insieme alla funzione.

Ogni scelta si applica subito e si salva nelle preferenze, senza Annulla. Le chiavi sono le
stesse che usano già le finestre e le pagine ("export/…", "develop/background", ...): la finestra
Esporta e lo Sviluppo leggono quello che si sceglie qui, e viceversa.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from camera_oscura.core.export.files import SPACE_ADOBE_RGB, SPACE_SRGB
from camera_oscura.ui.keys import native_keys
from camera_oscura.ui.prefs import pref_bool
from camera_oscura.ui.themes.theme import DEFAULT_THEME, THEME_IDS, ThemeError, load_theme, theme_swatch
from camera_oscura.ui.widgets.notes import restart_note
from camera_oscura.ui.widgets.segments import equal_segments
from camera_oscura.ui.window_place import fit_dialog
from camera_oscura.version import project_url, releases_url

# Pagine, nell'ordine in cui si mostrano (id usati da open_page, es. Aiuto › Scorciatoie)
PAGE_GENERAL, PAGE_APPEARANCE, PAGE_DEVELOP, PAGE_FILES, PAGE_CATALOG, PAGE_SHORTCUTS, PAGE_ADVANCED, PAGE_ABOUT = (
    "general", "appearance", "develop", "files", "catalog", "shortcuts", "advanced", "about")
PAGES = (PAGE_GENERAL, PAGE_APPEARANCE, PAGE_DEVELOP, PAGE_FILES, PAGE_CATALOG, PAGE_SHORTCUTS, PAGE_ADVANCED,
         PAGE_ABOUT)
REOPEN_KEY = "session/reopen"  # riapri l'ultimo rullino e fotogramma all'avvio (di partenza sì)
TIPS_KEY = "general/show_tips"  # pallini ⓘ e spiegazioni al passaggio del mouse (di partenza sì)
IMPORT_FOLDER_KEY = "import/folder"  # dove la finestra Importa comincia a cercare
ENGINE_KEY = "advanced/engine"  # motore di calcolo, python o rust (core/native.py); vale dal riavvio


def tips_on(prefs) -> bool:
    """Suggerimenti accesi, salvo un "false" scritto davvero."""
    return pref_bool(prefs, TIPS_KEY, True)

# Licenze di ciò che l'app contiene (caratteri in resources/fonts con il loro testo OFL accanto;
# elenco completo in THIRD_PARTY_NOTICES.md)
LICENSES = (
    ("Camera Oscura", "GPL-3.0-or-later"),
    (QT_TRANSLATE_NOOP("SettingsDialog", "Design (icon, film frame)"), "CC BY-NC-ND 4.0"),
    ("Fraunces, IBM Plex Sans, IBM Plex Mono", "SIL Open Font License 1.1"),
    ("Archivo, Chakra Petch, Michroma, Oxanium, Saira", "SIL Open Font License 1.1"),
    ("Python", "PSF License 2.0"),
    ("Qt / PySide6", "LGPL v3"),
    ("LibRaw (rawpy)", "LGPL v2.1 / CDDL 1.0"),
    ("NumPy, tifffile", "BSD"),
    ("Pillow", "MIT-CMU (HPND)"),
    ("OpenCV (headless)", "Apache 2.0"),
)
# Crediti: chi ha contribuito, per ora solo l'autore. Chi manda una
# taratura o un profilo pellicola si aggiunge qui (CONTRIBUTING.md)
CREDITS = (
    ("Marco Duranti", QT_TRANSLATE_NOOP("SettingsDialog", "Idea, design and development")),
)
# Testi legali accanto al programma: nella cartella del repository o dentro l'eseguibile
LEGAL_FILES = (
    ("LICENSE", QT_TRANSLATE_NOOP("SettingsDialog", "License")),
    ("THIRD_PARTY_NOTICES.md", QT_TRANSLATE_NOOP("SettingsDialog", "Third-party notices")),
)

# Pulsanti in Informazioni: chiave di [project.urls] in pyproject.toml, testo
PROJECT_LINKS = (
    ("Homepage", QT_TRANSLATE_NOOP("SettingsDialog", "Project page")),
    ("Issues", QT_TRANSLATE_NOOP("SettingsDialog", "Report a problem")),
)
UPDATES_KEY = "Updates"
UPDATES_LABEL = QT_TRANSLATE_NOOP("SettingsDialog", "Check for updates")


def about_links() -> list[tuple[str, str, str | None]]:
    """(chiave, testo da tradurre, indirizzo o None) dei link di Informazioni: pagina del progetto e
    segnalazioni dai metadati del pacchetto, aggiornamenti dall'indirizzo fisso nel codice."""
    return [(key, label, project_url(key)) for key, label in PROJECT_LINKS] + [
        (UPDATES_KEY, UPDATES_LABEL, releases_url())]


def open_link(parent: QWidget, url: str) -> QMessageBox | None:
    """Apre `url` nel browser di sistema (l'app resta offline). Se il browser non si apre: un
    messaggio con l'indirizzo da copiare, che non blocca; restituito per i test."""
    if QDesktopServices.openUrl(QUrl(url)):
        return None
    text = QCoreApplication.translate(
        "SettingsDialog", "The browser could not be opened. You can copy the address: {0}").format(url)
    box = QMessageBox(QMessageBox.Warning, "Camera Oscura", text, QMessageBox.Ok, parent)
    box.setTextInteractionFlags(Qt.TextSelectableByMouse)
    box.setAttribute(Qt.WA_DeleteOnClose)
    box.open()
    return box


def legal_path(name: str) -> Path | None:
    """Un testo legale (LICENSE, THIRD_PARTY_NOTICES.md): accanto ai file dell'eseguibile
    (PyInstaller, `sys._MEIPASS`) o nella radice del repository. None se manca: la pagina
    Informazioni lo dice, l'app non si ferma."""
    import sys
    roots = [Path(getattr(sys, "_MEIPASS", "")), Path(__file__).resolve().parents[4]]
    for root in roots:
        if str(root) != "." and (root / name).is_file():  # Path("") = "." (fuori dall'eseguibile)
            return root / name
    return None


def section_title(text: str) -> QLabel:
    """Titolo di sezione in maiuscolo, IBM Plex Mono spaziato."""
    label = QLabel(text.upper())
    label.setObjectName("sectionTitle")
    font = label.font()
    font.setLetterSpacing(QFont.PercentageSpacing, 114)
    label.setFont(font)
    return label


def card_title(text: str, info: QWidget | None = None, note: str = "") -> QWidget:
    """Titoletto in Fraunces con il filo fino al bordo ("schede d'archivio"):
    titolo, eventuale nota in maiuscoletto, filo, eventuale pallino ⓘ."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 10, 0, 4)
    row.setSpacing(8)
    label = QLabel(text)
    label.setObjectName("cardTitle")
    row.addWidget(label)
    if note:
        row.addWidget(section_title(note))
    rule = QFrame()
    rule.setObjectName("titleRule")
    rule.setFixedHeight(1)
    row.addWidget(rule, 1, Qt.AlignVCenter)
    if info is not None:
        row.addWidget(info)
    box.title = label
    return box


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


def _keys(*keys: str) -> QWidget:
    """Tasti come riquadrini, allineati a destra."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    row.addStretch(1)
    for key in keys:
        label = QLabel(key)
        label.setObjectName("kbd")
        row.addWidget(label)
    return box


class SettingsDialog(QDialog):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window_ = window
        self.prefs = window.settings
        self.setWindowTitle(self.tr("Settings"))
        self.setMinimumSize(820, 560)
        self.resize(900, 640)
        fit_dialog(self)  # schermi stretti

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        head = QFrame()
        head.setObjectName("dialogHeader")
        head_row = QHBoxLayout(head)
        head_row.setContentsMargins(18, 14, 18, 14)
        title = QLabel(self.tr("Settings"))
        title.setObjectName("dialogTitle")
        head_row.addWidget(title)
        head_row.addStretch(1)
        # Niente × nostra: chiude la × di Windows (nei colori del tema) o Esc
        col.addWidget(head)

        self.nav = QListWidget()
        self.nav.setObjectName("settingsNav")
        self.nav.setAccessibleName(self.tr("Settings pages"))
        self.stack = QStackedWidget()
        names = {PAGE_GENERAL: self.tr("General"), PAGE_APPEARANCE: self.tr("Appearance"),
                 PAGE_DEVELOP: self.tr("Develop"), PAGE_FILES: self.tr("Import and export"),
                 PAGE_CATALOG: self.tr("Catalog and data"), PAGE_SHORTCUTS: self.tr("Keyboard Shortcuts"),
                 PAGE_ADVANCED: self.tr("Advanced"), PAGE_ABOUT: self.tr("About")}
        builders = {PAGE_GENERAL: self._general, PAGE_APPEARANCE: self._appearance, PAGE_DEVELOP: self._develop,
                    PAGE_FILES: self._files, PAGE_CATALOG: self._catalog, PAGE_SHORTCUTS: self._shortcuts,
                    PAGE_ADVANCED: self._advanced, PAGE_ABOUT: self._about}
        # Sul Mac il motore è uno solo (Rust non c'è): niente pagina per sceglierlo
        self.pages = tuple(p for p in PAGES if p != PAGE_ADVANCED or sys.platform != "darwin")
        for page in self.pages:
            item = QListWidgetItem(names[page])
            item.setSizeHint(QSize(0, 36))
            item.setData(Qt.UserRole, page)
            self.nav.addItem(item)
            body = QWidget()
            layout = QVBoxLayout(body)
            layout.setContentsMargins(22, 4, 22, 18)
            layout.setSpacing(4)
            builders[page](layout)
            layout.addStretch(1)
            scroll = QScrollArea()
            scroll.setObjectName("dialogBody")
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidget(body)
            self.stack.addWidget(scroll)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        side = QFrame()
        side.setObjectName("settingsSide")
        side.setFixedWidth(220)
        side_col = QVBoxLayout(side)
        side_col.setContentsMargins(10, 12, 10, 12)
        side_col.addWidget(self.nav)
        middle = QHBoxLayout()
        middle.setSpacing(0)
        middle.addWidget(side)
        middle.addWidget(self.stack, 1)
        col.addLayout(middle, 1)

        window.themeChanged.connect(self._show_theme)
        self._show_theme(window.theme_id)

    def open_page(self, page: str) -> None:
        self.nav.setCurrentRow(self.pages.index(page))

    def current_page(self) -> str:
        return self.pages[self.nav.currentRow()]

    # ------------------------------------------------------------------ righe

    def _row(self, layout: QVBoxLayout, label: str, *widgets: QWidget, hint: str = "") -> QWidget:
        """Una riga delle Impostazioni: etichetta a sinistra, comandi a destra, filo puntinato."""
        row = QFrame()
        row.setObjectName("dottedRow")
        grid = QGridLayout(row)
        grid.setContentsMargins(0, 6, 0, 6)
        grid.setHorizontalSpacing(12)
        grid.setColumnMinimumWidth(0, 190)
        grid.setColumnStretch(1, 1)
        key = QLabel(label)
        key.setObjectName("settingsKey")
        grid.addWidget(key, 0, 0, Qt.AlignTop)
        values = QHBoxLayout()
        values.setSpacing(8)
        for widget in widgets:
            values.addWidget(widget)
        values.addStretch(1)
        grid.addLayout(values, 0, 1)
        if hint:
            grid.addWidget(_hint(hint), 1, 1)
        layout.addWidget(row)
        return row

    def _flag(self, key: str, default: bool) -> bool:
        return pref_bool(self.prefs, key, default)

    # ------------------------------------------------------------------ pagine

    def _general(self, layout: QVBoxLayout) -> None:
        # Lingua: etichetta e nomi sempre nelle due lingue, mai tradotti, così chi si
        # trova nella lingua sbagliata la ritrova; vale dal prossimo avvio
        from camera_oscura.ui.language import LANGUAGE_KEY, LANGUAGE_NAMES, LANGUAGES, chosen_language
        layout.addWidget(card_title("Language / Lingua"))
        self.language = QComboBox()
        self.language.setAccessibleName("Language / Lingua")
        for code in LANGUAGES:
            self.language.addItem(LANGUAGE_NAMES[code], code)
        self.language.setCurrentIndex(LANGUAGES.index(chosen_language(self.prefs)))
        self.language.currentIndexChanged.connect(
            lambda: self._language_changed(self.language.currentData(), LANGUAGE_KEY))
        row = self._row(layout, "Language / Lingua", self.language)
        self.restart_note = restart_note(self.tr("The language will change at the next start."),
                                         self._restart_now)
        self.restart_note.hide()
        row.layout().addWidget(self.restart_note, 2, 0, 1, 2)
        layout.addWidget(card_title(self.tr("At startup")))
        self.reopen = QCheckBox(self.tr("Reopen the last roll and frame"))
        self.reopen.setChecked(self._flag(REOPEN_KEY, True))
        self.reopen.toggled.connect(lambda on: self.prefs.setValue(REOPEN_KEY, on))
        self._row(layout, self.tr("Reopen your work"), self.reopen)
        layout.addWidget(card_title(self.tr("Help")))
        from camera_oscura.ui.dialogs.import_roll import info_button
        self.tips = QCheckBox(self.tr("Show tips"))
        self.tips.setChecked(tips_on(self.prefs))
        self.tips.toggled.connect(self._tips_toggled)
        self._row(layout, self.tr("Tips"), self.tips, info_button(self.tr(
            "The ⓘ buttons and the explanations that appear when the mouse stays on a control.")))
        # Date: solo come si MOSTRANO nel pannello Dati; nei file sempre AAAA-MM-GG
        from camera_oscura.ui.develop.roll_panel import CLOCK_KEY, CLOCKS, DATE_ORDER_KEY, DATE_ORDERS
        layout.addWidget(card_title(self.tr("Dates")))
        self.date_order = self._segment(layout, self.tr("Date order"), DATE_ORDER_KEY, list(zip(DATE_ORDERS, (
            self.tr("Day / Month / Year"), self.tr("Month / Day / Year"), self.tr("Year - Month - Day")))),
            DATE_ORDERS[0])
        self.clock = self._segment(layout, self.tr("Time"), CLOCK_KEY, list(zip(CLOCKS, (
            self.tr("24-hour"), self.tr("12-hour (AM / PM)")))), CLOCKS[0])
        layout.addWidget(_hint(self.tr(
            "How the menus of the date and the time look in the Data panel. The files always get the "
            "standard format (2026-10-12 14:30).")))
        layout.addWidget(card_title(self.tr("Default folders")))
        self.import_folder = QLabel()
        self.import_folder.setObjectName("mono")
        self.import_folder.setWordWrap(True)
        browse_import = QPushButton(self.tr("Browse…"))
        browse_import.clicked.connect(self._choose_import_folder)
        self._row(layout, self.tr("Import from"), self.import_folder, browse_import,
                  hint=self.tr("The Import window starts looking for scans here."))
        self._show_folder(self.import_folder, IMPORT_FOLDER_KEY)
        self.export_folder = QLabel()
        self.export_folder.setObjectName("mono")
        self.export_folder.setWordWrap(True)
        browse = QPushButton(self.tr("Browse…"))
        browse.clicked.connect(self._choose_export_folder)
        self._row(layout, self.tr("Export to"), self.export_folder, browse,
                  hint=self.tr("The same folder the Export window starts from."))
        self._show_export_folder()

    def _language_changed(self, code: str, key: str) -> None:
        self.prefs.setValue(key, code)
        self.prefs.sync()  # scritta subito: deve esserci anche se l'app riparte adesso
        from camera_oscura.ui.language import running_language
        self.restart_note.setVisible(code != running_language())  # tornati alla lingua in uso: nessun riavvio

    def _restart_now(self) -> None:
        """Chiude le Impostazioni e la finestra (sessione salvata), poi `app.main` riparte."""
        self.window_.restart_requested = True
        self.accept()

    def _tips_toggled(self, on: bool) -> None:
        from camera_oscura.ui.app import set_tips
        self.prefs.setValue(TIPS_KEY, on)
        set_tips(on)

    def _choose_import_folder(self) -> None:
        start = self.prefs.value(IMPORT_FOLDER_KEY) or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, self.tr("Import folder"), str(start))
        if folder:
            self.prefs.setValue(IMPORT_FOLDER_KEY, folder)
            self._show_folder(self.import_folder, IMPORT_FOLDER_KEY)

    def _show_folder(self, label: QLabel, key: str) -> None:
        folder = self.prefs.value(key)
        label.setText(folder if isinstance(folder, str) and folder else self.tr("not chosen yet"))

    def _choose_export_folder(self) -> None:
        start = self.prefs.value("export/folder") or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, self.tr("Export folder"), str(start))
        if folder:
            self.prefs.setValue("export/folder", folder)
            self._show_export_folder()

    def _show_export_folder(self) -> None:
        folder = self.prefs.value("export/folder")
        self.export_folder.setText(folder if isinstance(folder, str) and folder else self.tr("not chosen yet"))

    def _appearance(self, layout: QVBoxLayout) -> None:
        layout.addWidget(card_title(self.tr("Theme")))
        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.theme_buttons = QButtonGroup(self)
        for theme_id in THEME_IDS:
            try:
                theme = load_theme(theme_id)
            except ThemeError:  # file del tema rovinato: la scheda non compare (lo dice set_theme)
                continue
            kind = self.tr("dark") if theme.dark else self.tr("light")
            if theme_id == DEFAULT_THEME:
                kind = self.tr("{0} · default").format(kind)
            card = QToolButton()
            card.setObjectName("themeCard")
            card.setCheckable(True)
            card.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            card.setIcon(QIcon(theme_swatch(theme)))
            card.setIconSize(QSize(132, 64))
            card.setText(f"{theme.name}\n{kind}")
            card.setAccessibleName(self.tr("Theme {0}").format(theme.name))
            card.setFocusPolicy(Qt.StrongFocus)
            self.theme_buttons.addButton(card)
            card.setProperty("themeId", theme_id)
            cards.addWidget(card)
        cards.addStretch(1)
        layout.addLayout(cards)
        layout.addWidget(_hint(self.tr("The preview always stays on a neutral background, so colors "
                                       "are not affected by the theme.")))
        self.theme_buttons.buttonClicked.connect(
            lambda button: self.window_.set_theme(button.property("themeId")))

    def _develop(self, layout: QVBoxLayout) -> None:
        from camera_oscura.ui.develop.page import Swatch
        from camera_oscura.ui.develop.preview import BACKGROUNDS
        layout.addWidget(card_title(self.tr("Preview")))
        self.backgrounds = QButtonGroup(self)
        names = {"white": self.tr("Paper white"), "light": self.tr("Light grey"), "mid": self.tr("Mid grey"),
                 "dark": self.tr("Dark grey"), "black": self.tr("Black")}
        swatches = []
        current = self.window_.develop.background_id()
        colors = load_theme(self.window_.theme_id).colors
        for index, (key, _name, color) in enumerate(BACKGROUNDS):
            swatch = Swatch(color, self.tr("Background: {0}").format(names[key]))
            swatch.accent, swatch.line = QColor(colors["accent"]), QColor(colors["edge"])
            swatch.setChecked(key == current)
            self.backgrounds.addButton(swatch, index)
            swatches.append(swatch)
        self.backgrounds.idClicked.connect(lambda i: self.window_.develop.set_background(BACKGROUNDS[i][0]))
        self._row(layout, self.tr("Background"), *swatches, hint=self.tr(
            "The same choice as under the preview in Develop: the last one chosen stays."))
        from camera_oscura.ui.develop.page import stored_optimized, stored_view_bar
        self.optimized = QCheckBox(self.tr("Optimized preview"))
        self.optimized.setChecked(stored_optimized(self.prefs))
        self.optimized.toggled.connect(lambda on: self.window_.develop.set_optimized(on))
        self._row(layout, self.tr("Preview"), self.optimized, hint=self.tr(
            "On (default): a reduced copy of the scan, fast. Off: the whole scan at full resolution, sharper "
            "at 1:1 but a few seconds per frame and much more memory. The same checkbox as under the preview."))

        self.view_bar = QCheckBox(self.tr("Show the view bar"))
        self.view_bar.setChecked(stored_view_bar(self.prefs))
        self.view_bar.toggled.connect(lambda on: self.window_.set_view_bar(on))
        self._row(layout, self.tr("View bar"), self.view_bar, hint=self.tr(
            "Fit, backgrounds and comparisons under the preview. View › Show View Bar (T) does the same; "
            "the shortcuts work also with the bar hidden."))
        from camera_oscura.ui.develop.panels import CHANNELS, stored_channels, stored_one_open
        layout.addWidget(card_title(self.tr("Panels")))
        self.one_open = QCheckBox(self.tr("One panel open at a time"))
        self.one_open.setChecked(stored_one_open(self.prefs))
        self.one_open.toggled.connect(lambda on: self.window_.develop.panel.set_one_open(on))
        self._row(layout, self.tr("Adjustments"), self.one_open, hint=self.tr(
            "The same checkbox as at the top of the Adjustments panel."))
        layout.addWidget(card_title(self.tr("Histogram")))
        self.channels: dict[str, QCheckBox] = {}
        chosen = stored_channels(self.prefs)
        names = {"L": self.tr("Luminance"), "R": self.tr("Red"), "G": self.tr("Green"), "B": self.tr("Blue")}
        for key in CHANNELS:
            box = self.channels[key] = QCheckBox(names[key])
            box.setChecked(key in chosen)
            box.toggled.connect(self._channels_toggled)
        self._row(layout, self.tr("Channels shown"), *self.channels.values())
        from camera_oscura.ui.develop.crop_lines import LINE_KEYS, line_names, stored_lines
        layout.addWidget(card_title(self.tr("Crop")))
        self.crop_lines: dict[str, QCheckBox] = {}
        lines, names, table = stored_lines(self.prefs), line_names(), QWidget()
        grid = QGridLayout(table)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        for index, key in enumerate(LINE_KEYS):
            box = self.crop_lines[key] = QCheckBox(names[key])
            box.setChecked(key in lines)
            box.toggled.connect(self._crop_lines_toggled)
            grid.addWidget(box, index // 3, index % 3)
        self._row(layout, self.tr("Composition lines"), table, hint=native_keys(self.tr(
            "The lines in the menu of the crop bar and under the O key. Shift+O turns the triangles or the "
            "spiral. At least one stays on.")))

    def _crop_lines_toggled(self) -> None:
        chosen = [key for key, box in self.crop_lines.items() if box.isChecked()]
        if not chosen:  # almeno una
            self.sender().setChecked(True)
            return
        self.window_.develop.set_crop_lines(chosen)

    def _channels_toggled(self) -> None:
        chosen = "".join(k for k, b in self.channels.items() if b.isChecked())
        if not chosen:  # almeno un canale
            self.sender().setChecked(True)
            return
        from camera_oscura.ui.develop.panels import CHANNELS_KEY
        self.window_.develop.panel.set_channels(chosen)
        self.prefs.setValue(CHANNELS_KEY, chosen)

    def _files(self, layout: QVBoxLayout) -> None:
        from camera_oscura.ui.dialogs.export import KEY
        from camera_oscura.ui.dialogs.import_roll import info_button
        layout.addWidget(card_title(self.tr("JPEG")))
        from PySide6.QtWidgets import QSpinBox
        from camera_oscura.core.export.defaults import builtin_export_defaults
        from camera_oscura.ui.dialogs.export import _int
        self.quality_value = QSpinBox()  # la qualità "Custom", come nella finestra Esporta
        self.quality_value.setRange(1, 100)
        self.quality_value.setAccessibleName(self.tr("Custom JPEG quality"))
        self.quality_value.setValue(_int(self.prefs, "quality_custom", builtin_export_defaults().jpeg_quality["high"],
                                         lambda n: 1 <= n <= 100))
        self.quality_value.valueChanged.connect(lambda v: self.prefs.setValue(KEY + "quality_custom", v))
        self.quality = self._segment(layout, self.tr("Default quality"), KEY + "quality", (
            ("low", self.tr("Low")), ("medium", self.tr("Medium")), ("high", self.tr("High")),
            ("custom", self.tr("Custom"))), "high", self.quality_value)
        self.quality_value.setEnabled(self.quality.checkedId() == 3)
        self.quality.idClicked.connect(lambda i: self.quality_value.setEnabled(i == 3))
        self.space = self._segment(layout, self.tr("Color space"), KEY + "color_space", (
            (SPACE_SRGB, self.tr("sRGB · web")), (SPACE_ADOBE_RGB, self.tr("Adobe RGB · print"))), SPACE_SRGB)
        layout.addWidget(card_title(self.tr("Files")))
        from camera_oscura.ui.dialogs.export import file_name_tip, stored_template
        self.file_name = QLineEdit(stored_template(self.prefs))
        self.file_name.setFixedWidth(240)
        self.file_name.setAccessibleName(self.tr("File name"))
        self.file_name.setPlaceholderText(self.tr("Name of the scan"))
        self.file_name.editingFinished.connect(
            lambda: self.prefs.setValue(KEY + "file_name", self.file_name.text().strip()))
        self.file_example = QLabel()  # l'esempio del nome di un file esportato
        self.file_example.setObjectName("mono")
        self.file_name.textChanged.connect(self._show_file_example)
        self._row(layout, self.tr("File name"), self.file_name, info_button(file_name_tip(self)),
                  self.file_example)
        self._show_file_example()
        self.show_folder = QCheckBox(self.tr("Show the folder"))
        self.show_folder.setChecked(self._flag(KEY + "show_folder", True))
        self.show_folder.toggled.connect(lambda on: self.prefs.setValue(KEY + "show_folder", on))
        self._row(layout, self.tr("At the end"), self.show_folder)
        from camera_oscura.ui.dialogs.export import stored_compress
        from camera_oscura.ui.widgets.notes import warning_box
        self.compress = QCheckBox(self.tr("Compress the DNG (lossless)"))
        self.compress.setChecked(stored_compress(self.prefs))
        self.compress_warning = warning_box(self.tr(
            "Smaller DNG, but some programs based on LibRaw may not open it."), self._compress_seen)
        row = self._row(layout, self.tr("DNG"), self.compress)
        row.layout().addWidget(self.compress_warning, 1, 1)
        self.compress.toggled.connect(self._compress_toggled)
        self._compress_toggled(self.compress.isChecked(), save=False)
        layout.addWidget(card_title(self.tr("Noise and sharpening")))
        note = QHBoxLayout()
        note.addWidget(_hint(self.tr(
            "Camera Oscura reduces no noise, neither luminance nor colour: the grain and colour noise of the "
            "film stay intact in every file. Sharpening: in the DNG the Lightroom default, in the TIFF none, "
            "in the JPEG a light one of ours.")), 1)
        note.addWidget(info_button(self.tr(
            "Lightroom reduces colour noise on RAW files by itself: in our DNG it is set to 0 (luminance and "
            "colour noise reduction at 0, no sharpening value written, so Lightroom keeps its default "
            "sharpening). Everything can be changed in Lightroom.")), 0, Qt.AlignTop)
        layout.addLayout(note)

    def _show_file_example(self) -> None:
        from camera_oscura.core.export.files import ExportError
        from camera_oscura.core.export.frame_export import file_stems
        try:
            stem = file_stems(self.file_name.text(), [("IMG_0001", 13)], self.tr("Venice"), 36)["IMG_0001"]
        except ExportError:
            self.file_example.setText(self.tr("not a valid name"))
            return
        self.file_example.setText(stem + ".dng")

    def _segment(self, layout: QVBoxLayout, label: str, key: str, items, default: str, *extra) -> QButtonGroup:
        seg = QFrame()
        seg.setObjectName("segmented")
        seg_row = QHBoxLayout(seg)
        seg_row.setContentsMargins(2, 2, 2, 2)
        seg_row.setSpacing(2)
        group = QButtonGroup(self)
        saved = self.prefs.value(key)
        values = [value for value, _ in items]
        chosen = saved if saved in values else default
        for index, (value, text) in enumerate(items):
            button = QToolButton()
            button.setObjectName("segment")
            button.setCheckable(True)
            button.setText(text)
            button.setChecked(value == chosen)
            group.addButton(button, index)
            seg_row.addWidget(button)
        equal_segments(group.buttons())
        group.idClicked.connect(lambda i: self.prefs.setValue(key, values[i]))
        self._row(layout, label, seg, *extra)
        return group

    def _compress_toggled(self, on: bool, save: bool = True) -> None:
        from camera_oscura.ui.dialogs.export import KEY
        if save:
            self.prefs.setValue(KEY + "compress_dng", on)
        self.compress_warning.setVisible(on and not self._flag(KEY + "compress_warning_seen", False))

    def _compress_seen(self) -> None:
        from camera_oscura.ui.dialogs.export import KEY
        self.prefs.setValue(KEY + "compress_warning_seen", True)
        self.compress_warning.hide()

    def _catalog(self, layout: QVBoxLayout) -> None:
        from camera_oscura.ui.crash import log_path
        from camera_oscura.ui.main_window import CATALOG_FILE
        layout.addWidget(card_title(self.tr("Catalog")))
        folder = Path(self.prefs.fileName()).parent
        path = QLabel(str(folder / CATALOG_FILE))
        path.setObjectName("mono")
        path.setWordWrap(True)
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.open_catalog = QPushButton(self.tr("Open folder"))
        self.open_catalog.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
        self._row(layout, self.tr("Location"), path, self.open_catalog, hint=self.tr(
            "The catalog holds rolls, picks and adjustments; the original scans are never touched."))
        catalog = getattr(self.window_, "catalog", None)
        self.cache_size = QLabel()
        self.cache_size.setObjectName("mono")
        self.clear_cache = QPushButton(self.tr("Empty the cache"))
        self.clear_cache.setEnabled(catalog is not None)
        self.clear_cache.clicked.connect(self._clear_cache)
        self._row(layout, self.tr("Preview cache"), self.cache_size, self.clear_cache, hint=self.tr(
            "Saved previews of the Develop module, to open frames faster. Emptying it is safe: they are "
            "made again when you open the frames. Thumbnails, measurements and adjustments stay."))
        self._show_cache_size()
        layout.addWidget(card_title(self.tr("Problems")))
        self.open_logs = QPushButton(self.tr("Open the error log folder"))
        logs = log_path().parent
        self.open_logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(logs))))
        self._row(layout, self.tr("Error log"), self.open_logs, hint=self.tr(
            "Useful if something goes wrong: you can attach the file to a report."))

    def _show_cache_size(self) -> None:
        catalog = getattr(self.window_, "catalog", None)
        size = catalog.previews.size() if catalog is not None else 0
        self.cache_size.setText(self.tr("{0} MB").format(f"{size / 1e6:.0f}"))

    def _clear_cache(self) -> None:
        if QMessageBox.question(self, self.tr("Empty the cache"), self.tr(
                "Delete the saved previews? They are made again when you open the frames (a few seconds "
                "each). Scans, thumbnails and adjustments are not touched."),
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        self.window_.catalog.previews.clear()
        self._show_cache_size()

    def _shortcuts(self, layout: QVBoxLayout) -> None:
        """In sola lettura: dai menu (sempre aggiornati) più quelli che non sono voci di menu."""
        layout.addWidget(_hint(self.tr("Read only. Also opens from Help › Keyboard Shortcuts. Only P, X, U "
                                       "and D are written on buttons.")))
        actions = self.window_.actions
        menus = (
            (self.tr("General"), ("import", "export", "settings", "shortcuts", "minimize", "full_screen", "quit")),
            (self.tr("Modules and frames"), ("library", "develop", "previous", "next", "pick", "reject", "unflag")),
            (self.tr("Develop"), ("crop", "copy_crop", "paste_crop", "rotate_left", "rotate_right", "flip",
                                  "before_after", "view_bar", "zoom", "lights_out", "full_preview", "undo", "redo", "reset")),
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(0)
        column_boxes = []
        for title, keys in menus:
            box = QVBoxLayout()
            box.setSpacing(0)
            box.addWidget(card_title(title))
            for key in keys:
                action = actions.get(key)
                if action is None or action.shortcut().isEmpty():
                    continue
                text = action.text().replace("&", "").rstrip("…")
                self._key_row(box, text, *action.shortcut().toString(QKeySequence.NativeText).split("+"))
            column_boxes.append(box)
        extra = QVBoxLayout()
        extra.setSpacing(0)
        extra.addWidget(card_title(self.tr("Contact sheet and panels")))
        for text, keys in (
                (self.tr("Larger / smaller thumbnails"), ("Ctrl", "+", "−")),
                (self.tr("Zoom with the wheel"), ("Ctrl", self.tr("wheel"))),
                (self.tr("Add to the selection"), ("Ctrl", self.tr("click"))),
                (self.tr("Select a range"), (self.tr("Shift"), self.tr("click"))),
                (self.tr("Select all visible frames"), ("Ctrl", "A")),
                (self.tr("Show / hide the side panels (on the preview or the contact sheet)"), ("Tab",)),
                (self.tr("Zoom the preview where the mouse is (6% … 1600%)"), ("Ctrl", self.tr("wheel"))),
                (self.tr("Move the zoomed photo"), (self.tr("drag"),)),
                *([] if sys.platform == "darwin" else [(self.tr("Redo (also the Windows standard)"), ("Ctrl", "Y"))]),
                (self.tr("Leave a view mode (before, compare, zoom, lights, full screen)"), ("Esc",)),
                (self.tr("Crop: move it (Shift: larger steps)"), ("←", "→", "↑", "↓")),
                (self.tr("Crop: move the right / bottom side"), ("Ctrl", "←", "→", "↑", "↓")),
                (self.tr("Crop: next composition lines"), ("O",)),
                (self.tr("Crop: turn the triangles or the spiral"), (self.tr("Shift"), "O")),
                (self.tr("Crop: confirm / cancel"), (self.tr("Enter"), "Esc")),
                (self.tr("Rename the roll"), ("F2",)),
                (self.tr("Remove the roll from the catalog"), ("⌫" if sys.platform == "darwin" else self.tr("Del"),)),
                (self.tr("Move the compare divider"), (self.tr("Shift"), "←", "→")),
                (self.tr("Slider: one step / ten steps"), ("←", "→", self.tr("PgUp"), self.tr("PgDn"))),
                (self.tr("Slider back to its start"), (self.tr("Backspace"),)),
                (self.tr("Typed value: confirm / cancel"), (self.tr("Enter"), "Esc"))):
            self._key_row(extra, text, *keys)
        column_boxes.append(extra)
        for index, box in enumerate(column_boxes):
            grid.addLayout(box, index // 2, index % 2, Qt.AlignTop)
        layout.addLayout(grid)

    def _key_row(self, layout: QVBoxLayout, text: str, *keys: str) -> None:
        row = QFrame()
        row.setObjectName("dottedRow")
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 4, 0, 4)
        label = QLabel(native_keys(text))
        label.setObjectName("settingsKey")
        line.addWidget(label, 1)
        line.addWidget(_keys(*map(native_keys, keys)))
        layout.addWidget(row)

    def _advanced(self, layout: QVBoxLayout) -> None:
        """Motore di calcolo (non sul Mac). L'opzione Rust resta cliccabile
        anche se il modulo manca: lo stato scritto sotto spiega perché si usa Python (una voce
        spenta non prende il focus e non dice il motivo)."""
        from camera_oscura.core import native
        layout.addWidget(card_title(self.tr("Calculation engine")))
        self.engine = self._segment(layout, self.tr("Engine"), ENGINE_KEY, [
            (native.ENGINE_PYTHON, "Python"), (native.ENGINE_RUST, self.tr("Rust (optional)"))], native.ENGINE_PYTHON)
        self.engine_status = _hint(self._engine_status(native.current()))
        self.engine_status.setObjectName("engineStatus")
        for button in self.engine.buttons():
            button.setAccessibleDescription(self.engine_status.text())
        layout.addWidget(self.engine_status)
        self.engine_note = restart_note(self.tr("The engine will change at the next start."), self._restart_now)
        self.engine_note.hide()
        layout.addWidget(self.engine_note)
        self.engine.idClicked.connect(self._engine_changed)
        layout.addWidget(_hint(self.tr(
            "Python is the usual engine. Rust is optional: it does only the parts confirmed identical "
            "to Python, and if something goes wrong Camera Oscura goes back to Python on its own.")))

    def _engine_status(self, engine) -> str:
        """Motore in uso e disponibilità di Rust; se Rust non si può usare, solo il motivo (che
        dice già che si usa Python)."""
        from camera_oscura.core import native
        if engine.probe.available:
            in_use = self.tr("In use now: %1.").replace("%1", "Rust" if engine.active == native.ENGINE_RUST else "Python")
            available = self.tr("Rust is available in this installation.")
            return in_use + " " + available
        return {
            native.ERR_LOAD_FAILED: self.tr("Rust could not be loaded in this installation: Python is used."),
            native.ERR_INTERFACE: self.tr(
                "The Rust part of this installation belongs to another version of Camera Oscura: Python is used."),
        }.get(engine.probe.error, self.tr("Rust is not available in this installation: Python is used."))

    def _engine_changed(self, index: int) -> None:
        from camera_oscura.core import native
        self.prefs.sync()  # scritta subito: deve esserci anche se l'app riparte adesso
        self.engine_note.setVisible(native.ENGINES[index] != native.current().chosen)

    def _about(self, layout: QVBoxLayout) -> None:
        from camera_oscura.ui.main_window import SafelightDot, app_version
        logo = QHBoxLayout()
        logo.setContentsMargins(0, 12, 0, 0)
        logo.setSpacing(10)
        logo.addWidget(SafelightDot(), 0, Qt.AlignVCenter)
        name = QLabel("Camera Oscura")
        name.setObjectName("aboutTitle")
        logo.addWidget(name)
        logo.addStretch(1)
        layout.addLayout(logo)
        self.version_label = _hint(self.tr("Version {0} · offline, no account, no connection").format(app_version()))
        layout.addWidget(self.version_label)
        layout.addWidget(_hint(self.tr("From camera-scanned film negatives to finished photos: a JPEG to share, "
                                       "or a DNG for Lightroom.")))
        # Aprono il browser di sistema: l'app resta offline
        links = QHBoxLayout()
        self.link_buttons: dict[str, QPushButton] = {}
        for key, label, url in about_links():
            button = QPushButton(self.tr(label))
            button.setEnabled(url is not None)
            if url is None:
                tip = self.tr("The address is missing in this copy of the program.")
            elif key == UPDATES_KEY:
                tip = self.tr("Opens the releases page in the browser, where you can compare your version ({0}) "
                              "with the latest one. Camera Oscura never connects to the internet by itself."
                              ).format(app_version())
            else:
                tip = self.tr("Opens {0} in the browser.").format(url)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, u=url: open_link(self, u))
            links.addWidget(button)
            self.link_buttons[key] = button
        links.addStretch(1)
        layout.addLayout(links)
        layout.addWidget(card_title(self.tr("Credits")))
        self.credits_box = QFrame()
        self.credits_box.setObjectName("creditsBox")
        box = QVBoxLayout(self.credits_box)
        box.setContentsMargins(14, 8, 14, 8)
        for person, role in CREDITS:
            box.addWidget(self._pair(person, self.tr(role)))
        layout.addWidget(self.credits_box)
        layout.addWidget(card_title(self.tr("Licenses")))
        for what, licence in LICENSES:
            layout.addWidget(self._pair(self.tr(what), licence))
        layout.addWidget(_hint(self.tr(
            "Camera Oscura is free software: you can redistribute it and modify it under the GNU General "
            "Public License, version 3 or later. It comes with no warranty. A modified version must say "
            "clearly that it is modified. Kodak, Adobe, Lightroom and DNG are trademarks of their owners, "
            "named only for compatibility: Camera Oscura is not affiliated with them.")))
        buttons = QHBoxLayout()
        self.legal_buttons: dict[str, QPushButton] = {}
        for name, label in LEGAL_FILES:
            button = QPushButton(self.tr(label))
            path = legal_path(name)
            button.setEnabled(path is not None)
            if path is None:
                button.setToolTip(self.tr("The file {0} is missing next to the program.").format(name))
            button.clicked.connect(lambda _=False, p=path, t=self.tr(label): self._show_text(t, p))
            buttons.addWidget(button)
            self.legal_buttons[name] = button
        buttons.addStretch(1)
        layout.addLayout(buttons)
        layout.addWidget(_hint(self.tr("The licence texts of the fonts are included with the program, next to "
                                       "the font files.")))

    @staticmethod
    def _pair(left_text: str, right_text: str) -> QFrame:
        row = QFrame()
        row.setObjectName("dottedRow")
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 4, 0, 4)
        left = QLabel(left_text)
        left.setObjectName("kvValue")
        right = QLabel(right_text)
        right.setObjectName("settingsKey")
        line.addWidget(left, 1)
        line.addWidget(right)
        return row

    def _show_text(self, title: str, path: Path) -> None:
        """Il testo legale in una finestra da leggere (Markdown impaginato, il resto com'è)."""
        from PySide6.QtWidgets import QTextBrowser
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(760, 640)
        col = QVBoxLayout(dialog)
        view = QTextBrowser()
        view.setOpenExternalLinks(True)
        text = path.read_text(encoding="utf-8", errors="replace")
        view.setMarkdown(text) if path.suffix == ".md" else view.setPlainText(text)
        col.addWidget(view)
        self.text_dialog = dialog  # per i test
        dialog.show()

    # ------------------------------------------------------------------ tema

    def _show_theme(self, theme_id: str) -> None:
        for button in self.theme_buttons.buttons():
            button.setChecked(button.property("themeId") == theme_id)

    def done(self, result: int) -> None:
        self.window_.themeChanged.disconnect(self._show_theme)
        super().done(result)
