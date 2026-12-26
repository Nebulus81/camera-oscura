"""Il ritaglio manuale nel motore: un rettangolo della scansione intera corretta.

- lo stesso rettangolo nei pixel (JPEG, TIFF, anteprima) e nei metadati del DNG;
- ritagliare non cambia i colori: contano solo dopo una rimisura, e solo dove il
  rilevamento non trova il fotogramma;
- valori impossibili corretti o rifiutati, mai un crash; le modifiche di prima intatte.
"""

import json
import math
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from camera_oscura.catalog import catalog as cat
from camera_oscura.catalog.previews import make_preview
from camera_oscura.catalog.thumbnails import (
    WARN_CROP_NEEDS_REMEASURE, FrameInfo, ThumbnailStore, build_thumbnails, frame_warnings,
)
from camera_oscura.core import native, roll_batch
from camera_oscura.core import settings_io as sio
from camera_oscura.core.film_base import FilmBase
from camera_oscura.core.geometry import (
    FrameDetection, GeometrySettings, ManualCrop, apply_canvas, apply_geometry, automatic_crop, plan_canvas,
    plan_geometry, transform,
)
from camera_oscura.core.geometry.transform import remap_maps
from camera_oscura.core.render import DEST_DNG, DEST_JPEG, DEST_PREVIEW, DEST_TIFF, convert, negative_view, render
from camera_oscura.core.roll_batch import FrameSpec, RollSpec, SessionSpec
from test_framing import (
    BASE, CURVED, H, STRAIGHT, W, XYZ_TO_CAMERA, _conversion_scale, _crop_from_metadata, _negative,
    _read_back, _scan, _settings, _write_dng,
)

REJECTED = FrameDetection(corners=None, crop_rejected=True)
CROP = ManualCrop(0.5, 0.45, 0.5, 0.4)
TILTED = ManualCrop(0.48, 0.52, 0.55, 0.5, 6.0)


def _geometry(crop=CROP, /, **kwargs) -> GeometrySettings:
    return GeometrySettings(manual_crop=crop, **kwargs)


# --------------------------------------------------------------------------- valori impossibili
@pytest.mark.parametrize("bad", [
    dict(width=0.0), dict(height=-0.3), dict(width=5.0), dict(x=-0.1), dict(y=1.2),
    dict(angle=46.0), dict(angle=float("nan")), dict(x=float("nan")), dict(height=float("inf")), dict(width="0.5"), dict(x=True),
    dict(angle=None)], ids=str)
def test_impossible_crops_are_refused(bad):
    values = {**CROP.to_dict(), **bad}
    with pytest.raises(ValueError):
        ManualCrop(**values)
    data = sio.settings_to_dict(_settings(geometry=_geometry()))
    data["geometry"]["manual_crop"] = values
    with pytest.raises(sio.SettingsError) as error:
        sio.settings_from_dict(data)
    assert error.value.code == sio.ERR_INVALID_VALUE


@pytest.mark.parametrize("bad", [[], "crop", 3, {}, {"x": 0.5}, {**CROP.to_dict(), "zoom": 1}], ids=str)
def test_broken_json_is_refused(bad):
    data = sio.settings_to_dict(_settings(geometry=_geometry()))
    data["geometry"]["manual_crop"] = bad
    with pytest.raises(sio.SettingsError) as error:
        sio.settings_from_dict(data)
    assert error.value.code == sio.ERR_INVALID_VALUE


def _corners(crop: ManualCrop, width: int, height: int) -> np.ndarray:
    a = math.radians(crop.angle)
    offsets = np.array([(-1, -1), (1, -1), (1, 1), (-1, 1)]) * (crop.width * width / 2, crop.height * height / 2)
    turn = np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])
    return offsets @ turn + (crop.x * width, crop.y * height)


