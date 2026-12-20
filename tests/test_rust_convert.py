"""La conversione dei pixel in Rust (rust/src/convert.rs) è identica al byte alle gemelle
Python: divisione per il campo piatto, mappe della geometria (fotogramma e scansione intera),
divisione per la base, inversione, bilanciamento canali. Si confrontano le funzioni da sole, la
conversione intera (render.convert, negative_view) su una scansione sintetica con prospettiva e
curvatura e su una scansione vera; i valori limite (NaN, infiniti, zeri con il segno, viste non
contigue, immagini minuscole); gli ingressi sbagliati (errore, mai un crash); le ricadute su
Python (modulo mancante, errore e panic a metà lavoro) e il cambio di motore a metà conversione.
Senza il modulo compilato i test con Rust si saltano."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pytest
from render_reference import XYZ_TO_CAMERA, roll_levels, sample_profile, synthetic_base

from camera_oscura.core import adjustments, native
from camera_oscura.core.film_base import FilmBase, divide_by_base
from camera_oscura.core.flat_field import apply_flat_field, build_flat_field
from camera_oscura.core.geometry import GeometrySettings
from camera_oscura.core.geometry.detection import FrameDetection
from camera_oscura.core.geometry.transform import apply_canvas, apply_geometry, plan_canvas, plan_geometry, remap_maps
from camera_oscura.core.inversion import Levels, invert
from camera_oscura.core.render import DEST_DNG, DEST_JPEG, DEST_PREVIEW, Scan, Settings, convert, negative_view

ROOT = Path(__file__).resolve().parents[1]
SESSION = ROOT / "test_data" / "roll" / "session_b"
CONVERT_FUNCTIONS = ("flat_field_divide", "frame_maps", "canvas_maps", "divide_base", "invert_pixels",
                     "channel_balance_pixels", "density_percentiles", "density_median")
SPECIALS = np.array([0.0, -0.0, 1e-45, 1e-40, -1e-40, 1e-7, 1e-6, 1.1e-6, 0.01, 0.18, 0.5, 1.0, 1.5, 16.0, 1e30,
                     -0.02, -1.0, np.inf, -np.inf, np.nan], np.float32)


def _same(a: np.ndarray, b: np.ndarray) -> None:
    """Stesso tipo, stessa forma, stessi valori bit per bit (anche -0.0 contro 0.0 e i NaN)."""
    a, b = np.asarray(a), np.asarray(b)
    assert a.dtype == b.dtype and a.shape == b.shape
    assert np.ascontiguousarray(a).tobytes() == np.ascontiguousarray(b).tobytes()


def _image(height=53, width=71, seed=0, specials=True) -> np.ndarray:
    """Trasmissioni come quelle di una scansione divisa (0..1,5 con rumore sotto lo zero) e, con
    `specials`, i valori dove un calcolo diverso si vede (NaN, infiniti, zeri con il segno)."""
    rng = np.random.default_rng(seed)
    image = np.exp2(rng.uniform(-12, 0.6, (height, width, 3))).astype(np.float32)
    image[rng.random((height, width, 3)) < 0.02] *= -0.01
    if specials and image.size > 3 * len(SPECIALS):
        flat = image.reshape(-1)
        flat[rng.choice(flat.size, 3 * len(SPECIALS), replace=False)] = np.tile(SPECIALS, 3)
    return image


_LOG: list[str] = []


def _engine(name: str) -> None:
    native.configure(name, env={}, report=_LOG.append)


@pytest.fixture(autouse=True)
def _python_after():
    yield
    native.configure(None, env={})


@pytest.fixture
def rust(monkeypatch):
    """Motore Rust con il modulo VERO; `calls` conta le chiamate arrivate a Rust per nome; il
    registro deve restare vuoto (nessuna ricaduta)."""
    found = native.probe()
    if not found.available:
        pytest.skip(f"modulo Rust compilato non disponibile ({found.error}): "
                    r".venv\Scripts\python.exe scripts\build_rust.py")
    calls = {name: 0 for name in CONVERT_FUNCTIONS}
    _LOG.clear()
    for name in CONVERT_FUNCTIONS:
        real = getattr(found.module, name)

        def spy(*args, _real=real, _name=name):
            calls[_name] += 1
            return _real(*args)
        monkeypatch.setattr(found.module, name, spy)
    _engine(native.ENGINE_RUST)
    assert native.current().active == native.ENGINE_RUST
    yield calls
    assert _LOG == [], _LOG


def _both(function, *args, **kwargs):
    """`function` con Python e poi con Rust, su copie degli array d'ingresso."""
    _engine(native.ENGINE_PYTHON)
    py = function(*[a.copy() if isinstance(a, np.ndarray) else a for a in args], **kwargs)
    _engine(native.ENGINE_RUST)
    return py, function(*args, **kwargs)


