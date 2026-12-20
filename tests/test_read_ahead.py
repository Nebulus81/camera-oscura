"""Lettura anticipata delle scansioni (roll_batch.ReadAhead). Mentre si lavora su una
scansione la successiva si legge in un thread: stessi risultati e stesso ordine della lettura in
fila, gli errori di lettura arrivano al fotogramma giusto, nessun thread resta acceso (anche
annullando a metà), e in memoria c'è al più una scansione in più. Letture finte: niente RAW veri."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from camera_oscura.core import roll_batch
from camera_oscura.core.raw_io import LinearImage
from camera_oscura.core.roll_batch import ReadAhead


class _Reads:
    """`load_linear` finto: registra inizio e fine di ogni lettura; i nomi con "rotto" falliscono."""

    def __init__(self, delay=0.05):
        self.delay, self.log, self.lock = delay, [], threading.Lock()
        self.running = self.peak = 0

    def __call__(self, path, half_size=False):
        with self.lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
            self.log.append(("inizio", Path(path).name, time.perf_counter()))
        try:
            time.sleep(self.delay)
            if "rotto" in Path(path).name:
                raise OSError(f"illeggibile: {path}")
            value = float(Path(path).stem.split("_")[-1])
            return LinearImage(np.full((8, 12, 3), value, np.float32), SimpleNamespace(xyz_to_camera=np.eye(3)))
        finally:
            with self.lock:
                self.running -= 1
                self.log.append(("fine", Path(path).name, time.perf_counter()))


@pytest.fixture
def reads(monkeypatch):
    fake = _Reads()
    monkeypatch.setattr(roll_batch, "load_linear", fake)
    return fake


def _no_reader_thread_left():
    assert not [t for t in threading.enumerate() if t.name.startswith("read-ahead")]


def test_same_images_in_order_and_overlapped(reads):
    paths = [Path(f"scan_{k}.CR3") for k in range(5)]
    with ReadAhead(paths, half_size=True) as scans:
        got = []
        for k in range(5):
            image = scans.result(k)
            time.sleep(0.05)  # il "calcolo" sull'attuale: la successiva si legge intanto
            got.append(float(image.pixels[0, 0, 0]))
    assert got == [0.0, 1.0, 2.0, 3.0, 4.0]
    starts = {name: t for kind, name, t in reads.log if kind == "inizio"}
    ends = {name: t for kind, name, t in reads.log if kind == "fine"}
    # la lettura della 2 parte prima che finisca il calcolo sulla 1 (cioè prima della sua richiesta)
    assert starts["scan_2.CR3"] < ends["scan_1.CR3"] + 0.05
    assert reads.peak == 1  # una lettura alla volta: al più una scansione in più in memoria
    _no_reader_thread_left()


def test_only_the_next_scan_is_read_ahead(reads):
    """Dopo il primo risultato è avviata solo la lettura della successiva, non quelle dopo: al più
    una scansione in più in memoria."""
    with ReadAhead([Path(f"scan_{k}.CR3") for k in range(5)], True) as scans:
        scans.result(0)
        time.sleep(0.3)  # tempo per 6 letture: se ne fossero in coda altre, partirebbero
        assert [name for kind, name, _ in reads.log if kind == "inizio"] == ["scan_0.CR3", "scan_1.CR3"]
    _no_reader_thread_left()


def test_read_error_reaches_the_right_frame_and_the_rest_goes_on(reads):
    paths = [Path("scan_0.CR3"), Path("scan_rotto_1.CR3"), Path("scan_2.CR3")]
    with ReadAhead(paths, half_size=True) as scans:
        assert scans.result(0).pixels[0, 0, 0] == 0
        with pytest.raises(OSError, match="illeggibile"):
            scans.result(1)
        assert scans.result(2).pixels[0, 0, 0] == 2
    _no_reader_thread_left()


def test_leaving_early_waits_for_the_running_read(reads):
    """Annullato a metà (un'eccezione nel calcolo): la lettura in corso finisce, nessun thread resta."""
    reads.delay = 0.2
    with pytest.raises(RuntimeError), ReadAhead([Path(f"scan_{k}.CR3") for k in range(4)], True) as scans:
        scans.result(0)
        raise RuntimeError("annullato")
    _no_reader_thread_left()
    started = [name for kind, name, _ in reads.log if kind == "inizio"]
    assert started == ["scan_0.CR3", "scan_1.CR3"]  # la 2 e la 3 mai lette


def test_empty_list_and_skipped_results(reads):
    with ReadAhead([], half_size=True):
        pass
    with ReadAhead([Path(f"scan_{k}.CR3") for k in range(3)], True) as scans:
        assert scans.result(2).pixels[0, 0, 0] == 2  # saltare un risultato non blocca nulla
    _no_reader_thread_left()


def test_measure_roll_cancelled_midway_leaves_no_thread(reads, monkeypatch, tmp_path):
    """measure_roll interrotto dal controllo dell'annullamento (come Importa): l'errore sale, nessun thread resta."""
    class Cancelled(Exception):
        pass
    frames = tuple(roll_batch.FrameSpec("s", tmp_path / f"scan_{k}.CR3") for k in range(4))
    spec = roll_batch.RollSpec("generic-c41", {"s": roll_batch.SessionSpec("s", tmp_path)}, frames)
    calls = []

    def progress(text):
        calls.append(text)
        if len(calls) == 2:
            raise Cancelled
    monkeypatch.setattr(roll_batch, "detect_frame", lambda *a, **k: roll_batch.FrameDetection(corners=None))
    with pytest.raises(Cancelled):
        roll_batch.measure_roll(spec, progress=progress)
    _no_reader_thread_left()
