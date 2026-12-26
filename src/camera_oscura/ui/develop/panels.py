"""I pannelli di destra dello Sviluppo: istogramma, Conversion, Geometry e i pannelli dei
cursori del registro.

Nessun comando scritto a mano: i cursori vengono dal registro delle regolazioni
(core/adjustments, un pannello per ogni PANEL_LABELS), spunte e cursori della geometria e
della conversione da core/controls.py. Aggiungere un modulo al registro = un cursore in più
qui, senza toccare questo file.

Regole: ogni comando ha un'etichetta visibile e un
pallino ⓘ con la spiegazione (anche da tastiera); i valori stanno su una riga; i cursori si
muovono con le frecce (passo del registro) e PagSu/PagGiù, il doppio clic o Backspace li
riportano al valore di partenza; la rotellina NON cambia un cursore (fa scorrere il
pannello, come per i menu a tendina). Le sezioni si chiudono con un clic
sull'intestazione (un pulsante: anche Invio / Spazio) e restano come le si lascia.

Il pannello non salva e non calcola nulla: dice cosa è cambiato (`edited`) e la pagina
aggiorna impostazioni, anteprima e catalogo.
"""

from __future__ import annotations

import math
import re
from dataclasses import replace

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QEvent, QPointF, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QSlider, QStyle, QStyleOptionSlider,
    QToolButton, QVBoxLayout, QWidget,
)

from camera_oscura.core import adjustments
from camera_oscura.core.adjustments import PANEL_BASIC, PANEL_EFFECTS, PANEL_LABELS, Parameter
from camera_oscura.core.controls import CONVERSION_TOGGLES, FLIP, GEOMETRY_SLIDERS, GEOMETRY_TOGGLES, Toggle
from camera_oscura.core.histogram import Histogram
from camera_oscura.core.render import HighlightStats, Settings
from camera_oscura.ui.dialogs.import_roll import info_button
from camera_oscura.ui.dialogs.settings import section_title
from camera_oscura.ui import motion
from camera_oscura.ui.keys import native_keys
from camera_oscura.ui.prefs import pref_bool
from camera_oscura.ui.themes.theme import keyboard_focus, svg_icon
from camera_oscura.ui.widgets.segments import equal_segments

MAX_HEIGHT = 16777215  # QWIDGETSIZE_MAX: nessun limite
SECTIONS_KEY = "develop/sections/"  # + id della sezione: aperta (True) o chiusa
# Condivise con Impostazioni › Develop (stessa chiave, una sola impostazione)
ONE_OPEN_KEY = "develop/one_section_open"  # un solo pannello aperto alla volta (di partenza no)
CHANNELS_KEY = "develop/histogram_channels"  # canali dell'istogramma mostrati, es. "LRGB"
CHANNELS = "LRGB"


def stored_one_open(prefs: QSettings) -> bool:
    """Acceso solo con un "true" vero: tutto il resto (anche rovinato) = spento, la partenza."""
    return pref_bool(prefs, ONE_OPEN_KEY, False)


def stored_channels(prefs: QSettings) -> str:
    """I canali scelti, in ordine L R G B; testo rovinato o nessun canale = tutti."""
    value = prefs.value(CHANNELS_KEY, CHANNELS)
    chosen = "".join(c for c in CHANNELS if isinstance(value, str) and c in value.upper())
    return chosen or CHANNELS
LOG_STEPS = 1000  # posizioni del cursore a scala logaritmica (temperatura)
# Sezioni fatte di gruppi: ogni modulo ha il suo sottotitolo ("Grain" in Effects,
# che potrà contenere altri gruppi)
GROUP_TITLES = {PANEL_EFFECTS}
# Riga grigia breve prima di questi moduli (come Lightroom): bilanciamento del bianco | toni | presenza
RULE_BEFORE = {"exposure", "presence"}


