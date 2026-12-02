"""Dati PER FOTOGRAMMA, tempo di posa e diaframma.

- Il file del rullino versione 2: blocco facoltativo "metadata" in ogni fotogramma (data, luogo,
  coordinate, tempo, diaframma), che vale sopra quello del rullino; un file della versione 1
  si legge senza perdere nulla.
- Tempo (`exif:ExposureTime`) e diaframma (`exif:FNumber`) nell'XMP di DNG, TIFF e JPEG e
  nell'EXIF del JPEG; posa B = nessun tempo scritto.
- Il catalogo: dati del fotogramma salvati nel file del rullino, copia di sicurezza prima della
  prima riscrittura nel formato nuovo, errori voluti.
Che Lightroom li legga si verifica a mano.
"""

import json
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image

from camera_oscura.catalog import catalog as cat
from camera_oscura.core.export.metadata import (
    BULB, MetadataError, RollMetadata, frame_metadata_from_dict, metadata_from_dict, with_frame,
)
from camera_oscura.core.roll_batch import RollSpecError, load_roll_spec, roll_spec_from_dict
from test_roll_metadata import _file_xmp, _read_xmp

V1 = {"schema_version": 1, "film_profile": "kodak-gold-200",
      "sessions": {"s1": {"folder": "s1"}},
      "frames": [{"session": "s1", "file": "A.CR3", "rotation": 1, "label": "1A"},
                 {"session": "s1", "file": "B.CR3"}],
      "metadata": {"camera": "Canon AE-1 Program", "iso": 200, "date": "2026-10-12", "place": "Lecce",
                   "latitude": 44.8, "longitude": 10.3}}


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "scansioni"
    (root / "s1").mkdir(parents=True)
    for name in ("A.CR3", "B.CR3"):
        (root / "s1" / name).write_bytes(b"x")
    return root


def _v2(**frame_a_metadata) -> dict:
    data = json.loads(json.dumps(V1))
    data["schema_version"] = 2
    data["frames"][0]["metadata"] = frame_a_metadata
    return data


# --------------------------------------------------------------------------- tempo e diaframma
@pytest.mark.parametrize("text, stored", [("1/125", "1/125"), ("2", "2"), (" 1/1000 ", "1/1000"),
                                          ("B", BULB), ("b", BULB), ("   ", None)])
def test_exposure_time_accepted(text, stored):
    assert metadata_from_dict({"exposure_time": text}, "").exposure_time == stored


@pytest.mark.parametrize("value", ["abc", "0", "-1/125", "1/0", "0/5", "1 / 125", "1/125s", "1.5", "1//2",
                                   125, 0.008, True, "1/-8"])
def test_exposure_time_refused(value):
    with pytest.raises(MetadataError) as error:
        metadata_from_dict({"exposure_time": value}, "")
    assert error.value.code == "invalid_value"


@pytest.mark.parametrize("value", [1.4, 8, 22, 0.5, 128])
def test_f_number_accepted(value):
    assert metadata_from_dict({"f_number": value}, "").f_number == float(value)


@pytest.mark.parametrize("value", [0, -2.8, 0.4, 129, float("nan"), float("inf"), "8", "f/8", True])
def test_f_number_refused(value):
    with pytest.raises(MetadataError):
        metadata_from_dict({"f_number": value}, "")


@pytest.mark.parametrize("value", [24, 85, 24.5, 4, 4.0, 2000])
def test_focal_length_accepted(value):
    assert metadata_from_dict({"focal_length": value}, "").focal_length == float(value)


@pytest.mark.parametrize("value", [0, -50, 0.5, 1, 3.9, 3.99, 2001, 1e9, float("nan"), "50", "50 mm", "24,5", True])
def test_focal_length_refused(value):
    with pytest.raises(MetadataError) as error:
        metadata_from_dict({"focal_length": value}, "")
    assert error.value.code == "invalid_value"


