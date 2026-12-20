"""Un lavoro dell'anteprima superato da una richiesta dell'utente (vicino in
preparazione, o fotogramma lasciato mentre si calcolava) si abbandona a punti fissi: prima e
dopo la lettura del RAW, cioè prima della conversione. Le bozze no (si mostrano anche superate).
La scansione già letta resta in memoria. Thread veri non servono: si chiama il lavoro del thread
direttamente, con una lettura finta che fa arrivare la richiesta dell'utente a metà."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication

from camera_oscura.catalog.previews import PreviewCache
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.render import Settings
from camera_oscura.ui.develop import preview_job
from camera_oscura.ui.develop.preview_job import PreviewRequest, _Worker


@pytest.fixture(scope="module", autouse=True)
def _qt():
    yield QCoreApplication.instance() or QCoreApplication([])


class _Measured:
    """Rullino misurato finto: la lettura del RAW chiama `during_read` (la richiesta dell'utente
    che arriva mentre si legge)."""

    def __init__(self, during_read=lambda: None):
        self.reads, self.during_read = [], during_read

    def scan_for(self, frame, half_size=True):
        self.reads.append((frame.name, half_size))
        self.during_read()
        return SimpleNamespace(name=frame.name)


def _setup(tmp_path, monkeypatch, *, prefetch=True, draft=False):
    raw = tmp_path / "A.CR3"
    raw.write_bytes(b"finto")
    made = []

    def fake_make_preview(scan, settings, long_side=preview_job.PREVIEW_SCAN_LONG_SIDE):
        made.append((scan.name, long_side))
        if not draft:
            raise AssertionError("conversione partita")
        return SimpleNamespace(pixels=None, baseline_exposure=0.0, highlights=None)
    monkeypatch.setattr(preview_job, "make_preview", fake_make_preview)
    request = PreviewRequest(number=1, roll_id=1, spec=None, frame=SimpleNamespace(name="A", path=raw),
                             settings=Settings(builtin_profiles()["generic-c41"]), measures=None, measures_key="m",
                             key="A|k", prefetch=prefetch, conversion_key="A|c", draft=draft)
    worker = _Worker(request, PreviewCache(tmp_path / "cache"), {}, preview_job.OrderedDict(), {})
    return worker, request, made


@pytest.mark.parametrize("prefetch", [True, False], ids=["neighbour", "left_frame"])
def test_request_arriving_during_raw_read_abandons_before_conversion(tmp_path, monkeypatch, prefetch):
    worker, request, made = _setup(tmp_path, monkeypatch, prefetch=prefetch)
    measured = _Measured(lambda: setattr(worker, "interrupted", True))
    with pytest.raises(preview_job._Superseded):
        worker._develop(request, measured)
    assert measured.reads == [("A", True)] and made == []  # letto, MAI convertito
    assert list(worker.scans) == [(str(request.frame.path), True)]  # la lettura resta in memoria
    assert not worker.conversions and not list((tmp_path / "cache").glob("*"))  # niente di mezzo salvato


def test_request_already_waiting_skips_even_the_raw_read(tmp_path, monkeypatch):
    worker, request, made = _setup(tmp_path, monkeypatch)
    worker.interrupted = True
    measured = _Measured()
    with pytest.raises(preview_job._Superseded):
        worker._develop(request, measured)
    assert measured.reads == [] and made == []


def test_abandoned_job_delivers_nothing(tmp_path, monkeypatch):
    """Dal giro intero del thread: nessun risultato (né errore) a schermo, nessuna miniatura."""
    worker, request, made = _setup(tmp_path, monkeypatch)
    measured = _Measured(lambda: setattr(worker, "interrupted", True))
    worker.measured[(1, "m")] = measured
    delivered = []
    worker.ready.connect(lambda w, result: delivered.append(result))
    worker.run()  # nel thread chiamante: stesso codice di start()
    assert delivered == [None] and worker.result is None and worker.thumbnails_done == ()


def test_draft_is_never_abandoned(tmp_path, monkeypatch):
    """Le bozze si mostrano anche superate (durante il trascinamento ce n'è sempre una più nuova)."""
    worker, request, made = _setup(tmp_path, monkeypatch, prefetch=False, draft=True)
    measured = _Measured(lambda: setattr(worker, "interrupted", True))
    try:
        worker._develop(request, measured)
    except preview_job._Superseded:  # pragma: no cover - è il difetto che il test cerca
        pytest.fail("bozza abbandonata")
    except Exception:
        pass  # il resto dello sviluppo con la conversione finta non interessa qui
    assert made == [("A", preview_job.DRAFT_SCAN_LONG_SIDE)]


def test_no_request_waiting_converts_as_usual(tmp_path, monkeypatch):
    worker, request, made = _setup(tmp_path, monkeypatch)
    with pytest.raises(AssertionError, match="conversione partita"):
        worker._develop(request, _Measured())
    assert made == [("A", preview_job.PREVIEW_SCAN_LONG_SIDE)]
