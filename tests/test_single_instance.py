"""Una sola Camera Oscura aperta per utente (ui/single_instance.py).

Le prove con due processi usano un nome del mutex solo per il test (variabile
CAMERA_OSCURA_INSTANCE), così non disturbano un'app vera aperta sullo stesso PC. Il secondo
processo fa l'avvio vero (`python -m camera_oscura.ui`) con un `main` finto al posto
dell'interfaccia: se il controllo manca, il finto `main` lascia un segno e non si apre nulla.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from camera_oscura.ui import single_instance
from camera_oscura.ui.single_instance import ENV

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="mutex di Windows")

# Avvio vero con un `main` finto: segna "ui_<pid>" in MARKS e resta aperto per HOLD secondi.
# All'uscita stampa se il catalogo è stato importato e se è nata una QApplication.
LAUNCH = """
import atexit, os, runpy, sys, time, types
marks, hold = sys.argv[1], float(sys.argv[2])
fake = types.ModuleType("camera_oscura.ui.app")
def main():
    open(os.path.join(marks, f"ui_{os.getpid()}"), "w").close()
    time.sleep(hold)
    return 0
fake.main = main
sys.modules["camera_oscura.ui.app"] = fake
def report():
    widgets = sys.modules.get("PySide6.QtWidgets")
    app = widgets is not None and widgets.QApplication.instance() is not None
    catalog = any(m.startswith("camera_oscura.catalog") for m in sys.modules)
    print(f"CATALOG={catalog} QAPP={app}", flush=True)
atexit.register(report)
runpy.run_module("camera_oscura.ui", run_name="__main__")
"""

# Tiene il mutex come una prima istanza: dice READY e aspetta una riga (o di essere chiuso).
HOLD = """
import sys
from camera_oscura.ui import single_instance
import os
print(("READY" if single_instance.acquire() else "BLOCKED"), os.getpid(), flush=True)
sys.stdin.readline()
"""


def _env(name: str, appdata: Path) -> dict:
    return dict(os.environ, **{ENV: name}, APPDATA=str(appdata), QT_QPA_PLATFORM="offscreen",
                PYTHONIOENCODING="utf-8")


def _start(code: str, name: str, appdata: Path, *args) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", code, *map(str, args)], env=_env(name, appdata),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace")


def _holder(name: str, appdata: Path) -> subprocess.Popen:
    holder = _start(HOLD, name, appdata)
    state, pid = holder.stdout.readline().split()
    assert state == "READY"
    holder.pid_inside = int(pid)  # il Python vero: python.exe del .venv è un lanciatore che lo avvia come figlio
    return holder


@pytest.fixture
def name():
    return f"Local\\CameraOscura-test-{uuid.uuid4().hex}"


@pytest.fixture(autouse=True)
def _released():
    yield
    single_instance.release()


def _real_data_files() -> list[Path]:
    """Preferenze e catalogo VERI di questo utente (il secondo processo non deve toccarli)."""
    path = subprocess.run(
        [sys.executable, "-c", "from camera_oscura.ui.prefs import preferences; print(preferences().fileName())"],
        capture_output=True, text=True, check=True).stdout.strip()
    folder = Path(path).parent
    return [Path(path), folder / "catalog.sqlite", folder / "catalog.sqlite-journal", folder / "catalog.sqlite-wal"]


def _snapshot(files: list[Path]) -> dict:
    return {str(f): (f.stat().st_mtime_ns, f.stat().st_size) if f.exists() else None for f in files}


def test_two_processes_started_together_only_one_opens(tmp_path, name):
    """ERRORE VOLUTO 1: due avvii nello stesso momento. Uno solo arriva all'interfaccia; l'altro
    esce con il messaggio, senza importare il catalogo né creare la QApplication, e preferenze e
    catalogo veri restano come prima."""
    marks = tmp_path / "marks"
    marks.mkdir()
    files = _real_data_files()
    before = _snapshot(files)
    first = _start(LAUNCH, name, tmp_path, marks, 4)
    second = _start(LAUNCH, name, tmp_path, marks, 4)
    results = [p.communicate(timeout=120) for p in (first, second)]
    assert [p.returncode for p in (first, second)] == [0, 0], results
    assert len(list(marks.iterdir())) == 1, results  # una sola interfaccia
    blocked = [r for r in results if "already open" in r[1] or "già aperta" in r[1]]
    assert len(blocked) == 1, results
    assert "CATALOG=False QAPP=False" in blocked[0][0], results
    assert _snapshot(files) == before
    assert not list(Path(files[0]).parent.glob("*.lock"))


def test_second_launch_while_first_is_open(tmp_path, name):
    """La seconda istanza parte quando la prima è già aperta: messaggio, nessuna interfaccia."""
    marks = tmp_path / "marks"
    marks.mkdir()
    holder = _holder(name, tmp_path)
    try:
        second = _start(LAUNCH, name, tmp_path, marks, 0)
        out, err = second.communicate(timeout=120)
    finally:
        holder.communicate("\n", timeout=30)
    assert second.returncode == 0
    assert not list(marks.iterdir()), (out, err)
    assert "already open" in err or "già aperta" in err
    assert not (tmp_path / "CameraOscura" / "error.log").exists()  # nemmeno il registro


def test_killed_first_instance_leaves_no_lock(tmp_path, name, monkeypatch):
    """ERRORE VOLUTO 2: la prima istanza chiusa a forza (come dal Task Manager) non lascia
    nessun "già aperta": Windows toglie il mutex con l'ultimo processo che lo tiene."""
    holder = _holder(name, tmp_path)
    os.kill(holder.pid_inside, signal.SIGTERM)  # su Windows = TerminateProcess, come il Task Manager
    holder.wait(timeout=30)
    monkeypatch.setenv(ENV, name)
    assert single_instance.acquire()