@pytest.mark.parametrize("kind", ["dng", "tif", "jpg"])
def test_focal_length_in_xmp(tmp_path, kind):
    _, packet = _file_xmp(kind, tmp_path, metadata_from_dict({"focal_length": 24.5}, "x"))
    assert Fraction(_read_xmp(packet)["exif:FocalLength"]) == Fraction(245, 10)
    (tmp_path / "b").mkdir()
    _, packet = _file_xmp(kind, tmp_path / "b", metadata_from_dict({"focal_length": 50}, "x"))
    assert _read_xmp(packet)["exif:FocalLength"] == "50/1"


def test_focal_length_in_jpeg_exif_and_frame_over_roll(tmp_path):
    roll = metadata_from_dict({"focal_length": 24, "lens": "Vivitar FD 24-85mm"}, "x")
    mixed = with_frame(roll, frame_metadata_from_dict({"focal_length": 85}))
    path, _ = _file_xmp("jpg", tmp_path, mixed)
    assert float(Image.open(path).getexif().get_ifd(0x8769)[37386]) == 85.0
    assert with_frame(roll, {}).focal_length == 24.0


@pytest.mark.parametrize("date", ["2026-02-31", "0000-01-01", "2026-13-01", "2026-10", "2026-10-12T25:00",
                                  "2026-10-12T14", "12/10/2026"])
def test_impossible_dates_refused(date):
    with pytest.raises(MetadataError):
        metadata_from_dict({"date": date}, "")


@pytest.mark.parametrize("kind", ["dng", "tif", "jpg"])
def test_exposure_and_aperture_in_xmp(tmp_path, kind):
    meta = metadata_from_dict({"exposure_time": "1/125", "f_number": 2.8}, "x")
    _, packet = _file_xmp(kind, tmp_path, meta)
    fields = _read_xmp(packet)
    assert fields["exif:ExposureTime"] == "1/125"
    assert Fraction(fields["exif:FNumber"]) == Fraction(28, 10)


@pytest.mark.parametrize("kind", ["dng", "tif", "jpg"])
def test_bulb_writes_no_time(tmp_path, kind):
    _, packet = _file_xmp(kind, tmp_path, metadata_from_dict({"exposure_time": "B", "f_number": 8}, "x"))
    fields = _read_xmp(packet)
    assert "exif:ExposureTime" not in fields
    assert Fraction(fields["exif:FNumber"]) == 8


def test_exposure_and_aperture_in_jpeg_exif(tmp_path):
    path, _ = _file_xmp("jpg", tmp_path, metadata_from_dict({"exposure_time": "2", "f_number": 5.6}, "x"))
    exif = Image.open(path).getexif().get_ifd(0x8769)
    assert float(exif[33434]) == 2.0
    assert float(exif[33437]) == pytest.approx(5.6)


# --------------------------------------------------------------------------- dati del fotogramma
def test_frame_fields_only():
    assert frame_metadata_from_dict({"date": "2026-10-13T09:05", "f_number": 8}) == {
        "date": "2026-10-13T09:05:00", "f_number": 8.0}
    with pytest.raises(MetadataError) as error:
        frame_metadata_from_dict({"camera": "Nikon FM2"})  # la fotocamera è del rullino
    assert error.value.code == "unknown_field"
    with pytest.raises(MetadataError):
        frame_metadata_from_dict({"latitude": 91, "longitude": 10})  # coordinate fuori scala
    with pytest.raises(MetadataError):
        frame_metadata_from_dict({"latitude": 44.0})  # da sola
    with pytest.raises(MetadataError):
        frame_metadata_from_dict(["date"])


def test_frame_values_over_the_roll():
    roll = metadata_from_dict(V1["metadata"], "kodak-gold-200")
    mixed = with_frame(roll, {"date": "2026-10-13", "f_number": 8.0})
    assert (mixed.date, mixed.f_number, mixed.place, mixed.camera) == ("2026-10-13", 8.0, "Lecce",
                                                                         "Canon AE-1 Program")
    assert with_frame(roll, {}) == roll


