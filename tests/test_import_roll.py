"""Parte senza Qt: file del rullino dalla finestra Importa e miniature del provino."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from PIL import Image

from camera_oscura.catalog.catalog import Catalog
from camera_oscura.catalog.thumbnails import THUMB_LONG_SIDE, ImportCancelled, build_thumbnails
from camera_oscura.core.flat_field import WARN_NOT_BLANK, load_flat_field
from camera_oscura.core.roll_batch import (
    ImportSession, RollSpecError, find_sessions, import_roll_data, measure_roll, roll_spec_from_dict,
)

ROLL = Path(__file__).parent.parent / "test_data" / "roll" / "session_a"


def _files(folder: Path, *names: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(b"x")
    return folder


@pytest.mark.parametrize("failures, ok", [(2, True), (3, False)])
def test_thumbnail_json_write_retries(tmp_path, monkeypatch, failures, ok):
    """ERRORE VOLUTO: file tenuto aperto per un attimo da un
    antivirus (PermissionError): si riprova fino a 3 volte, poi l'errore passa."""
    from camera_oscura.catalog import thumbnails
    from camera_oscura.catalog.thumbnails import FrameInfo, ThumbnailStore

    monkeypatch.setattr(thumbnails, "WRITE_RETRY_SECONDS", 0)
    real_replace, calls = Path.replace, []

    def flaky(self, target):
        calls.append(target)
        if len(calls) <= failures:
            raise PermissionError("in uso")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", flaky)
    store, info = ThumbnailStore(tmp_path), FrameInfo(True, True, ("frame_cut",))
    if ok:
        store.write_frame(1, "A", info)
        assert store.frame_info(1, "A") == info and len(calls) == 3
    else:
        with pytest.raises(PermissionError):
            store.write_frame(1, "A", info)


@pytest.mark.parametrize("failures, ok", [(2, True), (3, False)])
def test_thumbnail_image_write_retries(tmp_path, monkeypatch, failures, ok):
    """ERRORE VOLUTO: anche il JPEG della miniatura, se un antivirus
    lo tiene aperto per un attimo (PermissionError), si riprova fino a 3 volte come i JSON."""
    import numpy as np

    from camera_oscura.catalog import thumbnails
    from camera_oscura.catalog.thumbnails import ThumbnailStore, thumbnail_from_rendered

    monkeypatch.setattr(thumbnails, "WRITE_RETRY_SECONDS", 0)
    real_replace, calls = Path.replace, []

    def flaky(self, target):
        calls.append(target)
        if len(calls) <= failures:
            raise PermissionError("in uso")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", flaky)
    store = ThumbnailStore(tmp_path)
    pixels = np.full((40, 60, 3), 0.18, np.float32)
    if ok:
        thumbnail_from_rendered(pixels, None, store, 1, "A")
        assert store.image_path(1, "A").is_file() and len(calls) == 3
    else:
        with pytest.raises(PermissionError):
            thumbnail_from_rendered(pixels, None, store, 1, "A")


def test_remeasure_promote_retries_a_locked_folder(tmp_path, monkeypatch):
    """ERRORE VOLUTO: alla fine di una rimisura la
    cartella nuova delle miniature prende il posto della vecchia; se un antivirus tiene aperto
    un file per un attimo (PermissionError) si riprova, invece di far fallire la rimisura e
    lasciare il rullino senza misure nuove."""
    from camera_oscura.catalog import thumbnails
    from camera_oscura.catalog.thumbnails import RollInfo, ThumbnailStore

    store = ThumbnailStore(tmp_path)
    store.write_roll(1, RollInfo(1, 0, ("vecchia",)))
    store.write_roll(store.staging_id(1), RollInfo(1, 1, ("nuova",)))
    monkeypatch.setattr(thumbnails, "WRITE_RETRY_SECONDS", 0)
    real_replace, calls = Path.replace, []

    def flaky(self, target):
        calls.append(target)
        if len(calls) in (1, 3):  # una volta per ciascuna delle due rinomine
            raise PermissionError("in uso")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", flaky)
    store.promote(1)
    assert store.roll_info(1).warnings == ("nuova",) and len(calls) == 4
    assert not (tmp_path / "1.new").exists() and not (tmp_path / "1.old").exists()


def test_find_sessions(tmp_path):
    """Sessioni = la cartella stessa (se ha RAW) e le sottocartelle dirette con dei RAW."""
    _files(tmp_path / "s2", "C.CR3")
    _files(tmp_path / "s1", "A.cr3", "note.txt")
    _files(tmp_path / "vuota", "note.txt")
    assert find_sessions(tmp_path) == [tmp_path / "s1", tmp_path / "s2"]
    _files(tmp_path, "Z.RAF")
    assert find_sessions(tmp_path) == [tmp_path, tmp_path / "s1", tmp_path / "s2"]


