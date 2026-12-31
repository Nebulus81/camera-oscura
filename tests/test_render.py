"""Test di core/render.py: conversione e sviluppo separati, pixel identici ai riferimenti.

I riferimenti in data/render_reference.npz sono calcolati con la catena di conversione
"a mano" (vedi render_reference.py): qui si chiede l'uguaglianza bit per bit.
I confronti si fanno SENZA profilo di resa (rendering_profile=None) e con esposizione di
base 0. Il DNG non ha ritaglio e rotazione nei pixel (sono metadati): i confronti si fanno
sulle uscite nei pixel (JPEG, TIFF, anteprima) e per il DNG si controlla lo stesso
riferimento senza la geometria di sviluppo.
"""

from pathlib import Path

import sys

import numpy as np
import pytest
from render_reference import (
    ADJUSTMENT_CASES,
    REFERENCE_PATH,
    XYZ_TO_CAMERA,
    conversion_cases,
    flat_frame,
    geometry_cases,
    old_conversion,
    positive_image,
    roll_levels,
    sample_profile,
    synthetic_base,
    synthetic_negative,
)

from camera_oscura.core import adjustments, highlight_shoulder
from camera_oscura.core.adjustments import STAGE_CONVERSION, STAGE_DEVELOPMENT, AdjustmentError
from camera_oscura.core.flat_field import build_flat_field
from camera_oscura.core.render import (
    DEST_DNG,
    DEST_JPEG,
    DEST_PREVIEW,
    DEST_TIFF,
    METADATA,
    PIXELS,
    ROUTES,
    Scan,
    Settings,
    convert,
    develop,
    render,
)

REFERENCE = np.load(REFERENCE_PATH)


def _scan(use_flat=True, use_roll=True) -> Scan:
    return Scan(
        pixels=synthetic_negative(),
        xyz_to_camera=XYZ_TO_CAMERA,
        detection=None,
        base=synthetic_base(),
        flat=build_flat_field(flat_frame()) if use_flat else None,
        roll=roll_levels() if use_roll else None,
    )


def same_pixels(actual, expected):
    """Bit per bit su Windows. Sul Mac (ARM) numpy arrotonda in altro modo l'ultima cifra di circa il 2%
    dei valori (differenza massima misurata 4,2e-07): lì basta 1e-6."""
    if sys.platform == "win32":
        np.testing.assert_array_equal(actual, expected)
    else:
        np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-6)


# ---------------------------------------------------------------------------
# La tabella delle destinazioni
# ---------------------------------------------------------------------------
def test_routes_table():
    for route in ROUTES.values():
        assert route[STAGE_CONVERSION] == PIXELS  # la conversione è sempre nei pixel
    assert ROUTES[DEST_DNG][STAGE_DEVELOPMENT] == METADATA
    for destination in (DEST_TIFF, DEST_JPEG, DEST_PREVIEW):
        assert ROUTES[destination][STAGE_DEVELOPMENT] == PIXELS


# ---------------------------------------------------------------------------
# Pixel identici alla catena "a mano"
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("case", sorted(ADJUSTMENT_CASES))
def test_adjustments_identical_to_before(case):
    """Cursori: conversione + sviluppo nei pixel = il vecchio adjustments.apply."""
    settings = Settings(sample_profile(), adjustments=ADJUSTMENT_CASES[case], rendering_profile=None)
    converted = adjustments.apply(positive_image(), settings.adjustments, stage=STAGE_CONVERSION)
    for destination in (DEST_JPEG, DEST_TIFF, DEST_PREVIEW):
        out = develop(converted, settings, destination)
        same_pixels(out.pixels, REFERENCE[f"adjust_{case}"])
        assert out.xmp == {}


@pytest.mark.parametrize("case", sorted(conversion_cases()))
def test_conversion_identical_to_before(case):
    """La catena del motore contro la catena "a mano": stessi pixel, bit per bit.

    La geometria di sviluppo (ritaglio, raddrizzamento, rotazione, Rifletti)
    nel DNG è un metadato: il confronto si fa sulle uscite nei pixel con
    "solo fotogramma" (JPEG, TIFF, anteprima)."""
    use_flat, geometry, use_roll, ticked = conversion_cases()[case]
    scan = _scan(use_flat, use_roll)
    settings = Settings(sample_profile(), geometry=geometry_cases()[geometry],
                        use_roll_levels=ticked, rendering_profile=None)
    expected = REFERENCE[f"convert_{case}"]
    for destination in (DEST_JPEG, DEST_TIFF, DEST_PREVIEW):
        same_pixels(convert(scan, settings, destination).pixels, expected)
    same_pixels(convert(scan, settings).pixels, expected)


