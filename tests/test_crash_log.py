"""Righe 0x8001010d in error.log: il faulthandler scrive come "fatal" anche
l'eccezione di Windows 0x8001010d, che Windows poi gestisce (UI Automation: lettori di schermo,
strumenti di prova). A chiusura normale dell'app si tolgono SOLO i blocchi con quella riga esatta
scritti dalla sessione; un crash vero, altri codici, eccezioni Python e righe simili restano.

Le prove "vere" girano in un processo a parte con l'avvio vero dell'app (`python -m
camera_oscura.ui`): `RaiseException` chiamata da ctypes produce un'eccezione 0x8001010d vera che
passa dal faulthandler e poi torna a Python come OSError (gestita), come fa Windows con UI Automation."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from camera_oscura.ui.crash import HANDLED_HEADER, drop_handled_blocks

BLOCK = (f"{HANDLED_HEADER}\n\n"
         "Thread 0x00001670 [_Worker] (most recent call first):\n"
         '  File "camera_oscura\\core\\flat_field.py", line 235 in _median_blocks\n\n'
         "Current thread 0x0000672c (most recent call first):\n"
         '  File "camera_oscura\\ui\\app.py", line 151 in main\n\n'
         "Current thread's C stack trace (most recent call first):\n"
         "  <cannot get C stack on this system>\n")
REAL_CRASH = ("Windows fatal exception: access violation\n\n"
              "Current thread 0x0000672c (most recent call first):\n"
              '  File "camera_oscura\\ui\\app.py", line 151 in main\n')
OTHER_CODE = BLOCK.replace("0x8001010d", "0x8001010e")


def test_drops_only_the_exact_block():
    text, dropped = drop_handled_blocks("--- 2026-12-11T21:20:52\nprima\n" + BLOCK + "--- 2026-12-12\ndopo\n")
    assert dropped == 1 and text == "--- 2026-12-11T21:20:52\nprima\n--- 2026-12-12\ndopo\n"


def test_two_blocks_in_a_row_and_windows_line_ends():
    text, dropped = drop_handled_blocks((BLOCK + BLOCK).replace("\n", "\r\n") + "--- x\r\n")
    assert dropped == 2 and text == "--- x\r\n"


@pytest.mark.parametrize("similar", [
    OTHER_CODE,  # un altro codice COM, uguale per una cifra
    REAL_CRASH,  # crash vero
    BLOCK.replace(HANDLED_HEADER, HANDLED_HEADER + " (extra)"),  # stessa riga con altro testo dopo
    BLOCK.replace(HANDLED_HEADER, " " + HANDLED_HEADER),  # rientrata
    BLOCK.replace(HANDLED_HEADER, HANDLED_HEADER.upper()),
    "Traceback (most recent call last):\n  File \"x.py\", line 1\nOSError: [WinError -2147417843] code 0x8001010d\n",
    "note: Windows fatal exception: code 0x8001010d seen in another log\n",
])
def test_similar_lines_are_kept(similar):
    """ERRORE VOLUTO: righe simili ma diverse non spariscono."""
    text, dropped = drop_handled_blocks(similar)
    assert dropped == 0 and text == similar


def test_real_crash_right_after_a_handled_block_is_kept():
    """ERRORE VOLUTO: un crash vero subito dopo un blocco gestito (senza riga di separazione)."""
    text, dropped = drop_handled_blocks(BLOCK + REAL_CRASH + OTHER_CODE)
    assert dropped == 1 and text == REAL_CRASH + OTHER_CODE


def _run_app(tmp_path, body: str, before: str = ""):
    """L'avvio vero dell'app con una `main` finta: Qt e la finestra non servono, la chiusura normale
    passa comunque da `app.main` (create_app, MainWindow e preferenze sostituite)."""
    log = tmp_path / "CameraOscura" / "error.log"
    if before:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_bytes(before.encode("utf-8"))
    code = ("import ctypes, faulthandler, runpy, types\n"
            "import camera_oscura.ui.app as a\n"
            "def rpc(code):\n"
            "    try:\n"
            "        ctypes.windll.kernel32.RaiseException(code, 0, 0, None)\n"
            "    except OSError:\n"
            "        pass\n"
            "class App:\n"
            "    def exec(self):\n"
            + "".join(f"        {line}\n" for line in body.splitlines()) +
            "        return 0\n"
            "a.create_app = lambda argv: App()\n"
            "a.preferences = lambda: None\n"
            "a.install_translation = a.configure_engine = a.chosen_language = lambda *x: None\n"
            "a.MainWindow = lambda prefs: types.SimpleNamespace(show_saved=lambda: None, restart_requested=False)\n"
            "runpy.run_module('camera_oscura.ui', run_name='__main__')\n")
    env = dict(os.environ, APPDATA=str(tmp_path), QT_QPA_PLATFORM="offscreen", CAMERA_OSCURA_INSTANCE="off")
    done = subprocess.run([sys.executable, "-X", "faulthandler=0", "-c", code], env=env,
                          capture_output=True, timeout=120)
    return done, log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""


@pytest.mark.skipif(sys.platform != "win32", reason="eccezioni di Windows")
def test_real_handled_exceptions_dropped_others_kept(tmp_path):
    """Tre 0x8001010d veri e gestiti spariscono (una riga col numero); un 0x8001010e vero resta,
    e resta il blocco 0x8001010d di una sessione PRECEDENTE (scritto prima dell'avvio)."""
    done, log = _run_app(tmp_path, "rpc(0x8001010D)\nrpc(0x8001010E)\nrpc(0x8001010D)\nrpc(0x8001010D)",
                         before="--- sessione di prima\n" + BLOCK)
    assert done.returncode == 0, done.stderr
    assert log.count(HANDLED_HEADER + "\n") == 1  # solo quello della sessione di prima
    assert log.index(HANDLED_HEADER + "\n") < log.index("0x8001010e")
    assert "Windows fatal exception: code 0x8001010e" in log
    assert f"{HANDLED_HEADER}: 3 handled exception(s) omitted" in log


@pytest.mark.skipif(sys.platform != "win32", reason="eccezioni di Windows")
def test_real_crash_after_handled_exception_keeps_everything(tmp_path):
    """ERRORE VOLUTO: un crash nativo vero dopo un 0x8001010d gestito. Il processo cade prima della
    chiusura normale: nel registro restano il crash e anche il blocco 0x8001010d (nulla si tocca)."""
    done, log = _run_app(tmp_path, "rpc(0x8001010D)\nfaulthandler._sigsegv()")
    assert done.returncode != 0
    assert HANDLED_HEADER in log and "Fatal Python error" in log and "Current thread" in log, log
    assert "omitted" not in log


@pytest.mark.skipif(sys.platform != "win32", reason="eccezioni di Windows")
def test_no_handled_exception_leaves_the_log_untouched(tmp_path):
    before = "--- prima\nqualcosa\n" + REAL_CRASH
    done, log = _run_app(tmp_path, "rpc(0x8001010E)", before=before)
    assert done.returncode == 0, done.stderr
    assert log.startswith(before) and "omitted" not in log and "0x8001010e" in log