# --------------------------------------------------------------------------- base e inversione
BASES = [synthetic_base(), FilmBase(rgb=(1e-30, 3.0, 0.7), variation=0.0, clipped_fraction=0.0, pixel_count=0)]


@pytest.mark.parametrize("base", BASES, ids=["typical", "extreme"])
def test_divide_identical(rust, base):
    image = _image(seed=1)
    before = image.copy()
    py, rs = _both(divide_by_base, image, base)
    _same(rs, py)
    _same(image, before)
    assert rust["divide_base"] == 1


LEVELS = [(Levels((0.05, 0.08, 0.12), (1.0, 1.2, 1.4)), 0.6), (Levels((-0.04, -0.04, -0.06), (0.98, 1.17, 1.37)), 0.75),
          (Levels((0.0, 0.0, 0.0), (0.01, 0.02, 0.03)), 0.6), (Levels((0.2, 0.1, 0.3), (2.5, 2.2, 3.1)), 2.0)]


@pytest.mark.parametrize("levels, gamma", LEVELS, ids=["typical", "roll", "narrow", "wide"])
def test_invert_identical(rust, levels, gamma):
    image = _image(seed=2)
    before = image.copy()
    py, rs = _both(invert, image, levels, film_gamma=gamma)
    _same(rs, py)
    _same(image, before)
    assert rust["invert_pixels"] == 1


BALANCE = [{"balance_red": v} for v in (-100, -1, 1, 100)] + [{"balance_green": 37}, {"balance_blue": -63},
           {"balance_red": 20, "balance_green": -10, "balance_blue": 5}, {"balance_red": 100, "balance_green": 100, "balance_blue": 100}]


@pytest.mark.parametrize("case", BALANCE, ids=lambda c: "_".join(f"{k[8:]}{v}" for k, v in c.items()))
def test_channel_balance_identical(rust, case):
    image = _image(seed=3)
    before = image.copy()
    values = {**dict(adjustments.REGISTRY.defaults()), **case}
    py, rs = _both(adjustments.apply, image, values, stage=adjustments.STAGE_CONVERSION)
    _same(rs, py)
    _same(image, before)
    assert rust["channel_balance_pixels"] == 1


# --------------------------------------------------------------------------- livelli del fotogramma
def _levels_cases():
    """Campioni con conteggi pari e dispari, minuscoli, con zeri con il segno, infiniti, valori
    uguali e NaN (un canale solo)."""
    rng = np.random.default_rng(14)
    big = _image(1201, 1603, seed=14, specials=False)
    ties = np.round(_image(300, 401, seed=15, specials=False), 2)
    ones = np.ones((7, 9, 3), np.float32)
    ones[0, 0] = (-0.0, 0.5, 2.0)
    with_inf = _image(40, 60, seed=16, specials=False)
    with_inf[3, 4] = (np.inf, 0.0, -np.inf)
    nan_red = _image(31, 33, seed=17, specials=False)
    nan_red[5, 6, 0] = np.nan
    return {"big": big, "ties": ties, "ones_and_zero": ones, "with_inf": with_inf, "nan_red": nan_red,
            "one_pixel": rng.random((1, 1, 3), dtype=np.float32), "two_pixels": rng.random((1, 2, 3), dtype=np.float32),
            "crop_view": big[7:900, 11:1500], "rotated_view": np.rot90(big)}


