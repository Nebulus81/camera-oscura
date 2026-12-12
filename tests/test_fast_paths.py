"""Le parti scritte per la velocità danno gli stessi byte delle formule semplici.

Ogni test confronta la funzione dell'app con la sua formula semplice (scritta qui come
riferimento) su dati con i casi difficili: zeri, grigi esatti (tre canali uguali), valori
oltre 1, valori minuscoli e negativi. Il confronto è sui byte (anche -0.0 contro 0.0).
"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from camera_oscura.catalog.previews import display_srgb, screen_and_histogram
from camera_oscura.core import adjustments, highlight_shoulder
from camera_oscura.core.color import (
    PROPHOTO_LUMINANCE, PROPHOTO_TO_SRGB, SRGB_TO_XYZ_D65, apply_matrix, channel_max, channel_min, srgb_encode,
)
from camera_oscura.core.export import film_frame as ff
from camera_oscura.core.geometry import GeometrySettings, apply_geometry, plan_geometry
from camera_oscura.core.geometry.transform import STRIP_ROWS, CanvasPlan, apply_canvas
from camera_oscura.core.histogram import MAX_PIXELS, compute_histogram, count_levels
from camera_oscura.core.inversion import MAX_OVER_WHITE, Levels, invert, to_density
from camera_oscura.core.rendering_profiles import default_rendering_profile


def _same(a: np.ndarray, b: np.ndarray) -> None:
    a, b = np.asarray(a), np.asarray(b)
    assert a.dtype == b.dtype and a.shape == b.shape
    assert a.tobytes() == b.tobytes()


def _image(height=300, width=400, seed=7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    image = rng.uniform(0.0, 1.6, (height, width, 3)).astype(np.float32)
    image[:20] = rng.uniform(0.0, 1.6, (20, width, 1)).astype(np.float32)  # grigi esatti
    image[20:30] = 0.0
    image[30:40] = rng.uniform(0.0, 0.003, (10, width, 3)).astype(np.float32)  # sotto la soglia sRGB
    image[40:45, :, 1] = -0.01  # rumore sotto il nero
    image[45:50] = 20.0  # oltre il tetto delle luci
    return image


# --------------------------------------------------------------------------- formule semplici
def _old_srgb(linear):
    x = np.clip(linear, 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def _old_display(prophoto):
    srgb = apply_matrix(np.ascontiguousarray(prophoto, dtype=np.float32), PROPHOTO_TO_SRGB)
    return np.round(np.clip(_old_srgb(srgb), 0.0, 1.0) * 255).astype(np.uint8)


def _old_profile_apply(profile, image, highlights):
    samples = profile.curve_samples()
    xs, ys = samples[:, 0].astype(np.float32), samples[:, 1].astype(np.float32)
    top = 1.0 if highlights is None else 16.0
    out = np.clip(image, 0.0, top).astype(np.float32)
    high, low = out.max(axis=2), out.min(axis=2)
    if highlights is None:
        high_t, low_t = np.interp(high, xs, ys).astype(np.float32), np.interp(low, xs, ys).astype(np.float32)
    else:
        high_t = np.interp(highlights(high), xs, ys).astype(np.float32)
        low_t = np.interp(highlights(low), xs, ys).astype(np.float32)
    span = high - low
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(span[..., None] > 0, (out - low[..., None]) / span[..., None], 0.0)
    out = low_t[..., None] + (high_t - low_t)[..., None] * ratio
    return np.where(span[..., None] > 0, out, high_t[..., None]).astype(np.float32)


def _old_invert(divided, levels, film_gamma):
    black, white = np.array(levels.black, np.float32), np.array(levels.white, np.float32)
    scene_range = float(np.mean(white - black)) / film_gamma
    density = -np.log10(np.maximum(divided, 1e-6, dtype=np.float32))
    normalized = (density - black) / (white - black)
    ceiling = np.log10(1.0 + MAX_OVER_WHITE * (10.0**scene_range - 1.0)) / scene_range
    np.minimum(normalized, np.float32(ceiling), out=normalized)
    positive = np.power(np.float32(10.0), normalized * np.float32(scene_range))
    positive -= 1.0
    positive /= np.float32(10.0**scene_range - 1.0)
    return positive


def _old_saturation(image, saturation):
    image = image.copy()
    amount = np.full(image.shape[:2], 1.0 + saturation / 100.0, dtype=np.float32)
    centre = np.einsum("hwc,c->hw", image, PROPHOTO_LUMINANCE.astype(np.float32))
    image -= centre[..., None]
    negative = np.minimum(image.min(axis=2), np.float32(0.0))
    with np.errstate(divide="ignore", invalid="ignore"):
        limit = np.where(negative < 0, centre / -negative, np.inf)
    np.minimum(amount, np.maximum(limit, 1.0), out=amount, where=amount > 1.0)
    image *= amount[..., None]
    image += centre[..., None]
    return image


def _old_remap(pixels, out_shape, source_points, border):
    out = np.empty(out_shape, dtype=pixels.dtype)
    height, width = out_shape[:2]
    xs = np.arange(width, dtype=np.float64) + 0.5
    for start in range(0, height, STRIP_ROWS):
        stop = min(height, start + STRIP_ROWS)
        grid_x, grid_y = np.meshgrid(xs, np.arange(start, stop, dtype=np.float64) + 0.5)
        sx, sy = source_points(grid_x, grid_y)
        out[start:stop] = cv2.remap(pixels, (sx - 0.5).astype(np.float32), (sy - 0.5).astype(np.float32),
                                    interpolation=cv2.INTER_CUBIC, borderMode=border,
                                    borderValue=0).reshape(out[start:stop].shape)
    np.maximum(out, 0, out=out)
    return out


# --------------------------------------------------------------------------- confronti
def test_channel_max_and_min_are_max_and_min_over_the_channels():
    image = _image()
    _same(channel_max(image), image.max(axis=2))
    _same(channel_min(image), image.min(axis=2))
    _same(channel_max(image[::3, ::2]), image[::3, ::2].max(axis=2))  # anche su viste a passi


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_srgb_encode_and_screen_image_as_before(dtype):
    image = _image().astype(dtype)
    _same(srgb_encode(image), _old_srgb(image))
    _same(display_srgb(image), _old_display(image))


@pytest.mark.parametrize("shoulder", [False, True])
def test_rendering_profile_as_before(shoulder):
    profile = default_rendering_profile()
    image = _image()
    compress = highlight_shoulder.compress if shoulder else None
    _same(profile.apply(image, highlights=compress), _old_profile_apply(profile, image, compress))


def test_inversion_as_before():
    divided = np.clip(_image(), 0.0, None) * np.float32(0.9)
    divided[0:5] = 0.0  # fuori dalla pellicola: trasmissione nulla
    levels = Levels(black=(0.05, 0.04, 0.06), white=(1.9, 2.1, 2.4))
    _same(invert(divided, levels, film_gamma=0.6), _old_invert(divided, levels, 0.6))
    _same(to_density(divided), -np.log10(np.maximum(divided, 1e-6, dtype=np.float32)))
    assert divided[0, 0, 0] == 0.0  # l'ingresso non si tocca


@pytest.mark.parametrize("saturation", [-60.0, 40.0, 100.0])
def test_saturation_as_before(saturation):
    image = np.clip(_image(), 0.0, None)
    _same(adjustments.apply(image, {"saturation": saturation}), _old_saturation(image, saturation))


def test_histogram_as_before():
    image = _image()
    histogram = compute_histogram(image)
    linear = apply_matrix(np.ascontiguousarray(image, dtype=np.float32), PROPHOTO_TO_SRGB)
    assert histogram.highlights_clipped == float(np.mean(linear.max(axis=2) > 1.0))
    assert histogram.shadows_clipped == float(np.mean(linear.max(axis=2) < 0.5 / 255))


RAW = Path(__file__).parent.parent / "test_data" / "roll" / "session_b" / "scan_07.CR3"


@pytest.mark.skipif(not RAW.exists(), reason="file di prova non presente")
def test_raw_reading_as_before():
    """Lettura lineare: gli stessi valori della formula semplice (16 bit di LibRaw / 65535), divisione sul posto."""
    import rawpy

    from camera_oscura.core.raw_io import load_linear

    with rawpy.imread(str(RAW)) as raw:
        rgb16 = raw.postprocess(gamma=(1, 1), no_auto_bright=True, use_camera_wb=False, use_auto_wb=False,
                                user_wb=[1.0, 1.0, 1.0, 1.0], output_color=rawpy.ColorSpace.raw, output_bps=16,
                                half_size=True, adjust_maximum_thr=0.0)
    _same(load_linear(RAW, half_size=True).pixels, rgb16.astype(np.float32) / 65535.0)


def test_resampling_as_before():
    """Fotogramma (angolo a mano) e scansione intera (prospettiva e curvatura): una riga di x e
    una colonna di y danno gli stessi punti delle griglie intere."""
    pixels = np.clip(_image(330, 420), 0.0, 4.0)
    plan = plan_geometry(None, GeometrySettings(angle=7.0), 420, 330)
    expected = _old_remap(pixels, (plan.height, plan.width, 3), plan.source_points, cv2.BORDER_CONSTANT)
    _same(apply_geometry(pixels, plan), expected)

    unit = np.array([(0, 0), (1, 0), (1, 1), (0, 1)], dtype=np.float32)
    quad = np.array([(30, 25), (395, 40), (380, 300), (20, 310)], dtype=np.float32)
    homography = cv2.getPerspectiveTransform(unit, quad).astype(np.float64)
    canvas = CanvasPlan(420, 330, homography, center=(205.0, 170.0), angle=0.03, frame_size=(360.0, 275.0),
                        bows=(0.01, -0.008, 0.012, 0.0))
    _same(apply_canvas(pixels, canvas), _old_remap(pixels, pixels.shape, canvas.source_points, cv2.BORDER_REPLICATE))


# --------------------------------------------------------------------------- istogramma e cornice
def _old_histogram(prophoto, bins=256):
    """compute_histogram nella forma semplice: conti sRGB propri e np.histogram."""
    pixels = prophoto.shape[0] * prophoto.shape[1]
    step = max(1, int(np.ceil(np.sqrt(pixels / MAX_PIXELS))))
    linear = apply_matrix(np.ascontiguousarray(prophoto[::step, ::step], dtype=np.float32), PROPHOTO_TO_SRGB)
    top = channel_max(linear)
    encoded = srgb_encode(linear)
    luminance = srgb_encode(linear @ SRGB_TO_XYZ_D65[1].astype(np.float32))

    def count(values):
        return np.histogram(values, bins=bins, range=(0.0, 1.0))[0]

    return (count(encoded[..., 0]), count(encoded[..., 1]), count(encoded[..., 2]), count(luminance),
            float(np.mean(top > 1.0)), float(np.mean(top < 0.5 / 255)))


def _same_histogram(histogram, old) -> None:
    for counts, expected in zip((histogram.red, histogram.green, histogram.blue, histogram.luminance), old[:4]):
        _same(counts, expected)
    assert (histogram.highlights_clipped, histogram.shadows_clipped) == old[4:]


def _level_edges() -> np.ndarray:
    """Valori sui bordi dei livelli e subito accanto, 0 e 1, fuori da 0..1, NaN, infiniti."""
    edges = np.arange(257, dtype=np.float32) / 256
    near = np.concatenate([np.nextafter(edges, np.float32(-1)), np.nextafter(edges, np.float32(2))])
    special = np.array([0.0, -0.0, 1.0, np.nextafter(np.float32(1), np.float32(2)), -1e-8, np.nan, np.inf,
                        -np.inf, 1e-45, 2.0, -2.0], dtype=np.float32)
    noise = np.random.default_rng(3).uniform(-0.1, 1.1, 60_000).astype(np.float32)
    return np.concatenate([edges, near, special, noise])


@pytest.mark.parametrize("bins", [256, 64, 1, 100, 255])
def test_count_levels_is_np_histogram(bins):
    values = _level_edges()
    _same(count_levels(values, bins), np.histogram(values, bins=bins, range=(0.0, 1.0))[0])
    grid = values[:60_000].reshape(200, 100, 3)[..., 1]  # vista a passi, come un canale dell'immagine
    _same(count_levels(grid, bins), np.histogram(grid, bins=bins, range=(0.0, 1.0))[0])
    _same(count_levels(values.astype(np.float64), bins),  # float64: la strada di np.histogram
          np.histogram(values.astype(np.float64), bins=bins, range=(0.0, 1.0))[0])
    _same(count_levels(values[:0], bins), np.histogram(values[:0], bins=bins, range=(0.0, 1.0))[0])


@pytest.mark.parametrize("shape", [(300, 400), (1000, 1000), (1001, 1000), (1, 1), (1, 7)])
def test_histogram_and_screen_as_before(shape):
    """Bozza (tutti i pixel, conti sRGB condivisi), esattamente MAX_PIXELS, oltre (un pixel ogni
    tanto, strada separata), immagini di un pixel o di una riga."""
    image = _image(*shape) if shape[0] >= 50 else np.random.default_rng(5).uniform(-0.1, 1.6, (*shape, 3)).astype(np.float32)
    old = _old_histogram(image)
    _same_histogram(compute_histogram(image), old)
    positive, histogram = screen_and_histogram(image)
    _same(positive, _old_display(image))
    _same_histogram(histogram, old)


# Risultati del controllo della cornice incorporata calcolati con la formula semplice
# (riduzioni max(axis=2) / min(axis=2)), sui pixel di standard.png qui sotto.
BUILTIN_SHA = "e482bac6ec5ae506a32e186f0e5d1903681e30e0a1649c38b7629a08b30ff7d8"
BUILTIN_WINDOW, BUILTIN_HOLES = (536, 0, 3416, 4430), ((206, 521), (3430, 3753))
BUILTIN_HOLE_BAND = (2230, 556)
STRIP_3_WINDOW = (361, 0, 3241, 1668)
STRIP_3_SHA = "682e56b2871eccd0fee17a036a3d1e2f7f65fb449b8bdca9438f1c0f33e5b2c2"


BUILTIN_PNG = Path(ff.__file__).parents[2] / "resources" / "film_frames" / "standard.png"


# sul file e non su builtin_available(): un controllo rotto deve far fallire il test, non saltarlo
@pytest.mark.skipif(not BUILTIN_PNG.is_file(), reason="cornice incorporata (standard.png) mancante")
def test_film_frame_checks_as_before():
    """Controllo della cornice (zona nera, fori, passo dei fori, striscia ripetuta) con
    channel_max / channel_min: gli stessi risultati della formula semplice, anche dalla striscia
    in orizzontale (girata in verticale dal controllo)."""
    import hashlib

    pixels = ff.builtin_film_frame().pixels
    if hashlib.sha256(pixels.tobytes()).hexdigest() != BUILTIN_SHA:
        pytest.skip("standard.png diversa da quella dei valori di riferimento: ricalcolarli")
    ff._hole_band.cache_clear()
    ff._prepared.cache_clear()
    frame = ff._checked(pixels, builtin=True)
    assert (frame.window, frame.holes) == (BUILTIN_WINDOW, BUILTIN_HOLES)
    turned = ff._checked(np.ascontiguousarray(np.rot90(pixels)))
    assert (turned.window, turned.holes) == (BUILTIN_WINDOW, BUILTIN_HOLES)
    assert ff._hole_band(frame) == BUILTIN_HOLE_BAND
    strip, window = ff._prepared(frame, "", None, periods=3)
    assert window == STRIP_3_WINDOW
    assert hashlib.sha256(strip.tobytes()).hexdigest() == STRIP_3_SHA
    ff._hole_band.cache_clear()
    ff._prepared.cache_clear()
