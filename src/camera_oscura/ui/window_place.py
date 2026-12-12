"""Uscita dal tutto schermo senza passare dalla finestra piccola
(tasto F).

Su Windows, uscendo dal tutto schermo verso una finestra ingrandita, Qt rimette prima la
finestra alla sua misura "normale" (quella non ingrandita, es. 1440 × 900) e solo dopo la
ingrandisce: per un istante si vede la finestra piccola (misurato: 2544 × 1401 → 700 × 500 →
2560 × 1369). Qt prende quella misura da Windows (GetWindowPlacement) quando entra nel tutto
schermo. Qui, PRIMA di entrare, la misura normale ricordata da Windows diventa quella della
finestra ingrandita; dopo l'uscita si rimette quella vera. Altrove (o se Windows rifiuta)
non fa nulla: si torna al comportamento di Qt.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes


class _Placement(ctypes.Structure):
    _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                ("ptMinPosition", wintypes.POINT), ("ptMaxPosition", wintypes.POINT),
                ("rcNormalPosition", wintypes.RECT)]


def _placement(hwnd: int) -> _Placement | None:
    place = _Placement()
    place.length = ctypes.sizeof(_Placement)
    if not ctypes.windll.user32.GetWindowPlacement(wintypes.HWND(hwnd), ctypes.byref(place)):
        return None
    return place


def _set_normal(hwnd: int, rect: wintypes.RECT) -> bool:
    place = _placement(hwnd)
    if place is None:
        return False
    place.rcNormalPosition = rect
    return bool(ctypes.windll.user32.SetWindowPlacement(wintypes.HWND(hwnd), ctypes.byref(place)))


def normal_as_maximized(widget) -> wintypes.RECT | None:
    """Finestra ingrandita: la sua misura normale per Windows diventa quella ingrandita (in
    coordinate dell'area di lavoro, come vuole SetWindowPlacement). Restituisce la misura vera
    da rimettere con `restore_normal`; None = nulla cambiato."""
    if sys.platform != "win32" or not widget.isMaximized():
        return None
    try:
        hwnd = int(widget.winId())
        place = _placement(hwnd)
        if place is None:
            return None
        frame = wintypes.RECT()
        if not ctypes.windll.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(frame)):
            return None

        class _Monitor(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        info = _Monitor()
        info.cbSize = ctypes.sizeof(_Monitor)
        monitor = ctypes.windll.user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)  # MONITOR_DEFAULTTONEAREST
        if not ctypes.windll.user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        dx, dy = info.rcWork.left - info.rcMonitor.left, info.rcWork.top - info.rcMonitor.top
        big = wintypes.RECT(frame.left - dx, frame.top - dy, frame.right - dx, frame.bottom - dy)
        real = wintypes.RECT(place.rcNormalPosition.left, place.rcNormalPosition.top,
                             place.rcNormalPosition.right, place.rcNormalPosition.bottom)
        return real if _set_normal(hwnd, big) else None
    except (OSError, AttributeError, ValueError):
        return None


def restore_normal(widget, rect: wintypes.RECT | None) -> None:
    """Rimette la misura normale vera (la finestra resta com'è, ingrandita)."""
    if rect is None or sys.platform != "win32":
        return
    try:
        _set_normal(int(widget.winId()), rect)
    except (OSError, AttributeError, ValueError):
        pass


TITLE_ROOM = 40  # barra del titolo e bordi di Windows attorno a una finestra di dialogo (px logici)


def fit_dialog(dialog) -> None:
    """Una finestra di dialogo mai più grande dello schermo su cui si apre (schermi
    stretti come 1366 × 768 al 125%): minimo e misura scendono fino allo spazio libero, il
    contenuto scorre dove serve."""
    from PySide6.QtCore import QMargins
    from PySide6.QtWidgets import QApplication
    screen = (dialog.screen() or QApplication.primaryScreen()).availableGeometry()
    room = screen.size().shrunkBy(QMargins(8, TITLE_ROOM - 8, 8, 8))  # bordi, barra del titolo in alto
    dialog.setMinimumSize(dialog.minimumSize().boundedTo(room))
    dialog.resize(dialog.size().boundedTo(room))