@pytest.mark.parametrize("case", sorted(_levels_cases()))
def test_levels_identical(rust, case):
    """Densità, percentili di numpy (anche 0, 50, 100 e i due dei livelli) e mediana, al byte;
    poi auto_levels e median_density come li usa la conversione."""
    from camera_oscura.core.inversion import Region, auto_levels, density_median, density_percentiles
    from camera_oscura.core.roll_analysis import median_density

    image = _levels_cases()[case]
    before = image.copy()
    module = native.current().probe.module
    for step in (1, 2, 3):
        percentiles = [0.1, 99.9, 0.0, 50.0, 100.0, 37.25]
        _same(module.density_percentiles(image, step, percentiles), density_percentiles(image, step, percentiles))
        _same(module.density_median(image, step), density_median(image, step))
    def levels():  # nero uguale al bianco (un pixel) o NaN: lo stesso errore dei livelli con i due motori
        try:
            found = auto_levels(image, Region(0.0, 0.0, 1.0, 1.0))
            return np.array(found.black + found.white).tobytes()
        except ValueError as error:
            return str(error)
    py, rs = _both(levels)
    assert py == rs
    py, rs = _both(median_density, image)
    assert np.array(py).tobytes() == np.array(rs).tobytes()
    _same(image, before)
    assert rust["density_percentiles"] >= 1 and rust["density_median"] >= 1


