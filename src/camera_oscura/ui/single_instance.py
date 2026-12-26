"""Una sola Camera Oscura aperta per utente.

Due istanze userebbero lo stesso catalogo, le stesse preferenze e le stesse miniature e
potrebbero rovinarsi i dati a vicenda. Il controllo è un mutex di Windows con nome, creato per
primo all'avvio dell'interfaccia (ui/__main__.py), prima di Qt, del catalogo e di qualunque file.
Windows toglie il mutex da solo quando si chiude l'ultimo processo che lo tiene, anche dopo un
crash o una chiusura dal Task Manager: non resta mai un "già aperta" fasullo.
Sul Mac (e su Linux) lo stesso compito lo fa il blocco `flock` su un file accanto al catalogo: anche
quello lo toglie il sistema con il processo; il file vuoto che resta non blocca nulla.

Vale solo per l'interfaccia: il comando del rullino (`python -m camera_oscura.cli`) e i test
che creano le finestre direttamente non passano da qui. Solo libreria standard nella strada
normale (nessun costo sull'avvio); Qt si importa solo per tradurre il messaggio.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import sys

from camera_oscura.ui.crash import log_path, mac_alert, note

# "off" = nessun controllo (strumenti che lanciano l'app); un altro valore = nome del mutex (test)
ENV = "CAMERA_OSCURA_INSTANCE"
# Nome fisso cercato dal programma di installazione e dalla disinstallazione (AppMutex in
# packaging/installer.iss): avvisano se l'app è aperta. Non cambiarlo.
INSTALLER_MUTEX = "CameraOscuraRunning"
ERROR_ACCESS_DENIED, ERROR_ALREADY_EXISTS = 5, 183


def QT_TRANSLATE_NOOP(context: str, text: str) -> str:  # noqa: N802
    """Segna il testo per pyside6-lupdate senza importare Qt (lupdate guarda solo il nome)."""
    return text


CONTEXT = "SingleInstance"
ALREADY_OPEN = QT_TRANSLATE_NOOP("SingleInstance", "Camera Oscura is already open in another window.")

_held: list[int] = []  # maniglie dei mutex (o file bloccati), tenute aperte per tutta la vita dell'app


def mutex_name(user: str | None = None) -> str:
    """Nome per utente nello spazio Global: stesso utente in due sessioni (es. Desktop remoto)
    condivide %APPDATA%, quindi conta come la stessa istanza. Il nome dell'utente è ridotto a
    un'impronta (non compare negli oggetti di Windows)."""
    # shortcut: utente dalle variabili d'ambiente di Windows, non dal SID; basta per separare gli utenti
    if user is None:
        user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}"
    return "Global\\CameraOscura-" + hashlib.sha256(user.lower().encode("utf-8")).hexdigest()[:16]


def _create(name: str) -> tuple[int | None, int]:
    """CreateMutexW: (maniglia o None, codice d'errore di Windows)."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # tipi di ctypes, non wintypes: 2 ms in meno
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    handle = kernel32.CreateMutexW(None, False, name)
    return handle, ctypes.get_last_error()


def _lock_file(name: str) -> int | None:
    """Fuori da Windows: il file bloccato, None se lo tiene un'altra copia. Il blocco vale per il file
    aperto e i processi lanciati dall'app non lo ereditano (Python apre i file così)."""
    import fcntl
    folder = log_path().parent  # la cartella del catalogo: il blocco protegge quello
    folder.mkdir(parents=True, exist_ok=True)
    file = os.open(folder / f"{name}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(file)
        return None
    except OSError:
        os.close(file)
        raise
    return file


def _close(handle: int) -> None:
    if sys.platform != "win32":
        os.close(handle)
        return
    ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(handle))