def panel_rule() -> QHBoxLayout:
    """Separatore breve e centrato (metà del pannello), non a tutta larghezza."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 8, 0, 8)
    line = QFrame()
    line.setObjectName("panelRule")
    row.addStretch(1)
    row.addWidget(line, 2)
    row.addStretch(1)
    return row

# Dove va una modifica (vedi apply_edit)
EDIT_ADJUSTMENT = "adjustment"  # cursore del registro: Settings.adjustments
EDIT_GEOMETRY = "geometry"  # campo di GeometrySettings
EDIT_SETTINGS = "settings"  # campo di Settings (spunte della conversione)


def apply_edit(settings: Settings, kind: str, key: str, value) -> Settings:
    """Le impostazioni con una modifica del pannello (copia: `Settings` non cambia mai)."""
    if kind == EDIT_ADJUSTMENT:
        return replace(settings, adjustments={**adjustments.check(settings.adjustments), key: float(value)})
    if kind == EDIT_GEOMETRY:
        return replace(settings, geometry=replace(settings.geometry, **{key: value}))
    if kind == EDIT_SETTINGS:
        return replace(settings, **{key: value})
    raise ValueError(f"modifica sconosciuta: {kind}")


def format_value(parameter: Parameter, value: float) -> str:
    """Il valore come lo mostra il pannello: "5400 K", "+0.30 EV", "−35", "1.0%"."""
    minus = "−"  # il segno meno tipografico, non il trattino
    if parameter.unit == "K":
        return f"{value:.0f} K"
    decimals = max(0, -int(math.floor(math.log10(parameter.step)))) if parameter.step < 1 else 0
    text = f"{abs(value):.{decimals}f}"
    if parameter.unit == "%":
        return f"{text}%"
    # "+" solo per i cursori che vanno anche sotto zero: la grana (0..100) si legge "50", non "+50"
    plus = "+" if value > 0 and parameter.minimum < 0 else ""
    signed = (minus if value < 0 else plus) + text
    if parameter.unit == "°":
        return f"{signed}°"
    return f"{signed} {parameter.unit}" if parameter.unit else signed


_NUMBER = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(\S*)")


def parse_value(parameter: Parameter, text: str) -> float | None:
    """Il numero scritto a mano nel campo del valore: accetta il meno tipografico, la virgola
    decimale e l'unità del cursore ("5400 K", "−0,5 EV", "1.0%"). None = non è un numero.
    Fuori scala: portato al limite più vicino, come fa Lightroom."""
    match = _NUMBER.fullmatch(text.strip().replace("−", "-").replace(",", "."))
    if match is None or match.group(2) not in ("", parameter.unit):
        return None
    value = float(match.group(1))
    return min(parameter.maximum, max(parameter.minimum, value))


class _ValueEdit(QLineEdit):
    """Il valore a destra del cursore, modificabile: clic, scrivi, Invio (o clic altrove);
    Esc annulla. Con il focus i tasti sono suoi: le lettere e le frecce non diventano
    scorciatoie della finestra (P, X, fotogramma precedente / successivo...)."""

    cancelled = Signal()
    OWN_KEYS = (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End, Qt.Key_Backspace, Qt.Key_Delete,
                Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter)

    def event(self, event) -> bool:
        if event.type() == QEvent.ShortcutOverride and (
                event.key() in self.OWN_KEYS or (event.text().isprintable() and event.text())):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
            self.clearFocus()
            return
        super().keyPressEvent(event)
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()  # conferma il numero, non anche il ritaglio in corso

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        # Sul valore mostrato un clic seleziona tutto (con Tab lo fa già Qt); mentre si scrive no
        if not self.isModified():
            self.selectAll()


# Tracce sfumate (colori della luce, uguali nei due temi): (posizione 0..1, colore)
TRACK_GRADIENTS = {
    "temperature": ((0.0, "#4f7cb0"), (0.5, "#cfc8b8"), (1.0, "#e7b048")),
    "tint": ((0.0, "#5fa04a"), (0.5, "#b8b0a6"), (1.0, "#c457a6")),
    "balance_red": ((0.0, "#2fb3b8"), (0.5, "#8f8a80"), (1.0, "#d2453a")),
    "balance_green": ((0.0, "#c457a6"), (0.5, "#8f8a80"), (1.0, "#5fa04a")),
    "balance_blue": ((0.0, "#d9b32e"), (0.5, "#8f8a80"), (1.0, "#4f7cb0")),
}
# Scritte agli estremi (Channel balance: il verso − è il complementare)
TRACK_ENDS = {
    "balance_red": (QT_TRANSLATE_NOOP("SliderRow", "More cyan"), QT_TRANSLATE_NOOP("SliderRow", "More red")),
    "balance_green": (QT_TRANSLATE_NOOP("SliderRow", "More magenta"), QT_TRANSLATE_NOOP("SliderRow", "More green")),
    "balance_blue": (QT_TRANSLATE_NOOP("SliderRow", "More yellow"), QT_TRANSLATE_NOOP("SliderRow", "More blue")),
}
HANDLE_RADIUS = 8  # metà della maniglia disegnata (14 px + bordo), uguale alla misura del foglio di stile


class _Slider(QSlider):
    """Un QSlider che ignora la rotellina (scorre il pannello) e torna al valore di partenza
    con il doppio clic o Backspace / Canc. Disegnato così: traccia sfumata per
    temperatura, tinta e bilanciamento; riempimento arancione dallo zero (cursori con lo zero al
    centro, con il segno dello zero) o dall'inizio (cursori da 0 in su, es. la grana); pallino
    chiaro grande."""

    gradient = None  # ((posizione, colore), ...) o None
    zero = None  # posizione (in passi del cursore) dello zero, per i cursori con lo zero al centro
    colors: dict = {}

    reset = Signal()
    # Tasti che con il focus sul cursore sono suoi: senza, le frecce della finestra (fotogramma
    # precedente / successivo) vincevano e il cursore non si muoveva
    OWN_KEYS = (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown,
                Qt.Key_Home, Qt.Key_End, Qt.Key_Backspace, Qt.Key_Delete)

    def event(self, event) -> bool:
        if event.type() == QEvent.ShortcutOverride and event.key() in self.OWN_KEYS:
            event.accept()
            return True
        return super().event(event)

    def wheelEvent(self, event) -> None:
        event.ignore()  # passa al pannello che lo contiene

    def _x(self, position: int) -> float:
        span = max(1, self.maximum() - self.minimum())
        return HANDLE_RADIUS + (position - self.minimum()) / span * (self.width() - 2 * HANDLE_RADIUS)

    def paintEvent(self, _event) -> None:
        c = self.colors
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        cy = self.height() / 2
        track = QRectF(HANDLE_RADIUS, cy - 3, self.width() - 2 * HANDLE_RADIUS, 6)
        if self.gradient:
            shade = QLinearGradient(track.left(), 0, track.right(), 0)
            for at, color in self.gradient:
                shade.setColorAt(at, QColor(color))
            p.setBrush(shade)
        else:
            p.setBrush(QColor(c.get("line2", "#3a342b")))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(track, 3, 3)
        x = self._x(self.value())
        if not self.gradient:
            start = self._x(self.zero) if self.zero is not None else track.left()
            p.setBrush(QColor(c.get("accent", "#e8913c")))
            p.drawRoundedRect(QRectF(min(start, x), track.top(), abs(x - start), track.height()), 3, 3)
            if self.zero is not None:  # il segno dello zero
                p.fillRect(QRectF(self._x(self.zero) - 1, cy - 6, 2, 12), QColor(c.get("text2", "#a69d8d")))
        p.setPen(QPen(QColor("#1b1209"), 2))
        p.setBrush(QColor("#f2ece2"))
        p.drawEllipse(QPointF(x, cy), 7, 7)
        if keyboard_focus(self):  # da tastiera: anello attorno al pallino
            p.setPen(QPen(QColor(c.get("accent", "#e8913c")), 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(x, cy), 10.5, 10.5)

    def mousePressEvent(self, event) -> None:
        """Clic sulla barra fuori dalla maniglia: il cursore salta subito lì (come Lightroom;
        Qt di suo avanzerebbe di una pagina), e si può continuare a trascinare."""
        if event.button() == Qt.LeftButton:
            option = QStyleOptionSlider()
            self.initStyleOption(option)
            handle = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
            if not handle.contains(event.position().toPoint()):
                groove = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderGroove, self)
                span = groove.width() - handle.width()
                x = round(event.position().x() - groove.x() - handle.width() / 2)
                self.setValue(QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), x, span))
        super().mousePressEvent(event)  # ora la maniglia è sotto il mouse: parte il trascinamento

    def mouseDoubleClickEvent(self, event) -> None:
        self.reset.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Backspace, Qt.Key_Delete):
            self.reset.emit()
            return
        super().keyPressEvent(event)


class SliderRow(QWidget):
    """Etichetta, ⓘ e valore sopra la traccia. Il cursore Qt lavora con
    interi: la posizione è (valore − minimo) / passo, o logaritmica per i kelvin (5000 K a
    circa un terzo della traccia, come in Lightroom, invece che al 6%)."""

    edited = Signal(str, float)  # id, valore

    def __init__(self, parameter: Parameter, scale: float = 1.0, parent=None) -> None:
        super().__init__(parent)
        self.parameter, self.scale = parameter, scale
        self.log = parameter.unit == "K" and parameter.minimum > 0
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 2, 0, 2)
        col.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.label = QLabel(QCoreApplication.translate("core", parameter.label))
        head.addWidget(self.label)
        if parameter.help:
            head.addWidget(info_button(QCoreApplication.translate("core", parameter.help)))
        head.addStretch(1)
        # Il valore si può anche scrivere (come in Lightroom)
        self.value_label = _ValueEdit()
        self.value_label.setObjectName("sliderValue")
        self.value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.value_label.setAccessibleName(self.tr("{0} value").format(QCoreApplication.translate("core", parameter.label)))
        widest = max(len(format_value(parameter, v)) for v in (parameter.minimum, parameter.maximum, -parameter.step))
        self.value_label.setFixedWidth(self.value_label.fontMetrics().horizontalAdvance("0" * (widest + 1)) + 12)
        self.value_label.editingFinished.connect(self._typed)
        self.value_label.cancelled.connect(lambda: self._show(self.value))
        head.addWidget(self.value_label)
        col.addLayout(head)
        self.slider = _Slider(Qt.Horizontal)
        self.slider.setFixedHeight(22)
        self.slider.setAccessibleName(QCoreApplication.translate("core", parameter.label))
        steps = LOG_STEPS if self.log else round((parameter.maximum - parameter.minimum) / parameter.step)
        self.slider.setRange(0, steps)
        self.slider.gradient = TRACK_GRADIENTS.get(parameter.id)
        if not self.slider.gradient and parameter.minimum < 0 < parameter.maximum and not self.log:
            self.slider.zero = round((0 - parameter.minimum) / parameter.step)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(max(1, steps // 20))
        self.slider.valueChanged.connect(self._moved)
        self.slider.reset.connect(lambda: self._emit(parameter.default))
        col.addWidget(self.slider)
        ends = TRACK_ENDS.get(parameter.id)
        if ends:  # "MORE CYAN" … "MORE RED" sotto la traccia
            row = QHBoxLayout()
            for text, align in zip(ends, (Qt.AlignLeft, Qt.AlignRight)):
                label = QLabel(self.tr(text).upper())
                label.setObjectName("trackEnd")
                label.setAlignment(align)
                row.addWidget(label, 1)
            col.addLayout(row)
        self.value = parameter.default
        self.set_value(parameter.default)

    def _position(self, value: float) -> int:
        p = self.parameter
        if self.log:
            return round(LOG_STEPS * math.log(value / p.minimum) / math.log(p.maximum / p.minimum))
        return round((value - p.minimum) / p.step)

    def _from_position(self, position: int) -> float:
        p = self.parameter
        if self.log:  # kelvin interi: arrotondare al passo (50) bloccava le frecce
            value = p.minimum * (p.maximum / p.minimum) ** (position / LOG_STEPS)
            return float(min(p.maximum, max(p.minimum, round(value))))
        return min(p.maximum, max(p.minimum, round(p.minimum + position * p.step, 6)))

    def set_value(self, value: float) -> None:
        """Mostra un valore senza segnalare una modifica (il valore è come lo vede l'utente)."""
        self.value = value
        self.slider.blockSignals(True)
        self.slider.setValue(self._position(value))
        self.slider.blockSignals(False)
        self._show(value)

    def _show(self, value: float) -> None:
        text = format_value(self.parameter, value)
        self.value_label.setText(text)
        self.slider.setAccessibleDescription(text)

    def _moved(self, position: int) -> None:
        """Il cursore si è mosso: il valore segue la posizione, la posizione NON si riallinea al
        valore (riallinearla riportava il cursore indietro e le frecce non lo muovevano più)."""
        value = self._from_position(position)
        if value == self.value:
            return
        self.value = value
        self._show(value)
        self.edited.emit(self.parameter.id, value * self.scale)

    def _typed(self) -> None:
        """Invio (o clic altrove) nel campo del valore: il cursore va lì, al passo del cursore
        (i kelvin interi); fuori scala al limite; un testo che non è un numero torna com'era."""
        value = parse_value(self.parameter, self.value_label.text())
        if value is None:
            self._show(self.value)
        else:
            self._emit(float(round(value)) if self.log else self._from_position(self._position(value)))
        # Come Lightroom: dopo Invio (o clic altrove) né selezione né barretta; un nuovo clic
        # sul numero lo seleziona di nuovo (mouseReleaseEvent di _ValueEdit)
        self.value_label.deselect()
        self.value_label.clearFocus()

    def _emit(self, value: float) -> None:
        """Valore dato (doppio clic, Backspace, Reset, scritto a mano): cursore riallineato,
        modifica se cambia."""
        changed = value != self.value
        self.set_value(value)
        if changed:
            self.edited.emit(self.parameter.id, value * self.scale)


class ToggleRow(QWidget):
    """Spunta, valore a destra (es. "found", "−0.8°") e ⓘ."""

    edited = Signal(str, bool)

    def __init__(self, toggle: Toggle, parent=None) -> None:
        super().__init__(parent)
        self.toggle = toggle
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 1, 0, 1)
        row.setSpacing(6)
        self.box = QCheckBox(QCoreApplication.translate("core", toggle.label))
        self.box.setProperty("inactive", False)
        self.box.toggled.connect(lambda on: self.edited.emit(toggle.id, on))
        row.addWidget(self.box)
        row.addStretch(1)
        self.value_label = QLabel()
        self.value_label.setObjectName("mono")
        row.addWidget(self.value_label)
        row.addWidget(info_button(QCoreApplication.translate("core", toggle.help)))

    def set_state(self, checked: bool, value: str = "", enabled: bool = True) -> None:
        self.box.blockSignals(True)
        self.box.setChecked(checked)
        self.box.blockSignals(False)
        self.box.setEnabled(enabled)
        if self.box.property("inactive") == enabled:  # si vede che non agisce (foglio di stile)
            self.box.setProperty("inactive", not enabled)
            self.box.style().unpolish(self.box)
            self.box.style().polish(self.box)
        self.value_label.setText(value)


