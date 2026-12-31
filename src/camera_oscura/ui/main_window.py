"""La finestra principale: barra dei menu, barra superiore, moduli Libreria e Sviluppo.

La Libreria sta in ui/library/, lo Sviluppo in ui/develop/ (centro;
i pannelli ai lati in ui/develop/panels.py). Il
catalogo è catalog.sqlite nella cartella delle preferenze (%APPDATA%\\CameraOscura\\), con
le miniature accanto. Le voci dei menu dei passi
successivi sono visibili ma disattivate: si accendono
quando funzionano.

Testi in inglese dentro tr(): la traduzione italiana sta nei file di Qt.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QByteArray, QCoreApplication, QEvent, QPoint, QPointF, QRect, QRectF, QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QKeySequence, QPainter, QRadialGradient
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu,
    QMessageBox, QPushButton, QStackedWidget, QStyle, QToolButton, QVBoxLayout, QWidget,
)

from camera_oscura.catalog.catalog import PICK, REJECT, UNFLAGGED, Catalog, CatalogError
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.roll_batch import RollSpecError, roll_spec_from_dict
from camera_oscura.ui import motion
from camera_oscura.ui.prefs import pref_bool
from camera_oscura.ui.widgets.elided import ElidedLabel
from camera_oscura.ui.window_place import normal_as_maximized, restore_normal
from camera_oscura.version import app_version
from camera_oscura.ui.develop.page import DevelopPage
from camera_oscura.ui.library.page import LibraryPage, remove_frames_text
from camera_oscura.ui.themes.theme import (
    DEFAULT_THEME, THEME_IDS, ThemeError, load_theme, palette, stylesheet, svg_icon,
)

LIBRARY, DEVELOP = 0, 1  # pagine dei due moduli
THEME_KEY = "appearance/theme"
CATALOG_FILE = "catalog.sqlite"  # accanto al file delle preferenze
FILM_KEY = "import/film_profile"  # ultimo profilo pellicola scelto nella finestra Importa
MIN_WIDTH = 1024  # finestra mai più stretta
# ci sta su 1366 × 768 al 125% (1093 × 576 px logici meno la barra del titolo)
MIN_HEIGHT = 520
# Dove si era alla chiusura: pagina, rullino e fotogramma
SESSION_PAGE_KEY, SESSION_ROLL_KEY, SESSION_FRAME_KEY = "session/page", "session/roll", "session/frame"
# Finestra all'avvio: misura e posizione in finestra (saveGeometry)
# e ingrandita sì / no
WINDOW_GEOMETRY_KEY, WINDOW_MAXIMIZED_KEY = "window/geometry", "window/maximized"


def _int(value) -> int | None:
    """Un intero dalle preferenze (QSettings in formato INI restituisce testi)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class TopBar(QFrame):
    """La testata: disegna la riga di base (2 px, colore `edge`) tranne sotto la linguetta
    attiva, che così si unisce al foglio sotto (come una cartella del raccoglitore)."""

    HEIGHT = 58
    LINE = 2

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.tabs: QButtonGroup | None = None
        self.edge = QColor("#7d7363")
        self.sheet = QColor("#15120e")

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        y = self.height() - self.LINE
        p.fillRect(0, y, self.width(), self.LINE, self.edge)
        checked = self.tabs.checkedButton() if self.tabs is not None else None
        if checked is not None:
            left = checked.mapTo(self, checked.rect().topLeft()).x()
            p.fillRect(left + self.LINE, y, checked.width() - 2 * self.LINE, self.LINE, self.sheet)


class SafelightDot(QWidget):
    """La luce inattinica rossa accanto al nome."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(16, 16)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        glow = QRadialGradient(QPointF(8, 8), 8)
        glow.setColorAt(0, QColor(192, 57, 43, 150))
        glow.setColorAt(1, QColor(192, 57, 43, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QRectF(0, 0, 16, 16))
        p.setBrush(QColor("#c0392b"))
        p.drawEllipse(QRectF(3.5, 3.5, 9, 9))


def saved_theme_id(settings: QSettings) -> str:
    """Il tema salvato nelle preferenze; un valore sconosciuto torna al predefinito."""
    value = settings.value(THEME_KEY, DEFAULT_THEME)
    return value if value in THEME_IDS else DEFAULT_THEME


class LightsOverlay(QWidget):
    """Luci attenuate o spente (L): un velo nero su tutta la finestra tranne
    l'anteprima dello Sviluppo. Non prende il mouse né la tastiera."""

    ALPHA = (0, 204, 255)  # accese, attenuate (80%), spente

    def __init__(self, parent: QWidget, hole: QWidget) -> None:
        super().__init__(parent)
        self.hole = hole
        self.level = 0
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        parent.installEventFilter(self)
        self.hide()

    def set_level(self, level: int) -> None:
        self.level = level
        self.setGeometry(self.parentWidget().rect())
        self.setVisible(level > 0)
        self.raise_()
        self.update()

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Resize and self.level:
            self.setGeometry(self.parentWidget().rect())
        return False

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        veil = QColor(0, 0, 0, self.ALPHA[self.level])
        hole = QRect(self.hole.mapTo(self.parentWidget(), QPoint(0, 0)), self.hole.size()) if self.hole.isVisible() else QRect()
        for rect in (QRect(0, 0, self.width(), hole.top()), QRect(0, hole.bottom() + 1, self.width(), self.height()),
                     QRect(0, hole.top(), hole.left(), hole.height()),
                     QRect(hole.right() + 1, hole.top(), self.width(), hole.height())) if not hole.isNull() else (self.rect(),):
            p.fillRect(rect, veil)


