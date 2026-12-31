"""Un rullino intero nel motore: quali file, e le misure comuni.

Serve al comando che converte una cartella (camera_oscura.cli) e più avanti all'interfaccia.
Due parti:

1. **Il file di dati del rullino** (JSON versionato), con i percorsi relativi alla sua
   cartella. Esempio:

       {
         "schema_version": 1,
         "film_profile": "kodak-gold-200",
         "sessions": {
           "scansioni_35mm": {"folder": "scansioni_35mm", "flat": "flat.CR3"},
           "scansioni_50mm": {"folder": "scansioni_50mm", "flat": "flat.CR3",
                               "base_file": "base.CR3"}
         },
         "frames": [
           {"session": "scansioni_35mm", "file": "frame01.CR3"},
           {"session": "scansioni_35mm", "file": "frame02.CR3", "rotation": 3, "label": "..."}
         ],
         "metadata": {"camera": "...", "film": "Kodak Gold 200", "iso": 200, "date": "2026-10-12"}
       }

   - sessions: ogni sessione di scansione ha il suo campo piatto ("flat", facoltativo) e,
     se c'è, lo scatto di pellicola vuota da cui prendere la base ("base_file").
   - frames: un elemento per fotogramma del rullino, con la scansione SCELTA (se lo stesso
     negativo è stato scansionato due volte, qui c'è una sola copia: l'analisi del rullino
     conta ogni negativo una volta). "rotation" = quarti di giro in senso orario (il verso
     del contenuto resta manuale), "label" = un'etichetta libera (es. il numero sul bordo).
   - metadata (facoltativo): fotocamera, obiettivo, pellicola, ISO, data, luogo,
     uguali per tutto il rullino, scritti nei file (core/export/metadata.py).
   - exposures (facoltativo): pose del rullino, 24 o 36 (solo informazione).
   - **Versione 2**: ogni fotogramma può avere il suo blocco "metadata" (data,
     luogo, coordinate, tempo di posa, diaframma: `FRAME_FIELDS`), che vale sopra quello del
     rullino (`RollSpec.metadata_for`); il rullino ha anche tempo e diaframma. Un file della
     versione 1 si legge uguale (i campi nuovi sono facoltativi); il catalogo, prima di
     riscriverlo per la prima volta come versione 2, ne tiene una copia (catalog/catalog.py).

2. **La passata di misura** (`measure_roll`), la catena su cui
   sono stati tarati geometria e livelli, a metà risoluzione:
   - il fotogramma si cerca sulla scansione NON corretta dal campo piatto, con la misura
     "larga" della base;
   - la base precisa di ogni fotogramma sulla scansione corretta (`uniform_light`);
   - la base della sessione: dallo scatto di base, se c'è (`find_base_in_file`), altrimenti
     la mediana delle basi dei suoi fotogrammi (`session_base`);
   - l'analisi del rullino sui ritagli divisi per la base della sessione; una sessione
     con la base sbagliata resta fuori e usa i livelli di ogni foto (`own_levels`).
   Poi `MeasuredRoll.scan_for(fotogramma)` legge il RAW a piena risoluzione e restituisce la
   `Scan` pronta per `core/render.py`, con il fotogramma già trovato (coordinate relative).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from camera_oscura.core.errors import CodedError
from camera_oscura.core.export.metadata import (
    MetadataError, RollMetadata, frame_metadata_from_dict, metadata_from_dict, with_frame,
)
from camera_oscura.core.film_base import FilmBase, divide_by_base
from camera_oscura.core.film_base_auto import find_base_auto, find_base_in_file
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.flat_field import WARN_NOT_BLANK as WARN_FLAT_NOT_BLANK
from camera_oscura.core.flat_field import FlatField, apply_flat_field, load_flat_field
from camera_oscura.core.geometry import FrameDetection, GeometrySettings, ManualCrop, detect_frame, transform
from camera_oscura.core.raw_io import LinearImage, load_linear
from camera_oscura.core.render import Scan
from camera_oscura.core.roll_analysis import (
    WARN_OWN_LEVELS, FrameStats, RollAnalysis, analyze_roll, measure_frame, session_base, sessions_with_wrong_base,
)

SCHEMA_VERSION = 2  # 2: dati per fotogramma, tempo e diaframma
EXPOSURES = (24, 36)  # pose di un rullino 35 mm
RAW_SUFFIXES = (".cr3", ".cr2", ".raf", ".nef", ".arw", ".dng", ".orf", ".rw2", ".pef")
# Per l'analisi basta circa metà del ritaglio (~1000 px sul lato lungo)
ANALYSIS_SIDE = 1000

# Codici di errore (l'interfaccia li traduce)
ERR_INVALID_JSON = "invalid_json"
ERR_UNSUPPORTED_VERSION = "unsupported_version"
ERR_MISSING_FIELD = "missing_field"
ERR_INVALID_VALUE = "invalid_value"
ERR_UNKNOWN_SESSION = "unknown_session"
ERR_UNKNOWN_PROFILE = "unknown_profile"
ERR_MISSING_FILE = "missing_file"
ERR_DUPLICATE_FRAME = "duplicate_frame"
# La sessione non ha una base (scatto di base non valido, o nessun fotogramma con la base
# automatica): i suoi fotogrammi non si possono convertire (base_warnings dice perché)
ERR_NO_SESSION_BASE = "no_session_base"
# Un fotogramma che non si è potuto misurare: la scansione
# non c'è più o non si legge. Resta nel rullino senza misure e fuori dall'analisi.
ERR_SCAN_MISSING = "scan_missing"
ERR_SCAN_UNREADABLE = "scan_unreadable"


class RollSpecError(CodedError):
    """Un file del rullino non valido. `code` è uno dei codici ERR_*."""


@dataclass(frozen=True)
class SessionSpec:
    name: str
    folder: Path
    flat: Path | None = None
    base_file: Path | None = None


@dataclass(frozen=True)
class FrameSpec:
    session: str
    path: Path
    rotation: int = 0
    label: str = ""
    # I dati propri del fotogramma, già controllati; vuoto = quelli del rullino
    metadata: dict = field(default_factory=dict, hash=False)

    @property
    def name(self) -> str:
        return self.path.stem


@dataclass(frozen=True)
class RollSpec:
    film_profile: str
    sessions: dict[str, SessionSpec]
    frames: tuple[FrameSpec, ...]
    metadata: RollMetadata | None = None  # None solo se costruito a mano

    def __post_init__(self) -> None:
        if self.metadata is None:  # il profilo pellicola usato va sempre nei file
            object.__setattr__(self, "metadata", RollMetadata(film_profile=self.film_profile))

    def metadata_for(self, frame: FrameSpec) -> RollMetadata:
        """I metadati da scrivere nei file di quel fotogramma: i suoi sopra quelli del rullino."""
        return with_frame(self.metadata, frame.metadata)


# ---------------------------------------------------------------------------
# Lettura e controllo del file del rullino
# ---------------------------------------------------------------------------
def _field(data, key: str, prefix: str = ""):
    if not isinstance(data, dict) or key not in data:
        raise RollSpecError(ERR_MISSING_FIELD, prefix + key)
    return data[key]


def _existing(path: Path) -> Path:
    if not path.is_file():
        raise RollSpecError(ERR_MISSING_FILE, str(path))
    return path


def _check_profile(film_profile) -> str:
    if not isinstance(film_profile, str) or film_profile not in builtin_profiles():
        raise RollSpecError(ERR_UNKNOWN_PROFILE, str(film_profile))
    return film_profile


def _check_frames(sessions: dict[str, SessionSpec], frames: list[FrameSpec]) -> tuple[FrameSpec, ...]:
    if not frames:
        raise RollSpecError(ERR_INVALID_VALUE, "frames (almeno un fotogramma)")
    special = {p for s in sessions.values() for p in (s.flat, s.base_file) if p is not None}
    names = set()
    for frame in frames:
        if frame.path in special:
            raise RollSpecError(ERR_INVALID_VALUE, f"{frame.path.name} è un campo piatto o uno scatto di base")
        if frame.name in names:
            raise RollSpecError(ERR_DUPLICATE_FRAME, frame.name)
        names.add(frame.name)
    return tuple(frames)


def roll_spec_from_dict(data: dict, root: Path, missing_frames_ok: bool = False) -> RollSpec:
    """Controlla il file del rullino (già letto dal JSON); percorsi relativi a `root`.
    `missing_frames_ok`: una scansione che non c'è più non è un errore (il catalogo: il
    rullino resta misurabile, quel fotogramma no); campo piatto e base devono esserci."""
    version = _field(data, "schema_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise RollSpecError(ERR_INVALID_VALUE, "schema_version")
    if version > SCHEMA_VERSION:
        raise RollSpecError(ERR_UNSUPPORTED_VERSION, f"{version} > {SCHEMA_VERSION}")
    film_profile = _check_profile(_field(data, "film_profile"))
    if data.get("exposures") not in (None, *EXPOSURES) or isinstance(data.get("exposures"), bool):
        raise RollSpecError(ERR_INVALID_VALUE, "exposures (24 o 36)")

    sessions_data = _field(data, "sessions")
    if not isinstance(sessions_data, dict) or not sessions_data:
        raise RollSpecError(ERR_INVALID_VALUE, "sessions")
    sessions = {}
    for name, item in sessions_data.items():
        folder = root / str(_field(item, "folder", f"sessions.{name}."))
        optional = {key: None if item.get(key) is None else _existing(folder / str(item[key]))
                    for key in ("flat", "base_file")}
        sessions[name] = SessionSpec(name, folder, **optional)

    frames_data = _field(data, "frames")
    if not isinstance(frames_data, list):
        raise RollSpecError(ERR_INVALID_VALUE, "frames")
    frames = []
    for item in frames_data:
        session = _field(item, "session", "frames.")
        if session not in sessions:
            raise RollSpecError(ERR_UNKNOWN_SESSION, str(session))
        rotation = item.get("rotation", 0)
        if rotation not in (0, 1, 2, 3) or isinstance(rotation, bool):
            raise RollSpecError(ERR_INVALID_VALUE, "frames.rotation (0, 1, 2 o 3)")
        path = sessions[session].folder / str(_field(item, "file", "frames."))
        if not missing_frames_ok:
            _existing(path)
        try:  # facoltativo (versione 2): i file della versione 1 non l'hanno
            own = frame_metadata_from_dict(item.get("metadata", {}))
        except MetadataError as error:
            raise RollSpecError(ERR_INVALID_VALUE, f"frames.{path.name}.metadata: {error.detail}") from error
        frames.append(FrameSpec(session, path, rotation, str(item.get("label", "")), own))
    try:  # facoltativo: i file del rullino senza metadati restano validi
        metadata = metadata_from_dict(data.get("metadata", {}), film_profile)
    except MetadataError as error:
        raise RollSpecError(ERR_INVALID_VALUE, f"metadata: {error.detail}") from error
    return RollSpec(film_profile, sessions, _check_frames(sessions, frames), metadata)


def load_roll_spec(path: str | Path) -> RollSpec:
    """Legge e controlla il file del rullino."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RollSpecError(ERR_INVALID_JSON, str(error)) from error
    return roll_spec_from_dict(data, path.parent)


