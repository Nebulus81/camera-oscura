"""Interruttore Python/Rust nelle Impostazioni › Avanzate e scelta del motore all'avvio,
con gli errori voluti (Rust scelto con il modulo mancante, preferenza rovinata,
variabile d'ambiente sbagliata). Piattaforma offscreen; nessun modulo compilato richiesto."""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QLabel

from camera_oscura.core import native
from camera_oscura.ui.app import configure_engine, create_app
from camera_oscura.ui.dialogs.settings import ENGINE_KEY, PAGE_ADVANCED, SettingsDialog
from camera_oscura.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def prefs(tmp_path):
    return QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)


@pytest.fixture
def log(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.delenv(native.ENGINE_ENV, raising=False)
    yield tmp_path / "appdata" / "CameraOscura" / "error.log"
    native.configure(None, env={})


@pytest.fixture
def no_rust(monkeypatch):
    monkeypatch.setattr(native, "MODULE_NAME", "camera_oscura_rs_che_non_esiste")


def _dialog(prefs):
    if sys.platform == "darwin":
        pytest.skip("sul Mac la pagina Avanzate non c'è: lo controlla test_mac.py")
    window = MainWindow(prefs)
    dialog = SettingsDialog(window)
    dialog.open_page(PAGE_ADVANCED)
    return window, dialog


def _close(window, dialog):
    dialog.reject()
    window.close()
    window.deleteLater()


def _checked(dialog) -> str:
    return native.ENGINES[dialog.engine.checkedId()]


def test_the_page_presents_rust_as_optional(app, prefs, log):
    """Versione stabile: la spiegazione non parla di beta né di prova."""
    window, dialog = _dialog(prefs)
    assert dialog.engine.button(1).text() == "Rust (optional)"
    page = dialog.stack.currentWidget()
    text = " ".join(w.text() for w in page.findChildren(QLabel))
    assert "Rust is optional" in text
    assert "beta" not in text and "test" not in text
    _close(window, dialog)


def test_rust_chosen_and_missing_app_starts_on_python_and_says_so(app, prefs, log, no_rust):
    prefs.setValue(ENGINE_KEY, native.ENGINE_RUST)
    engine = configure_engine(prefs)
    assert engine.chosen == native.ENGINE_RUST and engine.active == native.ENGINE_PYTHON
    window, dialog = _dialog(prefs)
    window.show()
    app.processEvents()
    assert window.isVisible()
    text = log.read_text(encoding="utf-8")
    assert text.count(native.ERR_MISSING) == 1 and "Python is used" in text
    status = dialog.engine_status.text()
    assert status == "Rust is not available in this installation: Python is used."
    assert _checked(dialog) == native.ENGINE_RUST  # la scelta resta quella salvata
    assert all(b.accessibleDescription() == status for b in dialog.engine.buttons())
    _close(window, dialog)


@pytest.mark.parametrize("value", ["rovinato", "1", "@Variant(\\0\\0\\0\\x7f\\0\\0\\0\\x10QHash)"])
def test_damaged_preference_in_ini_means_python(app, prefs, log, tmp_path, value):
    ini = tmp_path / "prefs.ini"
    ini.write_text(f"[advanced]\nengine={value}\n", encoding="utf-8")
    damaged = QSettings(str(ini), QSettings.IniFormat)
    assert configure_engine(damaged).chosen == native.ENGINE_PYTHON
    window, dialog = _dialog(damaged)
    assert _checked(dialog) == native.ENGINE_PYTHON  # valore di partenza
    if not value.startswith("@Variant"):  # un @Variant illeggibile Qt lo legge come "nessun valore"
        assert native.ERR_INVALID_ENGINE in log.read_text(encoding="utf-8")
    _close(window, dialog)


def test_invalid_environment_variable_means_python(app, prefs, log, monkeypatch):
    prefs.setValue(ENGINE_KEY, native.ENGINE_RUST)
    monkeypatch.setenv(native.ENGINE_ENV, "turbo")
    assert configure_engine(prefs).chosen == native.ENGINE_PYTHON
    assert native.ERR_INVALID_ENGINE in log.read_text(encoding="utf-8")


def test_switch_saves_and_asks_for_a_restart(app, prefs, log, no_rust):
    configure_engine(prefs)  # niente scelto: Python
    window, dialog = _dialog(prefs)
    assert _checked(dialog) == native.ENGINE_PYTHON and dialog.engine_note.isHidden()
    dialog.engine.button(1).click()
    assert prefs.value(ENGINE_KEY) == native.ENGINE_RUST and not dialog.engine_note.isHidden()
    dialog.engine.button(0).click()  # tornati al motore in uso: nessun riavvio
    assert prefs.value(ENGINE_KEY) == native.ENGINE_PYTHON and dialog.engine_note.isHidden()
    assert not log.exists()  # Python scelto e modulo mancante: nessuna riga nel registro
    _close(window, dialog)


@pytest.mark.parametrize("error,words", [
    ("", "Rust is available"),
    (native.ERR_LOAD_FAILED, "could not be loaded"),
    (native.ERR_INTERFACE, "another version"),
])
def test_status_line_explains_the_module(app, prefs, log, monkeypatch, error, words):
    from types import ModuleType
    import sys
    module = ModuleType(native.MODULE_NAME)
    module.INTERFACE_VERSION = native.INTERFACE_VERSION + (1 if error == native.ERR_INTERFACE else 0)
    if error == native.ERR_LOAD_FAILED:
        monkeypatch.setattr(native, "probe", lambda: native.Probe(None, native.ERR_LOAD_FAILED, "finto"))
    else:
        monkeypatch.setitem(sys.modules, native.MODULE_NAME, module)
    prefs.setValue(ENGINE_KEY, native.ENGINE_RUST)
    configure_engine(prefs)
    window, dialog = _dialog(prefs)
    status = dialog.engine_status.text()
    assert words in status
    assert ("In use now: Rust." in status) == (error == "")
    assert native.MODULE_NAME not in status and "native_" not in status  # nessun codice interno
    _close(window, dialog)
