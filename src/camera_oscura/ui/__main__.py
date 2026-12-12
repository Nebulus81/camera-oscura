import sys

from camera_oscura.ui import single_instance

# Per primo, prima di Qt, del catalogo e di qualunque file: un'altra Camera Oscura di questo
# utente è già aperta → solo il messaggio, poi si esce senza toccare nulla.
if not single_instance.acquire():
    single_instance.tell_already_open()
    raise SystemExit(0)

from camera_oscura.ui.crash import log_native_crashes, report  # noqa: E402

log_native_crashes()  # crash nativi (Qt, PySide) in error.log, anche senza console

try:  # anche gli errori d'importazione (es. un pacchetto mancante) si vedono senza console
    from camera_oscura.ui.app import main

    sys.excepthook = report  # errori durante l'uso: registro + finestra, l'app resta aperta
    code = main()
except Exception:
    report(*sys.exc_info())
    code = 1
raise SystemExit(code)
