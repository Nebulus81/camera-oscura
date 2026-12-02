"""Il rullino nel motore (core/roll_batch.py).

- Il file di dati del rullino (sessioni con campo piatto ed eventuale scatto di base,
  fotogrammi con la scansione scelta) si controlla alla lettura.
- La passata di misura: fotogramma
  sulla scansione NON corretta, base precisa sulla scansione corretta, base di sessione
  (mediana dei fotogrammi oppure dallo scatto di base), analisi del rullino.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core import roll_batch
from camera_oscura.core.film_base_auto import find_base_in_file
from camera_oscura.core.flat_field import apply_flat_field, load_flat_field
from camera_oscura.core.raw_io import load_linear
from camera_oscura.core.roll_analysis import RollAnalysis
from camera_oscura.core.roll_batch import (
    MeasuredRoll,
    RollSpecError,
    folder_roll_spec,
    load_roll_spec,
    measure_roll,
)

ROLL = Path(__file__).parent.parent / "test_data" / "roll"
HAS_ROLL = (ROLL / "session_a" / "scan_02.CR3").exists()
needs_roll = pytest.mark.skipif(not HAS_ROLL, reason="scansioni del rullino non presenti")


def _write(tmp_path: Path, data: dict, files=("s1/A.CR3", "s1/B.CR3", "s1/FLAT.CR3")) -> Path:
    for name in files:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"")
    path = tmp_path / "rullino.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _spec_data(**changes) -> dict:
    data = {
        "schema_version": 1,
        "film_profile": "kodak-gold-200",
        "sessions": {"s1": {"folder": "s1", "flat": "FLAT.CR3"}},
        "frames": [{"session": "s1", "file": "A.CR3"}, {"session": "s1", "file": "B.CR3", "rotation": 3}],
    }
    data.update(changes)
    return data


def test_spec_is_read_with_paths_next_to_the_file(tmp_path):
    spec = load_roll_spec(_write(tmp_path, _spec_data()))
    assert spec.film_profile == "kodak-gold-200"
    assert spec.sessions["s1"].flat == tmp_path / "s1" / "FLAT.CR3"
    assert spec.sessions["s1"].base_file is None
    assert [f.path.name for f in spec.frames] == ["A.CR3", "B.CR3"]
    assert [f.rotation for f in spec.frames] == [0, 3]


@pytest.mark.parametrize("data, code", [
    (_spec_data(schema_version=3), "unsupported_version"),  # la 2 è la più recente
    (_spec_data(frames=[{"session": "s9", "file": "A.CR3"}]), "unknown_session"),
    (_spec_data(frames=[{"session": "s1", "file": "C.CR3"}]), "missing_file"),
    (_spec_data(frames=[{"session": "s1", "file": "A.CR3"}] * 2), "duplicate_frame"),
    (_spec_data(frames=[{"session": "s1", "file": "A.CR3", "rotation": 5}]), "invalid_value"),
    (_spec_data(frames=[{"session": "s1", "file": "FLAT.CR3"}]), "invalid_value"),  # il campo piatto non è un fotogramma
    (_spec_data(frames=[]), "invalid_value"),
    ({"schema_version": 1, "sessions": {}}, "missing_field"),
])
def test_invalid_spec_is_refused(tmp_path, data, code):
    with pytest.raises(RollSpecError) as error:
        load_roll_spec(_write(tmp_path, data))
    assert error.value.code == code


def test_folder_spec_skips_flat_and_base_file(tmp_path):
    for name in ("A.CR3", "B.CR3", "FLAT.CR3", "BASE.CR3", "note.txt"):
        (tmp_path / name).write_bytes(b"")
    spec = folder_roll_spec(tmp_path, flat=tmp_path / "FLAT.CR3", base_file=tmp_path / "BASE.CR3",
                            film_profile="generic-c41")
    assert [f.path.name for f in spec.frames] == ["A.CR3", "B.CR3"]
    (session,) = spec.sessions.values()
    assert session.base_file == tmp_path / "BASE.CR3"


def test_session_without_base_gives_a_clear_error(tmp_path):
    spec = load_roll_spec(_write(tmp_path, _spec_data()))
    measured = MeasuredRoll(spec, {}, {}, {"s1": ["auto_not_found"]}, RollAnalysis(None, None, ()))
    with pytest.raises(RollSpecError) as error:
        measured.scan_for(spec.frames[0])
    assert error.value.code == "no_session_base"


def _spec_in_tmp(tmp_path: Path, data: dict) -> Path:
    """Il file del rullino in una cartella temporanea, con le cartelle delle sessioni
    assolute (nessun file scritto nella cartella delle scansioni)."""
    for session in data["sessions"].values():
        session["folder"] = str(ROLL / session["folder"])
    path = tmp_path / "rullino.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@needs_roll
def test_measure_two_frames(tmp_path):
    data = {
        "schema_version": 1, "film_profile": "kodak-gold-200",
        "sessions": {"session_a": {"folder": "session_a", "flat": "scan_06.CR3"}},
        "frames": [{"session": "session_a", "file": "scan_03.CR3"},
                   {"session": "session_a", "file": "scan_04.CR3"}],
    }
    measured = measure_roll(load_roll_spec(_spec_in_tmp(tmp_path, data)), progress=None)
    assert set(measured.frames) == {"scan_03", "scan_04"}
    assert all(m.detection.found for m in measured.frames.values())
    # Base di sessione = mediana delle basi dei fotogrammi
    bases = np.array([m.base.rgb for m in measured.frames.values()])
    assert np.allclose(measured.session_bases["session_a"].rgb, np.median(bases, axis=0))
    assert measured.roll.levels is not None and set(measured.roll.used) == {"scan_03", "scan_04"}
    scan = measured.scan_for(measured.frames["scan_03"].spec)
    assert scan.base == measured.session_bases["session_a"]
    assert scan.roll is measured.roll and scan.flat is not None
    assert scan.pixels.shape[0] > 3000  # piena risoluzione per l'export


def test_unreadable_and_missing_scans_do_not_stop_the_roll(tmp_path):
    """ERRORE VOLUTO: un RAW illeggibile e uno sparito dopo
    l'import non fermano la misura: restano senza misure, con il loro codice."""
    (tmp_path / "s1").mkdir()
    (tmp_path / "s1" / "A.CR3").write_bytes(b"non un RAW")
    data = _spec_data(sessions={"s1": {"folder": "s1"}})  # B.CR3 non c'è
    with pytest.raises(RollSpecError):  # il comando del rullino resta severo
        roll_batch.roll_spec_from_dict(data, tmp_path)
    spec = roll_batch.roll_spec_from_dict(data, tmp_path, missing_frames_ok=True)
    measured = measure_roll(spec, progress=None)
    assert {n: m.error for n, m in measured.frames.items()} == {"A": "scan_unreadable", "B": "scan_missing"}
    assert measured.roll.used == () and "s1" not in measured.session_bases
    with pytest.raises(RollSpecError) as error:
        measured.scan_for(spec.frames[1])
    assert error.value.code == "scan_missing"


