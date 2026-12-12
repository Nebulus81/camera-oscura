"""La grana (core/adjustments/grain.py). Formati e valori di partenza verificati in
Lightroom. Valori di riferimento dei test:
33 / 12 / 80 e gli estremi, mai 40 (su scan_07 è già una grana forte)."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from camera_oscura.core import adjustments
from camera_oscura.core.adjustments import (
    PANEL_EFFECTS,
    PANEL_LABELS,
    STAGE_DEVELOPMENT,
    XMP_INTEGER,
    AdjustmentError,
)
from camera_oscura.core.adjustments import grain
from camera_oscura.core.export.xmp import development_xmp
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.render import DEST_DNG, DEST_PREVIEW, Settings, develop
from camera_oscura.core.settings_io import (
    ERR_INVALID_VALUE,
    ERR_UNKNOWN_PARAMETER,
    SettingsError,
    before_settings,
    settings_from_dict,
    settings_to_dict,
)

FILM = builtin_profiles()["generic-c41"]
MOVED = {"grain_amount": 33, "grain_size": 12, "grain_roughness": 80}


def _grey(height: int, width: int, value: float = 0.18) -> np.ndarray:
    return np.full((height, width, 3), value, dtype=np.float32)


def _stops(out: np.ndarray, inp: np.ndarray) -> np.ndarray:
    """La grana in stop, canale verde (i tre canali hanno lo stesso fattore)."""
    return np.log2(out[..., 1] / inp[..., 1])


# ---------------------------------------------------------------- registro e XMP
def test_module_registered_as_lightroom():
    (module,) = adjustments.modules(PANEL_EFFECTS)
    assert module.stage == STAGE_DEVELOPMENT and module.uses_region
    assert PANEL_LABELS[PANEL_EFFECTS] == "Effects"
    got = {p.id: (p.minimum, p.maximum, p.default, p.xmp, p.xmp_format) for p in module.parameters}
    assert got == {
        "grain_amount": (0, 100, 0, "crs:GrainAmount", XMP_INTEGER),
        "grain_size": (0, 100, 25, "crs:GrainSize", XMP_INTEGER),
        "grain_roughness": (0, 100, 50, "crs:GrainFrequency", XMP_INTEGER),
    }
    # Dopo il pannello Base: la grana si applica sull'immagine già regolata
    assert adjustments.modules(stage=STAGE_DEVELOPMENT)[-1] is module


@pytest.mark.parametrize("values, expected", [
    ({}, ("0", "25", "50")),  # partenza: sempre tutti e tre i campi, interi senza segno
    (MOVED, ("33", "12", "80")),
    ({"grain_amount": 100, "grain_size": 0, "grain_roughness": 100}, ("100", "0", "100")),
    ({"grain_amount": 12.5, "grain_size": 0.4, "grain_roughness": 99.5}, ("13", "0", "100")),
])
def test_xmp_fields(values, expected):
    packet = development_xmp(adjustments.xmp_values(values)).decode("utf-8")
    for name, text in zip(("crs:GrainAmount", "crs:GrainSize", "crs:GrainFrequency"), expected):
        assert f'{name}="{text}"' in packet
    assert "GrainSeed" not in packet  # lo aggiunge Lightroom solo se la grana si muove lì


def test_dng_pixels_untouched():
    """Nel DNG la grana è solo metadato: i pixel sono quelli della conversione."""
    pixels = _grey(20, 30, 0.3)
    rendered = develop(pixels, Settings(FILM, adjustments=MOVED), DEST_DNG, 1.0)
    assert rendered.pixels is pixels
    assert rendered.xmp["crs:GrainAmount"] == 33


# ---------------------------------------------------------------- errori voluti
@pytest.mark.parametrize("values", [
    {"grain_amount": 150}, {"grain_size": -10}, {"grain_roughness": 250},  # come il DNG F
    {"grain_amount": float("nan")}, {"grain_amount": True}, {"grain_amount": "40"},
])
def test_out_of_range_or_wrong_type_refused(values):
    """Lightroom ignora tutta la grana fuori scala: noi non la scriviamo mai."""
    with pytest.raises(AdjustmentError):
        adjustments.check(values)
    data = settings_to_dict(Settings(FILM))
    data["adjustments"] = values
    with pytest.raises(SettingsError) as error:
        settings_from_dict(data)
    assert error.value.code == ERR_INVALID_VALUE


def test_unknown_grain_parameter_refused():
    data = settings_to_dict(Settings(FILM))
    data["adjustments"] = {"grain_seed": 7}
    with pytest.raises(SettingsError) as error:
        settings_from_dict(data)
    assert error.value.code == ERR_UNKNOWN_PARAMETER


def test_old_settings_without_grain_still_load():
    """Impostazioni salvate senza i cursori della grana: la grana parte dai valori di partenza."""
    data = settings_to_dict(Settings(FILM, adjustments={"exposure": 0.5}))
    data["adjustments"] = {"exposure": 0.5}
    loaded = settings_from_dict(data)
    assert adjustments.check(loaded.adjustments)["grain_amount"] == 0


def test_strip_outside_the_image_refused():
    with pytest.raises(ValueError):
        grain.apply_grain(_grey(10, 10), adjustments.check(MOVED), region=(95, 100))


# ---------------------------------------------------------------- pixel
@pytest.mark.parametrize("values", [{}, {"grain_amount": 0, "grain_size": 90, "grain_roughness": 3}])
def test_amount_zero_is_identical(values):
    image = np.random.default_rng(1).random((40, 60, 3), dtype=np.float32)
    assert np.array_equal(adjustments.apply(image, values), image)


def test_same_grain_every_time_and_input_untouched():
    image = _grey(300, 450)
    copy = image.copy()
    first = adjustments.apply(image, MOVED)
    second = adjustments.apply(image, MOVED)
    assert np.array_equal(first, second) and np.array_equal(image, copy)
    assert not np.array_equal(first, image)
    # i tre canali hanno lo stesso fattore: nessun cambio di colore
    assert np.allclose(first[..., 0], first[..., 2])


def test_strips_identical_to_whole_image():
    """L'anteprima intera si sviluppa a strisce di 64 righe (ui/develop/preview_job.py)."""
    image = np.random.default_rng(2).random((200, 300, 3), dtype=np.float32)
    settings = Settings(FILM, adjustments=MOVED)
    whole = develop(image, settings, DEST_PREVIEW, 1.0).pixels
    strips = np.concatenate([develop(image[r:r + 64], settings, DEST_PREVIEW, 1.0, region=(r, 200)).pixels
                             for r in range(0, 200, 64)])
    assert np.array_equal(whole, strips)


