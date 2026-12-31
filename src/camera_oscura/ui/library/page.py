"""Il modulo Libreria: rullini, provino a contatto, scelta P / scarta X.

A sinistra l'importazione, i rullini e il riepilogo; al centro filtri, avanzamento della
misura e il provino; a destra il fotogramma selezionato. Nessuna logica di conversione qui:
le miniature e le loro informazioni le fa catalog/thumbnails.py (in background, import_job.py),
le scelte P/X le salva il catalogo.
"""

from __future__ import annotations

import html
import json
import math
import os
import re
import sqlite3
import sys
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QAbstractAnimation, QCoreApplication, QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, QSettings, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QDialog, QFileDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem,
    QMenu, QMessageBox, QProgressBar, QPushButton, QSizePolicy, QSlider, QStackedWidget,
    QStyle, QStyledItemDelegate, QToolButton, QToolTip, QVBoxLayout, QWidget,
)

from camera_oscura.catalog.catalog import PICK, REJECT, UNFLAGGED, Catalog, CatalogError, CatalogFrame
from camera_oscura.catalog.relink import FRAME, RollFile, search
from camera_oscura.catalog.thumbnails import WARN_CROP_NEEDS_REMEASURE, FrameInfo, frame_warnings
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core import adjustments
from camera_oscura.core.geometry import ManualCrop
from camera_oscura.core.mixed_rolls import TwoFilms
from camera_oscura.core.render import Settings
from camera_oscura.core.roll_batch import ERR_SCAN_MISSING, RollSpecError
from camera_oscura.core.settings_io import SettingsError, settings_from_dict, settings_to_dict
from camera_oscura.ui.library.contact_sheet import (
    MAX_ZOOM, MIN_ZOOM, ROLE_EDITED, ROLE_LABEL, ROLE_NAME, ROLE_PICK, ROLE_WARN, ZOOM_STEP, ContactSheet,
)
from camera_oscura.ui import motion
from camera_oscura.ui.dialogs.find_scans import ANOTHER, LINK, FindScansDialog, breakable
from camera_oscura.ui.dialogs.settings import card_title
from camera_oscura.ui.dialogs.split_roll import SplitRollDialog
from camera_oscura.ui.keys import native_keys
from camera_oscura.ui.library.import_job import ImportJob
from camera_oscura.ui.prefs import pref_bool
from camera_oscura.ui.reveal import reveal
from camera_oscura.ui.themes.theme import FONT_MONO, FONT_TITLE, svg_icon
from camera_oscura.ui.widgets.side_panel import LEFT, RIGHT, SidePanel, SideSplitter
from camera_oscura.ui.widgets.name_field import ask_roll_name
from camera_oscura.ui.widgets.notes import warning_box
from camera_oscura.ui.widgets.elided import ElidedLabel, FitCombo, SideZone

FILTER_ALL, FILTER_PICKED, FILTER_REJECTED, FILTER_WARNINGS, FILTER_EDITED = range(5)
# Pannelli laterali della Libreria: (partenza, minimo, massimo) in px e chiavi delle
# preferenze. Per non tagliare
# mai i filtri partono al minimo, cioè quanto chiede il loro contenuto (circa
# 220 e 300 px in inglese, 232 e 337 in italiano). Le larghezze già salvate restano.
ARCHIVE_WIDTHS, DETAIL_WIDTHS = (220, 220, 380), (260, 260, 440)
COUNT_DIGITS = 3  # cifre riservate ai conteggi dei filtri (fino a 999 fotogrammi la barra non si muove)
ARCHIVE_KEY, DETAIL_KEY = "library/panels/left", "library/panels/right"
HIDE_REJECTED_KEY = "library/hide_rejected"


def load_pixmap(path) -> QPixmap | None:
    """Una miniatura dal disco SENZA la cache delle immagini di Qt: `QPixmap(percorso)` la
    riconosce da data (al secondo) e dimensione, e una miniatura riscritta nello stesso
    secondo con la stessa dimensione restava quella vecchia)."""
    image = QImage(str(path)) if path.is_file() else QImage()
    return None if image.isNull() else QPixmap.fromImage(image)


# Forma dei codici interni del motore (es. "not_uniform", "roll_excluded:scan_underexposed").
INTERNAL_CODE = re.compile(r"[a-z0-9_:]+")


def warning_text(code: str) -> str:
    """Il testo di un avviso o di un errore del motore, breve e in parole semplici.

    Un codice interno senza testo (minuscole, cifre, "_" e ":") non si mostra mai: al suo posto
    un testo generico. Un messaggio libero (es. "TypeError: ...") resta com'è: è il dettaglio."""
    texts = {
        "frame_not_found": QCoreApplication.translate(
            "warnings", "No frame found: the whole scan is used. You can crop it by hand in Develop with "
                        "Crop (R)."),
        "frame_cut": QCoreApplication.translate(
            "warnings", "The crop seems to remove more than usual: check it."),
        "frame_edge_uncertain": QCoreApplication.translate(
            "warnings", "One edge of the frame is not clearly visible: check the crop."),
        "frame_edges_not_visible": QCoreApplication.translate(
            "warnings", "The film fills the whole picture: the frame edges are not visible."),
        "frame_fixed_margin": QCoreApplication.translate(
            "warnings", "Without visible edges, a small fixed margin is trimmed from each side."),
        "frame_crop_rejected": QCoreApplication.translate(
            "warnings", "Auto crop not applied: the frame found did not look right, so the whole scan is "
                        "used. You can crop it by hand in Develop with Crop (R)."),
        WARN_CROP_NEEDS_REMEASURE: QCoreApplication.translate(
            "warnings", "The colours still follow the last measurement: to use your own crop, measure the "
                        "roll again."),
        "frame_second_attempt": QCoreApplication.translate(
            "warnings", "Auto crop uncertain: check that it is right."),
        "auto_uncertain": QCoreApplication.translate(
            "warnings", "The film base colour on this frame is estimated and may not be precise."),
        "auto_not_found": QCoreApplication.translate(
            "warnings", "No film base found on this frame: its colour could not be measured."),
        "not_uniform": QCoreApplication.translate(
            "warnings", "The film base is not even where its colour was measured."),
        "too_dark": QCoreApplication.translate(
            "warnings", "The film base looks very dark: was the scan underexposed?"),
        "clipped": QCoreApplication.translate(
            "warnings", "Part of the film base is overexposed: its colour may not be precise."),
        "too_small": QCoreApplication.translate(
            "warnings", "Too little film base to measure its colour well."),
        "base_file_not_blank": QCoreApplication.translate(
            "warnings", "The film base file looks like a real photo: check the file chosen at import."),
        "roll_excluded:scan_underexposed": QCoreApplication.translate(
            "warnings", "Not used for the Roll levels: this scan is too dark."),
        "roll_excluded:brighter_than_base": QCoreApplication.translate(
            "warnings", "Not used for the Roll levels: it is lighter than the film base, maybe it is not "
                        "a frame."),
        "roll_white_single_frame": QCoreApplication.translate(
            "warnings", "The Roll levels come from one frame only."),
        "roll_no_frames": QCoreApplication.translate(
            "warnings", "No frame is suitable for the Roll levels: each frame uses its own levels."),
        "roll_bad_axis": QCoreApplication.translate(
            "warnings", "The Roll levels did not look reliable: each frame uses its own levels."),
        "session_own_levels": QCoreApplication.translate(
            "warnings", "The film base measured for this session looks wrong: each of its frames uses its "
                        "own levels."),
        "no_session_base": QCoreApplication.translate(
            "warnings", "No film base for this session: this frame cannot be converted."),
        "scan_missing": QCoreApplication.translate(
            "warnings", "The scan file is missing: it may have been moved or deleted."),
        "scan_unreadable": QCoreApplication.translate(
            "warnings", "The scan file cannot be opened: it may be damaged or not a RAW file."),
        "flat_not_blank": QCoreApplication.translate(
            "warnings", "The flat field of this session looks like a photo, so it was not used. To fix "
                        "it, remove the roll and import it again with the right file."),
        "flat_too_dark": QCoreApplication.translate(
            "warnings", "The flat field of this session is very dark: the correction may add noise."),
        "flat_clipped": QCoreApplication.translate(
            "warnings", "The flat field of this session is too bright in places: the correction may be "
                        "off there."),
        "flat_small_lit_area": QCoreApplication.translate(
            "warnings", "Less than half of the flat field is lit: check that it is the right file."),
    }
    if code in texts:
        return texts[code]
    if INTERNAL_CODE.fullmatch(code):
        return QCoreApplication.translate("warnings", "An unexpected problem occurred.")
    return code


# Avvisi sul colore della base: codici e dati restano separati; a schermo, se ce n'è
# più di uno, diventano UNA riga sola (lo stesso problema non compare due volte con testi diversi)
BASE_COLOUR_CODES = ("auto_uncertain", "not_uniform", "too_dark", "clipped", "too_small")


def _base_reason(code: str) -> str:
    return {
        "auto_uncertain": QCoreApplication.translate("warnings", "estimated"),
        "not_uniform": QCoreApplication.translate("warnings", "uneven base"),
        "too_dark": QCoreApplication.translate("warnings", "very dark scan"),
        "clipped": QCoreApplication.translate("warnings", "base overexposed in places"),
        "too_small": QCoreApplication.translate("warnings", "little base visible"),
    }[code]


def warning_texts(codes) -> list[str]:
    """I testi degli avvisi da mostrare, senza doppioni, nell'ordine dei codici: un solo avviso
    sul colore della base resta col suo testo; due o più diventano un solo avviso con i motivi
    separati da virgole. Usata dai tre punti che mostrano gli avvisi (Sviluppo, scheda del
    fotogramma, riepilogo), che li mettono in elenco con `bulleted`."""
    codes = list(dict.fromkeys(codes))
    base = [c for c in codes if c in BASE_COLOUR_CODES]
    texts = []
    for code in codes:
        if code in BASE_COLOUR_CODES and len(base) > 1:
            if code == base[0]:
                texts.append(
                    QCoreApplication.translate("warnings", "The Film base colour on this frame may not be precise:")
                    + " " + ", ".join(_base_reason(c) for c in base) + ".")
            continue
        texts.append(warning_text(code))
    return list(dict.fromkeys(texts))


def bulleted(texts: list[str]) -> str:
    """Gli avvisi da mostrare: uno solo resta com'è (testo semplice), due o più in elenco puntato
    (HTML: tabella, perché l'elenco di Qt rientra troppo per questi riquadri stretti)."""
    if len(texts) < 2:
        return "".join(texts)
    rows = "".join("<tr><td style='padding-right:7px; padding-bottom:6px'>•</td><td style='padding-bottom:6px'>"
                   + html.escape(text).replace("\n", "<br>") + "</td></tr>" for text in texts)
    return f"<table cellspacing='0' cellpadding='0'>{rows}</table>"


def changed_groups(settings: Settings, default: Settings) -> list[str]:
    """I gruppi di regolazioni diversi dalla partenza, in inglese (testo da tradurre), nell'ordine
    dei pannelli dello Sviluppo: "Conversion", "Geometry", "Channel balance", "Basic", "Effects"."""
    a, b = settings_to_dict(settings), settings_to_dict(default)
    groups = []
    conversion = ("film_profile", "rendering_profile", "use_flat_field", "use_roll_levels", "frame_only")
    if any(a.get(k) != b.get(k) for k in conversion):
        groups.append("Conversion")
    if a["geometry"] != b["geometry"]:
        groups.append("Geometry")
    for panel, title in adjustments.PANEL_LABELS.items():
        ids = [p.id for m in adjustments.modules(panel) for p in m.parameters]
        if any(a["adjustments"].get(i) != b["adjustments"].get(i) for i in ids):
            groups.append(title)
    return groups


def roll_edits(catalog: Catalog, roll_id: int) -> dict[str, list[str]]:
    """Per ogni fotogramma modificato, cosa è cambiato rispetto alla partenza ("Basic",
    "Channel balance"...); i fotogrammi senza modifiche (anche dopo un "Reset") non ci sono.
    Una sola lettura del catalogo per tutto il rullino. Impostazioni salvate illeggibili:
    nessun segno (lo Sviluppo lo spiega). La rotazione sta nel file del rullino e non conta."""
    profiles = builtin_profiles()
    profile = profiles.get(catalog.roll_data(roll_id)["film_profile"]) or next(iter(profiles.values()))
    start = Settings(profile)
    edits = {}
    for name, text in catalog.saved_settings(roll_id).items():
        try:
            data = json.loads(text)
            data.setdefault("geometry", {})["rotation"] = 0
            settings = settings_from_dict(data)
        except (ValueError, TypeError, AttributeError, SettingsError):
            continue
        groups = changed_groups(settings, start)
        if groups:
            edits[name] = groups
    return edits


JOB_PLATE_MS = 160  # entrata e uscita del riquadro della misura
SIZE_SLIDER_WIDTHS = (48, 84)  # cursore Dimensione: minimo con poco posto, normale
SIZE_LABEL_GAP = 6  # tra "Size" e il suo cursore
JOB_PLATE_READY_MS = 2000  # "Roll ready." resta nel riquadro, poi esce
JOB_PLATE_SLIDE = 8  # px di scorrimento verso l'alto entrando
JOB_PLATE_MARGIN = 16  # dal bordo basso del provino