@pytest.mark.parametrize("case", sorted(conversion_cases()))
def test_dng_conversion_is_the_reference_before_turning(case):
    """Nel DNG gli stessi riferimenti, ma senza la geometria di sviluppo:
    senza fotogramma la scansione intera, nel verso della scansione. "turned" = il
    riferimento girato indietro; "angle" = come "plain" (l'angolo è in crs:CropAngle)."""
    use_flat, geometry, use_roll, ticked = conversion_cases()[case]
    scan = _scan(use_flat, use_roll)
    settings = Settings(sample_profile(), geometry=geometry_cases()[geometry],
                        use_roll_levels=ticked, rendering_profile=None)
    dng = convert(scan, settings, DEST_DNG)
    expected = REFERENCE[f"convert_{case}"]
    if geometry == "turned":  # un quarto di giro e Rifletti: si tornano indietro
        expected = np.rot90(expected[:, ::-1], k=1)
        assert dng.framing.orientation == 5
    if geometry == "angle":
        plain = Settings(sample_profile(), use_roll_levels=ticked, rendering_profile=None)
        expected = convert(scan, plain, DEST_TIFF).pixels
        assert dng.framing.has_crop and dng.framing.angle == pytest.approx(-3.0)
    same_pixels(_conversion_scale(dng), expected)


def _conversion_scale(dng):
    """I pixel del DNG nella scala della conversione: la scala delle luci li divide per 2^k
    (potenza di 2, quindi la moltiplicazione li riporta indietro bit per bit)."""
    return dng.pixels * np.float32(2.0**dng.highlights.headroom_stops)


def test_flat_field_checkbox_off_is_the_same_as_no_flat_field():
    settings = Settings(sample_profile(), use_flat_field=False)
    np.testing.assert_array_equal(
        render(_scan(use_flat=True), settings, DEST_DNG).pixels,
        render(_scan(use_flat=False), settings, DEST_DNG).pixels,
    )


# ---------------------------------------------------------------------------
# Una ricetta, due uscite
# ---------------------------------------------------------------------------
SLIDERS = {"balance_red": 30, "exposure": 1.0, "contrast": 20, "temperature": 5600}


def test_dng_keeps_development_as_metadata():
    """Nel DNG lo sviluppo non tocca i pixel: ci sono solo la conversione (con il
    bilanciamento canali) e i campi XMP con gli stessi numeri dei cursori."""
    scan = _scan()
    dng = render(scan, Settings(sample_profile(), adjustments=SLIDERS), DEST_DNG)
    only_conversion = convert(scan, Settings(sample_profile(), adjustments={"balance_red": 30}))
    k = convert(scan, Settings(sample_profile(), adjustments=SLIDERS), DEST_DNG).highlights.headroom_stops
    np.testing.assert_array_equal(dng.pixels * np.float32(2.0**k), only_conversion.pixels)
    # Esposizione di base e profilo di resa vanno nei metadati, non nei pixel (con i k
    # stop della scala delle luci)
    assert dng.baseline_exposure == only_conversion.baseline_exposure + k
    assert only_conversion.baseline_exposure != 0.0
    assert dng.rendering_profile.id == "neutro"
    assert dng.xmp["crs:Exposure2012"] == 1.0
    assert dng.xmp["crs:Contrast2012"] == 20
    assert dng.xmp["crs:Temperature"] == 5600  # kelvin, lo stesso numero del cursore
    assert dng.xmp["crs:Tint"] == 10  # la tinta al valore di partenza (come scattato)
    assert dng.xmp["crs:Highlights2012"] == 0
    assert not any("balance" in key for key in dng.xmp)


