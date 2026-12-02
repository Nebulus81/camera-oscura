"""Profili di resa: formato del file, curva, metodo "RGB tone", esposizione di
base, tag nel DNG e campo crs:CameraProfile. Dati sintetici, nessun file di prova."""

import xml.etree.ElementTree as ET

import numpy as np
import pytest
import rawpy
import tifffile

from camera_oscura.core.color import (
    PROPHOTO_LUMINANCE,
    XYZ_D50_TO_PROPHOTO,
    apply_matrix,
    balanced_camera_to_prophoto,
)
from camera_oscura.core.export.dng import ILLUMINANT_D50, DngColor, write_linear_dng
from camera_oscura.core.export.xmp import development_xmp
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.inversion import Levels, invert
from camera_oscura.core.render import (
    DEST_DNG,
    DEST_PREVIEW,
    EXPOSURE_TARGET,
    Settings,
    baseline_exposure,
    develop,
    median_luminance,
)
from camera_oscura.core.rendering_profiles import (
    DNG_CURVE_SAMPLES,
    ERR_INVALID_VALUE,
    ERR_MISSING_FIELD,
    ERR_UNSUPPORTED_VERSION,
    MIDDLE_GREY,
    RenderingProfileError,
    builtin_rendering_profiles,
    default_rendering_profile,
    profile_from_dict,
)
from camera_oscura.core.roll_analysis import FrameStats, RollAnalysis, analyze_roll

NEUTRO = default_rendering_profile()
# Una matrice XYZ -> fotocamera qualunque, non diagonale: i canali si mescolano come nel vero
XYZ_TO_CAMERA = np.array([[0.67, -0.07, -0.07], [-0.40, 1.15, 0.27], [-0.07, 0.16, 0.56]])


def _data(**changes) -> dict:
    data = {
        "schema_version": 1, "id": "prova", "name": "Prova (Camera Oscura)", "label": "Prova",
        "default": True, "copyright": "Camera Oscura",
        "tone_curve": {"unit": "stops", "points": [[-4.0, -4.4], [-0.5, 0.0], [1.0, 1.4]]},
    }
    data.update(changes)
    return data


# ---------------------------------------------------------------------------
# Il file
# ---------------------------------------------------------------------------
def test_builtin_profiles():
    profiles = builtin_rendering_profiles()
    assert list(profiles) == ["neutro"]  # v0.1: solo il Neutro (Standard e Vivido in v0.2)
    assert NEUTRO.id == "neutro" and NEUTRO.default
    assert NEUTRO.name == "Neutro (Camera Oscura)"
    assert NEUTRO.copyright == "Camera Oscura"


@pytest.mark.parametrize("name", ["Camera Oscura Neutro", "Camera Neutral"])
def test_name_cannot_start_with_camera(name):
    """Lightroom traduce "Camera " all'inizio dei nomi ("Fotocamera Oscura (prova)")."""
    with pytest.raises(RenderingProfileError) as error:
        profile_from_dict(_data(name=name))
    assert error.value.code == ERR_INVALID_VALUE


@pytest.mark.parametrize("points", [
    [[0.0, 0.0], [-1.0, -1.0]],  # ingressi non crescenti
    [[-1.0, 0.0], [0.0, -0.5]],  # uscite non crescenti
    [[3.0, 2.0]],  # oltre il bianco
    [],
    [[1.0]],
])
def test_bad_points(points):
    with pytest.raises(RenderingProfileError) as error:
        profile_from_dict(_data(tone_curve={"unit": "stops", "points": points}))
    assert error.value.code == ERR_INVALID_VALUE


def test_other_errors():
    with pytest.raises(RenderingProfileError) as error:
        profile_from_dict(_data(schema_version=2))
    assert error.value.code == ERR_UNSUPPORTED_VERSION
    data = _data()
    del data["tone_curve"]
    with pytest.raises(RenderingProfileError) as error:
        profile_from_dict(data)
    assert error.value.code == ERR_MISSING_FIELD
    with pytest.raises(RenderingProfileError):
        profile_from_dict(_data(name="Neutro · Camera Oscura"))  # solo ASCII nel DNG
    with pytest.raises(RenderingProfileError):
        profile_from_dict(_data(id="Neutro"))


# ---------------------------------------------------------------------------
# La curva
# ---------------------------------------------------------------------------
def test_curve_ends_and_monotone():
    x = np.linspace(0.0, 1.2, 5001)
    y = NEUTRO.curve(x)
    assert y[0] == 0.0 and NEUTRO.curve(np.array([1.0]))[0] == 1.0
    assert np.all(y[x >= 1.0] == 1.0)
    assert np.all(np.diff(y) >= 0)