def folder_roll_spec(folder: str | Path, film_profile: str, flat: Path | None = None,
                     base_file: Path | None = None) -> RollSpec:
    """Il rullino di una sola cartella (una sessione): tutti i RAW, tranne campo piatto e
    scatto di base, in ordine di nome."""
    folder = Path(folder)
    session = SessionSpec(folder.name, folder, flat and _existing(Path(flat)),
                          base_file and _existing(Path(base_file)))
    special = {p.resolve() for p in (session.flat, session.base_file) if p is not None}
    frames = [FrameSpec(session.name, p) for p in sorted(folder.iterdir())
              if p.suffix.lower() in RAW_SUFFIXES and p.resolve() not in special]
    return RollSpec(_check_profile(film_profile), {session.name: session},
                    _check_frames({session.name: session}, frames))


def raw_files(folder: str | Path) -> list[Path]:
    """I RAW di una cartella (non delle sottocartelle), in ordine di nome."""
    return sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in RAW_SUFFIXES)


def find_sessions(folder: str | Path) -> list[Path]:
    """Le sessioni di una cartella di scansioni (finestra Importa): la cartella
    stessa se contiene dei RAW, poi ogni sottocartella diretta che ne contiene."""
    folder = Path(folder)
    candidates = [folder] + sorted(p for p in folder.iterdir() if p.is_dir())
    return [p for p in candidates if raw_files(p)]