def test_flat_and_base_are_not_frames(tmp_path):
    """Campo piatto e scatto di base scelti NON entrano tra i fotogrammi."""
    s1 = _files(tmp_path / "s1", "A.CR3", "B.CR3", "FLAT.CR3", "BASE.CR3")
    s2 = _files(tmp_path / "s2", "C.CR3", "FLAT2.CR3")
    data = import_roll_data(tmp_path, [ImportSession(s1, s1 / "FLAT.CR3", s1 / "BASE.CR3"),
                                       ImportSession(s2, s2 / "FLAT2.CR3")], "kodak-gold-200", " AE-1 ")
    assert [f["file"] for f in data["frames"]] == ["A.CR3", "B.CR3", "C.CR3"]
    assert data["sessions"] == {"s1": {"folder": "s1", "flat": "FLAT.CR3", "base_file": "BASE.CR3"},
                                "s2": {"folder": "s2", "flat": "FLAT2.CR3"}}
    assert data["metadata"] == {"camera": "AE-1"}
    # La rotazione parte da 0 (si imposta in Sviluppo): nessun campo
    assert all("rotation" not in f for f in data["frames"])
    spec = roll_spec_from_dict(data, tmp_path)  # il formato è quello del comando del rullino
    assert [f.name for f in spec.frames] == ["A", "B", "C"]
    assert spec.sessions["s1"].flat == s1 / "FLAT.CR3" and spec.sessions["s1"].base_file == s1 / "BASE.CR3"


def test_import_roll_data_other_cases(tmp_path):
    root = _files(tmp_path / "rullino", "A.CR3")
    outside = _files(tmp_path / "altrove" / "rullino", "B.CR3")  # stesso nome di cartella
    data = import_roll_data(root, [ImportSession(root), ImportSession(outside)], "generic-c41")
    assert data["sessions"] == {"rullino": {"folder": "."}, "rullino_": {"folder": str(outside)}}
    assert "metadata" not in data  # fotocamera vuota: non scritta
    assert len(roll_spec_from_dict(data, root).frames) == 2
    with pytest.raises(RollSpecError):  # campo piatto e base sullo stesso file
        import_roll_data(root, [ImportSession(root, root / "A.CR3", root / "A.CR3")], "generic-c41")
    # pose del rullino: 24 o 36, facoltative
    data = import_roll_data(root, [ImportSession(root)], "generic-c41", exposures=24)
    assert data["exposures"] == 24 and roll_spec_from_dict(data, root)
    for wrong in (12, True, "36"):
        with pytest.raises(RollSpecError):
            roll_spec_from_dict({**data, "exposures": wrong}, root)


def test_catalog_has_thumbnail_store(tmp_path):
    with Catalog(tmp_path / "catalog.sqlite") as catalog:
        assert catalog.thumbnails.folder == tmp_path / "catalog_previews" / "thumbnails"


SESSION_2 = ROLL.parent / "session_b"


@pytest.mark.skipif(not (SESSION_2 / "scan_10.CR3").exists(), reason="scansioni del rullino non presenti")
def test_photo_chosen_as_flat_field_is_not_used(tmp_path):
    """Errore possibile: in una sessione era stato scelto come campo
    piatto scan_10 (un fotogramma): bande e dominanti su tutta la sessione. Ora l'avviso
    flat_not_blank e il campo piatto non si usa; i campi piatti veri restano buoni."""
    for real in (ROLL / "scan_06.CR3", SESSION_2 / "scan_09.CR3"):
        flat = load_flat_field(real)
        assert flat.warnings() == [] and flat.texture < 0.05
    photo = load_flat_field(SESSION_2 / "scan_10.CR3")
    assert WARN_NOT_BLANK in photo.warnings() and photo.texture > 0.2

    data = import_roll_data(SESSION_2, [ImportSession(SESSION_2, SESSION_2 / "scan_10.CR3")], "kodak-gold-200")
    data["frames"] = [f for f in data["frames"] if f["file"] == "scan_07.CR3"]
    with Catalog(tmp_path / "catalog.sqlite") as catalog:
        roll_id = catalog.add_roll(data, SESSION_2, "prova")
        settings = {f.name: catalog.frame_settings(roll_id, f.name) for f in catalog.frames(roll_id)}
        info = build_thumbnails(catalog.roll_spec(roll_id), settings, catalog.thumbnails, roll_id)
        assert WARN_NOT_BLANK in info.warnings
        frame = catalog.thumbnails.frame_info(roll_id, "scan_07")
        assert WARN_NOT_BLANK in frame.warnings and frame.found and not frame.error
    measured = measure_roll(roll_spec_from_dict(data, SESSION_2), progress=None)
    assert measured.flats == {} and WARN_NOT_BLANK in measured.flat_warnings["session_b"]


@pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
def test_build_thumbnails_real_roll(tmp_path):
    """Due fotogrammi veri con campo piatto: miniature e informazioni, originali intatti."""
    originals = [ROLL / n for n in ("scan_03.CR3", "scan_04.CR3", "scan_06.CR3")]
    before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in originals]
    data = import_roll_data(ROLL, [ImportSession(ROLL, ROLL / "scan_06.CR3")], "kodak-gold-200")
    data["frames"] = [f for f in data["frames"] if f["file"] in ("scan_03.CR3", "scan_04.CR3")]
    with Catalog(tmp_path / "catalog.sqlite") as catalog:
        roll_id = catalog.add_roll(data, ROLL, "prova")
        settings = {f.name: catalog.frame_settings(roll_id, f.name) for f in catalog.frames(roll_id)}
        steps = []
        info = build_thumbnails(catalog.roll_spec(roll_id), settings, catalog.thumbnails, roll_id,
                                progress=lambda done, total, name: steps.append((done, total)))
        assert steps[-1] == (4, 4) and len(steps) == 4
        assert (info.frames, info.used) == (2, 2)
        assert catalog.thumbnails.roll_info(roll_id) == info
        for name in ("scan_03", "scan_04"):
            frame = catalog.thumbnails.frame_info(roll_id, name)
            assert frame.found and frame.in_analysis and not frame.error
            assert frame.recoverable_percent is not None
            with Image.open(catalog.thumbnails.image_path(roll_id, name)) as image:
                assert max(image.size) == THUMB_LONG_SIDE
                assert image.width > image.height  # solo il fotogramma, in orizzontale
        with pytest.raises(ImportCancelled):
            build_thumbnails(catalog.roll_spec(roll_id), settings, catalog.thumbnails, roll_id,
                             cancelled=lambda: True)
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in originals] == before


def test_import_takes_only_raw_files(tmp_path):
    """Importa prende solo i RAW; JPEG, XMP e altri file accanto non diventano fotogrammi."""
    folder = _files(tmp_path / "s1", "A.CR3", "A.xmp", "A.JPG", "b.jpeg", "C.DNG", "note.txt")
    data = import_roll_data(tmp_path / "s1", [ImportSession(folder)], "kodak-gold-200")
    assert sorted(f["file"] for f in data["frames"]) == ["A.CR3", "C.DNG"]


@pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
def test_dng_that_is_not_a_scan_never_stops_the_roll(tmp_path):
    """ERRORE VOLUTO: un DNG esportato (positivo, già sviluppato) e un DNG rovinato nel
    rullino: l'import va avanti, nessuna eccezione; il fotogramma vero resta misurato."""
    import numpy as np

    from camera_oscura.core.color import XYZ_D50_TO_PROPHOTO
    from camera_oscura.core.export.dng import ILLUMINANT_D50, DngColor, write_linear_dng

    folder = tmp_path / "s1"
    folder.mkdir()
    (folder / "scan_03.CR3").write_bytes((ROLL / "scan_03.CR3").read_bytes())
    ramp = np.linspace(0.05, 0.9, 300 * 200 * 3, dtype=np.float32).reshape(200, 300, 3)
    write_linear_dng(folder / "EXPORT.DNG", ramp, DngColor(XYZ_D50_TO_PROPHOTO, ILLUMINANT_D50, (1, 1, 1)))
    (folder / "BROKEN.DNG").write_bytes(b"II*\x00not a dng at all")
    data = import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200")
    assert len(data["frames"]) == 3
    with Catalog(tmp_path / "catalog.sqlite") as catalog:
        roll_id = catalog.add_roll(data, folder, "misto")
        settings = {f.name: catalog.frame_settings(roll_id, f.name) for f in catalog.frames(roll_id)}
        info = build_thumbnails(catalog.roll_spec(roll_id), settings, catalog.thumbnails, roll_id)
        assert info.frames == 3
        assert catalog.thumbnails.frame_info(roll_id, "BROKEN").error == "scan_unreadable"
        assert catalog.thumbnails.frame_info(roll_id, "EXPORT") is not None  # misurato o con errore, mai un crash
        assert catalog.thumbnails.frame_info(roll_id, "scan_03").found
