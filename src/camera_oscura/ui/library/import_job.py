"""La misura del rullino e le miniature in background: la finestra resta usabile.

Il lavoro vero è in catalog/thumbnails.build_thumbnails (senza Qt). Il thread non tocca il
catalogo SQLite (una connessione vale per un thread solo): riceve il rullino e le
impostazioni già letti e scrive solo nella cartella delle miniature.
"""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QThread, Signal

from camera_oscura.catalog.thumbnails import ImportCancelled, ThumbnailStore, build_thumbnails
from camera_oscura.core.render import Settings
from camera_oscura.core.roll_batch import RollSpec


class ImportJob(QThread):
    progressed = Signal(int, int, str)  # fatti, totale, nome del fotogramma
    succeeded = Signal(object)  # RollInfo
    cancelled = Signal()
    failed = Signal(str)  # codice d'errore o messaggio

    def __init__(self, spec: RollSpec, settings: Mapping[str, Settings], store: ThumbnailStore,
                 roll_id: int, parent=None, remeasure: bool = False) -> None:
        super().__init__(parent)
        self.spec, self.settings, self.store, self.roll_id = spec, dict(settings), store, roll_id
        # Rimisura (dallo Sviluppo): tutto in una cartella a parte, le miniature di prima restano
        # finché non è finita (Annulla non le tocca)
        self.remeasure = remeasure
        self.resuming = remeasure
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True  # si ferma alla fine del passo in corso (un fotogramma)

    def run(self) -> None:
        try:
            info = build_thumbnails(self.spec, self.settings, self.store, self.roll_id,
                                    progress=self.progressed.emit, cancelled=lambda: self._cancel,
                                    staging=self.remeasure)
        except ImportCancelled:
            self.cancelled.emit()
        except Exception as error:  # nel thread: un errore non deve chiudere l'app
            self.failed.emit(getattr(error, "code", None) or f"{type(error).__name__}: {error}")
        else:
            self.succeeded.emit(info)
