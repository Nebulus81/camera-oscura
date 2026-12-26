"""Transizioni e animazioni brevi.

Regole (durate diverse per tipo di movimento, decelerazione in arrivo,
poche cose animate, rispetto della riduzione del movimento):
- mai bloccare l'interfaccia: QVariantAnimation, nessuna attesa;
- nessuna animazione mentre si trascina un cursore o si ricalcola l'anteprima (`busy`);
- niente animazioni se Windows le ha ridotte (Impostazioni › Accessibilità › Effetti
  animazione: SPI_GETCLIENTAREAANIMATION) o il Mac (Accessibilità › Riduci movimento), e quando
  `ENABLED` è spento (i test lo spengono, per restare deterministici);
- nessuna opzione nuova.
Senza animazione si va subito allo stato finale: il risultato è sempre lo stesso.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QEasingCurve, QEvent, QObject, Qt, QVariantAnimation
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QGraphicsOpacityEffect, QPushButton, QToolButton, QWidget,
)

from camera_oscura.ui.event_router import route_events

# Durate in ms, per tipo di movimento
TAB_MS = 180  # cambio di scheda: il contenuto compare
PANEL_MS = 220  # pannello laterale che si apre o si chiude (larghezza)
PLATE_MS = 170  # pannellino della vista che scende nella linguetta e risale (circa 23% più rapido)
SECTION_MS = 200  # sezione delle Regolazioni (altezza)
EXPAND_MS = 160  # N | P e B | A che si allargano
HOVER_MS = 120  # colore dei pulsanti al passaggio del mouse
FLASH_MS = 1400  # il "!" grigio che lampeggia due volte, in dissolvenza

ENABLED = True  # interruttore generale (i test lo spengono)
busy = None  # funzione senza argomenti: True = trascinamento o ricalcolo in corso (la imposta la finestra)
_running: set[QVariantAnimation] = set()  # tenute vive finché non finiscono


def reduced_motion() -> bool:
    """Il sistema chiede meno animazioni (o non si sa leggere: allora no)."""
    if sys.platform == "darwin":  # Qt legge da sé "Riduci movimento"
        app = QApplication.instance()
        if app is None:
            return False
        hints = app.styleHints()  # in una variabile: in una riga sola PySide la cancella a metà
        access = hints.accessibility()
        return access.motionPreference() == Qt.MotionPreference.ReducedMotion
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        value = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(value), 0)  # SPI_GETCLIENTAREAANIMATION
        return bool(ok) and not value.value
    except (OSError, AttributeError):
        return False


def allowed() -> bool:
    if not ENABLED or reduced_motion():
        return False
    try:
        return not (busy is not None and busy())
    except RuntimeError:  # oggetti già chiusi alla fine dell'app
        return False


def animate(start: float, end: float, ms: int, step, done=None,
            easing=QEasingCurve.OutCubic) -> QVariantAnimation | None:
    """Da `start` a `end` in `ms`, decelerando (o con `easing`): `step(valore)` a ogni
    fotogramma, `done()` alla fine. Senza animazione: subito `step(end)` e `done()`."""
    if not allowed() or start == end:
        step(end)
        if done is not None:
            done()
        return None
    animation = QVariantAnimation()
    animation.setDuration(ms)
    animation.setStartValue(float(start))
    animation.setEndValue(float(end))
    animation.setEasingCurve(easing)
    animation.valueChanged.connect(lambda value: step(float(value)))

    def finished() -> None:
        _running.discard(animation)
        if done is not None:
            done()

    animation.finished.connect(finished)
    _running.add(animation)
    animation.start()
    return animation


def blend_sizes(start: list[int], target: list[int], t: float) -> list[int]:
    """Misure intere a metà strada (pannelli che si aprono) arrotondando i BORDI, non le misure:
    la somma resta quella di partenza e ogni bordo si muove sempre nello stesso verso. Arrotondare
    ogni misura da sola sbaglia la somma di un pixel avanti e indietro, il divisore la ridistribuisce
    e il pannello centrale trema (si vede di più con la scala di Windows al 150%)."""
    edges, a, b = [0], 0, 0
    for x, y in zip(start, target):
        a, b = a + x, b + y
        edges.append(round(a + (b - a) * t))
    return [edges[i + 1] - edges[i] for i in range(len(start))]


def stop(animation: QVariantAnimation | None) -> None:
    """Ferma un'animazione a metà (senza `done`): un'altra ripartirà dal valore raggiunto."""
    if animation is not None:
        animation.stop()
        _running.discard(animation)


def fade_in(widget: QWidget, ms: int = TAB_MS) -> None:
    """Il contenuto compare in dissolvenza (cambio di scheda); alla fine l'effetto si toglie."""
    if not allowed():
        return
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)

    def step(value: float) -> None:
        # Un cambio di scheda più veloce della dissolvenza mette un effetto nuovo, e Qt cancella
        # questo: scriverci dava RuntimeError
        if widget.graphicsEffect() is effect:
            effect.setOpacity(value)

    def finish() -> None:
        if widget.graphicsEffect() is effect:
            widget.setGraphicsEffect(None)

    animate(0.0, 1.0, ms, step, finish)