class _Clip(QWidget):
    """Riquadro attorno al contenuto di una sezione: può essere più basso del contenuto, che resta alla
    sua altezza giusta e viene tagliato sotto. Senza, mentre la sezione si apre il layout comprimeva
    pulsanti e scritte uno sull'altro."""

    def __init__(self, body: QWidget) -> None:
        super().__init__()
        self.body = body
        body.setParent(self)
        body.installEventFilter(self)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (nome di Qt)
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        body = self.body
        return body.heightForWidth(width) if body.hasHeightForWidth() else body.sizeHint().height()

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.body.sizeHint()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.body.minimumSizeHint()

    def _place(self) -> None:
        self.body.resize(self.width(), max(self.height(), self.heightForWidth(self.width())))

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._place()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.LayoutRequest:  # righe aggiunte, tolte o cambiate
            self.updateGeometry()
            self._place()
        return False


class Section(QWidget):
    """Una sezione richiudibile: intestazione (pulsante con freccia, titolo, riepilogo) e il
    contenuto, con l'eventuale "Reset" in fondo a destra (non
    disturba il riepilogo e si vede solo a sezione aperta). Aperta o chiusa si ricorda nelle
    preferenze."""

    resetRequested = Signal()

    def __init__(self, section_id: str, title: str, prefs: QSettings, reset: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.section_id, self.prefs = section_id, prefs
        # Scheda d'archivio: riquadro con l'angolo in alto a destra più tondo,
        # bordo arancione quando è aperta (proprietà "open" nel foglio di stile)
        self.setObjectName("sectionCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        col = QVBoxLayout(self)
        col.setContentsMargins(2, 2, 2, 2)
        col.setSpacing(0)
        head = self.head = QFrame()
        head.setObjectName("sectionHead")
        row = QHBoxLayout(head)
        row.setContentsMargins(8, 2, 10, 2)
        row.setSpacing(6)
        self.ink = QColor("#a69d8d")  # colore della freccia (text2 del tema)
        self.header = QPushButton(title)  # QPushButton: il titolo si allinea a sinistra
        self.header.setObjectName("sectionHeader")
        self.header.setCheckable(True)
        self.header.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.header.setCursor(Qt.PointingHandCursor)
        self.header.toggled.connect(self._toggled)
        row.addWidget(self.header, 1)
        self.summary = QLabel()
        self.summary.setObjectName("mono")
        row.addWidget(self.summary)
        self.chevron = QLabel()
        self.chevron.setFixedSize(16, 16)
        row.addWidget(self.chevron)
        col.addWidget(head)
        self.body = QWidget()
        self.body.setObjectName("sectionBody")
        body = QVBoxLayout(self.body)
        body.setContentsMargins(10, 6, 10, 10)
        body.setSpacing(6)
        self.content = QVBoxLayout()
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(6)
        body.addLayout(self.content)
        self.reset_button = None
        if reset:
            self.reset_button = QToolButton()
            self.reset_button.setObjectName("linkButton")
            self.reset_button.setText(self.tr("Reset"))
            self.reset_button.setAccessibleName(self.tr("Reset {0}").format(title))
            self.reset_button.clicked.connect(self.resetRequested)
            bottom = QHBoxLayout()
            bottom.addStretch(1)
            bottom.addWidget(self.reset_button)
            body.addLayout(bottom)
        self.clip = _Clip(self.body)
        col.addWidget(self.clip)
        self._sliding = None  # l'animazione in corso
        is_open = prefs.value(SECTIONS_KEY + section_id, True)
        self.header.setChecked(is_open in (True, "true"))
        self._toggled(self.header.isChecked(), save=False)

    def _toggled(self, is_open: bool, save: bool = True) -> None:
        self._slide(is_open, animated=save)
        self._draw_chevron()
        self.setProperty("open", is_open)
        for widget in (self, self.head):  # l'intestazione ha il filo sotto solo da aperta
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self.header.setAccessibleDescription(self.tr("expanded") if is_open else self.tr("collapsed"))
        if save:
            self.prefs.setValue(SECTIONS_KEY + self.section_id, is_open)

    def _slide(self, is_open: bool, animated: bool) -> None:
        """Il contenuto si apre o si chiude scorrendo in altezza (SECTION_MS), o subito."""
        clip = self.clip
        motion.stop(self._sliding)  # clic a metà: si riparte dall'altezza raggiunta
        self._sliding = None

        def done() -> None:
            clip.setMaximumHeight(MAX_HEIGHT)
            clip.setVisible(self.header.isChecked())

        if not (animated and self.isVisible() and motion.allowed()):
            done()
            return
        start = clip.height() if clip.isVisible() else 0
        clip.setMaximumHeight(start)
        clip.setVisible(True)
        end = clip.heightForWidth(clip.width()) if is_open else 0
        self._sliding = motion.animate(start, end, motion.SECTION_MS,
                                       lambda h: clip.setMaximumHeight(round(h)), done)

    def _draw_chevron(self) -> None:
        name = "chevron_down" if self.header.isChecked() else "chevron_right"
        self.chevron.setPixmap(svg_icon(name, self.ink.name()).pixmap(16, 16))

    def set_colors(self, colors: dict[str, str]) -> None:
        self.ink = QColor(colors["text2"])
        self._draw_chevron()


class HistogramView(QWidget):
    """L'istogramma del positivo sviluppato (rosso, verde, blu sovrapposti)."""

    COLORS = ("#d0583f", "#6f9a4f", "#4f7cb0")
    LUMINANCE = "#cfc8b8"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(80)
        self.background = QColor("#15120e")  # fondo del pannello, dal tema
        self.histogram: Histogram | None = None
        self.channels = CHANNELS  # quali disegnare: "L", "R", "G", "B"
        self.setAccessibleName(self.tr("Histogram"))

    def set_histogram(self, histogram: Histogram | None) -> None:
        self.histogram = histogram
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), self.background)
        if self.histogram is None:
            return
        h_ = self.histogram
        drawn = [(counts, color) for key, counts, color in (
            ("L", h_.luminance, self.LUMINANCE), ("R", h_.red, self.COLORS[0]), ("G", h_.green, self.COLORS[1]),
            ("B", h_.blue, self.COLORS[2])) if key in self.channels]
        if not drawn:
            return
        # Scala sulla parte centrale (senza i due estremi, spesso altissimi: nero e bianco puri)
        peak = max(max(int(c[1:-1].max()) for c, _ in drawn), 1)
        for counts, color in drawn:
            bins = len(counts)
            points = [QPointF(0, h)]
            for i, count in enumerate(counts):
                points.append(QPointF(w * i / (bins - 1), h - min(1.0, count / peak) * (h - 4)))
            points.append(QPointF(w, h))
            fill = QColor(color)
            fill.setAlphaF(0.42)
            line = QColor(color)
            line.setAlphaF(0.8)
            p.setPen(QPen(line, 1))
            p.setBrush(fill)
            p.drawPolygon(QPolygonF(points))


