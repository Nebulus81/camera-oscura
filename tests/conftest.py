"""Impostazioni comuni dei test."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from camera_oscura.ui import motion  # noqa: E402

# Animazioni spente nei test: risultati deterministici, si va subito allo stato finale
motion.ENABLED = False

import pytest  # noqa: E402

# Finestra modale o menu aperto da più di tanti secondi in un test = test che non lo sa chiudere:
# si chiude a forza e il test fallisce con il nome della finestra, invece di restare appeso
MODAL_LIMIT_S = 15.0
# Una finestra che resta aperta anche dopo le chiusure a forza: dopo tanti secondi dalla prima
# la suite si ferma con il nome del test e della finestra (dentro un exec() appeso un test non
# può fallire da solo: meglio fermarsi subito che restare appesi per ore)
MODAL_HARD_LIMIT_S = 60.0


@pytest.fixture(autouse=True)
def _engine_from_environment():
    """Ogni test parte con il motore della variabile CAMERA_OSCURA_ENGINE: senza, Python
    come sempre; con `rust` tutta la suite gira sul motore Rust (i test che cambiano motore lo
    rimettono a posto qui, al test dopo)."""
    from camera_oscura.core import native
    native.configure(None)
    yield


@pytest.fixture(autouse=True)
def _free_windows():
    """Dopo ogni test le finestre si cancellano davvero e il foglio di stile dell'app si toglie
    Senza: close() + deleteLater() senza un ciclo di eventi non liberano nulla, e ogni
    nuova finestra o cambio di tema riapplicava il foglio di stile a TUTTI i widget dei test
    precedenti (0,4 s la prima finestra, 22 s la quindicesima: suite da 37 min a 3 h)."""
    yield
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return
    for widget in QApplication.topLevelWidgets():
        widget.close()
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()
    app.setStyleSheet("")  # la prossima MainWindow lo rimette: costruita senza, costa come la prima


@pytest.fixture(autouse=True)
def _modal_guard(request):
    from PySide6.QtWidgets import QApplication
    if not isinstance(QApplication.instance(), QApplication):
        yield None  # test senza interfaccia (o app creata dentro il test)
        return
    from modal_guard import ModalGuard
    # @pytest.mark.modal_limit(s): solo per i test con una finestra che resta aperta di proposito
    # a lungo (avanzamento delle esportazioni con le scansioni vere); gli altri restano a 15 s
    marker = request.node.get_closest_marker("modal_limit")
    limit = float(marker.args[0]) if marker else MODAL_LIMIT_S
    guard = ModalGuard(limit, MODAL_HARD_LIMIT_S, _stop_the_suite(request))
    yield guard
    guard.stop()
    if guard.closed:
        pytest.fail(f"Finestra modale non gestita dal test, aperta da più di {limit:g} s "
                    f"e chiusa a forza: {', '.join(guard.closed)}", pytrace=False)


def _stop_the_suite(request):
    def stop(names: list[str]) -> None:
        import faulthandler
        import sys
        capman = request.config.pluginmanager.getplugin("capturemanager")
        if capman is not None:
            capman.suspend_global_capture(in_=True)  # il messaggio va nell'uscita vera, non nel buffer
        sys.stderr.write(f"\n\nSUITE FERMATA: {request.node.nodeid}: finestra ancora aperta "
                         f"{MODAL_HARD_LIMIT_S:g} s dopo la chiusura a forza: {', '.join(dict.fromkeys(names))}\n")
        sys.stderr.flush()
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
        sys.stderr.flush()
        os._exit(3)
    return stop


@pytest.fixture(autouse=True)
def _no_narrow_screen_rule():
    """Lo schermo finto della piattaforma offscreen è largo 800 px: la regola degli schermi
    stretti (`MainWindow.fit_screen`, `fit_dialog`, `_back_on_screen`) chiuderebbe un
    pannello laterale, stringerebbe le finestre di dialogo e riporterebbe la finestra (minimo
    1290 px) dentro lo schermo in ogni test. Spenta qui; la regola si prova in
    sottoprocessi con uno schermo vero di 1366 × 768 al 125% (`test_ui_narrow_screens_and_links.py`).
    Senza la fixture `monkeypatch`: richiesta qui, si creerebbe prima della finestra del test e
    annullerebbe le sostituzioni del test DOPO la chiusura della finestra."""
    from camera_oscura.ui.dialogs import export, import_roll, settings
    from camera_oscura.ui.main_window import MainWindow
    saved = [(MainWindow, name, getattr(MainWindow, name)) for name in ("fit_screen", "_back_on_screen")]
    saved += [(module, "fit_dialog", module.fit_dialog) for module in (export, import_roll, settings)]
    MainWindow.fit_screen = lambda self, screen=None: None
    MainWindow._back_on_screen = lambda self: None
    for module in (export, import_roll, settings):
        module.fit_dialog = lambda dialog: None
    yield
    for owner, name, value in saved:
        setattr(owner, name, value)
