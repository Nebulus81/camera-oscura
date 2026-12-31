"""La grana in Rust (rust/src/grain.rs) è identica al byte alle gemelle Python di
core/adjustments/grain.py: strato diviso per il suo scarto, strati mescolati con la varianza, positivo
moltiplicato per la grana. Si confrontano il campo intero (molte misure, Ruvidezza 0 e 100, granelli
più piccoli di un pixel), la grana applicata (intera, a strisce, viste non contigue, valori limite),
lo sviluppo intero e `np.exp` in float32 (l'algoritmo AVX2 + FMA3 di numpy: valori al confine
dell'arrotondamento, subnormali, limiti; tutti i 2^32 valori nel test lento); gli ingressi sbagliati
(errore, mai un crash) e le ricadute su Python. Senza il modulo compilato i test con Rust si saltano."""

from __future__ import annotations

import platform

import numpy as np
import pytest
from render_reference import sample_profile

from camera_oscura.core import adjustments, native
from camera_oscura.core.adjustments import grain
from camera_oscura.core.render import DEST_PREVIEW, Settings, develop

GRAIN_FUNCTIONS = ("grain_normalize", "grain_combine", "grain_pixels")
SPECIALS = np.array([0.0, -0.0, 1e-45, 1e-40, 1e-7, 0.01, 0.18, 1.0, 16.0, 1e30, -0.02, -1.0,
                     np.inf, -np.inf, np.nan], np.float32)


def _same(a, b) -> None:
    """Stesso tipo, stessa forma, stessi valori bit per bit (anche -0.0 e i NaN)."""
    a, b = np.asarray(a), np.asarray(b)
    assert a.dtype == b.dtype and a.shape == b.shape
    assert np.ascontiguousarray(a).tobytes() == np.ascontiguousarray(b).tobytes()


def _image(height=53, width=71, seed=0, specials=True) -> np.ndarray:
    rng = np.random.default_rng(seed)
    image = np.exp2(rng.uniform(-10, 1, (height, width, 3))).astype(np.float32)
    if specials and image.size > 3 * len(SPECIALS):
        flat = image.reshape(-1)
        flat[rng.choice(flat.size, 3 * len(SPECIALS), replace=False)] = np.tile(SPECIALS, 3)
    return image


_LOG: list[str] = []


def _engine(name: str) -> None:
    native.configure(name, env={}, report=_LOG.append)
    grain.grain_field.cache_clear()  # il campo in memoria verrebbe dall'altro motore


@pytest.fixture(autouse=True)
def _python_after():
    yield
    native.configure(None, env={})
    grain.grain_field.cache_clear()


@pytest.fixture
def rust(monkeypatch):
    """Motore Rust con il modulo VERO; `calls` conta le chiamate arrivate a Rust; il registro deve
    restare vuoto (nessuna ricaduta)."""
    found = native.probe()
    if not found.available:
        pytest.skip(f"modulo Rust compilato non disponibile ({found.error}): "
                    r".venv\Scripts\python.exe scripts\build_rust.py")
    calls = {name: 0 for name in GRAIN_FUNCTIONS}
    _LOG.clear()
    for name in GRAIN_FUNCTIONS:
        real = getattr(found.module, name)

        def spy(*args, _real=real, _name=name):
            calls[_name] += 1
            return _real(*args)
        monkeypatch.setattr(found.module, name, spy)
    _engine(native.ENGINE_RUST)
    assert native.current().active == native.ENGINE_RUST
    yield calls
    assert _LOG == [], _LOG


def numpy_exp_path() -> dict:
    """Il codice che numpy usa per `exp` in float32 su questo processore (`opt_func_info`)."""
    from numpy.lib.introspect import opt_func_info
    return opt_func_info(func_name="^exp$", signature="float32")["exp"]["ff"]


