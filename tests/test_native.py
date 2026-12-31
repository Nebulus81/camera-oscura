"""Scelta tra il motore Python e quello Rust (core/native.py), con gli errori voluti. Quasi tutto con moduli Rust FINTI messi in sys.modules: i test passano anche su un PC senza
il modulo compilato. Quelli che usano il modulo vero si saltano con un messaggio se manca."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path, PureWindowsPath
from types import ModuleType

import pytest

from camera_oscura.core import native

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _restore():
    """Dopo ogni test il motore torna com'è all'avvio dei test: Python, nessun registro."""
    yield
    native.configure(None, env={})


def fake_module(version=native.INTERFACE_VERSION, **functions) -> ModuleType:
    module = ModuleType(native.MODULE_NAME)
    if version is not None:
        module.INTERFACE_VERSION = version
    for name, function in functions.items():
        setattr(module, name, function)
    return module


def use_fake(monkeypatch, module, functions=()):
    monkeypatch.setitem(sys.modules, native.MODULE_NAME, module)
    monkeypatch.setattr(native, "RUST_FUNCTIONS", frozenset(functions))


def python_double(x):
    return 2 * x


def real_module_or_skip() -> Path:
    found = native.probe()
    if not found.available:
        pytest.skip(f"modulo Rust compilato non disponibile ({found.error}): "
                    r".venv\Scripts\python.exe scripts\build_rust.py")
    return Path(found.module.__file__).parent


# --------------------------------------------------------------------------- versione dell'interfaccia
def test_rust_source_has_the_interface_version_python_expects():
    """La costante in rust/src/lib.rs e quella di core/native.py salgono insieme (anche senza
    compilare: si legge il sorgente)."""
    source = (ROOT / "rust" / "src" / "lib.rs").read_text(encoding="utf-8")
    found = re.findall(r"const INTERFACE_VERSION: u32 = (\d+);", source)
    assert found == [str(native.INTERFACE_VERSION)]


def test_compiled_module_matches():
    real_module_or_skip()
    engine = native.configure(native.ENGINE_RUST, env={})
    assert engine.probe.interface == native.INTERFACE_VERSION and engine.active == native.ENGINE_RUST


def test_rust_functions_switched_on():
    """Le funzioni accese, ognuna confermata identica al byte alla gemella Python (la
    riduzione, tests/test_rust_resize.py; lo sviluppo, tests/test_rust_develop.py; la
    conversione, tests/test_rust_convert.py; la grana, tests/test_rust_grain.py; la misura
    del rullino e la lettura RAW, tests/test_rust_measure.py; la codifica dei file,
    tests/test_rust_encode.py). Cambiare l'elenco
    = cambiare questo test di proposito."""
    assert native.RUST_FUNCTIONS == frozenset({"area_resize", "profile_rgb_tone", "tone_pixels", "presence_pixels",
                                               "flat_field_divide", "frame_maps", "canvas_maps", "divide_base",
                                               "invert_pixels", "channel_balance_pixels", "density_percentiles",
                                               "density_median", "grain_normalize", "grain_combine",
                                               "grain_pixels", "block_average", "tile_stats", "run_stats",
                                               "unit_float", "srgb_encode", "tiff_data", "dng_data"})


# --------------------------------------------------------------------------- modulo mancante o rovinato
def test_missing_module_falls_back_to_python(monkeypatch):
    lines = []
    monkeypatch.setattr(native, "MODULE_NAME", "camera_oscura_rs_che_non_esiste")
    engine = native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    assert engine.chosen == native.ENGINE_RUST and engine.active == native.ENGINE_PYTHON
    assert engine.probe.error == native.ERR_MISSING
    assert len(lines) == 1 and native.ERR_MISSING in lines[0] and "Python is used" in lines[0]
    assert native.run("anything", python_double, 4) == 8


def test_missing_module_with_python_chosen_writes_nothing(monkeypatch):
    """Su un PC senza Rust con Python scelto è normale: nessuna riga nel registro."""
    lines = []
    monkeypatch.setattr(native, "MODULE_NAME", "camera_oscura_rs_che_non_esiste")
    assert native.configure(None, env={}, report=lines.append).active == native.ENGINE_PYTHON
    assert lines == []


def test_package_without_its_compiled_file(monkeypatch, tmp_path):
    """Pacchetto presente ma il file compilato dentro non c'è (come un .pyd cancellato)."""
    package = tmp_path / "camera_oscura_rs_finto"
    package.mkdir()
    (package / "__init__.py").write_text("from .camera_oscura_rs_finto import *\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(native, "MODULE_NAME", "camera_oscura_rs_finto")
    lines = []
    engine = native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    assert engine.probe.error == native.ERR_LOAD_FAILED and engine.active == native.ENGINE_PYTHON
    assert len(lines) == 1 and native.ERR_LOAD_FAILED in lines[0]


def test_module_that_raises_while_loading(monkeypatch, tmp_path):
    (tmp_path / "camera_oscura_rs_rotto.py").write_text("raise OSError('DLL rovinata')\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(native, "MODULE_NAME", "camera_oscura_rs_rotto")
    assert native.probe().error == native.ERR_LOAD_FAILED


@pytest.mark.parametrize("damage", ["deleted", "renamed"])
def test_real_compiled_file_deleted_or_renamed(tmp_path, damage):
    """Il modulo VERO copiato fuori, con il file compilato cancellato o rinominato, caricato in un
    processo nuovo (in questo il modulo è già importato): Python, codice native_load_failed."""
    folder = real_module_or_skip()
    copy = tmp_path / native.MODULE_NAME
    shutil.copytree(folder, copy, ignore=shutil.ignore_patterns("__pycache__"))
    compiled = next(copy.glob("*.pyd"))
    compiled.unlink() if damage == "deleted" else compiled.rename(compiled.with_suffix(".pyd.old"))
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from camera_oscura.core import native; "
            "e = native.configure('rust', env={}, report=print); print('ACTIVE', e.active, e.probe.error)")
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert f"ACTIVE python {native.ERR_LOAD_FAILED}" in out.stdout
    assert out.stdout.count(native.ERR_LOAD_FAILED) == 2  # una riga nel registro + lo stato


@pytest.mark.parametrize("version", [native.INTERFACE_VERSION + 1, 0, None, "1"])
def test_other_interface_version_is_refused(monkeypatch, version):
    lines = []
    use_fake(monkeypatch, fake_module(version, double=lambda x: -1), ["double"])
    engine = native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    assert engine.probe.error == native.ERR_INTERFACE and engine.active == native.ENGINE_PYTHON
    assert len(lines) == 1 and native.ERR_INTERFACE in lines[0]
    assert native.run("double", python_double, 3) == 6  # mai la funzione del modulo rifiutato


# --------------------------------------------------------------------------- scelta del motore
@pytest.mark.parametrize("env_value", ["fast", "RUST", " rust", "1"])
def test_invalid_environment_value_means_python(monkeypatch, env_value):
    lines = []
    use_fake(monkeypatch, fake_module())
    engine = native.configure(native.ENGINE_RUST, env={native.ENGINE_ENV: env_value}, report=lines.append)
    assert engine.chosen == native.ENGINE_PYTHON
    assert len(lines) == 1 and native.ERR_INVALID_ENGINE in lines[0]


@pytest.mark.parametrize("preference", ["rovinato", 1, ["rust"], True, ""])
def test_damaged_preference_means_python(monkeypatch, preference):
    lines = []
    use_fake(monkeypatch, fake_module())
    engine = native.configure(preference, env={}, report=lines.append)
    assert engine.chosen == native.ENGINE_PYTHON
    assert len(lines) == 1 and native.ERR_INVALID_ENGINE in lines[0]


def test_environment_wins_over_preference(monkeypatch):
    use_fake(monkeypatch, fake_module())
    assert native.configure(native.ENGINE_PYTHON, env={native.ENGINE_ENV: "rust"}).active == native.ENGINE_RUST
    assert native.configure(native.ENGINE_RUST, env={native.ENGINE_ENV: "python"}).active == native.ENGINE_PYTHON
    assert native.configure(None, env={}).active == native.ENGINE_PYTHON  # di partenza


def test_rust_used_only_when_chosen_and_switched_on(monkeypatch):
    use_fake(monkeypatch, fake_module(double=lambda x: f"rust {x}", other=lambda x: "rust"), ["double"])
    native.configure(native.ENGINE_RUST, env={})
    assert native.run("double", python_double, 3) == "rust 3"
    assert native.run("other", python_double, 3) == 6  # non accesa: Python
    assert native.run("absent", python_double, 3) == 6  # accesa ma non nel modulo: Python
    native.configure(native.ENGINE_PYTHON, env={})
    assert native.run("double", python_double, 3) == 6


# --------------------------------------------------------------------------- errore durante il lavoro
class PanicException(BaseException):
    """Come quella di PyO3: un panic di Rust deriva da BaseException, non da Exception."""


@pytest.mark.parametrize("error", [RuntimeError("calcolo rotto"), ValueError("array"), PanicException("panic!")])
def test_rust_error_during_work_falls_back_once(monkeypatch, error):
    calls = []

    def broken(x):
        calls.append(x)
        raise error

    lines = []
    use_fake(monkeypatch, fake_module(double=broken), ["double"])
    native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    results = [native.run("double", python_double, x) for x in (1, 2, 3)]
    assert results == [2, 4, 6]  # risultato giusto dal Python
    assert calls == [1]  # dopo la prima caduta la funzione resta su Python
    assert len(lines) == 1 and native.ERR_CALL_FAILED in lines[0] and "double" in lines[0]
    native.configure(native.ENGINE_RUST, env={})  # al riavvio si riprova
    assert native.run("double", python_double, 4) == 8 and calls == [1, 4]


def test_error_that_python_also_gives_keeps_rust_on(monkeypatch):
    """Se anche Python va in errore con gli stessi ingressi (un ingresso non valido, es. un
    NaN nei toni), l'errore di Python sale come senza Rust, nessuna riga nel registro e la funzione
    resta su Rust (non torna a Python fino al riavvio senza motivo)."""
    calls = []

    def rust_refuses(x):
        calls.append(x)
        raise IndexError("rust")

    def python_refuses(x):
        if x < 0:
            raise IndexError("python")
        return x * 2

    lines = []
    use_fake(monkeypatch, fake_module(double=rust_refuses), ["double"])
    native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    with pytest.raises(IndexError, match="python"):
        native.run("double", python_refuses, -1)
    assert lines == [] and "double" not in native._failed
    assert native.run("double", python_refuses, 2) == 4  # questa volta Rust rotto: ricade, una riga
    assert calls == [-1, 2] and len(lines) == 1


def test_one_failed_function_does_not_stop_the_others(monkeypatch):
    def broken(x):
        raise RuntimeError("rotta")

    use_fake(monkeypatch, fake_module(double=broken, fine=lambda x: "rust"), ["double", "fine"])
    native.configure(native.ENGINE_RUST, env={})
    assert native.run("double", python_double, 1) == 2
    assert native.run("fine", python_double, 1) == "rust"


@pytest.mark.parametrize("stop", [KeyboardInterrupt, SystemExit])
def test_interrupts_are_not_swallowed(monkeypatch, stop):
    def interrupted(x):
        raise stop()

    use_fake(monkeypatch, fake_module(double=interrupted), ["double"])
    native.configure(native.ENGINE_RUST, env={})
    with pytest.raises(stop):
        native.run("double", python_double, 1)


def test_failures_at_the_same_moment_write_one_line(monkeypatch):
    """Due thread (anteprima e miniature) dentro la stessa funzione Rust quando cade: una sola
    riga nel registro. La barriera li fa cadere insieme, senza dipendere dal caso."""
    import threading
    together = threading.Barrier(2, timeout=10)

    def broken(x):
        together.wait()
        raise RuntimeError("rotta")

    lines = []
    use_fake(monkeypatch, fake_module(double=broken), ["double"])
    native.configure(native.ENGINE_RUST, env={}, report=lines.append)
    results = []
    threads = [threading.Thread(target=lambda: results.append(native.run("double", python_double, 5))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [10, 10] and len(lines) == 1


# --------------------------------------------------------------------------- comando del rullino
def test_roll_command_reads_the_engine_variable(monkeypatch, capsys, tmp_path):
    """`python -m camera_oscura.cli` usa la variabile CAMERA_OSCURA_ENGINE come l'app; un valore
    sbagliato si dice sullo schermo e si usa Python (la conversione vera è sostituita)."""
    from camera_oscura import cli
    monkeypatch.setattr(cli, "convert_command", lambda args: 0)
    use_fake(monkeypatch, fake_module())
    monkeypatch.setenv(native.ENGINE_ENV, "rust")
    assert cli.main(["convert", "--out", str(tmp_path)]) == 0
    assert native.current().active == native.ENGINE_RUST
    monkeypatch.setenv(native.ENGINE_ENV, "turbo")
    assert cli.main(["convert", "--out", str(tmp_path)]) == 0
    assert native.current().active == native.ENGINE_PYTHON
    assert native.ERR_INVALID_ENGINE in capsys.readouterr().err


# --------------------------------------------------------------------------- compilazione
def test_build_rust_without_cargo_says_so(monkeypatch, tmp_path, capsys):
    """Senza Rust installato: messaggio chiaro e uscita 1, prima di lanciare maturin."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("build_rust", ROOT / "scripts" / "build_rust.py")
    build_rust = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_rust)
    monkeypatch.setattr(build_rust.shutil, "which", lambda *a, **k: None)
    monkeypatch.setattr(build_rust.Path, "home", classmethod(lambda cls: tmp_path))
    ran = []
    monkeypatch.setattr(build_rust.subprocess, "run", lambda *a, **k: ran.append(a))
    with pytest.raises(SystemExit) as stop:
        build_rust.main()
    assert stop.value.code == 1 and ran == []
    assert "cargo non trovato" in capsys.readouterr().err


def test_build_rust_finds_personal_paths_in_the_module():
    """ERRORE VOLUTO: un modulo compilato con il percorso dei sorgenti dei crate nella cartella
    dell'utente (messaggi di panic) va fermato, con barre di Windows o normali, maiuscole o no,
    anche in UTF-16; il file pulito e i percorsi già riscritti passano."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("build_rust", ROOT / "scripts" / "build_rust.py")
    build_rust = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_rust)
    home = PureWindowsPath(r"E:\profiles\someone")
    cargo = home / ".cargo"
    folders = [home, cargo]
    dirty = rb"panic at E:\profiles\someone\.cargo\registry\src\pyo3\src\lib.rs" + b"\x00"
    assert build_rust.personal_paths(dirty, folders) == [str(home), str(cargo)]
    assert build_rust.personal_paths(b"e:/profiles/SOMEONE/x.rs", folders) == ["E:/profiles/someone"]
    assert build_rust.personal_paths(r"E:\profiles\someone\x".encode("utf-16-le"), folders) == [str(home)]
    assert build_rust.personal_paths(rb"panic at cargo\registry\src\pyo3\src\lib.rs", folders) == []