@dataclass(frozen=True)
class ImportSession:
    """Una sessione scelta nella finestra Importa: campo piatto e scatto di base sono due
    dei suoi file (o None) e NON diventano fotogrammi."""
    folder: Path
    flat: Path | None = None
    base_file: Path | None = None


def import_roll_data(root: str | Path, sessions: list[ImportSession], film_profile: str,
                     camera: str = "", exposures: int | None = None) -> dict:
    """Il file del rullino (formato in cima a questo file) per le scelte della finestra Importa.

    Cartelle relative a `root` se ci stanno dentro, altrimenti assolute. Fotogrammi = tutti i
    RAW di ogni sessione tranne campo piatto e scatto di base, senza rotazione: parte da 0 e
    si imposta in Sviluppo, sempre nel file del rullino."""
    root = Path(root).absolute()
    data_sessions, frames = {}, []
    for session in sessions:
        folder = Path(session.folder).absolute()
        name = folder.name or str(folder)
        while name in data_sessions:  # due cartelle con lo stesso nome
            name += "_"
        if session.flat is not None and session.flat == session.base_file:
            raise RollSpecError(ERR_INVALID_VALUE, f"{Path(session.flat).name}: campo piatto e base")
        item = {"folder": folder.relative_to(root).as_posix() if folder.is_relative_to(root) else str(folder)}
        special = set()
        for key in ("flat", "base_file"):
            path = getattr(session, key)
            if path is not None:
                item[key] = Path(path).name
                special.add(Path(path).name.lower())
        data_sessions[name] = item
        frames += [{"session": name, "file": p.name} for p in raw_files(folder) if p.name.lower() not in special]
    data = {"schema_version": SCHEMA_VERSION, "film_profile": film_profile,
            "sessions": data_sessions, "frames": frames}
    if exposures is not None:
        data["exposures"] = exposures
    if camera.strip():
        data["metadata"] = {"camera": camera.strip()}
    return data


