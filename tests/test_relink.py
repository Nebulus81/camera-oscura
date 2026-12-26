"""Ritrovare le scansioni spostate (catalogo, senza interfaccia). Scansioni finte."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from camera_oscura.catalog import relink
from camera_oscura.catalog.catalog import PICK, SIZES, Catalog, CatalogError
from camera_oscura.catalog.relink import BASE_FILE, FLAT, FRAME, search
from camera_oscura.core.roll_batch import ImportSession, import_roll_data


@pytest.fixture
def catalog(tmp_path):
    return Catalog(tmp_path / "app" / "catalog.sqlite")


def _roll(catalog, root: Path) -> int:
    """Due sessioni, ognuna con campo piatto; la prima anche con lo scatto di base."""
    for session, names in (("s1", ("A", "B", "FLAT", "BASE")), ("s2", ("C", "FLAT2"))):
        (root / session).mkdir(parents=True)
        for name in names:
            (root / session / f"{name}.CR3").write_bytes(name.encode() * 50)
    data = import_roll_data(root, [
        ImportSession(root / "s1", root / "s1" / "FLAT.CR3", root / "s1" / "BASE.CR3"),
        ImportSession(root / "s2", root / "s2" / "FLAT2.CR3")], "kodak-gold-200")
    return catalog.add_roll(data, root, "Venice")


def _forget_sizes(catalog, roll_id: int) -> None:
    """Il rullino come lo salvavano le versioni di prima: senza il peso dei file."""
    spec = json.loads(catalog._roll_row(roll_id)[1])
    del spec[SIZES]
    catalog._db.execute("UPDATE rolls SET spec = ? WHERE id = ?", (json.dumps(spec), roll_id))


def test_moved_folder_is_found_and_linked(catalog, tmp_path):
    root = tmp_path / "rullino"
    roll_id = _roll(catalog, root)
    catalog.set_pick(roll_id, "A", PICK)
    shutil.move(root, tmp_path / "altrove" / "Venezia 2026")
    files = catalog.roll_files(roll_id)
    assert len(files) == 6 and not any(f.exists for f in files)
    assert {f.role for f in files} == {FRAME, FLAT, BASE_FILE}

    result = search(tmp_path / "altrove", files)
    assert len(result.found) == 6 and not result.missing and not result.doubtful and result.complete
    assert not result.unchecked
    catalog.relink(roll_id, result.found)
    assert all(f.exists for f in catalog.roll_files(roll_id))
    assert [(f.name, f.pick, f.exists) for f in catalog.frames(roll_id)] == [
        ("A", PICK, True), ("B", "", True), ("C", "", True)]
    spec = catalog.roll_spec(roll_id)  # campo piatto e scatto di base compresi
    assert spec.sessions["s1"].flat.is_file() and spec.sessions["s1"].base_file.is_file()


def test_partial_wrong_and_same_name(catalog, tmp_path):
    """Errori voluti: cartella sbagliata, scansioni trovate in parte, stesso nome ma altra foto."""
    root = tmp_path / "rullino"
    roll_id = _roll(catalog, root)
    place = tmp_path / "nuova"
    shutil.move(root, place)
    files = catalog.roll_files(roll_id)
    (tmp_path / "vuota").mkdir()
    for wrong in (tmp_path / "vuota", tmp_path / "non esiste"):
        result = search(wrong, files)
        assert not result.found and len(result.missing) == 6

    (place / "s1" / "B.CR3").unlink()
    (place / "s2" / "C.CR3").write_bytes(b"un'altra foto con lo stesso nome")
    result = search(place, files)
    assert [f.path.name for f in result.missing] == ["B.CR3"]
    assert [f.path.name for f in result.doubtful] == ["C.CR3"]
    assert len(result.found) == 4
    catalog.relink(roll_id, result.found)
    assert [(f.name, f.exists) for f in catalog.frames(roll_id)] == [("A", True), ("B", False), ("C", False)]


def test_right_size_wins_over_nearer_file(catalog, tmp_path):
    root = tmp_path / "rullino"
    roll_id = _roll(catalog, root)
    place = tmp_path / "foto"
    shutil.move(root, place / "a" / "b" / "rullino")
    (place / "A.CR3").write_bytes(b"altra foto, piu' vicina")
    result = search(place, catalog.roll_files(roll_id))
    found = {f.path.name: p for f, p in result.found.items()}
    assert found["A.CR3"] == place / "a" / "b" / "rullino" / "s1" / "A.CR3" and not result.doubtful


def test_old_roll_without_sizes_is_only_recognised_by_name(catalog, tmp_path):
    root = tmp_path / "rullino"
    roll_id = _roll(catalog, root)
    _forget_sizes(catalog, roll_id)
    shutil.move(root, tmp_path / "nuova")
    result = search(tmp_path / "nuova", catalog.roll_files(roll_id))
    assert len(result.found) == 6 and result.unchecked
    catalog.relink(roll_id, result.found)  # d'ora in poi il peso c'è
    assert all(f.size for f in catalog.roll_files(roll_id))


def test_a_file_already_in_the_roll_is_not_used_twice(catalog, tmp_path):
    root = tmp_path / "rullino"
    roll_id = _roll(catalog, root)
    (root / "s1" / "A.CR3").unlink()
    result = search(root, catalog.roll_files(roll_id))
    assert not result.found and [f.path.name for f in result.missing] == ["A.CR3"]


def test_relink_is_all_or_nothing(catalog, tmp_path):
    root = tmp_path / "rullino"
    roll_id = _roll(catalog, root)
    shutil.move(root, tmp_path / "nuova")
    files = {f.path.name: f for f in catalog.roll_files(roll_id)}
    before = catalog._roll_row(roll_id)
    good = {files["A.CR3"]: tmp_path / "nuova" / "s1" / "A.CR3"}
    for file, place, code in (("B.CR3", tmp_path / "nuova" / "s1" / "A.CR3", "invalid_value"),
                              ("B.CR3", tmp_path / "vuoto" / "B.CR3", "missing_original")):
        with pytest.raises(CatalogError) as error:
            catalog.relink(roll_id, {**good, files[file]: place})
        assert error.value.code == code
        assert catalog._roll_row(roll_id) == before


def test_huge_folder_says_it_was_not_searched_whole(catalog, tmp_path, monkeypatch):
    root = tmp_path / "rullino"
    roll_id = _roll(catalog, root)
    shutil.move(root, tmp_path / "x" / "y" / "z")
    monkeypatch.setattr(relink, "MAX_FOLDERS", 2)
    result = search(tmp_path / "x", catalog.roll_files(roll_id))
    assert not result.complete and len(result.missing) == 6