@pytest.mark.parametrize("size, roughness", [(0, 0), (25, 50), (100, 100)])
def test_mean_brightness_kept(size, roughness):
    out = adjustments.apply(_grey(600, 900), {"grain_amount": 100, "grain_size": size, "grain_roughness": roughness})
    assert float(out[..., 1].mean(dtype=np.float64)) == pytest.approx(0.18, rel=0.02)


@pytest.mark.parametrize("values", [
    {"grain_amount": 100, "grain_size": 0, "grain_roughness": 0},
    {"grain_amount": 100, "grain_size": 100, "grain_roughness": 100},
    {"grain_amount": 100, "grain_size": 100, "grain_roughness": 0},
    {"grain_amount": 1, "grain_size": 0, "grain_roughness": 100},
])
def test_extremes_finite_and_never_negative(values):
    image = _grey(240, 360)
    image[:20] = 0.0  # nero: resta nero (la grana moltiplica)
    image[-20:] = 3.0  # luci oltre il bianco: non si tagliano
    out = adjustments.apply(image, values)
    assert np.isfinite(out).all() and (out >= 0).all()
    assert (out[:20] == 0).all() and out[-20:].max() > 3.0


@pytest.mark.parametrize("shape", [(1, 1), (1, 5), (2, 3), (7, 1)])
def test_tiny_frames(shape):
    out = adjustments.apply(_grey(*shape), {"grain_amount": 100, "grain_size": 100, "grain_roughness": 100})
    assert out.shape == (*shape, 3) and np.isfinite(out).all() and (out > 0).all()


@pytest.mark.parametrize("size", [0, 25, 100])
def test_grain_in_proportion_to_the_photo(size):
    """Export grande rimpicciolito alla misura dell'anteprima ≈ grana dell'anteprima."""
    values = {"grain_amount": 60, "grain_size": size, "grain_roughness": 50}
    big_in, small_in = _grey(2400, 3600), _grey(800, 1200)
    big = adjustments.apply(big_in, values)
    reduced = cv2.resize(big, (1200, 800), interpolation=cv2.INTER_AREA)  # media, come resize_long_side
    small = adjustments.apply(small_in, values)
    ratio = _stops(reduced, small_in).std() / _stops(small, small_in).std()
    assert 0.75 < ratio < 1.33, ratio


def test_bigger_size_and_roughness_mean_coarser_grain():
    """Più Dimensione o più Ruvidezza = più grana a bassa frequenza (che resta sfocando)."""
    def coarse(values):
        image = _grey(600, 900)
        g = _stops(adjustments.apply(image, {"grain_amount": 60, **values}), image)
        return cv2.GaussianBlur(g, (0, 0), 4).std() / g.std()

    assert coarse({"grain_size": 80, "grain_roughness": 50}) > coarse({"grain_size": 10, "grain_roughness": 50})
    # Ruvidezza a Dimensione 75: granelli veri di 2 e 4 px su 900. A Dimensione 25 tutti e due gli
    # strati sono rumore per pixel su un'immagine così piccola e il confronto dipendeva dal seme
    # (passava con circa metà dei semi); qui su 200 semi il rapporto è almeno 1,53.
    assert coarse({"grain_size": 75, "grain_roughness": 100}) > 1.3 * coarse({"grain_size": 75, "grain_roughness": 0})


def test_before_has_no_grain():
    """Il "prima" del confronto è la foto come importata: senza grana."""
    before = before_settings(Settings(FILM, adjustments=MOVED))
    assert adjustments.check(before.adjustments)["grain_amount"] == 0