class HoverFade(QObject):
    """Il colore dei pulsanti cambia in morbido al passaggio del mouse: per HOVER_MS il pulsante
    ha un colore intermedio (stile suo), poi torna al foglio di stile del tema, che ha già il
    colore finale (:hover).

    SOLO i pulsanti che con il mouse sopra diventano pieni arancioni nel foglio di stile: caselle,
    radio, schede dei formati, "Export…" (solo il bordo) e gli altri non si toccano (avrebbero
    per un istante un rettangolo arancione pieno).
    N | P e B | A nemmeno: hanno già la loro animazione
    della larghezza, e due animazioni sullo stesso pulsante tremavano.
    UNA animazione per pulsante: entrando e uscendo in fretta la nuova riparte dal colore a cui
    era arrivata la precedente, che si ferma."""

    TOOL_NAMES = ("toolButton", "linkButton", "iconButton", "collapseButton", "tab")
    PUSH_NAMES = ("", "actionRow")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = {}
        self._fading: dict[QAbstractButton, list] = {}  # pulsante -> [animazione, valore raggiunto]

    def fades(self, obj) -> bool:
        """Il pulsante diventa pieno arancione con il mouse sopra (regole :hover del tema)?"""
        name = obj.objectName()
        if isinstance(obj, QToolButton):
            return name in self.TOOL_NAMES
        return isinstance(obj, QPushButton) and name in self.PUSH_NAMES and not obj.isDefault()

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind not in (QEvent.Enter, QEvent.Leave) or not isinstance(obj, QAbstractButton) or not self.colors:
            return False
        if not self.fades(obj) or not obj.isEnabled() or obj.isChecked() or obj.isDown():
            return False
        state = self._fading.pop(obj, None)
        start = 0.0
        if state is not None:  # una sola animazione: la precedente si ferma dove era arrivata
            stop(state[0])
            start = state[1]
        end = 1.0 if kind == QEvent.Enter else 0.0
        if state is None and kind == QEvent.Leave:
            start = 1.0
        if not allowed():
            obj.setStyleSheet("")
            return False
        c = self.colors
        rest, hover = QColor(c["raised"]), QColor(c["hover_bg"])
        if obj.objectName() == "tab":
            rest = QColor(c["hover"])
        ink_rest, ink_hover = QColor(c["text"]), QColor(c["hover_ink"])

        def mix(x: QColor, y: QColor, t: float) -> str:
            return QColor(round(x.red() + (y.red() - x.red()) * t), round(x.green() + (y.green() - x.green()) * t),
                          round(x.blue() + (y.blue() - x.blue()) * t)).name()

        entry = [None, start]

        def step(t: float) -> None:
            entry[1] = t
            obj.setStyleSheet(f"background: {mix(rest, hover, t)}; color: {mix(ink_rest, ink_hover, t)};")

        def done() -> None:
            if self._fading.get(obj) is entry:
                del self._fading[obj]
            obj.setStyleSheet("")

        entry[0] = animate(start, end, HOVER_MS, step, done)
        if entry[0] is not None:
            self._fading[obj] = entry
        return False


def hover_fade() -> HoverFade:
    app = QApplication.instance()
    if not hasattr(app, "hover_fade"):
        app.hover_fade = HoverFade(app)
        route_events(app.hover_fade, (QEvent.Enter, QEvent.Leave))
    return app.hover_fade
