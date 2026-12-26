"""Adattamenti per il Mac. Le prove del primo gruppo girano ovunque, con il sistema finto;
quelle del secondo solo dove c'è `fcntl` (Mac e Linux), con processi e cartelle veri."""

from __future__ import annotations

import os
import signal
import stat
import subprocess
import sys
import types
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from camera_oscura.ui import crash, motion, single_instance
from camera_oscura.ui.app import create_app
from camera_oscura.ui.keys import native_keys
from camera_oscura.ui.main_window import CATALOG_FILE, MainWindow
from camera_oscura.ui.prefs import preferences
from test_single_instance import LAUNCH, _holder, _start

real_unix = pytest.mark.skipif(sys.platform == "win32", reason="blocco dei file e permessi di Mac e Linux")


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def mac(monkeypatch, tmp_path):
    """L'app crede di essere su un Mac; i suoi file vanno in tmp_path."""
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv(single_instance.ENV, raising=False)
    yield tmp_path / "CameraOscura"


@pytest.fixture
def fake_fcntl(monkeypatch):
    """`flock` finto: un file già bloccato (stesso percorso) dà BlockingIOError; chiuderlo lo libera."""
    locked: dict[int, tuple] = {}

    def flock(file, _how):
        info = os.fstat(file)
        if (info.st_dev, info.st_ino) in locked.values():
            raise BlockingIOError
        locked[file] = (info.st_dev, info.st_ino)
    monkeypatch.setitem(sys.modules, "fcntl", types.SimpleNamespace(flock=flock, LOCK_EX=2, LOCK_NB=4))
    real_close = os.close
    monkeypatch.setattr(single_instance.os, "close", lambda file: (locked.pop(file, None), real_close(file)))


# ------------------------------------------------------------------ ovunque, sistema finto

@pytest.mark.parametrize("text, on_mac", [
    ("Rotate left (Ctrl+[)", "Rotate left (⌘[)"),
    ("Prima copia un ritaglio (Ctrl+Maiusc+C).", "Prima copia un ritaglio (⇧⌘C)."),
    ("Copy a crop first (Ctrl+Shift+C).", "Copy a crop first (⇧⌘C)."),
    ("Ctrl + rotellina ingrandisce", "⌘ + rotellina ingrandisce"),
    ("Ctrl", "⌘"),
    ("Controllo", "Controllo"),
])
def test_keys_in_the_texts(monkeypatch, text, on_mac):
    monkeypatch.setattr(sys, "platform", "win32")
    assert native_keys(text) == text
    monkeypatch.setattr(sys, "platform", "darwin")
    assert native_keys(text) == on_mac


def test_no_ctrl_left_in_the_window(app, mac):
    """Finestra e Impostazioni con i rami del Mac: nessun "Ctrl" e nessun "File Explorer" a schermo."""
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    window = MainWindow(QSettings(str(mac / "prefs.ini"), QSettings.IniFormat))
    dialog = SettingsDialog(window)
    texts = [w.toolTip() for top in (window, dialog) for w in top.findChildren(QWidget)]
    texts += [w.text() for top in (window, dialog) for w in top.findChildren(QLabel)]
    assert not [t for t in texts if "Ctrl" in t or "File Explorer" in t]
    assert any("⌘" in t for t in texts)
    dialog.close()
    window.close()