def acquire() -> bool:
    """True = l'avvio continua (nessun'altra istanza, controllo spento, oppure controllo non
    riuscito: in quel caso una riga in error.log, l'utente non resta mai bloccato).
    False = un'altra Camera Oscura di questo utente è già aperta."""
    setting = os.environ.get(ENV, "")
    if setting.lower() == "off":
        return True
    try:
        if sys.platform != "win32":
            file = _lock_file(setting or "instance")
            if file is None:
                return False
            _held.append(file)
            return True
        name = setting or mutex_name()
        handle, error = _create(name)
        # accesso negato = il mutex c'è ma l'ha creato una copia con più diritti (es. avviata
        # come amministratore): è comunque un'istanza aperta
        if error in (ERROR_ALREADY_EXISTS, ERROR_ACCESS_DENIED):
            if handle:
                _close(handle)
            return False
        if not handle:
            note(f"single_instance_failed: CreateMutexW error {error}; started without the check")
            return True
        _held.append(handle)
        for extra in (INSTALLER_MUTEX, "Global\\" + INSTALLER_MUTEX):  # solo informativi
            handle, _ = _create(extra)
            if handle:
                _held.append(handle)
    except Exception as exc:  # il controllo non deve mai impedire l'avvio
        note(f"single_instance_failed: {exc!r}; started without the check")
    return True


def release() -> None:
    """Lascia i mutex o il file (prima di "Riavvia ora": la nuova copia parte mentre questa chiude)."""
    while _held:
        _close(_held.pop())


def message(language: str | None = None) -> str:
    """Il messaggio nella lingua dell'app (la scelta salvata, altrimenti quella di Windows).
    Letto dal file di traduzione senza creare la QApplication; preferenze solo lette."""
    try:
        from PySide6.QtCore import QTranslator
        from camera_oscura.ui.language import ENGLISH, TRANSLATIONS, chosen_language
        if language is None:
            from camera_oscura.ui.prefs import preferences
            language = chosen_language(preferences())
        translator = QTranslator()
        if language != ENGLISH and translator.load(str(TRANSLATIONS / f"camera_oscura_{language}.qm")):
            return translator.translate(CONTEXT, ALREADY_OPEN) or ALREADY_OPEN
    except Exception:  # file mancante o rovinato, Qt assente: resta l'inglese
        pass
    return ALREADY_OPEN


def tell_already_open() -> None:
    """Finestra di messaggio del sistema con OK (Qt non c'è ancora), poi la finestra della prima
    istanza in primo piano (solo Windows). Senza schermo (test) il testo va su stderr."""
    text = message()
    if sys.platform not in ("win32", "darwin") or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        print(text, file=sys.stderr)
        return
    if sys.platform == "darwin":
        mac_alert("Camera Oscura", text)
        return
    MB_ICONINFORMATION, MB_SETFOREGROUND = 0x40, 0x10000
    ctypes.windll.user32.MessageBoxW(None, text, "Camera Oscura", MB_ICONINFORMATION | MB_SETFOREGROUND)
    _bring_first_to_front()


def _bring_first_to_front() -> None:
    """Porta davanti la finestra principale della prima istanza: finestra di primo livello di Qt
    ("Qt…QWindowIcon") con il titolo esatto dell'app. Dopo il clic su OK questo processo ha
    ancora il diritto di cambiare la finestra in primo piano. Nessuna finestra trovata (prima
    istanza ancora in avvio): non si fa nulla."""
    try:
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32")
        found = []

        def visit(hwnd, _):
            title, cls = ctypes.create_unicode_buffer(64), ctypes.create_unicode_buffer(64)
            user32.GetWindowTextW(hwnd, title, 64)
            user32.GetClassNameW(hwnd, cls, 64)
            if (title.value == "Camera Oscura" and cls.value.startswith("Qt") and cls.value.endswith("QWindowIcon")
                    and user32.IsWindowVisible(hwnd)):
                found.append(hwnd)
                return False
            return True

        user32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit), 0)
        if found:
            SW_RESTORE = 9
            if user32.IsIconic(found[0]):
                user32.ShowWindow(found[0], SW_RESTORE)
            user32.SetForegroundWindow(found[0])
    except Exception:
        pass  # solo una comodità: il messaggio è già stato mostrato
