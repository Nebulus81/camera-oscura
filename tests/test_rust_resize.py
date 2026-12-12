"""La riduzione per area in Rust (rust/src/resize.rs) è identica al byte alla gemella
Python (cv2.resize INTER_AREA), sulla funzione e nei punti che la chiamano (anteprima, bozza,
miniature ed export passano tutti da `resize_long_side`). Con il motore Rust acceso si controlla
anche che la chiamata sia andata davvero a Rust (nessuna ricaduta silenziosa su Python) e che
l'ingresso resti intatto. Senza il modulo compilato i test si saltano con un messaggio."""

from __future__ import annotations

import re
from pathlib import Path

import cv2
import numpy as np
import pytest
from render_reference import XYZ_TO_CAMERA, flat_frame, roll_levels, synthetic_base, synthetic_negative

from camera_oscura.catalog.previews import make_preview
from camera_oscura.core import native
from camera_oscura.core.export.files import area_resize, resize_long_side, write_jpeg, write_tiff
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.flat_field import build_flat_field
from camera_oscura.core.render import Scan, Settings

ROOT = Path(__file__).resolve().parents[1]
ROLL = ROOT / "test_data" / "roll"


def _same(a: np.ndarray, b: np.ndarray) -> None:
    """Stesso tipo, stessa forma, stessi byte (anche -0.0 contro 0.0 e i bit dei NaN)."""
    assert a.dtype == b.dtype and a.shape == b.shape
    assert a.tobytes() == b.tobytes()


def _image(height, width, channels=3, seed=0, dtype=np.float32) -> np.ndarray:
    """Valori come quelli dell'app (0..1 e oltre il bianco) più i casi difficili: zeri, -0.0,
    rumore sotto il nero, NaN e infiniti sparsi."""
    rng = np.random.default_rng(seed)
    shape = (height, width) if channels is None else (height, width, channels)
    image = rng.uniform(-0.05, 1.8, shape).astype(np.float32)
    flat = image.reshape(-1)
    if flat.size > 40:
        flat[rng.integers(0, flat.size, 12)] = 0.0
        flat[rng.integers(0, flat.size, 12)] = -0.0
        flat[rng.integers(0, flat.size, 3)] = [np.nan, np.inf, -np.inf]
    return image.astype(dtype)


_LOG: list[str] = []  # righe del registro del motore durante il test: devono restare vuote


def _engine(name: str) -> None:
    native.configure(name, env={}, report=_LOG.append)


@pytest.fixture(autouse=True)
def _python_after():
    yield
    native.configure(None, env={})


@pytest.fixture
def rust(monkeypatch):
    """Motore Rust acceso con il modulo VERO; `calls` conta le chiamate arrivate a Rust, `lines`
    raccoglie le righe del registro (devono restare vuote: nessuna ricaduta)."""
    found = native.probe()
    if not found.available:
        pytest.skip(f"modulo Rust compilato non disponibile ({found.error}): "
                    r".venv\Scripts\python.exe scripts\build_rust.py")
    real = found.module.area_resize
    calls = []
    _LOG.clear()

    def spy(*args):
        calls.append(args[1:])
        return real(*args)

    monkeypatch.setattr(found.module, "area_resize", spy)
    _engine(native.ENGINE_RUST)
    assert native.current().active == native.ENGINE_RUST
    yield calls, _LOG
    assert _LOG == [], _LOG  # nessuna ricaduta su Python


def _both(function, *args, **kwargs):
    """`function` con Python e poi con Rust (motore riconfigurato in mezzo)."""
    _engine(native.ENGINE_PYTHON)
    py = function(*args, **kwargs)
    _engine(native.ENGINE_RUST)
    return py, function(*args, **kwargs)


