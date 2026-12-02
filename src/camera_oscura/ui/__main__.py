import sys

from camera_oscura.ui.crash import log_native_crashes, report

log_native_crashes()  # crash nativi (Qt, PySide) in error.log, anche senza console

try:  # anche gli errori d'importazione (es. un pacchetto mancante) si vedono senza console
    from camera_oscura.ui.app import main

    sys.excepthook = report  # errori durante l'uso: registro + finestra, l'app resta aperta
    code = main()
except Exception:
    report(*sys.exc_info())
    code = 1
raise SystemExit(code)