def require_numpy_avx2_exp() -> None:
    """Salta il test se numpy non usa il percorso AVX2 + FMA3 (X86_V3) per `exp` in float32: il Rust
    replica solo quello, su un altro processore i pixel della grana non sarebbero identici al byte."""
    path = numpy_exp_path()
    if path["current"] != "X86_V3":
        pytest.skip(f"numpy non usa il percorso AVX2+FMA3 per exp float32 (in uso: {path['current']}; "
                    f"disponibili: {path['available']}): l'exp della grana in Rust replica solo quel percorso, "
                    "qui i pixel non sarebbero identici al byte (limite noto, non un errore)")


@pytest.fixture
def avx2_exp():
    require_numpy_avx2_exp()


def _both(function, *args, **kwargs):
    """`function` con Python e poi con Rust, su copie degli array d'ingresso."""
    _engine(native.ENGINE_PYTHON)
    py = function(*[a.copy() if isinstance(a, np.ndarray) else a for a in args], **kwargs)
    _engine(native.ENGINE_RUST)
    return py, function(*args, **kwargs)


def _values(amount=40, size=25, roughness=50) -> dict:
    return {"grain_amount": float(amount), "grain_size": float(size), "grain_roughness": float(roughness)}


# --------------------------------------------------------------------------- campo
FIELD_CASES = [
    (341, 512, 25, 50),  # bozza: granelli più piccoli di un pixel (solo lo strato ruvido si normalizza)
    (1047, 1570, 25, 50),  # anteprima
    (1047, 1570, 25, 0),  # Ruvidezza 0: un solo strato
    (1047, 1570, 100, 100),  # granelli grandi, solo strato ruvido pieno
    (1707, 2560, 0, 70),  # granelli piccolissimi
    (2463, 3694, 50, 30),  # export 35 mm
    (4024, 6022, 25, 50),  # export 1:1
    (601, 403, 75, 50),  # foto verticale, misure dispari
    (1, 1, 25, 50), (1, 5, 25, 50), (2, 3, 100, 100), (7, 1, 0, 0),
]


@pytest.mark.parametrize("case", FIELD_CASES, ids=lambda c: "x".join(map(str, c)))
def test_field_identical(rust, case):
    h, w, size, roughness = case
    py, rs = _both(grain.grain_field, h, w, float(size), float(roughness))
    _same(rs[0], py[0])
    assert rs[1] == py[1] or (np.isnan(rs[1]) and np.isnan(py[1]))
    assert not rs[0].flags.writeable
    assert rust["grain_combine"] == 1


def test_normalize_and_combine_identical_directly(rust):
    """Le due funzioni del campo da sole, anche con valori dove l'ordine delle somme si vede
    (esponenti molto diversi) e con uno strato costante (scarto 0)."""
    rng = np.random.default_rng(5)
    wide = (rng.standard_normal((300, 517)) * 2.0 ** rng.integers(-40, 40, (300, 517))).astype(np.float32)
    for layer in (wide, rng.standard_normal((300, 517), dtype=np.float32), np.full((40, 30), 0.5, np.float32),
                  np.zeros((1, 1), np.float32)):
        py, rs = _both(lambda a: native.run("grain_normalize", grain.normalize_layer, a), layer)
        _same(rs, py)
    fine, coarse = rng.standard_normal((2, 300, 517), dtype=np.float32)
    for coarse_layer, weights in ((coarse, (0.75, 0.25)), (None, (1.0, 0.0)), (wide, (0.5, 0.5))):
        py, rs = _both(lambda *a: native.run("grain_combine", grain.combine_field, *a), fine, coarse_layer, *weights,
                       float(np.hypot(*weights)))
        _same(rs[0], py[0])
        assert rs[1] == py[1]
    assert rust["grain_normalize"] == 4 and rust["grain_combine"] == 3


@pytest.mark.parametrize("shape", [(300, 517), (1, 8191), (1, 8192), (3, 8193), (1707, 2560), (5, 3), (1, 1)],
                         ids=lambda s: f"{s[0]}x{s[1]}")
