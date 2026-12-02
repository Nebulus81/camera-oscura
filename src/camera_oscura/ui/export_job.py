"""L'export in background: la finestra resta viva e mostra l'avanzamento.

Il lavoro vero è in core/export/frame_export.export_frame (senza Qt), lo stesso del comando
del rullino. Come l'import, il thread non tocca il catalogo SQLite: riceve rullino, misure,
impostazioni e nomi già decisi e scrive solo nella cartella scelta.

Avanzamento per passi (conversione, scrittura DNG / TIFF / JPEG di ogni fotogramma). Un errore
su un fotogramma va nel riepilogo e non ferma gli altri; il disco pieno sì.

Annulla: mentre l'utente sceglie, il lavoro si
mette in pausa al primo passo libero (`pause`), così niente si scrive a sua insaputa; poi
- CANCEL_NOW: si ferma prima del passo successivo e cancella i file CREATI da questa
  esportazione (mai quelli che c'erano già: un file sostituito resta la versione nuova e
  finisce nell'elenco dei sostituiti);
- CANCEL_AFTER_FRAME: finisce il fotogramma in corso e si ferma, i file fatti restano;
- `resume` senza scelta: continua.
"""

from __future__ import annotations

import errno
import threading
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from camera_oscura.core.export.frame_export import ExportOptions, export_frame, frame_steps, target_paths
from camera_oscura.core.render import Settings
from camera_oscura.core.roll_batch import FrameSpec, RollSpec, measured_from_dict

STATUS_DONE = "done"
STATUS_SKIPPED = "skipped"        # file già presente, l'utente ha scelto di saltarlo
STATUS_NOT_EXPORTED = "not_exported"  # annullato o fermato dal disco pieno prima di arrivarci
STATUS_DELETED = "deleted"        # esportato e poi cancellato da "Stop and delete"
ERR_DISK_FULL = "disk_full"

CANCEL_NOW = "now"
CANCEL_AFTER_FRAME = "after_frame"


class _Stopped(Exception):
    """Annulla con CANCEL_NOW: interrompe export_frame tra un passo e l'altro."""


@dataclass(frozen=True)
class ExportItem:
    frame: FrameSpec
    settings: Settings
    stem: str | None  # None = da saltare (file già presente)


@dataclass(frozen=True)
class ExportOutcome:
    name: str
    status: str  # STATUS_* o un codice d'errore
    paths: tuple[Path, ...] = ()
    detail: str = ""


@dataclass
class ExportResult:
    outcomes: list[ExportOutcome]
    cancelled: str | None = None  # CANCEL_NOW, CANCEL_AFTER_FRAME o None
    deleted: list[Path] = field(default_factory=list)   # creati e poi cancellati (CANCEL_NOW)
    replaced: list[Path] = field(default_factory=list)  # c'erano già e ora sono la versione nuova


def _error_code(error: Exception) -> str:
    if isinstance(error, OSError) and error.errno == errno.ENOSPC:
        return ERR_DISK_FULL
    if isinstance(error, PermissionError):
        return "folder_not_writable"
    return getattr(error, "code", None) or type(error).__name__