# --------------------------------------------------------------------------- la funzione
SIZES = [  # (altezza, larghezza) di partenza → (larghezza, altezza) d'arrivo
    ((37, 53), (20, 14)),        # scala qualsiasi
    ((40, 60), (30, 20)),        # scala 2 esatta (strada "blocchi")
    ((36, 54), (18, 12)),        # scala 3 (blocchi di 9: gruppi di quattro più uno)
    ((64, 64), (16, 16)),        # scala 4
    ((41, 61), (30, 20)),        # quasi 2, non esatta
    ((7, 300), (100, 2)),        # striscia: una sola riga di pesi pieni
    ((300, 7), (2, 100)),
    ((5, 4), (1, 1)),            # tutto in un pixel
    ((1, 9), (3, 1)),            # una riga sola
    ((9, 1), (1, 3)),
    ((12, 12), (12, 12)),        # stessa misura: copia (il -0.0 resta)
    ((1300, 3510), (1080, 400)),  # XPan
    ((700, 2100), (512, 171)),   # 6×17
    ((1707, 2560), (512, 341)),  # la bozza dello Sviluppo
]


@pytest.mark.parametrize("source, target", SIZES)
def test_rust_function_identical_to_python(rust, source, target):
    calls, _ = rust
    pixels = _image(*source, seed=sum(source))
    before = pixels.copy()
    out = native.current().probe.module.area_resize(pixels, *target)
    _same(out, cv2.resize(before, target, interpolation=cv2.INTER_AREA))
    _same(pixels, before)  # l'ingresso non cambia
    assert out is not pixels and calls


def test_rust_identical_on_many_random_sizes(rust):
    """300 misure a caso: ogni combinazione di bordi delle celle."""
    rng = np.random.default_rng(8)
    module = native.current().probe.module
    for _ in range(300):
        h, w = (int(v) for v in rng.integers(1, 260, 2))
        long_side = int(rng.integers(1, max(h, w) + 1))
        scale = long_side / max(h, w)
        target = (max(1, round(w * scale)), max(1, round(h * scale)))
        pixels = _image(h, w, seed=h * 1000 + w)
        _same(module.area_resize(pixels, *target), area_resize(pixels, *target))


# --------------------------------------------------------------------------- resize_long_side
@pytest.mark.parametrize("shape, long_side", [
    ((601, 901, 3), 300),    # lati dispari
    ((1200, 1800, 3), 900),  # scala 2 esatta
    ((1200, 1800, 3), 600),  # scala 3 esatta
    ((1001, 1, 3), 10),      # strettissima: la larghezza arriva a 1
    ((2, 2000, 3), 7),
    ((1300, 3510, 3), 1080),  # XPan
    ((700, 2100, 3), 512),   # 6×17
    ((2600, 3900, 3), 2560),  # grande: la riduzione della scansione per l'anteprima
])
def test_long_side_identical_with_rust(rust, shape, long_side):
    calls, _ = rust
    pixels = _image(*shape)
    before = pixels.copy()
    py, rs = _both(resize_long_side, pixels, long_side)
    _same(rs, py)
    _same(pixels, before)
    assert len(calls) == 1  # andata davvero a Rust, una volta


@pytest.mark.parametrize("dtype", [np.float16, np.float64, np.uint8])
def test_other_input_types_are_converted_first(rust, dtype):
    calls, _ = rust
    if dtype == np.uint8:  # interi 0..255 (senza NaN né infiniti, che un intero non ha)
        pixels = np.clip(np.nan_to_num(_image(90, 130), posinf=1, neginf=0) * 140, 0, 255).astype(dtype)
    else:
        pixels = _image(90, 130, dtype=dtype)
    before = pixels.copy()
    py, rs = _both(resize_long_side, pixels, 50)
    _same(rs, py)
    assert rs.dtype == np.float32 and len(calls) == 1
    _same(pixels, before)


@pytest.mark.parametrize("view", ["every_other_row", "columns_backwards", "transposed", "channel_slice"])
def test_non_contiguous_inputs(rust, view):
    calls, _ = rust
    base = _image(160, 240, channels=4)
    pixels = {"every_other_row": base[::2, :, :3], "columns_backwards": base[:, ::-1, :3],
              "transposed": base[:, :, :3].transpose(1, 0, 2), "channel_slice": base[..., 1:]}[view]
    assert not pixels.flags["C_CONTIGUOUS"]
    before = base.copy()
    py, rs = _both(resize_long_side, pixels, 70)
    _same(rs, py)
    _same(base, before)
    assert len(calls) == 1


