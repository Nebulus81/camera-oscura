"""La barra del titolo di Windows nei colori del tema.

Strada leggera, senza disegnare una barra nostra: gli attributi DWM di Windows, per ogni
finestra di primo livello (principale, Impostazioni, Esporta, Importa, About, avvisi):
- modalità scura (DWMWA_USE_IMMERSIVE_DARK_MODE: 20, su Windows 10 prima della 20H1 era 19);
- colore della barra, del testo e del bordo (DWMWA_CAPTION_COLOR 35, TEXT_COLOR 36,
  BORDER_COLOR 34: solo Windows 11).
Dove un attributo non esiste (Windows 10, altri sistemi, finestra senza handle, piattaforma
offscreen dei test) la chiamata fallisce in silenzio: resta la barra di sistema, al più scura.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget

from camera_oscura.ui.event_router import route_events

DARK_MODE, DARK_MODE_OLD = 20, 19
BORDER_COLOR, CAPTION_COLOR, TEXT_COLOR = 34, 35, 36


def colorref(hex_color: str) -> int:
    """"#rrggbb" → COLORREF di Windows (0x00BBGGRR)."""
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return r | (g << 8) | (b << 16)


def _dwm_set(hwnd: int, attribute: int, value: int) -> bool:
    """Un attributo DWM (True = applicato). Sostituibile nei test."""
    import ctypes
    from ctypes import wintypes

    data = ctypes.c_int(value)
    result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
        wintypes.HWND(hwnd), wintypes.DWORD(attribute), ctypes.byref(data), ctypes.sizeof(data))
    return result == 0


def apply_title_bar(widget: QWidget, colors: dict[str, str], dark: bool) -> dict[int, bool]:
    """Applica il tema alla barra del titolo di `widget`; restituisce attributo → applicato.
    Mai un'eccezione: senza Windows, senza handle o senza l'attributo, {} o False."""
    if sys.platform != "win32" or QApplication.platformName() in ("offscreen", "minimal"):
        return {}
    try:
        hwnd = int(widget.winId())
    except (RuntimeError, TypeError, ValueError):
        return {}
    if not hwnd:
        return {}
    done: dict[int, bool] = {}
    for attribute, value in ((DARK_MODE, int(dark)), (CAPTION_COLOR, colorref(colors["top"])),
                             (TEXT_COLOR, colorref(colors["text"])), (BORDER_COLOR, colorref(colors["edge"]))):
        try:
            done[attribute] = _dwm_set(hwnd, attribute, value)
        except (OSError, AttributeError, ValueError):  # dwmapi o la funzione mancanti
            done[attribute] = False
    if not done.get(DARK_MODE):  # versioni vecchie di Windows 10: il numero precedente dell'attributo
        try:
            done[DARK_MODE_OLD] = _dwm_set(hwnd, DARK_MODE_OLD, int(dark))
        except (OSError, AttributeError, ValueError):
            done[DARK_MODE_OLD] = False
    return done


def has_title_bar(widget) -> bool:
    """Finestra vera con la barra del titolo: suggerimenti, menu, tendine e finestre senza
    cornice no (non si chiama DWM per ogni suggerimento)."""
    if not isinstance(widget, QWidget) or not widget.isWindow():
        return False
    kind = widget.windowType()
    return kind in (Qt.Window, Qt.Dialog) and not widget.windowFlags() & Qt.FramelessWindowHint


class TitleBars(QObject):
    """Filtro sull'app: ogni finestra di primo livello che compare prende la barra del tema;
    `set_theme` ridipinge quelle già aperte."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] | None = None
        self.dark = True

    def set_theme(self, colors: dict[str, str], dark: bool) -> None:
        self.colors, self.dark = colors, dark
        for widget in QApplication.topLevelWidgets():
            if has_title_bar(widget) and widget.isVisible():
                apply_title_bar(widget, colors, dark)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Show and self.colors is not None and has_title_bar(obj):
            apply_title_bar(obj, self.colors, self.dark)
        return False


def title_bars() -> TitleBars:
    """Il filtro unico dell'app (creato la prima volta)."""
    app = QApplication.instance()
    if not hasattr(app, "title_bars"):
        app.title_bars = TitleBars(app)
        route_events(app.title_bars, (QEvent.Show,))
    return app.title_bars
