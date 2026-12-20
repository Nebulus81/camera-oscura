"""La misura del rullino in Rust (rust/src/measure.rs) è identica al byte alle gemelle Python:
media di blocchi (film_base_auto._average_blocks), mediana e percentili dei quadratini
(film_base_auto._tile_stats), statistiche per colonna del rilevamento (detection._run_stats) e
conversione dei dati a 16 bit della lettura RAW (raw_io._unit_float). Si confrontano le funzioni da
sole (valori limite, NaN, infiniti, zero negativo, viste trasposte, il tipo d'uscita di numpy che
dipende dalla prima colonna, la soglia al confine del float32), la base automatica, la base da file,
il rilevamento e la lettura di una scansione vera; gli ingressi sbagliati (errore, mai un crash) e
le ricadute su Python. Senza il modulo compilato i test con Rust si saltano."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core import film_base_auto as fba
from camera_oscura.core import native, raw_io
from camera_oscura.core.geometry import detection

ROOT = Path(__file__).resolve().parents[1]
SESSION = ROOT / "test_data" / "roll" / "session_b"
ONE_TO_ONE = ROOT / "test_data" / "roll" / "session_e"
MEASURE_FUNCTIONS = ("block_average", "tile_stats", "run_stats", "unit_float")
SPECIALS = np.array([0.0, -0.0, 1e-45, 1e-40, 1e-7, 0.01, 0.18, 1.0, 16.0, 1e30, -0.02, -1.0,
                     np.inf, -np.inf, np.nan], np.float32)
_LOG: list[str] = []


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
    image = np.exp2(rng.uniform(-10, 1, (height, width, 3))).astype(np.float32)
    if specials and image.size > 3 * len(SPECIALS):
        flat = image.reshape(-1)
        flat[rng.choice(flat.size, 3 * len(SPECIALS), replace=False)] = np.tile(SPECIALS, 3)
    return image


@pytest.fixture(autouse=True)
def _python_after():
    yield
    native.configure(None, env={})


@pytest.fixture
def rust(monkeypatch):
    """Motore Rust con il modulo VERO; `calls` conta le chiamate arrivate a Rust; il registro deve
    restare vuoto (nessuna ricaduta)."""
    found = native.probe()
    if not found.available:
        pytest.skip(f"modulo Rust compilato non disponibile ({found.error}): "
                    r".venv\Scripts\python.exe scripts\build_rust.py")
    calls = {name: 0 for name in MEASURE_FUNCTIONS}
    _LOG.clear()
    for name in MEASURE_FUNCTIONS:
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


# --------------------------------------------------------------------------- media di blocchi
@pytest.mark.parametrize("shape,factor", [((53, 71), 2), ((53, 71), 3), ((60, 90), 7), ((2012, 3011), 2),
                                          ((2012, 3011), 3), ((5, 5), 5), ((4, 9), 4), ((3, 3), 4), ((130, 260), 130)])
def test_block_average_identical(rust, shape, factor):
    image = _image(*shape, seed=sum(shape) + factor)
    _same(rust_out := fba.average_blocks(image, factor), fba._average_blocks(image, factor))
    assert rust["block_average"] == 1 and rust_out.dtype == np.float32


def test_block_average_factor_one_is_the_image_itself(rust):
    image = _image(seed=1)
    assert fba.average_blocks(image, 1) is image and rust["block_average"] == 0


@pytest.mark.parametrize("view", ["flipped", "columns_backwards", "crop", "every_other_row"])
def test_block_average_views_stay_on_python(rust, view):
    """Su una vista non contigua numpy può sommare in un altro ordine: resta tutto a Python."""
    image = _image(80, 90, seed=2)
    v = {"flipped": image[::-1], "columns_backwards": image[:, ::-1], "crop": image[5:70, 3:80],
         "every_other_row": image[::2]}[view]
    _same(fba.average_blocks(v, 3), fba._average_blocks(v, 3))
    assert rust["block_average"] == 0


# --------------------------------------------------------------------------- quadratini
def _tiles(rows, cols, n, seed, specials=True):
    rng = np.random.default_rng(seed)
    tiles = rng.uniform(0, 1, (rows, cols, n, 3)).astype(np.float32)
    if specials:
        flat = tiles.reshape(-1)
        flat[rng.choice(flat.size, min(flat.size, 45), replace=False)] = np.resize(SPECIALS, min(flat.size, 45))
    return tiles


@pytest.mark.parametrize("rows,cols,n", [(3, 4, 100), (5, 2, 1), (2, 2, 2), (4, 3, 9), (100, 150, 100),
                                         (1, 1, 1000), (0, 4, 16), (3, 0, 16)])
@pytest.mark.parametrize("specials", [False, True])
def test_tile_stats_identical(rust, rows, cols, n, specials):
    tiles = _tiles(rows, cols, n, seed=rows * 7 + n, specials=specials)
    _same(native.run("tile_stats", fba._tile_stats, tiles), fba._tile_stats(tiles))
    assert rust["tile_stats"] == 1


def test_tile_stats_constant_and_negative_zero_tiles(rust):
    """Quadratini tutti uguali, di zeri negativi o con infiniti: lo stesso segno dello zero di numpy."""
    tiles = np.stack([np.full((4, 3), v, np.float32) for v in (-0.0, 0.0, 0.5, np.inf, -np.inf)])[None]
    tiles[0, 3, 0] = 1.0  # un quadratino con un solo valore diverso (infinito e numero insieme)
    _same(native.run("tile_stats", fba._tile_stats, tiles), fba._tile_stats(tiles))


def test_tiles_float64_stays_on_python(rust):
    small = _image(60, 80, seed=3).astype(np.float64)
    fba._tiles(small)
    assert rust["tile_stats"] == 0


# --------------------------------------------------------------------------- colonne del rilevamento
def _columns(rows, cols, seed, first_empty=False, holes=0.3):
    rng = np.random.default_rng(seed)
    level = rng.normal(-1, 0.5, (rows, cols)).astype(np.float32)
    detail = rng.normal(0, 0.05, (rows, cols)).astype(np.float32)
    film = rng.random((rows, cols)) > holes
    if cols > 2:
        film[:, 2] = False  # una colonna senza pellicola
    film[:, 0] = not first_empty if rows else False
    return level, detail, film


@pytest.mark.parametrize("rows,cols", [(50, 7), (612, 670), (183, 1003), (5, 3), (1, 9), (700, 4), (2, 1)])
@pytest.mark.parametrize("first_empty", [False, True])
def test_run_stats_identical(rust, rows, cols, first_empty):
    """Anche il TIPO dei percentili: float32 se la prima colonna non ha pellicola, altrimenti float64."""
    level, detail, film = _columns(rows, cols, seed=rows + cols, first_empty=first_empty)
    out = native.run("run_stats", detection._run_stats, level, detail, film, 0.04405177722356485)
    _same(out, detection._run_stats(level, detail, film, 0.04405177722356485))
    assert out[1].dtype == (np.float32 if first_empty else np.float64)
    assert rust["run_stats"] == 1


def test_run_stats_transposed_views_and_specials(rust):
    """Le viste trasposte del rilevamento, con NaN, infiniti e zeri negativi DENTRO la pellicola."""
    level, detail, film = _columns(90, 60, seed=4)
    flat_level, flat_detail = level.reshape(-1), detail.reshape(-1)
    rng = np.random.default_rng(5)
    for target in (flat_level, flat_detail):
        target[rng.choice(target.size, 45, replace=False)] = np.resize(SPECIALS, 45)
    for v in ((level.T, detail.T, film.T), (level[10:70, :], detail[10:70, :], film[10:70, :]),
              (level[:, 5:50].T, detail[:, 5:50].T, film[:, 5:50].T)):
        _same(native.run("run_stats", detection._run_stats, *v, 0.05), detection._run_stats(*v, 0.05))
    assert rust["run_stats"] == 3


def test_run_stats_threshold_at_the_float32_boundary(rust):
    """|dettaglio − mediana| = float32(0,1) e soglia appena sopra 0,1: in double il pixel è anomalo,
    in float32 (la prima colonna è senza pellicola) no. Con Rust lo stesso conteggio nei due casi."""
    threshold = 0.1 + 2 ** -30
    level = np.zeros((6, 3), np.float32)
    detail = np.zeros((6, 3), np.float32)
    detail[5, 1] = np.float32(0.1)  # mediana della colonna 0: distanza proprio float32(0,1)
    counts = {}
    for first_empty in (False, True):
        film = np.ones((6, 3), bool)
        film[:, 0] = not first_empty
        out = native.run("run_stats", detection._run_stats, level, detail, film, threshold)
        _same(out, detection._run_stats(level, detail, film, threshold))
        counts[first_empty] = int(out[4][1])
    assert counts == {False: 1, True: 0}


def test_run_stats_distance_equal_to_threshold_is_not_anomalous(rust):
    """In double, una distanza UGUALE alla soglia non è anomala (> e non >=)."""
    threshold = float(np.float32(0.1))
    level, detail, film = np.zeros((6, 2), np.float32), np.zeros((6, 2), np.float32), np.ones((6, 2), bool)
    detail[5, 1] = np.float32(0.1)
    out = native.run("run_stats", detection._run_stats, level, detail, film, threshold)
    _same(out, detection._run_stats(level, detail, film, threshold))
    assert out[1].dtype == np.float64 and int(out[4][1]) == 0


def test_run_stats_no_columns_raises_like_numpy(rust):
    """numpy rifiuta un asse vuoto: con Rust lo stesso errore, e la funzione resta su Rust."""
    empty = np.zeros((5, 0), np.float32)
    with pytest.raises(ValueError):
        native.run("run_stats", detection._run_stats, empty, empty, np.zeros((5, 0), bool), 0.1)
    assert _LOG == [] and "run_stats" not in native._failed


# --------------------------------------------------------------------------- lettura RAW
def test_unit_float_every_16_bit_value(rust):
    rgb16 = np.arange(65536 * 3, dtype=np.uint32).reshape(-1, 256, 3).astype(np.uint16)
    _same(native.run("unit_float", raw_io._unit_float, rgb16), raw_io._unit_float(rgb16))
    assert rust["unit_float"] == 1


def test_unit_float_views_stay_on_python(rust, monkeypatch):
    """Solo i dati contigui a 16 bit di LibRaw vanno a Rust."""
    rgb16 = np.arange(600, dtype=np.uint16).reshape(10, 20, 3)

    class _Raw:
        def __init__(self, data):
            self.data = data

        def postprocess(self, **_kw):
            return self.data

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False
    monkeypatch.setattr(raw_io, "_info_from_raw", lambda raw: None)
    for data, to_rust in ((rgb16, 1), (rgb16[:, ::-1], 0), (rgb16.astype(np.uint8), 0)):
        monkeypatch.setattr(raw_io.rawpy, "imread", lambda _p, _d=data: _Raw(_d))
        before = rust["unit_float"]
        _same(raw_io.load_linear("finto.CR3").pixels, raw_io._unit_float(data))
        assert rust["unit_float"] - before == to_rust


# --------------------------------------------------------------------------- scansioni vere
def _both(function):
    native.configure(native.ENGINE_PYTHON, env={})
    expected = function()
    native.configure(native.ENGINE_RUST, env={}, report=_LOG.append)
    return function(), expected


def _summary(auto):
    return None if auto.base is None else (auto.method, repr(auto.base), auto.blank_fraction, auto.regions)


@pytest.mark.skipif(not (SESSION / "scan_07.CR3").exists(), reason="scansioni di prova non presenti")
@pytest.mark.parametrize("path", [SESSION / "scan_07.CR3", SESSION / "scan_11.CR3",
                                  ONE_TO_ONE / "scan_33.CR3"], ids=lambda p: p.stem)
def test_real_scan_measure_identical(rust, path):
    """Lettura, base precisa, con campo piatto, larga, da file e rilevamento: tutto uguale."""
    if not path.exists():
        pytest.skip(f"{path.name} non presente")

    def measure():
        image = raw_io.load_linear(path, half_size=True)
        s, m = image.pixels, image.info.xyz_to_camera
        wide = fba.find_base_auto(s, m, wide=True)
        return (image.pixels, _summary(fba.find_base_auto(s, m)),
                _summary(fba.find_base_auto(s, m, uniform_light=True)), _summary(wide),
                _summary(fba.find_base_in_file(s, m)), detection.detect_frame(s, m, wide.base).to_dict())
    got, expected = _both(measure)
    _same(got[0], expected[0])
    assert got[1:] == expected[1:]
    assert all(rust[name] > 0 for name in MEASURE_FUNCTIONS), rust


# --------------------------------------------------------------------------- ingressi e ricadute
def test_python_twins_leave_inputs_untouched():
    image, tiles = _image(seed=6), _tiles(3, 4, 16, seed=6)
    level, detail, film = _columns(40, 9, seed=6)
    rgb16 = np.arange(300, dtype=np.uint16).reshape(10, 10, 3)
    before = [a.copy() for a in (image, tiles, level, detail, film, rgb16)]
    fba._average_blocks(image, 3)
    fba._tile_stats(tiles)
    detection._run_stats(level, detail, film, 0.05)
    raw_io._unit_float(rgb16)
    for a, b in zip((image, tiles, level, detail, film, rgb16), before):
        _same(a, b)


def test_rust_leaves_inputs_untouched(rust):
    image, tiles = _image(seed=7), _tiles(3, 4, 16, seed=7)
    level, detail, film = _columns(40, 9, seed=7)
    rgb16 = np.arange(300, dtype=np.uint16).reshape(10, 10, 3)
    before = [a.copy() for a in (image, tiles, level, detail, film, rgb16)]
    module = _module()
    module.block_average(image, 3)
    module.tile_stats(tiles)
    module.run_stats(level, detail, film, 0.05)
    module.unit_float(rgb16)
    for a, b in zip((image, tiles, level, detail, film, rgb16), before):
        _same(a, b)


@pytest.mark.parametrize("bad", ["blocks_two_channels", "blocks_factor_zero", "blocks_view", "blocks_float64",
                                 "tiles_two_channels", "tiles_no_pixels", "tiles_float64", "run_shapes",
                                 "run_film_not_bool", "run_level_float64", "unit_view", "unit_float32"])
def test_rust_refuses_wrong_inputs_without_crashing(rust, bad):
    """Ingressi che l'app non manda mai: un errore Python, mai un crash."""
    module = _module()
    image = _image(10, 12, seed=8)
    level, detail, film = _columns(10, 6, seed=8)
    call = {
        "blocks_two_channels": lambda: module.block_average(image[..., :2].copy(), 2),
        "blocks_factor_zero": lambda: module.block_average(image, 0),
        "blocks_view": lambda: module.block_average(image[:, ::-1], 2),
        "blocks_float64": lambda: module.block_average(image.astype(np.float64), 2),
        "tiles_two_channels": lambda: module.tile_stats(np.zeros((2, 2, 4, 2), np.float32)),
        "tiles_no_pixels": lambda: module.tile_stats(np.zeros((2, 2, 0, 3), np.float32)),
        "tiles_float64": lambda: module.tile_stats(np.zeros((2, 2, 4, 3))),
        "run_shapes": lambda: module.run_stats(level, detail[:5].copy(), film, 0.1),
        "run_film_not_bool": lambda: module.run_stats(level, detail, film.astype(np.uint8), 0.1),
        "run_level_float64": lambda: module.run_stats(level.astype(np.float64), detail, film, 0.1),
        "unit_view": lambda: module.unit_float(np.zeros((4, 6, 3), np.uint16)[:, ::2]),
        "unit_float32": lambda: module.unit_float(np.zeros((4, 4, 3), np.float32)),
    }[bad]
    with pytest.raises((ValueError, TypeError)):
        call()