class _SizeSlider(QSlider):
    """Chiede la sua larghezza normale: si accorcia solo quando manca posto."""

    def sizeHint(self) -> QSize:
        return QSize(SIZE_SLIDER_WIDTHS[1], super().sizeHint().height())


class JobPlate(QFrame):
    """Il riquadro della misura in corso: scritta, barra e Annulla
    fluttuano in basso al centro del provino, nello stile del pannellino della vista dello
    Sviluppo (`#plate`). Compare solo durante una misura o una rimisura, con una breve
    dissolvenza e scorrimento; non prende il focus. "Roll ready." resta nel riquadro 2 s, poi esce;
    errori e pausa restano nella barra in alto. Le animazioni sono figlie del riquadro: muoiono con lui."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("plate")
        self.setFocusPolicy(Qt.NoFocus)
        row = QHBoxLayout(self)
        row.setSpacing(12)
        self.label = QLabel()
        self.label.setObjectName("muted")
        self.bar = QProgressBar()
        self.bar.setObjectName("jobProgress")
        self.bar.setTextVisible(False)
        self.bar.setFixedSize(140, 6)
        self.cancel = QPushButton(QCoreApplication.translate("LibraryPage", "Cancel"))
        for widget in (self.label, self.bar, self.cancel):
            row.addWidget(widget, 0, Qt.AlignVCenter)
        self.effect = QGraphicsOpacityEffect(self)
        self.effect.setOpacity(1.0)
        self.setGraphicsEffect(self.effect)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(JOB_PLATE_MS)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.valueChanged.connect(self._step)
        self.animation.finished.connect(self._finished)
        self.showing = False
        self.lift = 0.0  # px sotto la posizione finale (durante l'entrata e l'uscita)
        self.ready_timer = QTimer(self, singleShot=True, interval=JOB_PLATE_READY_MS)
        self.ready_timer.timeout.connect(lambda: self.appear(False))
        parent.installEventFilter(self)
        self.hide()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.parentWidget() and event.type() == QEvent.Resize:
            self.place(self.lift)
        return False

    def place(self, lift: float = 0.0) -> None:
        self.adjustSize()
        parent = self.parentWidget()
        self.move((parent.width() - self.width()) // 2,
                  parent.height() - self.height() - JOB_PLATE_MARGIN + round(lift))
        self.raise_()

    def set_progress(self, text: str, done: int, total: int) -> None:
        self.ready_timer.stop()
        self.layout().setContentsMargins(14, 6, 8, 6)
        self.bar.show()
        self.cancel.show()
        self.label.setText(text)
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        if self.isVisible():
            self.place(self.lift)  # la scritta cambia larghezza: resta al centro

    def finish(self, text: str) -> None:
        """Misura riuscita: la scritta al posto di barra e Annulla, poi il riquadro esce da solo."""
        self.bar.hide()
        self.cancel.hide()
        self.layout().setContentsMargins(14, 6, 14, 6)  # senza Annulla: scritta al centro
        self.label.setText(text)
        if self.isVisible():
            self.place(self.lift)
        self.appear(True)
        self.ready_timer.start()

    def appear(self, on: bool) -> None:
        """Entra (on) o esce; un cambio a metà riparte dal punto raggiunto. Finché è a schermo
        il provino tiene in fondo uno spazio vuoto alto quanto lui."""
        if not on:
            self.ready_timer.stop()
        if on == self.showing:
            return
        self.showing = on
        if on:
            self.adjustSize()
            self._make_room(self.height() + 2 * JOB_PLATE_MARGIN)
        start = self.animation.currentValue() if self.animation.state() == QAbstractAnimation.Running else None
        self.animation.stop()
        if not motion.allowed():
            self._step(1.0 if on else 0.0)
            self._finished()
            return
        if on and not self.isVisible():
            start = 0.0
            self.show()
        self.animation.setStartValue(float(start if start is not None else (0.0 if on else 1.0)))
        self.animation.setEndValue(1.0 if on else 0.0)
        self.animation.start()

    def _step(self, value) -> None:
        value = float(value)
        self.effect.setOpacity(value)
        self.lift = (1.0 - value) * JOB_PLATE_SLIDE
        self.place(self.lift)

    def _finished(self) -> None:
        if self.showing:
            self.show()
            self._step(1.0)
        else:
            self.hide()
            self._make_room(0)

    def _make_room(self, height: int) -> None:
        self.parentWidget().set_bottom_room(height)


def widget_shortcut(key, widget: QWidget, slot) -> QShortcut:
    """Una scorciatoia valida solo con il focus su `widget`. Il contesto si imposta a parte: in
    PySide6 `context=` nel costruttore viene ignorato e la scorciatoia varrebbe per tutta la
    finestra (Canc sul provino toglierebbe il rullino)."""
    shortcut = QShortcut(key, widget)
    shortcut.setContext(Qt.WidgetShortcut)
    shortcut.activated.connect(slot)
    return shortcut


def remove_shortcut(widget: QWidget, slot) -> None:
    """Il tasto che toglie: Canc; sul Mac, dove Canc è fn+⌫, anche ⌫ da solo. Con il cursore in un
    campo di testo non scatta: vale solo con il focus su `widget`."""
    shortcut = widget_shortcut(QKeySequence.Delete, widget, slot)
    if sys.platform == "darwin":
        shortcut.setKeys([*shortcut.keys(), QKeySequence(Qt.Key_Backspace)])


def remove_frames_text(count: int) -> str:
    """La voce che toglie i fotogrammi dice sempre cosa toglie."""
    if count == 1:
        return QCoreApplication.translate("FrameMenu", "Remove Frame from Catalog…")
    return QCoreApplication.translate("FrameMenu", "Remove {0} Frames from Catalog…").format(count)


def common_folder(paths: list[Path]) -> Path:
    """La cartella che contiene tutti questi file (su dischi diversi: quella del primo)."""
    folders = [p.parent for p in paths]
    try:
        return Path(os.path.commonpath(folders))
    except ValueError:  # dischi diversi
        return folders[0]


def show_in_folder(parent: QWidget, path: Path) -> bool:
    """"Show in Folder" su una scansione o una cartella; se non c'è più lo dice."""
    if reveal(path):
        return True
    QMessageBox.information(parent, QCoreApplication.translate("FrameMenu", "Show in Folder"),
                            QCoreApplication.translate("FrameMenu", "It is no longer where it was:\n{0}").format(path))
    return False


def build_frame_menu(parent: QWidget, set_pick, open_in_develop, remove=None, count: int = 1,
                     can_remove: bool = True, *, turn, show, can_turn: bool = True) -> QMenu:
    """Il menu del tasto destro su un fotogramma o su una selezione, uguale in tutta l'app
    (provino della Libreria, striscia dello Sviluppo): P, X, U, Ruota e Rifletti (`turn`: quarti
    di giro, rifletti), Apri in Sviluppo, Mostra nella cartella (`show`) e Togli (spenti durante
    la misura del rullino)."""
    menu = QMenu(parent)
    menu.addAction(QCoreApplication.translate("FrameMenu", "Pick"), lambda: set_pick(PICK)).setShortcut(QKeySequence("P"))
    menu.addAction(QCoreApplication.translate("FrameMenu", "Reject"), lambda: set_pick(REJECT)).setShortcut(QKeySequence("X"))
    menu.addAction(QCoreApplication.translate("FrameMenu", "Unflag"), lambda: set_pick(UNFLAGGED)).setShortcut(QKeySequence("U"))
    menu.addSeparator()
    left = menu.addAction(QCoreApplication.translate("FrameMenu", "Rotate Left"), lambda: turn(-1, False))
    right = menu.addAction(QCoreApplication.translate("FrameMenu", "Rotate Right"), lambda: turn(1, False))
    flip = menu.addAction(QCoreApplication.translate("FrameMenu", "Flip Horizontal"), lambda: turn(0, True))
    left.setShortcut(QKeySequence("Ctrl+["))
    right.setShortcut(QKeySequence("Ctrl+]"))
    for action in (left, right, flip):
        action.setEnabled(can_turn)
    menu.addSeparator()
    menu.addAction(QCoreApplication.translate("FrameMenu", "Open in Develop"), open_in_develop).setShortcut(QKeySequence("D"))
    menu.addAction(QCoreApplication.translate("FrameMenu", "Show in Folder"), lambda: show())
    if remove is not None:
        menu.addSeparator()
        action = menu.addAction(remove_frames_text(count), lambda: remove())  # mai False da triggered
        action.setEnabled(can_remove)
    return menu


SHEET_PIXMAP_SIDE = 480  # nel provino basta questo: la miniatura salvata (1280 px) serve all'anteprima
# Miniature del provino e della striscia già ridotte, tenute in memoria: senza,
# ogni cambio di scheda o di rullino rileggeva e riduceva tutte le JPEG da 1280 px (circa 10 ms
# l'una, 0,35 s per 36). Si riusano solo se il file è lo stesso (dimensione, data al nanosecondo
# e identificativo del file): una miniatura riscritta, anche nello stesso secondo, si rilegge.
SHEET_PIXMAPS = 150  # circa 4 rullini da 36, circa 0,6 MB l'una
_sheet_pixmaps: OrderedDict = OrderedDict()
_detail_pixmaps: OrderedDict = OrderedDict()  # la grande del pannello del fotogramma (4 MB): una


def _cached_pixmap(path, side: int | None, cache: OrderedDict, limit: int) -> QPixmap | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    key, stamp = str(path), (stat.st_size, stat.st_mtime_ns, stat.st_ino)
    cached = cache.get(key)
    if cached is not None and cached[0] == stamp:
        cache.move_to_end(key)
        return cached[1]
    pixmap = load_pixmap(path)
    if pixmap is None:
        return None
    if side is not None and max(pixmap.width(), pixmap.height()) > side:  # ridotta una volta sola
        pixmap = pixmap.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    cache[key] = (stamp, pixmap)
    cache.move_to_end(key)
    while len(cache) > limit:
        cache.popitem(last=False)
    return pixmap


def sheet_pixmap(path) -> QPixmap | None:
    """La miniatura ridotta a SHEET_PIXMAP_SIDE per il provino e la striscia (None se manca)."""
    return _cached_pixmap(path, SHEET_PIXMAP_SIDE, _sheet_pixmaps, SHEET_PIXMAPS)


def detail_pixmap(path) -> QPixmap | None:
    """La miniatura intera (1280 px) del pannello del fotogramma: tornando nella Libreria si
    chiedeva tre volte di fila per lo stesso fotogramma."""
    return _cached_pixmap(path, None, _detail_pixmaps, 1)


class FrameImage(QWidget):
    """L'anteprima del fotogramma nel pannello di destra: larga quanto il pannello, in 3:2."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("frameImage")
        self.pixmap = QPixmap()
        self.edge = QColor("#7d7363")  # cornice, dal tema (set_colors della pagina)
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumWidth(120)

    def set_pixmap(self, pixmap: QPixmap | None) -> None:
        self.pixmap = pixmap or QPixmap()
        self.update()

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return round(width * 2 / 3)

    def sizeHint(self) -> QSize:
        return QSize(240, 160)

    def paintEvent(self, _event) -> None:
        """Nero con la cornice di 2 px del tema e 6 px di margine."""
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.black)
        p.setPen(QPen(self.edge, 2))
        p.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        if not self.pixmap.isNull():
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            area = self.rect().adjusted(8, 8, -8, -8)
            ratio = self.devicePixelRatioF()  # sugli schermi con scala: più pixel veri
            size = self.pixmap.size().scaled(area.size() * ratio, Qt.KeepAspectRatio) / ratio
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(area.center())
            p.drawPixmap(target, self.pixmap)


class KeyButton(QPushButton):
    """Pulsante con il tasto rapido in un riquadrino a destra ("Pick  P"). Il
    riquadrino prende il colore del testo del pulsante, anche quando diventa pieno arancione
    con il mouse sopra (testo a contrasto)."""

    def __init__(self, text: str, key: str, parent=None) -> None:
        super().__init__(text, parent)
        self.key = key
        self.colors: dict[str, str] = {}
        # Preferred (non Minimum come i QPushButton): può stringersi fino a minimumSizeHint
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(hint.width() + 30, hint.height())

    def minimumSizeHint(self) -> QSize:
        # i tre P / X / U stanno su una riga anche col pannello al minimo (260 px); compatti (schermo
        # stretto) senza il riquadrino del tasto, che resta nel suggerimento
        pad = 12 if self.property("compact") is True else 46
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + pad, super().minimumSizeHint().height())

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self.colors or self.property("compact") is True:
            return
        c = self.colors
        if not self.isEnabled():
            ink = c["text3"]
        elif self.objectName() == "accentButton":
            ink = c["accent_ink"]
        else:
            ink = c["hover_ink"] if self.underMouse() and not self.isDown() else c["text2"]
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        font = QFont(FONT_MONO)
        font.setPixelSize(10)
        font.setWeight(QFont.Medium)
        p.setFont(font)
        box = QRectF(self.width() - 28, (self.height() - 18) / 2, 18, 18)
        p.setPen(QPen(QColor(ink), 1.5))
        p.drawRoundedRect(box, 4, 4)
        p.drawText(box, Qt.AlignCenter, self.key)


def _repolish(widget: QWidget, name: str) -> None:
    """Cambia lo stile di un'etichetta (objectName nel foglio di stile del tema)."""
    widget.setObjectName(name)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _repolish_flag(widget: QWidget, name: str, on: bool) -> None:
    """Una proprietà sì / no letta dal foglio di stile (es. il lampeggio del "!" grigio)."""
    widget.setProperty(name, on)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