def test_crop_outside_the_scan_comes_back_inside():
    rng = np.random.default_rng(3)
    for _ in range(400):
        crop = ManualCrop(rng.uniform(0, 1), rng.uniform(0, 1), rng.uniform(0.02, 2), rng.uniform(0.02, 2),
                          rng.uniform(-45, 45))
        for width, height in ((400, 300), (300, 400), (1000, 100)):
            fitted = crop.fitted(width, height)
            corners = _corners(fitted, width, height)
            assert corners.min() > -1e-6 and (corners <= np.array([width, height]) + 1e-6).all()
            again = fitted.fitted(width, height)  # già dentro: non si muove più
            assert np.allclose(list(again.to_dict().values()), list(fitted.to_dict().values()))
    assert CROP.fitted(W, H) == CROP


@pytest.mark.parametrize("crop", [ManualCrop(0, 0, 0.02, 0.02, 45), ManualCrop(1, 1, 2, 2, -45),
                                  ManualCrop(1, 0, 2, 0.02, 30), ManualCrop(1, 1, 1e-9, 1e-9, 10)])
@pytest.mark.parametrize("destination", [DEST_DNG, DEST_JPEG])
@pytest.mark.parametrize("shape", [(1, 1), (3, 40), (300, 400)])
def test_extreme_crops_never_crash(crop, destination, shape):
    scan = replace(_scan(None), pixels=_negative()[:shape[0], :shape[1]])
    result = render(scan, _settings(geometry=_geometry(crop)), destination)
    assert result.pixels.size > 0 and np.isfinite(result.pixels).all()


# --------------------------------------------------------------------------- i pixel
def test_straight_crop_is_an_exact_copy():
    image = _negative()
    out = transform(image, None, _geometry(ManualCrop(0.5, 0.5, 0.25, 0.5)))
    assert np.array_equal(out, image[75:225, 150:250])
    whole = transform(image, REJECTED, _geometry(ManualCrop(0.5, 0.5, 1, 1)))
    assert np.array_equal(whole, image)


@pytest.mark.parametrize("detection", [CURVED, STRAIGHT], ids=["curved", "straight"])
def test_whole_scan_crop_is_the_dng_scan(detection):
    """Bordi compresi: tutto il rettangolo della scansione = i pixel del DNG."""
    image, geometry = _negative(), _geometry(ManualCrop(0.5, 0.5, 1, 1))
    whole = apply_canvas(image, plan_canvas(detection, geometry, W, H))
    assert np.allclose(transform(image, detection, geometry), whole, atol=1e-5)


def test_crop_beyond_the_border_uses_the_fitted_one():
    crop = ManualCrop(0.98, 0.03, 0.4, 0.4, 10)
    assert crop.fitted(W, H) != crop
    image = _negative()
    assert np.array_equal(transform(image, CURVED, _geometry(crop)), transform(image, CURVED, _geometry(crop.fitted(W, H))))


@pytest.mark.parametrize("options", [{}, {"perspective": False}, {"curvature": False}, {"straighten": False},
                                     {"angle": 3.0}, {"rotation": 1, "flip": True}], ids=str)
@pytest.mark.parametrize("detection", [CURVED, STRAIGHT, None], ids=["curved", "straight", "none"])
def test_starting_from_the_automatic_crop_changes_nothing_visible(options, detection):
    image, settings = _negative(), GeometrySettings(**options)
    crop = automatic_crop(detection, settings, W, H)
    automatic, manual = transform(image, detection, settings), transform(image, detection, replace(settings, manual_crop=crop))
    assert all(abs(a - b) <= 1 for a, b in zip(automatic.shape[:2], manual.shape[:2]))
    h, w = min(automatic.shape[0], manual.shape[0]), min(automatic.shape[1], manual.shape[1])
    assert np.abs(automatic[2:h - 2, 2:w - 2] - manual[2:h - 2, 2:w - 2]).max() < 0.01


def test_automatic_corrections_do_not_act_on_a_manual_crop():
    image = _negative()
    expected = transform(image, CURVED, _geometry(TILTED))
    for off in ({"crop": False}, {"straighten": False}, {"angle": 9.0}, {"inset": 0.08}):
        assert np.array_equal(transform(image, CURVED, _geometry(TILTED, **off)), expected), off
    for on in ({"perspective": False}, {"curvature": False}):  # queste invece restano attive
        assert not np.array_equal(transform(image, CURVED, _geometry(TILTED, **on)), expected), on


