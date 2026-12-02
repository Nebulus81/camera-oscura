"""Profili pellicola: cosa sono, come si leggono, come si usano.

Un profilo descrive le caratteristiche TECNICHE di una pellicola (non un
"look" creativo): serve a convertire quel negativo nel modo più fedele.
È un file JSON, un formato di testo aperto che chiunque può leggere e
scrivere. Esempio:

    {
      "schema_version": 1,
      "id": "generic-c41",
      "name": "Generic C-41",
      "manufacturer": "",
      "process": "C-41",
      "iso": null,
      "calibrated": false,
      "notes": "...",
      "inversion": {"film_gamma": 0.6},
      "color": {"matrix": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}
    }

I campi:
- schema_version: la versione del FORMATO del file. Se un giorno il formato
  cambia, l'app sa riconoscere i file vecchi e quelli troppo nuovi.
- id: nome tecnico unico (minuscole, numeri e trattini).
- calibrated: true solo se i valori sono stati misurati su scansioni vere
  di quella pellicola.
- inversion.film_gamma: il contrasto della pellicola (vedi core/inversion.py).
- color.matrix: piccola correzione dei colori dopo l'inversione, per
  compensare il fatto che i tre strati colorati della pellicola "sporcano"
  un po' anche i canali vicini. Ogni riga deve sommare a 1: così i grigi
  restano grigi.

Gli errori sono codici (non frasi) perché l'interfaccia li tradurrà.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

import numpy as np

from camera_oscura.core.color import apply_matrix
from camera_oscura.core.errors import CodedError

# La versione più recente del formato che questa app sa leggere.
SCHEMA_VERSION = 1

SUPPORTED_PROCESSES = ("C-41",)  # il bianco e nero arriverà più avanti
GAMMA_RANGE = (0.2, 2.0)  # valori di contrasto plausibili
MATRIX_ROW_TOLERANCE = 0.01

# Codici di errore (tradotti dall'interfaccia)
ERR_INVALID_JSON = "invalid_json"  # il file non è un JSON leggibile
ERR_UNSUPPORTED_VERSION = "unsupported_version"  # creato da un'app più recente
ERR_MISSING_FIELD = "missing_field"
ERR_INVALID_VALUE = "invalid_value"
ERR_DUPLICATE_ID = "duplicate_id"

_ID_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class ProfileError(CodedError):
    """Un profilo non valido. `code` è uno dei codici ERR_*, `detail` dice dove."""


@dataclass(frozen=True)
class FilmProfile:
    """Un profilo pellicola già controllato e pronto all'uso."""

    id: str
    name: str
    manufacturer: str
    process: str
    iso: int | None
    calibrated: bool
    notes: str
    film_gamma: float
    color_matrix: np.ndarray  # 3x3


def profile_from_dict(data: dict) -> FilmProfile:
    """Controlla un profilo (già letto dal JSON) e lo trasforma in FilmProfile."""
    if not isinstance(data, dict):
        raise ProfileError(ERR_INVALID_VALUE, "il profilo deve essere un oggetto JSON")

    version = _field(data, "schema_version")
    if not isinstance(version, int) or version < 1:
        raise ProfileError(ERR_INVALID_VALUE, "schema_version")
    if version > SCHEMA_VERSION:
        raise ProfileError(ERR_UNSUPPORTED_VERSION, f"{version} > {SCHEMA_VERSION}")

    profile_id = _field(data, "id")
    if not isinstance(profile_id, str) or not _ID_PATTERN.match(profile_id):
        raise ProfileError(ERR_INVALID_VALUE, "id (solo minuscole, numeri e trattini)")

    name = _field(data, "name")
    if not isinstance(name, str) or not name.strip():
        raise ProfileError(ERR_INVALID_VALUE, "name")

    process = _field(data, "process")
    if process not in SUPPORTED_PROCESSES:
        raise ProfileError(ERR_INVALID_VALUE, f"process ({', '.join(SUPPORTED_PROCESSES)})")

    iso = data.get("iso")
    if iso is not None and (not isinstance(iso, int) or isinstance(iso, bool) or iso <= 0):
        raise ProfileError(ERR_INVALID_VALUE, "iso")

    calibrated = data.get("calibrated", False)
    if not isinstance(calibrated, bool):
        raise ProfileError(ERR_INVALID_VALUE, "calibrated")

    gamma = _field(_field(data, "inversion"), "film_gamma", prefix="inversion.")
    if not _is_number(gamma) or not GAMMA_RANGE[0] <= gamma <= GAMMA_RANGE[1]:
        raise ProfileError(ERR_INVALID_VALUE, f"inversion.film_gamma {GAMMA_RANGE}")

    matrix = _read_matrix(_field(_field(data, "color"), "matrix", prefix="color."))

    return FilmProfile(
        id=profile_id,
        name=name.strip(),
        manufacturer=str(data.get("manufacturer", "")),
        process=process,
        iso=iso,
        calibrated=calibrated,
        notes=str(data.get("notes", "")),
        film_gamma=float(gamma),
        color_matrix=matrix,
    )


def load_profile(path: str | Path) -> FilmProfile:
    """Legge e controlla un profilo da un file JSON (es. importato con il "+")."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProfileError(ERR_INVALID_JSON, str(error)) from error
    return profile_from_dict(data)


def builtin_profiles() -> dict[str, FilmProfile]:
    """I profili inclusi nell'app (cartella resources/film_profiles), per id."""
    folder = resources.files("camera_oscura") / "resources" / "film_profiles"
    profiles: dict[str, FilmProfile] = {}
    for entry in sorted(folder.iterdir(), key=lambda e: e.name):
        if not entry.name.endswith(".json"):
            continue
        try:
            profile = profile_from_dict(json.loads(entry.read_text(encoding="utf-8")))
        except json.JSONDecodeError as error:
            raise ProfileError(ERR_INVALID_JSON, entry.name) from error
        if profile.id in profiles:
            raise ProfileError(ERR_DUPLICATE_ID, profile.id)
        profiles[profile.id] = profile
    return profiles


def apply_film_color(positive: np.ndarray, profile: FilmProfile) -> np.ndarray:
    """Applica la correzione colore del profilo al positivo (dopo l'inversione).
    Con la matrice identità (nessuna correzione) restituisce l'immagine com'è."""
    if np.allclose(profile.color_matrix, np.eye(3)):
        return positive
    return apply_matrix(positive, profile.color_matrix)


def _field(data, key: str, prefix: str = ""):
    """Prende un campo obbligatorio, o segnala quale manca."""
    if not isinstance(data, dict) or key not in data:
        raise ProfileError(ERR_MISSING_FIELD, prefix + key)
    return data[key]


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _read_matrix(value) -> np.ndarray:
    """Controlla la matrice colore: 3x3 numeri, ogni riga somma a 1."""
    if (
        not isinstance(value, list)
        or len(value) != 3
        or any(not isinstance(row, list) or len(row) != 3 for row in value)
        or any(not _is_number(v) for row in value for v in row)
    ):
        raise ProfileError(ERR_INVALID_VALUE, "color.matrix (servono 3 righe da 3 numeri)")
    matrix = np.array(value, dtype=np.float64)
    if not np.allclose(matrix.sum(axis=1), 1.0, atol=MATRIX_ROW_TOLERANCE):
        raise ProfileError(ERR_INVALID_VALUE, "color.matrix (ogni riga deve sommare a 1)")
    return matrix
