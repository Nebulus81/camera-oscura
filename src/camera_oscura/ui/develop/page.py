"""Il modulo Sviluppo (i pannelli ai lati in ui/develop/panels.py e
ui/develop/roll_panel.py).

Disposizione: in alto il fotogramma (etichetta · file · sessione) con lo stato del
fotogramma trovato; al centro l'anteprima con prima/dopo (ui/develop/preview.py); sotto gli
sfondi; in basso la striscia dei fotogrammi.

Nessuna logica di conversione qui: l'anteprima la calcola il motore in background
(ui/develop/preview_job.py → catalog/previews.py → core/render.py) con le **misure salvate**
all'import. Misure mancanti o di una versione vecchia (rullini importati
con una versione vecchia): messaggio e pulsante "Re-measure the roll", che rifà misura e miniature
con il lavoro della Libreria; P/X e rotazioni stanno nel catalogo e restano.

Rotazione: Ruota a sinistra / destra salva la
rotazione nel file del rullino (Catalog.set_frame_settings); poi l'anteprima e la miniatura
del provino si rifanno in background.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAccessible, QAccessibleAnnouncementEvent, QColor, QCursor, QImage, QPainter, QPen, QPixmap, QTransform,
)
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QListWidgetItem,
    QMenu, QMessageBox, QPushButton, QScrollArea, QStyle, QStyleOptionToolButton, QStylePainter,
    QToolButton, QToolTip, QVBoxLayout, QWidget,
)

from camera_oscura.catalog.catalog import PICK, REJECT, UNFLAGGED, Catalog, CatalogError, CatalogFrame
from camera_oscura.catalog.thumbnails import WARN_CROP_NEEDS_REMEASURE, frame_warnings
from camera_oscura.core.export.metadata import MetadataError
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.render import Settings
from camera_oscura.core.roll_batch import MEASURES_VERSION, RollSpecError
from camera_oscura.core.controls import GEOMETRY_SLIDERS
from camera_oscura.core.geometry import FrameDetection, ManualCrop, automatic_crop, plan_geometry
from camera_oscura.core.raw_io import scan_size
from camera_oscura.core.settings_io import (
    SettingsError, conversion_dict, settings_to_dict, without_conversion_sliders,
)
from camera_oscura.ui.develop.crop_lines import LINE_KEY, LINES_KEY, TURN_KEY, stored_line, stored_lines, stored_turns
from camera_oscura.ui.develop.crop_view import CropView
from camera_oscura.ui.develop.filmstrip import Filmstrip
from camera_oscura.ui.develop.panels import EDIT_ADJUSTMENT, EDIT_GEOMETRY, DevelopPanel, apply_edit
from camera_oscura.ui.develop.preview import (
    BACKGROUNDS, DEFAULT_BACKGROUND, ZOOM_LEVELS, PreviewView, to_qimage, zoom_label,
)
from camera_oscura.ui.develop.preview_job import (
    COMPARE_BEFORE, COMPARE_NEGATIVE, COMPARE_NONE, PreviewJob, PreviewRequest, PreviewResult,
)
from camera_oscura.ui.develop.roll_panel import RollPanel, date_formats
from camera_oscura.ui.library.contact_sheet import ROLE_EDITED, ROLE_LABEL, ROLE_NAME, ROLE_PICK, ROLE_WARN
from camera_oscura.ui.library.page import (
    JOB_PLATE_READY_MS, JobPlate, build_frame_menu, bulleted, roll_edits, sheet_pixmap, show_in_folder, warning_text,
    warning_texts,
)
from camera_oscura.ui import motion
from camera_oscura.ui.keys import native_keys
from camera_oscura.ui.prefs import pref_bool
from camera_oscura.ui.themes.theme import keyboard_focus
from camera_oscura.ui.widgets.elided import ElidedLabel, FitCombo, SideZone
from camera_oscura.ui.widgets.segments import segmented
from camera_oscura.ui.widgets.side_panel import LEFT, RIGHT, SidePanel, SideSplitter

BACKGROUND_KEY = "develop/background"
MEMORY_FRAMES = 8  # anteprime tenute in memoria (positivo + negativo, circa 10 MB l'una)
PREFETCH_DELAY_MS = 250  # fermi su un fotogramma da tanto: si preparano i vicini
SAVE_DELAY_MS = 400  # impostazioni salvate nel catalogo dopo l'ultima modifica
FINAL_DELAY_MS = 300  # cursore fermo da tanto: dopo le bozze, l'anteprima intera
# Miniature del provino rimaste da rifare (altri fotogrammi, cambio di profilo, anteprima presa
# dalla memoria): dopo questa pausa. Quella del fotogramma mostrato si ricava dall'anteprima
# intera appena calcolata (FINAL_DELAY_MS dopo l'ultimo movimento).
THUMB_DELAY_MS = 400
OTHERS_DELAY_MS = 1500  # miniature in sospeso degli altri rullini: dopo l'avvio e il lavoro in corso
# Pannelli laterali: (partenza, minimo, massimo) in px e chiavi
# delle preferenze (larghezza e aperto / chiuso)
LEFT_WIDTHS, RIGHT_WIDTHS = (300, 260, 420), (320, 290, 440)
# Menu "Roll": largo quanto il nome scelto fino a qui (circa i 40 caratteri del limite), poi "…"
ROLL_MENU_MAX = 320
LEFT_KEY, RIGHT_KEY = "develop/panels/left", "develop/panels/right"
QWIDGETSIZE_MAX = (1 << 24) - 1  # massimo di Qt: larghezza non fermata
HOVER_MARGIN = 6  # px attorno a N | P e B | A in cui il mouse conta ancora come "dentro"
VIEW_BAR_KEY = "develop/view_bar"  # pannellino della vista mostrato (T, View, Impostazioni)
HISTORY_STEPS = 100  # Ctrl+Z: passi tenuti per fotogramma
HISTORY_MERGE_S = 1.0  # movimenti dello stesso cursore più vicini di così = un solo passo


@dataclass(frozen=True)
class FrameDataStep:
    """Un passo di Ctrl+Z sui dati propri del fotogramma: com'erano prima. Le
    impostazioni dei pannelli sono un passo `Settings`; tutti e due nella stessa storia."""
    own: dict


@dataclass(eq=False)
class PasteStep:
    """Un passo di Ctrl+Z su "Paste crop": per ogni fotogramma il ritaglio di prima e quello
    incollato. È UN oggetto solo nella storia di tutti quei fotogrammi: si annulla intero da
    qualunque di loro."""
    crops: dict[str, tuple[ManualCrop | None, ManualCrop | None]]


def _without_paste(step, name: str, before: ManualCrop | None, after: ManualCrop | None):
    """Un passo fatto DOPO un incolla ormai annullato: non deve rimettere il ritaglio incollato."""
    if isinstance(step, Settings) and step.geometry.manual_crop == after:
        return replace(step, geometry=replace(step.geometry, manual_crop=before))
    if isinstance(step, PasteStep) and name in step.crops and step.crops[name][0] == after:
        step.crops[name] = (before, step.crops[name][1])
    return step


class NotePlate(JobPlate):
    """L'esito di "Paste crop": come "Roll ready." della Libreria, appena sopra la barra in basso
    (`bar_top`: dove comincia); esce da solo, più tardi se il testo è lungo. Non ferma il mouse."""

    def __init__(self, preview: QWidget, bar_top) -> None:
        super().__init__(preview)
        self.bar_top = bar_top
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def say(self, text: str) -> None:
        self.ready_timer.setInterval(min(NOTE_MAX_MS, max(JOB_PLATE_READY_MS, NOTE_MS_PER_CHAR * len(text))))
        self.finish(text)
        QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(self, text))  # senza focus: letto a voce

    def place(self, lift: float = 0.0) -> None:
        text = self.label.fontMetrics().horizontalAdvance(self.label.text()) + 4
        self.label.setFixedWidth(max(1, min(text, NOTE_WIDTH, self.parentWidget().width() - 60)))
        self.label.setFixedHeight(self.label.heightForWidth(self.label.width()))
        self.adjustSize()
        self.move((self.parentWidget().width() - self.width()) // 2,
                  self.bar_top() - self.height() - NOTE_GAP + round(lift))
        self.raise_()

    def _make_room(self, height: int) -> None:
        pass


# Ritagliando si mostra la scansione intera: un ritaglio grande quanto lei tiene accese
# prospettiva e curvatura come nel ritaglio vero
WHOLE_SCAN = ManualCrop(0.5, 0.5, 1.0, 1.0)
WHOLE_SIDE = 0.999  # un ritaglio automatico più grande di così è la scansione intera
SAME_SHAPE = 0.01  # copia del ritaglio: proporzioni delle scansioni uguali entro l'1%
NOTE_GAP, NOTE_WIDTH = 8, 520  # riquadro dell'esito: px sopra la barra, larghezza massima del testo
NOTE_MS_PER_CHAR, NOTE_MAX_MS = 60, 10000  # quanto resta: il tempo di leggerlo
SKIPPED_SHOWN = 5  # nomi delle foto saltate scritti nell'esito, poi "…"
OPTIMIZED_KEY = "develop/optimized"
  # anteprima ottimizzata (2560 px) o a piena risoluzione
STRIP_FILTER_KEY = "develop/strip_filter"  # striscia: tutti / non scartati / scelti
STRIP_ALL, STRIP_UNREJECTED, STRIP_PICKED = "all", "unrejected", "picked"
STRIP_FILTERS = (STRIP_ALL, STRIP_UNREJECTED, STRIP_PICKED)

TIP_DELAY_MS = 1500  # confronti: la spiegazione dopo 1,5 s di mouse fermo
SLIDER_GEOMETRY = {s.parameter.id for s in GEOMETRY_SLIDERS}  # angolo, margine: bozza mentre si trascinano


def stored_optimized(prefs: QSettings) -> bool:
    """"Optimized preview": di partenza accesa (valore rovinato = accesa)."""
    return pref_bool(prefs, OPTIMIZED_KEY, True)


def stored_view_bar(prefs: QSettings) -> bool:
    """Il pannellino della vista è mostrato? (di partenza sì; valore rovinato = sì)"""
    return pref_bool(prefs, VIEW_BAR_KEY, True)


class CompareButton(QToolButton):
    """Confronto compatto: "N | P" / "B | A"; con il mouse sopra o il focus da
    tastiera la scritta intera ("Negative | Positive"). La spiegazione compare dopo 1,5 s."""

    def __init__(self, short: str, full: str, tip: str, parent=None) -> None:
        super().__init__(parent)
        self.short, self.full, self.tip = short, full, tip
        self.setObjectName("compareButton")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(full)
        self.setAccessibleDescription(tip)
        self.setText(short)
        self._animation = None
        self.tip_timer = QTimer(self, singleShot=True, interval=TIP_DELAY_MS)
        self.tip_timer.timeout.connect(self._show_tip)

    def width_for(self, text: str) -> int:
        """Larghezza con quella scritta, senza cambiarla (cambiarla dentro un sizeHint farebbe
        ricalcolare il layout all'infinito). Calcolata come il sizeHint di QToolButton, dalla sola
        scritta chiesta: non dipende da quella mostrata in quel momento."""
        self.ensurePolished()  # caratteri e margini del foglio di stile
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = text
        metrics = self.fontMetrics()
        size = metrics.size(Qt.TextShowMnemonic, text)
        size.setWidth(size.width() + 2 * metrics.horizontalAdvance(" "))
        option.rect.setSize(size)
        return self.style().sizeFromContents(QStyle.CT_ToolButton, option, size, self).width()

    def paintEvent(self, _event) -> None:
        """La scritta sta FERMA dove starà a movimento finito e il pulsante la scopre verso
        destra. Centrata nella larghezza del momento (come fa Qt) scorreva mentre il pulsante
        cresceva: con la scala di Windows al 150% a passi irregolari (1, 1, 1, 0 pixel fisici,
        il bordo 2, 1, 2, 1), che a fine animazione sembrano un tremolio)."""
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        painter = QStylePainter(self)
        option.text = ""
        painter.drawComplexControl(QStyle.CC_ToolButton, option)
        option.text = self.text()
        option.rect = QRect(0, 0, self.width_for(self.text()), self.height())
        painter.drawControl(QStyle.CE_ToolButtonLabel, option)

    def extra_width(self) -> int:
        """Quanto è più largo della versione compatta in questo momento (anche a metà animazione)."""
        width = self.maximumWidth() if self.maximumWidth() < QWIDGETSIZE_MAX else self.sizeHint().width()
        return max(0, width - self.width_for(self.short))

    def expand(self, full: bool) -> None:
        """Si allarga (scritta intera) o torna compatto, con la larghezza che scorre (EXPAND_MS).

        UNA animazione per pulsante: se ne parte un'altra (entrata e uscita rapide) la precedente
        si ferma e la nuova riparte dalla larghezza attuale. Il minimo e il massimo non si
        liberano mai: prima, liberandoli, il layout portava il pulsante per un istante alla
        larghezza piena prima del primo passo dell'animazione (uno "schianto" e un ping-pong
        visibili). Si allarga solo verso destra: il bordo
        sinistro dipende dai pulsanti alla sua sinistra, che cambiano solo se il mouse è su di
        loro (regola di CompareRow)."""
        text = self.full if full else self.short
        if self.text() == text:
            return
        self.setFixedWidth(self.width_for(self.text()) if self.maximumWidth() >= QWIDGETSIZE_MAX
                           else self.maximumWidth())  # ferma la larghezza PRIMA della scritta nuova
        start = self.maximumWidth()
        end = self.width_for(text)
        self.setText(text)
        motion.stop(self._animation)

        def step(width: float) -> None:
            # valori interi e sempre nello stesso verso: nessun avanti e indietro, a qualunque scala
            self.setFixedWidth(round(width))
            plate = self._row().parentWidget() if self._row() is not None else None
            if isinstance(plate, ViewPlate):
                plate.refit()  # pannellino allargato SUBITO: la fila non si schiaccia neanche per un passo

        self._animation = motion.animate(start, end, motion.EXPAND_MS, step)

    def _show_tip(self) -> None:
        if self.underMouse():
            QToolTip.showText(self.mapToGlobal(QPoint(0, self.height() + 4)), self.tip, self)

    def _row(self):
        parent = self.parentWidget()
        return parent if isinstance(parent, CompareRow) else None

    def enterEvent(self, event) -> None:
        row = self._row()
        if row is not None and row.frozen:  # pannellino in movimento: nessun hover
            super().enterEvent(event)
            return
        if row is not None:
            row.inside = True  # dentro un pulsante = dentro la fila
        self.expand(True)
        self.tip_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.tip_timer.stop()
        QToolTip.hideText()
        row = self._row()
        if row is None and not self.hasFocus():  # da solo (senza fila): si ricompatta uscendo
            self.expand(False)
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:
        self.expand(True)
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        row = self._row()
        if row is not None:
            row.settle()
        elif not self.underMouse():
            self.expand(False)
        super().focusOutEvent(event)

    def event(self, event) -> bool:
        if event.type() == QEvent.ToolTip:  # niente suggerimento immediato di Qt: quello ritardato
            return True
        return super().event(event)


class CompareRow(QWidget):
    """I pulsanti di confronto, senza spazio riservato (il
    pannellino si stringe attorno ai suoi elementi).

    Regola contro il tremolio: un pulsante si allarga quando il
    mouse ci entra, ma si ricompatta solo quando il mouse esce da TUTTA la fila (e nessuno dei due
    ha il focus). Così il pulsante sotto il mouse non si sposta mai: si allarga verso destra, e i
    pulsanti alla sua sinistra cambiano solo se il mouse è passato su di loro. Mentre il mouse è
    dentro, la fila può solo crescere: non può "scappare" da sotto il mouse e rientrare."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(6)
        self.buttons: list[CompareButton] = []
        self.inside = False  # mouse dentro la fila (Enter / Leave della fila, non dei pulsanti)
        self.frozen = False  # il pannellino si muove (si apre o si chiude): niente hover
        # Uscendo, la fila si ricompatta solo quando il mouse è a più di HOVER_MARGIN px: sul
        # bordo non si ricompatta e riallarga
        self._leave_timer = QTimer(self, interval=60)
        self._leave_timer.timeout.connect(self._check_leave)

    def add(self, button: CompareButton) -> None:
        self.row.addWidget(button)
        self.buttons.append(button)

    def extra_width(self) -> int:
        """Quanto è più larga della versione compatta adesso."""
        return sum(b.extra_width() for b in self.buttons)

    def expand_room(self) -> int:
        """Quanto cresce con tutte e due le scritte intere."""
        return sum(b.width_for(b.full) - b.width_for(b.short) for b in self.buttons)

    def settle(self) -> None:
        """Mouse fuori dalla fila e nessun focus: tutti compatti."""
        if self.frozen:
            return
        if not self.inside and not any(b.hasFocus() for b in self.buttons):
            for button in self.buttons:
                button.expand(False)

    def enterEvent(self, event) -> None:
        if not self.frozen:
            self.inside = True
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if not self.frozen:
            self.inside = False
            self._check_leave()
        super().leaveEvent(event)

    def _check_leave(self) -> None:
        if self.inside:
            self._leave_timer.stop()
            return
        near = self.rect().adjusted(-HOVER_MARGIN, -HOVER_MARGIN, HOVER_MARGIN, HOVER_MARGIN)
        if self.isVisible() and near.contains(self.mapFromGlobal(QCursor.pos())):
            self._leave_timer.start()  # ancora vicino: si ricontrolla
            return
        self._leave_timer.stop()
        self.settle()


