"""Parte senza Qt: misure del rullino salvate con versione, negativo del prima/dopo,
miniatura di un fotogramma rifatta."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from camera_oscura.catalog.previews import display_srgb, make_negative, make_preview
from camera_oscura.catalog.thumbnails import MEASURES, ThumbnailStore, build_thumbnails, make_thumbnail
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.geometry import GeometrySettings
from camera_oscura.core.geometry.detection import FrameDetection
from camera_oscura.core.render import Settings
from camera_oscura.core.roll_batch import (
    MEASURES_VERSION, ImportSession, RollSpecError, import_roll_data, measure_roll, measured_from_dict,
    measures_to_dict, roll_spec_from_dict,
)

ROLL = Path(__file__).parent.parent / "test_data" / "roll" / "session_a"
needs_roll = pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")


def test_detection_round_trip():
    detection = FrameDetection(((0.1, 0.2), (0.9, 0.21), (0.89, 0.8), (0.11, 0.79)), (0.01, 0, -0.002, 0),
                               -0.4, ("right",), ("top",), (), 0.012)
    again = FrameDetection.from_dict(json.loads(json.dumps(detection.to_dict())))
    assert again == detection and again.found and again.warnings() == detection.warnings()
    assert FrameDetection.from_dict(FrameDetection(None).to_dict()) == FrameDetection(None)


@pytest.fixture(scope="module")
def measured():
    data = import_roll_data(ROLL, [ImportSession(ROLL, ROLL / "scan_06.CR3")], "kodak-gold-200")
    data["frames"] = [f for f in data["frames"] if f["file"] in ("scan_03.CR3", "scan_07.CR3")]
    return measure_roll(roll_spec_from_dict(data, ROLL), progress=None)


@needs_roll
def test_saved_measures_give_the_same_preview(measured):
    """Le misure riscritte da JSON danno la stessa anteprima, bit per bit."""
    saved = json.loads(json.dumps(measures_to_dict(measured)))
    assert saved["measures_version"] == MEASURES_VERSION
    again = measured_from_dict(measured.spec, saved)
    settings = Settings(builtin_profiles()["kodak-gold-200"])
    for frame in measured.spec.frames:
        first = make_preview(measured.scan_for(frame, half_size=True), settings)
        second = make_preview(again.scan_for(frame, half_size=True), settings)
        assert np.array_equal(first.pixels, second.pixels)
        assert first.baseline_exposure == second.baseline_exposure


@needs_roll
@pytest.mark.parametrize("change, detail", [
    (lambda d: d.pop("measures_version"), "versione None"),  # misure senza versione
    (lambda d: d.update(measures_version=MEASURES_VERSION + 1), "versione"),  # di una versione diversa
    (lambda d: d["frames"].pop("scan_03"), "fotogrammi diversi"),  # di un altro rullino
    (lambda d: d["roll"].update(schema_version=99), "unsupported"),  # rovinate
    (lambda d: d["session_bases"]["session_a"].pop("rgb"), "KeyError"),
])
def test_outdated_or_broken_measures_are_refused(measured, change, detail):
    """ERRORE VOLUTO: misure mancanti, vecchie, di altri fotogrammi o rovinate: mai usate."""
    data = json.loads(json.dumps(measures_to_dict(measured)))
    change(data)
    with pytest.raises(RollSpecError) as error:
        measured_from_dict(measured.spec, data)
    assert error.value.code == "measures_outdated" and detail in error.value.detail
    with pytest.raises(RollSpecError):
        measured_from_dict(measured.spec, None)


@needs_roll
def test_measures_with_removed_frames_keep_the_roll_levels(measured):
    """Un fotogramma tolto dalla Libreria resta nelle misure salvate; il rullino rimasto le
    accetta (nessuna rimisura) e livelli e anteprima degli altri restano identici al byte."""
    saved = json.loads(json.dumps(measures_to_dict(measured)))
    saved["frames"]["IMG_REMOVED"] = saved["frames"]["scan_03"]  # misurato all'import, poi tolto
    kept = list(measured.spec.frames)
    again = measured_from_dict(measured.spec, saved)
    assert list(again.frames) == [f.name for f in kept] and again.roll == measured.roll
    settings = Settings(builtin_profiles()["kodak-gold-200"])
    first = make_preview(measured.scan_for(kept[0], half_size=True), settings)
    second = make_preview(again.scan_for(kept[0], half_size=True), settings)
    assert np.array_equal(first.pixels, second.pixels)


@needs_roll
@pytest.mark.parametrize("rotation", [0, 1])
def test_negative_matches_the_positive(measured, rotation):
    """Il "prima" si sovrappone al "dopo": stesse dimensioni, anche ruotato; resta arancione."""
    frame = measured.spec.frames[0]
    scan = measured.scan_for(frame, half_size=True)
    settings = Settings(builtin_profiles()["kodak-gold-200"], geometry=GeometrySettings(rotation=rotation))
    positive = make_preview(scan, settings).pixels
    negative = make_negative(scan, settings)
    assert negative.shape == positive.shape and negative.dtype == np.float32
    assert 0 <= negative.min() and negative.max() <= 1
    red, green, blue = np.median(display_srgb(negative).reshape(-1, 3), axis=0)
    assert red > green > blue  # base arancione: il negativo non è invertito né neutro


@needs_roll
def test_thumbnail_of_one_frame_after_rotation(measured, tmp_path):
    """Dopo una rotazione si rifà la sola miniatura di quel fotogramma, girata."""
    from PIL import Image

    store = ThumbnailStore(tmp_path)
    frame = measured.spec.frames[0]
    profile = builtin_profiles()["kodak-gold-200"]
    make_thumbnail(measured, frame, Settings(profile), store, 1)
    with Image.open(store.image_path(1, frame.name)) as image:
        landscape = image.size
    info = make_thumbnail(measured, frame, Settings(profile, geometry=GeometrySettings(rotation=1)), store, 1)
    with Image.open(store.image_path(1, frame.name)) as image:
        assert image.size == landscape[::-1] and not info.error
    assert store.frame_info(1, frame.name) == info
    assert not list(tmp_path.rglob("*.tmp*"))  # nessun file a metà


@needs_roll
def test_import_saves_measures(tmp_path):
    data = import_roll_data(ROLL, [ImportSession(ROLL, ROLL / "scan_06.CR3")], "kodak-gold-200")
    data["frames"] = [f for f in data["frames"] if f["file"] == "scan_03.CR3"]
    spec = roll_spec_from_dict(data, ROLL)
    store = ThumbnailStore(tmp_path)
    profile = builtin_profiles()["kodak-gold-200"]
    build_thumbnails(spec, {"scan_03": Settings(profile)}, store, 7)
    assert (tmp_path / "7" / MEASURES).is_file()
    assert measured_from_dict(spec, store.measures(7)).frames["scan_03"].detection.found