# --------------------------------------------------------------------------- pixel e metadati insieme
@pytest.mark.parametrize("detection", [CURVED, STRAIGHT, None], ids=["curved", "straight", "none"])
@pytest.mark.parametrize("crop", [CROP, TILTED, ManualCrop(0.5, 0.5, 0.95, 0.9, -2.0)],
                         ids=["straight_crop", "tilted_crop", "beyond_the_frame"])
def test_dng_metadata_give_the_tiff_pixels(crop, detection):
    settings = _settings(geometry=_geometry(crop))
    dng = convert(_scan(detection), settings, DEST_DNG)
    tiff = convert(_scan(detection), settings, DEST_TIFF)
    assert dng.pixels.shape == (H, W, 3) and dng.framing.has_crop
    assert dng.framing.angle == pytest.approx(crop.angle)
    h, w = tiff.pixels.shape[:2]
    got = _crop_from_metadata(_conversion_scale(dng), dng.framing, w, h)[3:-3, 3:-3]
    assert np.abs(got - tiff.pixels[3:-3, 3:-3]).max() < 0.01 * tiff.pixels.max()


def test_dng_file_carries_the_crop_and_the_orientation(tmp_path):
    geometry = _geometry(TILTED, rotation=1, flip=True)
    rendered = render(_scan(CURVED), _settings(geometry=geometry), DEST_DNG)
    orientation, xmp = _read_back(_write_dng(tmp_path, rendered))
    assert orientation == 5 and xmp["crs:HasCrop"] == "True"
    assert float(xmp["crs:CropAngle"]) == pytest.approx(6.0)
    assert float(xmp["crs:CropLeft"]) == pytest.approx(rendered.framing.left, abs=1e-6)
    whole = render(_scan(CURVED), _settings(geometry=geometry, frame_only=False), DEST_DNG)
    assert not whole.framing.has_crop  # "solo fotogramma" spento: tutta la scansione, come prima


def test_preview_and_negative_have_the_same_size():
    settings = _settings(geometry=_geometry(TILTED, rotation=1))
    assert negative_view(_scan(CURVED), settings).shape == convert(_scan(CURVED), settings).pixels.shape


# --------------------------------------------------------------------------- i colori
FRAME_LEVELS = dict(use_roll_levels=False)


@pytest.mark.parametrize("destination", [DEST_PREVIEW, DEST_DNG])
@pytest.mark.parametrize("options", [{}, FRAME_LEVELS], ids=["roll_levels", "frame_levels"])
@pytest.mark.parametrize("detection", [CURVED, REJECTED], ids=["found", "rejected"])
def test_cropping_never_changes_the_colours(detection, options, destination):
    scan = _scan(detection)
    before = convert(scan, _settings(**options), destination)
    for crop in (CROP, TILTED, ManualCrop(0.2, 0.2, 0.1, 0.1)):
        after = convert(scan, _settings(geometry=_geometry(crop), **options), destination)
        assert after.levels == before.levels
        k = after.highlights.headroom_stops - before.highlights.headroom_stops if destination == DEST_DNG else 0
        assert after.baseline_exposure - k == before.baseline_exposure


def test_measured_crop_counts_only_without_a_frame():
    settings = _settings(geometry=_geometry(TILTED), **FRAME_LEVELS)
    plain = convert(_scan(REJECTED), settings).levels
    measured = replace(_scan(REJECTED), measured_crop=CROP)
    remeasured = convert(measured, settings).levels
    assert remeasured != plain
    # tolto o cambiato il ritaglio, i colori restano quelli dell'ultima misura
    assert convert(measured, _settings(**FRAME_LEVELS)).levels == remeasured
    assert convert(measured, _settings(**FRAME_LEVELS), DEST_DNG).levels == remeasured
    assert make_preview(measured, settings, None).baseline_exposure == convert(measured, settings).baseline_exposure
    # fotogramma trovato: il ritaglio misurato non conta
    found = replace(_scan(CURVED), measured_crop=CROP)
    assert convert(found, settings).levels == convert(_scan(CURVED), settings).levels