def duplicate_frame_names(data: dict) -> list[str]:
    """I nomi (senza estensione) usati da più scansioni del rullino, es. FOTO_01.CR3 e
    FOTO_01.DNG, o due sessioni con gli stessi nomi: il nome identifica il fotogramma, quindi
    il rullino non si può importare (`duplicate_frame`). La finestra Importa lo dice prima."""
    seen, duplicates = set(), []
    for item in data["frames"]:
        name = Path(item["file"]).stem
        if name in seen and name not in duplicates:
            duplicates.append(name)
        seen.add(name)
    return duplicates


# ---------------------------------------------------------------------------
# La passata di misura
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MeasuredFrame:
    spec: FrameSpec
    detection: FrameDetection | None  # None = non misurato (vedi `error`)
    base: FilmBase | None  # base precisa del fotogramma (None = non trovata)
    stats: FrameStats | None  # misure per l'analisi (None = fotogramma non trovato)
    warnings: tuple[str, ...]  # avvisi del fotogramma e della base
    error: str = ""  # ERR_SCAN_MISSING / ERR_SCAN_UNREADABLE: il fotogramma non si è potuto misurare
    # Fotogramma non trovato o scartato: il ritaglio manuale che c'era alla misura
    manual_crop: ManualCrop | None = None
    # Non trovato e senza ritaglio: livelli dalla parte centrale della scansione (render.CENTER)
    center_levels: bool = False