# --------------------------------------------------------------------------- campo piatto
def _flat(height: int, width: int, seed: int = 4):
    """Un campo piatto con vignettatura, colore ai bordi e rumore (la forma passa dalla mediana a
    blocchi e dalla sfocatura vere: build_flat_field)."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:height, 0:width]
    r2 = ((x - width / 2) / width) ** 2 + ((y - height / 2) / height) ** 2
    light = np.stack([1 - 1.3 * r2, 1 - 1.5 * r2, 1 - 1.9 * r2], axis=-1) * 0.6
    return build_flat_field((light + rng.normal(0, 0.004, light.shape)).astype(np.float32))


@pytest.mark.parametrize("size", [(400, 600), (401, 603), (900, 1350), (2, 3)], ids=lambda s: f"{s[0]}x{s[1]}")
def test_flat_field_identical(rust, size):
    flat = _flat(800, 1200)
    image = _image(*size, seed=5, specials=size[0] > 10)
    before = image.copy()
    py, rs = _both(apply_flat_field, image, flat)
    _same(rs, py)
    _same(image, before)
    assert rust["flat_field_divide"] == 1


# --------------------------------------------------------------------------- geometria
def _detection(bows=(0.006, -0.004, 0.008, -0.01), angle_tilt=0.03) -> FrameDetection:
    """Un fotogramma inclinato e in prospettiva, con i lati curvi."""
    corners = ((0.08, 0.11 + angle_tilt), (0.9, 0.09), (0.93, 0.87 - angle_tilt), (0.06, 0.9))
    return FrameDetection(corners=corners, bows=bows)


GEOMETRY = {
    "all": GeometrySettings(),
    "no_curvature": GeometrySettings(curvature=False),
    "no_perspective": GeometrySettings(perspective=False),
    "turned_flipped_angle_inset": GeometrySettings(rotation=1, flip=True, angle=-7.5, inset=0.03),
    "no_straighten_angle": GeometrySettings(straighten=False, angle=12.0),
    "no_crop": GeometrySettings(crop=False),
}


@pytest.mark.parametrize("name", sorted(GEOMETRY))
@pytest.mark.parametrize("size", [(300, 450), (601, 905)], ids=lambda s: f"{s[0]}x{s[1]}")
def test_geometry_identical(rust, name, size):
    """Fotogramma (anche più di una striscia di 256 righe) e scansione intera corretta."""
    image = _image(*size, seed=6)
    before = image.copy()
    h, w = size
    plan = plan_geometry(_detection(), GEOMETRY[name], w, h)
    py, rs = _both(apply_geometry, image, plan)
    _same(rs, py)
    canvas = plan_canvas(_detection(), GEOMETRY[name], w, h)
    py, rs = _both(apply_canvas, image, canvas)
    _same(rs, py)
    _same(image, before)
    if plan.pure_crop() is None:
        assert rust["frame_maps"] >= 1
    assert rust["canvas_maps"] == (0 if canvas.is_identity else -(-h // 256))


@pytest.mark.parametrize("bows", [(0.0, 0.0, 0.0, 0.0), (0.02, 0.02, -0.02, 0.01), (float("nan"), 0, 0, 0)],
                         ids=["straight", "curved", "nan_bow"])
def test_maps_identical_directly(rust, bows):
    """Le mappe da sole, anche con un piano estremo. Un lato NaN (mai prodotto dal rilevamento):
    i punti NaN sono gli stessi, ma il bit del segno del NaN può cambiare (con due NaN il
    processore tiene il primo operando e Rust può scambiare gli operandi di un prodotto): lì si
    confrontano le posizioni dei NaN e i byte di tutto il resto."""
    module = native.current().probe.module
    for plan in (plan_geometry(_detection(bows), GeometrySettings(angle=3.3), 640, 427),
                 plan_canvas(_detection(bows), GeometrySettings(), 640, 427)):
        name = "frame_maps" if hasattr(plan, "quarter_turns") else "canvas_maps"
        for start, stop in ((0, 1), (0, 256), (100, 427), (5, 5)):
            py = remap_maps(plan, 640, start, stop)
            rs = getattr(module, name)(plan, 640, start, stop)
            for a, b in zip(rs, py):
                if np.isnan(bows[0]):
                    assert np.array_equal(np.isnan(a), np.isnan(b))
                    a, b = np.nan_to_num(a), np.nan_to_num(b)
                _same(a, b)


# --------------------------------------------------------------------------- conversione intera
def _negative(height=420, width=630, seed=7) -> np.ndarray:
    """Un negativo con base arancione, trasmissione variabile e vignettatura, e qualche pixel scuro
    sotto il rumore (fuori dalla pellicola)."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:height, 0:width]
    r2 = ((x - width / 2) / width) ** 2 + ((y - height / 2) / height) ** 2
    t = np.clip(0.15 + 0.8 * (x / width) * (1 - y / height) + rng.normal(0, 0.02, (height, width)), 0.002, 1.2)
    base = np.array(synthetic_base().rgb, np.float32)
    image = (t[..., None] ** np.array([0.9, 1.0, 1.15]) * base * (1 - 1.4 * r2)[..., None]).astype(np.float32)
    image[rng.random((height, width)) < 0.001] = 0.0
    return image


def _scan(flat=True, roll=True, detection=True) -> Scan:
    neg = _negative()
    return Scan(neg, XYZ_TO_CAMERA, _detection() if detection else None, synthetic_base(),
                flat=_flat(*neg.shape[:2], seed=8) if flat else None, roll=roll_levels() if roll else None)


SETTINGS = {
    "everything": dict(geometry=GeometrySettings(rotation=3, flip=True, angle=2.0),
                       adjustments={"balance_red": 20, "balance_green": -10, "balance_blue": 5}),
    "defaults": {},
    "frame_off": dict(frame_only=False, geometry=GeometrySettings(rotation=1)),
    "no_flat_no_roll_levels": dict(use_flat_field=False, use_roll_levels=False),
}