def test_std_in_double_identical_to_numpy(rust, shape):
    """La somma con la conversione da float32 (a blocchi di 8192) e lo scarto in double (quadrati
    sommati a coppie sull'intero), al bit come numpy. Valori grandi e piccoli mescolati: con un altro
    ordine delle somme il risultato cambia."""
    module = native.current().probe.module
    rng = np.random.default_rng(15)
    mixed = rng.uniform(2 ** 20, 2 ** 21, shape).astype(np.float32)
    small = rng.random(shape) < 0.5
    mixed[small] = rng.random(int(small.sum())).astype(np.float32)
    for layer in (mixed, (rng.standard_normal(shape) * 2.0 ** rng.integers(-40, 40, shape)).astype(np.float32)):
        assert module.debug_numpy_std(layer) == (float(np.add.reduce(layer, axis=None, dtype=np.float64)),
                                                 float(layer.std(dtype=np.float64)))


# --------------------------------------------------------------------------- grana applicata
@pytest.mark.parametrize("values", [_values(), _values(100, 0, 100), _values(1, 100, 0), _values(60, 50, 70)],
                         ids=["default", "max", "min", "strong"])
def test_apply_identical_whole_and_strips(avx2_exp, rust, values):
    image = _image(203, 151, seed=1)
    py, rs = _both(grain.apply_grain, image, values)
    _same(rs, py)
    h = image.shape[0]
    for engine in (native.ENGINE_PYTHON, native.ENGINE_RUST):
        _engine(engine)
        strips = [grain.apply_grain(image[r:r + 64].copy(), values, (r, h)) for r in range(0, h, 64)]
        _same(np.concatenate(strips), py)
    assert rust["grain_pixels"] >= 5


def test_amount_zero_never_calls_rust(rust):
    image = _image(seed=2)
    _same(grain.apply_grain(image.copy(), _values(0, 80, 90)), image)
    assert rust == {name: 0 for name in GRAIN_FUNCTIONS}


@pytest.mark.parametrize("view", ["rot90", "columns_backwards", "crop", "every_other_row"])
def test_non_contiguous_views(avx2_exp, rust, view):
    """Rust legge anche viste (righe non contigue, colonne all'indietro) senza toccarle."""
    base = _image(80, 90, seed=3)
    image = {"rot90": np.rot90(base), "columns_backwards": base[:, ::-1], "crop": base[5:70, 7:80],
             "every_other_row": base[::2]}[view]
    assert not image.flags["C_CONTIGUOUS"]
    before = base.copy()
    h, w = image.shape[:2]
    field = np.random.default_rng(4).standard_normal((100, 100), dtype=np.float32)[:, ::-1][:h, :w]  # anche il campo è una vista
    expected = grain.grain_pixels(np.array(image), field, 0.2, 0.01)
    _same(native.run("grain_pixels", grain.grain_pixels, image, field, 0.2, 0.01), expected)
    _same(base, before)
    assert rust["grain_pixels"] == 1


@pytest.mark.parametrize("shape", [(1, 1), (1, 9), (9, 1), (0, 4), (4, 0)])
def test_tiny_and_empty_images(avx2_exp, rust, shape):
    image = _image(*shape, seed=6, specials=False)
    values = {**dict(adjustments.REGISTRY.defaults()), **_values(60, 50, 70)}
    py, rs = _both(adjustments.apply, image, values, stage=adjustments.STAGE_DEVELOPMENT)
    _same(rs, py)


@pytest.mark.parametrize("dtype", [np.float64, np.float16])
def test_other_input_types_stay_on_python(rust, dtype):
    image = np.clip(np.nan_to_num(_image(seed=7)), -1e4, 1e4).astype(dtype)
    py, rs = _both(grain.apply_grain, image, _values())
    _same(rs, py)
    assert rust["grain_pixels"] == 0


def test_develop_identical(avx2_exp, rust):
    """Lo sviluppo intero verso l'anteprima con la grana e gli altri cursori: identico, anche a strisce."""
    rng = np.random.default_rng(8)
    pixels = np.exp2(rng.uniform(-8, 0.5, (240, 360, 3))).astype(np.float32)
    settings = Settings(sample_profile(), adjustments={"exposure": 0.3, "contrast": 20.0, **_values(60, 50, 70)})
    py, rs = _both(lambda p: develop(p, settings, DEST_PREVIEW, 1.5).pixels, pixels)
    _same(rs, py)
    strips = [develop(pixels[r:r + 64], settings, DEST_PREVIEW, 1.5, region=(r, 240)).pixels for r in range(0, 240, 64)]
    _same(np.concatenate(strips), py)


