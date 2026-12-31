"""Avvio dell'interfaccia: `.venv\\Scripts\\python.exe -m camera_oscura.ui`."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QAbstractItemView, QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox, QWidget

from camera_oscura.ui.crash import drop_handled_native_noise
from camera_oscura.ui.event_router import route_events
from camera_oscura.ui.language import chosen_language, install_translation, start_again
from camera_oscura.ui.main_window import MainWindow
from camera_oscura.ui.prefs import preferences
from camera_oscura.ui.themes.theme import FONT_TEXT, KEYBOARD_REASONS, load_fonts


APP_ICON = Path(__file__).resolve().parents[1] / "resources" / "app_icon.png"


class WheelGuard(QObject):
    """La rotellina non cambia mai il valore di un menu a tendina o di una casella numerica
    (si cambiava il campo piatto scorrendo la finestra Importa). Il valore si
    cambia solo con clic o tastiera; la rotellina fa scorrere la pagina che li contiene.
    Anche (menu compatti): all'apertura di un menu a tendina la sua lista ha sempre la
    barra di scorrimento quando serve. Qt la spegne per sempre se il menu nasce prima che il foglio
    di stile `combobox-popup: 0` gli arrivi (menu creati senza genitore), e senza barra le voci
    oltre le prime 10 si raggiungono solo con la rotellina. La voce scelta si apre al centro della
    lista (Qt la lascia sull'ultima riga), con le vicine sopra e sotto."""

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind == QEvent.Show and isinstance(obj.parent(), QComboBox) and obj.isWindow():
            view = obj.parent().view()
            view.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            view.scrollTo(view.currentIndex(), QAbstractItemView.PositionAtCenter)  # vicini sopra e sotto
            return False
        if kind == QEvent.Wheel and isinstance(obj, (QComboBox, QAbstractSpinBox)):
            parent = obj.parentWidget()
            while parent is not None and not isinstance(parent, QAbstractScrollArea):
                parent = parent.parentWidget()
            if parent is not None:
                QApplication.sendEvent(parent.verticalScrollBar(), event)
            return True
        return False


class FocusRing(QObject):
    """L'anello del focus solo da tastiera (come :focus-visible del web):
    a ogni cambio di focus la proprietà "kbd" del widget dice se il focus è
    arrivato con Tab / Maiusc+Tab / una scorciatoia. Il foglio di stile disegna l'anello solo
    con kbd="true"; i widget disegnati a mano usano theme.keyboard_focus."""

    mouse_last = False  # l'ultimo gesto è stato un clic (non un tasto)
    _handed_over = False  # focus appena lasciato da un widget spento da un clic

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind in (QEvent.MouseButtonPress, QEvent.KeyPress):
            self.mouse_last = kind == QEvent.MouseButtonPress
            self._handed_over = False  # un gesto nuovo: il passaggio di prima (se c'era) è finito
        if kind in (QEvent.FocusIn, QEvent.FocusOut) and isinstance(obj, QWidget):
            keyboard = kind == QEvent.FocusIn and event.reason() in KEYBOARD_REASONS
            # Un pulsante che si spegne o sparisce con il suo clic (es. Rimisura, Annulla della
            # misura) passa il focus al vicino con il motivo "Tab": dopo un clic niente
            # anello, e il focus non resta lì
            # (solo il passaggio "al successivo" di Qt, motivo Tab: una finestra di dialogo chiusa
            # con un clic ridà il focus con il motivo "finestra attivata", e quello resta)
            tab = event.reason() == Qt.TabFocusReason
            if (kind == QEvent.FocusOut and tab and self.mouse_last
                    and (not obj.isEnabled() or not obj.isVisible())):
                self._handed_over = True
            elif kind == QEvent.FocusIn and tab and self._handed_over:
                self._handed_over, keyboard = False, False
                QTimer.singleShot(0, obj, obj.clearFocus)
            if obj.property("kbd") is not keyboard:
                obj.setProperty("kbd", keyboard)
                obj.style().unpolish(obj)
                obj.style().polish(obj)
                obj.update()
        return False


class TipsGuard(QObject):
    """"Show tips" spento (Impostazioni › General): niente pallini ⓘ e niente spiegazioni al
    passaggio del mouse. Restano i nomi dei pulsanti di sola icona (servono per capire cosa fanno)."""

    enabled = True
    KEEP = ("iconButton", "collapseButton")

    def eventFilter(self, obj, event) -> bool:
        if self.enabled or not isinstance(obj, QWidget):
            return False
        if event.type() == QEvent.ToolTip and obj.objectName() not in self.KEEP:
            return True
        if event.type() == QEvent.Show and obj.objectName() == "infoButton":
            obj.hide()
        return False


def set_tips(on: bool) -> None:
    """Accende o spegne i suggerimenti in tutta l'app, subito."""
    app = QApplication.instance()
    guard = getattr(app, "tips_guard", None)
    if guard is None:
        return
    guard.enabled = on
    for widget in app.allWidgets():
        if widget.objectName() == "infoButton" and widget.parentWidget() is not None:
            widget.setVisible(on)


def create_app(argv: list[str]) -> QApplication:
    app = QApplication.instance() or QApplication(argv)
    if not hasattr(app, "wheel_guard"):
        # un solo filtro sull'applicazione, ognuno riceve solo i suoi eventi (event_router)
        app.wheel_guard = WheelGuard(app)
        route_events(app.wheel_guard, (QEvent.Show, QEvent.Wheel))
        app.focus_ring = FocusRing(app)
        route_events(app.focus_ring, (QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.FocusIn, QEvent.FocusOut))
        app.tips_guard = TipsGuard(app)
        route_events(app.tips_guard, (QEvent.ToolTip, QEvent.Show))
    app.setApplicationName("Camera Oscura")
    app.setStyle("Fusion")  # lo stile nativo di Windows ignora i colori del tema
    load_fonts()
    if not (sys.platform == "darwin" and getattr(sys, "frozen", False)):  # lì vale quella della .app (margini del Mac)
        app.setWindowIcon(QIcon(str(APP_ICON)))  # finestra e barra delle applicazioni; se manca, quella di Qt
    font = QFont(FONT_TEXT)
    font.setPixelSize(13)
    app.setFont(font)
    return app


def configure_engine(prefs: QSettings):
    """Motore di calcolo dalla preferenza (o da CAMERA_OSCURA_ENGINE), una volta all'avvio
   . I problemi (modulo Rust mancante, di un'altra versione, valore sbagliato) vanno
    in error.log con il loro codice, senza finestre: l'app usa Python e va avanti."""
    from camera_oscura.core import native
    from camera_oscura.ui.crash import note
    from camera_oscura.ui.dialogs.settings import ENGINE_KEY
    return native.configure(prefs.value(ENGINE_KEY), report=note)


def main() -> int:
    app = create_app(sys.argv)
    prefs = preferences()
    install_translation(app, chosen_language(prefs))  # prima di creare qualunque finestra
    configure_engine(prefs)
    window = MainWindow(prefs)
    window.show_saved()
    code = app.exec()
    drop_handled_native_noise()  # prima del riavvio: la sessione nuova scrive nello stesso registro
    if window.restart_requested:  # "Restart now" dopo il cambio di lingua
        start_again()
    return code