@pytest.mark.parametrize("name", sorted(SETTINGS))
@pytest.mark.parametrize("destination", [DEST_PREVIEW, DEST_JPEG, DEST_DNG])
def test_convert_identical(rust, name, destination):
    scan = _scan()
    before = scan.pixels.copy()
    settings = Settings(sample_profile(), **SETTINGS[name])
    py, rs = _both(convert, scan, settings, destination)
    _same(rs.pixels, py.pixels)
    assert rs.levels == py.levels and rs.baseline_exposure == py.baseline_exposure
    assert rs.highlights == py.highlights and rs.framing == py.framing
    _same(scan.pixels, before)
    # l'inversione anche sulla mediana del rullino (esposizione di base)
    assert rust["invert_pixels"] >= 1 and rust["divide_base"] >= 1
    assert rust["flat_field_divide"] == (1 if settings.use_flat_field else 0)


@pytest.mark.parametrize("flat, roll, detection", [(True, True, True), (False, False, False), (True, False, True)])
def test_negative_view_and_scan_variants_identical(rust, flat, roll, detection):
    scan = _scan(flat, roll, detection)
    settings = Settings(sample_profile(), **SETTINGS["everything"])
    py, rs = _both(negative_view, scan, settings)
    _same(rs, py)
    for destination in (DEST_PREVIEW, DEST_DNG):
        py, rs = _both(convert, scan, settings, destination)
        _same(rs.pixels, py.pixels)


@pytest.mark.skipif(not (SESSION / "scan_07.CR3").exists(), reason="scansioni di prova non presenti")
def test_real_scan_identical(rust):
    """Una scansione vera a metà risoluzione (fotogramma inclinato e con
    prospettiva) con il campo piatto vero della sua sessione, girata come nel rullino."""
    from camera_oscura.core.film_base_auto import find_base_auto
    from camera_oscura.core.film_profiles import builtin_profiles
    from camera_oscura.core.flat_field import load_flat_field
    from camera_oscura.core.geometry.detection import detect_frame
    from camera_oscura.core.raw_io import load_linear

    image = load_linear(SESSION / "scan_07.CR3", half_size=True)
    m = image.info.xyz_to_camera
    detection = detect_frame(image.pixels, m, find_base_auto(image.pixels, m, wide=True).base)
    flat = load_flat_field(SESSION / "scan_09.CR3")
    corrected = apply_flat_field(image.pixels, flat)
    scan = Scan(image.pixels, m, detection, find_base_auto(corrected, m, uniform_light=True).base, flat=flat)
    settings = Settings(builtin_profiles()["kodak-gold-200"], geometry=GeometrySettings(rotation=3),
                        adjustments={"balance_red": 10, "balance_blue": -15})
    for destination in (DEST_PREVIEW, DEST_DNG):
        py, rs = _both(convert, scan, settings, destination)
        _same(rs.pixels, py.pixels)
        assert rs.highlights == py.highlights
    assert all(rust[n] >= 1 for n in CONVERT_FUNCTIONS)


@pytest.mark.parametrize("shape", [(1, 1), (1, 9), (9, 1), (0, 4), (4, 0)])
def test_tiny_and_empty_images(rust, shape):
    image = _image(*shape, seed=9, specials=False)
    py, rs = _both(divide_by_base, image, synthetic_base())
    _same(rs, py)
    py, rs = _both(invert, image, LEVELS[0][0])
    _same(rs, py)
    values = {**dict(adjustments.REGISTRY.defaults()), **BALANCE[6]}
    py, rs = _both(adjustments.apply, image, values, stage=adjustments.STAGE_CONVERSION)
    _same(rs, py)


@pytest.mark.parametrize("view", ["rot90", "columns_backwards", "crop", "every_other_row"])
def test_non_contiguous_views(rust, view):
    """La divisione per la base riceve anche viste (ritaglio semplice, fotogramma girato o riflesso):
    Rust le legge senza toccarle, stesso risultato."""
    base = _image(80, 90, seed=10)
    image = {"rot90": np.rot90(base), "columns_backwards": base[:, ::-1], "crop": base[5:70, 7:80],
             "every_other_row": base[::2]}[view]
    assert not image.flags["C_CONTIGUOUS"]
    before = base.copy()
    py, rs = _both(divide_by_base, image, synthetic_base())
    _same(rs, py)
    py, rs = _both(invert, image, LEVELS[0][0])
    _same(rs, py)
    _same(base, before)


