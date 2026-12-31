"""La codifica dei file in Rust (rust/src/encode.rs) è identica al byte alle gemelle Python:
curva sRGB (color._srgb_encode: JPEG, schermo, istogramma), 16 bit del TIFF (files._tiff_data) e
16 bit del DNG con la percentuale dei valori oltre 1 (dng._dng_data). Si confrontano le funzioni da
sole (valori limite, NaN, infiniti, zero negativo, la soglia della curva sRGB al confine del
float32, i mezzi esatti dell'arrotondamento), tutti i float32 tra 0 e 1 (test lento), i file
scritti da una scansione vera; gli ingressi sbagliati (errore, mai un crash) e le ricadute su
Python. Senza il modulo compilato i test con Rust si saltano.

`np.power` float32 passa dal `powf` della libreria di Windows (nessun codice SIMD di
numpy per la potenza): su un processore dove numpy ne usa uno (AVX-512) i confronti si saltano
dicendo il motivo."""

from __future__ import annotations

from pathlib import Path

import platform

import numpy as np
import pytest
import tifffile
from PIL import Image

from camera_oscura.core import color, native, raw_io
from camera_oscura.core.export import dng, files, icc

ROOT = Path(__file__).resolve().parents[1]
SESSION = ROOT / "test_data" / "roll" / "session_b"
ENCODE_FUNCTIONS = ("srgb_encode", "tiff_data", "dng_data")
SPECIALS = np.array([0.0, -0.0, 1e-45, 1e-40, 1e-7, 0.0031308, 0.01, 0.18, 0.5, 1.0, 1.0000001, 16.0, 1e30,
                     -0.02, -1.0, np.inf, -np.inf, np.nan], np.float32)
_LOG: list[str] = []
# NaN e immagini vuote fanno avvisare numpy nelle gemelle (lo fanno da sempre): qui contano solo i valori
pytestmark = pytest.mark.filterwarnings("ignore::RuntimeWarning")


def numpy_power_path() -> dict:
    from numpy.lib.introspect import opt_func_info
    return opt_func_info(func_name="power", signature="f")["power"]["fff"]


def require_crt_power() -> None:
    path = numpy_power_path()
    if path["current"] != "baseline(X86_V2)":
        pytest.skip(f"numpy usa il suo codice per np.power float32 ({path['current']}), non il powf di "
                    "Windows: la codifica di Rust e di Python puÃ² differire nell'ultima cifra")


@pytest.fixture
def crt_power():
    require_crt_power()


def _same(a, b) -> None:
    """Stesso tipo, stessa forma, stessi valori bit per bit (anche -0.0 e i NaN); tuple elemento per elemento."""
    if isinstance(a, tuple):
        assert isinstance(b, tuple) and len(a) == len(b)
        for x, y in zip(a, b):
            _same(x, y)
        return
    a, b = np.asarray(a), np.asarray(b)
    assert a.dtype == b.dtype and a.shape == b.shape, (a.dtype, b.dtype, a.shape, b.shape)
    assert np.ascontiguousarray(a).tobytes() == np.ascontiguousarray(b).tobytes()


def _image(height=53, width=71, seed=0, specials=True) -> np.ndarray:
    rng = np.random.default_rng(seed)
    image = rng.uniform(-0.05, 1.3, (height, width, 3)).astype(np.float32)
    if specials and image.size > 3 * len(SPECIALS):
        flat = image.reshape(-1)
        flat[rng.choice(flat.size, 3 * len(SPECIALS), replace=False)] = np.tile(SPECIALS, 3)
    return image


