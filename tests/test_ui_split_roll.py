"""L'avviso "due pellicole" sopra il provino, "Ignore", la finestra che divide il rullino
e la rimisura delle due metà. Scansioni finte (solo nomi), tranne la prova vera in fondo."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from camera_oscura.catalog.catalog import PICK
from camera_oscura.catalog.thumbnails import FrameInfo, RollInfo
from camera_oscura.core.mixed_rolls import TwoFilms
from camera_oscura.core.roll_batch import ImportSession, import_roll_data
from camera_oscura.ui.app import create_app
from camera_oscura.ui.dialogs.split_roll import SplitRollDialog
from camera_oscura.ui.library import page as library_page
from camera_oscura.ui.main_window import MainWindow

ROLL = Path(__file__).parent.parent / "test_data" / "roll" / "session_a"
FILM_1, FILM_2 = [0.6, 0.7, 0.3], [0.9, 0.7, 0.2]


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def window(app, tmp_path):
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    w.library.auto_resume = False  # scansioni finte: niente misura in background
    yield w
    w.close()
    w.deleteLater()


def _measures(names, second):
    return {"measures_version": 2, "session_bases": {"s1": {"rgb": FILM_1}},
            "frames": {n: {"base": FILM_2 if n in second else FILM_1} for n in names}}


def _roll(window, tmp_path, second="BD", names="ABCDE", name="Venice") -> int:
    root = tmp_path / name
    (root / "s1").mkdir(parents=True)
    for n in names:
        (root / "s1" / f"{n}.CR3").write_bytes(n.encode() * 50)
    data = import_roll_data(root, [ImportSession(root / "s1")], "kodak-gold-200")
    roll_id = window.catalog.add_roll(data, root, name)
    store = window.catalog.thumbnails
    for n in names:
        store.write_frame(roll_id, n, FrameInfo(True, True, ()))
    store.write_roll(roll_id, RollInfo(len(names), len(names), ()))
    store.write_measures(roll_id, _measures(names, second))
    window.library.reload_rolls(roll_id)
    return roll_id


def _names(window, roll_id) -> str:
    return "".join(f.name for f in window.catalog.frames(roll_id))


def _answer(monkeypatch, result, act=lambda dialog: None):
    """La finestra vera, senza aprirla: `act` fa ciò che farebbe l'utente."""
    seen = []

    def exec_(dialog):
        act(dialog)
        seen.append((dialog, dialog.second))
        return result

    monkeypatch.setattr(SplitRollDialog, "exec", exec_)
    return seen


# --------------------------------------------------------------------------- l'avviso
def test_warning_only_on_the_mixed_roll(window, tmp_path):
    lib = window.library
    plain = _roll(window, tmp_path, second="", name="Rome")
    assert lib.films is None and lib.films_box.isHidden()
    _roll(window, tmp_path)
    assert not lib.films_box.isHidden() and "2 frames out of 5" in lib.films_box.text.text()
    assert lib.films_box.accessibleName() == lib.films_box.text.text()
    lib.select_roll(plain)  # cambiando rullino l'avviso non resta
    assert lib.films_box.isHidden()


def test_ignore_is_for_good(window, tmp_path):
    lib = window.library
    roll_id = _roll(window, tmp_path)
    lib.films_box.ok.click()
    assert lib.films_box.isHidden()
    window.catalog.thumbnails.write_measures(roll_id, _measures("ABCDE", "BD"))  # rimisurato
    lib.reload_rolls(roll_id)
    assert lib.films_box.isHidden() and not lib.split_current_roll(confirm=False)
    assert len(window.catalog.rolls()) == 1


def test_warning_does_not_widen_the_window(window, tmp_path):
    """Schermi stretti: la finestra minima non cresce con l'avviso."""
    _roll(window, tmp_path, second="", name="Rome")
    window.show()
    QApplication.processEvents()
    before = window.minimumSizeHint().width()
    _roll(window, tmp_path)
    QApplication.processEvents()
    assert window.library.films_box.isVisible() and window.minimumSizeHint().width() == before


def test_no_split_while_the_roll_is_measured(window, tmp_path):
    lib = window.library
    roll_id = _roll(window, tmp_path)

    class Job:
        pass

    lib.job = Job()
    lib.job.roll_id = roll_id
    try:
        lib._update_remeasure()
        assert not lib.split_button.isEnabled() and not lib.split_current_roll(confirm=False)
    finally:
        lib.job = None
    lib._update_remeasure()
    assert lib.split_button.isEnabled() and len(window.catalog.rolls()) == 1