ROLE_ROLL_NAME, ROLE_ROLL_SUB, ROLE_ROLL_PICKS = Qt.UserRole + 1, Qt.UserRole + 2, Qt.UserRole + 3
ENVELOPE_HEIGHT = 88  # una busta del rullino con lo spazio sotto


def elide_words(metrics, text: str, width: int) -> str:
    """Il testo che sta in `width`, accorciato a PAROLE intere con "…" (mai a metà parola; una
    parola sola troppo lunga si accorcia come fa Qt). Il testo intero sta nel suggerimento."""
    if metrics.horizontalAdvance(text) <= width:
        return text
    words = text.split()
    while len(words) > 1:
        words.pop()
        candidate = " ".join(words).rstrip(" ·,") + " …"
        if metrics.horizontalAdvance(candidate) <= width:
            return candidate
    return metrics.elidedText(text, Qt.ElideRight, width)


class RollDelegate(QStyledItemDelegate):
    """Un rullino come la busta dello sviluppo: linguetta tratteggiata in
    alto, nome in Fraunces, pellicola e pose in maiuscoletto, una tacca per fotogramma (bianca =
    scelto, rossa = scartato). Il rullino mostrato ha il bordo arancione. Passando il mouse
    compare a destra il cestino che chiede di togliere il rullino dal catalogo."""

    removeRequested = Signal(int)  # id del rullino

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = {}

    def sizeHint(self, option, index) -> QSize:
        return QSize(200, ENVELOPE_HEIGHT)

    @staticmethod
    def card_rect(cell: QRect) -> QRect:
        return cell.adjusted(1, 1, -1, -10)

    @classmethod
    def trash_rect(cls, cell: QRect) -> QRect:
        rect = QRect(0, 0, 26, 26)
        card = cls.card_rect(cell)
        rect.moveCenter(QPoint(card.right() - 18, card.top() + 32))
        return rect

    def paint(self, p: QPainter, option, index) -> None:
        if not self.colors:
            super().paint(p, option, index)
            return
        c = self.colors
        card = QRectF(self.card_rect(option.rect)).adjusted(1, 1, -1, -1)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        edge = QColor(c["accent"] if selected else c["edge"])
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(edge, 2))
        p.setBrush(QColor(c["raised"]))
        p.drawRoundedRect(card, 6, 6)
        flap = QRectF(card.left(), card.top(), card.width(), 10)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["hover"]))
        p.drawRoundedRect(flap.adjusted(1, 1, -1, 0), 5, 5)
        p.setPen(QPen(edge, 1, Qt.DashLine))
        p.drawLine(QPointF(card.left() + 1, flap.bottom()), QPointF(card.right() - 1, flap.bottom()))
        if selected:  # il rullino aperto: una fascia arancione a sinistra (non solo il colore del bordo)
            p.fillRect(QRectF(card.left() + 1, flap.bottom() + 1, 4, card.bottom() - flap.bottom() - 2), edge)
        x, right = card.left() + 14, card.right() - (40 if hovered else 12)
        title = QFont(FONT_TITLE)
        title.setPixelSize(15)
        title.setWeight(QFont.DemiBold)
        p.setFont(title)
        p.setPen(QColor(c["text"]))
        name = elide_words(p.fontMetrics(), index.data(ROLE_ROLL_NAME) or "", int(right - x))
        p.drawText(QRectF(x, flap.bottom() + 6, right - x, 22), Qt.AlignLeft | Qt.AlignVCenter, name)
        mono = QFont(FONT_MONO)
        mono.setPixelSize(11)
        mono.setLetterSpacing(QFont.AbsoluteSpacing, 0.6)
        p.setFont(mono)
        p.setPen(QColor(c["text2"]))
        sub = elide_words(p.fontMetrics(), (index.data(ROLE_ROLL_SUB) or "").upper(), int(right - x))
        p.drawText(QRectF(x, flap.bottom() + 28, right - x, 16), Qt.AlignLeft | Qt.AlignVCenter, sub)
        picks = index.data(ROLE_ROLL_PICKS) or []
        if picks:  # il contafotogrammi della busta: una tacca per fotogramma
            span = card.right() - 12 - x
            step = span / len(picks)
            for i, pick in enumerate(picks):
                color = {PICK: c["wax_white"], REJECT: c["wax_red"]}.get(pick, c["line2"])
                p.fillRect(QRectF(x + i * step, card.bottom() - 13, max(1.0, step - 2), 5), QColor(color))
        if hovered:
            rect = self.trash_rect(option.rect)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["menubar"]))
            p.drawRoundedRect(rect, 6, 6)
            svg_icon("trash", c["accent"], 16).paint(p, rect.adjusted(5, 5, -5, -5))
        if option.state & QStyle.State_HasFocus and self.parent().property("kbd") is True:
            p.setPen(QPen(QColor(c["text"]), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(card.adjusted(3, 3, -3, -3), 4, 4)
        p.restore()

    def editorEvent(self, event, model, option, index) -> bool:
        if (event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
                and self.trash_rect(option.rect).contains(event.position().toPoint())):
            self.removeRequested.emit(index.data(Qt.UserRole))
            return True
        return super().editorEvent(event, model, option, index)


class LibraryPage(QWidget):
    importRequested = Signal()
    developRequested = Signal(int, str)  # rullino, fotogramma
    # Per lo Sviluppo: misura in corso (rullino, testo) e misura finita o fermata
    jobStatus = Signal(int, str)
    jobFinished = Signal(int)
    rollRemoved = Signal(int)
    framesRemoved = Signal(int, list)  # rullino, fotogrammi tolti
    rollRenamed = Signal(int)
    rollAdded = Signal(int)  # rullino nuovo nato qui, dividendone uno
    turnRequested = Signal(int, list, int, bool)  # rullino, fotogrammi, quarti di giro, rifletti
    scansRelinked = Signal(int)  # scansioni spostate ricollegate
    rollShown = Signal(int)  # rullino mostrato (il menu "Roll" della testata lo segue)

    def __init__(self, catalog: Catalog | None, prefs: QSettings, parent=None, first_roll: int | None = None) -> None:
        """`first_roll`: il rullino da mostrare subito (quello della sessione da riaprire); senza,
        il più recente."""
        super().__init__(parent)
        self.catalog = catalog
        self.prefs = prefs
        self.roll_id: int | None = None
        self.frames: dict[str, CatalogFrame] = {}
        self.infos: dict[str, FrameInfo | None] = {}
        self.job: ImportJob | None = None
        self._resume_failed: set[int] = set()  # rullini la cui ripresa è fallita (niente ripresa in ciclo)
        self._next_roll: int | None = None  # dopo aver diviso un rullino: il secondo da rimisurare
        self.films: TwoFilms | None = None  # i due gruppi, se il rullino mostrato sembra misto
        self.auto_resume = True  # i test con scansioni finte la spengono
        self.roll_picker: QWidget | None = None  # il menu "Roll" della finestra (minimo della barra)
        self._lost: list[Path] = []  # scansioni mancanti nell'ultimo controllo
        self.edits: dict[str, list[str]] = {}  # fotogramma -> cosa è cambiato rispetto alla partenza
        self.crops: dict[str, ManualCrop] = {}  # fotogramma -> ritaglio a mano (per gli avvisi)
        self.colors: dict[str, str] = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        # Pannelli chiudibili e ridimensionabili come nello Sviluppo; larghezze e
        # stato nelle preferenze
        center = self._build_center()
        self.left_panel = SidePanel(ARCHIVE_KEY, self.tr("Archive"), LEFT, self._build_left(), prefs,
                                    *ARCHIVE_WIDTHS)
        self.right_panel = SidePanel(DETAIL_KEY, self.tr("Frame"), RIGHT, self._build_right(), prefs,
                                     *DETAIL_WIDTHS)
        self.splitter = SideSplitter(self.left_panel, center, self.right_panel)
        row.addWidget(self.splitter)
        # Zoom del provino: Ctrl +/- (Ctrl + rotellina in ContactSheet); attivi solo con la Libreria visibile
        for keys, step in ((QKeySequence.ZoomIn, 1), ("Ctrl+=", 1), (QKeySequence.ZoomOut, -1)):
            QShortcut(QKeySequence(keys), self, lambda s=step: self.zoom(s))
        self.reload_rolls(first_roll)  # all'avvio un rullino solo, non il più recente e poi quello della sessione

    # ------------------------------------------------------------------ costruzione

    def _kv(self, form: QVBoxLayout, key: str) -> QLabel:
        """Una riga chiave · valore con il filo puntinato sotto."""
        row = QFrame()
        row.setObjectName("dottedRow")
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 4, 0, 4)
        line.setSpacing(10)
        name = QLabel(key)
        name.setObjectName("settingsKey")
        value = QLabel("–")
        value.setObjectName("kvValue")
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value.setWordWrap(True)
        value.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)  # valori allineati a destra
        line.addWidget(name, 0, Qt.AlignTop)
        line.addWidget(value, 1)
        form.addWidget(row)
        return value

    @staticmethod
    def _form() -> QVBoxLayout:
        form = QVBoxLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(0)
        return form

    def _build_left(self) -> QWidget:
        """L'archivio: Importa, le buste dei rullini, il riepilogo del rullino mostrato."""
        panel = QWidget()
        col = QVBoxLayout(panel)
        col.setContentsMargins(14, 14, 14, 14)
        col.setSpacing(8)
        self.import_button = QPushButton(self.tr("+  Import Roll…"))
        self.import_button.setObjectName("accentButton")
        self.import_button.clicked.connect(self.importRequested)
        self.import_button.setEnabled(self.catalog is not None)
        col.addWidget(self.import_button)
        col.addSpacing(4)
        self.roll_list = QListWidget()
        self.roll_list.setObjectName("rollList")
        self.roll_list.setAccessibleName(self.tr("Rolls"))
        self.roll_list.currentItemChanged.connect(self._roll_selected)
        self.roll_list.setMouseTracking(True)  # per il cestino al passaggio del mouse
        self.roll_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.roll_list.setTextElideMode(Qt.ElideRight)
        self.roll_delegate = RollDelegate(self.roll_list)
        self.roll_delegate.removeRequested.connect(self.remove_roll)
        self.roll_list.setItemDelegate(self.roll_delegate)
        self.roll_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.roll_list.customContextMenuRequested.connect(self._roll_menu)
        remove_shortcut(self.roll_list, lambda: self.remove_current_roll())
        widget_shortcut(QKeySequence(Qt.Key_F2), self.roll_list, lambda: self.rename_current_roll())
        self.roll_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        col.addWidget(self.roll_list)  # alta quanto le buste (reload_rolls): il riepilogo subito sotto
        col.addWidget(card_title(self.tr("Summary")))
        form = self._form()
        self.sum_frames = self._kv(form, self.tr("Frames"))
        self.sum_picked = self._kv(form, self.tr("Picked"))
        self.sum_rejected = self._kv(form, self.tr("Rejected"))
        self.sum_warnings = self._kv(form, self.tr("With warnings"))
        self.sum_edited = self._kv(form, self.tr("Edited"))
        self.sum_levels = self._kv(form, self.tr("Roll levels"))
        self.sum_levels.setToolTip(self.tr("Frames used to set common black and white points for the whole roll."))
        self.sum_sessions = self._kv(form, self.tr("Sessions"))
        col.addLayout(form)
        col.addStretch(1)
        return panel

    def _build_center(self) -> QWidget:
        center = QWidget()
        center.setObjectName("libraryCenter")
        col = QVBoxLayout(center)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        bar = self.libbar = QFrame()
        bar.setObjectName("libbar")
        self._fit_timer = QTimer(self, singleShot=True, interval=0)
        self._fit_timer.timeout.connect(self._fit_filters)
        bar.installEventFilter(self)  # cambia larghezza: i filtri uguali solo se c'è posto
        # Il minimo della barra NON segue la forma dei filtri: se cambiasse con lei, il centro
        # cambierebbe larghezza a ogni scelta e la scelta si invertirebbe (un ciclo
        # senza fine). Lo fissa _fit_filters con la forma più stretta.
        bar.setMinimumWidth(1)
        bar.setFixedHeight(44)  # come la barra dello Sviluppo: il menu "Roll" alla stessa altezza
        line = QHBoxLayout(bar)
        line.setContentsMargins(14, 0, 14, 0)
        line.setSpacing(10)
        seg = QFrame()
        seg.setObjectName("segmented")
        # alto quanto i filtri più i suoi margini, al centro della barra (non allungato fino
        # ai bordi, con un vuoto attorno ai filtri)
        seg.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        seg_row = QHBoxLayout(seg)
        seg_row.setContentsMargins(2, 2, 2, 2)
        seg_row.setSpacing(2)
        self.filters = QButtonGroup(self)
        for index in range(5):
            button = QToolButton()
            button.setObjectName("segment")
            button.setCheckable(True)
            self.filters.addButton(button, index)
            seg_row.addWidget(button)
        self.filters.button(FILTER_ALL).setChecked(True)
        self.filters.idClicked.connect(lambda _id: self._apply_filter())
        # Tre zone come nella barra dello Sviluppo: il
        # menu "Roll" della finestra va in `roll_slot`, al centro, nello stesso posto nei due moduli
        left, right = self._zones = SideZone(), SideZone()
        left_line, right_line = QHBoxLayout(left), QHBoxLayout(right)
        for zone in (left_line, right_line):
            zone.setContentsMargins(0, 0, 0, 0)
            zone.setSpacing(14)
        line.addWidget(left, 1)
        self.roll_slot = QHBoxLayout()
        self.roll_slot.setContentsMargins(0, 0, 0, 0)
        line.addLayout(self.roll_slot)
        line.addWidget(right, 1)
        line = left_line
        line.addWidget(seg)
        # Nasconde gli scartati con qualunque filtro
        self.hide_button = QToolButton()
        self.hide_button.setObjectName("iconButton")
        self.hide_button.setCheckable(True)
        self.hide_button.setFixedSize(30, 30)
        self.hide_button.setAccessibleName(self.tr("Hide rejected frames"))
        self.hide_button.setChecked(pref_bool(self.prefs, HIDE_REJECTED_KEY, False))
        self.hide_button.toggled.connect(self._hide_toggled)
        self._hide_tip()
        line.addWidget(self.hide_button)

        # Nella barra solo i messaggi a lavoro finito (pronto, errori); durante la misura scritta,
        # barra e Annulla stanno nel riquadro fluttuante (`job_plate`, creato con il provino)
        self.progress_label = QLabel()
        self.progress_label.setObjectName("muted")
        line.addWidget(self.progress_label)
        line.addStretch(1)
        line = right_line
        line.addStretch(1)
        # "Re-measure" a sinistra di Dimensione: la stessa voce del tasto destro sul rullino.
        # Solo icona (come ? e l'ingranaggio della testata): con il testo la finestra minima
        # cresceva di circa 100 px; nome per i lettori di schermo e suggerimento
        self.remeasure_button = QToolButton()
        self.remeasure_button.setObjectName("iconButton")
        self.remeasure_button.setFixedSize(30, 30)
        self.remeasure_button.setAccessibleName(self.tr("Re-measure the roll"))
        self.remeasure_button.clicked.connect(lambda: self.remeasure_roll(self.roll_id))
        line.addWidget(self.remeasure_button)
        self._update_remeasure()
        # "Size" sempre intera: con poco posto si accorcia il cursore, da SIZE_SLIDER_WIDTHS[1]
        # fino a SIZE_SLIDER_WIDTHS[0]; scritta e cursore più vicini
        self.size_label = QLabel(self.tr("Size"))
        self.size_label.setObjectName("muted")
        self.size_slider = _SizeSlider(Qt.Horizontal)
        # Percentuale della larghezza: 100 = le strisce da 6 la riempiono
        self.size_slider.setRange(MIN_ZOOM, MAX_ZOOM)
        self.size_slider.setSingleStep(ZOOM_STEP)
        self.size_slider.setValue(MAX_ZOOM)
        self.size_slider.setMinimumWidth(SIZE_SLIDER_WIDTHS[0])
        self.size_slider.setMaximumWidth(SIZE_SLIDER_WIDTHS[1])
        self.size_slider.setAccessibleName(self.tr("Thumbnail size"))
        pair = QHBoxLayout()
        pair.setSpacing(SIZE_LABEL_GAP)
        pair.addWidget(self.size_label)
        pair.addWidget(self.size_slider)
        line.addLayout(pair)
        col.addWidget(bar)

        self.sheet = ContactSheet()
        self.sheet.zoomRequested.connect(self.zoom)
        self.sheet.currentItemChanged.connect(lambda *_: self._update_detail())
        self.sheet.itemSelectionChanged.connect(self._update_detail)  # "N selected"
        self.sheet.itemDoubleClicked.connect(lambda _item: self.open_in_develop())
        self.sheet.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sheet.customContextMenuRequested.connect(self._frame_menu)
        # Canc sul provino toglie i fotogrammi; sull'elenco dei rullini resta "togli il rullino"
        remove_shortcut(self.sheet, lambda: self.remove_frames())
        self.size_slider.valueChanged.connect(self.sheet.set_zoom)
        self.empty = QLabel(self.tr("No rolls yet.\nImport the scans of a roll to see its contact sheet."))
        self.empty.setObjectName("placeholder")
        self.empty.setAlignment(Qt.AlignCenter)
        # Il provino stampato su carta, sul tavolo: intestazione "CONTACT SHEET · rullino"
        # a sinistra, la nota della selezione multipla a destra
        table = QFrame()
        table.setObjectName("sheetTable")
        around = QVBoxLayout(table)
        around.setContentsMargins(22, 20, 22, 20)
        around.setSpacing(12)
        self.films_box = warning_box("", self.ignore_two_films)  # due pellicole nel rullino
        self.films_box.ok.setText(self.tr("Ignore"))
        self.split_button = QPushButton(self.tr("Split the roll…"))
        self.split_button.setObjectName("smallButton")
        self.split_button.clicked.connect(lambda: self.split_current_roll())
        self.films_box.layout().insertWidget(self.films_box.layout().indexOf(self.films_box.ok), self.split_button,
                                             0, Qt.AlignVCenter)
        self.films_box.hide()
        self.missing_box = warning_box("", lambda: self.find_scans())  # scansioni spostate
        self.missing_box.ok.setText(self.tr("Find the folder…"))
        self.missing_box.hide()
        around.addWidget(self.missing_box)
        around.addWidget(self.films_box)
        self.paper = QFrame()
        self.paper.setObjectName("paper")
        paper_col = QVBoxLayout(self.paper)
        paper_col.setContentsMargins(20, 14, 20, 8)
        paper_col.setSpacing(4)
        head = QHBoxLayout()
        self.paper_title = QLabel()
        self.paper_title.setObjectName("paperHead")
        head.addWidget(self.paper_title)
        head.addStretch(1)
        self.d_selected = QLabel()  # "3 selected": P, X, U, Ruota e Rifletti agiscono su tutti
        self.d_selected.setObjectName("paperHead")
        head.addWidget(self.d_selected)
        paper_col.addLayout(head)
        paper_col.addWidget(self.sheet, 1)
        around.addWidget(self.paper, 1)
        self.center_stack = QStackedWidget()
        self.center_stack.addWidget(self.empty)
        self.center_stack.addWidget(table)
        self.sheet_page = table
        col.addWidget(self.center_stack, 1)
        self.job_plate = JobPlate(self.sheet)  # dentro il provino (non sopra il bordo del foglio)
        self.progress, self.cancel_button = self.job_plate.bar, self.job_plate.cancel
        self.cancel_button.setToolTip(self.tr("Stop the import: the roll is removed from the catalog"))
        self.cancel_button.clicked.connect(lambda: self.abort_import())
        self._show_progress(None)
        return center

    def _action_button(self, text: str, key: str, slot, accent: bool = False) -> "KeyButton":
        """Pulsante d'azione: testo a sinistra, tasto rapido a destra."""
        button = KeyButton(text, key)
        button.setObjectName("accentButton" if accent else "actionRow")
        button.setAccessibleName(text)
        button.setToolTip(f"{text} ({key})")
        button.clicked.connect(slot)
        return button

    def _build_right(self) -> QWidget:
        """La scheda del fotogramma: titolo, immagine, P / X / U, dati, Apri in Sviluppo, avvisi."""
        panel = QWidget()
        col = QVBoxLayout(panel)
        col.setContentsMargins(16, 10, 16, 14)
        col.setSpacing(8)
        self.detail_title = QLabel()
        self.detail_title.setObjectName("frameTitle")
        self.detail_title.setWordWrap(True)  # "Nessun fotogramma selezionato" allargava il pannello
        col.addWidget(self.detail_title)
        # "nome.CR3 · SESSION" (sotto il titolo). Accorciato con "…" e intero nel suggerimento:
        # un nome lungo senza spazi allargherebbe il pannello e, sugli schermi stretti, la
        # finestra oltre lo schermo
        self.d_sub = ElidedLabel()
        self.d_sub.setObjectName("paperHead")
        col.addWidget(self.d_sub)
        self.detail_image = FrameImage()
        self.detail_image.setToolTip(self.tr("Drag the left edge of this panel to enlarge the preview."))
        col.addWidget(self.detail_image)
        flags = QHBoxLayout()  # P / X / U su una riga
        flags.setSpacing(6)
        self.pick_button = self._action_button(self.tr("Pick"), "P", lambda: self.set_pick(PICK))
        self.reject_button = self._action_button(self.tr("Reject"), "X", lambda: self.set_pick(REJECT))
        self.unflag_button = self._action_button(self.tr("Unflag"), "U", lambda: self.set_pick(UNFLAGGED))
        for button in (self.pick_button, self.reject_button, self.unflag_button):
            flags.addWidget(button, 1)
        col.addLayout(flags)
        turns = QHBoxLayout()  # Ruota e Rifletti, solo icone
        turns.setSpacing(6)
        self.turn_buttons: dict[str, QToolButton] = {}
        for icon, text, keys, step, flip in (("rotate_left", self.tr("Rotate left"), " (Ctrl+[)", -1, False),
                                             ("rotate_right", self.tr("Rotate right"), " (Ctrl+])", 1, False),
                                             ("flip", self.tr("Flip horizontal"), "", 0, True)):
            button = self.turn_buttons[icon] = QToolButton()
            button.setObjectName("iconButton")
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.setFixedHeight(30)
            button.setAccessibleName(text)
            button.setToolTip(text + native_keys(keys))
            button.clicked.connect(lambda _on=False, s=step, f=flip: self.turn(s, f))
            turns.addWidget(button, 1)
        col.addLayout(turns)
        form = self._form()
        self.d_lights = self._kv(form, self.tr("Highlights"))
        self.d_lights.setToolTip(self.tr("Recoverable: above white, still in the file (recover them in "
                                         "Lightroom). Lost: beyond what the file keeps."))
        self.d_levels = self._kv(form, self.tr("Roll levels"))
        self.d_edited = self._kv(form, self.tr("Edited"))  # "yes · Basic, Channel balance"
        self.d_edited_row = self.d_edited.parentWidget()
        col.addLayout(form)
        col.addSpacing(4)
        self.develop_button = self._action_button(self.tr("Open in Develop"), "D", self.open_in_develop, accent=True)
        col.addWidget(self.develop_button)
        # Avvisi già presi visione: solo un piccolo "!" grigio; il clic (o Spazio) apre il riquadro
        # SOTTO il pallino. Nessun suggerimento al passaggio del mouse (duplicava il clic).
        self.seen_badge = QToolButton()
        self.seen_badge.setObjectName("seenBadge")
        self.seen_badge.setFixedSize(20, 20)
        self.seen_badge.setIconSize(QSize(12, 12))
        self.seen_badge.setCheckable(True)
        self.seen_badge.setAccessibleName(self.tr("Warnings already seen"))
        self.seen_badge.toggled.connect(lambda shown: self.d_warnings.setVisible(shown))
        col.addWidget(self.seen_badge, 0, Qt.AlignLeft)
        self.d_warnings = QLabel()
        self.d_warnings.setObjectName("warnNote")
        self.d_warnings.setWordWrap(True)
        col.addWidget(self.d_warnings)
        # "Sono consapevole" + OK: il "!" sparisce per questi avvisi (uno nuovo ricompare)
        self.ack_row = QWidget()
        ack = QHBoxLayout(self.ack_row)
        ack.setContentsMargins(0, 0, 0, 0)
        self.ack_check = QCheckBox(self.tr("I'm aware of these warnings"))
        self.ack_button = QPushButton(self.tr("OK"))
        self.ack_button.setEnabled(False)
        self.ack_check.toggled.connect(self.ack_button.setEnabled)
        self.ack_button.clicked.connect(self.acknowledge_current)
        ack.addWidget(self.ack_check, 1)
        ack.addWidget(self.ack_button)
        col.addWidget(self.ack_row)
        col.addStretch(1)
        return panel

    def set_compact(self, on: bool) -> None:
        """Schermo stretto: P / X / U e "Open in Develop" senza il riquadrino del tasto,
        così il pannello del fotogramma ci sta anche in italiano accanto ai filtri."""
        for button in (self.pick_button, self.reject_button, self.unflag_button, self.develop_button):
            if (button.property("compact") is True) != on:
                _repolish_flag(button, "compact", on)
                button.updateGeometry()

    # ------------------------------------------------------------------ tema

    def set_colors(self, colors: dict[str, str]) -> None:
        self.colors = colors
        for name, button in (("remeasure", self.remeasure_button), *self.turn_buttons.items()):
            icon = svg_icon(name, colors["text2"])
            off = svg_icon(name, colors["text3"])  # spento: si vede che non si può usare
            for ratio in (1, 2):
                icon.addPixmap(off.pixmap(QSize(16, 16), ratio), QIcon.Disabled)
            button.setIcon(icon)
        icon = svg_icon("hide_rejected", colors["text2"])
        lit = svg_icon("hide_rejected", colors["accent_ink"])  # acceso: pieno, come il filtro scelto
        for ratio in (1, 2):
            for mode in (QIcon.Normal, QIcon.Active):
                icon.addPixmap(lit.pixmap(QSize(16, 16), ratio), mode, QIcon.On)
        self.hide_button.setIcon(icon)
        self.sheet.set_colors(colors)
        self.roll_delegate.colors = colors
        self.roll_list.viewport().update()
        self.splitter.set_colors(colors)
        self.detail_image.edge = QColor(colors["edge"])
        self.detail_image.update()
        for button in (self.pick_button, self.reject_button, self.unflag_button, self.develop_button):
            button.colors = colors
            button.update()
        self.seen_badge.setIcon(svg_icon("bang", colors["text2"], 12))  # "!" disegnato: sempre centrato

    # ------------------------------------------------------------------ rullini

    def reload_rolls(self, select_id: int | None = None) -> None:
        self.roll_list.blockSignals(True)
        self.roll_list.clear()
        rolls = self.catalog.rolls() if self.catalog is not None else []
        profiles = builtin_profiles()
        for roll in rolls:
            data = self.catalog.roll_data(roll.id)
            profile = profiles.get(data["film_profile"])
            film = (data.get("metadata") or {}).get("film") or (profile.name if profile else data["film_profile"])
            count = data.get("exposures") or len(data["frames"])
            sub = self.tr("{0} · {1} exp.").format(film, count) if data.get("exposures") else \
                (self.tr("{0} · 1 frame") if count == 1 else self.tr("{0} · {1} frames")).format(film, count)
            name = roll.name or self.tr("Untitled roll")
            item = QListWidgetItem(f"{name}\n{sub}")  # il testo resta per i lettori di schermo
            item.setToolTip(f"{name}\n{sub}")  # sulla busta il testo lungo finisce con "…"
            item.setData(Qt.UserRole, roll.id)
            item.setData(ROLE_ROLL_NAME, name)
            item.setData(ROLE_ROLL_SUB, sub)
            item.setData(ROLE_ROLL_PICKS, [f.pick for f in self.catalog.frames(roll.id)])
            self.roll_list.addItem(item)
        self.roll_list.blockSignals(False)
        # alto quanto le buste (fino a 6, poi scorre): il riepilogo sta subito sotto
        self.roll_list.setFixedHeight(max(1, min(len(rolls), 6)) * ENVELOPE_HEIGHT + 4)
        if not rolls:
            self.roll_id = None
            self._update_remeasure()
            self.frames, self.infos = {}, {}
            self.sheet.blockSignals(True)
            self.sheet.clear()
            self.sheet.blockSignals(False)
            self.center_stack.setCurrentWidget(self.empty)
            self._update_summary()
            self._update_detail()
            return
        target = select_id if select_id is not None else (self.roll_id or rolls[-1].id)
        ids = [r.id for r in rolls]
        self.roll_list.setCurrentRow(ids.index(target) if target in ids else len(ids) - 1)

    def select_roll(self, roll_id: int) -> None:
        """Il rullino scelto dal menu "Roll" della testata: la sua busta nell'archivio."""
        for row in range(self.roll_list.count()):
            if self.roll_list.item(row).data(Qt.UserRole) == roll_id:
                self.roll_list.setCurrentRow(row)

    def _roll_selected(self, item: QListWidgetItem | None, _previous=None) -> None:
        if item is not None:
            self._resume_failed.discard(item.data(Qt.UserRole))  # scelto dall'utente: si può riprovare
            self.show_roll(item.data(Qt.UserRole))

    def show_roll(self, roll_id: int) -> None:
        """Mostra un rullino. Il provino si ricostruisce con i segnali fermi: altrimenti
        svuotarlo avvisava il pannello con la cella del rullino vecchio, cercata nei
        fotogrammi del nuovo (KeyError). La selezione si ripulisce; stesso rullino = stesso
        fotogramma corrente."""
        keep = self.current_name() if roll_id == self.roll_id else None
        self.roll_id = roll_id
        self.rollShown.emit(roll_id)
        self._update_remeasure()
        self.center_stack.setCurrentWidget(self.sheet_page)
        self.frames = {f.name: f for f in self.catalog.frames(roll_id)}
        store = self.catalog.thumbnails
        self.infos = {name: store.frame_info(roll_id, name) for name in self.frames}
        self.edits = self._roll_edits()
        self.crops = self.catalog.manual_crops(self.roll_id)
        self.sheet.set_film(self._film_text())
        self.sheet.blockSignals(True)
        self.sheet.selectionModel().blockSignals(True)
        try:
            self.sheet.clear()
            for number, frame in enumerate(self.frames.values(), start=1):
                item = QListWidgetItem()
                item.setData(ROLE_NAME, frame.name)
                item.setData(ROLE_LABEL, frame.label or str(number))
                self.sheet.addItem(item)
                self._fill_item(item)
                if frame.name == keep:
                    self.sheet.setCurrentItem(item)
            if self.sheet.count() and self.sheet.currentItem() is None:
                self.sheet.setCurrentRow(0)
        finally:
            self.sheet.selectionModel().blockSignals(False)
            self.sheet.blockSignals(False)
        self._apply_filter()  # aggiorna anche il pannello di destra
        self._update_summary()
        self._update_films()
        self._update_missing()
        if self.job is None:
            self._show_progress(None)
            self._resume_if_needed(roll_id)  # app chiusa durante un import: riparte da solo

    def _fill_item(self, item: QListWidgetItem | None) -> None:
        name = None if item is None else item.data(ROLE_NAME)
        if name not in self.frames:  # cella di un altro rullino (mai durante il cambio di rullino)
            return
        frame, info = self.frames[name], self.infos.get(name)
        path = self.catalog.thumbnails.image_path(self.roll_id, name)
        item.setData(Qt.DecorationRole, sheet_pixmap(path))
        item.setData(ROLE_PICK, frame.pick)
        item.setData(ROLE_WARN, self._has_warnings(name))
        item.setData(ROLE_EDITED, bool(self.edits.get(name)))
        state = {PICK: self.tr("picked"), REJECT: self.tr("rejected")}.get(frame.pick, self.tr("not flagged"))
        text = self.tr("Frame {0}, {1}").format(item.data(ROLE_LABEL), state)
        if item.data(ROLE_WARN):
            text += self.tr(", with warnings")
        if not frame.exists:
            text += self.tr(", scan missing")
        item.setData(Qt.AccessibleTextRole, text)
        item.setToolTip(f"{frame.path.name} · {state}")

    def _film_text(self) -> str:
        """La pellicola stampata sul bordo delle strisce: quella dei dati del rullino, o il profilo."""
        data = self.catalog.roll_data(self.roll_id)
        profile = builtin_profiles().get(data["film_profile"])
        return (data.get("metadata") or {}).get("film") or (profile.name if profile else "")

    def _roll_edits(self) -> dict[str, list[str]]:
        return {name: [QCoreApplication.translate("core", label) for label in groups]
                for name, groups in roll_edits(self.catalog, self.roll_id).items()}

    def _warning_codes(self, name: str) -> list[str]:
        info = self.infos.get(name)
        if info is None:
            return []
        return [*frame_warnings(info, self.crops.get(name)), *([info.error] if info.error else [])]

    def _has_warnings(self, name: str) -> bool:
        """Avvisi da mostrare: quelli non ancora presi visione ("I'm aware"); una scansione
        mancante si mostra sempre."""
        frame = self.frames[name]
        return not frame.exists or bool(set(self._warning_codes(name)) - frame.acknowledged)

    def refresh_frame(self, name: str) -> None:
        """Rilegge miniatura e informazioni di un fotogramma (dopo il lavoro in background)."""
        if self.roll_id is None or name not in self.frames:
            return
        self.infos[name] = self.catalog.thumbnails.frame_info(self.roll_id, name)
        self.crops = self.catalog.manual_crops(self.roll_id)
        for row in range(self.sheet.count()):
            item = self.sheet.item(row)
            if item.data(ROLE_NAME) == name:
                self._fill_item(item)
        self._update_summary()
        if self.current_name() == name:
            self._update_detail()

    # ------------------------------------------------------------------ filtri e riepilogo

    def _counts(self, visible: bool = False) -> list[int]:
        """Quanti fotogrammi per filtro; `visible`: senza gli scartati quando sono nascosti (gli
        "Scartati" si contano sempre: con quel filtro si vedono)."""
        hidden = visible and self.hide_button.isChecked()
        names = [n for n, f in self.frames.items() if not (hidden and f.pick == REJECT)]
        picks = [f.pick for f in self.frames.values()]
        return [len(names), picks.count(PICK), picks.count(REJECT),
                sum(self._has_warnings(name) for name in names),
                sum(bool(self.edits.get(name)) for name in names)]

    def _hide_tip(self) -> None:
        self.hide_button.setToolTip(
            self.tr("Rejected frames are hidden. Click to show them again.") if self.hide_button.isChecked() else
            self.tr("Hide rejected frames, with any filter. The “Rejected” filter always shows them."))

    def _hide_toggled(self, on: bool) -> None:
        self.prefs.setValue(HIDE_REJECTED_KEY, on)
        self._hide_tip()
        self._apply_filter()
        self._update_summary()

    def eventFilter(self, obj, event) -> bool:
        if obj is getattr(self, "libbar", None) and event.type() == QEvent.Resize:
            self._fit_timer.start()  # a disposizione finita (durante il ridimensionamento i minimi cambiano)
        return super().eventFilter(obj, event)

    def _menu_room(self) -> int:
        """Lo spazio del menu "Roll" con il nome più lungo del catalogo (entro il massimo del menu):
        la scelta "al centro / accanto ai filtri" non dipende dal rullino mostrato, così il menu
        non salta cambiando rullino."""
        picker = self.roll_picker
        if picker is None or self.roll_slot.indexOf(picker) < 0:  # il menu ora è nello Sviluppo
            return 0
        # dal menu stesso, non da `roll_slot`: Qt aggiorna la misura di un solo livello sopra il
        # menu a tendina e quella di `roll_slot` resterebbe del nome precedente (menu che salta)
        hint = picker.sizeHint().width()
        combo = picker.findChild(FitCombo)
        return hint if combo is None else hint - combo.sizeHint().width() + combo.widest_width()

    def set_roll_picker(self, picker: QWidget) -> None:
        """La finestra passa il suo menu "Roll": il minimo della barra si rifà con lui (dopo il
        foglio di stile del tema: si rifà al primo giro del ciclo di eventi)."""
        self.roll_picker = picker
        self._fit_timer.start()

    def _menu_minimum(self) -> int:
        """Il menu "Roll" più stretto possibile, anche quando ora è nello Sviluppo (la finestra lo
        passa in `roll_picker`): così il minimo della finestra non cambia cambiando pagina."""
        return self.roll_picker.minimumSizeHint().width() if self.roll_picker is not None else 0

    def _fit_filters(self) -> None:
        """Ogni filtro largo quanto la sua scritta più lo stesso margine, con il posto per tre
        cifre del conteggio (`COUNT_DIGITS`): la cornice non cambia larghezza cambiando rullino
        o conteggi (niente voci tutte uguali con vuoti larghi). Con poco posto il menu "Roll" va
        accanto ai filtri; con ancora meno i filtri
        perdono i conteggi (restano nel Riepilogo a sinistra e nel suggerimento)."""
        buttons = self.filters.buttons()
        texts = getattr(self, "_filter_texts", None)
        if texts is None:
            return

        # Conti fatti sulle misure delle parti, mai chiedendo il minimo alla disposizione: appena
        # cambiate le larghezze quel minimo è ancora il vecchio e la scelta si invertiva
        line, (left, right) = self.libbar.layout(), self._zones
        margins = line.contentsMargins()
        room = self.libbar.width() - margins.left() - margins.right() - 2 * line.spacing() - self._menu_room()
        others = sum(w.sizeHint().width() + left.layout().spacing()
                     for w in (self.progress_label,) if not w.isHidden())
        right_need = (self.remeasure_button.width() + right.layout().spacing() + self.size_label.sizeHint().width()
                      + SIZE_LABEL_GAP + self.size_slider.minimumWidth())

        def left_need() -> int:
            return (sum(b.minimumWidth() for b in buttons) + 2 * (len(buttons) - 1) + 4
                    + left.layout().spacing() + self.hide_button.width())

        def fits(centred: bool) -> bool:
            need = left_need() + others
            return room >= (2 * max(need, right_need) if centred else need + right_need)

        def size_buttons(with_counts: bool) -> None:
            for button, (name, full, reserve) in zip(buttons, texts):
                button.setMinimumWidth(0)
                button.setMaximumWidth(16777215)
                button.setText(reserve if with_counts else name)  # la misura con le cifre riservate
                button.ensurePolished()
                button.setFixedWidth(button.sizeHint().width() + 6)  # +6: il grassetto della scelta
                button.setText(full if with_counts else name)
                button.setToolTip(full)

        # Minimo della barra (filtri mai tagliati) = filtri senza
        # conteggi + menu "Roll" al minimo (accorciato con "…") + Dimensione. Non dipende dalla
        # forma scelta qui sotto (niente ciclo, vedi _build_center); il divisore e la finestra lo
        # rispettano. shortcut: la barra di avanzamento dell'import non è nel conto, con la
        # finestra al minimo durante un import i filtri si stringono ancora; se dà fastidio, contarla.
        size_buttons(False)
        self.libbar.setMinimumWidth(margins.left() + margins.right() + 2 * line.spacing() + self._menu_minimum()
                                    + left_need() + right_need)

        for with_counts, centred in ((True, True), (True, False), (False, False)):
            size_buttons(with_counts)
            if not self.libbar.isVisible() or fits(centred):  # non ancora a schermo: si rifà al primo Resize
                # accanto ai filtri anche quando il nome mostrato lascerebbe centrare: la posizione
                # dipende dal nome più lungo del catalogo, non da quello mostrato (niente salti)
                line.setStretchFactor(left, 1 if centred else 0)
                return

    def _apply_filter(self) -> None:
        mode = self.filters.checkedId()
        hide = self.hide_button.isChecked() and mode != FILTER_REJECTED
        for row in range(self.sheet.count()):
            item = self.sheet.item(row)
            name = item.data(ROLE_NAME)
            visible = name in self.frames and (mode == FILTER_ALL or (mode == FILTER_PICKED and self.frames[name].pick == PICK)
                       or (mode == FILTER_REJECTED and self.frames[name].pick == REJECT)
                       or (mode == FILTER_WARNINGS and self._has_warnings(name))
                       or (mode == FILTER_EDITED and bool(self.edits.get(name))))
            visible = visible and not (hide and self.frames[name].pick == REJECT)
            item.setHidden(not visible)
            if not visible:
                item.setSelected(False)  # la selezione resta solo tra i fotogrammi visibili
        current = self.sheet.currentItem()
        if current is not None and current.isHidden():
            rows = [r for r in range(self.sheet.count()) if not self.sheet.item(r).isHidden()]
            # il primo visibile dopo di lui: scartando in serie con gli scartati nascosti si va avanti
            row = next((r for r in rows if r > self.sheet.currentRow()), rows[-1] if rows else None)
            self.sheet.setCurrentItem(None if row is None else self.sheet.item(row))
        self._update_detail()

    def _update_summary(self) -> None:
        counts = self._counts() if self.roll_id is not None else [0, 0, 0, 0, 0]
        shown = self._counts(visible=True) if self.roll_id is not None else counts
        names = (self.tr("All"), self.tr("Picked"), self.tr("Rejected"), self.tr("With warnings"), self.tr("Edited"))
        short = (self.tr("All"), self.tr("Picked"), self.tr("Rejected"), self.tr("Warnings"), self.tr("Edited"))
        self._filter_texts = [(brief, f"{name} {count}", f"{name} {'0' * max(COUNT_DIGITS, len(str(count)))}")
                              for name, brief, count in zip(names, short, shown)]
        self._fit_filters()
        for label, count in zip((self.sum_frames, self.sum_picked, self.sum_rejected, self.sum_warnings,
                                 self.sum_edited), counts):
            label.setText(str(count))
        if self.roll_id is None:
            for label in (self.sum_sessions, self.sum_levels):
                label.setText("–")
            self.paper_title.setText("")
            return
        for row in range(self.roll_list.count()):  # le tacche P / X sulla busta del rullino
            item = self.roll_list.item(row)
            if item.data(Qt.UserRole) == self.roll_id:
                item.setData(ROLE_ROLL_PICKS, [f.pick for f in self.frames.values()])
                self.paper_title.setText(self.tr("Contact sheet · {0}").format(item.data(ROLE_ROLL_NAME)).upper())
        data = self.catalog.roll_data(self.roll_id)
        self.sum_sessions.setText(str(len(data["sessions"])))
        info = self.catalog.thumbnails.roll_info(self.roll_id)
        self.sum_levels.setText(f"{info.used} / {info.frames}" if info else "–")
        warnings = warning_texts(info.warnings) if info else []
        hint = self.tr("Frames used to set common black and white points for the whole roll.")
        self.sum_levels.setToolTip(bulleted(warnings) or hint)
        self.sum_levels.setAccessibleDescription("\n".join(warnings) or hint)  # senza l'HTML dell'elenco

    # ------------------------------------------------------------------ fotogramma selezionato

    def current_name(self) -> str | None:
        """Il fotogramma corrente, solo se è del rullino mostrato (durante il
        cambio di rullino la cella corrente era ancora del rullino vecchio)."""
        item = self.sheet.currentItem()
        name = None if item is None or self.roll_id is None or item.isHidden() else item.data(ROLE_NAME)
        return name if name in self.frames else None

    def selected_names(self) -> list[str]:
        """I fotogrammi selezionati e visibili, in ordine di rullino; senza selezione il corrente."""
        names = [self.sheet.item(r).data(ROLE_NAME) for r in range(self.sheet.count())
                 if self.sheet.item(r).isSelected() and not self.sheet.item(r).isHidden()]
        names = [n for n in names if n in self.frames]
        current = self.current_name()
        return names or ([current] if current else [])

    def _update_detail(self) -> None:
        name = self.current_name()
        enabled = name is not None
        for button in (self.pick_button, self.reject_button, self.unflag_button, self.develop_button):
            button.setEnabled(enabled)
        self._update_turns()
        if not enabled:
            self.detail_title.setText(self.tr("No frame selected"))
            self.detail_image.set_pixmap(None)
            self.d_sub.setText("")
            for label in (self.d_lights, self.d_levels):
                label.setText("–")
            self.d_edited_row.hide()
            self.d_warnings.hide()
            self.ack_row.hide()
            self.seen_badge.hide()
            all_hidden = bool(self.frames) and all(f.pick == REJECT for f in self.frames.values())
            self.d_selected.setText(self.tr("All the frames are rejected and hidden"))
            self.d_selected.setVisible(all_hidden and self.hide_button.isChecked())
            return
        item = self.sheet.currentItem()
        frame, info = self.frames[name], self.infos.get(name)
        self.detail_title.setText(self.tr("Frame {0}").format(item.data(ROLE_LABEL)))
        count = len(self.selected_names())
        self.d_selected.setText(self.tr("{0} selected · P, X, U, Rotate and Flip act on all of them").format(count))
        self.d_selected.setVisible(count > 1)
        path = self.catalog.thumbnails.image_path(self.roll_id, name)  # la miniatura grande (1280 px)
        self.detail_image.set_pixmap(detail_pixmap(path))
        number = list(self.catalog.roll_data(self.roll_id)["sessions"]).index(frame.session) + 1
        self.d_sub.setText(self.tr("{0} · session {1}").format(frame.path.name, number).upper())
        state = {PICK: self.tr("picked"), REJECT: self.tr("rejected")}.get(frame.pick, self.tr("not flagged"))
        self.detail_title.setAccessibleDescription(state)
        edits = self.edits.get(name) or []
        self.d_edited.setText(self.tr("yes · {0}").format(", ".join(edits)))
        self.d_edited_row.setVisible(bool(edits))
        warnings = []
        if not frame.exists:
            warnings.append(self.tr("The scan is no longer where it was: {0}").format(frame.path))
        if info is None:
            for label in (self.d_lights, self.d_levels):
                label.setText(self.tr("not measured yet"))
        else:
            if info.recoverable_percent is not None:
                self.d_lights.setText(self.tr("{0}% recov. · {1}% lost").format(
                    _number(info.recoverable_percent, 1), _number(info.lost_percent, 3)))
            else:
                self.d_lights.setText("–")
            self.d_levels.setText(self.tr("used") if info.in_analysis else self.tr("not used"))
            warnings += warning_texts(frame_warnings(info, self.crops.get(name)))
            if info.error == ERR_SCAN_MISSING and not frame.exists:
                pass  # l'avviso qui sopra lo dice già, con il percorso
            elif info.error:
                error = warning_text(info.error)  # la miniatura di prima può esserci ancora
                warnings.append(error if path.is_file() else self.tr("No thumbnail: {0}").format(error))
        text = "\n".join(f"!  {w}" for w in warnings)  # ⚠ non c'è in IBM Plex
        # Riquadro "Avvisi": titolo ambra, poi i testi
        warn = self.colors.get("warn", "#e3b04b")
        title = self.tr("Warnings on {0}").format(item.data(ROLE_LABEL))  # fuori dall'f-string: lupdate non la legge
        self.d_warnings.setText(
            f"<b style='color:{warn}'>! {html.escape(title)}</b>"
            + (f"<div style='margin-top:5px'></div>{bulleted(warnings)}" if len(warnings) > 1 else
               "<br>" + html.escape("".join(warnings)).replace("\n", "<br>")))
        pending = self._has_warnings(name)
        # Avvisi già presi visione: riquadro chiuso in un "!" grigio (testi al passaggio del mouse)
        seen = bool(warnings) and not pending
        _repolish(self.d_warnings, "seenNote" if seen else "warnNote")
        self.seen_badge.setVisible(seen)
        self.seen_badge.setAccessibleDescription(text)  # i testi per i lettori di schermo, senza suggerimento
        self.seen_badge.blockSignals(True)
        self.seen_badge.setChecked(False)
        self.seen_badge.blockSignals(False)
        self.d_warnings.setVisible(bool(warnings) and pending)
        self.ack_row.setVisible(bool(set(self._warning_codes(name)) - frame.acknowledged))
        self.ack_check.setChecked(False)

    def acknowledge_current(self) -> None:
        """"I'm aware" + OK: gli avvisi di oggi non mettono più il "!" su questo fotogramma."""
        name = self.current_name()
        if name is None or not self.ack_check.isChecked():
            return
        self.catalog.acknowledge(self.roll_id, name, self._warning_codes(name))
        self._reload_frames([name])
        self.flash_seen_badge()

    def flash_seen_badge(self) -> None:
        """Il riquadro degli avvisi si è chiuso nel "!" grigio: il pallino si accende due volte
        di arancione, in dissolvenza morbida in entrata e in uscita (FLASH_MS;
        prima due scatti in mezzo secondo), per dire dove rileggerli.
        Senza animazioni (riduzione del movimento di Windows o test): niente."""
        badge = self.seen_badge
        if not motion.allowed() or not badge.isVisible():
            return
        colors = motion.hover_fade().colors
        accent, edge = QColor(colors.get("accent", "#e8913c")), QColor(colors.get("edge", "#7d7363"))

        def step(value: float) -> None:
            glow = math.sin(math.pi * 2 * value) ** 2  # 0 → 1 → 0, due volte, senza scatti
            border = QColor(round(edge.red() + (accent.red() - edge.red()) * glow),
                            round(edge.green() + (accent.green() - edge.green()) * glow),
                            round(edge.blue() + (accent.blue() - edge.blue()) * glow))
            badge.setStyleSheet(f"background: rgba({accent.red()}, {accent.green()}, {accent.blue()}, "
                                f"{glow:.3f}); border-color: {border.name()};")

        def done() -> None:
            badge.setStyleSheet("")  # di nuovo il foglio di stile del tema
            _repolish_flag(badge, "flash", False)

        _repolish_flag(badge, "flash", True)
        motion.stop(getattr(self, "_flash", None))
        self._flash = motion.animate(0.0, 1.0, motion.FLASH_MS, step, done, easing=QEasingCurve.Linear)

    def _reload_frames(self, names: list[str]) -> None:
        """Dopo una scelta salvata: rilegge i fotogrammi e ridisegna solo le celle cambiate."""
        self.frames = {f.name: f for f in self.catalog.frames(self.roll_id)}
        self.edits = self._roll_edits()
        self.crops = self.catalog.manual_crops(self.roll_id)
        for row in range(self.sheet.count()):
            item = self.sheet.item(row)
            if item.data(ROLE_NAME) in names:
                self._fill_item(item)
        self._update_summary()
        self._update_detail()

    def set_pick(self, state: str) -> None:
        """P / X / U su tutti i fotogrammi selezionati; si salva subito nel catalogo.
        P e X sono interruttori: se TUTTI i selezionati hanno già quel segno, lo tolgono a
        tutti; con una selezione mista lo mettono a tutti."""
        names = self.selected_names()
        if not names:
            return
        if state != UNFLAGGED and all(self.frames[n].pick == state for n in names):
            state = UNFLAGGED
        for name in names:
            self.catalog.set_pick(self.roll_id, name, state)
        self._reload_frames(names)
        if self.hide_button.isChecked():
            self._apply_filter()  # appena scartati: spariscono

    # ------------------------------------------------------------------ Ruota e Rifletti

    def _can_turn(self) -> bool:
        return self.can_remove_frames(self.roll_id) and any(self.frames[n].exists for n in self.selected_names())

    def _update_turns(self) -> None:
        for button in self.turn_buttons.values():
            button.setEnabled(self._can_turn())

    def rotate(self, quarter_turns: int) -> None:
        self.turn(quarter_turns)

    def toggle_flip(self) -> None:
        self.turn(flip=True)

    def turn(self, quarter_turns: int = 0, flip: bool = False) -> None:
        """Gira (+1 = a destra) o specchia tutti i fotogrammi selezionati. Lo fa lo Sviluppo, che
        tiene le modifiche non salvate, Ctrl+Z e le miniature da rifare (`turn_frames`)."""
        if self._can_turn():
            self.turnRequested.emit(self.roll_id, self.selected_names(), quarter_turns, flip)

    def turned(self, skipped: int) -> None:
        """Dopo `turnRequested`: miniature girate, e quanti fotogrammi sono rimasti com'erano."""
        self.refresh_frames()
        text = "" if not skipped else self.tr("1 frame not changed: scan missing or settings unreadable.") \
            if skipped == 1 else self.tr("{0} frames not changed: scan missing or settings unreadable.").format(skipped)
        self.progress_label.setText(text)
        self.progress_label.setVisible(bool(text))
        self._fit_timer.start()

    def zoom(self, steps: int) -> None:
        """Ctrl +/- e Ctrl + rotellina: muovono il cursore Dimensione."""
        self.size_slider.setValue(self.size_slider.value() + ZOOM_STEP * steps)

    # ------------------------------------------------------------------ togliere un rullino

    def _roll_menu(self, position) -> None:
        item = self.roll_list.itemAt(position)
        if item is None:
            return
        self.roll_list.setCurrentItem(item)
        self.roll_menu().exec(self.roll_list.viewport().mapToGlobal(position))

    def roll_menu(self) -> QMenu:
        """Le voci del tasto destro sul rullino corrente (separate dall'apertura: i test)."""
        menu = QMenu(self)
        menu.addAction(self.tr("Rename…"), lambda: self.rename_current_roll()).setShortcut(QKeySequence(Qt.Key_F2))
        roll_id = self.roll_list.currentItem().data(Qt.UserRole) if self.roll_list.currentItem() else None
        action = menu.addAction(self.tr("Re-measure the roll"), lambda: self.remeasure_roll(roll_id))
        action.setEnabled(roll_id is not None and self.job is None)
        action = menu.addAction(self.tr("Show in Folder"), lambda: self.show_roll_in_folder(roll_id))
        action.setEnabled(roll_id is not None)
        menu.addAction(self.tr("Remove Roll from Catalog…"), lambda: self.remove_current_roll())  # mai False da triggered
        return menu

    def remeasure_roll(self, roll_id: int | None) -> bool:
        """Rimisura il rullino (livelli comuni, fotogrammi trovati, miniature) con i fotogrammi che
        ha ora: dopo aver tolto fotogrammi importati per errore, o dallo Sviluppo con
        misure vecchie. Un rullino alla volta; Annulla non toglie il rullino."""
        if self.catalog is None or roll_id is None:
            return False
        if self.job is not None:
            if self.job.roll_id != roll_id:
                QMessageBox.information(self, self.tr("Re-measure the roll"), self.tr(
                    "Another roll is being measured. Try again when it is ready."))
            return False
        self.start_job(roll_id, remeasure=True)
        return self.job is not None

    def rename_current_roll(self, name: str | None = None) -> bool:
        """Rinomina il rullino (tasto destro, F2): solo il nome nel catalogo, mai i file.
        `name` (per i test) salta la finestra di richiesta."""
        item = self.roll_list.currentItem()
        if item is None or self.catalog is None:
            return False
        roll_id = item.data(Qt.UserRole)
        old = {r.id: r.name for r in self.catalog.rolls()}[roll_id]
        if name is None:
            name = ask_roll_name(self, old)  # nome vuoto o di soli spazi: la finestra non si chiude
            if name is None:
                return False
        if not name.strip() or name.strip() == old:
            return False
        self.catalog.rename_roll(roll_id, name)
        self.reload_rolls(roll_id)
        self.rollRenamed.emit(roll_id)
        return True

    def _frame_menu(self, position) -> None:
        """Tasto destro su un fotogramma o su una selezione: P, X, U e Apri in Sviluppo. Un clic
        su un fotogramma non selezionato lo sceglie da solo (come nei programmi di foto)."""
        item = self.sheet.itemAt(position)
        if item is None or item.data(ROLE_NAME) not in self.frames:
            return
        if not item.isSelected():
            self.sheet.setCurrentItem(item)
            self.sheet.select_only_current()
        self.frame_menu().exec(self.sheet.viewport().mapToGlobal(position))

    def frame_menu(self) -> QMenu:
        """Le voci del tasto destro sui fotogrammi selezionati (separate dall'apertura: i test)."""
        return build_frame_menu(self, self.set_pick, self.open_in_develop, self.remove_frames,
                                len(self.selected_names()), self.can_remove_frames(self.roll_id), turn=self.turn,
                                show=self.show_current_in_folder, can_turn=self._can_turn())

    def show_current_in_folder(self) -> bool:
        name = self.current_name()
        return name is not None and show_in_folder(self, self.frames[name].path)

    def show_roll_in_folder(self, roll_id: int) -> bool:
        """La cartella che contiene tutte le scansioni del rullino."""
        return show_in_folder(self, common_folder([f.path for f in self.catalog.frames(roll_id)]))

    def refresh_frames(self) -> None:
        """Rilegge fotogrammi, informazioni e miniature (tornando dallo Sviluppo: P/X e
        rotazioni possono essere cambiati)."""
        if self.catalog is None or self.roll_id is None:
            return
        self.infos = {name: self.catalog.thumbnails.frame_info(self.roll_id, name) for name in self.frames}
        self._reload_frames(list(self.frames))

    def remove_current_roll(self, confirm: bool = True) -> bool:
        item = self.roll_list.currentItem()
        return item is not None and self.remove_roll(item.data(Qt.UserRole), confirm)

    def remove_roll(self, roll_id: int, confirm: bool = True) -> bool:
        """Toglie un rullino dal catalogo, con conferma (tasto destro, Canc, cestino, menu File).
        Scansioni e originali non si toccano: si cancellano solo le righe del catalogo e le
        miniature. Un import in corso di quel rullino si ferma prima."""
        if self.catalog is None:
            return False
        names = {r.id: r.name for r in self.catalog.rolls()}
        if roll_id not in names:
            return False
        if confirm and QMessageBox.question(
                self, self.tr("Remove Roll"),
                self.tr("Remove “{0}” from the catalog?\n\nPicks and thumbnails of this roll are deleted. "
                        "Your scans are not touched.").format(names[roll_id] or self.tr("Untitled roll")),
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return False
        if self.job is not None and self.job.roll_id == roll_id:
            self._stop_job()  # mai miniature scritte per un rullino che non c'è più
        self.catalog.remove_roll(roll_id)
        self.roll_id = None
        self.reload_rolls()
        self._show_progress(None)
        self.rollRemoved.emit(roll_id)
        return True

    # ------------------------------------------------------------------ scansioni spostate

    def _lost_files(self) -> list[RollFile]:
        return [f for f in self.catalog.roll_files(self.roll_id) if not f.exists]

    def _update_missing(self) -> None:
        """L'avviso sopra il provino se le scansioni del rullino mostrato non sono al loro posto."""
        lost = self._lost_files()
        self._lost = [f.path for f in lost]
        if lost:
            scans = [f for f in lost if f.role == FRAME]
            where = breakable(common_folder([f.path for f in lost]))
            if scans:
                text = (self.tr("{0} scan out of {1} is no longer where it was ({2}).") if len(scans) == 1 else
                        self.tr("{0} scans out of {1} are no longer where they were ({2}).")).format(
                    len(scans), len(self.frames), where)
            else:
                text = self.tr("The flat field or the film base file is no longer where it was ({0}).").format(where)
            text += " " + self.tr("If you moved or renamed the folder, show where it is now: picks and edits stay.")
            self.missing_box.text.setText(text)
            self.missing_box.setAccessibleName(text)
        self.missing_box.setVisible(bool(lost))
        self.missing_box.ok.setEnabled(self.can_remove_frames(self.roll_id))

    def check_scans(self) -> None:
        """Tornando alla Libreria o alla finestra dell'app: le scansioni del rullino mostrato possono
        essere state spostate o rimesse a posto nel frattempo. Se nulla è cambiato non fa nulla."""
        if self.catalog is None or self.roll_id is None or not self.can_remove_frames(self.roll_id):
            return  # durante la misura: si rilegge tutto alla fine
        if [f.path for f in self._lost_files()] == self._lost:
            return
        self._resume_failed.discard(self.roll_id)
        self.refresh_frames()
        self._update_missing()
        self._resume_if_needed(self.roll_id)
        self.scansRelinked.emit(self.roll_id)

    def find_scans(self) -> bool:
        """"Find the folder…": cerca le scansioni mancanti nella cartella scelta e nelle sue
        sottocartelle. Trovate tutte e riconosciute: le collega; altrimenti chiede."""
        roll_id = self.roll_id
        if not self.can_remove_frames(roll_id):
            return False
        files = self.catalog.roll_files(roll_id)
        lost = [f for f in files if not f.exists]
        if not lost:  # tornate al loro posto da sole (disco ricollegato)
            self._after_relink(roll_id)
            return True
        # si comincia dalla cartella più vicina che c'è ancora
        start = next((p for p in lost[0].path.parents if p.is_dir()), Path.home())
        while True:
            folder = QFileDialog.getExistingDirectory(self, self.tr("Find the folder of the scans"), str(start))
            if not folder:
                return False
            start = Path(folder)
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                result = search(start, files)
            finally:
                QApplication.restoreOverrideCursor()
            places = result.found
            if result.missing or result.doubtful or result.unchecked:
                dialog = FindScansDialog(self, start, result)
                dialog.exec()
                outcome, places = dialog.outcome, dialog.choice()
                dialog.deleteLater()
                if outcome == ANOTHER:
                    continue
                if outcome != LINK:
                    return False
            break
        try:
            self.catalog.relink(roll_id, places)
        except (CatalogError, OSError, sqlite3.Error) as error:  # tutto o niente: il rullino è com'era
            QMessageBox.warning(self, self.tr("Find the folder"), self.tr(
                "The scans could not be linked and the roll stays as it was: {0}").format(
                    getattr(error, "detail", "") or error))
            return False
        self._after_relink(roll_id)
        if self.job is None:
            self._show_progress(self.tr("1 file linked.") if len(places) == 1 else
                                self.tr("{0} files linked.").format(len(places)), ready=True)
        return True

    def _after_relink(self, roll_id: int) -> None:
        self._resume_failed.discard(roll_id)  # una misura fermata dalle scansioni mancanti può riprendere
        self.show_roll(roll_id)
        self.scansRelinked.emit(roll_id)

    # ------------------------------------------------------------------ due pellicole

    def _update_films(self) -> None:
        """L'avviso sopra il provino se il rullino mostrato sembra contenere due pellicole."""
        self.films = self.catalog.two_films(self.roll_id)
        if self.films is not None:
            text = self.tr("This roll seems to contain two different films: in {0} frames out of {1} the film base "
                           "has a different color. Measured together, the frames take on a color cast. You can split "
                           "them into two rolls.").format(len(self.films.second), len(self.frames))
            self.films_box.text.setText(text)
            self.films_box.setAccessibleName(text)
        self.films_box.setVisible(self.films is not None)

    def ignore_two_films(self) -> None:
        """Il pulsante "Ignore": l'avviso non torna più per questo rullino."""
        self.catalog.ignore_two_films(self.roll_id)
        self._update_films()
        self.sheet.setFocus()

    def split_current_roll(self, confirm: bool = True) -> bool:
        """Divide il rullino mostrato nei due gruppi, dopo la finestra che li fa vedere e
        correggere; poi li rimisura, uno dopo l'altro. Le scansioni non si toccano."""
        roll_id, films = self.roll_id, self.films
        if films is None or not self.can_remove_frames(roll_id):
            return False
        names = list(films.second)
        if confirm:
            title = {r.id: r.name for r in self.catalog.rolls()}[roll_id] or self.tr("Untitled roll")
            dialog = SplitRollDialog(self, (title, self.catalog.unique_name(title)), films,
                                     self.frames, lambda name: self.catalog.thumbnails.image_path(roll_id, name))
            accepted = dialog.exec() == QDialog.Accepted
            names = dialog.second
            dialog.deleteLater()
            if not accepted:
                return False
        try:
            self._next_roll = self.catalog.split_roll(roll_id, names)
        except (CatalogError, sqlite3.Error) as error:  # tutto o niente: il rullino è com'era
            QMessageBox.warning(self, self.tr("Split the Roll"), self.tr(
                "The roll could not be split and stays as it was: {0}").format(getattr(error, "detail", "") or error))
            return False
        self._resume_failed.discard(self._next_roll)
        self.framesRemoved.emit(roll_id, names)
        self.rollAdded.emit(self._next_roll)
        self.reload_rolls(roll_id)  # mostrandolo parte la sua rimisura (`_resume_if_needed`)
        return True

    def can_remove_frames(self, roll_id: int | None) -> bool:
        """Spento durante la misura o la rimisura di quel rullino (come la rotazione)."""
        return (self.catalog is not None and roll_id is not None
                and not (self.job is not None and self.job.roll_id == roll_id))

    def remove_frames(self, roll_id: int | None = None, names: list[str] | None = None,
                      confirm: bool = True) -> bool:
        """Toglie dal catalogo i fotogrammi scelti (tasto destro, Canc sul provino, menu
        File, striscia dello Sviluppo); di partenza la selezione del provino. Ogni fotogramma si
        toglie da solo; il resto del rullino e i suoi livelli non cambiano. Tutti i fotogrammi
        rimasti = si toglie il rullino, con la conferma del rullino (mai un rullino vuoto).
        Le scansioni non si toccano mai."""
        roll_id = self.roll_id if roll_id is None else roll_id
        if names is None:
            names = self.selected_names() if roll_id == self.roll_id else []
        if not names or not self.can_remove_frames(roll_id):
            return False
        frames = {f.name: f for f in self.catalog.frames(roll_id)}
        names = [n for n in dict.fromkeys(names) if n in frames]
        if not names:
            return False
        if len(names) == len(frames):
            return self.remove_roll(roll_id, confirm)
        if confirm and not self._confirm_remove_frames(names):
            return False
        order = list(frames)
        first = order.index(names[0])
        after = [n for n in order[first:] if n not in names] + [n for n in reversed(order[:first]) if n not in names]
        current = self.current_name()
        self.catalog.remove_frames(roll_id, names)
        self.reload_rolls(self.roll_id)  # la busta conta i fotogrammi rimasti; il provino si rifà
        if roll_id == self.roll_id:  # resta il corrente, o il vicino del primo tolto
            self.select_frame(roll_id, current if current not in names else after[0])
        self.framesRemoved.emit(roll_id, names)
        return True

    def _confirm_remove_frames(self, names: list[str]) -> bool:
        if len(names) == 1:
            title = self.tr("Remove Frame")
            question = self.tr("Remove the frame “{0}” from the catalog?").format(names[0])
            note = self.tr("The roll levels were also measured on this frame and stay as they are. "
                           "If it was imported by mistake and should not count, use “Re-measure the "
                           "roll” after removing it.")
        else:
            title = self.tr("Remove Frames")
            question = self.tr("Remove {0} frames from the catalog?").format(len(names))
            note = self.tr("The roll levels were also measured on these frames and stay as they are. "
                           "If they were imported by mistake and should not count, use “Re-measure "
                           "the roll” after removing them.")
        box = QMessageBox(QMessageBox.Question, title, question, QMessageBox.NoButton, self)
        box.setInformativeText(self.tr("Their picks, settings and thumbnails are deleted. "
                                       "Your scans are not touched.") + "\n\n" + note)
        remove = box.addButton(self.tr("Remove"), QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)  # Invio non toglie nulla per sbaglio
        box.exec()
        return box.clickedButton() is remove

    def move(self, step: int) -> None:
        """Fotogramma precedente / successivo tra quelli visibili."""
        rows = [r for r in range(self.sheet.count()) if not self.sheet.item(r).isHidden()]
        if not rows:
            return
        current = self.sheet.currentRow()
        position = rows.index(current) + step if current in rows else 0
        self.sheet.setCurrentRow(rows[max(0, min(len(rows) - 1, position))])

    def select_frame(self, roll_id: int, name: str | None) -> None:
        """Tornando dallo Sviluppo: stesso rullino e stesso fotogramma corrente (selezione sola)."""
        if roll_id != self.roll_id:
            for row in range(self.roll_list.count()):
                if self.roll_list.item(row).data(Qt.UserRole) == roll_id:
                    self.roll_list.setCurrentRow(row)
        for row in range(self.sheet.count()):
            item = self.sheet.item(row)
            if item.data(ROLE_NAME) == name and not item.isHidden():
                self.sheet.setCurrentItem(item)
                self.sheet.select_only_current()
                self.sheet.scrollToItem(item)

    def open_in_develop(self) -> None:
        name = self.current_name()
        if name is not None:
            self.developRequested.emit(self.roll_id, name)

    # ------------------------------------------------------------------ lavoro in background
    # Regole: Annulla chiede conferma e TOGLIE il rullino dal catalogo
    # (mai un rullino a metà); se l'app si chiude durante un import, il rullino resta e l'import
    # riparte da solo quando il rullino si riapre. Se la ripresa fallisce non si ritenta in
    # ciclo: di nuovo solo quando l'utente riseleziona il rullino o riapre l'app.

    # Un rullino appena diviso si rimisura allo stesso modo, tenendo le miniature che ha.

    def _incomplete(self, roll_id: int) -> bool:
        store = self.catalog.thumbnails
        return store.roll_info(roll_id) is None or any(
            store.frame_info(roll_id, f.name) is None for f in self.catalog.frames(roll_id))

    def _scans_back(self, roll_id: int) -> bool:
        """Scansioni che l'ultima misura non aveva trovato e che ora ci sono: senza le loro
        misure non si può rifare la miniatura, e i livelli del rullino non le contano."""
        frames = (self.catalog.thumbnails.measures(roll_id) or {}).get("frames", {})
        return any(f.exists and frames.get(f.name, {}).get("error") == ERR_SCAN_MISSING
                   for f in self.catalog.frames(roll_id))

    def _resume_if_needed(self, roll_id: int) -> None:
        if not self.auto_resume or self.job is not None or roll_id in self._resume_failed:
            return
        if self._incomplete(roll_id):
            divided = self.catalog.thumbnails.needs_remeasure(roll_id)
            self.start_job(roll_id, resuming=not divided, remeasure=divided)
        elif self._scans_back(roll_id):
            self.start_job(roll_id, resuming=False, remeasure=True)

    def _show_progress(self, text: str | None, done: int = 0, total: int = 0, ready: bool = False) -> None:
        """Avanzamento e "Roll ready." (`ready`) nel riquadro fluttuante; errori, pausa e gli altri
        messaggi finali nella barra in alto, dove restano visibili."""
        running = self.job is not None
        if running:
            self.job_plate.set_progress(text or "", done, total)
        elif ready:
            self.job_plate.finish(text or "")
        in_plate = running or ready
        self.progress_label.setText("" if in_plate else text or "")
        self.progress_label.setVisible(bool(text) and not in_plate)
        if not ready:
            self.job_plate.appear(running)
        self._update_remeasure()

    def _update_remeasure(self) -> None:
        """Spento senza rullino mostrato o con una misura in corso (un rullino alla volta, come
        la voce del tasto destro); il suggerimento dice cosa fa e, da spento, perché."""
        what = self.tr("Measure the roll again with the frames it has now: roll levels, frames found "
                       "and thumbnails. Picks, rotations and settings stay.")
        if self.roll_id is None:
            why = self.tr("Select a roll first.")
        elif self.job is not None:
            why = self.tr("A roll is being measured: wait until it is ready.")
        else:
            why = ""
        self.remeasure_button.setEnabled(not why)
        self.remeasure_button.setToolTip(f"{what}\n\n{why}" if why else what)
        if self.roll_id is not None and hasattr(self, "split_button"):
            self.split_button.setEnabled(self.can_remove_frames(self.roll_id))
            self.missing_box.ok.setEnabled(self.can_remove_frames(self.roll_id))
        if hasattr(self, "turn_buttons"):
            self._update_turns()

    def start_job(self, roll_id: int | None, resuming: bool = False, remeasure: bool = False) -> None:
        """Misura il rullino e fa le miniature in background. `remeasure` (dallo Sviluppo,
        misure mancanti o vecchie): come una ripresa, Annulla non toglie il rullino."""
        if roll_id is None or self.job is not None:
            return
        try:
            spec = self.catalog.roll_spec(roll_id)
        except RollSpecError as error:  # es. una scansione spostata dopo l'import
            self._resume_failed.add(roll_id)
            self._show_progress(self.tr("Cannot measure the roll ({0}): {1}").format(error.code, error.detail))
            return
        if not any(f.path.is_file() for f in spec.frames):  # misurare nulla cancellerebbe le misure buone
            self._resume_failed.add(roll_id)
            if roll_id == self.roll_id:
                self._update_missing()
            self._show_progress(self.tr("Cannot measure the roll: its scans are not where they were. Use "
                                        "“Find the folder…” first."))
            return
        settings = {f.name: self.catalog.frame_settings(roll_id, f.name, fallback=True) for f in spec.frames}
        job = self.job = ImportJob(spec, settings, self.catalog.thumbnails, roll_id, self, remeasure=remeasure)
        job.resuming = resuming or remeasure  # Annulla su una ripresa NON toglie il rullino (abort_import)
        self.cancel_button.setToolTip(self.tr("Pause the import: the roll and its picks stay") if job.resuming
                                      else self.tr("Stop the import: the roll is removed from the catalog"))
        count = len(spec.frames)
        prefix = (self.tr("Re-measuring · ") if remeasure else self.tr("Resuming import · ") if resuming else "")
        # ogni segnale porta il suo lavoro: quelli di un lavoro già chiuso si ignorano
        job.progressed.connect(lambda done, total, name: self._job_progress(job, count, done, total, name, prefix))
        job.succeeded.connect(lambda _info: self._job_ended(job, self.tr("Roll ready.")))
        job.failed.connect(lambda error: self._job_ended(
            job, self.tr("The roll could not be measured: {0}").format(warning_text(error)), failed=True))
        job.start()
        text = prefix + self.tr("Measuring the roll… 0 / {0}").format(count)
        self._show_progress(text, 0, 2 * count)
        self.jobStatus.emit(roll_id, text)

    def _job_progress(self, job: ImportJob, count: int, done: int, total: int, name: str, prefix: str) -> None:
        if job is not self.job:
            return
        roll_id = job.roll_id
        if done <= count:
            text = self.tr("Measuring the roll… {0} / {1}").format(done, count)
        else:
            text = self.tr("Making thumbnails… {0} / {1}").format(done - count, count)
            if roll_id == self.roll_id:
                self.refresh_frame(name)
        if roll_id == self.roll_id and done == count:
            self._update_summary()  # livelli del rullino pronti
        self._show_progress(prefix + text, done, total)
        self.jobStatus.emit(roll_id, prefix + text)

    def _job_ended(self, job: ImportJob, text: str, failed: bool = False) -> None:
        if job is not self.job:  # già fermato (Annulla, rullino tolto, finestra chiusa)
            return
        job.wait()
        self.job = None
        self.jobFinished.emit(job.roll_id)
        if failed:
            self._resume_failed.add(job.roll_id)
        if job.roll_id == self.roll_id:
            self.show_roll(job.roll_id)
        self._show_progress(text, ready=not failed)
        if self.roll_id is not None and self.roll_id != job.roll_id:
            self._resume_if_needed(self.roll_id)  # es. un secondo rullino importato nel frattempo
        if self.job is None and self._next_roll is not None:  # l'altra metà di un rullino diviso
            roll_id, self._next_roll = self._next_roll, None
            if roll_id in {r.id for r in self.catalog.rolls()}:
                self._resume_if_needed(roll_id)

    def _stop_job(self) -> None:
        """Ferma il lavoro alla fine del fotogramma in corso e aspetta (pochi secondi)."""
        job, self.job = self.job, None
        if job is not None:
            job.cancel()
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                job.wait()
            finally:
                QApplication.restoreOverrideCursor()
            self.jobFinished.emit(job.roll_id)

    def abort_import(self, confirm: bool = True) -> bool:
        """Annulla: con conferma ferma l'import e toglie il rullino dal catalogo. Su un import
        ripreso (app chiusa a metà) il rullino resta, con le scelte P/X già fatte: il lavoro si
        ferma e riparte quando il rullino si riapre)."""
        if self.job is None:
            return False
        if self.job.remeasure:  # rimisura: il rullino resta com'era, miniature e misure comprese
            if confirm and QMessageBox.question(
                    self, self.tr("Stop Re-measuring"),
                    self.tr("Do you want to stop re-measuring the roll?\n\nThe roll stays as it was: "
                            "picks, rotations and thumbnails are kept."),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False
            roll_id = self.job.roll_id
            self._stop_job()
            self._resume_failed.add(roll_id)  # rullino appena diviso: riparte solo riaprendolo
            self._next_roll = None  # idem per l'altra metà
            if roll_id == self.roll_id:
                self.show_roll(roll_id)
            self._show_progress(self.tr("Re-measuring stopped: the roll is as it was."))
            return True
        if self.job.resuming:
            if confirm and QMessageBox.question(
                    self, self.tr("Stop Import"),
                    self.tr("Do you want to pause the import?\n\nThe roll stays in the catalog with your "
                            "picks. The import resumes when you open the roll again."),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False
            roll_id = self.job.roll_id
            self._stop_job()
            self._resume_failed.add(roll_id)  # niente ripresa subito: solo riaprendo il rullino o l'app
            self._show_progress(self.tr("Import paused: picks are kept. It resumes when you open the roll again."))
            return True
        if confirm and QMessageBox.question(
                self, self.tr("Stop Import"),
                self.tr("Do you really want to stop the import?\n\nThe roll is removed from the catalog. "
                        "Your scans are not touched."),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        roll_id = self.job.roll_id
        self._stop_job()
        self.catalog.remove_roll(roll_id)
        self.roll_id = None
        self.reload_rolls()
        self._show_progress(self.tr("Import stopped: the roll was removed from the catalog."))
        self.rollRemoved.emit(roll_id)
        return True

    def cancel_job(self, wait: bool = False) -> None:
        """Alla chiusura della finestra: si ferma e il rullino resta (riprende al riavvio)."""
        if self.job is not None:
            self.job.cancel()
            if wait:
                self._stop_job()


def _number(value: float, decimals: int) -> str:
    return f"{value:.{decimals}f}"