def _halves(scale: float, count=4000) -> np.ndarray:
    """Valori che, moltiplicati per `scale`, cadono su un mezzo esatto (k + 0,5) o accanto."""
    k = np.arange(count, dtype=np.float64) * (65535 // count)
    x = ((k + 0.5) / scale).astype(np.float32)
    return np.concatenate([x, np.nextafter(x, np.float32(0)), np.nextafter(x, np.float32(2))])


@pytest.fixture(autouse=True)
def _python_after():
    yield
    native.configure(None, env={})


@pytest.fixture
def rust(monkeypatch, crt_power):
    """Motore Rust con il modulo VERO; `calls` conta le chiamate arrivate a Rust; il registro deve
    restare vuoto (nessuna ricaduta)."""
    found = native.probe()
    if not found.available:
        pytest.skip(f"modulo Rust compilato non disponibile ({found.error}): "
                    r".venv\Scripts\python.exe scripts\build_rust.py")
    calls = {name: 0 for name in ENCODE_FUNCTIONS}
    _LOG.clear()
    for name in ENCODE_FUNCTIONS:
        real = getattr(found.module, name)

        def spy(*args, _real=real, _name=name):
            calls[_name] += 1
            return _real(*args)
        monkeypatch.setattr(found.module, name, spy)
    native.configure(native.ENGINE_RUST, env={}, report=_LOG.append)
    assert native.current().active == native.ENGINE_RUST
    yield calls
    assert _LOG == [], _LOG


def _module():
    return native.current().probe.module


# --------------------------------------------------------------------------- curva sRGB
@pytest.mark.parametrize("shape", [(53, 71, 3), (2012, 3011, 3), (1, 1, 3), (0, 5, 3), (37,), (0,), (40, 70),
                                   (4, 5, 6, 3)])
def test_srgb_identical(rust, shape):
    image = np.random.default_rng(sum(shape)).uniform(-0.05, 1.3, shape).astype(np.float32)
    if image.size > len(SPECIALS):
        image.reshape(-1)[: len(SPECIALS)] = SPECIALS
    _same(got := color.srgb_encode(image), color._srgb_encode(image))
    assert rust["srgb_encode"] == 1 and got.dtype == np.float32


def test_srgb_threshold_at_the_float32_boundary(rust):
    """La soglia 0,0031308 diventa float32 anche nel confronto (NEP 50): i valori accanto contano."""
    t = np.float32(0.0031308)
    x = np.array([np.nextafter(np.nextafter(t, 0), 0), np.nextafter(t, 0), t, np.nextafter(t, 1),
                  np.float32(np.float64(0.0031308)), 0.0031308], np.float32)
    _same(color.srgb_encode(x), color._srgb_encode(x))


@pytest.mark.parametrize("view", ["flipped", "every_other_row", "float64", "float16"])
def test_srgb_views_and_other_types_stay_on_python(rust, view):
    image = _image(30, 40, seed=1)
    v = {"flipped": image[::-1], "every_other_row": image[::2], "float64": image.astype(np.float64),
         "float16": image.astype(np.float16)}[view]
    _same(color.srgb_encode(v), color._srgb_encode(v))
    assert rust["srgb_encode"] == 0


# --------------------------------------------------------------------------- TIFF e DNG
@pytest.mark.parametrize("shape", [(53, 71), (2012, 3011), (1, 1), (0, 4)])
def test_tiff_and_dng_identical(rust, shape):
    image = _image(*shape, seed=sum(shape))
    _same(files.tiff_data(image), files._tiff_data(image, icc.PROPHOTO_GAMMA))
    _same(dng.dng_data(image), dng._dng_data(image))
    assert rust["tiff_data"] == 1 and rust["dng_data"] == 1


def test_rounding_halves_go_to_even(rust):
    """Valori che dopo Ã— 65535 cadono su un mezzo esatto: np.round va al pari, Rust anche."""
    x = _halves(65535.0)
    image = np.resize(x, (len(x) // 3, 3))[None].copy()
    _same(dng.dng_data(image), dng._dng_data(image))
    gamma = icc.PROPHOTO_GAMMA
    pre = np.power(np.resize(_halves(65535.0), image.size).astype(np.float64), gamma).astype(np.float32)
    image = pre.reshape(image.shape)
    _same(files.tiff_data(image), files._tiff_data(image, gamma))


@pytest.mark.parametrize("value,percent", [(1.0, 0.0), (np.nextafter(np.float32(1), 2), 100.0), (np.nan, 0.0),
                                           (np.inf, 100.0), (-np.inf, 0.0)])
def test_dng_count_over_one(rust, value, percent):
    image = np.full((3, 4, 3), value, np.float32)
    got = dng.dng_data(image)
    _same(got, dng._dng_data(image))
    assert got[0] == percent


@pytest.mark.parametrize("view", ["flipped", "float64", "two_dims"])
def test_tiff_and_dng_views_stay_on_python(rust, view):
    image = _image(30, 40, seed=2)
    v = {"flipped": image[:, ::-1], "float64": image.astype(np.float64), "two_dims": image[..., 0].copy()}[view]
    _same(dng.dng_data(v), dng._dng_data(v))
    _same(files.tiff_data(v), files._tiff_data(v, icc.PROPHOTO_GAMMA))
    assert rust["tiff_data"] == 0 and rust["dng_data"] == 0


# --------------------------------------------------------------------------- tutti i valori
@pytest.mark.slow
def test_every_float32_between_zero_and_one(rust):
    """Tutti i float32 da 0 a 1 compreso (circa 1,07 miliardi, dove la potenza conta) piÃ¹ -0: curva sRGB e
    TIFF. Un aggiornamento di numpy o della libreria di Windows che cambia powf si vede qui."""
    module = _module()
    top = int(np.float32(1).view(np.uint32))
    n = 1 << 22
    for start in range(0, top + 1, n):
        x = np.arange(start, min(start + n, top + 1), dtype=np.uint32).view(np.float32)
        x = np.concatenate([x, np.float32([-0.0])])
        for name, got, ref in (("sRGB", module.srgb_encode(x), color._srgb_encode(x)),
                               ("TIFF", module.tiff_data(x.reshape(1, -1, 1), icc.PROPHOTO_GAMMA).reshape(-1),
                                files._tiff_data(x.reshape(1, -1, 1), icc.PROPHOTO_GAMMA).reshape(-1))):
            g, r = (got.view(np.uint32), ref.view(np.uint32)) if got.dtype == np.float32 else (got, ref)
            if not np.array_equal(g, r):
                i = int(np.flatnonzero(g != r)[0])
                pytest.fail(f"{name} diverso per {hex(int(x.view(np.uint32)[i]))}: numpy {ref[i]!r}, Rust {got[i]!r}")


@pytest.mark.skipif(platform.machine() not in ("AMD64", "x86_64"), reason="istruzioni dei processori Intel e AMD")
@pytest.mark.parametrize("path", [{"current": "AVX512_SKX", "available": "AVX512_SKX baseline(X86_V2)"},
                                  {"current": "X86_V4", "available": "X86_V4 baseline(X86_V2)"}],
                         ids=["svml", "avx512"])
def test_power_tests_skip_with_the_reason_on_other_processors(monkeypatch, path):
    """Errore voluto: numpy con un suo codice per la potenza float32; i test si saltano dicendolo,
    invece di fallire o passare per caso."""
    assert numpy_power_path()["current"] == "baseline(X86_V2)"
    monkeypatch.setattr(__import__(__name__), "numpy_power_path", lambda: path)
    with pytest.raises(pytest.skip.Exception) as skipped:
        require_crt_power()
    assert "powf" in str(skipped.value) and path["current"] in str(skipped.value)


# --------------------------------------------------------------------------- file veri
def _both(function):
    native.configure(native.ENGINE_PYTHON, env={})
    expected = function()
    native.configure(native.ENGINE_RUST, env={}, report=_LOG.append)
    return function(), expected


@pytest.mark.skipif(not (SESSION / "scan_07.CR3").exists(), reason="scansioni di prova non presenti")
def test_real_scan_files_identical(rust, tmp_path):
    """JPEG (pixel decodificati: il profilo sRGB porta l'ora), TIFF e DNG (byte del file) da una scansione vera."""
    pixels = raw_io.load_linear(SESSION / "scan_07.CR3", half_size=True).pixels
    pixels = np.ascontiguousarray(pixels * np.float32(1.6))  # anche valori oltre 1
    color_dng = dng.DngColor(color.XYZ_D50_TO_PROPHOTO, dng.ILLUMINANT_D50, (1.0, 1.0, 1.0))
    count = iter(range(100))

    def write():
        k = next(count)
        jpeg, tiff, raw = tmp_path / f"{k}.jpg", tmp_path / f"{k}.tif", tmp_path / f"{k}.dng"
        files.write_jpeg(jpeg, pixels, 92)
        files.write_tiff(tiff, pixels)
        clipped = dng.write_linear_dng(raw, pixels, color_dng)
        return np.asarray(Image.open(jpeg)), tiff.read_bytes(), raw.read_bytes(), clipped
    got, expected = _both(write)
    _same(got[0], expected[0])
    assert got[1:] == expected[1:]
    assert all(rust[name] > 0 for name in ENCODE_FUNCTIONS), rust
    assert tifffile.imread(tmp_path / "1.tif").dtype == np.uint16


# --------------------------------------------------------------------------- ingressi e ricadute
def test_python_twins_leave_inputs_untouched():
    image = _image(seed=6)
    before = image.copy()
    color._srgb_encode(image)
    files._tiff_data(image, icc.PROPHOTO_GAMMA)
    dng._dng_data(image)
    _same(image, before)


def test_rust_leaves_inputs_untouched(rust):
    image = _image(seed=7)
    before = image.copy()
    module = _module()
    module.srgb_encode(image)
    module.tiff_data(image, icc.PROPHOTO_GAMMA)
    module.dng_data(image)
    _same(image, before)


@pytest.mark.parametrize("bad", ["srgb_view", "srgb_float64", "tiff_view", "tiff_two_dims", "tiff_float64",
                                 "dng_view", "dng_two_dims", "dng_int"])
def test_rust_refuses_wrong_inputs_without_crashing(rust, bad):
    """Ingressi che l'app non manda mai: un errore Python, mai un crash."""
    module = _module()
    image = _image(10, 12, seed=8)
    call = {
        "srgb_view": lambda: module.srgb_encode(image[:, ::-1]),
        "srgb_float64": lambda: module.srgb_encode(image.astype(np.float64)),
        "tiff_view": lambda: module.tiff_data(image[::2], 1.8),
        "tiff_two_dims": lambda: module.tiff_data(image[..., 0].copy(), 1.8),
        "tiff_float64": lambda: module.tiff_data(image.astype(np.float64), 1.8),
        "dng_view": lambda: module.dng_data(image[:, ::2]),
        "dng_two_dims": lambda: module.dng_data(image[..., 0].copy()),
        "dng_int": lambda: module.dng_data(image.astype(np.int32)),
    }[bad]
    with pytest.raises((ValueError, TypeError)):
        call()


def test_missing_module_uses_python(monkeypatch):
    image = _image(seed=9)
    native.configure(native.ENGINE_PYTHON, env={})
    expected = color.srgb_encode(image), files.tiff_data(image), dng.dng_data(image)
    monkeypatch.setattr(native, "probe", lambda: native.Probe(None, native.ERR_MISSING, "assente"))
    lines = []
    native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    _same((color.srgb_encode(image), files.tiff_data(image), dng.dng_data(image)), expected)
    assert len(lines) == 1 and native.ERR_MISSING in lines[0]


@pytest.mark.parametrize("failure", ["error", "real_panic"])
@pytest.mark.parametrize("name", ENCODE_FUNCTIONS)
def test_error_mid_work_falls_back_to_python(rust, monkeypatch, failure, name):
    """Una funzione della codifica che va in errore (anche un panic VERO): stesso risultato da Python,
    una riga sola, quella funzione resta su Python."""
    module = _module()

    def broken(*args):
        if failure == "error":
            raise RuntimeError("calcolo rotto")
        module.debug_panic(np.zeros((4, 4, 3), np.float32))
    monkeypatch.setattr(module, name, broken)
    image = _image(seed=10)
    call, twin = {
        "srgb_encode": (color.srgb_encode, color._srgb_encode),
        "tiff_data": (files.tiff_data, lambda p: files._tiff_data(p, icc.PROPHOTO_GAMMA)),
        "dng_data": (dng.dng_data, dng._dng_data),
    }[name]
    for _ in range(2):
        _same(call(image), twin(image))
    assert len(_LOG) == 1 and native.ERR_CALL_FAILED in _LOG[0] and name in _LOG[0]
    assert "Panic" in _LOG[0] if failure == "real_panic" else "RuntimeError" in _LOG[0]
    _LOG.clear()