def test_curve_passes_through_points():
    points = NEUTRO.points
    out = NEUTRO.curve_stops(points[:, 0])
    np.testing.assert_allclose(out, points[:, 1], atol=1e-12)


def test_samples_for_the_dng():
    samples = NEUTRO.curve_samples()
    assert samples.shape == (DNG_CURVE_SAMPLES, 2)
    assert tuple(samples[0]) == (0.0, 0.0) and tuple(samples[-1]) == (1.0, 1.0)
    assert np.all(np.diff(samples[:, 0]) > 0) and np.all(np.diff(samples[:, 1]) >= 0)


def test_samples_are_dense_enough():
    """Unire i campioni con rette (anteprima) invece che con la curva esatta sbaglia meno di
    0,002 stop da 8 stop sotto il grigio al bianco: Lightroom, che li unisce con una sua
    curva, dà lo stesso risultato."""
    samples = NEUTRO.curve_samples()
    x = MIDDLE_GREY * 2.0 ** np.linspace(-8.0, 2.47, 20000)
    joined = np.interp(x, samples[:, 0], samples[:, 1])
    assert np.abs(np.log2(joined / NEUTRO.curve(x))).max() < 0.002


def test_inverse():
    for value in (0.01, 0.18, 0.5):
        assert NEUTRO.curve(np.array([NEUTRO.inverse(value)]))[0] == pytest.approx(value, rel=2e-3)


# ---------------------------------------------------------------------------
# Il metodo "RGB tone"
# ---------------------------------------------------------------------------
def test_grey_gets_the_curve():
    grey = np.full((2, 2, 3), 0.18, dtype=np.float32)
    out = NEUTRO.apply(grey)
    samples = NEUTRO.curve_samples()
    np.testing.assert_allclose(out, np.interp(0.18, samples[:, 0], samples[:, 1]), rtol=1e-5)


def test_hue_is_kept():
    """Il canale più alto e il più basso seguono la curva, quello di mezzo resta alla stessa
    distanza relativa: la tinta (HSV) non cambia."""
    rng = np.random.default_rng(1)
    image = rng.uniform(0.0, 1.0, (40, 40, 3)).astype(np.float32)
    out = NEUTRO.apply(image)
    samples = NEUTRO.curve_samples()
    curve = lambda v: np.interp(v, samples[:, 0], samples[:, 1])  # noqa: E731
    np.testing.assert_allclose(out.max(axis=2), curve(image.max(axis=2)), atol=1e-6)
    np.testing.assert_allclose(out.min(axis=2), curve(image.min(axis=2)), atol=1e-6)
    before = (np.median(image, axis=2) - image.min(axis=2)) / (image.max(axis=2) - image.min(axis=2))
    after = (np.median(out, axis=2) - out.min(axis=2)) / (out.max(axis=2) - out.min(axis=2))
    np.testing.assert_allclose(after, before, atol=1e-4)


def test_channels_are_limited_first():
    """Come nel formato DNG: ogni canale limitato a 0..1 prima della curva."""
    image = np.array([[[1.5, 0.5, -0.1]]], dtype=np.float32)
    expected = NEUTRO.apply(np.array([[[1.0, 0.5, 0.0]]], dtype=np.float32))
    np.testing.assert_array_equal(NEUTRO.apply(image), expected)
    assert NEUTRO.apply(image).max() <= 1.0


# ---------------------------------------------------------------------------
# Esposizione di base
# ---------------------------------------------------------------------------
LEVELS = Levels(black=(-0.03, -0.04, -0.06), white=(0.98, 1.17, 1.37))
MEDIAN = (0.45, 0.55, 0.62)


def test_roll_median_and_dict():
    frames = {
        "a": FrameStats((0.0, 0.0, -0.01), (0.84, 1.0, 1.17), 0.7, median=(0.3, 0.4, 0.5)),
        "b": FrameStats((0.0, 0.0, -0.01), (0.84, 1.0, 1.17), 0.7, median=(0.5, 0.6, 0.7)),
        "c": FrameStats((0.0, 0.0, -0.01), (0.84, 1.0, 1.17), 0.7, median=(0.4, 0.9, 0.6)),
    }
    roll = analyze_roll(frames)
    assert roll.median == pytest.approx((0.4, 0.6, 0.6))
    again = RollAnalysis.from_dict(roll.to_dict())
    assert again.median == roll.median
    old = roll.to_dict()
    old["schema_version"] = 1
    del old["median"]
    assert RollAnalysis.from_dict(old).median is None  # i file della versione 1 si leggono ancora