def test_error_log_stays_next_to_the_preferences(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert crash.log_path() == Path.home() / ".config" / "CameraOscura" / "error.log"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert crash.log_path() == tmp_path / "CameraOscura" / "error.log"


def test_second_copy_is_stopped(mac, fake_fcntl):
    """ERRORE VOLUTO: seconda copia aperta; dopo la chiusura della prima si riparte."""
    assert single_instance.acquire()
    held = list(single_instance._held)
    assert not single_instance.acquire()
    assert single_instance._held == held  # la seconda non tiene nulla
    single_instance.release()
    assert single_instance.acquire()
    single_instance.release()
    assert (mac / "instance.lock").exists()  # il file resta, il blocco no


def test_lock_that_cannot_be_made_does_not_stop_the_app(mac, fake_fcntl, capsys):
    """ERRORE VOLUTO: la cartella delle preferenze non si può creare (al suo posto c'è un file)."""
    mac.write_text("non sono una cartella")
    assert single_instance.acquire() and not single_instance._held
    assert "single_instance_failed" in capsys.readouterr().err


def test_error_window(mac, monkeypatch):
    """L'errore va nel registro e in una finestra del Mac; il testo passa come argomento."""
    calls = []
    monkeypatch.setattr(crash.subprocess, "run", lambda command, **_: calls.append(command))
    monkeypatch.setenv("QT_QPA_PLATFORM", "cocoa")
    crash.report(ValueError, ValueError('con "virgolette" e \\'), None)
    assert 'con "virgolette" e \\' in (mac / "error.log").read_text(encoding="utf-8")
    (command,) = calls
    assert command[0] == "osascript" and 'con "virgolette" e \\' in command[-1]
    assert not any("virgolette" in part for part in command[:-1])
    single_instance.tell_already_open()
    assert calls[1][-1] == single_instance.message()
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    crash.report(ValueError, ValueError("x"), None)
    assert len(calls) == 2  # nei test nessuna finestra


def test_missing_osascript_is_survived(monkeypatch):
    """ERRORE VOLUTO: senza il programma delle finestre l'avviso non diventa un secondo errore."""
    def missing(*_args, **_kwargs):
        raise FileNotFoundError("osascript")
    monkeypatch.setattr(crash.subprocess, "run", missing)
    crash.mac_alert("titolo", "testo")


def test_reduce_motion_is_read_from_qt(app, monkeypatch):
    from PySide6.QtCore import Qt
    monkeypatch.setattr(sys, "platform", "darwin")
    assert motion.reduced_motion() in (True, False)  # lettura vera di Qt, senza crash
    for value in (Qt.MotionPreference.ReducedMotion, Qt.MotionPreference.NoPreference):
        access = types.SimpleNamespace(motionPreference=lambda v=value: v)
        hints = types.SimpleNamespace(accessibility=lambda a=access: a)
        fake = types.SimpleNamespace(instance=lambda h=hints: types.SimpleNamespace(styleHints=lambda: h))
        monkeypatch.setattr(motion, "QApplication", fake)
        assert motion.reduced_motion() is (value == Qt.MotionPreference.ReducedMotion)


# ------------------------------------------------------------------ solo Mac e Linux, sistema vero

@real_unix
def test_real_log_folder_is_the_preferences_folder(monkeypatch):
    monkeypatch.delenv("APPDATA", raising=False)
    assert crash.log_path().parent == Path(preferences().fileName()).parent


@real_unix
def test_real_second_copy(tmp_path):
    """ERRORE VOLUTO: la seconda copia vera dice "già aperta" e non arriva all'interfaccia."""
    marks = tmp_path / "marks"
    marks.mkdir()
    holder = _holder("prova", tmp_path)
    try:
        second = _start(LAUNCH, "prova", tmp_path, marks, 0)
        out, err = second.communicate(timeout=120)
    finally:
        holder.communicate("\n", timeout=30)
    assert second.returncode == 0 and not list(marks.iterdir()), (out, err)
    assert "already open" in err or "già aperta" in err
    assert "CATALOG=False QAPP=False" in out


@real_unix
def test_real_killed_copy_leaves_no_lock(tmp_path, monkeypatch):
    """ERRORE VOLUTO: la prima copia uccisa non lascia il catalogo bloccato, nemmeno se aveva
    lanciato un altro programma ancora aperto."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv(single_instance.ENV, "prova")
    holder = _holder("prova", tmp_path)
    assert not single_instance.acquire()
    os.kill(holder.pid_inside, signal.SIGKILL)
    holder.wait(timeout=30)
    assert single_instance.acquire()
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        single_instance.release()
        assert single_instance.acquire()  # il figlio ancora aperto non ha ereditato il blocco
    finally:
        child.communicate(b"\n", timeout=30)
        single_instance.release()


@real_unix
def test_real_read_only_preferences_folder(app, tmp_path, monkeypatch):
    """ERRORE VOLUTO: cartella delle preferenze in sola lettura: niente crash, l'app si apre e dice
    che il catalogo non si apre."""
    folder = tmp_path / "CameraOscura"
    folder.mkdir()
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv(single_instance.ENV, "prova")
    folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        assert single_instance.acquire()  # senza blocco, ma parte
        window = MainWindow(QSettings(str(folder / "prefs.ini"), QSettings.IniFormat))
        assert window.catalog is None and CATALOG_FILE in window.library.empty.text()
        window.close()
    finally:
        folder.chmod(stat.S_IRWXU)
        single_instance.release()