@needs_roll
def test_bad_scan_among_real_frames(tmp_path):
    """Due fotogrammi veri e uno illeggibile in un'altra sessione: i veri si misurano come
    sempre e sono gli unici nell'analisi del rullino."""
    (tmp_path / "rotti").mkdir()
    (tmp_path / "rotti" / "X.CR3").write_bytes(b"rotto")
    data = {
        "schema_version": 1, "film_profile": "kodak-gold-200",
        "sessions": {"s1": {"folder": str(ROLL / "session_a"), "flat": "scan_06.CR3"},
                     "rotti": {"folder": "rotti"}},
        "frames": [{"session": "s1", "file": "scan_03.CR3"}, {"session": "rotti", "file": "X.CR3"},
                   {"session": "s1", "file": "scan_04.CR3"}],
    }
    measured = measure_roll(roll_batch.roll_spec_from_dict(data, tmp_path), progress=None)
    assert measured.frames["X"].error == "scan_unreadable" and measured.frames["X"].detection is None
    assert set(measured.roll.used) == {"scan_03", "scan_04"}
    assert measured.roll.levels is not None


@needs_roll
def test_session_base_from_base_file(tmp_path):
    """Una sessione con lo scatto di base: la base viene dallo scatto di pellicola vuota scan_20 (find_base_in_file
    sulla scansione corretta dal campo piatto), non dalla mediana dei fotogrammi."""
    data = {
        "schema_version": 1, "film_profile": "kodak-gold-200",
        "sessions": {"session_c": {"folder": "session_c", "flat": "scan_14.CR3",
                                         "base_file": "scan_20.CR3"}},
        "frames": [{"session": "session_c", "file": "scan_16.CR3"}],
    }
    measured = measure_roll(load_roll_spec(_spec_in_tmp(tmp_path, data)), progress=None)
    s3 = ROLL / "session_c"
    image = load_linear(s3 / "scan_20.CR3", half_size=True)
    expected = find_base_in_file(apply_flat_field(image.pixels, load_flat_field(s3 / "scan_14.CR3")),
                                 image.info.xyz_to_camera).base
    assert np.allclose(measured.session_bases["session_c"].rgb, expected.rgb)
    assert measured.base_warnings["session_c"] == []
