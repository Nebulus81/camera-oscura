"""Ritrovare le scansioni spostate o rinominate di cartella, senza Qt.

Il catalogo dice quali file del rullino non sono più al loro posto (`Catalog.roll_files`); qui si
cercano per nome in una cartella e nelle sue sottocartelle, e il peso salvato all'import dice se
sono proprio loro: le fotocamere riusano gli stessi nomi. I file si guardano soltanto.
"""

from __future__ import annotations

import os
from collections import deque
from dataclasses import dataclass
from pathlib import Path

FRAME, FLAT, BASE_FILE = "frame", "flat", "base_file"  # cosa è il file nel rullino
# shortcut: cartelle guardate al massimo (la ricerca ferma la finestra, col cursore di attesa);
# se non basta, `Search.complete` è falso e l'utente sceglie una cartella più vicina
MAX_FOLDERS = 3000


@dataclass(frozen=True)
class RollFile:
    session: str
    role: str  # FRAME, FLAT o BASE_FILE
    path: Path
    size: int | None  # byte all'import; None = rullino importato prima della 0.2.0-beta.3
    exists: bool


@dataclass(frozen=True)
class Search:
    found: dict[RollFile, Path]  # stesso nome e stesso peso, o peso mai salvato
    doubtful: dict[RollFile, Path]  # stesso nome ma peso diverso: forse un'altra foto
    missing: tuple[RollFile, ...]
    complete: bool  # falso = cartella troppo grande, guardata solo in parte

    @property
    def unchecked(self) -> bool:
        """Tra i trovati c'è chi si riconosce solo dal nome."""
        return any(file.size is None for file in self.found)


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def search(folder: str | Path, files: list[RollFile]) -> Search:
    """Cerca i file mancanti di `files` (tutti quelli del rullino) in `folder`, prima le cartelle
    più vicine. Un file trovato vale per una voce sola, mai per una che il rullino usa già."""
    lost = [f for f in files if not f.exists]
    taken = {_key(f.path) for f in files if f.exists}
    hits: dict[str, list[tuple[Path, int]]] = {f.path.name.lower(): [] for f in lost}
    folders, seen = deque([Path(folder)]), 0
    while folders and seen < MAX_FOLDERS:
        current = folders.popleft()
        seen += 1
        try:
            with os.scandir(current) as entries:
                for entry in sorted(entries, key=lambda e: e.name.lower()):
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(Path(entry.path))
                    elif entry.name.lower() in hits and entry.is_file():
                        hits[entry.name.lower()].append((Path(entry.path), entry.stat().st_size))
        except OSError:  # cartella senza permesso o tolta nel frattempo: si guardano le altre
            continue

    found, doubtful, missing = {}, {}, []
    for file in lost:
        choices = [(path, size) for path, size in hits[file.path.name.lower()] if _key(path) not in taken]
        if not choices:
            missing.append(file)
            continue
        # il peso giusto, poi la cartella con lo stesso nome di prima, poi la più vicina
        path, size = min(choices, key=lambda c: (file.size not in (None, c[1]),
                                                 c[0].parent.name.lower() != file.path.parent.name.lower()))
        taken.add(_key(path))
        (found if file.size in (None, size) else doubtful)[file] = path
    return Search(found, doubtful, tuple(missing), not folders)