def note_box(text: str) -> tuple[QFrame, QLabel]:
    """Un avviso nel pannello: riquadro ambra con il testo."""
    box = QFrame()
    box.setObjectName("warnBox")
    col = QVBoxLayout(box)
    col.setContentsMargins(9, 7, 9, 7)
    col.setSpacing(7)
    label = QLabel(text)
    label.setObjectName("warnText")
    label.setWordWrap(True)
    col.addWidget(label)
    box.hide()
    return box, label


class DevelopPanel(QWidget):
    """Tutto il lato destro. `edited(kind, key, value)`: una modifica (vedi apply_edit);
    `rotateRequested(±1)`: i pulsanti di rotazione (stessa azione di Ctrl+[ / Ctrl+]); gli altri
    segnali: i pulsanti del ritaglio a mano."""

    edited = Signal(str, str, object)
    rotateRequested = Signal(int)
    cropRequested = Signal(bool)  # pulsante "Crop (R)" acceso o spento
    rulerRequested = Signal(bool)
    copyCropRequested = Signal()
    pasteCropRequested = Signal()
    pasteMenuRequested = Signal()  # la freccia accanto a "Paste crop"
    automaticRequested = Signal()  # "Back to automatic"
    remeasureRequested = Signal()

    def __init__(self, prefs: QSettings, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("developPanel")
        self.colors: dict[str, str] = {}
        col = QVBoxLayout(self)
        # le schede d'archivio staccate dai bordi; a destra meno, c'è già la barra di scorrimento:
        # alla larghezza minima (290) il contenuto entra intero
        col.setContentsMargins(10, 8, 4, 14)
        col.setSpacing(6)

        # Istogramma con le luci (Converted.highlights, solo fotogramma), in un riquadro
        # con il titolo e le zone sotto
        self.prefs = prefs
        top = QHBoxLayout()
        top.setContentsMargins(4, 0, 4, 2)
        self.one_open = QCheckBox(self.tr("One panel open at a time"))
        self.one_open.setChecked(stored_one_open(prefs))
        self.one_open.toggled.connect(self._one_open_toggled)
        top.addWidget(self.one_open)
        top.addWidget(info_button(self.tr(
            "As in Lightroom: opening a section closes the others. The same setting is in "
            "Settings › Develop.")))
        top.addStretch(1)
        col.addLayout(top)
        block = QFrame()
        block.setObjectName("histFrame")
        hb = QVBoxLayout(block)
        hb.setContentsMargins(10, 8, 10, 6)
        hb.setSpacing(4)
        head = QHBoxLayout()
        title = QLabel(self.tr("Histogram"))
        title.setObjectName("histTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.channel_buttons: dict[str, QToolButton] = {}
        names = {"L": self.tr("Luminance"), "R": self.tr("Red"), "G": self.tr("Green"), "B": self.tr("Blue")}
        for key in CHANNELS:
            button = QToolButton()
            button.setObjectName("chanButton")
            button.setProperty("channel", key)
            button.setText(key)
            button.setCheckable(True)
            button.setFixedSize(24, 22)
            button.setToolTip(self.tr("Show {0} in the histogram").format(names[key].lower()))
            button.setAccessibleName(names[key])
            button.toggled.connect(self._channels_toggled)
            head.addWidget(button)
            self.channel_buttons[key] = button
        hb.addLayout(head)
        self.histogram = HistogramView()
        hb.addWidget(self.histogram)
        scale = QHBoxLayout()
        scale.setSpacing(0)
        for index, zone in enumerate((self.tr("Blacks"), self.tr("Shadows"), self.tr("Mids"),
                                      self.tr("Highlights"), self.tr("Whites"))):
            label = QLabel(zone.upper())
            label.setObjectName("histScale")
            label.setAlignment(Qt.AlignLeft if index == 0 else Qt.AlignRight if index == 4 else Qt.AlignHCenter)
            scale.addWidget(label, 1)
        hb.addLayout(scale)
        col.addWidget(block)
        self.set_channels(stored_channels(prefs))
        lines = QVBoxLayout()
        lines.setContentsMargins(4, 2, 4, 2)
        lines.setSpacing(2)
        self.hist_meta = QLabel()
        self.hist_meta.setObjectName("mono")
        lines.addWidget(self.hist_meta)
        self.recoverable = self._info_line(lines, self.tr("Recoverable highlights"), self.tr(
            "Part of the frame brighter than white with the base exposure. Not burnt: the DNG keeps "
            "them and Lightroom brings them back with Highlights."))
        self.lost = self._info_line(lines, self.tr("Lost highlights"), self.tr(
            "Part of the frame beyond the top of the DNG: really lost, usually only dust."))
        col.addLayout(lines)

        # Conversion
        self.conversion = Section("conversion", self.tr("Conversion"), prefs)
        content = self.conversion.content
        rendering = QHBoxLayout()
        rendering.addWidget(QLabel(self.tr("Rendering profile")))
        rendering.addWidget(info_button(self.tr(
            "How the tones are drawn, embedded in the DNG as a profile (changeable in Lightroom). "
            "Neutral keeps the conversion as it is; Standard and Vivid will arrive in a later version.")))
        rendering.addStretch(1)
        content.addLayout(rendering)
        segmented = QFrame()
        segmented.setObjectName("segmented")
        seg = QHBoxLayout(segmented)
        seg.setContentsMargins(2, 2, 2, 2)
        seg.setSpacing(2)
        # Nomi propri dei profili della casa (come i temi: italiani anche in inglese); solo il
        # per ora esiste solo il Neutro, Standard e Vivido arrivano più avanti (spenti, con la spiegazione)
        for text, later in (("Neutro", False), ("Standard", True), ("Vivido", True)):
            button = QToolButton()
            button.setObjectName("segment")
            button.setText(text)
            button.setCheckable(True)
            button.setEnabled(not later)
            button.setChecked(not later)
            button.setToolTip(self.tr("Arrives in a later version") if later else self.tr("Neutral rendering (default)"))
            seg.addWidget(button)
        equal_segments([seg.itemAt(i).widget() for i in range(seg.count())])
        segmented.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        content.addWidget(segmented, 0, Qt.AlignLeft)
        base = QHBoxLayout()
        base.addWidget(QLabel(self.tr("Film base")))
        base.addWidget(info_button(self.tr(
            "The colour of the orange mask, measured for each session at import: automatic, or from "
            "the shot of blank film if you chose one. To change it, import the roll again.")))
        base.addStretch(1)
        content.addLayout(base)
        self.base_label = QLabel()
        self.base_label.setObjectName("mono")
        self.base_label.setWordWrap(True)
        content.addWidget(self.base_label)
        self.conversion_rows = {}
        for toggle in CONVERSION_TOGGLES:
            row = self.conversion_rows[toggle.id] = ToggleRow(toggle)
            row.edited.connect(lambda key, on: self.edited.emit(EDIT_SETTINGS, key, on))
            content.addWidget(row)
        col.addWidget(self.conversion)

        # Geometry
        # Reset della geometria: solo i suoi cursori (angolo a mano, margine); spunte, rotazione e
        # Rifletti sono scelte, non cursori, e restano
        self.geometry = Section("geometry", self.tr("Geometry"), prefs, reset=True)
        self.geometry.resetRequested.connect(lambda: self._reset_rows(self.geometry_sliders.values()))
        self.geometry.reset_button.setToolTip(self.tr("Puts Angle and Inset back to their defaults"))
        content = self.geometry.content
        self.geometry_rows = {}
        for toggle in GEOMETRY_TOGGLES:
            row = self.geometry_rows[toggle.id] = ToggleRow(toggle)
            row.edited.connect(lambda key, on: self.edited.emit(EDIT_GEOMETRY, key, on))
        self.geometry_sliders = {}
        for control in GEOMETRY_SLIDERS:
            row = self.geometry_sliders[control.parameter.id] = SliderRow(control.parameter, control.scale)
            row.edited.connect(lambda key, value: self.edited.emit(EDIT_GEOMETRY, key, value))
        # Ciò che l'app trova da sola, poi ciò che si fa a mano
        self.crop_note, _ = note_box(self.tr(
            "Auto crop, Straighten and Inset are off: this photo uses your own crop."))
        content.addWidget(section_title(self.tr("Automatic")))
        for widget in (self.geometry_rows["crop"], self.geometry_rows["straighten"], self.geometry_sliders["inset"],
                       self.crop_note, self.geometry_rows["perspective"], self.geometry_rows["curvature"],
                       self.geometry_rows["auto_rotate"], section_title(self.tr("Manual"))):
            content.addWidget(widget)
        self._build_crop_buttons(content)
        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.icon_buttons: dict[str, QToolButton] = {}
        for icon, name, turns in (("rotate_left", native_keys(self.tr("Rotate left (Ctrl+[)")), -1),
                                  ("rotate_right", native_keys(self.tr("Rotate right (Ctrl+])")), 1)):
            button = self.icon_buttons[icon] = QToolButton()
            button.setObjectName("toolButton")
            button.setToolTip(name)
            button.setAccessibleName(name)
            button.clicked.connect(lambda _=False, t=turns: self.rotateRequested.emit(t))
            tools.addWidget(button)
        self.flip = self.icon_buttons["flip"] = QToolButton()
        self.flip.setObjectName("toolButton")
        self.flip.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.flip.setText(QCoreApplication.translate("core", FLIP.label))
        self.flip.setCheckable(True)
        self.flip.setToolTip(QCoreApplication.translate("core", FLIP.help))
        self.flip.setAccessibleName(QCoreApplication.translate("core", FLIP.label))
        self.flip.toggled.connect(lambda on: self.edited.emit(EDIT_GEOMETRY, FLIP.id, on))
        tools.addWidget(self.flip)
        tools.addStretch(1)
        content.addLayout(tools)
        # Lo specchiato non si riconosce da solo in modo affidabile: suggerimento fisso
        self.flip_hint = QLabel(self.tr("Edge text reads backwards? Use Flip."))
        self.flip_hint.setObjectName("hint")
        self.flip_hint.setWordWrap(True)
        content.addWidget(self.flip_hint)
        col.addWidget(self.geometry)

        # Pannelli dei cursori del registro, nell'ordine di PANEL_LABELS
        self.sliders: dict[str, SliderRow] = {}
        self.slider_sections: dict[str, Section] = {}
        for panel, title in PANEL_LABELS.items():
            modules = adjustments.modules(panel)
            if not modules:
                continue
            section = self.slider_sections[panel] = Section(panel, QCoreApplication.translate("core", title), prefs, reset=True)
            section.resetRequested.connect(lambda p=panel: self.reset_panel(p))
            if panel == PANEL_BASIC:
                section.content.setSpacing(10)  # più aria tra i cursori
                section.content.addLayout(self._white_balance_row())
            for module in modules:
                if module.id in RULE_BEFORE:
                    section.content.addLayout(panel_rule())
                if panel in GROUP_TITLES:
                    section.content.addWidget(section_title(QCoreApplication.translate("core", module.label)))
                for parameter in module.parameters:
                    row = self.sliders[parameter.id] = SliderRow(parameter)
                    row.edited.connect(lambda key, value, p=panel: self._slider_edited(p, key, value))
                    section.content.addWidget(row)
            col.addWidget(section)
        col.addStretch(1)
        for section in self.sections():
            section.header.toggled.connect(lambda on, s=section: self._section_opened(s, on))

    def _build_crop_buttons(self, content: QVBoxLayout) -> None:
        """Ritaglia, Copia e Incolla, Torna all'automatico, l'angolo, il righello, la nota della rimisura."""
        self.crop_button = QPushButton(self.tr("Crop (R)"))
        self.crop_button.setObjectName("cropButton")
        self.crop_button.setCheckable(True)
        self.crop_button.setToolTip(self.tr("Shows the whole scan and lets you choose the crop by hand"))
        self.crop_button.clicked.connect(self.cropRequested)
        content.addWidget(self.crop_button)
        self.copy_button = QPushButton(self.tr("Copy crop"))
        self.copy_button.setToolTip(native_keys(
            self.tr("Copies this crop, to paste it on other frames (Ctrl+Shift+C)")))
        self.copy_button.clicked.connect(lambda: self.copyCropRequested.emit())
        self.paste_button = QPushButton()
        self.paste_button.setToolTip(native_keys(
            self.tr("Puts the copied crop here: same position, same size (Ctrl+Shift+V)")))
        self.paste_button.clicked.connect(lambda: self.pasteCropRequested.emit())
        self.paste_more = QToolButton()
        self.paste_more.setObjectName("toolButton")
        self.paste_more.setIconSize(QSize(22, 22))
        self.paste_more.setFixedWidth(28)
        self.paste_more.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Minimum)  # alta quanto Incolla
        self.paste_more.setToolTip(self.tr("Choose the frames to paste the crop on"))
        self.paste_more.setAccessibleName(self.paste_more.toolTip())
        self.paste_more.clicked.connect(lambda: self.pasteMenuRequested.emit())
        self.automatic_button = QPushButton(self.tr("Back to automatic"))
        self.automatic_button.setToolTip(self.tr("Removes your crop and goes back to the automatic one"))
        self.automatic_button.setEnabled(False)
        self.automatic_button.clicked.connect(lambda: self.automaticRequested.emit())
        self.copy_button.setStyleSheet("padding: 0 6px;")
        # Incolla e la freccia: un pulsante solo in due parti, con il bordo in comune
        self.paste_button.setStyleSheet("padding: 0 6px; border-top-right-radius: 0; border-bottom-right-radius: 0;")
        self.paste_more.setStyleSheet("padding: 0; border-left: 0; border-top-left-radius: 0; border-bottom-left-radius: 0;")
        paste = QHBoxLayout()
        paste.setSpacing(0)
        paste.addWidget(self.paste_button, 1)
        paste.addWidget(self.paste_more)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.copy_button, 1)
        row.addLayout(paste, 1)
        content.addLayout(row)
        content.addWidget(self.automatic_button)
        content.addWidget(self.geometry_sliders["angle"])
        self.ruler_button = QToolButton()
        self.ruler_button.setObjectName("toolButton")
        self.ruler_button.setText(self.tr("Ruler"))
        self.ruler_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.ruler_button.setCheckable(True)
        self.ruler_button.setToolTip(self.tr("Ruler: draw a line along a horizon or a wall"))
        self.ruler_button.clicked.connect(self.rulerRequested)
        content.addWidget(self.ruler_button, 0, Qt.AlignLeft)
        self.remeasure_note, _ = note_box(self.tr(
            "The colours still follow the last measurement: to use this crop, measure the roll again."))
        self.remeasure_button = QPushButton(self.tr("Re-measure the roll"))
        self.remeasure_button.clicked.connect(lambda: self.remeasureRequested.emit())
        self.remeasure_note.layout().addWidget(self.remeasure_button, 0, Qt.AlignLeft)
        content.addWidget(self.remeasure_note)

    def set_crop_state(self, manual: bool, cropping: bool, ruler: bool, angle: float | None, remeasure: bool) -> None:
        """Il gruppo del ritaglio: `manual` = vale (o si sta scegliendo) un ritaglio a mano,
        `angle` = il suo angolo (None = quello delle impostazioni)."""
        for key in ("crop", "straighten"):
            row = self.geometry_rows[key]
            if manual:
                row.set_state(row.box.isChecked(), "", enabled=False)
        self.geometry_sliders["inset"].setEnabled(not manual)
        self.crop_note.setVisible(manual)
        self.remeasure_note.setVisible(remeasure)
        if angle is not None:
            self.geometry_sliders["angle"].set_value(angle)
        self.crop_button.setChecked(cropping)
        self.set_ruler(ruler)

    def set_ruler(self, on: bool) -> None:
        self.ruler_button.setChecked(on)
        self._crop_icons()

    def set_paste(self, ready: bool, count: int) -> None:
        """"Paste crop": spento finché non si è copiato un ritaglio; dice su quante foto agisce."""
        self.paste_button.setText(self.tr("Paste crop") if count < 2 else self.tr("Paste on {0} photos").format(count))
        self.paste_button.setEnabled(ready)
        self.paste_more.setEnabled(ready)

    def _crop_icons(self) -> None:
        for name, button in (("crop", self.crop_button), ("ruler", self.ruler_button)):
            if self.colors:
                button.setIcon(svg_icon(name, self.colors["accent_ink" if button.isChecked() else "text"]))

    def _white_balance_row(self) -> QHBoxLayout:
        """"As shot / Custom" sopra Temperatura e Tinta (come Lightroom):
        "As shot" rimette i due cursori alla partenza, muoverli mostra "Custom"."""
        row = QHBoxLayout()
        row.setSpacing(8)
        label = QLabel(self.tr("White balance"))
        label.setObjectName("muted")
        self.wb_combo = QComboBox()
        self.wb_combo.addItem(self.tr("As shot"))
        self.wb_combo.addItem(self.tr("Custom"))
        self.wb_combo.setAccessibleName(self.tr("White balance"))
        self.wb_combo.setToolTip(self.tr(
            "As shot: the neutral conversion, like the white balance of a RAW as shot. Moving Temperature or "
            "Tint makes it Custom. In the DNG it is the same choice in Lightroom."))
        self.wb_combo.activated.connect(self._white_balance_chosen)
        row.addWidget(label)
        row.addStretch(1)
        row.addWidget(self.wb_combo)
        return row

    def _white_balance_chosen(self, index: int) -> None:
        if index == 0:
            self._reset_rows([self.sliders["temperature"], self.sliders["tint"]])
        self._show_white_balance()

    def _show_white_balance(self) -> None:
        if not hasattr(self, "wb_combo"):
            return
        custom = any(self.sliders[k].value != self.sliders[k].parameter.default for k in ("temperature", "tint"))
        self.wb_combo.setCurrentIndex(1 if custom else 0)

    def sections(self) -> list[Section]:
        return [self.conversion, self.geometry, *self.slider_sections.values()]

    def _section_opened(self, section: Section, is_open: bool) -> None:
        """Un solo pannello aperto (come Lightroom): aprirne uno chiude gli altri."""
        if is_open and self.one_open.isChecked():
            for other in self.sections():
                if other is not section and other.header.isChecked():
                    other.header.setChecked(False)

    def _one_open_toggled(self, on: bool) -> None:
        self.prefs.setValue(ONE_OPEN_KEY, on)

    def set_one_open(self, on: bool) -> None:
        """Dalle Impostazioni: la stessa spunta, senza un secondo salvataggio."""
        self.one_open.setChecked(on)

    def _channels_toggled(self) -> None:
        chosen = "".join(k for k, b in self.channel_buttons.items() if b.isChecked())
        if not chosen:  # almeno un canale: l'ultimo non si spegne
            self.sender().setChecked(True)
            return
        self.histogram.channels = chosen
        self.histogram.update()
        self.prefs.setValue(CHANNELS_KEY, chosen)

    def set_channels(self, channels: str) -> None:
        for key, button in self.channel_buttons.items():
            button.blockSignals(True)
            button.setChecked(key in channels)
            button.blockSignals(False)
        self.histogram.channels = channels
        self.histogram.update()

    def _info_line(self, layout, title: str, help_text: str) -> QLabel:
        row = QHBoxLayout()
        row.setSpacing(6)
        label = QLabel(title)
        label.setObjectName("muted")
        row.addWidget(label)
        row.addWidget(info_button(help_text))
        row.addStretch(1)
        value = QLabel("–")
        value.setObjectName("mono")
        row.addWidget(value)
        layout.addLayout(row)
        return value

    # ------------------------------------------------------------------ stato
    def set_settings(self, settings: Settings, info: dict) -> None:
        """Mostra le impostazioni di un fotogramma (senza segnalare modifiche). `info`:
        cosa sa la pagina del fotogramma (testi già pronti): "base", "flat" (nome del campo
        piatto o ""), "roll_levels" (es. "34 of 36 frames" o ""), "found", "angle", "curvature",
        "meta" (riga sotto l'istogramma)."""
        values = adjustments.check(settings.adjustments)
        for key, row in self.sliders.items():
            row.set_value(values[key])
        geometry = settings.geometry
        for key, row in self.geometry_rows.items():
            row.set_state(getattr(geometry, key), info.get(key, ""))
        self.flip.blockSignals(True)
        self.flip.setChecked(geometry.flip)
        self.flip.blockSignals(False)
        for key, row in self.geometry_sliders.items():
            row.set_value(getattr(geometry, key) / row.scale)
        self.conversion_rows["use_flat_field"].set_state(
            settings.use_flat_field and bool(info.get("flat")), info.get("flat", "") or self.tr("none"),
            enabled=bool(info.get("flat")))
        self.conversion_rows["use_roll_levels"].set_state(
            settings.use_roll_levels and bool(info.get("roll_levels")), info.get("roll_levels", "") or self.tr("none"),
            enabled=bool(info.get("roll_levels")))
        self.base_label.setText(info.get("base", ""))
        self.hist_meta.setText(info.get("meta", ""))
        self.conversion.summary.setText(info.get("conversion_summary", ""))
        for panel in self.slider_sections:
            self._update_summary(panel)
        self._show_white_balance()

    def _slider_edited(self, panel: str, key: str, value: float) -> None:
        """Un cursore del registro si è mosso: il riepilogo accanto al titolo subito (altrimenti
        resterebbe quello del fotogramma aperto), poi la modifica alla pagina."""
        self._update_summary(panel)
        if key in ("temperature", "tint"):
            self._show_white_balance()
        self.edited.emit(EDIT_ADJUSTMENT, key, value)


    def _update_summary(self, panel: str) -> None:
        """Riepilogo accanto al titolo: i valori dei cursori della sezione (+6 / 0 / −4,
        50 / 25 / 50), come li mostrano i cursori; il pannello Base non ne ha (troppi)."""
        rows = [] if panel == PANEL_BASIC else [
            self.sliders[p.id] for m in adjustments.modules(panel) for p in m.parameters]
        self.slider_sections[panel].summary.setText(" / ".join(format_value(r.parameter, r.value) for r in rows))

    def dragging(self) -> bool:
        """Un cursore dei pannelli è premuto (trascinamento in corso)."""
        rows = (*self.sliders.values(), *self.geometry_sliders.values())
        return any(row.slider.isSliderDown() for row in rows)

    def set_colors(self, colors: dict[str, str]) -> None:
        """Icone di rotazione e Rifletti nel colore del testo del tema."""
        self.colors = colors
        self._crop_icons()
        arrow = svg_icon("chevron_down", colors["text"], 22)
        arrow.addPixmap(svg_icon("chevron_down", colors["text3"], 22).pixmap(22), QIcon.Disabled)
        self.paste_more.setIcon(arrow)
        for name, button in self.icon_buttons.items():
            button.setIcon(svg_icon(name, colors["text"]))
        self.histogram.background = QColor(colors["panel"])
        self.histogram.update()
        for row in (*self.sliders.values(), *self.geometry_sliders.values()):
            row.slider.colors = colors
            row.slider.update()
        for section in (self.conversion, self.geometry, *self.slider_sections.values()):
            section.set_colors(colors)

    def set_editable(self, editable: bool) -> None:
        """Pannelli spenti (impostazioni illeggibili, scansione mancante, misura in corso)."""
        for section in (self.conversion, self.geometry, *self.slider_sections.values()):
            section.body.setEnabled(editable)
            if section.reset_button is not None:
                section.reset_button.setEnabled(editable)

    def set_histogram(self, histogram: Histogram | None, highlights: HighlightStats | None) -> None:
        self.histogram.set_histogram(histogram)
        if highlights is None:
            self.recoverable.setText("–")
            self.lost.setText("–")
        else:
            self.recoverable.setText(f"{highlights.recoverable_percent:.1f}%")
            self.lost.setText(f"{highlights.lost_percent:.3f}%")

    def reset_panel(self, panel: str) -> None:
        """"Reset" del pannello: tutti i suoi cursori al valore di partenza."""
        self._reset_rows(self.sliders[p.id] for m in adjustments.modules(panel) for p in m.parameters)

    @staticmethod
    def _reset_rows(rows) -> None:
        for row in rows:
            if row.isEnabled() and row.value != row.parameter.default:  # spento: non agisce, non si tocca
                row._emit(row.parameter.default)