def test_version_1_file_reads_as_before(tmp_path):
    root = _root(tmp_path)
    spec = roll_spec_from_dict(json.loads(json.dumps(V1)), root)
    assert [f.metadata for f in spec.frames] == [{}, {}]
    assert [(f.rotation, f.label) for f in spec.frames] == [(1, "1A"), (0, "")]
    assert spec.metadata_for(spec.frames[0]) == spec.metadata
    assert spec.metadata.exposure_time is None and spec.metadata.f_number is None


def test_version_2_file_with_frame_metadata(tmp_path):
    root = _root(tmp_path)
    spec = roll_spec_from_dict(_v2(place="Ascoli Piceno", exposure_time="1/60"), root)
    a, b = (spec.metadata_for(f) for f in spec.frames)
    assert (a.place, a.exposure_time, a.date) == ("Ascoli Piceno", "1/60", "2026-10-12")
    assert (b.place, b.exposure_time) == ("Lecce", None)


@pytest.mark.parametrize("frame_metadata", [
    {"date": "2026-02-31"}, {"exposure_time": "1/0"}, {"f_number": -4}, {"focal_length": 0}, {"iso": 400},
    {"latitude": 44.0, "longitude": 200}, "Lecce",
])
def test_bad_frame_metadata_in_file(tmp_path, frame_metadata):
    data = _v2()
    data["frames"][0]["metadata"] = frame_metadata
    path = tmp_path / "rullino.json"
    _root(tmp_path)
    data["sessions"]["s1"]["folder"] = "scansioni/s1"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RollSpecError) as error:
        load_roll_spec(path)
    assert error.value.code == "invalid_value"
    assert "A.CR3" in error.value.detail


def test_broken_or_incomplete_roll_file(tmp_path):
    path = tmp_path / "rullino.json"
    path.write_text('{"schema_version": 2, "film_profile": "kodak-gold-200", "sessions": {"s1"', encoding="utf-8")
    with pytest.raises(RollSpecError) as error:
        load_roll_spec(path)
    assert error.value.code == "invalid_json"
    with pytest.raises(RollSpecError) as error:
        roll_spec_from_dict({"schema_version": 2, "film_profile": "kodak-gold-200", "sessions": {"s1": {}}}, tmp_path)
    assert error.value.code == "missing_field"


# --------------------------------------------------------------------------- catalogo
@pytest.fixture
def catalog(tmp_path):
    with cat.Catalog(tmp_path / "catalogo" / "camera_oscura.db") as c:
        yield c


def test_catalog_frame_metadata_and_backup(catalog, tmp_path):
    root = _root(tmp_path)
    roll_id = catalog.add_roll(json.loads(json.dumps(V1)), root, name="Lecce")
    original = catalog.roll_data(roll_id)
    assert catalog.frame_metadata(roll_id, "A") == {}
    assert not catalog.backups.exists()  # leggere non scrive nulla

    catalog.set_frame_metadata(roll_id, "A", {"exposure_time": "1/250", "f_number": 11, "place": ""})
    assert catalog.frame_metadata(roll_id, "A") == {"exposure_time": "1/250", "f_number": 11.0}
    data = catalog.roll_data(roll_id)
    assert data["schema_version"] == 2
    # nulla di quello che c'era si perde
    assert data["metadata"] == original["metadata"]
    assert [(f["file"], f.get("rotation"), f.get("label")) for f in data["frames"]] == [
        (f["file"], f.get("rotation"), f.get("label")) for f in original["frames"]]
    backup = json.loads((catalog.backups / f"roll_{roll_id}_v1.json").read_text(encoding="utf-8"))
    assert backup["spec"] == original and backup["name"] == "Lecce" and backup["root"] == str(root.absolute())

    # una seconda modifica non riscrive la copia
    stamp = (catalog.backups / f"roll_{roll_id}_v1.json").stat().st_mtime_ns
    catalog.set_frame_metadata(roll_id, "B", {"date": "2026-10-14"})
    assert (catalog.backups / f"roll_{roll_id}_v1.json").stat().st_mtime_ns == stamp
    spec = catalog.roll_spec(roll_id)
    assert [spec.metadata_for(f).exposure_time for f in spec.frames] == ["1/250", None]
    assert [spec.metadata_for(f).date for f in spec.frames] == ["2026-10-12", "2026-10-14"]

    # svuotato (la × del pannello): il fotogramma torna ai dati del rullino
    catalog.set_frame_metadata(roll_id, "A", {})
    assert "metadata" not in catalog.roll_data(roll_id)["frames"][0]