def test_baseline_exposure_brings_the_median_to_middle_grey():
    """La densità mediana del rullino, dopo esposizione di base e profilo, è il grigio medio."""
    film = builtin_profiles()["kodak-gold-200"]
    roll = RollAnalysis(levels=LEVELS, axis=None, used=(), median=MEDIAN)
    settings = Settings(film)
    divided = np.full((4, 4, 3), 0.5, dtype=np.float32)  # non usato: c'è la mediana del rullino
    ev = baseline_exposure(divided, roll, LEVELS, settings, XYZ_TO_CAMERA)
    luminance = median_luminance(MEDIAN, LEVELS, film, XYZ_TO_CAMERA)
    # Un grigio con la luminanza della mediana diventa il grigio medio
    grey = np.full((2, 2, 3), luminance, dtype=np.float32)
    out = develop(grey, settings, DEST_PREVIEW, ev).pixels
    np.testing.assert_allclose(out, EXPOSURE_TARGET, rtol=3e-3)
    # La luminanza è quella del positivo vero (stessa catena della conversione)
    transmission = np.power(10.0, -np.array(MEDIAN, dtype=np.float32)).reshape(1, 1, 3)
    positive = apply_matrix(invert(transmission, LEVELS, film_gamma=film.film_gamma),
                            balanced_camera_to_prophoto(XYZ_TO_CAMERA))
    assert luminance == pytest.approx(float(positive[0, 0] @ PROPHOTO_LUMINANCE), rel=1e-5)
    # Senza profilo la regola è la stessa, senza curva
    linear = baseline_exposure(divided, roll, LEVELS, Settings(film, rendering_profile=None), XYZ_TO_CAMERA)
    assert linear == pytest.approx(np.log2(EXPOSURE_TARGET / luminance))
    # Spunta del rullino tolta: la mediana del fotogramma
    own = baseline_exposure(divided, roll, LEVELS, Settings(film, use_roll_levels=False), XYZ_TO_CAMERA)
    assert own != ev


def test_dng_destination_keeps_exposure_and_profile_as_metadata():
    pixels = np.full((2, 2, 3), 0.05, dtype=np.float32)
    out = develop(pixels, Settings(builtin_profiles()["generic-c41"]), DEST_DNG, 2.07)
    assert out.pixels is pixels
    assert out.baseline_exposure == 2.07 and out.rendering_profile is NEUTRO


# ---------------------------------------------------------------------------
# Nel DNG e nell'XMP
# ---------------------------------------------------------------------------
def test_profile_tags_in_dng(tmp_path):
    rng = np.random.default_rng(0)
    pixels = rng.uniform(0.0, 0.8, (40, 60, 3)).astype(np.float32)
    path = tmp_path / "neutro.dng"
    color = DngColor(XYZ_D50_TO_PROPHOTO, ILLUMINANT_D50, (1.0, 1.0, 1.0), baseline_exposure=2.07)
    write_linear_dng(path, pixels, color, rendering_profile=NEUTRO,
                     xmp=development_xmp({"crs:Temperature": 5002, "crs:Tint": 10}, NEUTRO.name))
    with tifffile.TiffFile(path) as tif:
        tags = tif.pages[0].tags
        assert tags[50936].value == "Neutro (Camera Oscura)"  # ProfileName
        curve = np.array(tags[50940].value, dtype=np.float64).reshape(-1, 2)  # ProfileToneCurve
        np.testing.assert_allclose(curve, NEUTRO.curve_samples(), atol=1e-6)
        assert tags[50941].value == 0  # ProfileEmbedPolicy
        assert tags[50942].value == "Camera Oscura"  # ProfileCopyright
        assert tags[51110].value == 1  # DefaultBlackRender = None
        num, den = tags[50730].value
        assert num / den == pytest.approx(2.07)  # BaselineExposure
        xmp = bytes(tags[700].value).decode("utf-8")
    description = ET.fromstring(xmp[xmp.index("<x:xmpmeta"):xmp.index("</x:xmpmeta>") + 12]).find(
        ".//{http://www.w3.org/1999/02/22-rdf-syntax-ns#}Description")
    crs = "{http://ns.adobe.com/camera-raw-settings/1.0/}"
    assert description.get(crs + "CameraProfile") == "Neutro (Camera Oscura)"
    assert description.get(crs + "WhiteBalance") == "As Shot"
    with rawpy.imread(str(path)) as raw:  # LibRaw lo legge ancora, pixel invariati
        rgb = raw.postprocess(
            gamma=(1, 1), no_auto_bright=True, use_camera_wb=False,
            user_wb=[1, 1, 1, 1], output_color=rawpy.ColorSpace.raw,
            output_bps=16, adjust_maximum_thr=0.0,
        )
    assert np.abs(rgb.astype(np.float64) / 65535 - pixels).max() < 1e-5