# --------------------------------------------------------------------------- la finestra
def test_dialog_moves_frames_and_never_empties_a_roll(app):
    dialog = SplitRollDialog(None, ("Venice", "Venice (2)"), TwoFilms(("A", "C"), ("B", "D"), frozenset("C")), "ABCD",
                             lambda name: Path("missing.jpg"))
    first, second = dialog.lists
    assert first.item(1).text() == "C\n! to check" and dialog.counts[0].text() == "2 frames"
    assert [m.isEnabled() for m in dialog.moves] == [False, False]
    first.item(1).setSelected(True)
    assert dialog.moves[0].isEnabled()
    dialog.moves[0].click()
    assert dialog.second == ["B", "C", "D"]  # al suo posto, nell'ordine del rullino
    assert second.item(1).text() == "C"  # spostata a mano: controllata
    assert dialog.counts[0].text() == "1 frame" and dialog.moves[1].isEnabled()
    first.item(0).setSelected(True)
    dialog.moves[0].click()  # ERRORE VOLUTO: tutte le foto in un gruppo solo
    assert not dialog.split_button.isEnabled()
    dialog.moves[1].click()  # quelle appena spostate sono ancora scelte
    assert dialog.second == ["B", "C", "D"] and dialog.split_button.isEnabled()
    dialog.deleteLater()


def test_cancel_changes_nothing(window, tmp_path, monkeypatch):
    lib = window.library
    roll_id = _roll(window, tmp_path)
    before = window.catalog._roll_row(roll_id)
    seen = _answer(monkeypatch, QDialog.Rejected, lambda d: (d.lists[0].item(0).setSelected(True), d.moves[0].click()))
    lib.split_button.click()
    assert seen and window.catalog._roll_row(roll_id) == before and len(window.catalog.rolls()) == 1
    assert not lib.films_box.isHidden()


def test_split_uses_the_groups_corrected_by_the_user(window, tmp_path, monkeypatch):
    lib = window.library
    roll_id = _roll(window, tmp_path)
    window.catalog.set_pick(roll_id, "E", PICK)
    window.open_in_develop(roll_id, "E")  # aperto nello Sviluppo: deve passare a un vicino
    window.show_module(0)
    seen = _answer(monkeypatch, QDialog.Accepted, lambda d: (d.lists[0].item(2).setSelected(True), d.moves[0].click()))
    lib.split_button.click()
    assert seen[0][1] == ["B", "D", "E"]
    rolls = window.catalog.rolls()
    assert [r.name for r in rolls] == ["Venice", "Venice (2)"]
    assert (_names(window, roll_id), _names(window, rolls[1].id)) == ("AC", "BDE")
    assert window.catalog.frames(rolls[1].id)[2].pick == PICK
    assert lib.roll_id == roll_id and lib.films_box.isHidden() and list(lib.frames) == ["A", "C"]
    assert [lib.roll_list.item(r).data(Qt.UserRole) for r in range(2)] == [r.id for r in rolls]
    assert window.develop.name in ("A", "C") and window.develop.roll_combo.count() == 2


def test_enter_does_not_split(app):
    """ERRORE VOLUTO: Invio premuto per sbaglio: la divisione non si può annullare."""
    dialog = SplitRollDialog(None, ("Venice", "Venice (2)"), TwoFilms(("A",), ("B",), frozenset()), "AB",
                             lambda name: Path("missing.jpg"))
    done = []
    dialog.finished.connect(done.append)
    dialog.show()
    for widget in (dialog, *dialog.lists):
        QTest.keyClick(widget, Qt.Key_Return)
    assert not done
    QTest.keyClick(dialog, Qt.Key_Escape)
    assert done == [QDialog.Rejected]
    dialog.deleteLater()


# --------------------------------------------------------------------------- la rimisura delle due metà
class _FakeJob(library_page.ImportJob):
    """Al posto della misura: finisce quando lo dice il test."""

    started_rolls: list = []

    def start(self):
        self.started_rolls.append((self.roll_id, self.remeasure))

    def finish(self):
        store = self.store
        store.write_roll(self.roll_id, RollInfo(1, 1, ()))
        store.write_measures(self.roll_id, _measures([f.name for f in self.spec.frames], ""))
        self.succeeded.emit(None)


@pytest.fixture
def jobs(window, monkeypatch):
    _FakeJob.started_rolls = []
    monkeypatch.setattr(library_page, "ImportJob", _FakeJob)
    window.library.auto_resume = True
    return _FakeJob.started_rolls


