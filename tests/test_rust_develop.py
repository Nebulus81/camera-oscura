"""Lo sviluppo dei pixel in Rust (rust/src/develop.rs) è identico al byte alle gemelle
Python: profilo di resa con la spalla delle luci, toni (Contrasto, Luci, Ombre, Bianchi, Neri),
presenza (Vividezza, Saturazione). Si confrontano le funzioni da sole, i moduli del registro,
lo sviluppo intero e l'anteprima a strisce; i valori limite (cursori agli estremi, 1x1, NaN,
infiniti, viste non contigue, altri tipi); le ricadute su Python (modulo mancante, errore e
panic a metà lavoro). Con il motore Rust acceso si controlla che la chiamata sia andata davvero
a Rust e che l'ingresso resti intatto. Senza il modulo compilato i test si saltano."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core import adjustments, highlight_shoulder, native
from camera_oscura.core.adjustments import basic
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.render import DEST_JPEG, DEST_PREVIEW, Settings, develop
from camera_oscura.core.rendering_profiles import default_rendering_profile, profile_rgb_tone

ROOT = Path(__file__).resolve().parents[1]
ROLL = ROOT / "test_data" / "roll"
DEVELOP_FUNCTIONS = ("profile_rgb_tone", "tone_pixels", "presence_pixels")
PROFILE = default_rendering_profile()


def _same(a: np.ndarray, b: np.ndarray) -> None:
    """Stesso tipo, stessa forma, stessi byte (anche -0.0 contro 0.0 e i bit dei NaN)."""
    assert a.dtype == b.dtype and a.shape == b.shape
    assert a.tobytes() == b.tobytes()


def _specials() -> np.ndarray:
    """Valori dove un calcolo diverso si vede: zeri con il segno, sottonormali, il livello minimo
    dei toni, il grigio, il ginocchio e la fine della spalla, il bianco, il tetto 16, i punti della
    curva del profilo e della Vividezza, valori enormi; più i loro vicini di un'unità."""
    x = highlight_shoulder.SHOULDER[0]
    values = [0.0, -0.0, 1e-45, 1e-40, -1e-40, 1e-6, 0.18, 0.5, 1.0, 2.0, 15.999, 16.0, 17.0, 1e30, -0.02,
              float(highlight_shoulder.SHOULDER[3]), 2.0 ** x[-1], *(2.0 ** x[1:-1])]
    values += [float(v) for v in PROFILE.curve_samples()[::16, 0]]
    v = np.array(values, np.float32)
    return np.concatenate([v, np.nextafter(v, np.float32(np.inf)), np.nextafter(v, np.float32(-np.inf))])


