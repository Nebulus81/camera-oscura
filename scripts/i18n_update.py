"""Aggiorna i file di traduzione dell'interfaccia.

    .venv\\Scripts\\python.exe scripts\\i18n_update.py          tutto: elenco, .ts, .qm
    .venv\\Scripts\\python.exe scripts\\i18n_update.py --check  solo controllo (per i test)

1. Scrive `src/camera_oscura/ui/core_texts.py`: i testi che arrivano dal motore (nomi e
   spiegazioni dei cursori e delle spunte, titoli dei pannelli), che pyside6-lupdate non può
   trovare da solo perché nel codice dell'interfaccia sono variabili. Contesto "core".
2. pyside6-lupdate: aggiorna `resources/translations/camera_oscura_it.ts` con le scritte nuove
   (le traduzioni già fatte restano; quelle tolte dal codice spariscono).
3. pyside6-lrelease: crea `camera_oscura_it.qm`, il file che l'app carica.

Le traduzioni si scrivono nel .ts (a mano o con pyside6-linguist), poi si rilancia lo script.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "src" / "camera_oscura" / "ui"
CORE_TEXTS = UI / "core_texts.py"
TRANSLATIONS = ROOT / "src" / "camera_oscura" / "resources" / "translations"
TS = TRANSLATIONS / "camera_oscura_it.ts"
QM = TRANSLATIONS / "camera_oscura_it.qm"
TOOLS = Path(sys.executable).parent

# I gruppi di regolazioni della Libreria ("Edited": `library.page.changed_groups`) che non
# sono titoli di pannelli del registro
EXTRA_CORE = ("Conversion", "Geometry")


def core_texts() -> list[str]:
    """Tutti i testi in inglese del motore mostrati dall'interfaccia, senza doppioni, in ordine."""
    from camera_oscura.core import adjustments, controls

    texts: list[str] = list(adjustments.PANEL_LABELS.values()) + list(EXTRA_CORE)
    for module in adjustments.REGISTRY.modules():
        texts.append(module.label)
        for parameter in module.parameters:
            texts += [parameter.label, parameter.help]
    for toggle in (*controls.CONVERSION_TOGGLES, *controls.GEOMETRY_TOGGLES, controls.FLIP):
        texts += [toggle.label, toggle.help]
    for slider in controls.GEOMETRY_SLIDERS:
        texts += [slider.parameter.label, slider.parameter.help]
    return list(dict.fromkeys(t for t in texts if t))


def core_texts_source() -> str:
    lines = [
        '"""File GENERATO da scripts/i18n_update.py: non modificarlo a mano.',
        "",
        "I testi del motore mostrati dall'interfaccia, marcati per pyside6-lupdate (contesto",
        '"core"; l\'interfaccia li traduce con QCoreApplication.translate("core", testo))."""',
        "",
        "from PySide6.QtCore import QT_TRANSLATE_NOOP",
        "",
        "TEXTS = (",
    ]
    lines += [f'    QT_TRANSLATE_NOOP("core", {text!r}),' for text in core_texts()]
    lines += [")", ""]
    return "\n".join(lines)


def sources() -> list[str]:
    return sorted(str(p.relative_to(ROOT)) for p in UI.rglob("*.py"))


def main(argv: list[str]) -> int:
    if "--check" in argv:
        current = CORE_TEXTS.read_text(encoding="utf-8") if CORE_TEXTS.exists() else ""
        if current != core_texts_source():
            print("core_texts.py non aggiornato: lancia scripts/i18n_update.py")
            return 1
        return 0
    CORE_TEXTS.write_text(core_texts_source(), encoding="utf-8", newline="\n")
    subprocess.run([str(TOOLS / "pyside6-lupdate"), *sources(), "-no-obsolete", "-locations", "none",
                    "-target-language", "it_IT", "-ts", str(TS)], cwd=ROOT, check=True)
    subprocess.run([str(TOOLS / "pyside6-lrelease"), str(TS), "-qm", str(QM)], cwd=ROOT, check=True)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    raise SystemExit(main(sys.argv[1:]))
