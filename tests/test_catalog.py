"""Il catalogo SQLite (catalog/catalog.py) e le anteprime in cache (catalog/previews.py).

Le scansioni qui sono file finti (byte qualsiasi): il catalogo non legge mai i pixel. La
prova con un RAW vero (originale intatto anche generando l'anteprima) è in fondo.
"""

import hashlib
import json
import os
import sqlite3
from pathlib import Path

import numpy as np
import pytest

from camera_oscura.catalog import catalog as cat
from camera_oscura.catalog import previews as pv
from camera_oscura.catalog.thumbnails import RollInfo
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.geometry import GeometrySettings, ManualCrop
from camera_oscura.core.render import Settings
from camera_oscura.core.roll_batch import RollSpecError
from camera_oscura.core.settings_io import SettingsError


def _roll_folder(tmp_path: Path) -> tuple[dict, Path]:
    """Un rullino finto: una sessione con campo piatto, due fotogrammi."""
    root = tmp_path / "scansioni"
    (root / "s1").mkdir(parents=True)
    for name in ("FLAT.CR3", "A.CR3", "B.CR3"):
        (root / "s1" / name).write_bytes(name.encode() * 1000)
    data = {"schema_version": 1, "film_profile": "kodak-gold-200",
            "sessions": {"s1": {"folder": "s1", "flat": "FLAT.CR3"}},
            "frames": [{"session": "s1", "file": "A.CR3", "label": "1A"},
                       {"session": "s1", "file": "B.CR3", "rotation": 3}],
            "metadata": {"iso": 200}}
    return data, root


def _hashes(folder: Path) -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.rglob("*"))
            if p.is_file()}


@pytest.fixture
def catalog(tmp_path):
    with cat.Catalog(tmp_path / "catalogo" / "camera_oscura.db") as c:
        yield c


# --------------------------------------------------------------------------- rullini
def test_add_roll_and_rebuild_spec(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root, name="Gold 200")
    spec = catalog.roll_spec(roll_id)
    assert spec.film_profile == "kodak-gold-200"
    assert [f.name for f in spec.frames] == ["A", "B"]
    assert spec.sessions["s1"].flat == root / "s1" / "FLAT.CR3"
    assert spec.frames[1].rotation == 3
    assert spec.metadata.iso == 200
    assert [r.name for r in catalog.rolls()] == ["Gold 200"]


def test_paths_stored_as_in_roll_file(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root)
    assert catalog.roll_data(roll_id)["sessions"]["s1"]["folder"] == "s1"  # resta relativo
    absolute = json.loads(json.dumps(data))
    absolute["sessions"]["s1"]["folder"] = str(root / "s1")
    other = catalog.add_roll(absolute, tmp_path / "altrove")
    assert catalog.roll_data(other)["sessions"]["s1"]["folder"] == str(root / "s1")
    assert catalog.frames(other)[0].path == root / "s1" / "A.CR3"


