"""Il catalogo locale: rullini, fotogrammi, scelte P/X e impostazioni.

Un file SQLite scelto dall'utente; accanto, la cartella delle anteprime in cache
(catalog/previews.py). Regole:
- **Gli originali non si toccano mai**: il catalogo salva solo percorsi, stati e
  impostazioni; nessuna copia dei pixel, nessun file scritto accanto alle scansioni.
- **Un solo formato per il rullino**: ogni rullino è salvato come il suo file del rullino
  (core/roll_batch.py), con i percorsi così come sono (relativi alla cartella
  `root` o assoluti); `roll_spec()` ricostruisce il `RollSpec` con lo stesso controllo.
  Campo piatto e base da file restano per sessione, dentro quel formato.
- **La rotazione ha una sola sede**: il fotogramma nel file del rullino ("rotation").
  Le impostazioni salvate (core/settings_io.py) la tolgono dalla geometria e la
  riprendono da lì.
- **Un file mancante non blocca il catalogo**: `frames()` dice solo se c'è; aprirlo
  (`original()`) dà l'errore `missing_original`.
- La versione dello schema è in `PRAGMA user_version`: una più recente si rifiuta.
  `PRAGMA application_id` riconosce i nostri file. Versione 2: colonna
  `acknowledged` (avvisi di cui l'utente ha preso visione); un catalogo 1 si aggiorna da
  solo all'apertura, senza perdere nulla.
- **File del rullino versione 2** (dati per fotogramma, tempo e diaframma): i
  rullini salvati prima restano della versione 1 e si leggono uguali. La PRIMA volta che il
  catalogo ne riscrive uno, ne salva una copia com'era in `<catalogo>_backups/` (nome,
  cartella e file del rullino, `roll_<id>_v1.json`), poi lo scrive come versione 2. Se la
  copia non si scrive, nulla cambia (`backup_failed`).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from camera_oscura.catalog.errors import (
    ERR_BACKUP_FAILED, ERR_INVALID_CATALOG, ERR_INVALID_VALUE, ERR_MISSING_ORIGINAL, ERR_NOT_FOUND,
    ERR_UNSUPPORTED_VERSION, CatalogError,
)
from camera_oscura.catalog.previews import PreviewCache
from camera_oscura.catalog.relink import BASE_FILE, FLAT, FRAME, RollFile
from camera_oscura.catalog.thumbnails import ThumbnailStore
from camera_oscura.core.export.metadata import frame_metadata_from_dict, metadata_from_dict
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.geometry import GeometrySettings, ManualCrop
from camera_oscura.core.mixed_rolls import TwoFilms, closest_group, find_two_films
from camera_oscura.core.render import Settings
from camera_oscura.core.roll_batch import SCHEMA_VERSION as ROLL_SCHEMA_VERSION
from camera_oscura.core.roll_batch import ERR_INVALID_JSON, RollSpec, RollSpecError, roll_spec_from_dict, saved_bases
from camera_oscura.core.settings_io import (
    ERR_INVALID_VALUE as ERR_SETTINGS_INVALID, ERR_UNKNOWN_PROFILE, SettingsError, settings_from_dict,
    settings_to_dict,
)

__all__ = ["Catalog", "CatalogError", "CatalogFrame", "CatalogRoll", "ERR_INVALID_CATALOG",
           "ERR_INVALID_VALUE", "ERR_MISSING_ORIGINAL", "ERR_NOT_FOUND", "ERR_UNSUPPORTED_VERSION",
           "PICK", "REJECT", "SCHEMA_VERSION", "UNFLAGGED"]

SCHEMA_VERSION = 2
APPLICATION_ID = 0x434F5343  # "COSC": riconosce i cataloghi di Camera Oscura

# Scelta nella Libreria (P / X)
UNFLAGGED = ""
PICK = "pick"
REJECT = "reject"
# Nome del rullino scritto dall'utente (Importa, Rinomina): al massimo 40 caratteri (i nomi
# lunghi non stavano nel menu "Roll"). I nomi già nel catalogo
# non si toccano: il menu li accorcia con "…".
ROLL_NAME_MAX = 40
PICK_STATES = (UNFLAGGED, PICK, REJECT)
# Nel file del rullino: l'avviso "due pellicole" ignorato dall'utente. Un campo in più,
# che le versioni di prima saltano: il catalogo resta apribile anche da loro
IGNORE_TWO_FILMS = "ignore_two_films"
# Nel file del rullino: sessione -> nome del file -> byte, per riconoscere le scansioni
# spostate. Facoltativo come il campo qui sopra: i rullini di prima non l'hanno
SIZES = "sizes"

_SCHEMA = """
CREATE TABLE rolls (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    root TEXT NOT NULL,          -- cartella a cui si riferiscono i percorsi relativi
    spec TEXT NOT NULL           -- il file del rullino (JSON, formato di roll_batch.py)
);
CREATE TABLE frames (
    roll_id INTEGER NOT NULL REFERENCES rolls(id) ON DELETE CASCADE,
    name TEXT NOT NULL,          -- nome del file senza estensione (unico nel rullino)
    pick TEXT NOT NULL DEFAULT '',
    settings TEXT,               -- JSON di core/settings_io.py senza la rotazione; NULL = di partenza
    acknowledged TEXT NOT NULL DEFAULT '[]',  -- versione 2: codici degli avvisi presi visione (JSON)
    PRIMARY KEY (roll_id, name)
);
"""
# Da una versione alla successiva (chiave = versione di partenza)
_MIGRATIONS = {
    1: "ALTER TABLE frames ADD COLUMN acknowledged TEXT NOT NULL DEFAULT '[]';",
}


@dataclass(frozen=True)
class CatalogRoll:
    id: int
    name: str
    root: Path


@dataclass(frozen=True)
class CatalogFrame:
    name: str
    session: str
    path: Path
    exists: bool  # la scansione c'è ancora (controllato a ogni lettura)
    rotation: int
    label: str
    pick: str
    has_settings: bool  # modificato dall'utente (False = impostazioni di partenza)
    acknowledged: frozenset[str] = frozenset()  # avvisi presi visione


class Catalog:
    """Il catalogo aperto. Si usa anche con `with Catalog(percorso) as c:`."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._db = sqlite3.connect(self.path, isolation_level=None)  # autocommit
            self._db.execute("PRAGMA foreign_keys = ON")
            self._open_schema()
        except sqlite3.DatabaseError as error:
            self._close_quietly()
            raise CatalogError(ERR_INVALID_CATALOG, str(error)) from error
        except CatalogError:
            self._close_quietly()
            raise
        self.previews = PreviewCache(self.path.with_name(self.path.stem + "_previews"))
        self.thumbnails = ThumbnailStore(self.previews.folder / "thumbnails")

    def _open_schema(self) -> None:
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        app_id = self._db.execute("PRAGMA application_id").fetchone()[0]
        tables = self._db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
        if version == 0 and app_id == 0 and tables == 0:  # file nuovo
            self._db.executescript(f"BEGIN; {_SCHEMA} PRAGMA application_id = {APPLICATION_ID};"
                                   f" PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;")
            return
        if app_id != APPLICATION_ID:
            raise CatalogError(ERR_INVALID_CATALOG, str(self.path))
        if version > SCHEMA_VERSION:
            raise CatalogError(ERR_UNSUPPORTED_VERSION, f"{version} > {SCHEMA_VERSION}")
        if version < 1:
            raise CatalogError(ERR_INVALID_CATALOG, f"user_version {version}")
        while version < SCHEMA_VERSION:  # tutto o niente: una migrazione a metà non resta mai
            self._db.executescript(f"BEGIN; {_MIGRATIONS[version]} PRAGMA user_version = {version + 1}; COMMIT;")
            version += 1

    def _close_quietly(self) -> None:
        try:
            self._db.close()
        except (AttributeError, sqlite3.Error):
            pass

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> Catalog:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # ------------------------------------------------------------------ rullini
    def add_roll(self, data: dict, root: str | Path, name: str = "") -> int:
        """Aggiunge un rullino dal contenuto del suo file (già letto dal JSON). Si controlla
        come il comando del rullino (errori RollSpecError con codice, file compresi)."""
        root = Path(root).absolute()
        spec = roll_spec_from_dict(data, root)
        data = {**data, SIZES: {name: {} for name in spec.sessions}}
        for session, path in [*((f.session, f.path) for f in spec.frames),
                              *((s.name, p) for s in spec.sessions.values() for p in (s.flat, s.base_file) if p)]:
            data[SIZES][session][path.name] = path.stat().st_size
        with self._db:
            self._db.execute("BEGIN")
            roll_id = self._db.execute("INSERT INTO rolls (name, root, spec) VALUES (?, ?, ?)",
                                       (name, str(root), json.dumps(data))).lastrowid
            self._db.executemany("INSERT INTO frames (roll_id, name) VALUES (?, ?)",
                                 [(roll_id, f.name) for f in spec.frames])
        return roll_id

    def import_roll_file(self, path: str | Path) -> int:
        """Aggiunge il rullino di un file del rullino (percorsi relativi alla sua cartella)."""
        path = Path(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise RollSpecError(ERR_INVALID_JSON, str(error)) from error
        return self.add_roll(data, path.parent, name=path.stem)

    def unique_name(self, name: str) -> str:
        """Il nome, o "nome (2)", "nome (3)"... se un rullino con quel nome c'è già."""
        taken = {r.name for r in self.rolls()}
        candidate, number = name, 2
        while candidate in taken:
            candidate, number = f"{name} ({number})", number + 1
        return candidate

    def rename_roll(self, roll_id: int, name: str) -> str:
        """Rinomina il rullino nel catalogo (le scansioni non si toccano). Nome già usato da un
        altro rullino: "nome (2)"; vuoto: errore `invalid_value`. Restituisce il nome dato."""
        self._roll_row(roll_id)
        name = name.strip()
        if not name:
            raise CatalogError(ERR_INVALID_VALUE, "name")
        taken = {r.name for r in self.rolls() if r.id != roll_id}
        candidate, number = name, 2
        while candidate in taken:
            candidate, number = f"{name} ({number})", number + 1
        self._db.execute("UPDATE rolls SET name = ? WHERE id = ?", (candidate, roll_id))
        return candidate

    def set_roll_metadata(self, roll_id: int, metadata: dict) -> None:
        """I dati del rullino (fotocamera, obiettivo, ...) nel file del rullino
        salvato. Si controllano come nel file del rullino (`metadata_from_dict`): un valore
        non valido dà `MetadataError` e non si salva nulla. Campi vuoti = non scritti."""
        spec = self.roll_data(roll_id)
        metadata_from_dict(metadata, spec["film_profile"])
        spec["metadata"] = {k: v for k, v in metadata.items() if v not in (None, "")}
        self._db.execute("UPDATE rolls SET spec = ? WHERE id = ?", (self._spec_text(roll_id, spec), roll_id))

    def frame_metadata(self, roll_id: int, name: str) -> dict:
        """I dati PROPRI del fotogramma (data, luogo, coordinate, tempo, diaframma),
        come salvati; vuoto = valgono quelli del rullino."""
        self._frame(roll_id, name)
        item = self._frame_item(self.roll_data(roll_id), name)
        own = item.get("metadata")
        return dict(own) if isinstance(own, dict) else {}

    def set_frame_metadata(self, roll_id: int, name: str, own: dict) -> None:
        """I dati propri del fotogramma nel file del rullino salvato. Controllati come nel file
        del rullino (`frame_metadata_from_dict`): un valore non valido dà `MetadataError` e non si
        salva nulla. Vuoto = il fotogramma torna ai dati del rullino."""
        self._frame(roll_id, name)
        checked = frame_metadata_from_dict({k: v for k, v in own.items() if v not in (None, "")})
        spec = self.roll_data(roll_id)
        item = self._frame_item(spec, name)
        if checked:
            item["metadata"] = checked
        else:
            item.pop("metadata", None)
        self._db.execute("UPDATE rolls SET spec = ? WHERE id = ?", (self._spec_text(roll_id, spec), roll_id))

    @staticmethod
    def _frame_item(spec: dict, name: str) -> dict:
        return next(item for item in spec["frames"] if Path(str(item["file"])).stem == name)

    def _spec_text(self, roll_id: int, spec: dict) -> str:
        """Il file del rullino da salvare, sempre nella versione nuova. Se quello salvato è più
        vecchio, prima se ne tiene una copia (una volta sola, mai sovrascritta)."""
        stored = self.roll_data(roll_id)
        old = stored.get("schema_version", 1)
        if isinstance(old, int) and old < ROLL_SCHEMA_VERSION:
            self._backup_roll(roll_id, stored, old)
        spec["schema_version"] = ROLL_SCHEMA_VERSION
        return json.dumps(spec)

    @property
    def backups(self) -> Path:
        return self.path.with_name(self.path.stem + "_backups")

    def _backup_roll(self, roll_id: int, stored: dict, version: int) -> None:
        target = self.backups / f"roll_{roll_id}_v{version}.json"
        if target.exists():
            return
        name, root = self._db.execute("SELECT name, root FROM rolls WHERE id = ?", (roll_id,)).fetchone()
        text = json.dumps({"roll_id": roll_id, "name": name, "root": root, "spec": stored}, indent=2)
        try:
            self.backups.mkdir(parents=True, exist_ok=True)
            partial = target.with_suffix(".tmp")
            partial.write_text(text, encoding="utf-8")
            partial.replace(target)  # la copia c'è intera o non c'è
        except OSError as error:
            raise CatalogError(ERR_BACKUP_FAILED, str(error)) from error

    def set_film_profile(self, roll_id: int, film_profile: str) -> None:
        """Il profilo pellicola di tutto il rullino: nel file
        del rullino e nelle impostazioni salvate di ogni fotogramma, in una transazione.
        Livelli del rullino e misure non dipendono dal profilo: restano validi."""
        if film_profile not in builtin_profiles():
            raise CatalogError(ERR_INVALID_VALUE, f"film_profile {film_profile!r}")
        spec = self.roll_data(roll_id)
        spec["film_profile"] = film_profile
        rows = self._db.execute("SELECT name, settings FROM frames WHERE roll_id = ? AND settings IS NOT NULL",
                                (roll_id,)).fetchall()
        text = self._spec_text(roll_id, spec)  # prima della transazione: la copia è un file
        with self._db:
            self._db.execute("BEGIN")
            self._db.execute("UPDATE rolls SET spec = ? WHERE id = ?", (text, roll_id))
            for name, stored in rows:
                try:
                    data = json.loads(stored)
                except ValueError:
                    continue  # impostazioni rovinate: restano come sono, l'avviso resta
                if not isinstance(data, dict):
                    continue
                data["film_profile"] = film_profile
                self._db.execute("UPDATE frames SET settings = ? WHERE roll_id = ? AND name = ?",
                                 (json.dumps(data), roll_id, name))

    def rolls_with_scans(self, paths) -> list[str]:
        """I nomi dei rullini che contengono già almeno una di queste scansioni (stesso file)."""
        wanted = {Path(p).resolve() for p in paths}
        found = []
        for roll in self.rolls():
            root, spec = self._roll_row(roll.id)
            data = json.loads(spec)
            if any(_frame_path(Path(root), data, item).resolve() in wanted for item in data["frames"]):
                found.append(roll.name)
        return found

    def remove_roll(self, roll_id: int) -> None:
        """Toglie il rullino dal catalogo (righe e miniature). Scansioni e originali NON si
        toccano: si cancella solo ciò che il catalogo ha creato."""
        self._roll_row(roll_id)
        with self._db:
            self._db.execute("BEGIN")
            self._db.execute("DELETE FROM frames WHERE roll_id = ?", (roll_id,))
            self._db.execute("DELETE FROM rolls WHERE id = ?", (roll_id,))
        self.thumbnails.clear(roll_id)

    def remove_frames(self, roll_id: int, names) -> None:
        """Toglie questi fotogrammi dal rullino: dal file del rullino e dalle righe (P/X,
        impostazioni, avvisi presi visione) in una transazione, poi miniature e voci in `stale.json`.
        Il resto del rullino non cambia, nemmeno i numeri mostrati (un fotogramma senza etichetta
        prende come etichetta il numero che aveva); le sessioni restano (anche vuote, con campo piatto e base);
        le misure salvate NON si toccano: i livelli comuni restano finché non si rimisura.
        Nome che non è un fotogramma (anche il campo piatto o la base): `not_found`; nessun nome o
        tutti i fotogrammi: `invalid_value` (mai un rullino vuoto: si toglie il rullino). In caso
        d'errore nulla cambia. Scansioni e originali non si toccano mai."""
        names = self._some_frames(roll_id, names)
        spec = self._numbered_spec(roll_id)
        spec["frames"] = [item for item in spec["frames"] if Path(str(item["file"])).stem not in names]
        text = self._spec_text(roll_id, spec)  # prima della transazione: la copia è un file
        with self._db:
            self._db.execute("BEGIN")
            self._db.execute("UPDATE rolls SET spec = ? WHERE id = ?", (text, roll_id))
            self._db.executemany("DELETE FROM frames WHERE roll_id = ? AND name = ?",
                                 [(roll_id, n) for n in names])
        self.thumbnails.remove_frames(roll_id, names)

    def _some_frames(self, roll_id: int, names) -> list[str]:
        """I nomi senza doppioni; errore se uno non è del rullino, se non ce ne sono o se sono tutti."""
        names = list(dict.fromkeys(names))
        present = {f.name for f in self.frames(roll_id)}  # rullino che non c'è: not_found
        unknown = [n for n in names if n not in present]
        if unknown:
            raise CatalogError(ERR_NOT_FOUND, f"frame {unknown[0]}")
        if not names or len(names) == len(present):
            raise CatalogError(ERR_INVALID_VALUE, "frames: none, or all of the roll")
        return names

    def _numbered_spec(self, roll_id: int) -> dict:
        """Il file del rullino con i numeri che si vedono scritti come etichette: togliendo
        fotogrammi restano quelli (senza etichetta il provino numera per posizione)."""
        spec = self.roll_data(roll_id)
        for number, item in enumerate(spec["frames"], start=1):
            if not str(item.get("label", "")):
                item["label"] = str(number)
        return spec

    # ------------------------------------------------------------------ scansioni spostate
    def roll_files(self, roll_id: int) -> list[RollFile]:
        """Tutte le scansioni del rullino, campo piatto e scatto di base compresi, e se ci sono ancora."""
        root, text = self._roll_row(roll_id)
        spec = json.loads(text)
        sizes = spec.get(SIZES, {})
        entries = [(item["session"], FRAME, item["file"]) for item in spec["frames"]]
        entries += [(name, role, item[role]) for name, item in spec["sessions"].items()
                    for role in (FLAT, BASE_FILE) if item.get(role) is not None]
        files = []
        for session, role, file in entries:
            path = Path(root) / str(spec["sessions"][session]["folder"]) / str(file)
            files.append(RollFile(session, role, path, sizes.get(session, {}).get(path.name), path.is_file()))
        return files

    def relink(self, roll_id: int, places: dict[RollFile, Path]) -> None:
        """Le scansioni di `places` (voci di `roll_files`) ora sono lì: cambia solo il percorso, che
        diventa assoluto; scelte, impostazioni, misure e miniature restano. Tutto o niente:
        voce che non è del rullino `not_found`, nome diverso `invalid_value`, file che non c'è
        `missing_original`."""
        known = {(f.session, f.role, f.path) for f in self.roll_files(roll_id)}
        spec = self.roll_data(roll_id)
        for file, place in places.items():
            if (file.session, file.role, file.path) not in known:
                raise CatalogError(ERR_NOT_FOUND, str(file.path))
            place, name = Path(place).absolute(), file.path.name
            if place.name.lower() != name.lower():  # il nome è la chiave del fotogramma
                raise CatalogError(ERR_INVALID_VALUE, str(place))
            place = place.with_name(name)  # "img_1.cr3" su Windows è lo stesso file: resta il nome salvato
            if not place.is_file():
                raise CatalogError(ERR_MISSING_ORIGINAL, str(place))
            if file.role == FRAME:
                self._frame_item(spec, file.path.stem)["file"] = str(place)
            else:
                spec["sessions"][file.session][file.role] = str(place)
            spec.setdefault(SIZES, {}).setdefault(file.session, {})[name] = place.stat().st_size
        self._db.execute("UPDATE rolls SET spec = ? WHERE id = ?", (self._spec_text(roll_id, spec), roll_id))

    # ------------------------------------------------------------------ due pellicole
    def two_films(self, roll_id: int) -> TwoFilms | None:
        """I due gruppi di foto se il rullino sembra contenere due pellicole (dall'ultima misura,
        sui fotogrammi che ha ora); None anche se l'utente ha ignorato l'avviso."""
        data = self.roll_data(roll_id)
        if data.get(IGNORE_TWO_FILMS):
            return None
        bases = saved_bases(self.thumbnails.measures(roll_id))
        sessions = {Path(str(item["file"])).stem: item["session"] for item in data["frames"]}
        return find_two_films({name: bases.get(name) for name in sessions}, sessions)

    def ignore_two_films(self, roll_id: int) -> None:
        """L'avviso non si mostra più per questo rullino, nemmeno dopo una rimisura."""
        spec = self.roll_data(roll_id)
        spec[IGNORE_TWO_FILMS] = True
        self._db.execute("UPDATE rolls SET spec = ? WHERE id = ?", (self._spec_text(roll_id, spec), roll_id))

    def split_roll(self, roll_id: int, names) -> int:
        """Sposta questi fotogrammi in un rullino nuovo, "nome (2)", con tutto ciò che è loro
        (impostazioni e ritagli, P/X, avvisi visti, rotazione, dati, numero); una transazione.
        Restituisce il suo id. Errori come `remove_frames`, e nulla cambia.

        Sessioni e campi piatti restano in tutti e due. Lo scatto di pellicola vuota è di UNA delle
        due pellicole: lo tiene il gruppo con la base più simile, l'altro usa la mediana delle sue
        foto. Le pose (24 o 36) si tolgono: non dicono più quante foto ci sono. Tutti e due vanno
        rimisurati: `needs_remeasure` lo ricorda anche dopo una chiusura dell'app."""
        names = self._some_frames(roll_id, names)
        first = self._numbered_spec(roll_id)
        first.pop("exposures", None)
        second = json.loads(json.dumps(first))
        moved = [Path(str(item["file"])).stem in names for item in first["frames"]]
        first["frames"] = [item for item, move in zip(first["frames"], moved) if not move]
        second["frames"] = [item for item, move in zip(second["frames"], moved) if move]
        second.pop(IGNORE_TWO_FILMS, None)
        measures = self.thumbnails.measures(roll_id)
        bases = saved_bases(measures)
        for session, item in first["sessions"].items():
            if item.get("base_file") is None:
                continue
            groups = [[bases.get(Path(str(f["file"])).stem) for f in spec["frames"] if f["session"] == session]
                      for spec in (first, second)]
            owner = closest_group(_session_base(measures, session), *groups)
            if owner is not None:
                (second, first)[owner]["sessions"][session].pop("base_file")
        text = self._spec_text(roll_id, first)  # prima della transazione: la copia è un file
        second["schema_version"] = ROLL_SCHEMA_VERSION
        name, root = self._db.execute("SELECT name, root FROM rolls WHERE id = ?", (roll_id,)).fetchone()
        with self._db:
            self._db.execute("BEGIN")
            new_id = self._db.execute("INSERT INTO rolls (name, root, spec) VALUES (?, ?, ?)",
                                      (self.unique_name(name) if name else "", root, json.dumps(second))).lastrowid
            self._db.execute("UPDATE rolls SET spec = ? WHERE id = ?", (text, roll_id))
            self._db.executemany("UPDATE frames SET roll_id = ? WHERE roll_id = ? AND name = ?",
                                 [(new_id, roll_id, n) for n in names])
        self.thumbnails.split_roll(roll_id, new_id, names)
        return new_id

    def rolls(self) -> list[CatalogRoll]:
        rows = self._db.execute("SELECT id, name, root FROM rolls ORDER BY id").fetchall()
        return [CatalogRoll(i, n, Path(r)) for i, n, r in rows]

    def roll_data(self, roll_id: int) -> dict:
        """Il file del rullino come è salvato (percorsi come scritti)."""
        return json.loads(self._roll_row(roll_id)[1])

    def roll_spec(self, roll_id: int) -> RollSpec:
        """Il `RollSpec` per misurare o convertire il rullino. Una scansione che non c'è
        più NON è un errore: il rullino resta misurabile, quel fotogramma no
        (`measure_roll` lo segna `scan_missing`). Campo piatto o base mancanti: `missing_file`."""
        root, spec = self._roll_row(roll_id)
        return roll_spec_from_dict(json.loads(spec), Path(root), missing_frames_ok=True)

    def _roll_row(self, roll_id: int) -> tuple[str, str]:
        row = self._db.execute("SELECT root, spec FROM rolls WHERE id = ?", (roll_id,)).fetchone()
        if row is None:
            raise CatalogError(ERR_NOT_FOUND, f"roll {roll_id}")
        return row

    # ------------------------------------------------------------------ fotogrammi
    def frames(self, roll_id: int) -> list[CatalogFrame]:
        """I fotogrammi in ordine di rullino; non fallisce se una scansione manca."""
        root, spec = self._roll_row(roll_id)
        data = json.loads(spec)
        rows = {name: (pick, settings is not None, frozenset(json.loads(ack)))
                for name, pick, settings, ack in self._db.execute(
                    "SELECT name, pick, settings, acknowledged FROM frames WHERE roll_id = ?", (roll_id,))}
        result = []
        for item in data["frames"]:
            path = _frame_path(Path(root), data, item)
            pick, edited, ack = rows[path.stem]
            result.append(CatalogFrame(path.stem, item["session"], path, path.is_file(),
                                       item.get("rotation", 0), str(item.get("label", "")), pick, edited, ack))
        return result

    def original(self, roll_id: int, name: str) -> Path:
        """Il percorso della scansione, da aprire SOLO in lettura; `missing_original` se manca."""
        frame = self._frame(roll_id, name)
        if not frame.exists:
            raise CatalogError(ERR_MISSING_ORIGINAL, str(frame.path))
        return frame.path

    def set_pick(self, roll_id: int, name: str, pick: str) -> None:
        if pick not in PICK_STATES:
            raise CatalogError(ERR_INVALID_VALUE, f"pick {pick!r}")
        self._frame(roll_id, name)
        self._db.execute("UPDATE frames SET pick = ? WHERE roll_id = ? AND name = ?", (pick, roll_id, name))

    def acknowledged(self, roll_id: int, name: str) -> frozenset[str]:
        """Gli avvisi del fotogramma di cui l'utente ha preso visione ("I'm aware")."""
        return self._frame(roll_id, name).acknowledged

    def acknowledge(self, roll_id: int, name: str, warnings) -> None:
        """Segna come visti questi codici d'avviso; uno nuovo, diverso, si mostrerà ancora."""
        codes = sorted(self.acknowledged(roll_id, name) | {str(w) for w in warnings})
        self._db.execute("UPDATE frames SET acknowledged = ? WHERE roll_id = ? AND name = ?",
                         (json.dumps(codes), roll_id, name))

    def frame_settings(self, roll_id: int, name: str, fallback: bool = False) -> Settings:
        """Le impostazioni del fotogramma: quelle salvate, o quelle di partenza del comando
        del rullino (profilo del rullino, rotazione del file del rullino).

        Impostazioni illeggibili (cursore sconosciuto, valore fuori intervallo, profilo
        sconosciuto, JSON rovinato): `SettingsError`; con `fallback` quelle di partenza (per
        misure e miniature: un fotogramma rovinato non ferma il rullino). Nulla si riscrive."""
        frame = self._frame(roll_id, name)
        (stored,) = self._db.execute("SELECT settings FROM frames WHERE roll_id = ? AND name = ?",
                                     (roll_id, name)).fetchone()
        try:
            if stored is None:
                film = self.roll_data(roll_id)["film_profile"]
                if film not in builtin_profiles():  # profilo tolto da una versione nuova o file a mano
                    raise SettingsError(ERR_UNKNOWN_PROFILE, f"film_profile {film!r}")
                return Settings(builtin_profiles()[film], geometry=GeometrySettings(rotation=frame.rotation))
            try:
                data = json.loads(stored)
            except ValueError as error:
                raise SettingsError(ERR_SETTINGS_INVALID, str(error)) from error
            if isinstance(data, dict) and isinstance(data.get("geometry", {}), dict):
                data.setdefault("geometry", {})["rotation"] = frame.rotation
            return settings_from_dict(data)
        except SettingsError:
            if not fallback:
                raise
            return self.default_settings(roll_id, name)

    def saved_settings(self, roll_id: int) -> dict[str, str]:
        """Le impostazioni salvate (JSON, non controllato) dei fotogrammi modificati del rullino,
        con UNA query: per i segni "modificato" della Libreria e della striscia (`frame_settings`
        per ogni fotogramma rileggerebbe il rullino e i file ogni volta)."""
        self._roll_row(roll_id)  # rullino che non c'è: CatalogError, come le altre letture
        return {name: text for name, text in self._db.execute(
            "SELECT name, settings FROM frames WHERE roll_id = ? AND settings IS NOT NULL", (roll_id,))}

    def manual_crops(self, roll_id: int) -> dict[str, ManualCrop]:
        """I ritagli manuali del rullino, per fotogramma (per gli avvisi di Libreria e striscia).
        Impostazioni illeggibili: nessun ritaglio, come per l'anteprima."""
        crops = {}
        for name, text in self.saved_settings(roll_id).items():
            try:
                crop = json.loads(text)["geometry"].get("manual_crop")
                if crop is not None:
                    crops[name] = ManualCrop.from_dict(crop)
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
        return crops

    def default_settings(self, roll_id: int, name: str) -> Settings:
        """Le impostazioni di partenza del fotogramma (profilo del rullino, o il primo
        incorporato se il rullino ne ha uno sconosciuto; rotazione del file del rullino)."""
        profiles = builtin_profiles()
        profile = profiles.get(self.roll_data(roll_id)["film_profile"]) or next(iter(profiles.values()))
        return Settings(profile, geometry=GeometrySettings(rotation=self._frame(roll_id, name).rotation))

    def set_frame_settings(self, roll_id: int, name: str, settings: Settings) -> None:
        """Salva le impostazioni; la rotazione va nel file del rullino salvato."""
        self._frame(roll_id, name)
        data = settings_to_dict(settings)
        rotation = data["geometry"].pop("rotation")
        spec = self.roll_data(roll_id)
        for item in spec["frames"]:
            if Path(str(item["file"])).stem == name:
                item["rotation"] = rotation
        text = self._spec_text(roll_id, spec)
        with self._db:
            self._db.execute("BEGIN")
            self._db.execute("UPDATE rolls SET spec = ? WHERE id = ?", (text, roll_id))
            self._db.execute("UPDATE frames SET settings = ? WHERE roll_id = ? AND name = ?",
                             (json.dumps(data), roll_id, name))

    def _frame(self, roll_id: int, name: str) -> CatalogFrame:
        for frame in self.frames(roll_id):
            if frame.name == name:
                return frame
        raise CatalogError(ERR_NOT_FOUND, f"frame {name}")


def _frame_path(root: Path, data: dict, item: dict) -> Path:
    """Come roll_batch: cartella della sessione (relativa a root, o assoluta) + file."""
    return root / str(data["sessions"][item["session"]]["folder"]) / str(item["file"])


def _session_base(measures, session: str):
    """La base usata per la sessione nelle misure salvate, o None (misure mancanti o rovinate)."""
    try:
        return measures["session_bases"][session]["rgb"]
    except (KeyError, TypeError):
        return None