class MainWindow(QMainWindow):

    themeChanged = Signal(str)

    def __init__(self, settings: QSettings) -> None:
        super().__init__()
        self.settings = settings
        self.theme_id = saved_theme_id(settings)
        self.actions: dict[str, QAction] = {}  # per chiave, anche per i test
        self.export_job = None  # export in corso
        self.export_progress = None
        self.last_export: list = []
        self.setWindowTitle("Camera Oscura")
        self.resize(1440, 900)
        # Larghezza minima dalle pagine (con la Libreria aperta i filtri non si tagliano
        # mai), almeno 1024 grazie alla testata (sotto, `_build_topbar`): con un minimo esplicito
        # della finestra Qt ignorerebbe quello delle pagine
        self.setMinimumHeight(MIN_HEIGHT)

        self.catalog_error = ""
        try:
            self.catalog: Catalog | None = Catalog(Path(settings.fileName()).parent / CATALOG_FILE)
        except CatalogError as error:  # catalogo rovinato o di una versione più recente: l'app si apre lo stesso
            self.catalog, self.catalog_error = None, error.code
        self._build_pages()
        if self.catalog is None:
            self.library.empty.setText(self.tr("The catalog could not be opened ({0}):\n{1}").format(
                self.catalog_error, Path(settings.fileName()).parent / CATALOG_FILE))
        self._build_menus()
        self._build_topbar()
        self._place_roll_picker()
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.topbar)
        layout.addWidget(self.pages, 1)
        self.setCentralWidget(central)
        self._full_preview = None  # F: (widget nascosti, stato della finestra) per tornare come prima
        self._closed = False  # dopo closeEvent: niente lavoro rimandato sul catalogo chiuso
        self.restart_requested = False  # "Restart now" (lingua): `app.main` riparte
        self.lights = LightsOverlay(central, self.develop.preview)  # L
        for watched in (self.develop.preview, self.library.sheet):  # Tab = pannelli (vedi eventFilter)
            watched.installEventFilter(self)
        for page in (self.library, self.develop):  # schermo stretto: la finestra resta dentro
            for panel in (page.left_panel, page.right_panel):
                panel.toggled.connect(lambda _on: self._schedule_on_screen())

        self.set_theme(self.theme_id)
        from camera_oscura.ui.develop.page import stored_view_bar
        self.set_view_bar(stored_view_bar(settings), animated=False)
        from camera_oscura.ui.app import set_tips
        from camera_oscura.ui.dialogs.settings import tips_on
        set_tips(tips_on(settings))  # Impostazioni › General › Show tips
        self.show_module(LIBRARY)
        self._restore_session()
        # all'avvio il focus non va sulla prima scheda: il bordo del focus comparirebbe
        # senza aver usato la tastiera; con Tab si entra nella barra superiore
        self.pages.setFocusPolicy(Qt.ClickFocus)
        self.pages.setFocus()

    # ------------------------------------------------------------------ moduli

    def _build_pages(self) -> None:
        self.pages = QStackedWidget()
        self.library = LibraryPage(self.catalog, self.settings, first_roll=self._session_roll())
        self.library.importRequested.connect(self.import_roll)
        self.library.developRequested.connect(self.open_in_develop)
        self.pages.addWidget(self.library)
        self.develop = DevelopPage(self.catalog, self.settings)
        self.develop.remeasureRequested.connect(self.remeasure_roll)
        self.develop.thumbnailChanged.connect(
            lambda roll_id, name: self.library.refresh_frame(name) if roll_id == self.library.roll_id else None)
        self.develop.cancelMeasureRequested.connect(self.cancel_measure)
        self.develop.viewBarRequested.connect(self.set_view_bar)
        self.library.jobStatus.connect(self.develop.set_measuring)
        self.library.jobFinished.connect(self.develop.roll_measured)
        self.library.rollRemoved.connect(self.develop.roll_removed)
        self.library.framesRemoved.connect(self.develop.frames_removed)
        self.develop.removeFramesRequested.connect(lambda roll_id, names: self.remove_frames(names, roll_id))
        self.library.turnRequested.connect(
            lambda roll_id, *turn: self.library.turned(self.develop.turn_frames(roll_id, *turn)))
        self.library.scansRelinked.connect(self.develop.scans_relinked)
        self.library.rollRenamed.connect(lambda _roll: self.develop.reload_rolls())
        self.library.rollAdded.connect(lambda _roll: self.develop.reload_rolls())
        # Menu "Roll" della testata (in tutti e due i moduli): sceglie il rullino della
        # pagina mostrata e segue quello della Libreria
        self.develop.picker_roll = lambda: self._module().roll_id
        # Nessuna animazione mentre si trascina un cursore o si ricalcola l'anteprima
        motion.busy = lambda: self.develop.panel.dragging() or self.develop.job.running
        self.develop.roll_combo.activated.disconnect(self.develop._roll_chosen)
        self.develop.roll_combo.activated.connect(self._roll_picked)
        self.develop.roll_combo.fitted.connect(lambda: self.library._fit_timer.start())  # nome più lungo o più corto
        self.library.rollShown.connect(lambda roll_id: self._show_picked_roll(roll_id) if
                                       self.pages.currentIndex() == LIBRARY else None)
        if self.library.job is not None:  # import ripreso all'avvio, prima di questi collegamenti
            self.develop.set_measuring(self.library.job.roll_id, self.library.progress_label.text())
        self.pages.addWidget(self.develop)

    def _frames_to_remove(self) -> tuple[int | None, list[str]]:
        page = self._module()
        return page.roll_id, (page.selected_names() if page.roll_id is not None else [])

    def _update_remove_frames(self) -> None:
        """La voce del menu File dice quanti fotogrammi toglie; spenta senza fotogrammi
        o durante la misura del rullino."""
        action = self.actions["remove_frames"]
        roll_id, names = self._frames_to_remove()
        action.setText(remove_frames_text(max(1, len(names))))
        action.setEnabled(self.catalog is not None and bool(names) and self.library.can_remove_frames(roll_id))
        self.actions["remeasure"].setEnabled(self.catalog is not None and roll_id is not None
                                             and self.library.job is None)

    def remove_frames(self, names: list[str] | None = None, roll_id: int | None = None) -> bool:
        """Toglie i fotogrammi scelti nella pagina mostrata (o questi, dalla striscia dello Sviluppo)."""
        if names is None:
            roll_id, names = self._frames_to_remove()
        return self.library.remove_frames(roll_id, names)

    def switch_module(self, index: int) -> None:
        """Dalle linguette e da G / D: linguetta e pagina cambiano NELLO STESSO
        istante (mai per un attimo linguetta nuova e contenuto vecchio); il lavoro pesante (fotogramma da
        aprire, miniature) parte dopo il primo disegno; il contenuto compare in dissolvenza."""
        leaving = self.pages.currentIndex()
        if index == leaving:
            self.show_module(index, sync=False)
            return
        self.setUpdatesEnabled(False)
        try:
            self._show_page(index)
        finally:
            self.setUpdatesEnabled(True)
        motion.fade_in(self.pages.currentWidget())
        QTimer.singleShot(0, self, lambda: self._sync_module(index, leaving))

    def _sync_module(self, index: int, leaving: int) -> None:
        if self.pages.currentIndex() != index:  # cambio rapido ripetuto: vale solo l'ultimo
            return
        if self._closed:  # finestra chiusa subito dopo il cambio: catalogo già chiuso
            return
        self._sync_frames(index, leaving)
        if index == DEVELOP:
            self.develop.reload_rolls()
        self._show_picked_roll(self._module().roll_id)

    def show_module(self, index: int, sync: bool = True) -> None:
        """G / D / schede: Sviluppo apre il fotogramma corrente della Libreria (come Lightroom),
        la Libreria torna sul fotogramma dello Sviluppo. `sync=False`: il fotogramma è già scelto.
        Tutto subito (le linguette e le scorciatoie passano da `switch_module`)."""
        leaving = self.pages.currentIndex()
        if sync:
            self._sync_frames(index, leaving)
        if index == DEVELOP:
            self.develop.reload_rolls()
        self._show_page(index)

    def _sync_frames(self, index: int, leaving: int) -> None:
        if index == DEVELOP and leaving != DEVELOP and self.library.roll_id is not None:
            name = self.library.current_name()
            if (self.library.roll_id, name) != self.develop.current() or self.develop.name is None:
                self.develop.open_frame(self.library.roll_id, name)
            else:  # stesso fotogramma: solo P/X e avvisi cambiati nella Libreria
                self.develop.refresh_frames()
        elif index == LIBRARY and leaving == DEVELOP and self.develop.roll_id is not None:
            self.library.select_frame(*self.develop.current())
            self.library.refresh_frames()  # P/X, rotazioni e miniature cambiati nello Sviluppo
            self.library.check_scans()

    def _show_page(self, index: int) -> None:
        if index != DEVELOP and getattr(self, "_full_preview", None) is not None:
            self.toggle_full_preview()  # F e L valgono solo nello Sviluppo: tornando alla Libreria si esce
        if index != DEVELOP and getattr(self, "lights", None) is not None and self.lights.level:
            self.lights.set_level(0)
        if index != DEVELOP:
            self.develop.end_crop(True)
        self.pages.setCurrentIndex(index)
        self.tab_buttons.button(index).setChecked(True)
        for i in (LIBRARY, DEVELOP):  # altezze delle linguette qui, insieme alla pagina
            self._tab_height(self.tab_buttons.button(i), i == index)
        self._show_picked_roll(self._module().roll_id)
        self._place_roll_picker()
        self.topbar.update()
        self.actions["library"].setChecked(index == LIBRARY)
        self.actions["develop"].setChecked(index == DEVELOP)
        for key in ("before_after", "zoom", "undo", "redo", "reset",
                    "crop", "copy_crop", "paste_crop", "full_preview"):  # solo nello Sviluppo

            self.actions[key].setEnabled(index == DEVELOP and self.catalog is not None)

    def changeEvent(self, event) -> None:
        """Tornando all'app (es. da Esplora file) la Libreria ricontrolla le scansioni."""
        super().changeEvent(event)
        if (event.type() == QEvent.ActivationChange and self.isActiveWindow() and hasattr(self, "develop")
                and not self._closed  # chiudendo, Windows può ridarle il fuoco: catalogo già chiuso
                and self.pages.currentIndex() == LIBRARY):
            self.library.check_scans()

    def _place_roll_picker(self) -> None:
        """Il menu "Roll" va nella barra della pagina mostrata (un solo menu, spostato)."""
        slot = self._module().roll_slot
        if slot.indexOf(self.roll_picker) < 0:
            slot.addWidget(self.roll_picker)
            self.roll_picker.show()

    def _roll_picked(self, index: int) -> None:
        if self.pages.currentIndex() == LIBRARY:
            self.library.select_roll(self.develop.roll_combo.itemData(index))
        else:
            self.develop._roll_chosen(index)

    def _show_picked_roll(self, roll_id: int | None) -> None:
        combo = self.develop.roll_combo
        combo.blockSignals(True)
        combo.setCurrentIndex(combo.findData(roll_id))
        combo.blockSignals(False)
        combo.refit()

    def _module(self):
        """La pagina mostrata: P/X/U e le frecce agiscono lì."""
        return self.develop if self.pages.currentIndex() == DEVELOP else self.library

    def open_in_develop(self, roll_id: int, name: str) -> None:
        self.develop.open_frame(roll_id, name)
        self.show_module(DEVELOP, sync=False)

    def cancel_measure(self, roll_id: int) -> None:
        """Annulla dallo Sviluppo: la stessa conferma e le stesse regole della Libreria."""
        job = self.library.job
        if job is not None and job.roll_id == roll_id:
            self.library.abort_import()

    def remeasure_roll(self, roll_id: int) -> None:
        """"Re-measure the roll" (Sviluppo, menu File): il lavoro della Libreria (un rullino alla volta)."""
        self.develop.end_crop(True)
        self.develop.flush_save()
        self.library.remeasure_roll(roll_id)

    # ------------------------------------------------------------------ menu

    def _add(self, menu: QMenu, key: str, text: str, shortcut=None, slot=None,
             checkable: bool = False) -> QAction:
        """Una voce di menu; senza `slot` resta disattivata (arriva in un passo successivo)."""
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.setCheckable(checkable)
        if slot is None:
            action.setEnabled(False)
        else:
            action.triggered.connect(slot)
        menu.addAction(action)
        # anche sulla finestra: con la barra dei menu nascosta (anteprima a tutto schermo, F) le
        # scorciatoie delle sole voci di menu non funzionerebbero (F e Z comprese)
        self.addAction(action)
        self.actions[key] = action
        return action

    def _build_menus(self) -> None:
        bar = self.menuBar()
        add = self._add

        m = bar.addMenu(self.tr("&File"))
        add(m, "import", self.tr("Import Roll…"), "Ctrl+Shift+I",
            self.import_roll if self.catalog is not None else None)
        add(m, "remove_frames", remove_frames_text(1), None,
            (lambda: self.remove_frames()) if self.catalog is not None else None)
        add(m, "remeasure", self.tr("Re-measure the roll"), None,
            (lambda: self.remeasure_roll(self._module().roll_id)) if self.catalog is not None else None)
        add(m, "remove_roll", self.tr("Remove Roll from Catalog…"), None,
            (lambda: self.library.remove_current_roll()) if self.catalog is not None else None)
        m.aboutToShow.connect(self._update_remove_frames)
        add(m, "export", self.tr("Export…"), "Ctrl+Shift+E", self.export if self.catalog is not None else None)
        m.addSeparator()
        # `setMenuRole`: sul Mac queste voci vanno nel menu dell'app, altrove non cambia nulla
        add(m, "settings", self.tr("Settings…"), "Ctrl+,", self.open_settings).setMenuRole(QAction.PreferencesRole)
        m.addSeparator()
        add(m, "quit", self.tr("Quit"), QKeySequence.Quit, self.close).setMenuRole(QAction.QuitRole)

        m = bar.addMenu(self.tr("&Edit"))
        add(m, "undo", self.tr("Undo"), QKeySequence.Undo, lambda: self.develop.undo())
        add(m, "redo", self.tr("Redo"), "Ctrl+Shift+Z", lambda: self.develop.redo())
        # Ctrl+Shift+Z come nella maggior parte dei programmi (si vede nel menu e nell'elenco);
        # Ctrl+Y, lo standard di Windows, funziona lo stesso
        self.actions["redo"].setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        m.addSeparator()
        add(m, "reset", self.tr("Reset Settings"), "Ctrl+Shift+R", lambda: self.develop.reset_all())

        m = bar.addMenu(self.tr("&View"))
        add(m, "library", self.tr("Library"), "G", lambda: self.switch_module(LIBRARY), True)
        add(m, "develop", self.tr("Develop"), "D", lambda: self.switch_module(DEVELOP), True)
        m.addSeparator()
        add(m, "before_after", self.tr("Before / After"), "\\", lambda: self.develop.toggle_before())
        add(m, "view_bar", self.tr("Show View Bar"), "T", self.set_view_bar, True)
        add(m, "zoom", self.tr("Zoom: Fit / 100%"), "Z", 
            lambda: None if self.develop.cropping else self.develop.preview.toggle_zoom())
        # Tab come in Lightroom, ma solo con il focus sull'anteprima o sul provino (altrove Tab
        # resta il tasto per passare da un comando all'altro: serve a chi usa la tastiera)
        add(m, "panels", self.tr("Show / Hide Panels"), None, self.toggle_panels)
        self.actions["panels"].setText(self.tr("Show / Hide Panels") + "\tTab")
        add(m, "lights_out", self.tr("Lights Out"), "L", self.cycle_lights)
        add(m, "full_preview", self.tr("Full-Screen Preview"), "F", self.toggle_full_preview)
        m.addSeparator()
        themes = m.addMenu(self.tr("Theme"))
        group = QActionGroup(self)
        for theme_id in THEME_IDS:
            try:
                name = load_theme(theme_id).name
            except ThemeError:  # file del tema rovinato: la voce resta, set_theme lo spiega
                name = theme_id
            action = add(themes, f"theme_{theme_id}", name, None,
                         lambda _=False, t=theme_id: self.set_theme(t), True)
            group.addAction(action)

        m = bar.addMenu(self.tr("F&rame"))
        add(m, "pick", self.tr("Pick"), "P", lambda: self._module().set_pick(PICK))
        add(m, "reject", self.tr("Reject"), "X", lambda: self._module().set_pick(REJECT))
        add(m, "unflag", self.tr("Unflag"), "U", lambda: self._module().set_pick(UNFLAGGED))
        m.addSeparator()
        add(m, "previous", self.tr("Previous Frame"), "Left", lambda: self._module().move(-1))
        add(m, "next", self.tr("Next Frame"), "Right", lambda: self._module().move(1))
        m.addSeparator()
        add(m, "crop", self.tr("Crop"), "R", lambda: self.develop.toggle_crop())
        add(m, "copy_crop", self.tr("Copy Crop"), "Ctrl+Shift+C", lambda: self.develop.copy_crop())
        add(m, "paste_crop", self.tr("Paste Crop"), "Ctrl+Shift+V", lambda: self.develop.paste_selected())
        add(m, "rotate_left", self.tr("Rotate Left"), "Ctrl+[", lambda: self._module().rotate(-1))
        add(m, "rotate_right", self.tr("Rotate Right"), "Ctrl+]", lambda: self._module().rotate(1))
        add(m, "flip", self.tr("Flip Horizontal"), None, lambda: self._module().toggle_flip())

        m = bar.addMenu(self.tr("&Window"))
        add(m, "minimize", self.tr("Minimize"), "Ctrl+M", self.showMinimized)
        add(m, "full_screen", self.tr("Full Screen"), QKeySequence.FullScreen,
            self.toggle_full_screen, True)

        # Niente voci spente nel menu per funzioni che non ci sono ancora (le guide):
        # si aggiungono insieme alla funzione
        self.help_menu = m = bar.addMenu(self.tr("&Help"))
        add(m, "shortcuts", self.tr("Keyboard Shortcuts"), "Ctrl+/", lambda: self.open_settings("shortcuts"))
        m.addSeparator()
        add(m, "about", self.tr("About Camera Oscura"), None, self.show_about).setMenuRole(QAction.AboutRole)

    # ------------------------------------------------------------------ barra superiore

    def _icon_button(self, name: str, text: str) -> QToolButton:
        button = QToolButton()
        button.setObjectName("iconButton")
        button.setFixedSize(34, 34)
        button.setToolTip(text)
        button.setAccessibleName(text)  # per i lettori di schermo: è un pulsante di sola icona
        button.setProperty("iconName", name)
        return button

    def _build_topbar(self) -> None:
        """Testata: nome con la luce inattinica, linguette del raccoglitore
        (Libreria / Sviluppo) appoggiate sulla riga di base, a destra rullino, Export…, ? e
        ingranaggio."""
        self.topbar = TopBar()
        self.topbar.setObjectName("topbar")
        self.topbar.setFixedHeight(TopBar.HEIGHT)
        self.topbar.setMinimumWidth(MIN_WIDTH)  # il pavimento della finestra (vedi __init__)
        row = QHBoxLayout(self.topbar)
        row.setContentsMargins(20, 0, 14, TopBar.LINE)  # le linguette appoggiate SULLA riga di base
        row.setSpacing(26)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        brand_row.addWidget(SafelightDot())
        brand = QLabel("Camera Oscura")
        brand.setObjectName("brand")
        brand_row.addWidget(brand)
        row.addLayout(brand_row)

        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self.tab_buttons = QButtonGroup(self)
        for index, text in ((LIBRARY, self.tr("Library")), (DEVELOP, self.tr("Develop"))):
            button = QToolButton()
            button.setObjectName("tab")
            button.setText(text)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.TabFocus)
            button.setCursor(Qt.PointingHandCursor)
            self._tab_height(button, False)
            self.tab_buttons.addButton(button, index)
            tabs.addWidget(button, 0, Qt.AlignBottom)
        self.tab_buttons.idClicked.connect(self.switch_module)
        self.topbar.tabs = self.tab_buttons
        row.addLayout(tabs)
        row.addStretch(1)

        right = QHBoxLayout()
        right.setSpacing(8)
        # Menu "Roll": al centro della barra sopra
        # l'anteprima o il provino, nello stesso posto nei due moduli (`_place_roll_picker`)
        self.roll_picker = QWidget()
        self.roll_picker.setObjectName("rollPicker")
        picker = QHBoxLayout(self.roll_picker)
        picker.setContentsMargins(0, 0, 0, 0)
        picker.setSpacing(8)
        roll_label = ElidedLabel(self.tr("Roll"))  # con poco posto si accorcia e sparisce
        roll_label.setObjectName("rollLabel")
        picker.addWidget(roll_label)
        picker.addWidget(self.develop.roll_combo)
        self.library.set_roll_picker(self.roll_picker)
        self.export_button = QPushButton(self.tr("Export…"))
        self.export_button.setObjectName("quietButton")
        self.export_button.setFocusPolicy(Qt.TabFocus)
        self.export_button.setEnabled(self.catalog is not None)
        self.export_button.clicked.connect(self.export)
        right.addWidget(self.export_button)
        self.help_button = self._icon_button("help", self.tr("Help"))
        self.help_button.setMenu(self.help_menu)
        self.help_button.setPopupMode(QToolButton.InstantPopup)
        self.settings_button = self._icon_button("settings", self.tr("Settings"))
        self.settings_button.clicked.connect(lambda: self.open_settings())
        right.addWidget(self.help_button)
        right.addWidget(self.settings_button)
        row.addLayout(right)

    @staticmethod
    def _tab_height(button: QToolButton, checked: bool) -> None:
        """Linguetta attiva più alta (e del colore del foglio): ben distinta anche nel chiaro."""
        button.setFixedHeight(42 if checked else 34)
        if button.parentWidget() is not None:
            button.parentWidget().update()

    # ------------------------------------------------------------------ azioni

    def set_theme(self, theme_id: str) -> None:
        """Applica il tema a tutta l'app e lo salva nelle preferenze. Un file del tema rovinato
        (colore mancante, JSON illeggibile): messaggio con il codice e il tema predefinito; se è
        rovinato anche quello, l'errore arriva alla finestra degli errori d'avvio (ui/crash.py)."""
        try:
            theme = load_theme(theme_id)
        except ThemeError as error:
            if theme_id == DEFAULT_THEME:
                raise
            QMessageBox.warning(self, self.tr("Theme"), self.tr(
                "The theme “{0}” cannot be used ({1}: {2}). Camera Oscura uses the default theme.").format(
                theme_id, error.code, error.detail))
            theme_id, theme = DEFAULT_THEME, load_theme(DEFAULT_THEME)
        app = QApplication.instance()
        from camera_oscura.ui.event_router import STYLE_STORM, paused_for
        with paused_for(STYLE_STORM):  # il tempo del cambio di tema è quasi tutto qui dentro (Qt)
            app.setPalette(palette(theme))
            app.setStyleSheet(stylesheet(theme))
        for button in (self.help_button, self.settings_button):
            button.setIcon(svg_icon(button.property("iconName"), theme.colors["text2"]))
        motion.hover_fade().colors = theme.colors
        from camera_oscura.ui.titlebar import title_bars
        title_bars().set_theme(theme.colors, theme.dark)  # barra del titolo di Windows, tutte le finestre
        self.topbar.edge, self.topbar.sheet = QColor(theme.colors["edge"]), QColor(theme.colors["panel"])
        self.topbar.update()
        self.library.set_colors(theme.colors)
        self.develop.set_colors(theme.colors)
        self.actions[f"theme_{theme_id}"].setChecked(True)
        self.settings.setValue(THEME_KEY, theme_id)
        self.theme_id = theme_id
        self.themeChanged.emit(theme_id)

    def import_roll(self) -> None:
        """Finestra Importa → rullino nel catalogo → misura e miniature in background."""
        from camera_oscura.ui.dialogs.import_roll import ImportDialog

        from camera_oscura.ui.dialogs.settings import IMPORT_FOLDER_KEY
        start = self.settings.value(IMPORT_FOLDER_KEY)
        dialog = ImportDialog(self, film_profile=self.settings.value(FILM_KEY),
                              start_folder=Path(start) if isinstance(start, str) and start else None)
        if dialog.exec() != QDialog.Accepted:
            return
        self.settings.setValue(FILM_KEY, dialog.film_profile())
        self.add_imported_roll(dialog.roll_data(), dialog.root, dialog.roll_name)

    def add_imported_roll(self, data: dict, root, name: str, confirm: bool = True) -> int | None:
        """Mette nel catalogo il rullino della finestra Importa e avvia misura e miniature.
        Scansioni già in un altro rullino: si chiede conferma. Nome già usato: "nome (2)"."""
        try:
            spec = roll_spec_from_dict(data, Path(root).absolute())
        except RollSpecError as error:
            QMessageBox.warning(self, self.tr("Import a Roll"), self.tr(
                "The roll could not be imported ({0}): {1}").format(error.code, error.detail))
            return None
        twins = self.catalog.rolls_with_scans(f.path for f in spec.frames)
        if twins and confirm and QMessageBox.question(
                self, self.tr("Import a Roll"),
                self.tr("Some of these scans are already in the catalog (roll “{0}”).\n\n"
                        "Import them again as a new roll?").format("”, “".join(twins)),
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return None
        try:
            roll_id = self.catalog.add_roll(data, root, self.catalog.unique_name(name or self.tr("Untitled roll")))
        except RollSpecError as error:
            QMessageBox.warning(self, self.tr("Import a Roll"), self.tr(
                "The roll could not be imported ({0}): {1}").format(error.code, error.detail))
            return None
        self.show_module(LIBRARY)
        self.library.start_job(roll_id)  # prima del ricaricamento: non è una "ripresa"
        self.library.reload_rolls(roll_id)
        self.develop.reload_rolls()
        return roll_id

    # ------------------------------------------------------------------ export

    def export(self) -> None:
        """Finestra Esporta → nomi dei file (mai sovrascrivere in silenzio) → export in un thread
        con l'avanzamento → riepilogo. Dalla pagina mostrata: il suo rullino, il corrente, i selezionati."""
        from camera_oscura.ui.dialogs.export import ExportDialog

        module = self._module()
        roll_id = module.roll_id
        title = self.tr("Export")
        if roll_id is None:
            QMessageBox.information(self, title, self.tr("Open a roll to export its frames."))
            return
        if self.export_job is not None:
            return
        job = self.library.job
        if job is not None and job.roll_id == roll_id:
            QMessageBox.information(self, title, self.tr(
                "This roll is being measured. You can export it when the measuring is finished."))
            return
        if module is self.develop:
            self.develop.end_crop(True)
            self.develop.flush_save()  # le ultime modifiche ai cursori entrano nell'export
            current = self.develop.name
        else:
            current = self.library.current_name()
        measures = self.catalog.thumbnails.measures(roll_id)
        try:
            spec = self.catalog.roll_spec(roll_id)
        except (CatalogError, RollSpecError) as error:
            QMessageBox.warning(self, title, self.tr("The roll cannot be exported ({0}).").format(error.code))
            return
        roll_name = next((r.name for r in self.catalog.rolls() if r.id == roll_id), "")
        metadata = spec.metadata
        summary = " · ".join(str(v) for v in (metadata.camera, metadata.lens, metadata.film,
                                              f"ISO {metadata.iso}" if metadata.iso else None, metadata.place) if v)
        film_text = metadata.film or builtin_profiles()[spec.film_profile].name
        store = self.catalog.thumbnails
        dialog = ExportDialog(self, self.settings, roll_name, self.catalog.frames(roll_id), current,
                              module.selected_names(), summary, film_text,
                              lambda name: store.image_path(roll_id, name))
        if dialog.exec() != QDialog.Accepted:
            return
        self.start_export(roll_id, spec, measures, dialog.names(), dialog.options(), dialog.folder, dialog.stems())

    def start_export(self, roll_id: int, spec, measures, names: list[str], options, folder: Path,
                     stems: dict[str, str] | None = None) -> None:
        """L'export vero (separato dalla finestra per i test). `stems`: i nomi dei file dal modello
        della finestra (None = il nome della scansione). Impostazioni illeggibili: quel fotogramma va
        nel riepilogo come errore, gli altri si esportano."""
        from camera_oscura.core.export.frame_export import free_stem, target_paths
        from camera_oscura.core.settings_io import SettingsError
        from camera_oscura.ui.dialogs.export import ExportProgress
        from camera_oscura.ui.export_job import CANCEL_NOW, ExportItem, ExportJob, ExportOutcome

        frames = {f.name: f for f in spec.frames}
        items, problems = [], []
        for name in names:
            try:
                items.append(ExportItem(frames[name], self.catalog.frame_settings(roll_id, name),
                                        (stems or {}).get(name, name)))
            except SettingsError as error:
                problems.append(ExportOutcome(name, "settings_unreadable", detail=error.code))
        existing = [i for i in items if any(p.exists() for p in target_paths(folder, i.stem, options))]
        if existing:
            choice = self.ask_existing(len(existing))
            if choice is None:
                return
            if choice != "replace":
                twins = {i.frame.name for i in existing}
                items = [i if i.frame.name not in twins else ExportItem(
                    i.frame, i.settings, free_stem(folder, i.stem, options) if choice == "keep_both" else None)
                    for i in items]
        self.export_job = ExportJob(spec, measures, items, options, folder,
                                    options.write_metadata, self)
        # Il riepilogo NON è un secondo destinatario del segnale `done`: chiusa la finestra di
        # avanzamento, quel secondo evento poteva arrivare dopo, dentro un'altra esportazione
        # (crash nei test). Si aspetta il thread e si legge il suo risultato.
        progress = ExportProgress(self, self.export_job)
        self.export_progress = progress
        self.export_job.start()
        progress.exec()
        self.export_progress = None
        self.export_job.wait()
        # Annulla scelto quando l'export era già finito (fra l'ultimo controllo e la fine): la
        # scelta non ha fermato nulla e il riepilogo lo dice
        late = self.export_job.mode == CANCEL_NOW and self.export_job.result.cancelled is None
        self._export_done(self.export_job.result, problems, folder, late)

    def ask_existing(self, count: int) -> str | None:
        """Alcuni file ci sono già: "keep_both" (nome con (2)), "replace", "skip" o None (annulla).
        Di partenza "Keep both": nessun file si perde."""
        box = QMessageBox(QMessageBox.Question, self.tr("Export"), (self.tr(
            "1 frame already has files with the same name in this folder.") if count == 1 else self.tr(
            "{0} frames already have files with the same name in this folder.")).format(count), parent=self)
        keep = box.addButton(self.tr("Keep both"), QMessageBox.AcceptRole)
        replace = box.addButton(self.tr("Replace"), QMessageBox.DestructiveRole)
        skip = box.addButton(self.tr("Skip them"), QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(keep)
        box.setInformativeText(self.tr("“Keep both” adds a number to the new files, e.g. “IMG_0002 (2)”."))
        box.exec()
        return {keep: "keep_both", replace: "replace", skip: "skip"}.get(box.clickedButton())

    def _export_done(self, result, problems, folder: Path, late: bool = False) -> None:
        from camera_oscura.ui.export_job import (
            CANCEL_NOW, STATUS_DELETED, STATUS_DONE, STATUS_NOT_EXPORTED, STATUS_SKIPPED,
        )

        job, self.export_job = self.export_job, None
        if job is not None:
            job.wait()
        outcomes = problems + result.outcomes
        self.last_export = outcomes
        done = [o for o in outcomes if o.status == STATUS_DONE]
        skipped = [o for o in outcomes if o.status == STATUS_SKIPPED]
        waiting = [o for o in outcomes if o.status in (STATUS_NOT_EXPORTED, STATUS_DELETED)]
        failed = [o for o in outcomes if o.status not in (STATUS_DONE, STATUS_SKIPPED, STATUS_NOT_EXPORTED,
                                                          STATUS_DELETED)]
        lines = [(self.tr("1 frame exported to {1}") if len(done) == 1 else self.tr(
            "{0} frames exported to {1}")).format(len(done), folder)]
        if result.cancelled == CANCEL_NOW:
            lines.append(self.tr("Export stopped: {0}, {1}.").format(
                self.tr("1 new file deleted") if len(result.deleted) == 1 else self.tr("{0} new files deleted").format(
                    len(result.deleted)),
                self.tr("1 frame not exported") if len(waiting) == 1 else self.tr("{0} frames not exported").format(
                    len(waiting))))
        elif result.cancelled:
            lines.append(self.tr("Export stopped: 1 frame not exported.") if len(waiting) == 1 else self.tr(
                "Export stopped: {0} frames not exported.").format(len(waiting)))
        elif waiting:
            lines.append(self.tr("1 frame not exported.") if len(waiting) == 1 else self.tr(
                "{0} frames not exported.").format(len(waiting)))
        if late:
            lines.append(self.tr("The export had already finished when you chose to stop: nothing was deleted."))
        if result.replaced:
            lines.append(self.tr("Replaced (the old files are gone): {0}").format(
                ", ".join(p.name for p in result.replaced)))
        if skipped:
            lines.append(self.tr("Skipped (files already there): {0}").format(", ".join(o.name for o in skipped)))
        for o in failed:
            lines.append(f"{o.name}: {self.export_error_text(o.status)}")
        self.show_export_summary("\n".join(lines), bool(failed))
        if done and not failed and not result.cancelled and pref_bool(self.settings, "export/show_folder", True):
            self.show_folder(folder)

    def show_folder(self, folder: Path) -> bool:
        """"Show the folder at the end": la cartella in Esplora file. Cartella sparita: nulla
        (nessun errore). shortcut: niente Esplora file con la piattaforma offscreen dei test."""
        if not Path(folder).is_dir() or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return False
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def export_error_text(self, code: str) -> str:
        return {
            "scan_missing": self.tr("the scan is missing (moved or deleted)"),
            "scan_unreadable": self.tr("the scan cannot be read"),
            "disk_full": self.tr("the disk is full"),
            "folder_not_writable": self.tr("Camera Oscura cannot write in the folder"),
            "settings_unreadable": self.tr("its settings cannot be read (open it in Develop)"),
            "measures_outdated": self.tr("the roll must be measured again (Develop › Re-measure)"),
            "frame_bad_aspect": self.tr("the photo is too long and narrow for the film border (export it without one)"),
            "frame_photo_too_small": self.tr("the photo is too small for the film border"),
        }.get(code, self.tr("it could not be exported"))  # mai un codice interno

    def show_export_summary(self, text: str, problems: bool) -> None:
        (QMessageBox.warning if problems else QMessageBox.information)(self, self.tr("Export"), text)

    def _restore_session(self) -> None:
        """Riapertura dove si era chiuso: stessa pagina,
        stesso rullino, stesso fotogramma. Rullino tolto nel frattempo: il più recente (come
        prima); fotogramma che non c'è più: il primo del rullino."""
        if self.catalog is None or not self._reopen():
            return  # Impostazioni › Generale: "Reopen the last roll and frame" spenta
        roll_id = self._session_roll()
        name = self.settings.value(SESSION_FRAME_KEY)
        if roll_id is not None:
            if self.library.roll_id != roll_id:  # di solito già mostrato dalla costruzione
                self.library.reload_rolls(roll_id)
            self.library.select_frame(roll_id, name if isinstance(name, str) else None)
        if _int(self.settings.value(SESSION_PAGE_KEY)) == DEVELOP and self.library.roll_id is not None:
            self.open_in_develop(self.library.roll_id, self.library.current_name())

    def _reopen(self) -> bool:
        from camera_oscura.ui.dialogs.settings import REOPEN_KEY
        return pref_bool(self.settings, REOPEN_KEY, True)

    def _session_roll(self) -> int | None:
        """Il rullino della sessione da riaprire, se c'è ancora e la riapertura è accesa."""
        if self.catalog is None or not self._reopen():
            return None
        roll_id = _int(self.settings.value(SESSION_ROLL_KEY))
        return roll_id if roll_id in {r.id for r in self.catalog.rolls()} else None

    def show_saved(self) -> None:
        """Mostra la finestra come era alla chiusura: al primo
        avvio ingrandita (non a schermo intero: la barra di Windows resta); poi ingrandita se lo
        era, altrimenti con l'ultima misura e posizione. Misura illeggibile o finestra fuori da
        tutti gli schermi (monitor staccato): misura di partenza al centro dello schermo principale."""
        geometry = self.settings.value(WINDOW_GEOMETRY_KEY)
        maximized = self.settings.value(WINDOW_MAXIMIZED_KEY)
        if geometry is None and maximized is None:  # primo avvio in assoluto
            self.showMaximized()
            return
        restored = isinstance(geometry, (QByteArray, bytes)) and self.restoreGeometry(QByteArray(geometry))
        centre = not restored or not self._title_on_screen()
        if centre:
            self._centre_on_primary()
        if pref_bool(self.settings, WINDOW_MAXIMIZED_KEY, False):
            self.showMaximized()
        else:
            self.show()
            if centre:  # solo ora (foglio di stile applicato) il minimo della barra è quello vero:
                self.library._fit_filters()  # senza, la finestra cresceva verso destra dopo la comparsa
                self.fit_screen()
                self._centre_on_primary()

    def fit_screen(self, screen=None) -> None:
        """Schermo stretto (es. 1366 px al 125%): se la finestra con tutti i pannelli
        aperti non ci sta, nella Libreria i pulsanti P / X / U diventano compatti e in ogni pagina
        resta aperto un pannello laterale alla volta (`SideSplitter.fit`). Rifatto quando la
        finestra passa su un altro schermo."""
        screen = screen or self.screen() or QApplication.primaryScreen()
        room = screen.availableGeometry().width()
        self.library.set_compact(False)
        self.library.set_compact(self.library.splitter.need(False, True) > room)  # anche da solo non ci sta
        for page in (self.library, self.develop):
            page.splitter.fit(room)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.size().width() > event.oldSize().width() > 0:  # cresciuta: forse per il minimo
            self._schedule_on_screen()

    def _schedule_on_screen(self) -> None:
        QTimer.singleShot(0, self, lambda: None if self._closed else self._back_on_screen())

    def _back_on_screen(self) -> None:
        """Schermo stretto: se la finestra esce dallo schermo in
        larghezza (una pagina ha chiesto più spazio, es. un pannello aperto, o era già fuori dopo
        un aggancio), si chiude un pannello laterale dove non ci stanno tutti e due e la finestra
        torna dentro lo schermo, anche dopo che il pannello si richiude. Qt allarga la finestra
        quando il minimo cresce ma non la restringe più quando cala."""
        if self.isFullScreen() or self._full_preview is not None or not self.isVisible():
            return
        screen = self.screen() or QApplication.primaryScreen()
        room, desk = screen.availableGeometry(), screen.availableVirtualGeometry()
        # l'area della finestra, non la cornice: i bordi invisibili di Windows escono dallo
        # schermo anche da agganciata o ingrandita. A cavallo di due monitor si vede: resta lì.
        area = self.geometry()
        if area.left() >= desk.left() and area.right() <= desk.right():
            return
        self.fit_screen()
        self.layout().activate()  # il minimo della finestra scende subito (pannello chiuso)
        if self.isMaximized():  # di nuovo ingrandita: si riadatta allo schermo
            if self.minimumSizeHint().width() <= room.width():  # mai in ciclo se non ci sta comunque
                self.showNormal()
                self.showMaximized()
            return
        width = max(self.minimumSizeHint().width(), min(self.width(), room.width()))
        self.resize(width, self.height())
        x = max(room.left(), min(area.left(), room.right() + 1 - width))
        self.move(self.frameGeometry().left() + x - area.left(), self.frameGeometry().top())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None and not getattr(self, "_screen_watched", False):
            self._screen_watched = True
            handle.screenChanged.connect(lambda screen: self.fit_screen(screen))
            # i minimi veri (filtri, pannelli) si conoscono solo con il foglio di stile applicato
            QTimer.singleShot(0, self, lambda: None if self._closed else self.fit_screen())
            # miniature rimaste da rifare in tutti i rullini (anche senza aprire lo Sviluppo)
            self.develop.others_timer.start()

    def _title_on_screen(self) -> bool:
        """La barra del titolo si vede almeno in parte (si può prendere col mouse) su uno schermo."""
        frame = self.frameGeometry()
        title = QRect(frame.left(), frame.top(), frame.width(), 32)
        for screen in QApplication.screens():
            visible = title.intersected(screen.availableGeometry())
            if visible.width() >= 120 and visible.height() >= 16:
                return True
        return False

    def _centre_on_primary(self) -> None:
        screen = QApplication.primaryScreen().availableGeometry()
        # anche il minimo delle pagine: prima della comparsa minimumSize() non lo sa ancora
        size = QSize(min(1440, screen.width()), min(900, screen.height())).expandedTo(self.minimumSize())
        size = size.expandedTo(self.minimumSizeHint())
        self.setGeometry(QStyle.alignedRect(Qt.LeftToRight, Qt.AlignCenter, size, screen))

    def _save_window(self) -> None:
        if self._full_preview is not None:  # chiusa durante F: si salva la finestra di prima di F
            _hidden, state, geometry, normal = self._full_preview
            restore_normal(self, normal)
            self.settings.setValue(WINDOW_GEOMETRY_KEY, geometry)
            self.settings.setValue(WINDOW_MAXIMIZED_KEY, bool(state & (Qt.WindowMaximized | Qt.WindowFullScreen)))
            return
        self.settings.setValue(WINDOW_GEOMETRY_KEY, self.saveGeometry())  # misura in finestra anche se ingrandita
        self.settings.setValue(WINDOW_MAXIMIZED_KEY, self.isMaximized() or self.isFullScreen())

    def _save_session(self) -> None:
        self._save_window()
        roll_id, name =(self.develop.current() if self.pages.currentIndex() == DEVELOP
                         else (self.library.roll_id, self.library.current_name()))
        self.settings.setValue(SESSION_PAGE_KEY, self.pages.currentIndex())
        if roll_id is not None:
            self.settings.setValue(SESSION_ROLL_KEY, roll_id)
            self.settings.setValue(SESSION_FRAME_KEY, name or "")

    def closeEvent(self, event) -> None:
        self._closed = True
        self._save_session()
        self.library.cancel_job(wait=True)  # mai un thread vivo a finestra chiusa
        if self.export_job is not None:
            self.export_job.cancel()
            self.export_job.wait()
        self.develop.stop()
        if self.catalog is not None:
            self.catalog.close()
        super().closeEvent(event)

    def open_settings(self, page: str | None = None) -> None:
        """Le Impostazioni; `page` = una delle sette pagine (es. "shortcuts" da Aiuto › Scorciatoie)."""
        from camera_oscura.ui.dialogs.settings import SettingsDialog

        dialog = SettingsDialog(self)
        if page:
            dialog.open_page(page)
        dialog.exec()
        if self.restart_requested:  # chiusa normale (sessione salvata, catalogo chiuso), poi `app.main` riparte
            self.close()
            return
        from camera_oscura.ui.develop.roll_panel import date_formats
        self.develop.roll_panel.set_formats(*date_formats(self.settings))

    def set_view_bar(self, on: bool, animated: bool = True) -> None:
        """Il pannellino della vista dello Sviluppo, mostrato o nascosto (T, View, Impostazioni,
        freccina e linguetta: una sola preferenza, ricordata), con il movimento verso la linguetta
        (`animated`; all'avvio no). Le scorciatoie funzionano anche nascosto."""
        from camera_oscura.ui.develop.page import VIEW_BAR_KEY
        on = bool(on)
        self.settings.setValue(VIEW_BAR_KEY, on)
        self.actions["view_bar"].setChecked(on)
        self.develop.preview.set_toolbar_visible(on, animated=animated)

    def toggle_panels(self) -> None:
        """Tab (o View): i pannelli laterali del modulo mostrato si chiudono tutti e due; se sono
        già chiusi si riaprono (come Lightroom). Stessa preferenza dei tasti sui pannelli."""
        page = self._module()
        panels = (page.left_panel, page.right_panel)
        show = not any(p.is_open for p in panels)
        for panel in panels:
            if panel.is_open != show:
                panel.set_open(show)

    def eventFilter(self, obj, event) -> bool:
        """Tab sull'anteprima dello Sviluppo o sul provino della Libreria = pannelli (Lightroom);
        Maiusc+Tab resta lo spostamento del focus all'indietro."""
        if (event.type() == QEvent.KeyPress and event.key() == Qt.Key_Tab
                and not event.modifiers() & ~Qt.KeypadModifier and obj in (self.develop.preview, self.library.sheet)):
            self.toggle_panels()
            return True
        return super().eventFilter(obj, event)

    def cycle_lights(self) -> None:
        """L come Lightroom: luci attenuate (intorno all'anteprima resta l'80% di nero), spente
        (nero pieno), accese. Solo nello Sviluppo; Esc le riaccende."""
        if self.pages.currentIndex() != DEVELOP and self.lights.level == 0:
            return
        self.lights.set_level((self.lights.level + 1) % 3)

    def toggle_full_preview(self) -> None:
        """F: solo l'anteprima a tutto schermo (senza testata, menu, pannelli, striscia e
        pannellino); di nuovo F o Esc tornano ESATTAMENTE come prima:
        ingrandita senza passare dalla finestra piccola (window_place),
        altrimenti con la misura e la posizione di prima."""
        develop = self.develop
        if self._full_preview is None:
            if self.pages.currentIndex() != DEVELOP:
                return
            hidden = [w for w in (self.menuBar(), self.topbar, develop.left_panel, develop.right_panel,
                                  develop.filmstrip, develop.devbar, develop.plate, *develop.splitter_handles())
                      if not w.isHidden()]
            was_full = self.isFullScreen()  # già a tutto schermo (Window › Full Screen): ci resta
            self._full_preview = (hidden, self.windowState(), self.saveGeometry(), normal_as_maximized(self))
            for widget in hidden:
                widget.hide()
            develop.preview.set_toolbar_visible(False, tab=False)
            if not was_full:
                self.showFullScreen()
        else:
            hidden, state, geometry, normal = self._full_preview
            self._full_preview = None
            for widget in hidden:
                widget.show()
            develop.preview.set_toolbar_visible(not develop.plate.isHidden())
            if state & Qt.WindowFullScreen:
                pass
            elif state & Qt.WindowMaximized:
                self.showMaximized()
                restore_normal(self, normal)  # la misura "normale" vera, per quando si rimpicciolisce
            else:
                self.showNormal()
                self.restoreGeometry(geometry)
        develop.preview.update()

    def keyPressEvent(self, event) -> None:
        """Esc esce dalle modalità, una alla volta: anteprima a tutto schermo, luci, poi quelle
        dello Sviluppo (il "prima", la tendina, lo zoom)."""
        if self.develop.cropping and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
            self.develop.end_crop(event.key() != Qt.Key_Escape)
            return
        if event.key() == Qt.Key_Escape:
            if self._full_preview is not None:
                self.toggle_full_preview()
                return
            if self.lights.level:
                self.lights.set_level(0)
                return
            if self.pages.currentIndex() == DEVELOP and self.develop.escape():
                return
        super().keyPressEvent(event)

    def toggle_full_screen(self, checked: bool) -> None:

        self.showFullScreen() if checked else self.showNormal()

    def about_text(self) -> str:
        from camera_oscura.ui.dialogs.settings import about_links
        text = self.tr("<b>Camera Oscura</b> {0}<br><br>From camera-scanned film negatives to finished "
                       "photos: a JPEG to share, or a DNG for Lightroom.<br><br>Fonts: Fraunces and "
                       "IBM Plex, SIL Open Font License 1.1.").format(app_version())
        links = [f'<a href="{url}">{QCoreApplication.translate("SettingsDialog", label)}</a>'
                 for key, label, url in about_links() if url]
        return text + ("<br><br>" + " · ".join(links) if links else "")

    def about_box(self) -> QMessageBox:
        """Aiuto › Informazioni (da mostrare con exec). I link aprono il browser di sistema, con
        un messaggio se non si apre."""
        from camera_oscura.ui.dialogs.settings import open_link
        box = QMessageBox(QMessageBox.NoIcon, self.tr("About Camera Oscura"), self.about_text(),
                          QMessageBox.Ok, self)
        box.setTextFormat(Qt.RichText)
        label = box.findChild(QLabel, "qt_msgbox_label")
        if label is not None:
            label.setOpenExternalLinks(False)
            label.linkActivated.connect(lambda url: open_link(box, url))
        return box

    def show_about(self) -> None:
        self.about_box().exec()
