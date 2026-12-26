"""Le miniature del provino, senza Qt.

All'importazione di un rullino si fa una passata sola, in background nell'interfaccia:
1. `measure_roll` (core/roll_batch.py): fotogramma, basi, analisi del rullino;
2. per ogni fotogramma la conversione con il motore (core/render.py, verso l'anteprima) della
   scansione letta a metà risoluzione, sviluppata con le impostazioni del fotogramma, salvata
   come JPEG sRGB piccolo (core/export/files.write_jpeg) insieme alle sue informazioni
   (avvisi, fotogramma trovato, luci, analisi del rullino) in un JSON accanto.

Le miniature stanno nella cartella della cache accanto al catalogo, mai accanto agli
originali; riaprendo l'app si rileggono da lì senza rimisurare.
"""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from PIL import Image

from camera_oscura.core.export.files import SPACE_SRGB, write_jpeg
from camera_oscura.core.geometry import CROP_WARNINGS, ManualCrop
from camera_oscura.core.render import DEST_PREVIEW, HighlightStats, Settings, convert, develop
from camera_oscura.core.roll_batch import FrameSpec, MeasuredRoll, ReadAhead, RollSpec, measure_roll, measures_to_dict

# Lato lungo della miniatura: il provino la riduce (~300 px), l'anteprima a destra della
# Libreria la mostra grande per controllare il micromosso
THUMB_LONG_SIDE = 1280
THUMB_QUALITY = 85
ROLL_INFO = "roll.json"
MEASURES = "measures.json"  # misure per lo Sviluppo, con la loro versione
# Ritaglio manuale cambiato su un fotogramma senza quello automatico: i colori lo seguono solo
# dopo "Rimisura il rullino"
WARN_CROP_NEEDS_REMEASURE = "crop_needs_remeasure"
STALE = "stale.json"  # miniature da rifare (impostazioni cambiate), sopravvive al riavvio
WRITE_ATTEMPTS = 3
WRITE_RETRY_SECONDS = 0.2


class ImportCancelled(Exception):
    """L'utente ha annullato la passata: le miniature fatte fin lì restano."""


@dataclass(frozen=True)
class FrameInfo:
    found: bool  # fotogramma trovato dal rilevamento
    in_analysis: bool  # usato per i livelli del rullino
    warnings: tuple[str, ...]  # codici del motore (l'interfaccia li traduce)
    recoverable_percent: float | None = None  # luci sopra il bianco, recuperabili in Lightroom
    lost_percent: float | None = None  # luci perse nel file
    error: str = ""  # la miniatura non si è potuta fare (codice o messaggio)
    measured_crop: dict | None = None  # ritaglio manuale usato dalla misura (MeasuredFrame.manual_crop)


def frame_warnings(info: FrameInfo, crop: ManualCrop | None) -> tuple[str, ...]:
    """Gli avvisi da mostrare con il ritaglio manuale attuale (None = automatico). In `info`
    restano tutti: tornando all'automatico riappaiono."""
    warnings = info.warnings if crop is None else tuple(w for w in info.warnings if w not in CROP_WARNINGS)
    # Fotogramma trovato: i colori non seguono mai il ritaglio manuale, niente da rimisurare
    if not info.found and not info.error and info.measured_crop != (crop and crop.to_dict()):
        warnings += (WARN_CROP_NEEDS_REMEASURE,)
    return warnings


@dataclass(frozen=True)
class RollInfo:
    frames: int
    used: int  # fotogrammi usati per i livelli del rullino
    warnings: tuple[str, ...]  # avvisi del rullino e delle basi delle sessioni