def _image(height=61, width=67, seed=0, nan=False) -> np.ndarray:
    """Positivi lineari come quelli dell'app (rumore sotto il nero, luci fino a 20) con i valori
    speciali sparsi, pixel grigi e con due canali uguali; con `nan` anche NaN e infiniti."""
    rng = np.random.default_rng(seed)
    image = np.exp2(rng.uniform(-12, 4.4, (height, width, 3))).astype(np.float32)
    image[rng.random((height, width, 3)) < 0.03] *= -0.01
    flat = image.reshape(-1, 3)
    n = len(flat)
    if n > 40:
        specials = _specials()
        picks = rng.integers(0, n, 3 * len(specials))
        flat[picks % n, picks % 3] = np.tile(specials, 3)
        flat[rng.integers(0, n, n // 20)] = rng.choice(specials, (n // 20, 1))  # grigi
        two = rng.integers(0, n, n // 20)
        flat[two, 1] = flat[two, 0]  # due canali uguali
        if nan:
            flat[rng.integers(0, n, 6), rng.integers(0, 3, 6)] = [np.nan, np.nan, np.inf, np.inf, -np.inf, -np.inf]
    return image


_LOG: list[str] = []  # righe del registro del motore durante il test: devono restare vuote


def _engine(name: str) -> None:
    native.configure(name, env={}, report=_LOG.append)


@pytest.fixture(autouse=True)
def _python_after():
    yield
    native.configure(None, env={})


@pytest.fixture
def rust(monkeypatch):
    """Motore Rust acceso con il modulo VERO; `calls` conta le chiamate arrivate a Rust per nome,
    `_LOG` deve restare vuoto (nessuna ricaduta)."""
    found = native.probe()
    if not found.available:
        pytest.skip(f"modulo Rust compilato non disponibile ({found.error}): "
                    r".venv\Scripts\python.exe scripts\build_rust.py")
    calls: dict[str, int] = {name: 0 for name in DEVELOP_FUNCTIONS}
    _LOG.clear()
    for name in DEVELOP_FUNCTIONS:
        real = getattr(found.module, name)

        def spy(*args, _real=real, _name=name):
            calls[_name] += 1
            return _real(*args)
        monkeypatch.setattr(found.module, name, spy)
    _engine(native.ENGINE_RUST)
    assert native.current().active == native.ENGINE_RUST
    yield calls
    assert _LOG == [], _LOG  # nessuna ricaduta su Python


def _both(function, *args, **kwargs):
    """`function` con Python e poi con Rust (motore riconfigurato in mezzo), su copie dell'ingresso."""
    _engine(native.ENGINE_PYTHON)
    py = function(*[a.copy() if isinstance(a, np.ndarray) else a for a in args], **kwargs)
    _engine(native.ENGINE_RUST)
    return py, function(*args, **kwargs)


# --------------------------------------------------------------------------- casi dei cursori
TONE = ("contrast", "highlights", "shadows", "whites", "blacks")
TONE_CASES = ([{s: v} for s in TONE for v in (-100, 100)] + [{s: 100 for s in TONE}, {s: -100 for s in TONE},
              {"contrast": 30, "highlights": -40, "shadows": 30, "whites": 20, "blacks": -10},
              {"contrast": -1, "highlights": 1, "blacks": 100, "whites": -100}])
PRESENCE_CASES = [{"vibrance": v} for v in (-100, -1, 1, 37, 100)] + [{"saturation": v} for v in (-100, -1, 1, 100)] + [
    {"vibrance": 100, "saturation": 100}, {"vibrance": -100, "saturation": -100}, {"vibrance": 30, "saturation": 10}]
EVERYTHING = {"temperature": 6500, "tint": 15, "exposure": 0.4, "contrast": 30, "highlights": -40, "shadows": 30,
              "whites": 20, "blacks": -10, "vibrance": 30, "saturation": 10}


def _values(case: dict) -> dict:
    return {**dict(adjustments.REGISTRY.defaults()), **case}


# --------------------------------------------------------------------------- le funzioni
@pytest.mark.parametrize("shoulder", [None, highlight_shoulder.SHOULDER], ids=["no_shoulder", "shoulder"])
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_profile_identical(rust, shoulder, seed):
    samples = PROFILE.curve_samples()
    xs, ys = samples[:, 0].astype(np.float32), samples[:, 1].astype(np.float32)
    image = _image(seed=seed, nan=True)
    before = image.copy()
    out = native.current().probe.module.profile_rgb_tone(image, xs, ys, shoulder)
    _same(out, profile_rgb_tone(before.copy(), xs, ys, shoulder))
    _same(image, before)  # l'ingresso non cambia
    assert rust["profile_rgb_tone"] == 1


@pytest.mark.parametrize("case", TONE_CASES, ids=lambda c: "_".join(f"{k}{v}" for k, v in c.items()))
def test_tone_identical(rust, case):
    image = _image(seed=len(case))
    before = image.copy()
    py, rs = _both(basic.apply_tone, image, _values(case))
    _same(rs, py)
    _same(image, before)
    assert rust["tone_pixels"] == 1


@pytest.mark.parametrize("case", PRESENCE_CASES, ids=lambda c: "_".join(f"{k}{v}" for k, v in c.items()))
def test_presence_identical(rust, case):
    image = _image(seed=7, nan=True)  # NaN e infiniti passano come in numpy
    before = image.copy()
    py, rs = _both(basic.apply_presence, image, _values(case))
    _same(rs, py)
    _same(image, before)
    assert rust["presence_pixels"] == 1


def test_profile_through_rendering_profile(rust):
    """Dal punto vero dell'app (RenderingProfile.apply), con e senza spalla."""
    image = _image(seed=4, nan=True)
    for highlights in (None, highlight_shoulder.compress):
        py, rs = _both(PROFILE.apply, image, highlights=highlights)
        _same(rs, py)
    assert rust["profile_rgb_tone"] == 2


def test_other_highlights_function_stays_on_python(rust):
    image = _image(seed=5)
    py, rs = _both(PROFILE.apply, image, highlights=lambda v: np.clip(v, 0.0, 1.0))
    _same(rs, py)
    assert rust["profile_rgb_tone"] == 0


@pytest.mark.parametrize("dtype", [np.float64, np.float16])
def test_other_input_types_stay_on_python(rust, dtype):
    """Ingressi non float32 (l'app non li manda): restano su Python, stesso risultato di prima."""
    image = np.clip(_image(seed=6), 0, 60).astype(dtype)
    for function, case in ((basic.apply_tone, TONE_CASES[-2]), (basic.apply_presence, PRESENCE_CASES[-1])):
        py, rs = _both(function, image, _values(case))
        _same(rs, py)
    py, rs = _both(PROFILE.apply, image, highlights=highlight_shoulder.compress)
    _same(rs, py)
    assert rust == {name: 0 for name in DEVELOP_FUNCTIONS}


@pytest.mark.parametrize("shape", [(1, 1), (1, 7), (7, 1), (0, 5), (5, 0)])
def test_tiny_and_empty_images(rust, shape):
    image = _image(*shape, seed=9) if 0 not in shape else np.zeros((*shape, 3), np.float32)
    for function, case in ((basic.apply_tone, TONE_CASES[-2]), (basic.apply_presence, PRESENCE_CASES[-1])):
        py, rs = _both(function, image, _values(case))
        _same(rs, py)
    py, rs = _both(PROFILE.apply, image, highlights=highlight_shoulder.compress)
    _same(rs, py)
    assert all(rust[n] == 1 for n in DEVELOP_FUNCTIONS)


@pytest.mark.parametrize("view", ["every_other_row", "columns_backwards", "transposed", "channel_slice"])
def test_non_contiguous_views(rust, view):
    base = np.concatenate([_image(80, 90, seed=10), _image(80, 90, seed=11)[..., :1]], axis=2)
    image = {"every_other_row": base[::2, :, :3], "columns_backwards": base[:, ::-1, :3],
             "transposed": base[:, :, :3].transpose(1, 0, 2), "channel_slice": base[..., 1:]}[view]
    assert not image.flags["C_CONTIGUOUS"]
    before = base.copy()
    _engine(native.ENGINE_PYTHON)
    py = [basic.apply_tone(image.copy(), _values(TONE_CASES[-2])), basic.apply_presence(image.copy(), _values(PRESENCE_CASES[-1])),
          PROFILE.apply(image.copy(), highlights=highlight_shoulder.compress)]
    _engine(native.ENGINE_RUST)
    rs = [basic.apply_tone(image, _values(TONE_CASES[-2])), basic.apply_presence(image, _values(PRESENCE_CASES[-1])),
          PROFILE.apply(image, highlights=highlight_shoulder.compress)]
    for a, b in zip(py, rs):
        _same(b, a)
    _same(base, before)  # le viste non si toccano
    assert all(rust[n] == 1 for n in DEVELOP_FUNCTIONS)


@pytest.mark.parametrize("bad", ["two_channels", "four_channels", "two_dims", "float64", "not_contiguous",
                                 "short_table", "xs_not_increasing", "ys_shorter", "weights_two"])
def test_rust_refuses_wrong_inputs_without_crashing(rust, bad):
    """Ingressi che l'app non manda mai: un errore Python, mai un crash."""
    module = native.current().probe.module
    image = _image(10, 12, seed=12)
    table = np.zeros(4096)
    xs = PROFILE.curve_samples()[:, 0].astype(np.float32)
    weights = np.array([0.3, 0.6, 0.1], np.float32)
    call = {
        "two_channels": lambda: module.tone_pixels(image[..., :2].copy(), -20.0, 146.0, table, None, None),
        "four_channels": lambda: module.presence_pixels(np.zeros((3, 3, 4), np.float32), None, 1.5, weights),
        "two_dims": lambda: module.tone_pixels(image[..., 0].copy(), -20.0, 146.0, table, None, None),
        "float64": lambda: module.profile_rgb_tone(image.astype(np.float64), xs, xs, None),
        "not_contiguous": lambda: module.tone_pixels(image[::2], -20.0, 146.0, table, None, None),
        "short_table": lambda: module.tone_pixels(image, -20.0, 146.0, table[:1], None, None),
        "xs_not_increasing": lambda: module.profile_rgb_tone(image, xs[::-1].copy(), xs, None),
        "ys_shorter": lambda: module.profile_rgb_tone(image, xs, xs[:-1].copy(), None),
        "weights_two": lambda: module.presence_pixels(image, None, 1.5, weights[:2].copy()),
    }[bad]
    with pytest.raises((ValueError, TypeError)):
        call()


# --------------------------------------------------------------------------- NaN nei toni
@pytest.mark.parametrize("where", ["nan", "inf_and_minus_inf"])
def test_nan_tone_same_error_and_rust_stays_on(rust, where):
    """Un tono non valido (NaN; +inf e -inf nello stesso pixel danno una media NaN): Python va in
    IndexError; con Rust lo stesso errore, nessuna riga nel registro e la funzione resta su Rust."""
    image = _image(20, 20, seed=13)
    image[3, 4] = [np.nan, 0.2, 0.3] if where == "nan" else [np.inf, -np.inf, 0.3]
    values = _values({"contrast": 30, "shadows": 20, "whites": -20})  # i tre gruppi
    for engine in native.ENGINES:
        _engine(engine)
        with pytest.raises(IndexError):
            basic.apply_tone(image.copy(), values)
    assert "tone_pixels" not in native._failed
    good = _image(20, 20, seed=14)
    py, rs = _both(basic.apply_tone, good, values)
    _same(rs, py)
    assert rust["tone_pixels"] == 2  # anche dopo l'errore la chiamata va a Rust


# --------------------------------------------------------------------------- sviluppo intero
def _settings(case: dict, grain: bool = False) -> Settings:
    extra = {"grain_amount": 40, "grain_size": 30, "grain_roughness": 60} if grain else {}
    return Settings(builtin_profiles()["kodak-gold-200"], adjustments={**case, **extra})


@pytest.mark.parametrize("case", [EVERYTHING, {"temperature": 2000, "tint": -150, "exposure": -5, **{s: -100 for s in TONE},
                                               "vibrance": -100, "saturation": -100},
                                  {"temperature": 50000, "tint": 150, "exposure": 5, **{s: 100 for s in TONE},
                                   "vibrance": 100, "saturation": 100}, {}], ids=["everything", "all_min", "all_max", "defaults"])
@pytest.mark.parametrize("destination", [DEST_PREVIEW, DEST_JPEG])
def test_develop_identical(rust, case, destination):
    image = np.nan_to_num(_image(90, 120, seed=15), posinf=20.0, neginf=0.0)
    before = image.copy()
    py, rs = _both(develop, image, _settings(case, grain=True), destination, 1.54)
    _same(rs.pixels, py.pixels)
    _same(image, before)
    assert rust["profile_rgb_tone"] == 1


def test_preview_strips_identical_to_whole_with_rust(rust):
    """L'anteprima intera si sviluppa a strisce (interrompibile): con Rust strisce = intera = Python."""
    from types import SimpleNamespace

    from camera_oscura.ui.develop.preview_job import STOPPABLE_ROWS, _Worker
    pixels = np.nan_to_num(_image(3 * STOPPABLE_ROWS + 17, 90, seed=16), posinf=20.0, neginf=0.0)
    settings = _settings(EVERYTHING, grain=True)
    worker = SimpleNamespace(interrupted=False)
    strips = _Worker._develop_pixels(worker, pixels, settings, 1.0, stoppable=True)
    whole = _Worker._develop_pixels(worker, pixels, settings, 1.0, stoppable=False)
    _same(strips, whole)
    _engine(native.ENGINE_PYTHON)
    _same(_Worker._develop_pixels(worker, pixels, settings, 1.0, stoppable=True), whole)
    assert rust["tone_pixels"] >= 4  # una per striscia più l'intera


# --------------------------------------------------------------------------- ricadute su Python
def test_missing_module_develops_with_python(monkeypatch):
    """Rust scelto ma modulo assente: una riga nel registro, sviluppo identico a Python."""
    image = _image(30, 40, seed=17)
    _engine(native.ENGINE_PYTHON)
    expected = develop(image.copy(), _settings(EVERYTHING), DEST_PREVIEW, 1.0).pixels
    monkeypatch.setattr(native, "probe", lambda: native.Probe(None, native.ERR_MISSING, "assente"))
    lines = []
    native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    _same(develop(image, _settings(EVERYTHING), DEST_PREVIEW, 1.0).pixels, expected)
    assert len(lines) == 1 and native.ERR_MISSING in lines[0]


@pytest.mark.parametrize("failure", ["error", "real_panic"])
def test_error_mid_work_falls_back_to_python(rust, monkeypatch, failure):
    """Una funzione Rust che va in errore a metà lavoro (anche un panic VERO di Rust, dentro i
    thread di calcolo e senza il GIL): stesso risultato da Python, nessun crash, una riga sola, e
    da lì quella funzione resta su Python mentre le altre restano su Rust."""
    module = native.current().probe.module

    def broken(image, *args):
        if failure == "error":
            raise RuntimeError("calcolo rotto")
        module.debug_panic(image)  # panic di Rust in un thread del gruppo di calcolo
    monkeypatch.setattr(module, "tone_pixels", broken)
    image = _image(40, 50, seed=18)
    _engine(native.ENGINE_PYTHON)
    expected = develop(image.copy(), _settings(EVERYTHING), DEST_PREVIEW, 1.0).pixels
    _engine(native.ENGINE_RUST)
    for _ in range(2):
        _same(develop(image, _settings(EVERYTHING), DEST_PREVIEW, 1.0).pixels, expected)
    assert len(_LOG) == 1 and native.ERR_CALL_FAILED in _LOG[0] and "tone_pixels" in _LOG[0]
    assert "Panic" in _LOG[0] if failure == "real_panic" else "RuntimeError" in _LOG[0]
    assert rust["profile_rgb_tone"] == 2 and rust["presence_pixels"] == 2  # le altre su Rust
    _LOG.clear()


def test_debug_panic_is_a_python_exception(rust):
    """Il panic di Rust arriva a Python come eccezione (PanicException di PyO3), mai un crash."""
    module = native.current().probe.module
    with pytest.raises(BaseException) as caught:
        module.debug_panic(_image(8, 8))
    assert type(caught.value).__name__ == "PanicException"


# --------------------------------------------------------------------------- file veri
@pytest.mark.slow
@pytest.mark.skipif(not (ROLL / "session_a" / "scan_06.CR3").exists(),
                    reason="scansioni di prova non presenti in test_data")
def test_real_frames_identical_with_rust(rust):
    """Due fotogrammi veri (uno è il più chiaro del rullino) convertiti per
    l'anteprima e sviluppati con tutti i cursori mossi, una volta per motore."""
    from camera_oscura.catalog.previews import make_preview
    from camera_oscura.core.roll_batch import folder_roll_spec, measure_roll

    session = ROLL / "session_a"
    _engine(native.ENGINE_PYTHON)
    roll = measure_roll(folder_roll_spec(session, "kodak-gold-200", flat=session / "scan_06.CR3"), progress=None)
    for frame in (f for f in roll.spec.frames if f.name in ("scan_03", "scan_05")):
        converted = make_preview(roll.scan_for(frame, half_size=True), _settings({}), 2560)
        for case in (EVERYTHING, {"exposure": 1.5, "highlights": -100, "whites": 100, "vibrance": 100}):
            py, rs = _both(develop, converted.pixels, _settings(case, grain=True), DEST_PREVIEW,
                           converted.baseline_exposure)
            _same(rs.pixels, py.pixels)
    assert rust["tone_pixels"] == 4