def test_missing_module_uses_python(monkeypatch):
    image = _image(seed=9)
    native.configure(native.ENGINE_PYTHON, env={})
    expected = fba.find_base_auto(image, np.eye(3))
    monkeypatch.setattr(native, "probe", lambda: native.Probe(None, native.ERR_MISSING, "assente"))
    lines = []
    native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    assert _summary(fba.find_base_auto(image, np.eye(3))) == _summary(expected)
    assert len(lines) == 1 and native.ERR_MISSING in lines[0]


@pytest.mark.parametrize("failure", ["error", "real_panic"])
@pytest.mark.parametrize("name", MEASURE_FUNCTIONS)
def test_error_mid_work_falls_back_to_python(rust, monkeypatch, failure, name):
    """Una funzione della misura che va in errore (anche un panic VERO): stesso risultato da Python,
    una riga sola, quella funzione resta su Python."""
    module = _module()

    def broken(*args):
        if failure == "error":
            raise RuntimeError("calcolo rotto")
        module.debug_panic(np.zeros((4, 4, 3), np.float32))
    monkeypatch.setattr(module, name, broken)
    image = _image(seed=10)
    tiles = _tiles(3, 4, 16, seed=10)
    level, detail, film = _columns(40, 9, seed=10)
    rgb16 = np.arange(300, dtype=np.uint16).reshape(10, 10, 3)
    call, twin, args = {
        "block_average": (fba.average_blocks, fba._average_blocks, (image, 3)),
        "tile_stats": (lambda t: native.run("tile_stats", fba._tile_stats, t), fba._tile_stats, (tiles,)),
        "run_stats": (lambda *a: native.run("run_stats", detection._run_stats, *a), detection._run_stats,
                      (level, detail, film, 0.05)),
        "unit_float": (lambda d: native.run("unit_float", raw_io._unit_float, d), raw_io._unit_float, (rgb16,)),
    }[name]
    for _ in range(2):
        _same(call(*args), twin(*args))
    assert len(_LOG) == 1 and native.ERR_CALL_FAILED in _LOG[0] and name in _LOG[0]
    assert "Panic" in _LOG[0] if failure == "real_panic" else "RuntimeError" in _LOG[0]
    _LOG.clear()
