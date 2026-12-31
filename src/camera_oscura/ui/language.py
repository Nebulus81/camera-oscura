"""Lingua dell'interfaccia: inglese di base nel codice, italiano dai file di
traduzione di Qt (`resources/translations/camera_oscura_it.qm`, creato da
`scripts/i18n_update.py` con pyside6-lupdate / pyside6-lrelease).

Regole:
- senza una scelta salvata (o con un valore non valido) la lingua segue Windows: italiano se
  Windows è in italiano, altrimenti inglese;
- la scelta delle Impostazioni vale dal prossimo avvio (nessuna traduzione al volo);
- file di traduzione mancante o rovinato: l'app parte in inglese, senza bloccarsi.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QProcess, QSettings, QTranslator
from PySide6.QtWidgets import QApplication

LANGUAGE_KEY = "general/language"
ENGLISH, ITALIAN = "en", "it"
LANGUAGES = (ITALIAN, ENGLISH)
# I nomi delle lingue si scrivono sempre nella loro lingua (mai tradotti)
LANGUAGE_NAMES = {ITALIAN: "Italiano", ENGLISH: "English"}
TRANSLATIONS = Path(__file__).resolve().parent.parent / "resources" / "translations"


def _mac_language() -> str:
    """La prima lingua scelta nelle Impostazioni di Sistema del Mac ("it-IT"), "" se non si legge.
    Un'app avviata dal Finder non ha `LANG`, e senza Qt risponde "C" anche su un Mac in italiano."""
    try:
        out = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleLanguages"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    found = re.search(r"[A-Za-z][\w-]*", out)  # l'elenco: ( "it-IT", "en-GB" )
    return found.group(0) if found else ""


def system_language(locale: QLocale | None = None) -> str:
    """La lingua di Windows ridotta a quelle dell'app: italiano o, per tutte le altre, inglese.
    Conta la lingua dei MENU di Windows (uiLanguages), non il formato regionale di date e numeri
    (language()): Windows in inglese con il formato "Italia" resta in inglese."""
    first = _mac_language() if locale is None and sys.platform == "darwin" else ""
    if not first:
        locale = locale or QLocale.system()
        first = next(iter(locale.uiLanguages()), locale.name())
    return ITALIAN if first.lower().startswith("it") else ENGLISH


def chosen_language(prefs: QSettings, locale: QLocale | None = None) -> str:
    """La lingua da usare all'avvio: quella salvata, se valida; altrimenti quella di Windows."""
    saved = prefs.value(LANGUAGE_KEY)
    return saved if saved in LANGUAGES else system_language(locale)


def install_translation(app: QApplication, language: str, folder: Path = TRANSLATIONS) -> bool:
    """Carica la traduzione dell'app e quella dei testi di Qt (pulsanti standard come Annulla).
    False (e nulla installato) se la lingua è l'inglese o se il file dell'app manca o è
    rovinato: si resta in inglese."""
    app.language = ENGLISH  # la lingua in cui gira l'app (le Impostazioni la confrontano con la scelta)
    if language == ENGLISH:
        return False
    ours = QTranslator(app)
    if not ours.load(str(folder / f"camera_oscura_{language}.qm")) or ours.isEmpty():
        return False
    app.installTranslator(ours)
    app.language = language
    app.translators = [ours]  # tenuti vivi finché vive l'app
    qt = QTranslator(app)
    # shortcut: dentro l'eseguibile la cartella delle traduzioni di Qt va inclusa
    if qt.load(f"qtbase_{language}", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(qt)
        app.translators.append(qt)
    return True


def running_language() -> str:
    """La lingua in cui l'app sta girando: inglese se nessuna traduzione è stata caricata."""
    return getattr(QApplication.instance(), "language", ENGLISH)


def restart_command() -> tuple[str, list[str]]:
    """Il comando con cui l'app è partita (pythonw.exe -m camera_oscura.ui, o
    l'eseguibile), per ripartire uguale."""
    if getattr(sys, "frozen", False):
        return sys.executable, sys.argv[1:]
    return sys.executable, list(sys.orig_argv[1:])


def start_again() -> bool:
    """Avvia una nuova copia dell'app (a finestra già chiusa e catalogo chiuso). Prima lascia il
    blocco dell'istanza unica: la copia nuova parte mentre questa sta ancora uscendo."""
    from camera_oscura.ui import single_instance
    single_instance.release()
    program, arguments = restart_command()
    return QProcess.startDetached(program, arguments)[0]