class ThumbnailStore:
    """La cartella delle miniature: una sottocartella per rullino."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder)

    def _roll(self, roll_id: int | str) -> Path:
        return self.folder / str(roll_id)

    @staticmethod
    def staging_id(roll_id: int) -> str:
        """La cartella di una rimisura in corso: le miniature vere si sostituiscono solo alla
        fine (Annulla non le tocca)."""
        return f"{roll_id}.new"

    def promote(self, roll_id: int) -> None:
        """Rimisura finita: la cartella nuova prende il posto di quella del rullino."""
        new, current = self._roll(self.staging_id(roll_id)), self._roll(roll_id)
        old = self._roll(f"{roll_id}.old")
        shutil.rmtree(old, ignore_errors=True)
        if current.exists():
            _replace_retrying(current, old)
        try:
            _replace_retrying(new, current)
        except OSError:  # es. cartella bloccata: si rimette quella di prima, mai un rullino senza miniature
            if old.exists() and not current.exists():
                old.replace(current)
            raise
        shutil.rmtree(old, ignore_errors=True)

    def image_path(self, roll_id: int, name: str) -> Path:
        return self._roll(roll_id) / f"{name}.jpg"

    def turn_image(self, roll_id: int, name: str, quarter_turns: int, flip: bool) -> None:
        """Gira (positivo = a destra) o specchia subito la miniatura salvata, in attesa di
        quella rifatta dalla scansione. Miniatura che manca o rovinata: resta com'è."""
        path = self.image_path(roll_id, name)
        temporary = path.with_suffix(".turn")  # non quello di `_write_image`, che lavora in un altro thread
        with suppress(OSError):
            with Image.open(path) as image:
                turned = image.rotate(-90 * quarter_turns, expand=True)
                if flip:
                    turned = turned.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                turned.save(temporary, "JPEG", quality=THUMB_QUALITY, icc_profile=image.info.get("icc_profile"))
            _replace_retrying(temporary, path)

    def frame_info(self, roll_id: int, name: str) -> FrameInfo | None:
        data = _read_json(self._roll(roll_id) / f"{name}.json")
        if data is None:
            return None
        return FrameInfo(**{**data, "warnings": tuple(data["warnings"])})

    def roll_info(self, roll_id: int) -> RollInfo | None:
        data = _read_json(self._roll(roll_id) / ROLL_INFO)
        if data is None:
            return None
        return RollInfo(data["frames"], data["used"], tuple(data["warnings"]))

    def clear(self, roll_id: int | str) -> None:
        shutil.rmtree(self._roll(roll_id), ignore_errors=True)
        if isinstance(roll_id, int):  # rullino tolto: anche una rimisura lasciata a metà
            for extra in (self.staging_id(roll_id), f"{roll_id}.old"):
                shutil.rmtree(self._roll(extra), ignore_errors=True)

    def remove_frames(self, roll_id: int, names) -> None:
        """Fotogrammi tolti dal rullino: via miniatura, informazioni e voce in stale.json.
        `measures.json` e `roll.json` restano: i livelli del rullino non cambiano fino alla rimisura."""
        names = set(names)
        folder = self._roll(roll_id)
        for name in names:
            for suffix in (".jpg", ".json"):
                try:
                    (folder / f"{name}{suffix}").unlink(missing_ok=True)
                except OSError:  # file bloccato un attimo: resta orfano, nessuno lo legge più
                    pass
        stale = self.stale(roll_id)
        if stale & names:
            self.set_stale(roll_id, stale - names)

    def split_roll(self, roll_id: int, new_id: int, names) -> None:
        """Fotogrammi passati a un rullino nuovo: miniature e informazioni si spostano, le
        misure valgono per tutti e due finché non si rimisura (`needs_remeasure`). Il catalogo è già
        cambiato: un file bloccato non ferma nulla, ciò che manca si rifà con la rimisura."""
        names = set(names)
        self.clear(new_id)
        old, new = self._roll(roll_id), self._roll(new_id)
        stale, measures = self.stale(roll_id), self.measures(roll_id)
        with suppress(OSError):
            new.mkdir(parents=True)
            if measures is not None:
                self.write_measures(new_id, measures)
            self.set_stale(new_id, stale & names)
        for name in names:
            for suffix in (".jpg", ".json"):
                with suppress(OSError):
                    _replace_retrying(old / f"{name}{suffix}", new / f"{name}{suffix}")
        with suppress(OSError):
            self.set_stale(roll_id, stale - names)
        with suppress(OSError):
            (old / ROLL_INFO).unlink(missing_ok=True)

    def needs_remeasure(self, roll_id: int) -> bool:
        """Rullino appena diviso: ha le misure di quando era intero e nessun `roll.json`. Un import
        interrotto non è mai così: `roll.json` si scrive prima delle misure."""
        return self.roll_info(roll_id) is None and self.measures(roll_id) is not None

    def _write_json(self, path: Path, data: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")  # mai un file a metà
        temporary.write_text(json.dumps(data), encoding="utf-8")
        _replace_retrying(temporary, path)

    def write_frame(self, roll_id: int, name: str, info: FrameInfo) -> None:
        self._write_json(self._roll(roll_id) / f"{name}.json", asdict(info))

    def write_roll(self, roll_id: int, info: RollInfo) -> None:
        self._write_json(self._roll(roll_id) / ROLL_INFO, asdict(info))

    def measures(self, roll_id: int) -> dict | None:
        """Le misure del rullino salvate all'import (roll_batch.measures_to_dict), o None."""
        return _read_json(self._roll(roll_id) / MEASURES)

    def write_measures(self, roll_id: int, data: dict) -> None:
        self._write_json(self._roll(roll_id) / MEASURES, data)

    def stale(self, roll_id: int) -> set[str]:
        """I fotogrammi la cui miniatura è da rifare (impostazioni cambiate nello Sviluppo):
        salvati su disco, così una chiusura dell'app prima che si rifacciano non li perde
        (dopo molti riavvii alcune miniature restavano vecchie)."""
        data = _read_json(self._roll(roll_id) / STALE)
        names = data.get("frames") if isinstance(data, dict) else None
        return {str(n) for n in names} if isinstance(names, list) else set()

    def set_stale(self, roll_id: int, names) -> None:
        if not names and not (self._roll(roll_id) / STALE).exists():
            return
        self._write_json(self._roll(roll_id) / STALE, {"frames": sorted(names)})


def _replace_retrying(source: Path, target: Path) -> None:
    """`source.replace(target)` (file o cartella). Su Windows un antivirus o l'indicizzazione
    possono tenere aperto per un attimo un file appena scritto (PermissionError): si riprova un
    paio di volte prima di arrendersi. Vale anche per le cartelle della rimisura (`promote`):
    senza, una rimisura poteva fallire e lasciare il rullino senza misure nuove (trovato dalla
    suite completa)."""
    for attempt in range(WRITE_ATTEMPTS):
        try:
            source.replace(target)
            return
        except PermissionError:
            if attempt == WRITE_ATTEMPTS - 1:
                raise
            time.sleep(WRITE_RETRY_SECONDS)


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def build_thumbnails(spec: RollSpec, settings: Mapping[str, Settings], store: ThumbnailStore,
                     roll_id: int, progress: Callable[[int, int, str], None] | None = None,
                     cancelled: Callable[[], bool] = lambda: False, staging: bool = False) -> RollInfo:
    """Misura il rullino e fa le miniature (vedi la spiegazione in cima al file).

    `settings`: nome del fotogramma -> impostazioni (dal catalogo). `progress(fatti, totale,
    nome)` dopo ogni passo (misura e miniatura di ogni fotogramma: 2 passi a fotogramma).
    `cancelled()` si controlla dopo ogni passo: se è vero, ImportCancelled.
    Un fotogramma che non si converte non ferma il rullino: l'errore va nella sua FrameInfo.
    `staging` (rimisura): tutto in una cartella a parte che sostituisce quella del rullino solo
    alla fine; se si annulla o fallisce, le miniature e le misure di prima restano.
    Dove la miniatura non si può rifare (scansione spostata, illeggibile) resta quella di prima."""
    if not staging:
        # qui la cartella del rullino si svuota: le miniature delle scansioni mancanti si tengono da parte
        kept = {}
        for frame in spec.frames:
            if not frame.path.is_file():
                with suppress(OSError):
                    kept[frame.name] = store.image_path(roll_id, frame.name).read_bytes()
        return _build(spec, settings, store, roll_id, progress, cancelled, kept.get)
    target = store.staging_id(roll_id)
    try:
        info = _build(spec, settings, store, target, progress, cancelled,
                      lambda name: store.image_path(roll_id, name).read_bytes())
    except BaseException:
        store.clear(target)
        raise
    store.promote(roll_id)
    return info


def _build(spec: RollSpec, settings: Mapping[str, Settings], store: ThumbnailStore,
           target: int | str, progress, cancelled, old_image: Callable[[str], bytes | None]) -> RollInfo:
    """La passata vera; tutto va nella cartella `target` (il rullino o la sua rimisura).
    `old_image`: la miniatura che c'era prima."""
    total = 2 * len(spec.frames)
    done = 0

    def step(name: str) -> None:
        nonlocal done
        done += 1
        if progress is not None:
            progress(done, total, name)
        if cancelled():
            raise ImportCancelled

    store.clear(target)
    crops = {name: s.geometry.manual_crop for name, s in settings.items() if s.geometry.manual_crop is not None}
    measured = measure_roll(spec, progress=lambda text: step(text.split(":")[0]), manual_crops=crops)
    roll = measured.roll
    session_warnings = [w for warnings in (*measured.base_warnings.values(), *measured.flat_warnings.values())
                        for w in warnings]
    info = RollInfo(len(spec.frames), len(roll.used), tuple(dict.fromkeys(roll.warnings + tuple(session_warnings))))
    store.write_roll(target, info)
    store.write_measures(target, measures_to_dict(measured))  # per lo Sviluppo

    # La scansione successiva si legge mentre si fa la miniatura dell'attuale
    readable = [f for f in spec.frames if not measured.frames[f.name].error and f.session in measured.session_bases]
    order = {f.name: k for k, f in enumerate(readable)}
    with ReadAhead([f.path for f in readable], half_size=True) as scans:
        for frame in spec.frames:
            k = order.get(frame.name)
            read = None if k is None else (lambda k=k: scans.result(k))
            if make_thumbnail(measured, frame, settings[frame.name], store, target, read=read).error:
                with suppress(OSError):
                    image = old_image(frame.name)
                    if image is not None:
                        store.image_path(target, frame.name).write_bytes(image)
            step(frame.name)
    return info


def make_thumbnail(measured: MeasuredRoll, frame: FrameSpec, settings: Settings, store: ThumbnailStore,
                   roll_id: int, read=None) -> FrameInfo:
    """La miniatura e le informazioni di un fotogramma (all'import, e in Sviluppo dopo una
    rotazione). Un fotogramma che non si converte non ferma il rullino: l'errore va nella sua
    FrameInfo, che si scrive sempre. `read`: la lettura già avviata (ReadAhead), vedi `scan_for`."""
    m = measured.frames[frame.name]
    roll = measured.roll
    warnings = list(m.warnings) + measured.flat_warnings.get(frame.session, [])
    if frame.name in roll.excluded:
        warnings.append(f"roll_excluded:{roll.excluded[frame.name]}")
    found = m.detection is not None and m.detection.found
    common = dict(found=found, in_analysis=frame.name in roll.used, warnings=tuple(warnings),
                  measured_crop=m.manual_crop and m.manual_crop.to_dict())
    if m.error:  # scansione mancante o illeggibile: nessuna miniatura, il rullino va avanti
        frame_info = FrameInfo(**common, error=m.error)
    else:
        try:
            converted = convert(measured.scan_for(frame, half_size=True, read=read), settings, DEST_PREVIEW)
            rendered = develop(converted.pixels, settings, DEST_PREVIEW, converted.baseline_exposure)
            _write_image(store, roll_id, frame.name, rendered.pixels)
            lights = converted.highlights
            frame_info = FrameInfo(**common, recoverable_percent=lights.recoverable_percent,
                                   lost_percent=lights.lost_percent)
        except Exception as error:  # un file rotto non ferma il rullino (come il comando del rullino)
            frame_info = FrameInfo(**common, error=getattr(error, "code", None) or f"{type(error).__name__}: {error}")
    store.write_frame(roll_id, frame.name, frame_info)
    return frame_info


def thumbnail_from_rendered(pixels, highlights: HighlightStats | None, store: ThumbnailStore,
                            roll_id: int, name: str) -> None:
    """La miniatura dal positivo GIÀ sviluppato dell'anteprima dello Sviluppo: costa
    solo la riduzione e il JPEG, niente RAW né conversione. Le informazioni del fotogramma
    restano; le luci si aggiornano (la conversione può essere cambiata, es. profilo pellicola).
    L'anteprima viene da una scansione ridotta a 2560 px, l'import dalla scansione a metà
    risoluzione: stessa resa, pixel non identici al byte."""
    _write_image(store, roll_id, name, pixels)
    info = store.frame_info(roll_id, name)
    if info is not None and highlights is not None:
        store.write_frame(roll_id, name, replace(info, recoverable_percent=highlights.recoverable_percent,
                                                 lost_percent=highlights.lost_percent, error=""))


def _write_image(store: ThumbnailStore, roll_id, name: str, pixels) -> None:
    path = store.image_path(roll_id, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp.jpg")  # il provino non legge mai un JPEG a metà
    write_jpeg(temporary, pixels, THUMB_QUALITY, SPACE_SRGB, THUMB_LONG_SIDE)
    _replace_retrying(temporary, path)  # come i JSON, un file tenuto aperto un attimo non basta a fallire