@dataclass
class MeasuredRoll:
    spec: RollSpec
    frames: dict[str, MeasuredFrame]  # nome del file (senza estensione) -> misure
    session_bases: dict[str, FilmBase]  # sessione -> base usata per la conversione
    base_warnings: dict[str, list[str]]  # sessione -> avvisi della sua base
    roll: RollAnalysis
    flats: dict[str, FlatField] = field(default_factory=dict)  # solo i campi piatti usati
    flat_warnings: dict[str, list[str]] = field(default_factory=dict)  # sessione -> avvisi del suo campo piatto
    own_levels: frozenset[str] = frozenset()  # sessioni con la base sbagliata: livelli di ogni foto

    def scan_for(self, frame: FrameSpec, half_size: bool = False,
                 read: Callable[[], LinearImage] | None = None) -> Scan:
        """La scansione, pronta per core/render.py: a piena risoluzione, o a metà
        (`half_size`, per le miniature: fotogramma e campo piatto sono in coordinate relative).
        `read`: chi la legge, se già avviata altrove (ReadAhead); di partenza `load_linear`."""
        measured = self.frames.get(frame.name)
        if measured is not None and measured.error:  # prima: è il motivo più preciso
            raise RollSpecError(measured.error, str(frame.path))
        if frame.session not in self.session_bases:
            raise RollSpecError(ERR_NO_SESSION_BASE, frame.session)
        image = read() if read is not None else load_linear(frame.path, half_size=half_size)
        return Scan(image.pixels, image.info.xyz_to_camera, measured.detection,
                    self.session_bases[frame.session], flat=self.flats.get(frame.session),
                    roll=None if frame.session in self.own_levels else self.roll,
                    measured_crop=measured.manual_crop, center_levels=measured.center_levels)


class ReadAhead:
    """Le scansioni di un elenco, lette in ordine con la SUCCESSIVA già in lettura in un thread
    mentre si lavora sull'attuale: LibRaw lascia libero il GIL, quindi la lettura si
    sovrappone al calcolo; i pixel sono gli stessi. In memoria al più una scansione in più.
    Uso: `with ReadAhead(percorsi, half_size) as scans: scans.result(0), scans.result(1)…`;
    `result` rilancia l'errore della lettura (file mancante o illeggibile) come `load_linear`."""

    def __init__(self, paths: list[Path], half_size: bool) -> None:
        self._paths, self._half = list(paths), half_size
        self._futures: dict[int, Future] = {}
        self._pool: ThreadPoolExecutor | None = None

    def __enter__(self) -> ReadAhead:
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="read-ahead")
        self._start(0)
        return self

    def __exit__(self, *_exc) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)
        self._futures.clear()

    def _start(self, index: int) -> None:
        if index < len(self._paths) and index not in self._futures:
            self._futures[index] = self._pool.submit(load_linear, self._paths[index], half_size=self._half)

    def result(self, index: int) -> LinearImage:
        self._start(index)
        self._start(index + 1)
        return self._futures.pop(index).result()


def measure_roll(spec: RollSpec, progress: Callable[[str], None] | None = print,
                 manual_crops: Mapping[str, ManualCrop] | None = None) -> MeasuredRoll:
    """Misura tutto il rullino (vedi la spiegazione in cima al file). `manual_crops`: i ritagli
    manuali (nome del fotogramma -> ritaglio), usati solo dove il fotogramma non si trova."""
    say = progress or (lambda _text: None)
    loaded = {name: load_flat_field(s.flat) for name, s in spec.sessions.items() if s.flat is not None}
    flat_warnings = {name: flat.warnings() for name, flat in loaded.items()}
    # Un "campo piatto" che è una foto rovinerebbe tutta la sessione: si converte senza
    flats = {name: flat for name, flat in loaded.items() if WARN_FLAT_NOT_BLANK not in flat_warnings[name]}
    frames: dict[str, MeasuredFrame] = {}
    crops: dict[str, np.ndarray] = {}
    with ReadAhead([frame.path for frame in spec.frames], half_size=True) as scans:
        for index, frame in enumerate(spec.frames):
            _measure_frame(frame, scans, index, flats, frames, crops, say, (manual_crops or {}).get(frame.name))

    bases: dict[str, FilmBase] = {}
    base_warnings: dict[str, list[str]] = {}
    for name, session in spec.sessions.items():
        if session.base_file is not None:
            image = load_linear(session.base_file, half_size=True)
            pixels = apply_flat_field(image.pixels, flats[name]) if name in flats else image.pixels
            auto = find_base_in_file(pixels, image.info.xyz_to_camera)
            base_warnings[name] = auto.warnings()
            if auto.base is not None:
                bases[name] = auto.base
            continue
        found = [f.base for f in frames.values() if f.spec.session == name and f.base is not None]
        if found:
            bases[name] = session_base(found)
            base_warnings[name] = []
        elif any(f.session == name for f in spec.frames):
            base_warnings[name] = ["auto_not_found"]

    stats = {}
    for name, crop in crops.items():
        session = frames[name].spec.session
        if session in bases:
            stats[name] = measure_frame(divide_by_base(crop, bases[session]), bases[session])
            frames[name] = replace(frames[name], stats=stats[name])
    own_levels = sessions_with_wrong_base(stats, {n: f.spec.session for n, f in frames.items()},
                                          [n for n, f in frames.items() if f.manual_crop is not None])
    roll = analyze_roll(stats, [n for n in stats if frames[n].spec.session in own_levels])
    if own_levels and roll.levels is not None:  # senza livelli lo dice già l'avviso del rullino
        roll = replace(roll, warnings=(*roll.warnings, WARN_OWN_LEVELS))
        for name, frame in frames.items():
            if frame.spec.session in own_levels:
                frames[name] = replace(frame, warnings=(*frame.warnings, WARN_OWN_LEVELS))
    return MeasuredRoll(spec, frames, bases, base_warnings, roll, flats, flat_warnings, own_levels)


