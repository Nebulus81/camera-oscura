"""Errori all'avvio e durante l'uso, visibili anche senza console.

Avviata con pythonw.exe (o come eseguibile) l'app gira niente finestra dei comandi,
quindi un errore non stampato andrebbe perso. Qui solo la libreria standard, così funziona
anche se manca PySide6 o un altro pacchetto: il testo va in un file di registro
(%APPDATA%\\CameraOscura\\error.log; sul Mac ~/.config/CameraOscura/error.log) e in una finestra
del sistema.
"""

from __future__ import annotations

import datetime
import os
import subprocess
import sys
import traceback
from pathlib import Path


def log_path() -> Path:
    """Accanto a preferenze e catalogo. Fuori da Windows QSettings (formato INI) usa ~/.config o
    XDG_CONFIG_HOME: la stessa regola qui, senza importare Qt."""
    folder = os.environ.get("APPDATA")
    if not folder:
        folder = Path.home() if sys.platform == "win32" else (
            Path.home() / (os.environ.get("XDG_CONFIG_HOME") or ".config"))
    return Path(folder) / "CameraOscura" / "error.log"


def mac_alert(title: str, text: str) -> None:
    """Finestra d'avviso del Mac con OK, anche senza Qt; aspetta la chiusura. I testi passano come
    argomenti, mai dentro lo script: virgolette e barre non lo rompono."""
    try:
        subprocess.run(["osascript", "-e", "on run argv",
                        "-e", "display alert (item 1 of argv) message (item 2 of argv)", "-e", "end run",
                        title, text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    except OSError:
        pass  # il testo è già in error.log o su stderr


_native_log = None  # il file resta aperto per tutta la vita del processo: il faulthandler ci scrive al crash
_session_start = 0  # byte del registro da cui scrive questa sessione (solo lì si tolgono i blocchi gestiti)

# Eccezione di Windows GIÀ GESTITA che il faulthandler scrive come "fatal": 0x8001010d,
# RPC_E_CANTCALLOUT_ININPUTSYNCCALL, nasce quando un programma legge le finestre con UI Automation
# (lettori di schermo, strumenti di prova); l'app continua. Si riconosce SOLO questa riga intera,
# seguita dalle pile dei thread del faulthandler; ogni altro codice o testo resta nel registro.
HANDLED_HEADER = "Windows fatal exception: code 0x8001010d"


def log_native_crashes() -> None:
    """I crash nativi (memoria non valida dentro Qt o PySide)
    non passano da `sys.excepthook`: senza console si perdevano. Il faulthandler scrive nello
    stesso registro la pila Python di tutti i thread. Limite: su Windows può scrivere anche
    un'eccezione che il programma poi gestisce da solo (raro); il registro lo dice con la sua riga."""
    global _native_log, _session_start
    import faulthandler
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        _session_start = path.stat().st_size if path.exists() else 0
        _native_log = path.open("a", encoding="utf-8")
    except OSError:
        return  # niente registro: l'app parte lo stesso
    faulthandler.enable(file=_native_log, all_threads=True)


def _faulthandler_section(line: str) -> bool:
    """Una riga che sta dentro un blocco del faulthandler: vuota, titolo di un thread o della pila
    C, oppure rientrata di due spazi (righe "File ..." e "<cannot get C stack ...>")."""
    return not line or line.startswith(("Thread 0x", "Current thread", "  "))


def drop_handled_blocks(text: str) -> tuple[str, int]:
    """Il testo senza i blocchi del faulthandler che cominciano con la riga esatta HANDLED_HEADER
    (riga e pile dei thread che la seguono), e quanti blocchi ha tolto."""
    out, dropped, skipping = [], 0, False
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        if bare == HANDLED_HEADER:
            skipping, dropped = True, dropped + 1
            continue
        if skipping and _faulthandler_section(bare):
            continue
        skipping = False
        out.append(line)
    return "".join(out), dropped


def drop_handled_native_noise() -> int:
    """A chiusura normale dell'app: toglie dal registro i blocchi 0x8001010d scritti da QUESTA
    sessione (il processo è arrivato fin qui, quindi erano gestiti) e lascia una riga col loro
    numero. Un crash vero chiude il processo prima: lì nulla si tocca. Restituisce i blocchi tolti."""
    import faulthandler
    if _native_log is None:
        return 0
    path = log_path()
    faulthandler.disable()  # nessuna scrittura del faulthandler a metà della riscrittura
    try:
        with path.open("rb+") as f:
            f.seek(_session_start)
            text, dropped = drop_handled_blocks(f.read().decode("utf-8", errors="surrogateescape"))
            if dropped:
                f.seek(_session_start)
                f.write(text.encode("utf-8", errors="surrogateescape"))
                f.truncate()
    except OSError:
        dropped = 0
    finally:
        faulthandler.enable(file=_native_log, all_threads=True)  # il registro scrive in coda (modo "a")
    if dropped:
        note(f"{HANDLED_HEADER}: {dropped} handled exception(s) omitted "
             "(a program reading the windows, e.g. a screen reader; the app went on)")
    return dropped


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
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return
    message = f"{exc_type.__name__}: {exc}\n\n" + (f"Details: {path}" if path else text[-1500:])
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "Camera Oscura – error", 0x10)
    elif sys.platform == "darwin":
        mac_alert("Camera Oscura – error", message)