@pytest.mark.parametrize("change", [
    lambda c, r: c.set_roll_metadata(r, {"iso": 400}),
    lambda c, r: c.set_film_profile(r, "generic-c41"),
    lambda c, r: c.set_frame_settings(r, "A", c.frame_settings(r, "A")),
])
def test_every_rewrite_keeps_a_backup_first(catalog, tmp_path, change):
    roll_id = catalog.add_roll(json.loads(json.dumps(V1)), _root(tmp_path))
    change(catalog, roll_id)
    assert (catalog.backups / f"roll_{roll_id}_v1.json").exists()
    assert catalog.roll_data(roll_id)["schema_version"] == 2


def test_backup_that_cannot_be_written_changes_nothing(catalog, tmp_path):
    roll_id = catalog.add_roll(json.loads(json.dumps(V1)), _root(tmp_path))
    catalog.backups.parent.mkdir(parents=True, exist_ok=True)
    catalog.backups.write_text("un file al posto della cartella")  # la copia non si può scrivere
    before = catalog.roll_data(roll_id)
    with pytest.raises(cat.CatalogError) as error:
        catalog.set_frame_metadata(roll_id, "A", {"f_number": 8})
    assert error.value.code == "backup_failed"
    assert catalog.roll_data(roll_id) == before


@pytest.mark.parametrize("own", [{"date": "2026-02-31"}, {"exposure_time": "abc"}, {"latitude": 95, "longitude": 1},
                                 {"camera": "Leica M6"}])
def test_catalog_refuses_bad_frame_metadata(catalog, tmp_path, own):
    roll_id = catalog.add_roll(json.loads(json.dumps(V1)), _root(tmp_path))
    before = catalog.roll_data(roll_id)
    with pytest.raises(MetadataError):
        catalog.set_frame_metadata(roll_id, "A", own)
    assert catalog.roll_data(roll_id) == before
    assert not catalog.backups.exists()


def test_frame_without_scan_and_removed_roll(catalog, tmp_path):
    root = _root(tmp_path)
    roll_id = catalog.add_roll(json.loads(json.dumps(V1)), root)
    (root / "s1" / "A.CR3").unlink()  # scansione sparita: i dati si salvano lo stesso
    catalog.set_frame_metadata(roll_id, "A", {"place": "Modena"})
    assert catalog.frame_metadata(roll_id, "A") == {"place": "Modena"}
    catalog.remove_roll(roll_id)
    with pytest.raises(cat.CatalogError) as error:
        catalog.set_frame_metadata(roll_id, "A", {"place": "Modena"})
    assert error.value.code == "not_found"


def test_new_rolls_are_version_2(tmp_path):
    from camera_oscura.core.roll_batch import ImportSession, import_roll_data
    root = _root(tmp_path)
    assert import_roll_data(root, [ImportSession(root / "s1")], "kodak-gold-200")["schema_version"] == 2


def test_roll_metadata_keeps_exposure_and_aperture(catalog, tmp_path):
    roll_id = catalog.add_roll(json.loads(json.dumps(V1)), _root(tmp_path))
    catalog.set_roll_metadata(roll_id, {**V1["metadata"], "exposure_time": "1/125", "f_number": 8})
    meta = catalog.roll_spec(roll_id).metadata
    assert (meta.exposure_time, meta.f_number) == ("1/125", 8.0)
    assert isinstance(meta, RollMetadata)