# --------------------------------------------------------------------------- exp di numpy
def _rust_exp(x: np.ndarray) -> np.ndarray:
    module = native.current().probe.module
    x = np.ascontiguousarray(x, np.float32).reshape(-1)
    out = module.grain_pixels(np.ones((x.size, 1, 3), np.float32), x.reshape(-1, 1), 1.0, 0.0)
    assert np.array_equal(out[:, 0, 0].view(np.uint32), out[:, 0, 2].view(np.uint32))
    return out[:, 0, 0]


def _exp_cases() -> np.ndarray:
    """Valori dove un calcolo diverso si vede: intorno ai confini dell'arrotondamento del quadrante
    (x · log2(e) = k + 1/2, dove numpy fonde moltiplicazione e somma), ai limiti di overflow e
    underflow, nella zona dei risultati subnormali, più un campione su tutto l'intervallo."""
    halves = np.float32((np.arange(-151, 129) + 0.5) / np.log2(np.e))
    near = (halves.view(np.int32)[:, None] + np.arange(-64, 65)).reshape(-1).view(np.float32)
    limits = np.float32([88.72283935546875, -103.97208404541015625, -87.33654, -100.0, -103.9])
    around = (limits.view(np.int32)[:, None] + np.arange(-2000, 2001)).reshape(-1).view(np.float32)
    sample = np.random.default_rng(9).uniform(-110, 95, 2_000_000).astype(np.float32)
    bits = np.random.default_rng(10).integers(0, 2 ** 32, 1_000_000, dtype=np.uint64).astype(np.uint32).view(np.float32)
    return np.concatenate([near, around, sample, bits, SPECIALS, np.float32([np.nan, -np.nan])])


def test_exp_identical_to_numpy(avx2_exp, rust):
    x = _exp_cases()
    with np.errstate(all="ignore"):
        _same(_rust_exp(x), np.exp(x))


