"""Errori all'avvio e durante l'uso, visibili anche senza console.

Avviata con pythonw.exe (o come eseguibile) l'app gira niente finestra dei comandi,
quindi un errore non stampato andrebbe perso. Qui solo la libreria standard, così funziona
anche se manca PySide6 o un altro pacchetto: il testo va in un file di registro
(%APPDATA%\\CameraOscura\\error.log) e in una finestra di Windows.
"""

from __future__ import annotations

import datetime
import os
import sys
import traceback
from pathlib import Path


def log_path() -> Path:
    return Path(os.environ.get("APPDATA", Path.home())) / "CameraOscura" / "error.log"


_native_log = None  # il file resta aperto per tutta la vita del processo: il faulthandler ci scrive al crash


def log_native_crashes() -> None:
    """I crash nativi (memoria non valida dentro Qt o PySide)
    non passano da `sys.excepthook`: senza console si perdevano. Il faulthandler scrive nello
    stesso registro la pila Python di tutti i thread. Limite: su Windows può scrivere anche
    un'eccezione che il programma poi gestisce da solo (raro); il registro lo dice con la sua riga."""
    global _native_log
    import faulthandler
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        _native_log = path.open("a", encoding="utf-8")
    except OSError:
        return  # niente registro: l'app parte lo stesso
    faulthandler.enable(file=_native_log, all_threads=True)


def note(text: str) -> None:
    """Una riga nel registro senza finestra (problemi che l'app supera da sola)."""
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n--- {datetime.datetime.now().isoformat(timespec='seconds')}\n{text}\n")
    except OSError:
        pass
    if sys.stderr is not None:
        print(text, file=sys.stderr)


def report(exc_type, exc, tb) -> None:
    """Scrive l'errore nel registro e lo mostra (anche come sys.excepthook)."""
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n--- {datetime.datetime.now().isoformat(timespec='seconds')}\n{text}")
    except OSError:
        path = None
    if sys.stderr is not None:  # con python.exe (console) si vede anche lì
        print(text, file=sys.stderr)
    if sys.platform == "win32" and not os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        import ctypes

        message = f"{exc_type.__name__}: {exc}\n\n" + (f"Details: {path}" if path else text[-1500:])
        ctypes.windll.user32.MessageBoxW(None, message, "Camera Oscura – error", 0x10)
