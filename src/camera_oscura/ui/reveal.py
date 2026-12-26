"""Mostra un file nel gestore dei file del sistema."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices


def reveal(path: Path) -> bool:
    """Apre la cartella; per un file, con il file già selezionato (Esplora file, Finder).
    False se non c'è più."""
    if not path.exists():
        return False
    if path.is_file() and sys.platform == "win32":
        # stringa e non elenco: Esplora file vuole le virgolette solo attorno al percorso
        subprocess.Popen(f'explorer /select,"{path}"')
        return True
    if path.is_file() and sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
        return True
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path if path.is_dir() else path.parent)))