def test_both_halves_are_remeasured_in_turn(window, tmp_path, jobs):
    lib = window.library
    roll_id = _roll(window, tmp_path)
    assert lib.split_current_roll(confirm=False)
    new_id = window.catalog.rolls()[1].id
    assert jobs == [(roll_id, True)]
    assert window.develop.roll_combo.count() == 2  # il menu "Roll", con lo Sviluppo mai aperto
    lib.job.finish()
    assert jobs == [(roll_id, True), (new_id, True)]
    lib.job.finish()
    assert lib.job is None and len(jobs) == 2 and lib.roll_id == roll_id


def test_stopping_does_not_loop_and_resumes_on_reopening(window, tmp_path, jobs):
    """ERRORE VOLUTO: Annulla durante la rimisura: niente ripartenza in ciclo; le due metà restano
    da rimisurare e ripartono riaprendole."""
    lib = window.library
    other = _roll(window, tmp_path, second="", name="Rome")
    roll_id = _roll(window, tmp_path)
    lib.split_current_roll(confirm=False)
    new_id = window.catalog.rolls()[2].id
    assert lib.abort_import(confirm=False)
    assert lib.job is None and jobs == [(roll_id, True)]
    lib.select_roll(other)  # completo: niente da fare
    assert lib.job is None
    lib.select_roll(roll_id)
    assert jobs[1:] == [(roll_id, True)]
    lib.job.finish()
    assert lib.job is None and len(jobs) == 2  # l'altra metà aspetta che la si apra
    lib.select_roll(new_id)
    assert jobs[2:] == [(new_id, True)]
    lib.job.finish()


def test_second_half_removed_meanwhile(window, tmp_path, jobs, monkeypatch):
    """ERRORE VOLUTO: il rullino nuovo tolto mentre si rimisura il primo."""
    lib = window.library
    roll_id = _roll(window, tmp_path)
    lib.split_current_roll(confirm=False)
    window.catalog.remove_roll(window.catalog.rolls()[1].id)
    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *exc: seen.append(exc[1]))  # errori negli slot di Qt
    lib.job.finish()
    assert not seen and lib.job is None and jobs == [(roll_id, True)]


def test_failed_split_is_told_and_changes_nothing(window, tmp_path, monkeypatch):
    """ERRORE VOLUTO: la copia di sicurezza del rullino non si scrive (disco pieno)."""
    from camera_oscura.catalog.errors import ERR_BACKUP_FAILED, CatalogError

    lib = window.library
    roll_id = _roll(window, tmp_path)
    told = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: told.append(args[2]))

    def fail(*_args):
        raise CatalogError(ERR_BACKUP_FAILED, "disk full")

    monkeypatch.setattr(window.catalog, "split_roll", fail)
    assert not lib.split_current_roll(confirm=False)
    assert "disk full" in told[0] and _names(window, roll_id) == "ABCDE" and not lib.films_box.isHidden()


# --------------------------------------------------------------------------- scansioni vere
@pytest.mark.slow
@pytest.mark.skipif(not ROLL.is_dir(), reason="servono le scansioni del rullino")
def test_real_split_and_remeasure(window, monkeypatch):
    """Dalla misura vera alla divisione: le basi si salvano, il rullino omogeneo non ha avvisi, le
    due metà si rimisurano con i propri livelli."""
    lib = window.library
    data = import_roll_data(ROLL, [ImportSession(ROLL, ROLL / "scan_06.CR3")], "kodak-gold-200")
    data["frames"] = [f for f in data["frames"] if f["file"] in
                      ("scan_03.CR3", "scan_04.CR3", "scan_05.CR3", "scan_33.CR3")]
    lib.auto_resume = True

    def wait():
        end = time.monotonic() + 180
        while lib.job is not None and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        assert lib.job is None

    roll_id = window.add_imported_roll(data, ROLL, "Real", confirm=False)
    wait()
    store = window.catalog.thumbnails
    assert lib.films is None and lib.films_box.isHidden()
    measures = store.measures(roll_id)
    for name in ("scan_05", "scan_33"):  # due pellicole simulate: la base di due foto spostata di 0,4 stop
        measures["frames"][name]["base"][0] *= 2 ** 0.4
    store.write_measures(roll_id, measures)
    lib.reload_rolls(roll_id)
    assert set(lib.films.second) in ({"scan_05", "scan_33"}, {"scan_03", "scan_04"})
    assert lib.split_current_roll(confirm=False)
    wait()
    for roll in window.catalog.rolls():
        assert store.roll_info(roll.id).frames == 2 and not store.needs_remeasure(roll.id)
        assert set(store.measures(roll.id)["frames"]) == {f.name for f in window.catalog.frames(roll.id)}
        assert all(store.image_path(roll.id, f.name).is_file() for f in window.catalog.frames(roll.id))