class ExportJob(QThread):
    # passi fatti, passi totali, fotogramma in corso (1..), fotogrammi, nome, passo
    progressed = Signal(int, int, int, int, str, str)
    done = Signal(object)  # ExportResult

    def __init__(self, spec: RollSpec, measures: dict | None, items: list[ExportItem], options: ExportOptions,
                 folder: Path, write_metadata: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.spec, self.measures, self.items = spec, measures, items
        self.options, self.folder, self.write_metadata = options, Path(folder), write_metadata
        self.steps = frame_steps(options)
        self.total_steps = len(items) * len(self.steps)
        self._mode: str | None = None
        self._running = threading.Event()
        self._running.set()
        self.result: ExportResult | None = None  # letto da chi aspetta il thread (wait), non dal segnale

    # ------------------------------------------------------------------ comandi (thread principale)
    def pause(self) -> None:
        """Ferma il lavoro al prossimo passo (mentre l'utente decide cosa fare con Annulla)."""
        self._running.clear()

    def resume(self) -> None:
        self._running.set()

    def cancel(self, mode: str = CANCEL_AFTER_FRAME) -> None:
        self._mode = mode
        self._running.set()

    @property
    def cancelling(self) -> bool:
        return self._mode is not None

    @property
    def mode(self) -> str | None:
        return self._mode

    # ------------------------------------------------------------------ lavoro (thread)
    def _checkpoint(self) -> None:
        self._running.wait()
        if self._mode == CANCEL_NOW:
            raise _Stopped

    def run(self) -> None:
        result = ExportResult([])
        try:
            measured = measured_from_dict(self.spec, self.measures)
        except Exception as error:  # misure vecchie o rovinate: nessun fotogramma si esporta
            code = _error_code(error)
            result.outcomes = [ExportOutcome(i.frame.name, code, detail=str(error)) for i in self.items]
            self.result = result
            self.done.emit(result)
            return
        created: list[Path] = []
        count = len(self.items)
        done_steps = 0
        stop = None  # motivo per cui i fotogrammi rimasti non si esportano
        for index, item in enumerate(self.items):
            name = item.frame.name
            if self._mode is not None or stop:
                result.outcomes.append(ExportOutcome(name, STATUS_NOT_EXPORTED))
                continue
            if item.stem is None or measured.frames[name].error:
                status = STATUS_SKIPPED if item.stem is None else measured.frames[name].error
                result.outcomes.append(ExportOutcome(name, status))
                done_steps += len(self.steps)
                self.progressed.emit(done_steps, self.total_steps, index + 1, count, name, "")
                continue
            targets = target_paths(self.folder, item.stem, self.options)
            existed = {p for p in targets if p.exists()}
            position = done_steps

            def step(step_name: str, base=position, number=index + 1, frame=name) -> None:
                self.progressed.emit(base + self.steps.index(step_name), self.total_steps, number, count, frame,
                                     step_name)
                self._checkpoint()

            # i dati del fotogramma sopra quelli del rullino
            metadata = self.spec.metadata_for(item.frame) if self.write_metadata else None
            try:
                exported = export_frame(measured.scan_for(item.frame), item.settings, self.options, self.folder,
                                        item.stem, metadata, step=step)
            except _Stopped:
                created += [p for p in targets if p.exists() and p not in existed]  # passi già finiti
                result.outcomes.append(ExportOutcome(name, STATUS_NOT_EXPORTED))
                continue
            except Exception as error:  # nel thread: un file rotto non ferma il rullino
                code = _error_code(error)
                result.outcomes.append(ExportOutcome(name, code, detail=str(error)))
                if code == ERR_DISK_FULL:
                    stop = code
                created += [p for p in targets if p.exists() and p not in existed]
                done_steps = position + len(self.steps)
                continue
            created += [p for p in exported.paths if p not in existed]
            result.replaced += [p for p in exported.paths if p in existed]
            result.outcomes.append(ExportOutcome(name, STATUS_DONE, exported.paths))
            done_steps = position + len(self.steps)
            self.progressed.emit(done_steps, self.total_steps, index + 1, count, name, "")
            try:
                self._checkpoint()  # dopo l'ultimo file: Annulla con un solo fotogramma arriva in tempo
            except _Stopped:
                pass
        result.cancelled = self._mode
        if self._mode == CANCEL_NOW:
            for path in created:
                path.unlink(missing_ok=True)
                result.deleted.append(path)
            deleted = set(result.deleted)
            result.outcomes = [ExportOutcome(o.name, STATUS_DELETED, detail=o.detail)
                               if o.status == STATUS_DONE and set(o.paths) & deleted else o
                               for o in result.outcomes]
        self.result = result
        self.done.emit(result)