def test_edge_cases_like_python(rust):
    calls, _ = rust
    one = _image(1, 1)
    assert resize_long_side(one, 1) is one  # 1×1: invariata
    small = _image(30, 40)
    assert resize_long_side(small, 2160) is small  # già più piccola: invariata, mai ingrandita
    assert resize_long_side(small, None) is small
    assert calls == []
    empty = np.zeros((0, 5000, 3), np.float32)  # vuota: lo stesso errore di OpenCV con i due motori
    for engine in native.ENGINES:
        _engine(engine)
        with pytest.raises(cv2.error):
            resize_long_side(empty, 2000)
    assert calls == []


def test_nan_everywhere(rust):
    calls, _ = rust
    pixels = np.full((50, 70, 3), np.nan, np.float32)
    py, rs = _both(resize_long_side, pixels, 20)
    _same(rs, py)
    assert np.isnan(rs).all() and len(calls) == 1


@pytest.mark.parametrize("channels", [None, 1, 4])
def test_other_channel_counts_stay_on_python(rust, channels):
    """Con 1 o 4 canali e scala 2 OpenCV somma in un altro ordine: restano su OpenCV, come prima."""
    calls, _ = rust
    pixels = _image(40, 60, channels=channels)
    py, rs = _both(resize_long_side, pixels, 30)
    _same(rs, py)
    assert calls == []


@pytest.mark.parametrize("bad", ["four_channels", "not_contiguous", "zero", "bigger", "float64"])
def test_rust_refuses_wrong_inputs_without_crashing(rust, bad):
    """Ingressi che l'app non manda mai: un errore Python, mai un crash."""
    module = native.current().probe.module
    pixels = _image(20, 30)
    args = {"four_channels": (_image(20, 30, channels=4), 10, 7), "not_contiguous": (pixels[::2], 10, 5),
            "zero": (pixels, 0, 5), "bigger": (pixels, 31, 20), "float64": (pixels.astype(np.float64), 10, 7)}[bad]
    with pytest.raises((ValueError, TypeError)):
        module.area_resize(*args)


# --------------------------------------------------------------------------- chi la chiama
def _scan() -> Scan:
    return Scan(pixels=synthetic_negative(), xyz_to_camera=XYZ_TO_CAMERA, detection=None,
                base=synthetic_base(), flat=build_flat_field(flat_frame()), roll=roll_levels())


def test_preview_identical_with_rust(rust):
    """Anteprima (scansione ridotta, poi conversione): pixel, esposizione e luci uguali."""
    calls, _ = rust
    settings = Settings(builtin_profiles()["kodak-gold-200"])
    py, rs = _both(make_preview, _scan(), settings, 25)
    _same(rs.pixels, py.pixels)
    assert rs.baseline_exposure == py.baseline_exposure and rs.highlights == py.highlights
    assert len(calls) == 1


def test_jpeg_and_tiff_files_identical_with_rust(rust, tmp_path):
    calls, _ = rust
    pixels = np.clip(_image(400, 600), 0.0, 1.0)
    pixels = np.nan_to_num(pixels, nan=0.5)
    for engine in native.ENGINES:
        _engine(engine)
        write_jpeg(tmp_path / f"{engine}.jpg", pixels, 92, long_side=250)
        write_tiff(tmp_path / f"{engine}.tif", pixels, long_side=250)
    for suffix in (".jpg", ".tif"):
        assert (tmp_path / f"rust{suffix}").read_bytes() == (tmp_path / f"python{suffix}").read_bytes()
    assert len(calls) == 2


# --------------------------------------------------------------------------- elenco delle funzioni
def test_every_native_call_is_switched_on_and_compiled():
    """Ogni `native.run("nome", ...)` del codice ha il nome in RUST_FUNCTIONS e (se il modulo è
    compilato) nel modulo: una funzione tolta dall'elenco o mai compilata resterebbe in Python
    senza dirlo a nessuno (l'app non cade: ricade su Python)."""
    source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src").rglob("*.py"))
    used = set(re.findall(r"native\.run\(\s*\"(\w+)\"", source))
    assert used, "nessuna chiamata a native.run trovata"
    missing = used - native.RUST_FUNCTIONS
    assert not missing, f"chiamate a native.run senza la voce in RUST_FUNCTIONS: {sorted(missing)}"
    found = native.probe()
    if found.available:
        absent = sorted(n for n in native.RUST_FUNCTIONS if not hasattr(found.module, n))
        assert not absent, f"in RUST_FUNCTIONS ma non nel modulo compilato: {absent}"


