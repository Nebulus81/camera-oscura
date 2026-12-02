"""Punto di partenza dell'eseguibile (PyInstaller): lo stesso avvio di
`python -m camera_oscura.ui` (errori nel registro e in una finestra, vedi ui/crash.py)."""

import camera_oscura.ui.__main__  # noqa: F401  (avvia l'app ed esce con il suo codice)