def _measure_frame(frame: FrameSpec, scans: ReadAhead, index: int, flats: dict[str, FlatField],
                   frames: dict[str, MeasuredFrame], crops: dict[str, np.ndarray], say,
                   manual_crop: ManualCrop | None = None) -> None:
    """Fotogramma trovato, base e ritaglio per l'analisi di un fotogramma (dentro `measure_roll`)."""
    # Una scansione che manca o non si legge non ferma il rullino: resta senza misure
    try:
        image = scans.result(index)
    except Exception as error:  # rawpy dà eccezioni diverse secondo il guasto
        code = ERR_SCAN_MISSING if not frame.path.is_file() else ERR_SCAN_UNREADABLE
        frames[frame.name] = MeasuredFrame(frame, None, None, None, (), code)
        say(f"{frame.name}: {code} ({type(error).__name__})")
        return
    scan, m = image.pixels, image.info.xyz_to_camera
    flat = flats.get(frame.session)
    corrected = apply_flat_field(scan, flat) if flat is not None else scan
    auto = find_base_auto(corrected, m, uniform_light=flat is not None)
    detection = detect_frame(scan, m, find_base_auto(scan, m, wide=True).base)
    if detection.found:
        manual_crop = None
    if (detection.found or manual_crop is not None) and auto.base is not None:
        cropped = transform(corrected, detection, GeometrySettings(manual_crop=manual_crop))
        step = max(1, max(cropped.shape[:2]) // ANALYSIS_SIDE)
        crops[frame.name] = np.ascontiguousarray(cropped[::step, ::step])
    warnings = tuple(detection.warnings() + auto.warnings())
    frames[frame.name] = MeasuredFrame(frame, detection, auto.base, None, warnings, manual_crop=manual_crop,
                                       center_levels=not detection.found and manual_crop is None)
    say(f"{frame.name}: {', '.join(warnings) or 'nessun avviso'}")


# ---------------------------------------------------------------------------
# Le misure salvate
# ---------------------------------------------------------------------------
# Sviluppo non rimisura il rullino a ogni apertura: le misure fatte all'import si salvano
# accanto alle miniature (catalog/thumbnails.py). Si salva solo ciò che serve a ricostruire
# la `Scan` di un fotogramma: fotogramma trovato, base della sessione, livelli del rullino,
# quali campi piatti si usano (la loro forma si rilegge dal file, circa 1 s a sessione).
# Versione: se manca o è diversa le misure NON si usano ("Rimisura il rullino"). Va alzata
# ogni volta che cambia il formato o il modo di misurare.
# 2: regola di sicurezza del ritaglio automatico.
MEASURES_VERSION = 2
ERR_MEASURES_OUTDATED = "measures_outdated"


def measures_to_dict(measured: MeasuredRoll) -> dict:
    """Le misure del rullino come dati JSON (vedi sopra)."""
    return {
        "measures_version": MEASURES_VERSION,
        "frames": {name: {"detection": None if m.detection is None else m.detection.to_dict(),
                          "warnings": list(m.warnings), "error": m.error,
                          # Facoltativa: serve solo a riconoscere due pellicole nel rullino
                          **({} if m.base is None else {"base": [float(v) for v in m.base.rgb]}),
                          # solo se c'è: le misure senza ritagli manuali restano come prima
                          **({} if m.manual_crop is None else {"manual_crop": m.manual_crop.to_dict()}),
                          # idem: chi non ce l'ha (misure di prima) resta com'era fino alla rimisura
                          **({"center_levels": True} if m.center_levels else {})}
                   for name, m in measured.frames.items()},
        "session_bases": {name: asdict(base) for name, base in measured.session_bases.items()},
        "base_warnings": measured.base_warnings,
        "flat_warnings": measured.flat_warnings,
        "flats_used": sorted(measured.flats),
        "roll": measured.roll.to_dict(),
        # facoltativa: le misure di prima non l'hanno e valgono come allora, fino alla rimisura
        **({"own_levels": sorted(measured.own_levels)} if measured.own_levels else {}),
    }


def saved_bases(data) -> dict[str, list | None]:
    """La base (RGB) di ogni fotogramma dalle misure salvate; None dove manca. Le misure
    di prima della 0.2.0-beta.3 non le hanno: l'avviso sui rullini misti compare solo dopo "Rimisura il rullino"."""
    frames = data.get("frames") if isinstance(data, dict) else None
    if not isinstance(frames, dict):
        return {}
    return {name: item.get("base") if isinstance(item, dict) else None for name, item in frames.items()}


def measured_from_dict(spec: RollSpec, data: dict | None) -> MeasuredRoll:
    """Ricostruisce le misure salvate per questo rullino. Errore `measures_outdated` se
    mancano, hanno un'altra versione, sono rovinate o manca un fotogramma del rullino (es. il
    rullino è stato misurato con una versione vecchia). Misure con fotogrammi IN PIÙ vanno bene:
    sono fotogrammi tolti dalla Libreria, che restano nei livelli comuni finché l'utente non
    rimisura il rullino. Rilegge la forma dei campi piatti usati."""
    if not isinstance(data, dict) or data.get("measures_version") != MEASURES_VERSION:
        version = data.get("measures_version") if isinstance(data, dict) else None
        raise RollSpecError(ERR_MEASURES_OUTDATED, f"versione {version}, attesa {MEASURES_VERSION}")
    try:
        if not {f.name for f in spec.frames} <= set(data["frames"]):
            raise RollSpecError(ERR_MEASURES_OUTDATED, "fotogrammi diversi")
        frames = {}
        for frame in spec.frames:
            item = data["frames"][frame.name]
            detection = None if item["detection"] is None else FrameDetection.from_dict(item["detection"])
            crop, center = item.get("manual_crop"), item.get("center_levels", False)
            if not isinstance(center, bool):
                raise ValueError("center_levels")
            frames[frame.name] = MeasuredFrame(frame, detection, None, None, tuple(item["warnings"]), item["error"],
                                               None if crop is None else ManualCrop.from_dict(crop), center)
        bases = {name: FilmBase(tuple(b["rgb"]), b["variation"], b["clipped_fraction"], b["pixel_count"])
                 for name, b in data["session_bases"].items()}
        roll = RollAnalysis.from_dict(data["roll"])
        flats_used = list(data["flats_used"])
        own_levels = data.get("own_levels", [])
        if not isinstance(own_levels, list) or not all(isinstance(s, str) for s in own_levels):
            raise ValueError("own_levels")
        base_warnings, flat_warnings = dict(data["base_warnings"]), dict(data["flat_warnings"])
    except (KeyError, TypeError, ValueError) as error:  # file a metà o scritto a mano
        if isinstance(error, RollSpecError):
            raise
        raise RollSpecError(ERR_MEASURES_OUTDATED, f"{type(error).__name__}: {error}") from error
    flats = {}
    for name in flats_used:
        session = spec.sessions.get(name)
        if session is None or session.flat is None:
            raise RollSpecError(ERR_MEASURES_OUTDATED, f"campo piatto della sessione {name}")
        flats[name] = load_flat_field(session.flat)
    return MeasuredRoll(spec, frames, bases, base_warnings, roll, flats, flat_warnings, frozenset(own_levels))