@pytest.mark.parametrize("dtype", [np.float64, np.float16])
def test_other_input_types_stay_on_python(rust, dtype):
    image = np.nan_to_num(_image(seed=11)).astype(dtype)
    py, rs = _both(divide_by_base, image, synthetic_base())
    _same(rs, py)
    py, rs = _both(invert, image, LEVELS[0][0])
    _same(rs, py)
    assert rust["divide_base"] == 0 and rust["invert_pixels"] == 0


def test_python_twins_leave_inputs_untouched():
    """Le gemelle Python (la strada di ripiego) non modificano gli ingressi, come le funzioni Rust.
    Il bilanciamento canali lavora sul posto di proposito: riceve la copia di adjustments.apply."""
    from camera_oscura.core.film_base import divide_base
    from camera_oscura.core.flat_field import flat_field_divide
    from camera_oscura.core.inversion import invert_pixels

    image = _image(seed=13)
    small = np.ascontiguousarray(_flat(80, 120).shape)
    h, w = image.shape[:2]
    rows = np.minimum(np.arange(h) * (small.shape[0] - 1) // h, small.shape[0] - 2)
    cols = np.minimum(np.arange(w) * (small.shape[1] - 1) // w, small.shape[1] - 2)
    weights_y, weights_x = np.full(h, 0.25, np.float32), np.full(w, 0.75, np.float32)
    calls = [lambda: invert_pixels(image, np.float32([0.05, 0.08, 0.1]), np.float32([1.0, 1.2, 1.4]), 16.0, 0.6,
                                   10.0 ** 0.6 - 1.0, 1e-6),
             lambda: divide_base(image, np.float32([0.6, 0.35, 0.15])),
             lambda: flat_field_divide(image, small, cols, cols + 1, weights_x, rows, rows + 1, weights_y)]
    for call in calls:
        before, small_before = image.copy(), small.copy()
        call()
        _same(image, before)
        _same(small, small_before)


# --------------------------------------------------------------------------- ingressi sbagliati
@pytest.mark.parametrize("bad", ["two_channels", "divisor_two", "black_four", "gammas_two", "flat_index_out",
                                 "flat_negative_index", "flat_weights_short", "plan_without_homography",
                                 "maps_rows_backwards", "plan_wrong_type", "levels_step_zero",
                                 "levels_percentile_out", "levels_empty", "levels_two_channels"])
def test_rust_refuses_wrong_inputs_without_crashing(rust, bad):
    """Ingressi che l'app non manda mai: un errore Python, mai un crash."""
    module = native.current().probe.module
    image = _image(10, 12, seed=12)
    small = np.ones((4, 5, 3), np.float32)
    i = np.zeros(10, np.int64)
    j = np.zeros(12, np.int64)
    w = np.zeros(12, np.float32)
    plan = plan_geometry(_detection(), GeometrySettings(), 120, 80)
    three = np.ones(3, np.float32)
    call = {
        "two_channels": lambda: module.divide_base(image[..., :2].copy(), three),
        "divisor_two": lambda: module.divide_base(image, three[:2].copy()),
        "black_four": lambda: module.invert_pixels(image, np.ones(4, np.float32), three, 1.0, 1.0, 9.0, 1e-6),
        "gammas_two": lambda: module.channel_balance_pixels(image, [1.0, None]),
        "flat_index_out": lambda: module.flat_field_divide(image, small, j + 5, j, w, i, i, np.zeros(10, np.float32)),
        "flat_negative_index": lambda: module.flat_field_divide(image, small, j, j, w, i - 1, i, np.zeros(10, np.float32)),
        "flat_weights_short": lambda: module.flat_field_divide(image, small, j, j, w[:3].copy(), i, i, np.zeros(10, np.float32)),
        "plan_without_homography": lambda: module.frame_maps(dataclasses.replace(plan, homography=None), 120, 0, 10),
        "maps_rows_backwards": lambda: module.frame_maps(plan, 120, 10, 0),
        "levels_step_zero": lambda: module.density_percentiles(image, 0, [0.1]),
        "levels_percentile_out": lambda: module.density_percentiles(image, 1, [100.5]),
        "levels_empty": lambda: module.density_median(image[:0], 1),
        "levels_two_channels": lambda: module.density_median(image[..., :2].copy(), 1),
        "plan_wrong_type": lambda: module.canvas_maps(object(), 120, 0, 10),
    }[bad]
    with pytest.raises((ValueError, TypeError, AttributeError)):
        call()


# --------------------------------------------------------------------------- ricadute su Python
def test_missing_module_converts_with_python(monkeypatch):
    """Rust scelto ma modulo assente: una riga nel registro, conversione identica a Python."""
    scan = _scan()
    settings = Settings(sample_profile(), **SETTINGS["everything"])
    _engine(native.ENGINE_PYTHON)
    expected = convert(scan, settings, DEST_JPEG).pixels
    monkeypatch.setattr(native, "probe", lambda: native.Probe(None, native.ERR_MISSING, "assente"))
    lines = []
    native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    _same(convert(scan, settings, DEST_JPEG).pixels, expected)
    assert len(lines) == 1 and native.ERR_MISSING in lines[0]


@pytest.mark.parametrize("failure", ["error", "real_panic"])
@pytest.mark.parametrize("name", ["invert_pixels", "frame_maps", "flat_field_divide"])
def test_error_mid_work_falls_back_to_python(rust, monkeypatch, failure, name):
    """Una funzione Rust che va in errore a metà lavoro (anche un panic VERO dentro i thread di
    calcolo): stesso risultato da Python, una riga sola, quella funzione resta su Python e le
    altre su Rust."""
    module = native.current().probe.module

    def broken(*args):
        if failure == "error":
            raise RuntimeError("calcolo rotto")
        module.debug_panic(np.zeros((4, 4, 3), np.float32))
    monkeypatch.setattr(module, name, broken)
    scan = _scan()
    settings = Settings(sample_profile(), **SETTINGS["everything"])
    _engine(native.ENGINE_PYTHON)
    expected = convert(scan, settings, DEST_JPEG).pixels
    _engine(native.ENGINE_RUST)
    for _ in range(2):
        _same(convert(scan, settings, DEST_JPEG).pixels, expected)
    assert len(_LOG) == 1 and native.ERR_CALL_FAILED in _LOG[0] and name in _LOG[0]
    assert "Panic" in _LOG[0] if failure == "real_panic" else "RuntimeError" in _LOG[0]
    assert rust["divide_base"] >= 2 and rust["channel_balance_pixels"] == 2  # le altre su Rust
    _LOG.clear()


def test_engine_switched_mid_conversion(rust, monkeypatch):
    """Il motore cambia a metà di una conversione (dopo la prima striscia delle mappe): le strisce
    seguenti vanno a Python, il risultato non cambia."""
    module = native.current().probe.module
    real = module.frame_maps
    state = {"n": 0}

    def switch_after_first(*args):
        state["n"] += 1
        out = real(*args)
        _engine(native.ENGINE_PYTHON)
        return out
    monkeypatch.setattr(module, "frame_maps", switch_after_first)
    scan = Scan(_negative(900, 1350), XYZ_TO_CAMERA, _detection(), synthetic_base(), roll=roll_levels())
    settings = Settings(sample_profile(), **SETTINGS["everything"])
    _engine(native.ENGINE_PYTHON)
    expected = convert(scan, settings, DEST_JPEG).pixels
    _engine(native.ENGINE_RUST)
    _same(convert(scan, settings, DEST_JPEG).pixels, expected)
    assert state["n"] == 1  # solo la prima striscia da Rust