@pytest.mark.parametrize("destination", [DEST_JPEG, DEST_DNG])
def test_highlights_are_measured_inside_the_manual_crop(destination):
    pixels = _negative()
    pixels[:, 300:] = 1e-4  # supporto nero: bianco pieno dopo l'inversione
    scan = replace(_scan(REJECTED), pixels=pixels)
    assert convert(scan, _settings(), destination).highlights.recoverable_percent > 10
    inside = _settings(geometry=_geometry(ManualCrop(0.2, 0.3, 0.3, 0.4)))
    assert convert(scan, inside, destination).highlights.recoverable_percent < 1


# --------------------------------------------------------------------------- impostazioni salvate
def test_settings_round_trip_and_old_edits_untouched(tmp_path):
    settings = _settings(geometry=_geometry(TILTED, rotation=2))
    data = json.loads(json.dumps(sio.settings_to_dict(settings)))
    assert data["schema_version"] == 2
    assert sio.settings_from_dict(data).geometry == settings.geometry
    old = sio.settings_to_dict(_settings())
    assert old["schema_version"] == 1 and "manual_crop" not in old["geometry"]
    assert sio.settings_from_dict(old).geometry.manual_crop is None


def test_catalog_keeps_the_manual_crop(tmp_path):
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / "A.CR3").write_bytes(b"")
    data = {"schema_version": 1, "film_profile": "kodak-gold-200", "sessions": {"s": {"folder": "s"}},
            "frames": [{"session": "s", "file": "A.CR3"}]}
    with cat.Catalog(tmp_path / "c" / "catalog.sqlite") as catalog:
        roll = catalog.add_roll(data, tmp_path, name="Roll")
        catalog.set_frame_settings(roll, "A", _settings(geometry=_geometry(TILTED, rotation=1)))
    with cat.Catalog(tmp_path / "c" / "catalog.sqlite") as catalog:
        assert catalog.frame_settings(roll, "A").geometry == _geometry(TILTED, rotation=1)


# --------------------------------------------------------------------------- misura del rullino
@pytest.fixture
def two_frames(monkeypatch, tmp_path):
    """Un rullino finto: A con il fotogramma trovato, B con il ritaglio scartato."""
    info = SimpleNamespace(xyz_to_camera=XYZ_TO_CAMERA)
    monkeypatch.setattr(roll_batch, "load_linear",
                        lambda path, half_size=False: SimpleNamespace(pixels=_negative(), info=info, name=path.stem))
    base = FilmBase(rgb=BASE, variation=0.0, clipped_fraction=0.0, pixel_count=1)
    monkeypatch.setattr(roll_batch, "find_base_auto",
                        lambda *a, **k: SimpleNamespace(base=base, warnings=lambda: []))
    found = iter((STRAIGHT, REJECTED) * 20)
    monkeypatch.setattr(roll_batch, "detect_frame", lambda *a, **k: next(found))
    return RollSpec("kodak-gold-200", {"s": SessionSpec("s", tmp_path)},
                    tuple(FrameSpec("s", tmp_path / f"{n}.CR3") for n in "AB"))


def test_rejected_frame_enters_the_roll_only_with_its_manual_crop(two_frames):
    plain = roll_batch.measure_roll(two_frames, progress=None)
    assert plain.roll.used == ("A",)

    cropped = roll_batch.measure_roll(two_frames, progress=None, manual_crops={"A": TILTED, "B": CROP})
    assert cropped.roll.used == ("A", "B")
    assert cropped.frames["A"].stats == plain.frames["A"].stats and cropped.frames["A"].manual_crop is None
    assert cropped.frames["B"].manual_crop == CROP