def test_normal_close_then_new_start(tmp_path, name, monkeypatch):
    """ERRORE VOLUTO 3: avvio, chiusura normale, nuovo avvio: nessun messaggio."""
    holder = _holder(name, tmp_path)
    holder.communicate("\n", timeout=30)
    assert holder.returncode == 0
    monkeypatch.setenv(ENV, name)
    assert single_instance.acquire()
    single_instance.release()
    assert single_instance.acquire()  # dentro lo stesso processo, dopo il rilascio


def test_other_users_and_other_names_do_not_block(tmp_path, name, monkeypatch):
    """ERRORE VOLUTO 4: il nome è per utente (stesso utente = stesso nome, anche in maiuscolo);
    un'istanza con un altro nome non blocca."""
    luca, anna = single_instance.mutex_name("PC\\luca"), single_instance.mutex_name("PC\\anna")
    assert luca != anna
    assert luca == single_instance.mutex_name("pc\\LUCA")
    assert luca.startswith("Global\\CameraOscura-") and "luca" not in luca.lower()
    assert single_instance.mutex_name() == single_instance.mutex_name()  # utente di questo processo
    holder = _holder(name, tmp_path)
    try:
        monkeypatch.setenv(ENV, name + "-altro-utente")
        assert single_instance.acquire()
    finally:
        holder.communicate("\n", timeout=30)


def test_access_denied_means_already_open(monkeypatch):
    """ERRORE VOLUTO: la prima copia avviata come amministratore crea il mutex con più diritti;
    la seconda, con diritti normali, riceve "accesso negato" e non "esiste già". È comunque
    un'istanza aperta: niente seconda interfaccia sullo stesso catalogo."""
    monkeypatch.setenv(ENV, "Local\\CameraOscura-test-" + uuid.uuid4().hex)
    monkeypatch.setattr(single_instance, "_create", lambda name: (None, single_instance.ERROR_ACCESS_DENIED))
    assert not single_instance.acquire()


def test_check_failure_starts_anyway_and_logs(tmp_path, monkeypatch):
    """ERRORE VOLUTO 6: il mutex non si crea (spazio dei nomi inesistente): l'app parte lo stesso
    e lascia una riga in error.log."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv(ENV, "SpazioInesistente\\CameraOscura")
    assert single_instance.acquire()
    log = (tmp_path / "CameraOscura" / "error.log").read_text(encoding="utf-8")
    assert "single_instance_failed" in log


def test_check_crash_starts_anyway_and_logs(tmp_path, monkeypatch):
    """ERRORE VOLUTO 6 bis: un errore imprevisto dentro il controllo non ferma l'avvio."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv(ENV, "Local\\CameraOscura-test-" + uuid.uuid4().hex)

    def broken(*args):
        raise OSError("finto")
    monkeypatch.setattr(single_instance, "_create", broken)
    assert single_instance.acquire()
    assert "single_instance_failed" in (tmp_path / "CameraOscura" / "error.log").read_text(encoding="utf-8")


def test_off_switch_for_tests_and_tools(monkeypatch):
    """Con CAMERA_OSCURA_INSTANCE=off nessun controllo (strumenti che lanciano l'app vera)."""
    monkeypatch.setenv(ENV, "off")
    assert single_instance.acquire() and single_instance.acquire()


def test_restart_releases_the_lock_first(tmp_path, name, monkeypatch):
    """ERRORE VOLUTO: "Riavvia ora" (cambio di lingua) lancia la nuova copia mentre questa sta
    ancora chiudendo: senza rilasciare prima il mutex la nuova direbbe "già aperta"."""
    from camera_oscura.ui import language
    monkeypatch.setenv(ENV, name)
    assert single_instance.acquire()
    monkeypatch.setattr(language.QProcess, "startDetached", lambda *a: (True, 0))
    assert language.start_again()
    holder = _holder(name, tmp_path)  # la "nuova copia" riesce a partire
    holder.communicate("\n", timeout=30)


def test_message_in_the_app_language():
    """Il messaggio arriva dai file di traduzione (nessuna QApplication serve)."""
    assert single_instance.message("en") == "Camera Oscura is already open in another window."
    assert single_instance.message("it") == "Camera Oscura è già aperta in un'altra finestra."
    assert single_instance.message("fr") == single_instance.message("en")  # lingua senza file


def test_installer_mutex_name_matches_installer():
    """L'installer cerca lo stesso nome (AppMutex in packaging/installer.iss)."""
    iss = (Path(__file__).resolve().parents[1] / "packaging" / "installer.iss").read_text(encoding="utf-8")
    name = single_instance.INSTALLER_MUTEX
    assert f"AppMutex={name},Global\\{name}" in iss


def test_guard_is_fast(monkeypatch):
    """Il controllo costa molto meno di un millisecondo (l'avvio non peggiora)."""
    monkeypatch.setenv(ENV, "Local\\CameraOscura-test-" + uuid.uuid4().hex)
    start = time.perf_counter()
    assert single_instance.acquire()
    assert time.perf_counter() - start < 0.05