def test_import_roll_file(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    path = root / "rullino.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    roll_id = catalog.import_roll_file(path)
    assert catalog.roll_spec(roll_id).frames[0].path == root / "s1" / "A.CR3"
    assert catalog.rolls()[0].name == "rullino"


def test_invalid_roll_rejected_with_code(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    data["film_profile"] = "portra-400"
    with pytest.raises(RollSpecError) as info:
        catalog.add_roll(data, root)
    assert info.value.code == "unknown_profile"
    assert catalog.rolls() == []


# --------------------------------------------------------------------------- file mancanti
def test_missing_original_never_blocks(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root)
    (root / "s1" / "B.CR3").unlink()
    frames = catalog.frames(roll_id)  # nessun errore
    assert [(f.name, f.exists) for f in frames] == [("A", True), ("B", False)]
    catalog.set_pick(roll_id, "B", cat.REJECT)  # stati e impostazioni si toccano lo stesso
    assert catalog.frames(roll_id)[1].pick == cat.REJECT
    with pytest.raises(cat.CatalogError) as info:
        catalog.original(roll_id, "B")
    assert info.value.code == cat.ERR_MISSING_ORIGINAL
    assert catalog.original(roll_id, "A") == root / "s1" / "A.CR3"
    # Il rullino resta misurabile: la scansione mancante la segna measure_roll
    assert [f.name for f in catalog.roll_spec(roll_id).frames] == ["A", "B"]
    (root / "s1" / "FLAT.CR3").unlink()  # un campo piatto mancante invece sì: tutta la sessione
    with pytest.raises(RollSpecError) as info:
        catalog.roll_spec(roll_id)
    assert info.value.code == "missing_file"


def test_unknown_roll_or_frame(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root)
    for call in (lambda: catalog.frames(999), lambda: catalog.set_pick(roll_id, "Z", cat.PICK),
                 lambda: catalog.frame_settings(roll_id, "Z")):
        with pytest.raises(cat.CatalogError) as info:
            call()
        assert info.value.code == cat.ERR_NOT_FOUND


# --------------------------------------------------------------------------- stati e impostazioni
def test_pick_states(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root)
    assert catalog.frames(roll_id)[0].pick == cat.UNFLAGGED
    catalog.set_pick(roll_id, "A", cat.PICK)
    assert catalog.frames(roll_id)[0].pick == cat.PICK
    with pytest.raises(cat.CatalogError) as info:
        catalog.set_pick(roll_id, "A", "maybe")
    assert info.value.code == cat.ERR_INVALID_VALUE


def test_default_settings_follow_roll_rotation(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root)
    settings = catalog.frame_settings(roll_id, "B")
    assert settings.profile.id == "kodak-gold-200"
    assert settings.geometry == GeometrySettings(rotation=3)  # come cli.export_frame
    assert catalog.frames(roll_id)[1].has_settings is False


def test_settings_saved_and_reloaded(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    path = tmp_path / "catalogo" / "camera_oscura.db"
    roll_id = catalog.add_roll(data, root)
    settings = Settings(builtin_profiles()["kodak-gold-200"], adjustments={"exposure": 0.7},
                        geometry=GeometrySettings(rotation=1, flip=True), frame_only=False)
    catalog.set_frame_settings(roll_id, "A", settings)
    catalog.close()
    with cat.Catalog(path) as again:
        back = again.frame_settings(roll_id, "A")
        assert back.adjustments["exposure"] == 0.7 and back.frame_only is False
        assert back.geometry == settings.geometry
        # La rotazione ha una sola sede: il fotogramma nel file del rullino
        assert again.roll_spec(roll_id).frames[0].rotation == 1
        assert again.roll_data(roll_id)["frames"][0]["rotation"] == 1
        assert again.frames(roll_id)[0].has_settings is True


def test_broken_stored_settings_give_code(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root)
    catalog.set_frame_settings(roll_id, "A", Settings(builtin_profiles()["generic-c41"]))
    stored = json.loads(catalog._db.execute("SELECT settings FROM frames WHERE name='A'").fetchone()[0])
    stored["adjustments"]["clarity"] = 5  # cursore non più nel registro
    catalog._db.execute("UPDATE frames SET settings=? WHERE name='A'", (json.dumps(stored),))
    with pytest.raises(SettingsError) as info:
        catalog.frame_settings(roll_id, "A")
    assert info.value.code == "unknown_parameter"


@pytest.mark.parametrize("stored, code", [
    ('{"schema_version": 1, "film_profile": "generic-c41", "adjustments": {"exposure": 9}}', "invalid_value"),
    ('{"schema_version": 1, "film_profile": "portra-400"}', "unknown_profile"),
    ('{"schema_version": 1, "film_pro', "invalid_value"),  # JSON a metà
    ('[1, 2]', "invalid_value"),
])
def test_unreadable_settings_and_fallback(catalog, tmp_path, stored, code):
    """ERRORI VOLUTI: impostazioni fuori intervallo, profilo cancellato, JSON
    rovinato. Senza `fallback` il codice; con `fallback` (misure e miniature) quelle di
    partenza; la riga salvata non cambia mai."""
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root)
    catalog._db.execute("UPDATE frames SET settings=? WHERE name='B'", (stored,))
    with pytest.raises(SettingsError) as info:
        catalog.frame_settings(roll_id, "B")
    assert info.value.code == code
    fallback = catalog.frame_settings(roll_id, "B", fallback=True)
    assert fallback.profile.id == "kodak-gold-200" and fallback.geometry.rotation == 3
    assert catalog._db.execute("SELECT settings FROM frames WHERE name='B'").fetchone()[0] == stored


def test_roll_with_deleted_film_profile(catalog, tmp_path):
    """ERRORE VOLUTO: profilo del rullino tolto (versione futura o file a mano): codice
    `unknown_profile`, non un KeyError; con `fallback` il primo profilo incorporato."""
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root)
    spec = catalog.roll_data(roll_id)
    spec["film_profile"] = "portra-400"
    catalog._db.execute("UPDATE rolls SET spec=? WHERE id=?", (json.dumps(spec), roll_id))
    with pytest.raises(SettingsError) as info:
        catalog.frame_settings(roll_id, "A")
    assert info.value.code == "unknown_profile"
    assert catalog.frame_settings(roll_id, "A", fallback=True).profile.id in builtin_profiles()


def test_film_profile_and_metadata_for_the_whole_roll(catalog, tmp_path):
    """Il profilo pellicola cambia nel file del rullino e in tutte le
    impostazioni salvate, il resto resta; i dati del rullino si controllano prima di salvarli."""
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root)
    catalog.set_frame_settings(roll_id, "A", Settings(builtin_profiles()["kodak-gold-200"],
                                                      adjustments={"exposure": 0.5}))
    catalog.set_film_profile(roll_id, "generic-c41")
    assert catalog.roll_data(roll_id)["film_profile"] == "generic-c41"
    a, b = catalog.frame_settings(roll_id, "A"), catalog.frame_settings(roll_id, "B")
    assert a.profile.id == b.profile.id == "generic-c41" and a.adjustments["exposure"] == 0.5
    assert b.geometry.rotation == 3
    with pytest.raises(cat.CatalogError):
        catalog.set_film_profile(roll_id, "portra-400")
    # ERRORE VOLUTO: un fotogramma con impostazioni rovinate non blocca il
    # cambio del rullino e resta com'era
    for broken in ('{"schema_version": 1, "film_pro', '[1, 2]'):
        catalog._db.execute("UPDATE frames SET settings=? WHERE name='B'", (broken,))
        catalog.set_film_profile(roll_id, "kodak-gold-200")
        assert catalog.roll_data(roll_id)["film_profile"] == "kodak-gold-200"
        assert catalog.frame_settings(roll_id, "A").profile.id == "kodak-gold-200"
        assert catalog._db.execute("SELECT settings FROM frames WHERE name='B'").fetchone()[0] == broken
        catalog.set_film_profile(roll_id, "generic-c41")
    catalog._db.execute("UPDATE frames SET settings=NULL WHERE name='B'")
    catalog.set_roll_metadata(roll_id, {"camera": "Canon AE-1", "iso": 400, "place": ""})
    assert catalog.roll_data(roll_id)["metadata"] == {"camera": "Canon AE-1", "iso": 400}
    assert catalog.roll_spec(roll_id).metadata.iso == 400
    from camera_oscura.core.export.metadata import MetadataError
    with pytest.raises(MetadataError):
        catalog.set_roll_metadata(roll_id, {"iso": 0})
    assert catalog.roll_data(roll_id)["metadata"]["iso"] == 400  # nulla salvato