@pytest.mark.slow
def test_exp_identical_to_numpy_on_every_float32(avx2_exp, rust):
    """Tutti i 2^32 valori float32 (circa 45 s): un aggiornamento di numpy che cambia il suo exp si vede qui."""
    n = 1 << 22
    with np.errstate(all="ignore"):
        for k in range((1 << 32) // n):
            x = np.arange(k * n, (k + 1) * n, dtype=np.uint64).astype(np.uint32).view(np.float32)
            got, ref = _rust_exp(x).view(np.uint32), np.exp(x).view(np.uint32)
            if not np.array_equal(got, ref):
                i = int(np.flatnonzero(got != ref)[0])
                pytest.fail(f"exp diverso per {hex(int(x.view(np.uint32)[i]))}: numpy {hex(int(ref[i]))}, Rust {hex(int(got[i]))}")


@pytest.mark.skipif(platform.machine() not in ("AMD64", "x86_64"), reason="istruzioni dei processori Intel e AMD")
@pytest.mark.parametrize("path", [{"current": "baseline(X86_V2)", "available": "baseline(X86_V2)"},
                                  {"current": "X86_V4", "available": "X86_V4 X86_V3 baseline(X86_V2)"}],
                         ids=["no_avx2", "avx512"])
def test_exp_tests_skip_with_the_reason_on_other_processors(monkeypatch, path):
    """Errore voluto: numpy su un processore senza AVX2+FMA3 (o con AVX-512) usa un altro codice per
    exp; i test di confronto si saltano dicendo il motivo, invece di fallire o passare per caso."""
    assert numpy_exp_path()["current"] == "X86_V3"
    monkeypatch.setattr(__import__(__name__), "numpy_exp_path", lambda: path)
    with pytest.raises(pytest.skip.Exception) as skipped:
        require_numpy_avx2_exp()
    assert "AVX2+FMA3" in str(skipped.value) and path["current"] in str(skipped.value)


# --------------------------------------------------------------------------- ingressi e ricadute
def test_python_twins_leave_inputs_untouched():
    """Le gemelle del campo non modificano gli ingressi (grain_pixels lavora sul posto di proposito:
    riceve la copia di adjustments.apply)."""
    rng = np.random.default_rng(11)
    fine, coarse = rng.standard_normal((2, 30, 40), dtype=np.float32)
    before = fine.copy(), coarse.copy()
    grain.normalize_layer(fine)
    grain.combine_field(fine, coarse, 0.75, 0.25, float(np.hypot(0.75, 0.25)))
    _same(fine, before[0])
    _same(coarse, before[1])


@pytest.mark.parametrize("bad", ["two_channels", "field_wrong_rows", "field_wrong_columns", "normalize_view",
                                 "combine_shapes", "combine_view", "field_three_dims"])
def test_rust_refuses_wrong_inputs_without_crashing(rust, bad):
    """Ingressi che l'app non manda mai: un errore Python, mai un crash."""
    module = native.current().probe.module
    image = _image(10, 12, seed=12)
    field = np.zeros((10, 12), np.float32)
    layer = np.zeros((20, 30), np.float32)
    call = {
        "two_channels": lambda: module.grain_pixels(image[..., :2].copy(), field, 0.1, 0.0),
        "field_wrong_rows": lambda: module.grain_pixels(image, field[:9].copy(), 0.1, 0.0),
        "field_wrong_columns": lambda: module.grain_pixels(image, np.zeros((10, 13), np.float32), 0.1, 0.0),
        "normalize_view": lambda: module.grain_normalize(layer[:, ::2]),
        "combine_shapes": lambda: module.grain_combine(layer, layer[:5].copy(), 0.5, 0.5, 0.7),
        "combine_view": lambda: module.grain_combine(layer[::2], None, 1.0, 0.0, 1.0),
        "field_three_dims": lambda: module.grain_pixels(image, image, 0.1, 0.0),
    }[bad]
    with pytest.raises((ValueError, TypeError)):
        call()


def test_missing_module_uses_python(monkeypatch):
    image = _image(seed=13)
    _engine(native.ENGINE_PYTHON)
    expected = grain.apply_grain(image.copy(), _values(60, 50, 70))
    monkeypatch.setattr(native, "probe", lambda: native.Probe(None, native.ERR_MISSING, "assente"))
    lines = []
    native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    grain.grain_field.cache_clear()
    _same(grain.apply_grain(image.copy(), _values(60, 50, 70)), expected)
    assert len(lines) == 1 and native.ERR_MISSING in lines[0]


@pytest.mark.parametrize("failure", ["error", "real_panic"])
@pytest.mark.parametrize("name", GRAIN_FUNCTIONS)
def test_error_mid_work_falls_back_to_python(avx2_exp, rust, monkeypatch, failure, name):
    """Una funzione della grana che va in errore (anche un panic VERO): stesso risultato da Python,
    una riga sola, quella funzione resta su Python."""
    module = native.current().probe.module

    def broken(*args):
        if failure == "error":
            raise RuntimeError("calcolo rotto")
        module.debug_panic(np.zeros((4, 4, 3), np.float32))
    monkeypatch.setattr(module, name, broken)
    image = _image(120, 90, seed=14)
    _engine(native.ENGINE_PYTHON)
    expected = grain.apply_grain(image.copy(), _values(60, 100, 70))
    _engine(native.ENGINE_RUST)
    for _ in range(2):
        grain.grain_field.cache_clear()
        _same(grain.apply_grain(image.copy(), _values(60, 100, 70)), expected)
    assert len(_LOG) == 1 and native.ERR_CALL_FAILED in _LOG[0] and name in _LOG[0]
    assert "Panic" in _LOG[0] if failure == "real_panic" else "RuntimeError" in _LOG[0]
    _LOG.clear()
