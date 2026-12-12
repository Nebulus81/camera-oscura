"""Lettura delle preferenze (QSettings in formato INI) con UNA regola per i sì/no: lo stesso
valore rovinato dà lo stesso risultato in ogni punto dell'app."""

from __future__ import annotations

from PySide6.QtCore import QSettings


def preferences() -> QSettings:
    """Preferenze dell'app (tema...): file INI in AppData, leggibile a mano."""
    return QSettings(QSettings.IniFormat, QSettings.UserScope, "CameraOscura", "CameraOscura")


def pref_bool(prefs: QSettings, key: str, default: bool) -> bool:
    """Sì solo con True / "true", no solo con False / "false" (come li scrive QSettings);
    qualunque altro valore (mancante, vecchio, rovinato) = quello di partenza."""
    return {True: True, "true": True, False: False, "false": False}.get(prefs.value(key), default)