def test_jpeg_has_everything_in_the_pixels():
    """Nel JPEG: esposizione di base, poi i cursori, poi il profilo di resa con la spalla
    delle luci di Lightroom."""
    scan = _scan()
    settings = Settings(sample_profile(), adjustments=SLIDERS)
    jpeg = render(scan, settings, DEST_JPEG)
    exposure = convert(scan, settings).baseline_exposure
    converted = adjustments.apply(REFERENCE["convert_flat_roll"], SLIDERS, stage=STAGE_CONVERSION)
    gained = converted * np.float32(2.0**exposure)
    developed = adjustments.apply(gained, SLIDERS, stage=STAGE_DEVELOPMENT)
    expected = settings.rendering_profile.apply(developed, highlights=highlight_shoulder.compress)
    same_pixels(jpeg.pixels, expected)
    assert jpeg.xmp == {}
    assert jpeg.baseline_exposure == 0.0 and jpeg.rendering_profile is None  # già nei pixel


def test_convert_once_develop_many_times():
    """Per l'anteprima: una conversione, tanti sviluppi; il convertito non cambia."""
    settings = Settings(sample_profile(), adjustments=SLIDERS)
    converted = convert(_scan(), settings)
    before = converted.pixels.copy()
    preview = develop(converted.pixels, settings, DEST_PREVIEW)
    dng = develop(converted.pixels, settings, DEST_DNG, converted.baseline_exposure)
    np.testing.assert_array_equal(converted.pixels, before)
    assert dng.pixels is converted.pixels  # il DNG non copia i pixel
    assert not np.array_equal(preview.pixels, dng.pixels)
    assert converted.levels == roll_levels().levels


def test_the_scan_is_never_modified():
    scan = _scan()
    original = scan.pixels.copy()
    render(scan, Settings(sample_profile(), adjustments=SLIDERS), DEST_JPEG)
    np.testing.assert_array_equal(scan.pixels, original)


def test_errors_come_before_the_slow_part():
    with pytest.raises(ValueError, match="unknown_destination"):
        render(_scan(), Settings(sample_profile()), "png")
    with pytest.raises(AdjustmentError):
        render(_scan(), Settings(sample_profile(), adjustments={"exposure": 99}), DEST_DNG)


# ---------------------------------------------------------------------------
# Su una scansione vera (saltato se il rullino non c'è)
# ---------------------------------------------------------------------------
SESSION_2 = Path(__file__).parent.parent / "test_data" / "roll" / "session_b"
SCAN_07 = SESSION_2 / "scan_07.CR3"
FLAT_FIELD = SESSION_2 / "scan_09.CR3"


@pytest.mark.skipif(not SCAN_07.exists(), reason="scansioni del rullino non presenti")
def test_real_scan_identical_to_the_manual_chain():
    """scan_07 con campo piatto, fotogramma, base automatica e livelli del
    rullino: il motore dà gli stessi pixel della catena "a mano"."""
    from camera_oscura.core.film_base_auto import find_base_auto
    from camera_oscura.core.film_profiles import builtin_profiles
    from camera_oscura.core.flat_field import apply_flat_field, load_flat_field
    from camera_oscura.core.geometry import GeometrySettings, detect_frame
    from camera_oscura.core.inversion import Levels
    from camera_oscura.core.raw_io import load_linear
    from camera_oscura.core.roll_analysis import RollAnalysis

    image = load_linear(SCAN_07, half_size=True)
    matrix = image.info.xyz_to_camera
    detection = detect_frame(image.pixels, matrix,
                             find_base_auto(image.pixels, matrix, wide=True).base)
    flat = load_flat_field(FLAT_FIELD)
    base = find_base_auto(apply_flat_field(image.pixels, flat), matrix, uniform_light=True).base
    roll = RollAnalysis(levels=Levels(black=(-0.034, -0.042, -0.063), white=(0.980, 1.168, 1.366)),
                        axis=None, used=())
    profile = builtin_profiles()["kodak-gold-200"]
    geometry = GeometrySettings(rotation=1)

    expected = old_conversion(image.pixels, flat, base, geometry, roll, True, profile,
                              detection=detection, xyz_to_camera=matrix)
    scan = Scan(image.pixels, matrix, detection, base, flat=flat, roll=roll)
    out = convert(scan, Settings(profile, geometry=geometry), DEST_TIFF)
    np.testing.assert_array_equal(out.pixels, expected)
    # Nel DNG la scansione intera (bordi veri), ritaglio e rotazione nei metadati
    dng = render(scan, Settings(profile, geometry=geometry), DEST_DNG)
    assert dng.pixels.shape == image.pixels.shape
    assert dng.framing.has_crop and dng.framing.orientation == 6