def test_saved_measures_keep_the_crop(two_frames):
    plain = roll_batch.measures_to_dict(roll_batch.measure_roll(two_frames, progress=None))
    assert all("manual_crop" not in f for f in plain["frames"].values())  # formato di prima
    measured = roll_batch.measure_roll(two_frames, progress=None, manual_crops={"B": CROP})
    data = json.loads(json.dumps(roll_batch.measures_to_dict(measured)))
    back = roll_batch.measured_from_dict(two_frames, data)
    assert back.frames["B"].manual_crop == CROP
    assert back.scan_for(two_frames.frames[1]).measured_crop == CROP
    data["frames"]["B"]["manual_crop"]["width"] = 0
    with pytest.raises(roll_batch.RollSpecError) as error:  # misure rovinate: si rimisura
        roll_batch.measured_from_dict(two_frames, data)
    assert error.value.code == roll_batch.ERR_MEASURES_OUTDATED


# --------------------------------------------------------------------------- avvisi
def test_warnings_with_a_manual_crop(two_frames, tmp_path):
    """Dall'import alla rimisura, come nell'app: impostazioni -> misura -> informazioni salvate."""
    store = ThumbnailStore(tmp_path / "thumbs")
    settings = {"A": _settings(), "B": _settings()}
    build_thumbnails(two_frames, settings, store, 1)
    a, b = store.frame_info(1, "A"), store.frame_info(1, "B")
    assert "frame_crop_rejected" in frame_warnings(b, None) and WARN_CROP_NEEDS_REMEASURE not in frame_warnings(b, None)
    assert WARN_CROP_NEEDS_REMEASURE not in frame_warnings(a, CROP)  # trovato: non conta per i colori
    warned = frame_warnings(b, CROP)
    assert "frame_crop_rejected" not in warned and WARN_CROP_NEEDS_REMEASURE in warned

    settings["B"] = _settings(geometry=_geometry())
    build_thumbnails(two_frames, settings, store, 1, staging=True)  # "Rimisura il rullino"
    b = store.frame_info(1, "B")
    assert b.in_analysis and WARN_CROP_NEEDS_REMEASURE not in frame_warnings(b, CROP)
    for changed in (None, TILTED):  # tolto o cambiato dopo la misura: serve di nuovo
        assert WARN_CROP_NEEDS_REMEASURE in frame_warnings(b, changed)
    assert "frame_crop_rejected" in frame_warnings(b, None)  # tornano gli avvisi dell'automatico


def test_other_warnings_stay():
    info = FrameInfo(True, True, ("frame_cut", "auto_uncertain", "frame_second_attempt", "flat_too_dark"))
    assert frame_warnings(info, CROP) == ("auto_uncertain", "flat_too_dark")
    assert frame_warnings(info, None) == info.warnings
    missing = FrameInfo(False, False, (), error="scan_missing")
    assert frame_warnings(missing, CROP) == ()  # scansione mancante: rimisurare non serve


# --------------------------------------------------------------------------- motore Rust
@pytest.mark.parametrize("detection", [CURVED, STRAIGHT, None], ids=["curved", "straight", "none"])
def test_rust_maps_identical(detection):
    probe = native.probe()
    if not probe.available:
        pytest.skip(f"motore Rust non disponibile: {probe.error}")
    plan = plan_geometry(detection, _geometry(TILTED), 640, 427)
    for ours, theirs in zip(remap_maps(plan.canvas, plan.width, 0, plan.height),
                            probe.module.canvas_maps(plan.canvas, plan.width, 0, plan.height)):
        assert ours.tobytes() == np.ascontiguousarray(theirs).tobytes()
    plan = plan_geometry(detection, _geometry(TILTED, rotation=1), W, H)
    python = apply_geometry(_negative(), plan)
    try:  # da capo a fondo, con il motore Rust acceso
        native.configure(None, env={native.ENGINE_ENV: native.ENGINE_RUST})
        assert apply_geometry(_negative(), plan).tobytes() == python.tobytes()
    finally:
        native.configure(None)