class ViewPlate(QFrame):
    """Il pannellino della vista (Fit, sfondi, N | P, B | A) che fluttua in basso sopra lo
    sfondo dell'anteprima. Largo quanto i suoi elementi; quando N | P e B | A si allargano cresce verso
    destra con loro, con il bordo sinistro fermo (`compact_width`: il centro si calcola sempre
    sulla misura compatta). Poco spazio (`fit`): prima via "Optimized preview", poi anche "Background";
    l'anteprima lo appoggia allora a sinistra. Si può nascondere (T, View, Impostazioni)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("plate")
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(10, 4, 10, 4)
        self.row.setSpacing(4)
        self.labels: list[QWidget] = []  # spariscono nel pannellino stretto
        self.optional: list[QWidget] = []  # spariscono per primi ("Optimized preview")
        self.compare_row: CompareRow | None = None
        self.compact = False
        self.placer = None  # funzione dell'anteprima che lo rimette al suo posto (set_toolbar)
        self.on_show = None  # misure che dipendono dal foglio di stile

    def showEvent(self, event) -> None:
        if self.on_show is not None:
            self.on_show()
        super().showEvent(event)

    def refit(self) -> None:
        """Misura nuova subito (a ogni passo dell'animazione dei confronti): prima la fila e il
        pannellino si ricalcolavano uno dopo l'altro, e per un passo la fila si schiacciava con
        B | A spostato a sinistra sotto il mouse."""
        layouts = [self.row] + ([self.compare_row.row] if self.compare_row is not None else [])
        for layout in layouts:
            layout.invalidate()
        if self.compare_row is not None:
            self.compare_row.updateGeometry()  # la misura della fila in cache nel pannellino è vecchia
        if self.placer is not None:
            self.placer()
        for layout in layouts:
            layout.activate()

    def compact_width(self) -> int:
        """Larghezza con i confronti compatti (anche mentre si allargano): da qui il centro."""
        extra = self.compare_row.extra_width() if self.compare_row is not None else 0
        return self.sizeHint().width() - extra

    def expand_room(self) -> int:
        return self.compare_row.expand_room() if self.compare_row is not None else 0

    def _width_of(self, widgets) -> int:
        return sum(w.sizeHint().width() + self.row.spacing() for w in widgets)

    def fit(self, room: int) -> None:
        """Si adatta allo spazio (con i confronti allargati compresi): tutto; senza "Optimized
        preview" (resta nelle Impostazioni › Develop); stretto, anche senza "Background" e
        appoggiato a sinistra (`compact`). Mai cambiare stato per misurare: le misure delle parti
        nascoste si aggiungono."""
        hidden = [w for w in self.optional + self.labels if w.isHidden()]
        full = self.compact_width() + self._width_of(hidden) + self.expand_room()
        drop_optional = full > room
        compact = full - self._width_of(self.optional) > room
        for widget in self.optional:
            widget.setVisible(not drop_optional)
        for widget in self.labels:
            widget.setVisible(not compact)
        self.compact = compact

class Swatch(QAbstractButton):
    """Un campione di sfondo: cerchio del colore, anello arancione se scelto (non solo il
    colore: anche lo spessore), bordo del focus da tastiera."""

    def __init__(self, color: str, name: str, parent=None) -> None:
        super().__init__(parent)
        self.color = QColor(color)
        self.accent = QColor("#e8913c")
        self.line = QColor("#3a342b")
        self.setCheckable(True)
        self.setFixedSize(26, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(name)
        self.setToolTip(name)

    def sizeHint(self) -> QSize:
        return QSize(26, 26)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        circle = QRectF(5, 5, 16, 16)
        p.setPen(QPen(self.line, 1))
        p.setBrush(self.color)
        p.drawEllipse(circle)
        if self.isChecked():
            p.setPen(QPen(self.accent, 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(circle.adjusted(-3, -3, 3, 3))
        if keyboard_focus(self):
            p.setPen(QPen(self.accent, 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(0.5, 0.5, 25, 25), 5, 5)


class DevelopPage(QWidget):
    remeasureRequested = Signal(int)  # rullino: misura e miniature di nuovo (lavoro della Libreria)
    cancelMeasureRequested = Signal(int)  # rullino: ferma la misura in corso (con la conferma della Libreria)
    thumbnailChanged = Signal(int, str)  # rullino, fotogramma: miniatura rifatta (rotazione)
    removeFramesRequested = Signal(int, list)  # rullino, fotogrammi: "Remove Frame…" dalla striscia
    viewBarRequested = Signal(bool)  # freccina del pannellino o linguetta: come T (la finestra salva)

    def __init__(self, catalog: Catalog | None, settings: QSettings, parent=None) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.settings = settings
        self.roll_id: int | None = None
        self.name: str | None = None
        self.frames: dict[str, CatalogFrame] = {}
        # Misure in corso (dalla Libreria), per rullino: quel rullino non si sviluppa finché non
        # finiscono, gli altri sì (lo stato non può essere uno solo)
        self.measuring: dict[int, str] = {}
        # Fotogrammi ruotati o modificati: miniatura da rifare, per rullino (si rifanno con le
        # code di quel rullino; tornando su un rullino lasciato, ripartono)
        self._stale: dict[int, set[str]] = {}
        # Miniature girate sul posto mentre il lavoro in background ne scriveva: il suo prossimo
        # risultato per loro non vale (può aver scritto tra due rotazioni)
        self._turned: set[tuple[int, str]] = set()
        self.last_frame: dict[int, str] = {}
        # Il menu dei rullini sta nella testata e vale per la pagina mostrata: la finestra dice
        # quale rullino mostrare (None = quello dello Sviluppo)
        self.picker_roll = None
        self._crops: dict[str, ManualCrop] = {}  # ritagli a mano del rullino (avvisi della striscia)
        self._edits: dict[str, list[str]] = {}  # fotogrammi modificati del rullino (segno sulla striscia)  # ultimo fotogramma guardato per rullino (menu "Roll:")
        self.job = PreviewJob(catalog.previews if catalog is not None else None, self)
        self.job.finished.connect(self._show_result)
        self.job.thumbnailsMade.connect(self._thumbnails_made)
        self.job.prefetched.connect(self._prefetched)
        # Ultime anteprime calcolate (chiave: fotogramma + impostazioni + misure): circa 10 MB
        # l'una, MEMORY_FRAMES in tutto. Fermi su un fotogramma, i vicini si preparano dopo
        # PREFETCH_DELAY_MS.
        self.memory: OrderedDict[str, tuple[QImage, QImage | None]] = OrderedDict()
        self.stopped = False  # finestra chiusa (stop)
        self.prefetch_timer = QTimer(self, singleShot=True, interval=PREFETCH_DELAY_MS)
        self.prefetch_timer.timeout.connect(self._prefetch)
        self.job.busy.connect(lambda busy: self.preview.set_busy(busy))
        self.job.busy.connect(self._job_idle)

        # Impostazioni del fotogramma mostrato: quelle che i pannelli modificano. Si
        # salvano nel catalogo SAVE_DELAY_MS dopo l'ultima modifica (non a ogni movimento del
        # cursore) e sempre prima di cambiare fotogramma, rullino o chiudere.
        self.edit: Settings | None = None
        self.edit_key: tuple[int, str] | None = None  # (rullino, fotogramma) di self.edit
        self.edit_error: SettingsError | None = None  # impostazioni salvate illeggibili
        self.dirty = False
        self.save_timer = QTimer(self, singleShot=True, interval=SAVE_DELAY_MS)
        self.save_timer.timeout.connect(self.flush_save)
        self.final_timer = QTimer(self, singleShot=True, interval=FINAL_DELAY_MS)
        self.final_timer.timeout.connect(lambda: self._request_preview(keep=True))
        self.thumb_timer = QTimer(self, singleShot=True, interval=THUMB_DELAY_MS)
        self.thumb_timer.timeout.connect(self._refresh_thumbnails)
        # Miniature in sospeso degli ALTRI rullini: anche dopo un riavvio senza aprire lo
        # Sviluppo. Rullini che non hanno fatto progressi: non si riprovano in questa sessione
        self.others_timer = QTimer(self, singleShot=True, interval=OTHERS_DELAY_MS)
        self.others_timer.timeout.connect(self.refresh_other_thumbnails)
        self._others_gave_up: set[int] = set()
        self._others_sent: dict[int, frozenset] = {}  # rullino -> ultimo insieme di nomi inviato
        self._roll_cache: tuple | None = None  # (rullino, file del rullino, misure, chiave): vedi _roll_inputs
        # Confronto: di partenza solo il positivo; `\` alterna tutta l'anteprima tra
        # "dopo" e "prima"
        self.compare = COMPARE_NONE
        self.before_view = False
        self.optimized = stored_optimized(settings)  # "Optimized preview"
        # Ctrl+Z / Ctrl+Y: impostazioni di prima e di dopo per fotogramma, in memoria
        self._undo: dict[tuple[int, str], list[Settings]] = {}
        self._redo: dict[tuple[int, str], list[Settings]] = {}
        self._last_step: tuple | None = None
        self.copied_crop: tuple[ManualCrop, tuple[int, int]] | None = None  # "Copy crop": ritaglio, misura della scansione

        col = QHBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.roll_panel = RollPanel()
        self.roll_panel.metadataEdited.connect(self._metadata_edited)
        self.roll_panel.frameMetadataEdited.connect(self._frame_metadata_edited)
        self.roll_panel.set_formats(*date_formats(settings))
        self.roll_panel.profileChosen.connect(self._profile_chosen)
        center = QFrame()
        center.setObjectName("developCenter")
        center_col = QVBoxLayout(center)
        center_col.setContentsMargins(0, 0, 0, 0)
        center_col.setSpacing(0)
        self.devbar = self._build_devbar()
        center_col.addWidget(self.devbar)
        self.preview = PreviewView()
        self.preview.action_button.clicked.connect(self._action)
        center_col.addWidget(self.preview, 1)
        self.plate = self._build_pvbar()
        self.preview.set_toolbar(self.plate)
        self.preview.zoomChanged.connect(lambda _zoomed: self._show_zoom())
        self.cropping = False  # si sta ritagliando a mano (crop_view davanti all'anteprima)
        self.crop_view = CropView(self.preview)
        self.crop_view.finished.connect(self.end_crop)
        self.crop_view.set_lines(stored_lines(self.settings), stored_line(self.settings))
        self.crop_view.line_turns = stored_turns(self.settings)
        self.crop_view.lineTurned.connect(lambda key, turn: self.settings.setValue(TURN_KEY.format(key), turn))
        self.crop_view.lineChosen.connect(lambda key: self.settings.setValue(LINE_KEY, key))
        self.note = NotePlate(self.preview, self._bar_top)

        self.filmstrip = Filmstrip()
        self.filmstrip.currentItemChanged.connect(self._strip_changed)
        self.filmstrip.customContextMenuRequested.connect(self._strip_menu)
        center_col.addWidget(self.filmstrip)
        right = QWidget()
        right_col = QVBoxLayout(right)
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)
        self.banner = QFrame()  # impostazioni salvate illeggibili
        self.banner.setObjectName("settingsBanner")
        banner_col = QVBoxLayout(self.banner)
        banner_col.setContentsMargins(12, 10, 12, 10)
        self.banner_text = QLabel()
        self.banner_text.setObjectName("fieldError")
        self.banner_text.setWordWrap(True)
        banner_col.addWidget(self.banner_text)
        self.banner_button = QPushButton(self.tr("Start again from defaults"))
        self.banner_button.clicked.connect(lambda: self.reset_settings())
        banner_col.addWidget(self.banner_button)
        self.banner.hide()
        right_col.addWidget(self.banner)
        self.panel = DevelopPanel(self.settings)
        self.panel.edited.connect(self._edited)
        self.panel.rotateRequested.connect(self.rotate)
        self.panel.cropRequested.connect(lambda on: self.start_crop() if on else self.end_crop(True))
        self.panel.rulerRequested.connect(self._ruler)
        self.panel.copyCropRequested.connect(self.copy_crop)
        self.panel.pasteCropRequested.connect(self.paste_selected)
        self.panel.pasteMenuRequested.connect(self._show_paste_menu)
        self.panel.automaticRequested.connect(self.automatic_crop)
        self.filmstrip.itemSelectionChanged.connect(self._show_paste)
        self._show_paste()
        self.panel.remeasureRequested.connect(self.remeasure)
        self.crop_view.rulerChanged.connect(self.panel.set_ruler)
        self.crop_view.changed.connect(
            lambda: self.panel.geometry_sliders["angle"].set_value(self.crop_view.shown_angle()))
        self.crop_view.changed.connect(self._show_automatic)
        right_col.addWidget(self.panel)
        # Pannelli chiudibili e ridimensionabili: Dati 260–420 px, Regolazioni 290–440
        self.left_panel = SidePanel(LEFT_KEY, self.tr("Data"), LEFT, self.roll_panel, settings, *LEFT_WIDTHS)
        self.right_panel = SidePanel(RIGHT_KEY, self.tr("Adjustments"), RIGHT, right, settings, *RIGHT_WIDTHS)
        self.splitter = SideSplitter(self.left_panel, center, self.right_panel)
        col.addWidget(self.splitter)
        self._show_nothing()

    # ------------------------------------------------------------------ costruzione
    def _build_devbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("devbar")
        bar.setFixedHeight(44)
        row = QHBoxLayout(bar)
        row.setContentsMargins(18, 0, 16, 0)
        row.setSpacing(12)
        # Menu dei rullini: sta al centro di questa barra (e nella stessa posizione nella Libreria:
        # la finestra lo sposta in `roll_slot` della pagina mostrata). Larghezza fissa in caratteri,
        # non dal nome più lungo: il centro resta stretto e i pannelli entrano sempre interi.
        self.roll_combo = FitCombo(ROLL_MENU_MAX)  # largo quanto il nome, poi "…"
        self.roll_combo.setAccessibleName(self.tr("Roll"))
        self.roll_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.roll_combo.setMinimumContentsLength(12)
        self.roll_combo.activated.connect(self._roll_chosen)
        self.title = ElidedLabel(minimum=40)  # nome lungo: "…", il testo intero nel suggerimento
        self.title.setObjectName("devTitle")
        # Avvisi: testi subito al passaggio del mouse, il clic apre il riquadro (come il "!"
        # della Libreria)
        self.chip = QToolButton()
        self.chip.setObjectName("chipMuted")
        self.chip.setFixedHeight(22)
        self.chip.setCursor(Qt.PointingHandCursor)
        self.chip.clicked.connect(self._open_warnings)
        self.chip.installEventFilter(self)
        # Riquadro DENTRO la pagina, non una finestra Qt.Popup: il popup catturava mouse e
        # tastiera e l'app restava bloccata). Si chiude con un clic fuori
        # o con Esc (filtro sull'app attivo solo mentre è aperto).
        self.warnings_popup = QLabel(self)
        self.warnings_popup.setObjectName("warnPopup")
        self.warnings_popup.setWordWrap(True)
        self.warnings_popup.setMaximumWidth(460)
        self.warnings_popup.hide()
        # Tre zone: sinistra (fotogramma e avvisi) e destra (filtro della striscia) con lo stesso
        # fattore di crescita, così il menu del rullino sta al centro finché c'è posto
        left, right = SideZone(), SideZone()
        left_row, right_row = QHBoxLayout(left), QHBoxLayout(right)
        for zone_row in (left_row, right_row):
            zone_row.setContentsMargins(0, 0, 0, 0)
            zone_row.setSpacing(12)
        left_row.addWidget(self.title)
        left_row.addWidget(self.chip)
        left_row.addStretch(1)
        self.roll_slot = QHBoxLayout()
        self.roll_slot.setContentsMargins(0, 0, 0, 0)
        row.addWidget(left, 1)
        row.addLayout(self.roll_slot)
        row.addWidget(right, 1)
        right_row.addStretch(1)
        # Filtro della striscia
        strip_label = ElidedLabel(self.tr("Filmstrip"))  # con poco posto si accorcia e sparisce
        strip_label.setObjectName("muted")
        self.strip_combo = QComboBox()
        self.strip_combo.setAccessibleName(self.tr("Frames shown in the filmstrip"))
        for key, text in ((STRIP_ALL, self.tr("All frames")), (STRIP_UNREJECTED, self.tr("Not rejected")),
                          (STRIP_PICKED, self.tr("Picked only"))):
            self.strip_combo.addItem(text, key)
        saved = self.settings.value(STRIP_FILTER_KEY, STRIP_ALL)
        self.strip_filter = saved if saved in STRIP_FILTERS else STRIP_ALL
        self.strip_combo.setCurrentIndex(self.strip_combo.findData(self.strip_filter))
        self.strip_combo.activated.connect(lambda i: self.set_strip_filter(self.strip_combo.itemData(i)))
        self.strip_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.strip_combo.setMinimumContentsLength(9)
        right_row.addWidget(strip_label)
        right_row.addWidget(self.strip_combo)
        return bar

    def _build_pvbar(self) -> ViewPlate:
        """Il pannellino dei comandi di vista: Fit, sfondi e i
        confronti compatti, sopra lo sfondo dell'anteprima, centrato in basso."""
        plate = ViewPlate()
        row = plate.row

        def rule() -> QFrame:
            line = QFrame()
            line.setObjectName("titleRule")
            line.setFixedSize(1, 18)
            return line

        # Fit | 100% e il menu dei livelli (come in
        # Lightroom; prima "Fit | 1:1"): Z alterna Fit e l'ultimo livello, Ctrl + rotellina passa
        # da un livello all'altro sul punto del mouse, trascinando si sposta la foto
        zoom_box, self.zoom_group = segmented([self.tr("Fit"), "100%"], self)
        # larghezze fisse: "Fit" la sua, l'altro quella del livello più lungo ("1600%"), così il
        # pannellino non cambia misura cambiando livello e resta intero dove lo era prima
        # (misurate quando il pannellino si mostra: il foglio di stile del tema arriva dopo la
        # costruzione, e misurate prima "Fit" diventerebbe "…")
        plate.on_show = self._size_zoom_buttons
        self.zoom_group.button(0).setToolTip(self.tr("The whole frame fits the preview area (Z)"))
        self.zoom_group.button(1).setToolTip(native_keys(self.tr(
            "100% = one pixel of the preview on one pixel of the screen (Z: Fit and the last level). "
            "Ctrl + wheel zooms where the mouse is; drag to move the photo.")))
        self.zoom_group.idClicked.connect(
            lambda i: self.preview.set_level(None if i == 0 else self.preview.last_level))
        self.zoom_menu_button = QToolButton()
        self.zoom_menu_button.setObjectName("zoomMenuButton")
        self.zoom_menu_button.setArrowType(Qt.DownArrow)
        self.zoom_menu_button.setPopupMode(QToolButton.InstantPopup)
        self.zoom_menu_button.setFixedSize(16, 22)
        self.zoom_menu_button.setCursor(Qt.PointingHandCursor)
        self.zoom_menu_button.setToolTip(self.tr("Zoom level"))
        self.zoom_menu_button.setAccessibleName(self.tr("Zoom level"))
        self.zoom_menu = QMenu(self.zoom_menu_button)
        self.zoom_actions = {}
        for level in (None, *ZOOM_LEVELS):
            action = self.zoom_menu.addAction(self.tr("Fit") if level is None else zoom_label(level))
            action.setCheckable(True)
            action.triggered.connect(lambda _on=False, x=level: self.preview.set_level(x))
            self.zoom_actions[level] = action
        self.zoom_menu.aboutToShow.connect(self._show_zoom)
        self.zoom_menu_button.setMenu(self.zoom_menu)
        label = QLabel(self.tr("Background"))
        label.setObjectName("muted")
        row.addWidget(zoom_box)
        row.addWidget(self.zoom_menu_button)
        row.addSpacing(6)
        row.addWidget(rule())
        row.addSpacing(6)
        row.addWidget(label)
        row.addSpacing(2)
        plate.labels = [label]
        self.backgrounds = QButtonGroup(self)
        self.backgrounds.setExclusive(True)
        names = {"white": self.tr("Paper white"), "light": self.tr("Light grey"), "mid": self.tr("Mid grey"),
                 "dark": self.tr("Dark grey"), "black": self.tr("Black")}
        for index, (key, _name, color) in enumerate(BACKGROUNDS):
            swatch = Swatch(color, self.tr("Background: {0}").format(names[key]))
            swatch.setProperty("backgroundId", key)
            self.backgrounds.addButton(swatch, index)
            row.addWidget(swatch)
        self.backgrounds.idClicked.connect(self._background_chosen)
        saved = self.settings.value(BACKGROUND_KEY, DEFAULT_BACKGROUND)
        ids = [b[0] for b in BACKGROUNDS]
        self.set_background(saved if saved in ids else DEFAULT_BACKGROUND, save=False)
        row.addSpacing(10)  # un po' più di stacco tra il pallino nero e N | P
        row.addWidget(rule())
        row.addSpacing(10)
        # Confronti (compatti, nel pannellino): un clic
        # accende, un altro clic sullo stesso torna al solo positivo; l'acceso è pieno arancione
        self.compare_buttons: dict[str, CompareButton] = {}
        compare_row = CompareRow()
        plate.compare_row = compare_row
        row.addWidget(compare_row)
        for mode, short, full, tip in (
                (COMPARE_NEGATIVE, self.tr("N | P"), self.tr("Negative | Positive"),
                 self.tr("Compare with the negative (scan with the orange mask)")),
                (COMPARE_BEFORE, self.tr("B | A"), self.tr("Before | After"),
                 self.tr("Compare with the photo as imported: all sliders at their starting values. "
                         "\\ shows the whole preview before and after, in turn."))):
            button = CompareButton(short, full, tip)
            button.clicked.connect(lambda on, m=mode: self.set_compare(m if on else COMPARE_NONE))
            compare_row.add(button)
            self.compare_buttons[mode] = button
        optimized_rule = rule()
        self.optimized_box = QCheckBox(self.tr("Optimized preview"))
        self.optimized_box.setChecked(self.optimized)
        self.optimized_box.setToolTip(self.tr(
            "On: a reduced copy of the scan (fast). Off: the whole scan at full resolution, sharper at "
            "1:1 but a few seconds per frame and much more memory."))
        self.optimized_box.toggled.connect(self.set_optimized)
        # gli stacchi sono widget: spariscono con "Optimized preview" quando lo spazio manca
        # (il pannellino deve restare intero anche con la freccina e il menu dello zoom)
        gaps = [QWidget(), QWidget()]
        for gap in gaps:
            gap.setFixedWidth(6)  # + 4 di spazio della fila = 10
        for widget in (gaps[0], optimized_rule, gaps[1], self.optimized_box):
            row.addWidget(widget)
        plate.optional = [gaps[0], optimized_rule, gaps[1], self.optimized_box]  # se non ci stanno, restano nelle Impostazioni
        # Freccina per chiuderlo in una linguetta in basso: stessa preferenza di T, View e
        # Impostazioni; la linguetta lo riapre
        self.plate_close = QToolButton()
        self.plate_close.setObjectName("collapseButton")
        self.plate_close.setArrowType(Qt.DownArrow)
        self.plate_close.setFixedSize(18, 22)
        self.plate_close.setCursor(Qt.PointingHandCursor)
        self.plate_close.setToolTip(self.tr("Hide the view bar (T)"))
        self.plate_close.setAccessibleName(self.tr("Hide the view bar"))
        self.plate_close.clicked.connect(lambda: self.viewBarRequested.emit(False))
        row.addWidget(self.plate_close)
        self.preview.reopen_tab.clicked.connect(lambda: self.viewBarRequested.emit(True))
        return plate

    def _size_zoom_buttons(self) -> None:
        """Larghezze fisse di "Fit" e del livello (quella di "1600%", il più lungo), con il foglio
        di stile già applicato."""
        fit_button, level_button = self.zoom_group.button(0), self.zoom_group.button(1)
        for button in (fit_button, level_button):
            button.setMinimumWidth(0)
            button.setMaximumWidth(16777215)
            button.ensurePolished()
        fit_button.setFixedWidth(fit_button.sizeHint().width() + 6)  # +6: il grassetto della scelta
        text = level_button.text()
        level_button.setText(zoom_label(ZOOM_LEVELS[-1]))  # il più lungo: "1600%"
        level_button.setFixedWidth(level_button.sizeHint().width() + 6)
        level_button.setText(text)

    def _show_zoom(self) -> None:
        """Pannellino e menu seguono lo zoom: "Fit" o il livello (nel secondo pulsante l'ultimo
        livello usato, quello di Z); nel menu nessun livello è spento (anche sotto "Fit")."""
        preview = self.preview
        level = preview.level()
        self.zoom_group.button(0 if level is None else 1).setChecked(True)
        shown = level if level is not None else preview.last_level
        self.zoom_group.button(1).setText(zoom_label(shown))
        for key, action in self.zoom_actions.items():
            action.setChecked(key == level if level is not None else key is None)

    def set_crop_lines(self, keys: list[str]) -> None:
        """Quali linee per comporre stanno nel menu del ritaglio e nel giro di O (Impostazioni)."""
        self.settings.setValue(LINES_KEY, " ".join(keys))
        self.crop_view.set_lines(stored_lines(self.settings), stored_line(self.settings))

    def set_optimized(self, on: bool) -> None:
        """"Optimized preview" (pannellino e Impostazioni › Develop, una sola preferenza): spenta
        si calcola dalla scansione intera; ogni fotogramma di nuovo."""
        on = bool(on)
        self.settings.setValue(OPTIMIZED_KEY, on)
        self.optimized_box.blockSignals(True)
        self.optimized_box.setChecked(on)
        self.optimized_box.blockSignals(False)
        if on == self.optimized:
            return
        self.optimized = on
        self.memory.clear()  # le anteprime tenute sono dell'altra risoluzione
        if self.name is not None:
            self._request_preview(keep=True)


    # ------------------------------------------------------------------ tema e sfondo
    def set_colors(self, colors: dict[str, str]) -> None:
        self.filmstrip.set_colors(colors)
        self.panel.set_colors(colors)
        self.crop_view.set_colors(colors)
        self.roll_panel.set_colors(colors)
        self.splitter.set_colors(colors)
        for swatch in self.backgrounds.buttons():
            swatch.accent, swatch.line = QColor(colors["accent"]), QColor(colors["line2"])
            swatch.update()

    def _background_chosen(self, index: int) -> None:
        self.set_background(BACKGROUNDS[index][0])

    def set_background(self, key: str, save: bool = True) -> None:
        """Uno dei 5 sfondi; si ricorda nelle preferenze. Cambia solo il disegno, mai il calcolo."""
        index = [b[0] for b in BACKGROUNDS].index(key)
        self.backgrounds.button(index).setChecked(True)
        self.preview.set_background(BACKGROUNDS[index][2])
        if save:
            self.settings.setValue(BACKGROUND_KEY, key)

    def background_id(self) -> str:
        return BACKGROUNDS[self.backgrounds.checkedId()][0]

    @property
    def stale_thumbnails(self) -> set[str]:
        """Le miniature da rifare del rullino mostrato (lette dal disco la prima volta: restano
        da rifare anche dopo un riavvio). Si cambiano solo con `_set_stale`."""
        return self._stale_of(self.roll_id) if self.roll_id is not None else set()

    def _stale_of(self, roll_id: int) -> set[str]:
        if roll_id not in self._stale:
            self._stale[roll_id] = self.catalog.thumbnails.stale(roll_id) if self.catalog is not None else set()
        return self._stale[roll_id]

    def _set_stale(self, roll_id: int, add=(), remove=(), clear: bool = False) -> None:
        """Cambia le miniature da rifare di un rullino e le salva subito su disco."""
        names = self._stale_of(roll_id)
        if clear:
            names.clear()
        names.update(add)
        names.difference_update(remove)
        try:
            self.catalog.thumbnails.set_stale(roll_id, names)
        except OSError:  # cartella bloccata un attimo: resta in memoria, si riscrive alla prossima volta
            pass

    # ------------------------------------------------------------------ ritaglio a mano
    def toggle_crop(self) -> None:
        """R: comincia; di nuovo R conferma, come in Lightroom."""
        if self.cropping:
            self.end_crop(True)
        else:
            self.start_crop()

    def start_crop(self, ruler: bool = False) -> None:
        """La scansione intera con il rettangolo da spostare, dal ritaglio a mano che c'è già o da
        quello automatico. Le impostazioni cambiano solo alla conferma (`end_crop`)."""
        ready = (self.edit is not None and self.edit_error is None and self.can_rotate()
                 and self.preview.positive is not None)
        size = scan_size(self.frames[self.name].path) if ready else None
        if size is None:
            self._refresh_panels()  # il pulsante premuto torna spento
            return
        if self.compare != COMPARE_NONE:
            self.set_compare(COMPARE_NONE)
        self._set_before_view(False)
        geometry = self.edit.geometry
        automatic = automatic_crop(self._detection(), geometry, *size)
        self.cropping = True
        self.filmstrip.pick_for(self.crop_view)
        self.crop_view.start(size, self._turns(size), geometry.flip, geometry.manual_crop or automatic, automatic)
        self.crop_view.set_ruler(ruler)
        self._cover_view_bar(True)
        self._refresh_panels()
        self._request_preview(keep=True, draft=True)  # subito piccola, poi intera
        self.final_timer.start()

    def end_crop(self, apply: bool, request: bool = True) -> None:
        """Fine del ritaglio: confermato (un passo di Ctrl+Z) o annullato. Cambiando fotogramma,
        pagina o chiudendo l'app si conferma: solo Esc e Annulla buttano via il ritaglio.
        `request` = si resta qui: pannelli e anteprima si aggiornano."""
        if not self.cropping:
            return
        self.cropping = False
        self.filmstrip.pick_for(None)
        view, crop, placeholder = self.crop_view, None, None
        # Non toccato: nulla cambia, anche con "Auto crop" spento
        if apply and view.touched and self.edit is not None and self.edit_error is None:
            crop = view.engine_crop()
        if crop is not None and crop != self.edit.geometry.manual_crop:
            placeholder = view.cropped()
            self._last_step = None  # sempre un passo a sé
            self._remember_step(self.edit, ("crop", ""))
            self.edit = apply_edit(self.edit, EDIT_GEOMETRY, "manual_crop", crop)
            self.dirty = True
            self.thumb_timer.start()
        focused = view.isAncestorOf(QApplication.focusWidget()) or view.hasFocus()
        view.hide()
        self._cover_view_bar(False)
        if not request:
            return
        if focused:
            self.preview.setFocus(Qt.OtherFocusReason)
        if placeholder is not None:  # finché il motore non dà la sua
            self.preview.set_images(placeholder, None, COMPARE_NONE, draft=True)
        self._refresh_panels()
        self._request_preview(keep=True)

    def _cover_view_bar(self, covered: bool) -> None:
        """Sotto il ritaglio il pannellino della vista non deve ricevere il focus con Tab."""
        for widget in (self.plate, self.preview.reopen_tab):
            widget.setEnabled(not covered)
        if not self.note.isHidden():  # l'altra barra può essere più alta o più bassa
            self.note.place(self.note.lift)

    def _bar_top(self) -> int:
        """Dove comincia la barra in basso che si vede: del ritaglio, della vista o la linguetta."""
        if self.cropping:
            return self.crop_view.plate.y()
        bar = next((w for w in (self.plate, self.preview.reopen_tab) if not w.isHidden()), None)
        return self.preview.height() if bar is None else bar.y()

    def _ruler(self, on: bool) -> None:
        if self.cropping:
            self.crop_view.set_ruler(on)
            self.crop_view.setFocus(Qt.OtherFocusReason)
        else:
            self.start_crop(ruler=True)

    def automatic_crop(self) -> None:
        """"Back to automatic": via il ritaglio a mano (annullabile con Ctrl+Z)."""
        if self.edit is None:
            return
        if self.edit.geometry.manual_crop is None:
            self.end_crop(False)
            return
        self.end_crop(False, request=False)
        self._edited(EDIT_GEOMETRY, "manual_crop", None)

    def _detection(self) -> FrameDetection | None:
        """Il fotogramma trovato dalla misura (None = non misurato)."""
        measures = self._roll_inputs()[1]
        frames = measures.get("frames", {}) if isinstance(measures, dict) else {}
        data = frames.get(self.name, {}).get("detection")
        return None if data is None else FrameDetection.from_dict(data)

    def _turns(self, size: tuple[int, int]) -> int:
        return plan_geometry(self._detection(), self.edit.geometry, *size).quarter_turns

    def copy_crop(self) -> None:
        """Il ritaglio che si vede: quello che si sta scegliendo, anche non toccato; fuori dal
        ritaglio (Ctrl+Shift+C) quello a mano o l'automatico. Resta in memoria finché non se ne
        copia un altro. Nessuna impostazione cambia."""
        if self.edit is None or self.edit_error is not None or not self.can_rotate():
            return
        size, geometry = scan_size(self.frames[self.name].path), self.edit.geometry
        if size is None:
            return
        crop = self.crop_view.engine_crop() if self.cropping else geometry.manual_crop
        if crop is None and geometry.crop:
            crop = automatic_crop(self._detection(), geometry, *size)
            if min(crop.width, crop.height) > WHOLE_SIDE:  # fotogramma non trovato: si vede la scansione intera
                crop = None
        if crop is None:
            self.note.say(self.tr("This photo is not cropped: nothing to copy."))
            return
        self.copied_crop = (crop, size)
        self._show_paste()
        self.note.say(self.tr("Crop copied."))

    def _paste_names(self) -> list[str]:
        """Dove incolla il pulsante: i fotogrammi selezionati se sono più di uno, se no quello
        mostrato. Scelti mentre si ritagliava, contano sempre i selezionati."""
        names = self.selected_names()
        return names if len(names) > 1 or self.filmstrip.picked else [self.name] if self.name else []

    def _show_paste(self) -> None:
        self.panel.set_paste(self.copied_crop is not None, len(self._paste_names()))

    def _show_paste_menu(self) -> None:
        menu, button = self.paste_menu(), self.panel.paste_more
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.popup(button.mapToGlobal(QPoint(button.width() - menu.sizeHint().width(), button.height() + 3)))

    def paste_menu(self) -> QMenu:
        """Incolla sui fotogrammi selezionati nella striscia o su tutto il rullino."""
        menu = QMenu(self)
        names = self._paste_names()
        if len(names) > 1:
            menu.addAction(self.tr("To the {0} selected frames").format(len(names)), lambda: self.paste_crop(names))
        menu.addAction(self.tr("To the whole roll ({0})").format(len(self.frames)),
                       lambda: self.paste_crop(list(self.frames)))
        return menu

    def paste_selected(self) -> None:
        """Il pulsante del pannello e Ctrl+Shift+V."""
        if self.copied_crop is None:
            if self.name is not None:
                self.note.say(native_keys(self.tr("Copy a crop first (Ctrl+Shift+C).")))
            return
        self.paste_crop(self._paste_names())

    def paste_crop(self, names: list[str]) -> None:
        """Il ritaglio copiato (posizione, misura e angolo sulla scansione) su questi fotogrammi;
        rotazione e Rifletti restano i loro. Saltate, e dette, le scansioni con altre proporzioni
        e quelle che non si leggono."""
        if self.copied_crop is None or self.edit is None or self.edit_error is not None or not self.can_rotate():
            return
        self.end_crop(True)  # un ritaglio in corso resta un passo a sé: Ctrl+Z lo ritrova
        crop, size = self.copied_crop
        other_shape, unreadable, pasted = [], [], []
        for name in names:
            there = scan_size(self.frames[name].path) if self.frames[name].exists else None
            try:
                self.catalog.frame_settings(self.roll_id, name)  # non si leggono: saltata, e detta
            except SettingsError:
                there = None
            if there is None:
                unreadable.append(name)
            elif abs(there[0] * size[1] / (there[1] * size[0]) - 1) > SAME_SHAPE:
                other_shape.append(name)
            else:
                pasted.append(name)
        previous = self._set_crops(dict.fromkeys(pasted, crop))
        if previous:  # lo stesso passo in tutti, e in quello mostrato anche se non è cambiato
            shown = self.edit.geometry.manual_crop
            step = PasteStep({self.name: (shown, shown), **{name: (old, crop) for name, old in previous.items()}})
            for name in step.crops:
                self._add_step((self.roll_id, name), step)
            self._last_step = None
        text = [self.tr("Crop pasted on 1 frame.") if len(pasted) == 1 else
                self.tr("Crop pasted on {0} frames.").format(len(pasted))]
        for skipped, why in ((other_shape, self.tr("Skipped, their scan has other proportions: {0}.")),
                             (unreadable, self.tr("Skipped, their scan or settings cannot be read: {0}."))):
            if skipped:
                text.append(why.format(", ".join(skipped[:SKIPPED_SHOWN]) + ("…" if len(skipped) > SKIPPED_SHOWN else "")))
        if previous:
            text.append(native_keys(self.tr("Ctrl+Z undoes it.")))
        self.note.say(" ".join(text))

    def _set_crops(self, crops: dict[str, ManualCrop | None]) -> dict[str, ManualCrop | None]:
        """Mette (o toglie: None) il ritaglio a mano su questi fotogrammi, anche quello mostrato;
        restituisce quello che avevano i fotogrammi cambiati."""
        self.flush_save()  # quello mostrato si rilegge dal catalogo
        previous = {}
        for name, crop in crops.items():
            if name not in self.frames:  # tolto dal rullino nel frattempo
                continue
            try:
                settings = self.catalog.frame_settings(self.roll_id, name)
            except SettingsError:
                continue
            if settings.geometry.manual_crop == crop:
                continue
            previous[name] = settings.geometry.manual_crop
            self._set_stale(self.roll_id, add=[name])  # prima "da rifare", come flush_save
            settings = apply_edit(settings, EDIT_GEOMETRY, "manual_crop", crop)
            self.catalog.set_frame_settings(self.roll_id, name, settings)
            if name == self.name:
                self.edit = settings
        if previous:
            self.refresh_frames()
            self.thumb_timer.start()
        if self.name in previous:
            self._set_before_view(False)
            self._refresh_panels()
            self._request_preview(keep=True)
        return previous

    def _message(self, text: str, action: str = "") -> None:
        """Un messaggio al posto della foto: non c'è più nulla da ritagliare."""
        self.end_crop(False, request=False)
        self.preview.set_message(text, action)

    def _dragging(self) -> bool:
        """Un cursore, il bordo di un pannello o il ritaglio sono premuti: niente lavori pesanti."""
        return self.panel.dragging() or self.splitter.dragging() or self.crop_view.dragging

    # ------------------------------------------------------------------ confronto
    def set_compare(self, mode: str) -> None:
        """Solo positivo (COMPARE_NONE), Negativo | Positivo o Prima / Dopo. Negativo e
        "prima" si calcolano solo quando servono: si chiede una nuova anteprima."""
        if mode != COMPARE_NONE:
            self._set_before_view(False)
        self.compare = mode
        for key, button in self.compare_buttons.items():
            button.setChecked(key == mode)
        if self.compare == COMPARE_NONE and self.preview.positive is not None:  # il positivo c'è già
            self.preview.set_images(self.preview.positive, None, COMPARE_NONE)  # (senza: il messaggio resta)
        if self.name is not None:
            self._request_preview(keep=True)

    def toggle_before(self) -> None:
        """`\\` come in Lightroom: tutta l'anteprima con il
        "prima" (la foto come importata), premuto di nuovo il "dopo". La vista divisa resta solo
        sul pulsante B | A. Con una vista divisa accesa si spegne e si passa al
        "prima" intero, così `\\` fa sempre la stessa cosa; ripremuto, il "dopo" senza divisione."""
        if self.name is None or self.cropping:
            return  # nessun fotogramma: il messaggio al centro resta
        if self.compare != COMPARE_NONE:
            self.set_compare(COMPARE_NONE)
            self._set_before_view(True)
        else:
            self._set_before_view(not self.before_view)
        self._request_preview(keep=True)

    def _set_before_view(self, on: bool) -> None:
        if on != self.before_view:
            self.before_view = on
            self.preview.set_before_view(on)
            if not on and self.compare == COMPARE_NONE and self.preview.positive is not None:
                # subito il solo "dopo": senza, finché arriva il risultato nuovo si vedeva la tendina
                self.preview.set_images(self.preview.positive, None, COMPARE_NONE)

    def _compare_mode(self) -> str:
        """Il confronto da calcolare: il "prima" intero di `\\` usa lo stesso del B | A."""
        if self.cropping:
            return COMPARE_NONE
        return COMPARE_BEFORE if self.before_view else self.compare

    # ------------------------------------------------------------------ Esc, annulla
    def splitter_handles(self) -> list[QWidget]:
        return [self.splitter.handle(i) for i in range(1, self.splitter.count())]

    def escape(self) -> bool:
        """Esc: esce da una modalità della vista, la più recente per prima (il "prima" intero,
        la tendina, lo zoom). False = nulla da chiudere."""
        if self.cropping:
            self.end_crop(False)
        elif self.before_view:
            self._set_before_view(False)
            self._request_preview(keep=True)
        elif self.compare != COMPARE_NONE:
            self.set_compare(COMPARE_NONE)
        elif self.preview.zoom is not None:
            self.preview.set_zoom(None)
        else:
            return False
        return True

    def _remember_step(self, previous: Settings | FrameDataStep | None, what: tuple) -> None:
        """Ctrl+Z: le impostazioni di prima, per fotogramma (in memoria, fino a HISTORY_STEPS).
        Un trascinamento dello stesso cursore è UN passo: movimenti dello stesso comando a meno
        di HISTORY_MERGE_S l'uno dall'altro si uniscono."""
        if previous is None or self.edit_key is None:
            return
        now = time.monotonic()
        last = self._last_step
        self._last_step = (self.edit_key, what, now)
        if last is not None and last[:2] == (self.edit_key, what) and now - last[2] < HISTORY_MERGE_S:
            return
        self._add_step(self.edit_key, previous)

    def _add_step(self, key: tuple[int, str], step: Settings | FrameDataStep | PasteStep) -> None:
        undo = self._undo.setdefault(key, [])
        undo.append(step)
        del undo[:-HISTORY_STEPS]
        self._redo.pop(key, None)

    def _restore_paste(self, step: PasteStep, source: dict, target: dict) -> None:
        """Annulla o rifà un incolla su TUTTI i suoi fotogrammi. Dove nel frattempo il ritaglio è
        stato cambiato a mano resta quello; le altre regolazioni fatte dopo non si toccano."""
        undoing = source is self._undo
        now = self.catalog.manual_crops(self.roll_id)
        changed = {name: before if undoing else after for name, (before, after) in step.crops.items()
                   if name in self.frames and now.get(name) == (after if undoing else before)}
        self._set_crops(changed)
        for name, (before, after) in step.crops.items():
            key = (self.roll_id, name)
            steps = source.get(key, [])
            if steps and steps[-1] is step:
                steps.pop()
                target.setdefault(key, []).append(step)
            elif undoing and step in steps:  # qui ci sono modifiche fatte dopo: restano, senza l'incolla
                at = steps.index(step)
                steps[at:] = [_without_paste(later, name, before, after) for later in steps[at + 1:]]
                self._redo.pop(key, None)
            elif not undoing and name in changed:
                self._add_step(key, step)
        self._last_step = None

    def _restore_step(self, source: dict, target: dict) -> None:
        steps = source.get(self.edit_key)
        if not steps or self.edit is None:
            return
        if isinstance(steps[-1], FrameDataStep):  # dati del fotogramma: anche senza la scansione
            if self.measuring_text:
                return
            try:
                current = FrameDataStep(self.catalog.frame_metadata(*self.edit_key))
                self.catalog.set_frame_metadata(*self.edit_key, steps[-1].own)
            except (CatalogError, MetadataError):  # rullino tolto nel frattempo
                return
            steps.pop()
            target.setdefault(self.edit_key, []).append(current)
            self._last_step = None
            self._roll_cache = None
            self._refresh_panels()
            return
        if self.edit_error is not None or not self.can_rotate():
            return
        if isinstance(steps[-1], PasteStep):
            self.flush_save()
            self._restore_paste(steps[-1], source, target)
            return
        target.setdefault(self.edit_key, []).append(self.edit)
        self.edit = steps.pop()
        self._last_step = None
        self._apply_whole_settings()

    def undo(self) -> None:
        if self.cropping:  # ritagliando: l'ultimo gesto sul rettangolo
            self.crop_view.undo()
            return
        self._restore_step(self._undo, self._redo)

    def redo(self) -> None:
        if self.cropping:
            return
        self._restore_step(self._redo, self._undo)

    def reset_all(self) -> None:
        """Edit › Reset Settings: tutte le regolazioni del fotogramma a quelle di partenza
        (rotazione compresa), annullabile con Ctrl+Z."""
        if self.edit is None or self.edit_error is not None or not self.can_rotate():
            return
        self.end_crop(False)
        defaults = self.catalog.default_settings(*self.edit_key)
        if settings_to_dict(defaults) == settings_to_dict(self.edit):
            return
        self._remember_step(self.edit, ("reset", ""))
        self._last_step = None
        self.edit = defaults
        self._apply_whole_settings()

    def toggle_flip(self) -> None:
        """Frame › Flip Horizontal: come il pulsante Rifletti del pannello Geometry."""
        if self.edit is not None and self.edit_error is None and self.can_rotate():
            self._edited(EDIT_GEOMETRY, "flip", not self.edit.geometry.flip)

    def _apply_whole_settings(self) -> None:
        """Impostazioni sostituite in blocco (annulla, ripeti, reset): salvate subito (anche la
        rotazione nel file del rullino), pannelli, anteprima e miniatura."""
        self.dirty = True
        self._set_before_view(False)
        self.flush_save()
        self._roll_cache = None
        self._refresh_panels()
        self._set_stale(self.roll_id, add=[self.name])
        self.thumb_timer.start()
        self._request_preview(keep=True)

    # ------------------------------------------------------------------ impostazioni
    def _ensure_edit(self) -> bool:
        """Le impostazioni del fotogramma mostrato, lette dal catalogo quando cambia (True).
        Prima di cambiare si salva quello che resta del fotogramma di prima. Illeggibili:
        quelle di partenza per l'anteprima, pannelli spenti e l'avviso; nulla si
        riscrive."""
        key = (self.roll_id, self.name) if self.name is not None else None
        if key == self.edit_key:
            return False
        self.end_crop(True, request=False)  # del fotogramma di prima
        self.flush_save()
        self._set_before_view(False)  # cambiando fotogramma si torna al "dopo"
        self.edit_key, self.edit_error = key, None
        if key is None:
            self.edit = None
            return True
        try:
            self.edit = self.catalog.frame_settings(*key)
        except SettingsError as error:
            self.edit_error = error
            self.edit = self.catalog.default_settings(*key)
        return True

    def _edited(self, kind: str, key: str, value) -> None:
        """Una modifica dai pannelli: impostazioni nuove, anteprima in background (vince
        l'ultima), salvataggio poco dopo."""
        if self.edit is None or self.edit_error is not None or not self.can_rotate():
            self._refresh_panels()  # niente modifiche: i pannelli tornano com'erano
            return
        previous = self.edit
        slider = kind == EDIT_ADJUSTMENT or key in SLIDER_GEOMETRY
        crop = self.edit.geometry.manual_crop
        if (kind, key) == (EDIT_GEOMETRY, "angle") and self.cropping:
            self.crop_view.set_angle(value)
            return
        if (kind, key) == (EDIT_GEOMETRY, "angle") and crop is not None:
            # l'angolo del ritaglio, nel verso in cui si vede (positivo = foto in senso orario)
            key, value = "manual_crop", replace(crop, angle=value if self.edit.geometry.flip else 0.0 - value)
        try:
            self.edit = apply_edit(self.edit, kind, key, value)
        except ValueError:  # es. un valore fuori dai limiti del motore: non si applica
            self._refresh_panels()
            return
        self._remember_step(previous, (kind, key))
        self.dirty = True
        self._set_before_view(False)  # una regolazione mostra sempre il "dopo" (come Lightroom)
        self.save_timer.start()
        self.thumb_timer.start()  # ricomincia a ogni modifica: la miniatura dopo 1 s fermi
        if not slider:
            self._refresh_panels()  # es. una spunta cambia anche i valori accanto
            self._request_preview(keep=True)
            return
        # Cursore: subito una bozza (piccola, ~0,1 s), la versione intera quando si ferma
        self._request_preview(keep=True, draft=True)
        self.final_timer.start()

    def flush_save(self) -> None:
        """Salva subito le modifiche in sospeso (prima di cambiare fotogramma, alla chiusura)."""
        self.save_timer.stop()
        if not self.dirty or self.edit_key is None or self.edit is None:
            return
        self.dirty = False
        roll_id, name = self.edit_key
        try:
            # Prima "da rifare" su disco, poi le impostazioni: se l'app si chiude in mezzo, al
            # massimo una miniatura si rifà una volta di troppo, mai una vecchia che resta
            self._set_stale(roll_id, add=[name])
            self.catalog.set_frame_settings(roll_id, name, self.edit)
        except CatalogError:  # rullino tolto nel frattempo: nulla da salvare
            return

    def reset_settings(self, confirm: bool = True) -> None:
        """"Start again from defaults" sostituisce le impostazioni illeggibili."""
        if self.edit_key is None:
            return
        if confirm and QMessageBox.question(
                self, self.tr("Start again from defaults"),
                self.tr("The saved settings of this frame cannot be read. Replace them with the "
                        "default settings? The scan is not touched."),
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        self.edit = self.catalog.default_settings(*self.edit_key)
        self.edit_error = None
        self.dirty = True
        self.flush_save()
        self._refresh_panels()  # avviso via, pannelli accesi
        self._request_preview(keep=True)

    def _metadata_edited(self, metadata: dict) -> None:
        if self.stopped or self.roll_id is None:
            return
        try:
            self.catalog.set_roll_metadata(self.roll_id, metadata)
        except (MetadataError, CatalogError):  # il pannello li controlla già: non dovrebbe succedere
            self._refresh_panels()
        self._roll_cache = None

    def _frame_metadata_edited(self, own: dict, group: str) -> None:
        """I dati propri del fotogramma: salvati subito nel file del rullino (anche
        se la scansione manca), annullabili con Ctrl+Z come le regolazioni."""
        if self.stopped or self.edit_key is None:
            return
        try:
            previous = self.catalog.frame_metadata(*self.edit_key)
            self.catalog.set_frame_metadata(*self.edit_key, own)
        except CatalogError:  # rullino tolto nel frattempo: nulla da salvare né da rileggere
            return
        except MetadataError:  # il pannello li controlla già: non dovrebbe succedere
            self._refresh_panels()
            return
        self._remember_step(FrameDataStep(previous), ("frame_data", group))
        self._roll_cache = None

    def _profile_chosen(self, film_profile: str, confirm: bool = True) -> None:
        """Il profilo pellicola di tutto il rullino, con conferma. Misure e livelli
        non dipendono dal profilo: si rifanno solo le anteprime e le miniature."""
        if self.stopped or self.roll_id is None or self.edit is None:  # finestra chiusa: catalogo chiuso
            return
        data = self.catalog.roll_data(self.roll_id)
        if film_profile == data["film_profile"] and film_profile == self.edit.profile.id:
            return
        name = builtin_profiles()[film_profile].name
        if confirm and QMessageBox.question(
                self, self.tr("Film profile"),
                self.tr("Use {0} for the whole roll? Use the profile of the film you really used: "
                        "a different one gives wrong colours. The previews and the thumbnails are "
                        "made again.").format(name),
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            self._refresh_panels()
            return
        self.flush_save()
        self.catalog.set_film_profile(self.roll_id, film_profile)
        for history in (self._undo, self._redo):  # Ctrl+Z non rimette il profilo vecchio su un solo fotogramma
            for key in [k for k in history if k[0] == self.roll_id]:
                del history[key]
        self._roll_cache = None
        self._set_stale(self.roll_id, add=self.frames)
        self.thumb_timer.start()
        if self.edit_error is None and self.edit_key is not None:
            self.edit = self.catalog.frame_settings(*self.edit_key)
        self._request_preview(keep=True)

    def _refresh_panels(self) -> None:
        """I pannelli mostrano le impostazioni e i dati del fotogramma corrente."""
        has_frame = self.name is not None and self.edit is not None
        editable = has_frame and self.edit_error is None and self.can_rotate()
        self.banner.setVisible(has_frame and self.edit_error is not None)
        if self.edit_error is not None:
            # Senza il codice interno tra parentesi (il dettaglio resta in `edit_error`)
            self.banner_text.setText(self.tr(
                "The saved settings of this frame cannot be read. The preview uses the default "
                "settings; nothing has been changed."))
        self.panel.set_editable(editable)
        if not has_frame:
            self.roll_panel.set_roll({}, "", editable=False)
            return
        self.panel.set_settings(self.edit, self._frame_info())
        self._show_crop_state()
        data = self.catalog.roll_data(self.roll_id)
        number = list(self.frames).index(self.name) + 1
        self.roll_panel.set_roll(data.get("metadata", {}), data["film_profile"],
                                 editable=not self.measuring_text,
                                 frame_label=self.frames[self.name].label or str(number),
                                 own=self.catalog.frame_metadata(self.roll_id, self.name))

    def _show_automatic(self) -> None:
        """"Back to automatic": acceso con un ritaglio a mano, anche se lo si sta ancora scegliendo."""
        self.panel.automatic_button.setEnabled(
            self.edit.geometry.manual_crop is not None or (self.cropping and self.crop_view.touched))

    def _show_crop_state(self) -> None:
        self._show_paste()
        self._show_automatic()
        geometry = self.edit.geometry
        crop, angle = geometry.manual_crop, None
        if self.cropping:
            angle = self.crop_view.shown_angle()
        elif crop is not None:
            angle = crop.angle if geometry.flip else 0.0 - crop.angle
        info = self.catalog.thumbnails.frame_info(self.roll_id, self.name)
        remeasure = info is not None and WARN_CROP_NEEDS_REMEASURE in frame_warnings(info, crop)
        self.panel.set_crop_state(self.cropping or crop is not None, self.cropping, self.crop_view.ruler, angle, remeasure)

    def _frame_info(self) -> dict:
        """I testi accanto ai comandi (base, campo piatto, livelli, fotogramma trovato) dalle
        misure salvate e dal file del rullino."""
        data = self.catalog.roll_data(self.roll_id)
        frame = self.frames[self.name]
        measures = self.catalog.thumbnails.measures(self.roll_id)
        measures = measures if isinstance(measures, dict) else {}
        session = data["sessions"].get(frame.session, {})
        info: dict = {}
        base = measures.get("session_bases", {}).get(frame.session)
        if base is not None:
            r, g, b = base["rgb"]
            ratios = f"R/G {r / g:.2f} · B/G {b / g:.2f}" if g > 0 else ""
            kind = (self.tr("From blank film {0}").format(Path(str(session["base_file"])).name)
                    if session.get("base_file") else self.tr("Automatic"))
            info["base"] = f"{kind} · {ratios}"
        if frame.session in measures.get("flats_used", []) and session.get("flat"):
            info["flat"] = Path(str(session["flat"])).name
        roll = measures.get("roll", {})
        # Base della sessione sbagliata: i livelli del rullino non valgono per questa foto
        if roll.get("levels") is not None and frame.session not in measures.get("own_levels", ()):
            total = len(self.frames)
            info["roll_levels"] = (self.tr("{0} of 1 frame") if total == 1 else self.tr("{0} of {1} frames")).format(
                len(roll.get("used", [])), total)
        detection = measures.get("frames", {}).get(self.name, {}).get("detection")
        if detection is not None:
            # Fotogramma trovato ma scartato dalla regola di sicurezza: "non applicato"
            info["crop"] = (self.tr("found") if detection.get("corners") else self.tr("not applied")
                            if detection.get("crop_rejected") else self.tr("not found"))
            if detection.get("corners"):
                info["straighten"] = f"{detection.get('angle', 0.0):+.1f}°".replace("-", "−")
                bow = max(abs(v) for v in detection.get("bows", (0.0,)))
                info["curvature"] = f"{100 * bow:.1f}%"
        film = self.edit.profile.name
        rendering = self.edit.rendering_profile.label if self.edit.rendering_profile is not None else ""
        info["meta"] = " · ".join(t for t in (film, rendering) if t)
        info["conversion_summary"] = rendering
        return info

    # ------------------------------------------------------------------ avvisi
    def eventFilter(self, obj, event) -> bool:
        """Etichetta degli avvisi: testi subito al passaggio del mouse (senza il ritardo di Qt)."""
        if obj is self.chip and event.type() == QEvent.Enter and self.chip.toolTip() \
                and not self.warnings_popup.isVisible():
            QToolTip.showText(self.chip.mapToGlobal(QPoint(0, self.chip.height() + 4)), self.chip.toolTip(), self.chip)
        if self.warnings_popup.isVisible():  # riquadro aperto: clic fuori o Esc lo chiudono
            if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self.close_warnings()
                return True
            if event.type() == QEvent.MouseButtonPress:
                at = event.globalPosition().toPoint()
                inside = any(w.rect().contains(w.mapFromGlobal(at)) for w in (self.warnings_popup, self.chip))
                if not inside:
                    self.close_warnings()  # il clic arriva comunque al suo widget
        return super().eventFilter(obj, event)

    def _open_warnings(self) -> None:
        """Clic sull'etichetta: apre o chiude il riquadro degli avvisi sotto."""
        text = self.chip.toolTip()
        if self.warnings_popup.isVisible() or not text:
            self.close_warnings()
            return
        QToolTip.hideText()
        self.warnings_popup.setText(text)
        self.warnings_popup.adjustSize()
        self.warnings_popup.move(self.chip.mapTo(self, QPoint(0, self.chip.height() + 4)))
        self.warnings_popup.raise_()
        self.warnings_popup.show()
        QApplication.instance().installEventFilter(self)

    def close_warnings(self) -> None:
        self.warnings_popup.hide()
        QApplication.instance().removeEventFilter(self)

    # ------------------------------------------------------------------ rullini
    def reload_rolls(self) -> None:
        """Il menu "Roll:" con i rullini del catalogo, il mostrato selezionato."""
        self.roll_combo.blockSignals(True)
        self.roll_combo.clear()
        for roll in (self.catalog.rolls() if self.catalog is not None else []):
            self.roll_combo.addItem(roll.name or self.tr("Untitled roll"), roll.id)
        shown = self.picker_roll() if self.picker_roll is not None else self.roll_id
        self.roll_combo.setCurrentIndex(self.roll_combo.findData(shown))
        self.roll_combo.setEnabled(self.roll_combo.count() > 0)
        self.roll_combo.blockSignals(False)
        self.roll_combo.refit()

    def _roll_chosen(self, index: int) -> None:
        roll_id = self.roll_combo.itemData(index)
        if roll_id is not None and roll_id != self.roll_id:
            self.open_frame(roll_id, self.last_frame.get(roll_id))

    # ------------------------------------------------------------------ fotogramma
    def open_frame(self, roll_id: int, name: str | None) -> None:
        """Mostra un fotogramma (dalla Libreria: D, doppio clic, "Open in Develop"; dal menu
        "Roll:" l'ultimo guardato di quel rullino)."""
        if self.catalog is None:
            return
        self.flush_save()  # prima di cambiare: le modifiche restano del fotogramma di prima
        self._roll_cache = None  # riletti: possono essere cambiati (rimisura, Libreria)
        self.roll_id = roll_id
        self.frames = {f.name: f for f in self.catalog.frames(roll_id)}
        if name not in self.frames:
            name = next(iter(self.frames), None)
        self.name = name
        self.reload_rolls()
        self._fill_strip()
        self._request_preview()

    def refresh_frames(self) -> None:
        """Rilegge P/X, avvisi presi visione e miniature (es. cambiati nella Libreria)
        senza rifare l'anteprima."""
        if self.catalog is None or self.roll_id is None:
            return
        self.frames = {f.name: f for f in self.catalog.frames(self.roll_id)}
        self._read_edits()
        for row in range(self.filmstrip.count()):
            self._fill_item(self.filmstrip.item(row))
        self._apply_strip_filter()
        self.filmstrip.viewport().update()
        self._update_devbar()

    def _fill_strip(self) -> None:
        """La striscia del rullino, con il corrente selezionato (segnali fermi: nessun giro)."""
        data = self.catalog.roll_data(self.roll_id)
        profile = builtin_profiles().get(data["film_profile"])
        self.filmstrip.set_film((data.get("metadata") or {}).get("film") or (profile.name if profile else ""))
        self._read_edits()
        self.filmstrip.blockSignals(True)
        try:
            self.filmstrip.clear()
            for number, frame in enumerate(self.frames.values(), start=1):
                item = QListWidgetItem()
                item.setData(ROLE_NAME, frame.name)
                item.setData(ROLE_LABEL, frame.label or str(number))
                self.filmstrip.addItem(item)
                self._fill_item(item)
                if frame.name == self.name:
                    self.filmstrip.setCurrentItem(item)
            self._apply_strip_filter()
        finally:
            self.filmstrip.blockSignals(False)
        if self.cropping:
            self.filmstrip.pick_for(self.crop_view)  # le righe di prima non valgono più
        self.filmstrip.center_current()

    def _fill_item(self, item: QListWidgetItem) -> None:
        name = item.data(ROLE_NAME)
        frame = self.frames[name]
        path = self.catalog.thumbnails.image_path(self.roll_id, name)
        item.setData(Qt.DecorationRole, sheet_pixmap(path))
        item.setData(ROLE_PICK, frame.pick)
        item.setData(ROLE_WARN, self._pending_warnings(name))
        item.setData(ROLE_EDITED, name in self._edits)
        item.setData(Qt.AccessibleTextRole, self.tr("Frame {0}").format(item.data(ROLE_LABEL)))
        item.setToolTip(frame.path.name)

    def _warning_codes(self, name: str) -> list[str]:
        info = self.catalog.thumbnails.frame_info(self.roll_id, name)
        if info is None:
            return []
        return [*frame_warnings(info, self._crop_of(name)), *([info.error] if info.error else [])]

    def _crop_of(self, name: str) -> ManualCrop | None:
        """Il ritaglio a mano di un fotogramma: del mostrato quello dei pannelli, forse non ancora salvato."""
        if self.edit is not None and self.edit_key == (self.roll_id, name):
            return self.edit.geometry.manual_crop
        return self._crops.get(name)

    def _read_edits(self) -> None:
        """Dal catalogo: i fotogrammi modificati e i ritagli a mano del rullino mostrato."""
        self._edits = roll_edits(self.catalog, self.roll_id)
        self._crops = self.catalog.manual_crops(self.roll_id)

    def _pending_warnings(self, name: str) -> bool:
        """Come nella Libreria: avvisi non ancora presi visione, o scansione mancante."""
        frame = self.frames[name]
        return not frame.exists or bool(set(self._warning_codes(name)) - frame.acknowledged)

    def _strip_changed(self, item, _previous=None) -> None:
        if item is None:
            return
        name = item.data(ROLE_NAME)
        if name in self.frames and name != self.name:
            self.name = name
            self._apply_strip_filter()  # il fotogramma lasciato può sparire (filtro della striscia)
            self._request_preview()


    def move(self, step: int) -> None:
        """Fotogramma precedente / successivo (frecce), tra quelli che il filtro della striscia mostra."""
        if self.name is None:
            return
        rows = [r for r in range(self.filmstrip.count()) if not self.filmstrip.item(r).isHidden()]
        names = [self.filmstrip.item(r).data(ROLE_NAME) for r in rows]
        if self.name not in names:
            return
        index = max(0, min(len(rows) - 1, names.index(self.name) + step))
        self.filmstrip.setCurrentRow(rows[index])
        self.filmstrip.center_current()

    def set_strip_filter(self, key: str) -> None:
        """Filtro della striscia: tutti, non scartati, scelti. Il fotogramma mostrato
        resta sempre visibile; ricordato nelle preferenze."""
        if key not in STRIP_FILTERS:
            key = STRIP_ALL
        self.strip_filter = key
        self.settings.setValue(STRIP_FILTER_KEY, key)
        index = self.strip_combo.findData(key)
        if index != self.strip_combo.currentIndex():
            self.strip_combo.setCurrentIndex(index)
        self._apply_strip_filter()

    def _apply_strip_filter(self) -> None:
        for row in range(self.filmstrip.count()):
            item = self.filmstrip.item(row)
            name = item.data(ROLE_NAME)
            pick = self.frames[name].pick if name in self.frames else ""
            shown = (self.strip_filter == STRIP_ALL or name == self.name
                     or (self.strip_filter == STRIP_UNREJECTED and pick != REJECT)
                     or (self.strip_filter == STRIP_PICKED and pick == PICK))
            item.setHidden(not shown)
            if not shown:
                item.setSelected(False)
        self.filmstrip.center_current()  # meno o più fotogrammi visibili: al centro o a scorrimento

    def selected_names(self) -> list[str]:
        """I fotogrammi selezionati nella striscia, in ordine; senza selezione il corrente."""
        names = [self.filmstrip.item(r).data(ROLE_NAME) for r in range(self.filmstrip.count())
                 if self.filmstrip.item(r).isSelected()]
        names = [n for n in names if n in self.frames]
        return names or ([self.name] if self.name else [])

    def set_pick(self, state: str) -> None:
        """P / X / U sui fotogrammi selezionati (P e X interruttori, come nella Libreria: tutti
        già con quel segno → tolto a tutti)."""
        names = self.selected_names()
        if not names:
            return
        if state != UNFLAGGED and all(self.frames[n].pick == state for n in names):
            state = UNFLAGGED
        for name in names:
            self.catalog.set_pick(self.roll_id, name, state)
        self.refresh_frames()

    def frame_menu(self):
        """Il tasto destro sulla striscia: lo stesso menu della Libreria."""
        names = self.selected_names()
        return build_frame_menu(self, self.set_pick, self._develop_current,
                                lambda: self.removeFramesRequested.emit(self.roll_id, self.selected_names()),
                                len(names), bool(names) and not self.measuring_text,
                                turn=self._turn_selected, show=lambda: show_in_folder(self, self.frames[self.name].path),
                                can_turn=not self.measuring_text and any(self.frames[n].exists for n in names))

    def _turn_selected(self, quarter_turns: int, flip: bool) -> None:
        self.turn_frames(self.roll_id, self.selected_names(), quarter_turns, flip)

    def _develop_current(self) -> None:
        """"Open in Develop" dalla striscia: si è già nello Sviluppo, resta il fotogramma cliccato
        da solo (la selezione multipla si toglie)."""
        item = self.filmstrip.currentItem()
        if item is not None:
            self.filmstrip.clearSelection()
            item.setSelected(True)

    def _strip_menu(self, position) -> None:
        item = self.filmstrip.itemAt(position)
        if item is None or item.data(ROLE_NAME) not in self.frames:
            return
        if not item.isSelected():  # clic su un fotogramma non selezionato: diventa il corrente da solo
            self.filmstrip.setCurrentItem(item)
        self.frame_menu().exec(self.filmstrip.viewport().mapToGlobal(position))

    # ------------------------------------------------------------------ rotazione
    def can_rotate(self) -> bool:
        return self.name is not None and not self.measuring_text and self.frames[self.name].exists

    def rotate(self, quarter_turns: int) -> None:
        """+1 = un quarto di giro a destra (orario), -1 = a sinistra. Si salva nel file del
        rullino; anteprima e miniatura si rifanno in background."""
        if not self.can_rotate():
            return
        self._ensure_edit()
        if self.edit is None or self.edit_error is not None:  # impostazioni illeggibili: nulla si riscrive
            return
        geometry = self.edit.geometry.turned(quarter_turns)
        self._remember_step(self.edit, ("rotate", ""))
        self.edit = replace(self.edit, geometry=geometry)
        self.dirty = True
        self._set_before_view(False)
        self.flush_save()  # la rotazione va subito nel file del rullino (e la miniatura in sospeso)
        self._roll_cache = None
        self.thumb_timer.start()
        # L'immagine a schermo si gira subito; il calcolo vero la sostituisce in background
        turn = QTransform().rotate(90 * quarter_turns)
        placeholder = None
        if self.preview.positive is not None:
            left = self.preview.left.transformed(turn) if self.preview.left is not None else None
            placeholder = (self.preview.positive.transformed(turn), left)
        self._request_preview(placeholder)

    def turn_frames(self, roll_id: int, names: list[str], quarter_turns: int = 0, flip: bool = False) -> int:
        """Gira (+1 = a destra) o specchia più fotogrammi, anche di un rullino non mostrato qui
        (Libreria e tasto destro). Ognuno si annulla da solo con Ctrl+Z. Restituisce
        quanti sono rimasti com'erano: scansione mancante o impostazioni illeggibili."""
        if self.catalog is None or roll_id in self.measuring:
            return len(names)
        self.end_crop(True)
        self.flush_save()  # quello mostrato si rilegge dal catalogo
        frames = {f.name: f for f in self.catalog.frames(roll_id)}
        changed = []
        for name in names:
            if name not in frames or not frames[name].exists:
                continue
            try:
                settings = self.catalog.frame_settings(roll_id, name)
            except SettingsError:
                continue
            geometry = settings.geometry.turned(quarter_turns)
            if flip:
                geometry = replace(geometry, flip=not geometry.flip)
            self._set_stale(roll_id, add=[name])  # prima "da rifare", come flush_save
            self.catalog.set_frame_settings(roll_id, name, replace(settings, geometry=geometry))
            self._add_step((roll_id, name), settings)
            self.catalog.thumbnails.turn_image(roll_id, name, quarter_turns, flip)  # si vede subito
            if self.job.running:
                self._turned.add((roll_id, name))
            changed.append(name)
        self._last_step = None
        if changed and roll_id == self.roll_id:
            self._roll_cache = None
            self.refresh_frames()
            self.thumb_timer.start()
            if self.name in changed:
                self.edit_key = None  # riletto dal catalogo
                self._request_preview()
        elif changed:
            self._retry_thumbnails(roll_id)
        return len(names) - len(changed)

    def _retry_thumbnails(self, roll_id: int) -> None:
        self._others_sent.pop(roll_id, None)
        self._others_gave_up.discard(roll_id)
        self.others_timer.start()

    def scans_relinked(self, roll_id: int) -> None:
        """Scansioni sparite o ritrovate (dalla Libreria): percorsi riletti, miniature in
        sospeso. Una miniatura che manca si rifà, se la sua foto è stata misurata; se no il rullino si
        sta già rimisurando (`LibraryPage._resume_if_needed`)."""
        if roll_id not in self.measuring:
            store = self.catalog.thumbnails
            measures = (store.measures(roll_id) or {}).get("frames", {})
            self._set_stale(roll_id, add=[
                f.name for f in self.catalog.frames(roll_id)
                if f.exists and f.name in measures and not measures[f.name].get("error")
                and not store.image_path(roll_id, f.name).is_file()])
        if roll_id == self.roll_id:
            self.open_frame(roll_id, self.name)
            self.thumb_timer.start()
        else:
            self._retry_thumbnails(roll_id)

    # ------------------------------------------------------------------ misure e anteprima
    @property
    def measuring_text(self) -> str:
        """Il testo della misura in corso del rullino mostrato ("" = nessuna)."""
        return self.measuring.get(self.roll_id, "") if self.roll_id is not None else ""

    def set_measuring(self, roll_id: int, text: str) -> None:
        """La Libreria sta misurando un rullino: si ricorda per quel rullino; se è quello
        mostrato, al posto dell'anteprima lo stato e il pulsante Annulla."""
        started = roll_id not in self.measuring
        self.measuring[roll_id] = text
        if roll_id == self.roll_id:
            self._message(text, self.tr("Cancel"))
            self._update_devbar()
            if started:
                self._refresh_panels()  # pannelli spenti durante la misura

    def roll_measured(self, roll_id: int) -> None:
        """Misura finita, fallita o fermata: si rilegge tutto (misure e miniature nuove)."""
        self.measuring.pop(roll_id, None)
        # Si rilegge dal disco: rimisura finita = cartella nuova senza miniature da rifare;
        # annullata o fallita = cartella di prima, con quelle ancora da rifare
        self._stale.pop(roll_id, None)
        if roll_id == self.roll_id:
            self.job.forget()
            if roll_id in {r.id for r in self.catalog.rolls()}:
                self.open_frame(roll_id, self.name)

    def roll_removed(self, roll_id: int) -> None:
        """Rullino tolto dal catalogo (Libreria): lo Sviluppo non mostra più nulla di suo."""
        self.measuring.pop(roll_id, None)
        self._stale.pop(roll_id, None)
        if self.edit_key is not None and self.edit_key[0] == roll_id:
            self.save_timer.stop()  # niente da salvare in un rullino che non c'è più
            self.dirty, self.edit_key, self.edit, self.edit_error = False, None, None, None
        self.reload_rolls()
        if roll_id == self.roll_id:
            self.end_crop(False, request=False)
            self.roll_id, self.name, self.frames = None, None, {}
            self.job.next_number()  # un'anteprima in arrivo non si mostra
            self.filmstrip.clear()
            self._show_nothing()

    def frames_removed(self, roll_id: int, names: list[str]) -> None:
        """Fotogrammi tolti dal catalogo: via i loro passi di Ctrl+Z, le miniature in
        sospeso e le modifiche non salvate; se era aperto, si apre il vicino. Gli altri
        fotogrammi non cambiano (stesse misure)."""
        removed = set(names)
        for steps in (self._undo, self._redo):
            for key in [k for k in steps if k[0] == roll_id and k[1] in removed]:
                del steps[key]
        self._turned -= {(roll_id, name) for name in removed}
        if roll_id in self._stale:
            self._stale[roll_id] -= removed  # su disco l'ha già fatto il catalogo
        if self.last_frame.get(roll_id) in removed:
            self.last_frame.pop(roll_id)
        if self.edit_key is not None and self.edit_key[0] == roll_id and self.edit_key[1] in removed:
            self.end_crop(False, request=False)
            self.save_timer.stop()  # niente da salvare per un fotogramma che non c'è più
            self.dirty, self.edit_key, self.edit, self.edit_error = False, None, None, None
        if roll_id != self.roll_id:
            return
        order = list(self.frames)
        name = self.name
        if name in removed:
            first = order.index(name)
            rest = ([n for n in order[first:] if n not in removed]
                    + [n for n in reversed(order[:first]) if n not in removed])
            name = rest[0] if rest else None
        self.open_frame(roll_id, name)

    def remeasure(self) -> None:
        if self.roll_id is not None:
            self.end_crop(True)  # la misura usa i ritagli salvati
            self.flush_save()
            self.remeasureRequested.emit(self.roll_id)

    def _action(self) -> None:
        """Il pulsante sotto il messaggio: Annulla durante la misura, altrimenti Rimisura."""
        if self.measuring_text:
            self.cancelMeasureRequested.emit(self.roll_id)
        else:
            self.remeasure()

    def _show_nothing(self) -> None:
        self.title.setText(self.tr("No frame"))
        self.chip.hide()
        self.preview.set_counter("")
        self.reload_rolls()
        self.panel.set_histogram(None, None)
        self._refresh_panels()
        self._message(self.tr("No frame to develop.\nImport a roll, then open a frame from "
                                         "the Library (D or double click)."))

    def _update_devbar(self) -> None:
        if self.name is None:
            self._show_nothing()
            return
        frame = self.frames[self.name]
        sessions = list(self.catalog.roll_data(self.roll_id)["sessions"])
        label = self.filmstrip.currentItem().data(ROLE_LABEL) if self.filmstrip.currentItem() else ""
        self.title.setText(self.tr("{0} · {1} · session {2}").format(label, frame.path.name,
                                                                     sessions.index(frame.session) + 1))
        self.preview.set_counter(f"{label} / {len(self.frames)}")  # contafotogrammi sopra la foto
        info = self.catalog.thumbnails.frame_info(self.roll_id, self.name)
        codes = self._warning_codes(self.name)
        if not frame.exists:
            codes = ["scan_missing", *[c for c in codes if c != "scan_missing"]]
        warnings = warning_texts(codes)
        if info is None and not codes:
            text, style = self.tr("Not measured yet"), "chipMuted"
        elif codes:
            count = len(warnings)  # stesso numero delle voci mostrate
            text = self.tr("1 warning") if count == 1 else self.tr("{0} warnings").format(count)
            style = "chipWarn"
        else:
            found = info.found or self._crop_of(self.name) is not None  # ritagliato a mano: a posto
            text, style = self.tr("Frame found") if found else self.tr("Frame not found"), (
                "chipOk" if found else "chipWarn")
        self.chip.setText(("!  " if style == "chipWarn" else "✓  " if style == "chipOk" else "") + text)
        self.chip.setToolTip(bulleted(warnings))
        self.chip.setAccessibleName(text + ". " + "\n".join(warnings))
        self.chip.setAccessibleDescription(" ")  # se no i lettori di schermo leggono l'HTML del suggerimento
        if self.chip.objectName() != style:
            self.chip.setObjectName(style)
            self.chip.style().unpolish(self.chip)
            self.chip.style().polish(self.chip)
        # "Frame found" non si mostra, l'etichetta compare solo se c'è qualcosa da dire
        self.chip.setVisible(style != "chipOk")

    def _request_preview(self, placeholder: tuple[QImage, QImage | None] | None = None, keep: bool = False,
                         draft: bool = False) -> None:
        """Chiede l'anteprima del fotogramma corrente (vince sempre l'ultima richiesta).

        Velocità (circa 1,1-1,5 s a fotogramma nel thread): un
        fotogramma già visto viene dalla memoria, subito; altrimenti si mostra subito un
        segnaposto (`placeholder`, es. l'immagine girata dopo una rotazione, o la miniatura
        grande del provino) e il calcolo vero la sostituisce quando è pronto. `keep` (cursori,
        spunte, confronto: stesso fotogramma): resta l'immagine di adesso fino al risultato."""
        if not draft:  # bozza: stesso fotogramma, la barra non cambia (e costa letture dal disco)
            self._update_devbar()
            self.final_timer.stop()  # questa richiesta è già quella intera
            self.flush_save()  # salvata ORA: la miniatura si ricava da questa anteprima
        self.prefetch_timer.stop()
        changed = self._ensure_edit()
        if changed or not keep:
            self._refresh_panels()
        if self.name is None:
            self.job.next_number()  # un risultato in arrivo non si mostra più
            return
        self.last_frame[self.roll_id] = self.name
        if self.measuring_text:
            self._message(self.measuring_text, self.tr("Cancel"))
            return
        frame = self.frames[self.name]
        number = self.job.next_number()
        if not frame.exists:
            self.panel.set_histogram(None, None)
            self._message(self.tr("The scan is no longer where it was:\n{0}\n\nIf you moved it, open "
                                             "the Library and choose “Find the folder…”. The other frames "
                                             "of the roll work as usual.").format(frame.path))
            return
        try:
            request = self._make_request(self.name, number)
        except RollSpecError as error:  # es. campo piatto o scatto di base spostati
            self._message(self.tr("The roll cannot be read:\n{0}").format(error.detail))  # mai il codice interno
            return
        if request is None:
            self._message(
                self.tr("The measurements of this roll are missing or from an older version of Camera "
                        "Oscura.\nRe-measure the roll to develop it: picks, rejects and rotations are kept."),
                self.tr("Re-measure the roll"))
            return
        if self.cropping:  # rotazione o Rifletti possono essere cambiati
            size = self.crop_view.scan
            self.crop_view.set_orientation(self._turns(size), self.edit.geometry.flip)
        cached = self.memory.get(request.key)
        if cached is not None:  # già visto con queste impostazioni: subito
            self.memory.move_to_end(request.key)
            self._show_images(cached)
            self.job.mark_shown(number)  # una bozza più vecchia in arrivo non la copre
            self.prefetch_timer.start()
            if self.stale_thumbnails:  # nessun calcolo da cui ricavare la miniatura: ci pensa il timer
                self.thumb_timer.start()
            return
        if draft:
            request = replace(request, draft=True)
        elif self.name in self.stale_thumbnails and self.edit_error is None and not self.cropping:
            # La miniatura di questo fotogramma dall'anteprima intera appena sviluppata (le
            # impostazioni sono state appena salvate): niente attesa né secondo sviluppo
            request = replace(request, thumbnail_self=True)
        if keep and self.preview.positive is not None:
            pass  # cursore o confronto: resta l'immagine di adesso (etichetta "Computing…" se lungo)
        elif placeholder is None:
            path = self.catalog.thumbnails.image_path(self.roll_id, self.name)
            image = QImage(str(path)) if path.is_file() else QImage()
            placeholder = (image, None) if not image.isNull() else None
        if placeholder is not None:
            self.preview.set_images(*placeholder, draft=True)  # segnaposto: misura dello zoom invariata
        elif self.preview.positive is None:  # niente da mostrare intanto
            self.preview.set_message(self.tr("Computing the preview…"))
        self.job.submit(request)

    def _roll_inputs(self) -> tuple:
        """File del rullino e misure del rullino mostrato, letti una volta: durante il
        trascinamento di un cursore ogni movimento è una richiesta, e rileggerli ogni volta
        (SQLite, JSON, controllo dei file) rallentava il thread principale. Si rileggono
        quando cambiano (`_roll_cache = None`: rullino aperto o rimisurato, profilo, rotazione)."""
        if self._roll_cache is None or self._roll_cache[0] != self.roll_id:
            spec = self.catalog.roll_spec(self.roll_id)
            measures = self.catalog.thumbnails.measures(self.roll_id)
            key = (hashlib.sha256(json.dumps(measures, sort_keys=True).encode("utf-8")).hexdigest()[:16]
                   if isinstance(measures, dict) else "")
            self._roll_cache = (self.roll_id, spec, measures, key)
        return self._roll_cache[1:]

    def _make_request(self, name: str, number: int, prefetch: bool = False,
                      thumbnails: bool = False) -> PreviewRequest | None:
        """La richiesta per un fotogramma; None se le misure mancano o sono vecchie.
        `thumbnails`: porta anche le miniature del provino da rifare (solo dopo il timer)."""
        spec, measures, measures_key = self._roll_inputs()
        if not isinstance(measures, dict) or measures.get("measures_version") != MEASURES_VERSION:
            return None
        if name == self.name and self.edit is not None:
            settings = self.edit  # quelle dei pannelli, anche se non ancora salvate
        else:
            try:
                settings = self.catalog.frame_settings(self.roll_id, name)
            except SettingsError:
                return None  # vicino con impostazioni illeggibili: non si prepara in anticipo
        whole = self.cropping and name == self.name and not thumbnails
        if whole:  # si ritaglia sulla scansione intera
            settings = replace(settings, frame_only=False,
                               geometry=replace(settings.geometry, manual_crop=WHOLE_SCAN))
        data = settings_to_dict(settings)
        key = json.dumps([self.roll_id, name, measures_key, data, self._compare_mode(), self.optimized], sort_keys=True)
        conversion_key = self._conversion_key(name, measures_key, settings)
        thumbs, thumb_keys = {}, {}
        if thumbnails:  # impostazioni dal catalogo, già salvate (flush_save prima)
            for n in self.stale_thumbnails:
                if n in self.frames:
                    thumbs[n] = self.catalog.frame_settings(self.roll_id, n, fallback=True)
                    thumb_keys[n] = self._conversion_key(n, measures_key, thumbs[n])
        spec_frame = next(f for f in spec.frames if f.name == name)
        return PreviewRequest(number, self.roll_id, spec, spec_frame, settings, measures, measures_key,
                              thumbs, self.catalog.thumbnails, key=key, prefetch=prefetch,
                              compare=self._compare_mode(), conversion_key=conversion_key, thumbnail_keys=thumb_keys,
                              optimized=self.optimized, whole=whole)

    def _conversion_key(self, name: str, measures_key: str, settings: Settings) -> str:
        """La chiave della conversione in memoria nel thread: senza i cursori di conversione,
        che il thread applica sopra (preview_job.py)."""
        data = conversion_dict(without_conversion_sliders(settings))
        return json.dumps([self.roll_id, name, measures_key, data, self.optimized], sort_keys=True)

    def _refresh_thumbnails(self) -> None:
        """Fermi sui cursori da THUMB_DELAY_MS: si salva e si rifanno le miniature del provino
        in sospeso del rullino mostrato, sempre con le impostazioni appena salvate. Senza
        anteprima (`thumbnails_only`); dalla conversione in memoria quando c'è (circa 1 s),
        altrimenti dal RAW. Se una richiesta dell'utente la ferma, riparte dopo."""
        self.flush_save()
        if self.stopped or self.name is None or self.measuring_text or not self.stale_thumbnails:
            return
        if self.job.busy_with_user_request or self._dragging():
            self.thumb_timer.start()  # prima l'anteprima che l'utente aspetta (e il trascinamento)
            return
        try:
            request = self._make_request(self.name, -1, prefetch=True, thumbnails=True)
        except RollSpecError:
            return
        if request is not None and request.thumbnails:
            self.job.submit(replace(request, thumbnails_only=True))

    def refresh_other_thumbnails(self) -> None:
        """Le miniature del provino rimaste da rifare (`stale.json`) nei rullini non mostrati qui,
        così dopo un riavvio non restano vecchie nella Libreria anche senza aprire quel rullino
        nello Sviluppo. Un rullino alla volta, come richiesta solo di miniature (si ferma per le
        richieste dell'utente); quelle già valide non si toccano."""
        if self.stopped or self.catalog is None:
            return
        if self.job.running or self._dragging():
            self.others_timer.start()  # prima il lavoro in corso
            return
        for roll in self.catalog.rolls():
            if roll.id == self.roll_id or roll.id in self.measuring or roll.id in self._others_gave_up:
                continue
            request = self._stale_request(roll.id)
            if request is None:
                continue
            names = frozenset(request.thumbnails)
            if self._others_sent.get(roll.id) == names:  # tornato uguale: nessun progresso, basta
                self._others_gave_up.add(roll.id)
                continue
            self._others_sent[roll.id] = names
            self.job.submit(request)
            return

    def _job_idle(self, busy: bool) -> None:
        """Lavoro tornato libero: il giro delle miniature riparte (anche se la richiesta è stata
        fermata prima di fare una miniatura, quando `thumbnailsMade` non arriva). Fermata da una
        richiesta dell'utente: non conta come mancanza di progresso."""
        if busy or self.stopped:
            return
        if self.job.last_interrupted:
            self._others_sent.clear()
        self.others_timer.start()

    def _stale_request(self, roll_id: int) -> PreviewRequest | None:
        """Richiesta solo di miniature per le voci in sospeso di un rullino; None se non ce ne
        sono o se le misure mancano / sono vecchie (allora restano in sospeso)."""
        names = self._stale_of(roll_id)
        present = {f.name for f in self.catalog.frames(roll_id)}
        if names - present:  # fotogrammi tolti dal rullino: la voce non serve più
            self._set_stale(roll_id, remove=names - present)
        names = self._stale_of(roll_id) & present
        if not names:
            return None
        try:
            spec = self.catalog.roll_spec(roll_id)
        except RollSpecError:
            return None
        measures = self.catalog.thumbnails.measures(roll_id)
        if not spec.frames or not isinstance(measures, dict) or measures.get("measures_version") != MEASURES_VERSION:
            return None
        key = hashlib.sha256(json.dumps(measures, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        thumbs = {n: self.catalog.frame_settings(roll_id, n, fallback=True) for n in sorted(names)}
        return PreviewRequest(-1, roll_id, spec, spec.frames[0], next(iter(thumbs.values())), measures, key,
                              thumbs, self.catalog.thumbnails, prefetch=True, thumbnails_only=True,
                              optimized=self.optimized)

    def _remember(self, result: PreviewResult) -> tuple | None:
        """Tiene in memoria le ultime anteprime calcolate (MEMORY_FRAMES): positivo, immagine
        del confronto, confronto, istogramma, luci."""
        if result.error or not result.key:
            return None
        images = (to_qimage(result.positive), to_qimage(result.left), result.compare, result.histogram,
                  result.highlights)
        if result.draft:
            return images  # la bozza si mostra ma non si tiene: arriva quella intera
        self.memory[result.key] = images
        self.memory.move_to_end(result.key)
        while len(self.memory) > MEMORY_FRAMES:
            self.memory.popitem(last=False)
        return images

    def _show_images(self, images: tuple, draft: bool = False) -> None:
        positive, left, compare, histogram, highlights = images
        if self.cropping:  # la scansione intera; istogramma e luci restano quelli della foto ritagliata
            self.crop_view.set_image(positive)
            return
        self.preview.set_images(positive, left, compare, draft=draft)
        self.panel.set_histogram(histogram, highlights)

    def _prefetch(self) -> None:
        """Fermi su un fotogramma: si preparano il successivo e il precedente, uno alla volta.
        Mai mentre un cursore è premuto: la conversione di un vicino (fino a 3 s dal RAW) non si
        può interrompere e fermerebbe le bozze del trascinamento)."""
        if self.stopped or self.name is None or self.measuring_text or self.job.busy_with_user_request:
            return
        if self._dragging():  # cursore o bordo di un pannello
            self.prefetch_timer.start()  # si riprova dopo
            return
        names = list(self.frames)
        index = names.index(self.name)
        for neighbour in (index + 1, index - 1):
            if not 0 <= neighbour < len(names) or not self.frames[names[neighbour]].exists:
                continue
            try:
                request = self._make_request(names[neighbour], -1, prefetch=True)
            except RollSpecError:
                return
            if request is not None and request.key not in self.memory:
                self.job.submit(request)
                return

    def _prefetched(self, result: PreviewResult) -> None:
        if self.stopped:
            return
        self._remember(result)
        if not result.error and not self.stopped:
            self.prefetch_timer.start()  # il prossimo vicino, se manca

    def _thumbnails_made(self, roll_id: int, made: dict[str, Settings]) -> None:
        """Miniature rifatte, con le impostazioni usate: tolte da quelle da rifare del LORO rullino (anche se nel frattempo
        se ne mostra un altro), poi striscia e provino della Libreria si aggiornano."""
        if self.stopped or roll_id not in {r.id for r in self.catalog.rolls()}:
            return
        done = []
        present = {f.name for f in self.catalog.frames(roll_id)}
        names = [n for n in made if n in present]  # tolto dal catalogo nel frattempo
        for name in names:
            current = self.catalog.frame_settings(roll_id, name, fallback=True)
            if (roll_id, name) not in self._turned and settings_to_dict(made[name]) == settings_to_dict(current):
                done.append(name)  # altrimenti cambiato ancora: resta da rifare
        self._set_stale(roll_id, remove=done)
        turned = {(roll_id, n) for n in names} & self._turned
        self._turned -= turned
        if done or turned:
            self._others_sent.pop(roll_id, None)  # progresso: il prossimo invio non è "tornato uguale"
        if roll_id == self.roll_id:  # le modifiche appena salvate: segno "modificato" aggiornato
            self._read_edits()
        for name in names:
            if roll_id == self.roll_id and name in self.frames:
                for row in range(self.filmstrip.count()):
                    if self.filmstrip.item(row).data(ROLE_NAME) == name:
                        self._fill_item(self.filmstrip.item(row))
            self.thumbnailChanged.emit(roll_id, name)
        if self.stale_thumbnails and not self.thumb_timer.isActive():
            self.thumb_timer.start()  # cambiate ancora, o fermate da una richiesta dell'utente
        self.others_timer.start()  # il prossimo rullino con miniature in sospeso

    def _show_result(self, result: PreviewResult) -> None:
        if self.stopped or result.name != self.name:
            return
        if result.error:
            self.panel.set_histogram(None, None)
            self._message(self.tr("The preview could not be made: {0}").format(
                warning_text(result.error)) + (f"\n{result.detail}" if result.detail else ""))
            return
        if result.whole != self.cropping:  # bozza chiesta prima di cominciare o finire il ritaglio
            self._remember(result)
            return
        self._show_images(self._remember(result), draft=result.draft)
        if not result.draft:
            self.prefetch_timer.start()
            if self.stale_thumbnails and not self.thumb_timer.isActive():
                self.thumb_timer.start()  # miniature rimaste (es. fermate da questa richiesta)

    # ------------------------------------------------------------------ chiusura
    def stop(self) -> None:
        """Alla chiusura della finestra (il catalogo si chiude subito dopo): le modifiche in
        sospeso si salvano; niente più lavori né preparazioni in anticipo, nemmeno da segnali
        ancora in coda."""
        if self.roll_id is not None and not self.stopped:
            # Un campo dei dati del rullino in modifica: si salva ORA. Il suo "modifica finita"
            # arriverebbe quando perde il focus, cioè dopo la chiusura del catalogo
            self.roll_panel.commit()
        self.end_crop(True, request=False)
        self.flush_save()
        self.stopped = True
        self.prefetch_timer.stop()
        self.final_timer.stop()
        self.thumb_timer.stop()
        self.others_timer.stop()
        self.job.stop()

    def current(self) -> tuple[int | None, str | None]:
        return self.roll_id, self.name
