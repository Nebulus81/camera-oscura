"""Un solo filtro d'eventi sull'applicazione (ui/event_router.py): stesso ordine e stessa regola
di Qt, e ogni filtro dell'app riceve solo i tipi di evento che ha chiesto."""

import pytest
from PySide6.QtCore import QEvent, QObject, QSettings
from PySide6.QtWidgets import QApplication

from camera_oscura.ui import motion, titlebar
from camera_oscura.ui.app import create_app
from camera_oscura.ui.dialogs.settings import SettingsDialog
from camera_oscura.ui.event_router import EventRouter
from camera_oscura.ui.main_window import MainWindow


@pytest.fixture
def app():
    return create_app([])


class Recorder(QObject):
    def __init__(self, name, log, stop=False):
        super().__init__()
        self.name, self.log, self.stop = name, log, stop

    def eventFilter(self, obj, event) -> bool:
        self.log.append((self.name, event.type()))
        return self.stop


def test_last_added_first_and_true_stops_the_event(app):
    log = []
    router = EventRouter()
    first, second = Recorder("first", log), Recorder("second", log)
    router.add(first, (QEvent.Show,))
    router.add(second, (QEvent.Show, QEvent.Hide))
    target = QObject()
    assert router.eventFilter(target, QEvent(QEvent.Show)) is False
    assert log == [("second", QEvent.Show), ("first", QEvent.Show)]  # come installEventFilter: l'ultimo per primo
    log.clear()
    assert router.eventFilter(target, QEvent(QEvent.Hide)) is False
    assert log == [("second", QEvent.Hide)]
    log.clear()
    assert router.eventFilter(target, QEvent(QEvent.Paint)) is False  # nessuno l'ha chiesto
    assert log == []
    second.stop = True
    assert router.eventFilter(target, QEvent(QEvent.Show)) is True
    assert log == [("second", QEvent.Show)]  # fermato: il primo non lo vede


def test_app_filters_get_only_their_events(app, tmp_path, monkeypatch):
    """Costruendo e mostrando le Impostazioni (migliaia di eventi di ogni tipo) ogni filtro
    dell'app vede solo i suoi tipi, non TUTTI gli eventi (costerebbero circa 280 ms su 455)."""
    window = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    wanted = {
        "wheel_guard": {QEvent.Show, QEvent.Wheel},
        "focus_ring": {QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.FocusIn, QEvent.FocusOut},
        "tips_guard": {QEvent.ToolTip, QEvent.Show},
        "hover_fade": {QEvent.Enter, QEvent.Leave},
        "title_bars": {QEvent.Show},
    }
    assert motion.hover_fade() is app.hover_fade and titlebar.title_bars() is app.title_bars
    seen = {name: set() for name in wanted}
    for name in wanted:
        handler = getattr(app, name)
        original = handler.eventFilter

        def spy(obj, event, name=name, original=original):
            seen[name].add(event.type())
            return original(obj, event)

        monkeypatch.setattr(handler, "eventFilter", spy)
    dialog = SettingsDialog(window)
    dialog.show()
    QApplication.processEvents()
    dialog.close()
    window.close()
    for name, kinds in wanted.items():
        assert seen[name] <= kinds, (name, seen[name] - kinds)
    assert QEvent.Show in seen["title_bars"] and QEvent.Show in seen["wheel_guard"]  # arrivano ancora
