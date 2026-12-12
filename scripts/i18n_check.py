"""Cerca le scritte rimaste in inglese nell'interfaccia in italiano (da rilanciare
dopo ogni modifica dell'interfaccia, insieme a scripts/i18n_update.py).

    .venv\\Scripts\\python.exe scripts\\i18n_check.py CARTELLA_DEL_CATALOGO

La cartella deve contenere CameraOscura.ini e catalog.sqlite (per esempio la copia
di un catalogo di prova): si lavora su una copia temporanea, l'originale non si tocca.
Apre in italiano la finestra principale (Libreria e Sviluppo, menu), le sette pagine delle
Impostazioni, Esporta, Importa, Rinomina e Informazioni, e legge ogni scritta visibile (testi,
suggerimenti, nomi accessibili, testi d'esempio, voci di menu e di elenco).

Segnala:
- INGLESE: una scritta uguale a un testo inglese del file di traduzione che in italiano è
  diverso (cioè non tradotta: creata senza tr() o prima della traduzione);
- DA CONTROLLARE: scritte con parole inglesi comuni che non stanno nel file di traduzione
  (probabilmente fuori da tr()). I nomi propri (pellicole, fotocamere, file) possono comparire
  qui: vanno guardate una per una.
Esce con 1 se c'è almeno una scritta INGLESE.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QSettings, QTimer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton, QApplication, QComboBox, QLabel, QLineEdit, QListWidget, QMenu, QWidget,
)

from camera_oscura.ui.app import create_app  # noqa: E402
from camera_oscura.ui.language import ITALIAN, TRANSLATIONS, install_translation  # noqa: E402

ENGLISH_WORDS = {
    "the", "and", "of", "to", "is", "are", "with", "frame", "frames", "roll", "rolls", "scan",
    "scans", "file", "files", "folder", "choose", "show", "hide", "open", "remove", "import",
    "export", "settings", "picked", "rejected", "preview", "before", "after", "negative",
    "positive", "warning", "warnings", "none", "yes", "no", "not", "found", "missing", "panel",
    "panels", "help", "about", "view", "edit", "window", "quit", "cancel", "reset", "size",
    "quality", "border", "name", "date", "place", "session", "sessions", "this", "your", "here",
}


def translation_table() -> dict[str, str]:
    """Testo inglese → testo italiano, dal file di traduzione."""
    table = {}
    for message in ET.parse(TRANSLATIONS / "camera_oscura_it.ts").getroot().iter("message"):
        table[message.findtext("source")] = message.findtext("translation") or ""
    return table


def texts_of(root: QWidget) -> list[tuple[str, str]]:
    """(dove, scritta) per ogni scritta visibile sotto `root`, compreso `root`."""
    out = []
    for w in [root, *root.findChildren(QWidget)]:
        where = f"{type(w).__name__} {w.objectName()}".strip()
        values = [w.windowTitle() if w.isWindow() else "", w.toolTip(), w.accessibleName(),
                  w.accessibleDescription()]
        if isinstance(w, (QLabel, QAbstractButton)):
            values.append(w.text())
        if isinstance(w, QLineEdit):
            values += [w.placeholderText()]
        if isinstance(w, QComboBox):
            values += [w.itemText(i) for i in range(w.count())]
        if isinstance(w, QListWidget):
            for i in range(w.count()):
                values += [w.item(i).text(), w.item(i).toolTip()]
        if isinstance(w, QMenu):
            values.append(w.title())
            for action in w.actions():
                values += [action.text(), action.toolTip()]
        out += [(where, v) for v in values if v and v.strip()]
    return out


def _pattern(template: str) -> re.Pattern:
    """Un testo con segnaposto ({0}, {name}...) come espressione: i segnaposto = qualunque cosa."""
    parts = re.split(r"\{[^}]*\}", template.replace("&", ""))
    return re.compile("(?is)" + "(.*)".join(re.escape(p) for p in parts))


def _matches(text: str, templates: dict[str, re.Pattern]) -> bool:
    return any(p.fullmatch(text) for p in templates.values())


def check(found: list[tuple[str, str, str]], table: dict[str, str]) -> tuple[list, list]:
    """Divide le scritte lette in "inglese" (testi del file non tradotti, anche con i
    segnaposto riempiti o in maiuscolo) e "da controllare" (parole inglesi fuori dal file)."""
    # traduzione vuota = testo nuovo non ancora tradotto: nell'app resta in inglese
    untranslated = {s: _pattern(s) for s, t in table.items() if t != s and re.search(r"[A-Za-z]", s)}
    italian = {t: _pattern(t) for t in table.values() if t}
    english, suspect = [], []
    for screen, where, text in found:
        plain = text.replace("&", "")
        if _matches(plain, italian):  # già italiano (anche "Data" = Date, che in inglese è Dati)
            continue
        if _matches(plain, untranslated):
            english.append((screen, where, text))
            continue
        plain = re.sub(r"<[^>]+>", " ", plain)
        words = {w.lower() for w in re.findall(r"[A-Za-z]+", plain)}
        if words & ENGLISH_WORDS:
            suspect.append((screen, where, text))
    return english, suspect


def main(argv: list[str]) -> int:
    if not argv:
        print("Uso: i18n_check.py CARTELLA_DEL_CATALOGO")
        return 2
    source = Path(argv[0])
    work = Path(tempfile.mkdtemp(prefix="co_i18n_"))
    shutil.copytree(source, work, dirs_exist_ok=True)
    app = create_app(sys.argv[:1])
    if not install_translation(app, ITALIAN):
        print("Traduzione italiana non caricata: manca o è rovinato camera_oscura_it.qm")
        return 1
    from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow

    settings = QSettings(str(work / "CameraOscura.ini"), QSettings.IniFormat)
    window = MainWindow(settings)
    window.resize(1600, 1000)
    window.show()
    found: list[tuple[str, str, str]] = []

    def grab(screen: str, root: QWidget) -> None:
        found.extend((screen, where, text) for where, text in texts_of(root))

    def modal(screen: str, action) -> None:
        """Lancia un'azione che apre una finestra modale: la legge e la chiude."""
        def read_and_close() -> None:
            dialog = QApplication.activeModalWidget()
            if dialog is None:
                QTimer.singleShot(100, read_and_close)
                return
            grab(screen, dialog)
            dialog.close()
        QTimer.singleShot(300, read_and_close)
        action()
        app.processEvents()

    for _ in range(20):
        app.processEvents()
    window.switch_module(LIBRARY)
    app.processEvents()
    grab("Libreria", window)
    window.switch_module(DEVELOP)
    for _ in range(20):
        app.processEvents()
    grab("Sviluppo", window)
    for menu in window.menuBar().findChildren(QMenu):
        grab("Menu", menu)
    from camera_oscura.ui.dialogs.settings import PAGES
    for page in PAGES:
        modal(f"Impostazioni › {page}", lambda p=page: window.open_settings(p))
    modal("Esporta", window.export)
    modal("Importa", window.import_roll)
    modal("Informazioni", window.show_about)
    from camera_oscura.ui.widgets.name_field import ask_roll_name
    modal("Rinomina", lambda: ask_roll_name(window, "Gold 200"))
    window.close()

    english, suspect = check(found, translation_table())
    seen = set()
    for label, rows in (("INGLESE", english), ("DA CONTROLLARE", suspect)):
        for screen, where, text in rows:
            if (label, text) not in seen:
                seen.add((label, text))
                print(f"{label:15} {screen:28} {where:34} {text[:100]!r}")
    print(f"Scritte lette: {len(found)}; inglese: {len({t for _, _, t in english})}; "
          f"da controllare: {len({t for _, _, t in suspect})}")
    shutil.rmtree(work, ignore_errors=True)
    return 1 if english else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