# --------------------------------------------------------------------------- export vero
@pytest.mark.slow
@pytest.mark.skipif(not (ROLL / "session_a" / "scan_06.CR3").exists(),
                    reason="scansioni di prova non presenti in test_data")
def test_real_export_identical_with_rust(rust, tmp_path):
    """Due fotogrammi veri (6000×4000) esportati in DNG + JPEG con la cornice e in TIFF ridotto,
    una volta per motore: file identici al byte."""
    from camera_oscura.core.export.film_frame import builtin_film_frame
    from camera_oscura.core.export.frame_export import FORMAT_DNG, FORMAT_TIFF, ExportOptions, export_frame
    from camera_oscura.core.roll_batch import folder_roll_spec, measure_roll

    calls, _ = rust
    session = ROLL / "session_a"
    _engine(native.ENGINE_PYTHON)
    roll = measure_roll(folder_roll_spec(session, "kodak-gold-200", flat=session / "scan_06.CR3"), progress=None)
    settings = Settings(builtin_profiles()["kodak-gold-200"])
    frames = [f for f in roll.spec.frames if f.name in ("scan_03", "scan_05")]
    assert len(frames) == 2
    try:
        frame = builtin_film_frame()
    except Exception:  # cornice incorporata assente (copia senza il PNG): export senza cornice
        frame = None
    options = [ExportOptions(FORMAT_DNG, also_jpeg=True, long_side=2160, film_frame=frame),
               ExportOptions(FORMAT_TIFF, also_jpeg=False, long_side=1080)]
    for engine in native.ENGINES:
        _engine(engine)
        (tmp_path / engine).mkdir()
        for f in frames:
            scan = roll.scan_for(f)
            for n, option in enumerate(options):
                export_frame(scan, settings, option, tmp_path / engine, f"{f.name}_{n}", roll.spec.metadata)
    python_files = sorted(p.name for p in (tmp_path / "python").iterdir())
    assert python_files == sorted(p.name for p in (tmp_path / "rust").iterdir()) and len(python_files) == 6
    for name in python_files:
        assert (tmp_path / "rust" / name).read_bytes() == (tmp_path / "python" / name).read_bytes(), name
    assert len(calls) >= 4  # JPEG e TIFF ridotti dei due fotogrammi


# --------------------------------------------------------------------------- GIL
def _other_thread_runs_during(call, tries=20) -> bool:
    """Vero se un altro thread Python lavora MENTRE `call` calcola. Con l'intervallo di cambio
    del GIL a 10 s il thread principale non cede mai il GIL da solo: l'altro thread può contare
    solo se `call` lo lascia libero (come fa OpenCV)."""
    import sys
    import threading
    import time
    count, stop = [0], threading.Event()

    def counter():
        while not stop.is_set():
            count[0] += 1
            time.sleep(0)  # cede il GIL a ogni giro: il thread principale lo riprende subito

    call()  # la prima chiamata carica una volta l'API di numpy (un import, che cede il GIL)
    old = sys.getswitchinterval()
    sys.setswitchinterval(10.0)
    worker = threading.Thread(target=counter, daemon=True)
    try:
        worker.start()
        time.sleep(0.05)  # il contatore è partito
        for _ in range(tries):
            before = count[0]
            call()
            if count[0] != before:
                return True
        return False
    finally:
        stop.set()
        sys.setswitchinterval(old)
        worker.join(5)


def test_rust_releases_the_gil_like_opencv(rust):
    """Mentre Rust riduce un'immagine, gli altri thread (l'interfaccia, mentre l'anteprima si
    calcola nel suo thread) continuano: Rust lascia il GIL come OpenCV. OpenCV fa da controllo
    del metodo."""
    module = native.current().probe.module
    pixels = _image(1500, 2250)
    assert _other_thread_runs_during(lambda: cv2.resize(pixels, (800, 533), interpolation=cv2.INTER_AREA))
    assert _other_thread_runs_during(lambda: module.area_resize(pixels, 800, 533))