# --------------------------------------------------------------------------- versione dello schema
def test_unknown_schema_version_rejected(tmp_path):
    path = tmp_path / "c.db"
    cat.Catalog(path).close()
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA user_version = {cat.SCHEMA_VERSION + 1}")
    db.commit()
    db.close()
    with pytest.raises(cat.CatalogError) as info:
        cat.Catalog(path)
    assert info.value.code == cat.ERR_UNSUPPORTED_VERSION


def test_foreign_database_rejected(tmp_path):
    path = tmp_path / "altro.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE x (y)")
    db.commit()
    db.close()
    with pytest.raises(cat.CatalogError) as info:
        cat.Catalog(path)
    assert info.value.code == cat.ERR_INVALID_CATALOG
    not_sqlite = tmp_path / "testo.db"
    not_sqlite.write_text("ciao")
    with pytest.raises(cat.CatalogError) as info:
        cat.Catalog(not_sqlite)
    assert info.value.code == cat.ERR_INVALID_CATALOG


# --------------------------------------------------------------------------- anteprime
def _fake_preview(calls: list):
    def make():
        calls.append(1)
        return pv.PreviewImage(np.full((4, 6, 3), 0.25 * len(calls), np.float32), 1.5)
    return make


def test_preview_cached_and_reused(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    original = root / "s1" / "A.CR3"
    settings = Settings(builtin_profiles()["kodak-gold-200"])
    calls = []
    first = catalog.previews.preview(original, settings, _fake_preview(calls))
    second = catalog.previews.preview(original, settings, _fake_preview(calls))
    assert len(calls) == 1
    np.testing.assert_array_equal(first.pixels, second.pixels)
    assert second.baseline_exposure == 1.5
    # Le anteprime stanno accanto al catalogo, mai accanto agli originali
    assert catalog.previews.folder.parent == tmp_path / "catalogo"


def test_preview_keeps_highlights_and_old_cache_is_regenerated(catalog, tmp_path):
    """Le luci della conversione (Converted.highlights) si salvano con l'anteprima;
    un file di cache senza le luci si rifà, non si legge a metà."""
    data, root = _roll_folder(tmp_path)
    original = root / "s1" / "A.CR3"
    settings = Settings(builtin_profiles()["kodak-gold-200"])
    lights = pv.HighlightStats(5.3, 0.003, 2)
    calls = []

    def make():
        calls.append(1)
        return pv.PreviewImage(np.full((4, 6, 3), 0.25, np.float32), 1.5, lights)
    assert catalog.previews.preview(original, settings, make).highlights == lights
    assert catalog.previews.preview(original, settings, make).highlights == lights and len(calls) == 1
    (path,) = catalog.previews.folder.glob("*.npz")
    np.savez(path, pixels=np.zeros((4, 6, 3), np.float16), baseline_exposure=np.float64(1.5))  # formato vecchio, senza luci
    assert catalog.previews.preview(original, settings, make).highlights == lights and len(calls) == 2


def test_preview_key_changes(tmp_path):
    data, root = _roll_folder(tmp_path)
    original = root / "s1" / "A.CR3"
    film = builtin_profiles()["kodak-gold-200"]
    settings = Settings(film)
    key = pv.preview_key(original, settings, app_version="0.1.0")
    assert key == pv.preview_key(original, settings, app_version="0.1.0")
    # Cursori di sviluppo: si applicano dopo, a ogni movimento -> stessa anteprima
    assert key == pv.preview_key(original, Settings(film, adjustments={"exposure": 1.0}), "0.1.0")
    changed = [
        pv.preview_key(original, Settings(film, geometry=GeometrySettings(rotation=1)), "0.1.0"),
        pv.preview_key(original, Settings(film, use_flat_field=False), "0.1.0"),
        pv.preview_key(original, Settings(builtin_profiles()["generic-c41"]), "0.1.0"),
        pv.preview_key(original, settings, "0.2.0"),  # versione dell'app
        pv.preview_key(original, settings, "0.1.0", inputs={"roll_levels": [1, 2]}),
        pv.preview_key(root / "s1" / "B.CR3", settings, "0.1.0"),  # altro file
    ]
    assert key not in changed and len(set(changed)) == len(changed)
    # Stesso percorso, file cambiato (dimensione o data di modifica)
    stat = original.stat()
    os.utime(original, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
    assert pv.preview_key(original, settings, "0.1.0") != key
    newer = pv.preview_key(original, settings, "0.1.0")
    with original.open("ab") as f:
        f.write(b"x")
    os.utime(original, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))  # stessa data, altra dimensione
    assert pv.preview_key(original, settings, "0.1.0") != newer


def test_stale_preview_regenerated_and_removed(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    original = root / "s1" / "A.CR3"
    film = builtin_profiles()["kodak-gold-200"]
    calls = []
    catalog.previews.preview(original, Settings(film), _fake_preview(calls))
    second = catalog.previews.preview(original, Settings(film, geometry=GeometrySettings(flip=True)),
                                      _fake_preview(calls))
    assert len(calls) == 2 and second.pixels[0, 0, 0] == 0.5
    # Ne resta una sola per originale: la vecchia non si può più usare per sbaglio
    assert len(list(catalog.previews.folder.iterdir())) == 1


def test_preview_of_missing_original(catalog, tmp_path):
    with pytest.raises(cat.CatalogError) as info:
        catalog.previews.preview(tmp_path / "manca.CR3", Settings(builtin_profiles()["generic-c41"]),
                                 _fake_preview([]))
    assert info.value.code == cat.ERR_MISSING_ORIGINAL


def test_broken_cache_file_regenerated(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    original = root / "s1" / "A.CR3"
    settings = Settings(builtin_profiles()["kodak-gold-200"])
    calls = []
    catalog.previews.preview(original, settings, _fake_preview(calls))
    for f in catalog.previews.folder.iterdir():
        f.write_bytes(b"rovinato")
    catalog.previews.preview(original, settings, _fake_preview(calls))
    assert len(calls) == 2


def test_originals_untouched_by_catalog_and_previews(tmp_path):
    data, root = _roll_folder(tmp_path)
    before = _hashes(root)
    with cat.Catalog(tmp_path / "catalogo" / "c.db") as c:
        roll_id = c.add_roll(data, root)
        c.set_pick(roll_id, "A", cat.PICK)
        c.set_frame_settings(roll_id, "B", c.frame_settings(roll_id, "B"))
        c.previews.preview(root / "s1" / "A.CR3", c.frame_settings(roll_id, "A"), _fake_preview([]))
    with cat.Catalog(tmp_path / "catalogo" / "c.db") as c:  # riapertura
        c.frames(roll_id)
    assert _hashes(root) == before  # nessun file cambiato, nessun file nuovo


# --------------------------------------------------------------------------- RAW vero
ROLL = Path(__file__).parent.parent / "test_data" / "roll" / "session_a"


@pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
def test_real_raw_untouched_and_preview_matches_engine(tmp_path):
    """Apertura del catalogo e anteprima di un RAW vero: originale identico (hash) e nessun
    file nuovo nella sua cartella; l'anteprima è la conversione del motore sulla scansione ridotta."""
    from camera_oscura.core.film_base_auto import find_base_auto
    from camera_oscura.core.geometry import detect_frame
    from camera_oscura.core.raw_io import load_linear
    from camera_oscura.core.render import DEST_PREVIEW, Scan, convert
    from camera_oscura.core.export.files import resize_long_side

    names_before = sorted(p.name for p in ROLL.iterdir())
    original = ROLL / "scan_03.CR3"
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    stat = original.stat()
    data = {"schema_version": 1, "film_profile": "kodak-gold-200",
            "sessions": {"s1": {"folder": str(ROLL)}}, "frames": [{"session": "s1", "file": "scan_03.CR3"}]}
    with cat.Catalog(tmp_path / "c.db") as c:
        roll_id = c.add_roll(data, tmp_path)
        settings = c.frame_settings(roll_id, "scan_03")
        image = load_linear(c.original(roll_id, "scan_03"), half_size=True)
        m = image.info.xyz_to_camera
        scan = Scan(image.pixels, m, detect_frame(image.pixels, m, find_base_auto(image.pixels, m, wide=True).base),
                    find_base_auto(image.pixels, m).base)
        made = c.previews.preview(original, settings, lambda: pv.make_preview(scan, settings, long_side=800))
        again = c.previews.preview(original, settings, lambda: pytest.fail("doveva usare la cache"))
    np.testing.assert_array_equal(made.pixels, again.pixels)
    reduced = Scan(resize_long_side(scan.pixels, 800), m, scan.detection, scan.base)
    expected = convert(reduced, settings, DEST_PREVIEW)
    np.testing.assert_allclose(made.pixels, expected.pixels, rtol=1e-3, atol=1e-4)  # float16
    assert made.baseline_exposure == pytest.approx(expected.baseline_exposure)
    assert hashlib.sha256(original.read_bytes()).hexdigest() == digest
    assert original.stat().st_mtime_ns == stat.st_mtime_ns
    assert sorted(p.name for p in ROLL.iterdir()) == names_before


# --------------------------------------------------------------------------- motore senza Qt
def test_engine_and_catalog_do_not_import_qt():
    import re
    package = Path(__file__).parent.parent / "src" / "camera_oscura"
    pattern = re.compile(r"^\s*(from|import)\s+(PySide\d*|PyQt\d*|shiboken\d*)\b", re.MULTILINE)
    offenders = [str(p) for folder in ("core", "catalog") for p in (package / folder).rglob("*.py")
                 if pattern.search(p.read_text(encoding="utf-8"))]
    assert offenders == []


# --------------------------------------------------------------------------- catalogo versione 2
_SCHEMA_V1 = """
CREATE TABLE rolls (id INTEGER PRIMARY KEY, name TEXT NOT NULL, root TEXT NOT NULL, spec TEXT NOT NULL);
CREATE TABLE frames (roll_id INTEGER NOT NULL REFERENCES rolls(id) ON DELETE CASCADE, name TEXT NOT NULL,
    pick TEXT NOT NULL DEFAULT '', settings TEXT, PRIMARY KEY (roll_id, name));
"""


def test_migration_from_version_1_keeps_everything(tmp_path):
    """Un catalogo della versione 1 si aggiorna da solo: rullini e P/X restano."""
    data, root = _roll_folder(tmp_path)
    path = tmp_path / "v1.db"
    db = sqlite3.connect(path)
    db.executescript(_SCHEMA_V1 + f"PRAGMA application_id = {cat.APPLICATION_ID}; PRAGMA user_version = 1;")
    db.execute("INSERT INTO rolls VALUES (1, 'Lecce', ?, ?)", (str(root), json.dumps(data)))
    db.executemany("INSERT INTO frames (roll_id, name, pick) VALUES (1, ?, ?)", [("A", "pick"), ("B", "")])
    db.commit()
    db.close()
    with cat.Catalog(path) as c:
        assert [f.pick for f in c.frames(1)] == [cat.PICK, cat.UNFLAGGED]
        assert c.acknowledged(1, "A") == frozenset()
    assert sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0] == cat.SCHEMA_VERSION == 2


def test_acknowledge_warnings(catalog, tmp_path):
    data, root = _roll_folder(tmp_path)
    roll_id = catalog.add_roll(data, root)
    catalog.acknowledge(roll_id, "A", ["frame_cut"])
    catalog.acknowledge(roll_id, "A", ["frame_fixed_margin", "frame_cut"])
    assert catalog.acknowledged(roll_id, "A") == {"frame_cut", "frame_fixed_margin"}
    assert catalog.acknowledged(roll_id, "B") == frozenset()


def test_remove_roll_keeps_scans(catalog, tmp_path):
    """Togliere un rullino cancella solo righe e miniature: le scansioni restano intatte."""
    data, root = _roll_folder(tmp_path)
    before = _hashes(root)
    keep = catalog.add_roll(data, root, "resta")
    gone = catalog.add_roll(data, root, "via")
    thumbs = catalog.thumbnails.image_path(gone, "A").parent
    thumbs.mkdir(parents=True)
    (thumbs / "A.jpg").write_bytes(b"x")
    catalog.remove_roll(gone)
    assert [r.id for r in catalog.rolls()] == [keep] and not thumbs.exists()
    assert len(catalog.frames(keep)) == 2
    with pytest.raises(cat.CatalogError):
        catalog.frames(gone)
    assert _hashes(root) == before


# --------------------------------------------------------------------------- togliere fotogrammi
def _three_frames(tmp_path: Path) -> tuple[dict, Path]:
    data, root = _roll_folder(tmp_path)
    (root / "s1" / "C.CR3").write_bytes(b"C" * 1000)
    data["frames"].append({"session": "s1", "file": "C.CR3", "metadata": {"f_number": 8}})
    return data, root


def _thumb_files(catalog, roll_id, names):
    folder = catalog.thumbnails.image_path(roll_id, "x").parent
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / f"{name}.jpg").write_bytes(b"jpg")
        (folder / f"{name}.json").write_text("{}", encoding="utf-8")
    (folder / "measures.json").write_text('{"m": 1}', encoding="utf-8")
    catalog.thumbnails.set_stale(roll_id, set(names))
    return folder


@pytest.mark.parametrize("removed", [["A"], ["B"], ["C"], ["A", "C"]])
def test_remove_frames_in_any_position(catalog, tmp_path, removed):
    """Ogni fotogramma si toglie da solo (primo, in mezzo, ultimo, più insieme): il resto del
    rullino, le sue scelte, impostazioni e dati restano; via righe, miniature e voci in stale."""
    data, root = _three_frames(tmp_path)
    before = _hashes(root)
    roll_id = catalog.add_roll(data, root)
    for name in ("A", "B", "C"):
        catalog.set_pick(roll_id, name, cat.PICK)
        catalog.acknowledge(roll_id, name, ["frame_cut"])
    start = catalog.frame_settings(roll_id, "B")
    catalog.set_frame_settings(roll_id, "B", Settings(start.profile, adjustments={"exposure": 0.5},
                                                      geometry=start.geometry))
    folder = _thumb_files(catalog, roll_id, ["A", "B", "C"])
    catalog.remove_frames(roll_id, removed)
    kept = [n for n in ("A", "B", "C") if n not in removed]
    assert [f.name for f in catalog.frames(roll_id)] == kept
    assert [f.name for f in catalog.roll_spec(roll_id).frames] == kept
    assert all(f.pick == cat.PICK and f.acknowledged == {"frame_cut"} for f in catalog.frames(roll_id))
    labels = {"A": "1A", "B": "2", "C": "3"}  # A ha la sua etichetta; B e C tengono il numero che avevano
    assert [f.label for f in catalog.frames(roll_id)] == [labels[n] for n in kept]
    if "B" in kept:
        assert catalog.frame_settings(roll_id, "B").adjustments["exposure"] == 0.5
        assert catalog.roll_data(roll_id)["frames"][kept.index("B")]["rotation"] == 3
    if "C" in kept:
        assert catalog.frame_metadata(roll_id, "C") == {"f_number": 8}
    rows = catalog._db.execute("SELECT name FROM frames WHERE roll_id = ?", (roll_id,)).fetchall()
    assert sorted(r[0] for r in rows) == kept
    assert sorted(p.stem for p in folder.glob("*.jpg")) == kept
    assert catalog.thumbnails.stale(roll_id) == set(kept)
    assert (folder / "measures.json").read_text(encoding="utf-8") == '{"m": 1}'  # livelli invariati
    assert catalog.roll_data(roll_id)["sessions"] == data["sessions"]  # sessione con campo piatto intatta
    assert _hashes(root) == before  # originali intatti


def test_remove_frames_leaves_an_emptied_session(catalog, tmp_path):
    """Una sessione senza più fotogrammi resta, con il suo campo piatto: il rullino si rilegge."""
    data, root = _three_frames(tmp_path)
    (root / "s2").mkdir()
    (root / "s2" / "D.CR3").write_bytes(b"D" * 100)
    data["sessions"]["s2"] = {"folder": "s2"}
    data["frames"].append({"session": "s2", "file": "D.CR3"})
    roll_id = catalog.add_roll(data, root)
    catalog.remove_frames(roll_id, ["D"])
    assert set(catalog.roll_spec(roll_id).sessions) == {"s1", "s2"}


@pytest.mark.parametrize("names, code", [
    (["FLAT"], "not_found"),  # il campo piatto non è un fotogramma del provino
    (["A", "Z"], "not_found"),  # uno sconosciuto: non si toglie nulla, nemmeno A
    ([], "invalid_value"),
    (["A", "B", "C"], "invalid_value"),  # mai un rullino vuoto: si toglie il rullino
])
def test_remove_frames_errors_change_nothing(catalog, tmp_path, names, code):
    """ERRORE VOLUTO: richieste sbagliate danno un codice e lasciano tutto identico al byte."""
    data, root = _three_frames(tmp_path)
    roll_id = catalog.add_roll(data, root)
    folder = _thumb_files(catalog, roll_id, ["A", "B", "C"])
    spec = catalog._roll_row(roll_id)[1]
    db_rows = catalog._db.execute("SELECT * FROM frames ORDER BY name").fetchall()
    thumbs = _hashes(folder)
    with pytest.raises(cat.CatalogError) as error:
        catalog.remove_frames(roll_id, names)
    assert error.value.code == code
    assert catalog._roll_row(roll_id)[1] == spec
    assert catalog._db.execute("SELECT * FROM frames ORDER BY name").fetchall() == db_rows
    assert _hashes(folder) == thumbs


def test_remove_frames_of_unknown_roll(catalog):
    with pytest.raises(cat.CatalogError) as error:
        catalog.remove_frames(99, ["A"])
    assert error.value.code == "not_found"


def test_remove_frames_with_a_locked_thumbnail(catalog, tmp_path, monkeypatch):
    """ERRORE VOLUTO: una miniatura bloccata (antivirus) non ferma la rimozione a metà."""
    data, root = _three_frames(tmp_path)
    roll_id = catalog.add_roll(data, root)
    _thumb_files(catalog, roll_id, ["A", "B", "C"])
    real_unlink = Path.unlink

    def locked(self, missing_ok=False):
        if self.name == "B.jpg":
            raise PermissionError("in uso")
        return real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", locked)
    catalog.remove_frames(roll_id, ["B"])
    assert [f.name for f in catalog.frames(roll_id)] == ["A", "C"]
    assert catalog.thumbnails.stale(roll_id) == {"A", "C"}


# --------------------------------------------------------------------------- due pellicole
FILM_1, FILM_2 = [0.6, 0.7, 0.3], [0.9, 0.7, 0.2]


def _mixed_roll(catalog, tmp_path, base_file=None, names="ABCDE", second="BD", measures=True) -> tuple[int, Path]:
    """Cinque fotogrammi: B e D di un'altra pellicola. File del rullino della versione 1."""
    root = tmp_path / "misto"
    (root / "s1").mkdir(parents=True)
    for name in (*names, "FLAT", "EMPTY"):
        (root / "s1" / f"{name}.CR3").write_bytes(name.encode() * 100)
    data = {"schema_version": 1, "film_profile": "kodak-gold-200", "exposures": 36,
            "sessions": {"s1": {"folder": "s1", "flat": "FLAT.CR3"}},
            "frames": [{"session": "s1", "file": f"{n}.CR3"} for n in names], "metadata": {"iso": 200}}
    if base_file:
        data["sessions"]["s1"]["base_file"] = "EMPTY.CR3"
    roll_id = catalog.add_roll(data, root, "Venezia")
    _thumb_files(catalog, roll_id, names)
    if measures:
        catalog.thumbnails.write_measures(roll_id, {
            "measures_version": 2, "session_bases": {"s1": {"rgb": base_file or FILM_1}},
            "frames": {n: {"base": FILM_2 if n in second else FILM_1} for n in names}})
        catalog.thumbnails.write_roll(roll_id, RollInfo(len(names), len(names), ()))
    return roll_id, root


def test_two_films_found_and_ignored_for_good(catalog, tmp_path):
    roll_id, _root = _mixed_roll(catalog, tmp_path)
    films = catalog.two_films(roll_id)
    assert (films.first, films.second) == (("A", "C", "E"), ("B", "D"))
    catalog.ignore_two_films(roll_id)
    assert catalog.two_films(roll_id) is None
    catalog.roll_spec(roll_id)  # il campo in più non rovina il file del rullino
    catalog.set_film_profile(roll_id, "generic-c41")
    with cat.Catalog(catalog.path) as again:  # resta dopo un riavvio
        assert again.two_films(roll_id) is None


def test_two_films_follow_the_frames_of_the_roll(catalog, tmp_path):
    roll_id, _root = _mixed_roll(catalog, tmp_path)
    catalog.remove_frames(roll_id, ["B"])  # di quella pellicola resta una foto sola
    assert catalog.two_films(roll_id) is None


def test_no_two_films_without_the_new_measures(catalog, tmp_path):
    """ERRORE VOLUTO: rullino mai misurato, o misurato prima della 0.2.0-beta.3: nessun avviso, nessun crash."""
    roll_id, _root = _mixed_roll(catalog, tmp_path, measures=False)
    assert catalog.two_films(roll_id) is None  # measures.json = {"m": 1}
    (catalog.thumbnails.image_path(roll_id, "x").parent / "measures.json").unlink()
    assert catalog.two_films(roll_id) is None


def test_split_roll_keeps_everything_of_each_frame(catalog, tmp_path):
    roll_id, root = _mixed_roll(catalog, tmp_path)
    before = _hashes(root)
    start = catalog.frame_settings(roll_id, "B")
    crop = ManualCrop(0.5, 0.5, 0.4, 0.3, 2.0)
    for name in "BC":
        catalog.set_frame_settings(roll_id, name, Settings(
            start.profile, adjustments={"exposure": 0.5}, geometry=GeometrySettings(rotation=3, manual_crop=crop)))
        catalog.set_pick(roll_id, name, cat.PICK)
        catalog.acknowledge(roll_id, name, ["frame_cut"])
        catalog.set_frame_metadata(roll_id, name, {"f_number": 8})
    catalog.thumbnails.set_stale(roll_id, {"B", "C"})

    new_id = catalog.split_roll(roll_id, ["D", "B"])

    assert [r.name for r in catalog.rolls()] == ["Venezia", "Venezia (2)"]
    for roll, names, labels, edited in ((roll_id, "ACE", "135", "C"), (new_id, "BD", "24", "B")):
        frames = catalog.frames(roll)
        assert "".join(f.name for f in frames) == names and all(f.exists for f in frames)
        assert "".join(f.label for f in frames) == labels  # i numeri che si vedevano
        settings = catalog.frame_settings(roll, edited)
        assert settings.adjustments["exposure"] == 0.5 and settings.geometry.manual_crop == crop
        assert settings.geometry.rotation == 3
        assert catalog.frame_metadata(roll, edited) == {"f_number": 8}
        assert {f.name for f in frames if f.pick == cat.PICK and f.acknowledged == {"frame_cut"}} == {edited}
        spec = catalog.roll_spec(roll)
        assert spec.sessions["s1"].flat == root / "s1" / "FLAT.CR3" and spec.metadata.iso == 200
        assert "exposures" not in catalog.roll_data(roll)
        folder = catalog.thumbnails.image_path(roll, "x").parent
        assert "".join(sorted(p.stem for p in folder.glob("*.jpg"))) == names
        assert catalog.thumbnails.stale(roll) == {edited}
        assert catalog.thumbnails.measures(roll) is not None and catalog.thumbnails.needs_remeasure(roll)
        assert catalog.two_films(roll) is None
    assert _hashes(root) == before
    assert (catalog.backups / f"roll_{roll_id}_v1.json").exists()  # il file del rullino di prima


@pytest.mark.parametrize("base, owner", [(FILM_1, 0), (FILM_2, 1)])
def test_split_roll_gives_the_base_shot_to_its_film(catalog, tmp_path, base, owner):
    """Lo scatto di pellicola vuota vale per una pellicola sola."""
    roll_id, root = _mixed_roll(catalog, tmp_path, base_file=base)
    rolls = (roll_id, catalog.split_roll(roll_id, ["B", "D"]))
    shots = [catalog.roll_spec(r).sessions["s1"].base_file for r in rolls]
    assert shots[owner] == root / "s1" / "EMPTY.CR3" and shots[1 - owner] is None


@pytest.mark.parametrize("names, code", [(["B", "Z"], "not_found"), ([], "invalid_value"), (list("ABCDE"), "invalid_value")])
def test_split_roll_errors_change_nothing(catalog, tmp_path, names, code):
    """ERRORE VOLUTO: gruppo vuoto, tutto il rullino, fotogramma sconosciuto."""
    roll_id, _root = _mixed_roll(catalog, tmp_path)
    folder = catalog.thumbnails.image_path(roll_id, "x").parent
    before = catalog._roll_row(roll_id), _hashes(folder), catalog._db.execute("SELECT * FROM frames").fetchall()
    with pytest.raises(cat.CatalogError) as error:
        catalog.split_roll(roll_id, names)
    assert error.value.code == code and len(catalog.rolls()) == 1
    assert (catalog._roll_row(roll_id), _hashes(folder),
            catalog._db.execute("SELECT * FROM frames").fetchall()) == before


def test_split_roll_is_all_or_nothing(catalog, tmp_path):
    """ERRORE VOLUTO: il database si ferma a metà: nessun rullino nuovo, nessuna foto persa."""
    roll_id, _root = _mixed_roll(catalog, tmp_path)
    before = catalog._roll_row(roll_id)
    catalog._db.execute("CREATE TRIGGER stop BEFORE UPDATE OF roll_id ON frames WHEN OLD.name = 'D' "
                        "BEGIN SELECT RAISE(ABORT, 'disco pieno'); END")
    with pytest.raises(sqlite3.Error):
        catalog.split_roll(roll_id, ["B", "D"])
    assert catalog._roll_row(roll_id) == before and len(catalog.rolls()) == 1
    assert "".join(f.name for f in catalog.frames(roll_id)) == "ABCDE"


def test_split_roll_with_a_locked_thumbnail(catalog, tmp_path, monkeypatch):
    """ERRORE VOLUTO: una miniatura bloccata non ferma la divisione; si rifà con la rimisura."""
    roll_id, _root = _mixed_roll(catalog, tmp_path)
    monkeypatch.setattr("camera_oscura.catalog.thumbnails.WRITE_RETRY_SECONDS", 0)
    real = Path.replace

    def locked(self, target):
        if self.name == "B.jpg":
            raise PermissionError("in uso")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", locked)
    new_id = catalog.split_roll(roll_id, ["B", "D"])
    assert "".join(f.name for f in catalog.frames(new_id)) == "BD"
    assert catalog.thumbnails.image_path(new_id, "D").exists()
    assert catalog.thumbnails.needs_remeasure(new_id) and catalog.thumbnails.needs_remeasure(roll_id)


def test_split_roll_without_a_name(catalog, tmp_path):
    roll_id, _root = _mixed_roll(catalog, tmp_path)
    catalog._db.execute("UPDATE rolls SET name = ''")
    catalog.split_roll(roll_id, ["B"])
    assert [r.name for r in catalog.rolls()] == ["", ""]  # "Untitled roll", non " (2)"
