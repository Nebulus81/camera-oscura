"""Interfaccia: finestra Importa, Libreria (provino, P/X, filtri) e lavoro in background.
Piattaforma offscreen, come test_ui_main_window.py."""

from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QPixmap

from camera_oscura.catalog.catalog import PICK, REJECT, UNFLAGGED
from camera_oscura.catalog.thumbnails import FrameInfo
from camera_oscura.core.roll_batch import import_roll_data, ImportSession
from camera_oscura.ui.app import create_app
from camera_oscura.ui.dialogs.import_roll import ImportDialog
from camera_oscura.ui.library.contact_sheet import ROLE_PICK, ROLE_WARN, wax_path, pick_circle
from camera_oscura.ui.library.page import FILTER_PICKED, FILTER_WARNINGS, warning_text
from camera_oscura.ui.main_window import CATALOG_FILE, LIBRARY, MainWindow

ROLL = Path(__file__).parent.parent / "test_data" / "roll" / "session_a"


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def window(app, tmp_path):
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    yield w
    w.close()
    w.deleteLater()


def _scans(root: Path) -> Path:
    """Un rullino finto: due sessioni in sottocartelle (i file servono solo come nomi)."""
    for folder, names in (("s1", ("A.CR3", "B.CR3", "FLAT.CR3", "BASE.CR3")), ("s2", ("C.CR3", "D.CR3"))):
        (root / folder).mkdir(parents=True)
        for name in names:
            (root / folder / name).write_bytes(b"x")
    return root


def test_catalog_next_to_preferences(window, tmp_path):
    """Il catalogo sta accanto alle preferenze."""
    assert window.catalog.path == tmp_path / CATALOG_FILE


def test_import_dialog_sessions_and_special_files(app, tmp_path):
    """Sottocartelle = sessioni; campo piatto e base scelti non diventano fotogrammi."""
    root = _scans(tmp_path / "Lecce")
    first_time = ImportDialog(None, root)  # nessun profilo usato prima: va scelto
    assert first_time.film_profile() is None and not first_time.import_button.isEnabled()
    first_time.deleteLater()
    dialog = ImportDialog(None, root, film_profile="kodak-gold-200")  # l'ultimo usato
    assert dialog.film_profile() == "kodak-gold-200"
    assert (dialog.width(), dialog.height()) == (1000, 700)  # una colonna, larga
    assert [b.folder.name for b in dialog.sessions] == ["s1", "s2"]
    assert dialog.roll_name == "Lecce"
    assert dialog.import_button.text() == "Import 6 scans"
    dialog.exposures.button(24).click()
    s1 = dialog.sessions[0]
    s1.flat_yes.setChecked(True)  # Sì senza file scelto: non si importa
    assert not dialog.import_button.isEnabled() and "Choose the file" in s1.error.text()
    s1.flat.set_file(root / "s1" / "FLAT.CR3")
    assert s1.flat.name.text() == "FLAT.CR3"
    s1.base_yes.setChecked(True)
    s1.base.set_file(root / "s1" / "BASE.CR3")
    assert dialog.import_button.text() == "Import 4 scans" and dialog.import_button.isEnabled()
    data = dialog.roll_data()
    assert [f["file"] for f in data["frames"]] == ["A.CR3", "B.CR3", "C.CR3", "D.CR3"]
    assert data["sessions"]["s1"] == {"folder": "s1", "flat": "FLAT.CR3", "base_file": "BASE.CR3"}
    assert all("rotation" not in f for f in data["frames"])  # parte da 0, si imposta in Sviluppo
    assert data["exposures"] == 24

    s1.base.set_file(root / "s1" / "FLAT.CR3")  # ERRORE VOLUTO: stesso file per le due cose
    assert not dialog.import_button.isEnabled() and "two different files" in s1.error.text()
    dialog.remove_session(dialog.sessions[1])
    assert len(dialog.sessions) == 1
    dialog.deleteLater()


def _add_roll(window, root: Path) -> int:
    data = import_roll_data(root, [ImportSession(root / "s1", root / "s1" / "FLAT.CR3"),
                                   ImportSession(root / "s2")], "kodak-gold-200")
    roll_id = window.catalog.add_roll(data, root, "Lecce")
    window.library.auto_resume = False  # scansioni finte: niente misura in background
    window.library.reload_rolls(roll_id)
    return roll_id


def test_library_contact_sheet_pick_reject(window, tmp_path):
    root = _scans(tmp_path / "Lecce")
    roll_id = _add_roll(window, root)
    lib = window.library
    assert window.pages.currentIndex() == LIBRARY
    assert lib.sheet.count() == 5  # A, B, BASE (non scelto come base), C, D
    assert lib.current_name() == "A"

    window.actions["pick"].trigger()
    assert window.catalog.frames(roll_id)[0].pick == PICK  # salvato subito
    assert lib.sheet.item(0).data(ROLE_PICK) == PICK
    window.actions["next"].trigger()
    assert lib.current_name() == "B"
    window.actions["reject"].trigger()
    window.actions["next"].trigger()
    window.actions["pick"].trigger()
    window.actions["unflag"].trigger()
    assert [f.pick for f in window.catalog.frames(roll_id)][:3] == [PICK, REJECT, UNFLAGGED]
    # P e X sono interruttori: lo stesso tasto due volte toglie il segno
    window.actions["reject"].trigger()
    window.actions["reject"].trigger()
    assert window.catalog.frames(roll_id)[2].pick == UNFLAGGED
    window.actions["pick"].trigger()
    window.actions["reject"].trigger()  # X su uno scelto: diventa scartato
    window.actions["reject"].trigger()
    assert window.catalog.frames(roll_id)[2].pick == UNFLAGGED
    assert lib.filters.button(FILTER_PICKED).text() == "Picked 1"
    # niente riga "Status", lo stato è nei segni e nel nome accessibile
    assert lib.detail_title.accessibleDescription() == "not flagged"

    lib.filters.button(FILTER_PICKED).click()
    visible = [lib.sheet.item(r) for r in range(lib.sheet.count()) if not lib.sheet.item(r).isHidden()]
    assert len(visible) == 1 and lib.current_name() == "A"
    window.actions["previous"].trigger()
    assert lib.current_name() == "A"  # resta tra i visibili

    # una scansione sparita: avviso, il resto funziona
    (root / "s2" / "D.CR3").unlink()
    lib.show_roll(roll_id)
    lib.filters.button(FILTER_WARNINGS).click()
    assert lib.current_name() == "D" and lib.sheet.currentItem().data(ROLE_WARN)
    assert "no longer where it was" in lib.d_warnings.text()


def test_acknowledge_warnings_hides_badge(window, tmp_path):
    """"I'm aware" + OK: il "!" sparisce e il filtro non conta più il fotogramma; un avviso
    nuovo ricompare."""
    root = _scans(tmp_path / "Lecce")
    roll_id = _add_roll(window, root)
    lib = window.library
    store = window.catalog.thumbnails
    store.write_frame(roll_id, "A", FrameInfo(True, True, ("frame_fixed_margin",)))
    lib.show_roll(roll_id)
    assert lib.sheet.item(0).data(ROLE_WARN) and lib.ack_row.isVisibleTo(lib)
    assert lib.filters.button(FILTER_WARNINGS).text() == "With warnings 1"
    lib.ack_button.click()  # senza la spunta non fa nulla
    assert lib.sheet.item(0).data(ROLE_WARN)
    lib.ack_check.setChecked(True)
    lib.ack_button.click()
    assert not lib.sheet.item(0).data(ROLE_WARN) and not lib.ack_row.isVisibleTo(lib)
    assert lib.filters.button(FILTER_WARNINGS).text() == "With warnings 0"
    # il riquadro si chiude in un "!" grigio: clic = riapri (nessun suggerimento, i testi solo per i lettori di schermo)
    assert not lib.d_warnings.isVisibleTo(lib) and lib.seen_badge.isVisibleTo(lib)
    assert "fixed margin" in lib.seen_badge.accessibleDescription() and lib.seen_badge.toolTip() == ""
    lib.seen_badge.click()
    assert lib.d_warnings.isVisibleTo(lib) and lib.d_warnings.objectName() == "seenNote"
    store.write_frame(roll_id, "A", FrameInfo(True, True, ("frame_fixed_margin", "frame_cut")))
    lib.refresh_frame("A")
    assert lib.sheet.item(0).data(ROLE_WARN)


def test_zoom_and_panels(window):
    lib = window.library
    # Dimensione = % della larghezza (100 = strisce da 6 che la riempiono)
    start = lib.size_slider.value()
    assert start == 100
    full = lib.sheet.sheet_delegate.width
    lib.zoom(1)
    assert lib.size_slider.value() == 100  # non oltre la larghezza
    lib.zoom(-2)
    assert lib.size_slider.value() == 80 and lib.sheet.zoom == 80
    assert lib.sheet.sheet_delegate.width < full
    assert lib.splitter.count() == 3 and not lib.splitter.isCollapsible(1)
    image = lib.detail_image
    assert image.hasHeightForWidth() and image.heightForWidth(600) == 400  # cresce con il pannello


def test_remove_roll_keeps_scans(window, tmp_path):
    root = _scans(tmp_path / "Lecce")
    before = sorted((p.name, p.read_bytes()) for p in root.rglob("*") if p.is_file())
    keep = _add_roll(window, root)
    gone = _add_roll(window, root)
    assert window.library.remove_current_roll(confirm=False)
    assert [r.id for r in window.catalog.rolls()] == [keep] and window.library.roll_id == keep
    assert sorted((p.name, p.read_bytes()) for p in root.rglob("*") if p.is_file()) == before
    assert gone not in [r.id for r in window.catalog.rolls()]


def test_reopen_keeps_rolls_and_picks(app, tmp_path):
    root = _scans(tmp_path / "Lecce")
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    first = MainWindow(settings)
    roll_id = _add_roll(first, root)
    first.library.set_pick(REJECT)
    first.close()
    second = MainWindow(settings)
    assert second.library.roll_id == roll_id and second.library.roll_list.count() == 1
    assert second.library.sheet.item(0).data(ROLE_PICK) == REJECT
    second.close()


def test_warning_texts_and_wax(app):
    assert warning_text("frame_not_found").startswith("No frame found")
    assert warning_text("codice_nuovo") == "An unexpected problem occurred."  # mai il codice
    from PySide6.QtCore import QRectF
    path = wax_path(pick_circle(QRectF(0, 0, 132, 88), "IMG_1"), 4)
    box = path.boundingRect()
    assert box.width() > 132 and box.height() > 88  # il cerchio gira attorno alla foto


@pytest.mark.parametrize("width", [66, 96, 132, 220, 400])
def test_chalk_marks_always_inside_the_cell(width):
    """Il cerchio del primo e dell'ultimo fotogramma della
    striscia veniva tagliato. Per ogni fotogramma (semi diversi) e ogni dimensione il cerchio e il
    colpo rosso stanno interi dentro la cella (SIDE ai lati, EDGE sopra e sotto)."""
    from PySide6.QtCore import QRectF
    from camera_oscura.ui.library.contact_sheet import EDGE, SIDE, DEFAULT_WIDTH, reject_stroke
    scale = width / DEFAULT_WIDTH
    frame = QRectF(SIDE, EDGE, width, round(width * 2 / 3))
    cell = frame.adjusted(-SIDE, -EDGE, SIDE, EDGE)
    for n in range(60):
        stroke = 3.6 * scale
        box = wax_path(pick_circle(frame, f"frame_{n}", stroke), stroke).boundingRect()
        assert cell.contains(box), (n, box, cell)
        assert box.height() > frame.height()  # sopra e sotto resta fuori dalla foto
    assert cell.contains(wax_path(reject_stroke(frame), 7 * scale).boundingRect())


def _wait(app, predicate, seconds: float) -> None:
    end = time.perf_counter() + seconds
    while not predicate() and time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.02)


@pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
def test_background_job_real_frame(app, window):
    """Un fotogramma vero: la finestra resta viva, a fine lavoro miniatura e informazioni."""
    data = import_roll_data(ROLL, [ImportSession(ROLL, ROLL / "scan_06.CR3")], "kodak-gold-200")
    data["frames"] = [f for f in data["frames"] if f["file"] == "scan_03.CR3"]
    roll_id = window.catalog.add_roll(data, ROLL, "prova")
    lib = window.library
    lib.reload_rolls(roll_id)
    lib.start_job(roll_id)
    assert lib.job is not None and lib.cancel_button.isVisibleTo(lib)
    _wait(app, lambda: lib.job is None, 120)
    assert lib.job is None and lib.job_plate.label.text() == "Roll ready."
    item = lib.sheet.item(0)
    assert isinstance(item.data(0x1), QPixmap) and not item.data(0x1).isNull()  # DecorationRole
    # niente riga "Frame"; il fotogramma trovato è nelle misure
    assert lib.infos[lib.current_name()].found and lib.sum_levels.text() == "1 / 1"
    assert lib.d_levels.text() == "used" and "SESSION 1" in lib.d_sub.text()
    assert not lib.cancel_button.isVisibleTo(lib)


@pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
def test_close_stops_job(app, tmp_path):
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    data = import_roll_data(ROLL, [ImportSession(ROLL)], "kodak-gold-200")
    roll_id = w.catalog.add_roll(data, ROLL, "prova")
    w.library.reload_rolls(roll_id)
    w.library.start_job(roll_id)
    job = w.library.job
    w.close()  # annulla e aspetta la fine del fotogramma in corso
    assert job.isFinished()


# --------------------------------------------------------------------------- errori voluti
# (il campo piatto = un fotogramma vero è in
# test_import_roll.py, lo stesso file per campo piatto e base qui sopra)

def test_wheel_never_changes_combo(app):
    """La rotellina su un menu a tendina non cambia mai la scelta (causa del campo piatto sbagliato)."""
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QComboBox, QSpinBox

    for widget in (QComboBox(), QSpinBox()):
        if isinstance(widget, QComboBox):
            widget.addItems(["a", "b", "c"])
        widget.show()
        before = widget.currentIndex() if isinstance(widget, QComboBox) else widget.value()
        event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, -120), Qt.NoButton,
                            Qt.NoModifier, Qt.NoScrollPhase, False)
        app.sendEvent(widget, event)
        after = widget.currentIndex() if isinstance(widget, QComboBox) else widget.value()
        assert after == before
        widget.deleteLater()


@pytest.mark.parametrize("files", [(), ("note.txt", "scan.jpg", "lista.json")])
def test_import_folder_without_raw(app, tmp_path, files):
    """ERRORE VOLUTO: cartella vuota o senza RAW: nessuna sessione, Importa spento, spiegazione."""
    folder = tmp_path / "vuota"
    (folder / "sotto").mkdir(parents=True)
    for name in files:
        (folder / name).write_bytes(b"x")
    dialog = ImportDialog(None, folder, film_profile="kodak-gold-200")
    assert dialog.sessions == [] and not dialog.import_button.isEnabled()
    assert dialog.found_label.text() == "0 RAW files found"
    assert "No RAW files" in dialog.no_sessions.text()
    dialog.deleteLater()


@pytest.mark.parametrize("files", [("s1/A.CR3", "s1/A.DNG", "s1/B.CR3"), ("s1/A.CR3", "s2/A.CR3")])
def test_import_same_scan_names(app, tmp_path, files):
    """ERRORE VOLUTO: due scansioni con lo stesso nome (CR3 e
    DNG dello stesso scatto, o due sessioni con nomi uguali): spiegazione e Importa spento,
    invece del rifiuto `duplicate_frame` dopo il clic."""
    folder = tmp_path / "rullino"
    for name in files:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"x")
    dialog = ImportDialog(None, folder, film_profile="kodak-gold-200")
    assert not dialog.import_button.isEnabled()
    assert "same name (A)" in dialog.count_hint.text() and dialog.count_hint.objectName() == "warnNote"
    if len(dialog.sessions) > 1:  # due sessioni: se ne toglie una
        dialog.remove_session(dialog.sessions[-1])
    else:  # CR3 + DNG: si tiene un file solo e si rilegge la cartella
        (folder / "s1" / "A.DNG").unlink()
        dialog.set_folder(folder)
    assert dialog.import_button.isEnabled() and dialog.count_hint.objectName() == "hint"
    dialog.deleteLater()


def test_same_roll_twice_and_duplicate_name(window, tmp_path):
    """ERRORE VOLUTO: stesso rullino due volte (la finestra chiede conferma) e nome già usato."""
    root = _scans(tmp_path / "Lecce")
    window.library.auto_resume = False
    data = import_roll_data(root, [ImportSession(root / "s1")], "kodak-gold-200")
    first = window.add_imported_roll(data, root, "Lecce", confirm=False)
    window.library.cancel_job(wait=True)
    assert window.catalog.rolls_with_scans([root / "s1" / "A.CR3"]) == ["Lecce"]
    assert window.catalog.rolls_with_scans([root / "s2" / "C.CR3"]) == []
    second = window.add_imported_roll(data, root, "Lecce", confirm=False)  # con conferma = Sì
    window.library.cancel_job(wait=True)
    names = {r.id: r.name for r in window.catalog.rolls()}
    assert (names[first], names[second]) == ("Lecce", "Lecce (2)")
    assert window.catalog.unique_name("Lecce") == "Lecce (3)"


def test_scan_moved_after_import(app, window, tmp_path):
    """ERRORE VOLUTO: una scansione spostata o rinominata dopo l'import:
    il rullino si misura lo stesso, quel fotogramma resta senza misure con il suo
    avviso, gli altri vanno avanti (qui file finti: "illeggibili"), P/X funzionano."""
    root = _scans(tmp_path / "Lecce")
    data = import_roll_data(root, [ImportSession(root / "s1"), ImportSession(root / "s2")], "kodak-gold-200")
    roll_id = window.catalog.add_roll(data, root, "Lecce")
    (root / "s1" / "B.CR3").rename(root / "s1" / "B_rinominato.CR3")
    lib = window.library
    lib.reload_rolls(roll_id)  # ripresa automatica: il rullino non è ancora misurato
    assert lib.job is not None
    _wait(app, lambda: lib.job is None, 30)
    assert lib.job_plate.label.text() == "Roll ready."
    store = window.catalog.thumbnails
    assert store.frame_info(roll_id, "B").error == "scan_missing"
    assert store.frame_info(roll_id, "A").error == "scan_unreadable"
    lib.sheet.setCurrentRow(1)
    assert lib.sheet.item(1).data(ROLE_WARN) and "no longer where it was" in lib.d_warnings.text()
    lib.show_roll(roll_id)  # rullino completo: nessuna nuova misura
    assert lib.job is None
    lib.sheet.setCurrentRow(1)
    window.actions["pick"].trigger()  # P/X funzionano lo stesso
    assert window.catalog.frames(roll_id)[1].pick == PICK


def test_embedded_preview_and_gear_icon(app):
    """La miniatura del file scelto viene dall'anteprima incorporata nel RAW; l'ingranaggio si disegna."""
    from camera_oscura.core.raw_io import embedded_preview
    from camera_oscura.ui.themes.theme import svg_icon

    assert embedded_preview(Path(__file__)) is None  # non è un RAW: nessuna anteprima, nessun errore
    if (ROLL / "scan_06.CR3").exists():
        data = embedded_preview(ROLL / "scan_06.CR3")
        assert data[:2] == b"\xff\xd8"  # JPEG
    image = svg_icon("settings", "#ffffff", 32).pixmap(32, 32).toImage()
    assert any(image.pixelColor(x, 16).alpha() for x in range(32))


def _real_roll(window, frames=("scan_03.CR3", "scan_04.CR3")) -> int:
    data = import_roll_data(ROLL, [ImportSession(ROLL, ROLL / "scan_06.CR3")], "kodak-gold-200")
    data["frames"] = [f for f in data["frames"] if f["file"] in frames]
    return window.add_imported_roll(data, ROLL, "prova", confirm=False)


@pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
def test_abort_import_leaves_no_trace(app, window):
    """ERRORE VOLUTO: Annulla durante l'import (con Sì alla conferma): rullino e miniature via."""
    roll_id = _real_roll(window)
    assert window.library.job is not None
    thumbs = window.catalog.thumbnails.image_path(roll_id, "scan_03").parent
    assert window.library.abort_import(confirm=False)
    assert window.library.job is None and window.catalog.rolls() == []
    assert not thumbs.exists() and window.library.roll_id is None
    assert "removed" in window.library.progress_label.text()


@pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
@pytest.mark.slow
def test_app_closed_during_import_resumes(app, tmp_path):
    """ERRORE VOLUTO: finestra chiusa a metà import: il rullino resta e l'import riparte da
    solo alla riapertura, fino alla fine."""
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    first = MainWindow(settings)
    roll_id = _real_roll(first)
    first.close()
    second = MainWindow(settings)
    lib = second.library
    assert lib.roll_id == roll_id and lib.job is not None
    assert lib.job_plate.label.text().startswith("Resuming import")  # nel riquadro della misura
    _wait(app, lambda: lib.job is None, 180)
    assert lib.job_plate.label.text() == "Roll ready." and lib.sum_levels.text() == "2 / 2"
    assert all(second.catalog.thumbnails.frame_info(roll_id, n) for n in ("scan_03", "scan_04"))
    second.close()


def test_abort_resumed_import_keeps_roll_and_picks(app, window, tmp_path):
    """ERRORE VOLUTO: Annulla su un import RIPRESO ferma il
    lavoro ma il rullino resta, con le scelte P/X; niente ripresa subito dopo."""
    root = _scans(tmp_path / "Lecce")
    roll_id = _add_roll(window, root)
    window.catalog.set_pick(roll_id, "A", PICK)
    lib = window.library
    lib.start_job(roll_id, resuming=True)
    assert "picks stay" in lib.cancel_button.toolTip()
    assert lib.abort_import(confirm=False)
    assert lib.job is None and [r.id for r in window.catalog.rolls()] == [roll_id]
    assert window.catalog.frames(roll_id)[0].pick == PICK
    assert "paused" in lib.progress_label.text()
    lib.auto_resume = True
    lib.show_roll(roll_id)  # stesso rullino ricaricato dal programma: nessuna ripresa in ciclo
    assert lib.job is None


# --------------------------------------------------------------------------- cambio di rullino
def _two_rolls(window, tmp_path):
    """Due rullini con fotogrammi diversi (A, B / C, D, E)."""
    one = _scans(tmp_path / "uno")
    two = tmp_path / "due" / "s1"
    two.mkdir(parents=True)
    for name in ("C.CR3", "D.CR3", "E.CR3"):
        (two / name).write_bytes(b"x")
    window.library.auto_resume = False
    first = window.catalog.add_roll(import_roll_data(one, [ImportSession(one / "s1")], "kodak-gold-200"), one, "uno")
    second = window.catalog.add_roll(import_roll_data(two.parent, [ImportSession(two)], "kodak-gold-200"),
                                     two.parent, "due")
    window.library.reload_rolls(first)
    return first, second


def _errors(monkeypatch):
    """Le eccezioni dentro gli slot Qt passano da sys.excepthook (nell'app: la finestra di errore)."""
    import sys

    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *exc: seen.append(exc[1]))
    return seen


def test_switching_rolls_never_looks_up_old_frame(window, tmp_path, monkeypatch):
    """KeyError cambiando rullino con un fotogramma selezionato."""
    errors = _errors(monkeypatch)
    lib = window.library
    first, second = _two_rolls(window, tmp_path)
    lib.sheet.setCurrentRow(1)  # fotogramma 2 del primo rullino
    lib.roll_list.setCurrentRow(1)  # passaggio al secondo...
    assert lib.roll_id == second and lib.current_name() == "C" and lib.detail_title.text() == "Frame 1"
    lib.roll_list.setCurrentRow(0)  # ...e ritorno
    assert lib.roll_id == first and lib.current_name() == "A"
    # con un filtro attivo che nasconde il fotogramma corrente
    lib.sheet.setCurrentRow(1)
    lib.set_pick(PICK)
    lib.filters.button(FILTER_PICKED).click()
    lib.roll_list.setCurrentRow(1)
    assert lib.current_name() is None  # nel secondo rullino nessuno è scelto: pannello vuoto
    assert lib.detail_title.text() == "No frame selected"
    for action in ("pick", "reject", "next", "previous"):  # P/X/frecce senza fotogramma: niente errori
        window.actions[action].trigger()
    lib.filters.button(0).click()
    # rimuovendo il rullino mostrato (selezione nel rullino tolto)
    lib.sheet.setCurrentRow(2)
    assert lib.remove_roll(second, confirm=False)
    assert lib.roll_id == first and lib.current_name() == "A"
    assert lib.remove_roll(first, confirm=False)
    assert lib.roll_id is None and lib.sheet.count() == 0 and lib.current_name() is None
    window.actions["pick"].trigger()
    assert errors == []


@pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
def test_switching_rolls_during_measure(app, window, tmp_path, monkeypatch):
    """Cambio di rullino mentre un altro è in misura: nessun errore, il lavoro finisce."""
    errors = _errors(monkeypatch)
    root = _scans(tmp_path / "finto")
    window.library.auto_resume = False
    fake = window.catalog.add_roll(import_roll_data(root, [ImportSession(root / "s1")], "kodak-gold-200"), root, "finto")
    real = _real_roll(window)
    lib = window.library
    assert lib.job is not None and lib.job.roll_id == real
    lib.sheet.setCurrentRow(1)
    lib.roll_list.setCurrentRow([r.id for r in window.catalog.rolls()].index(fake))
    lib.sheet.setCurrentRow(2)
    lib.roll_list.setCurrentRow([r.id for r in window.catalog.rolls()].index(real))
    _wait(app, lambda: lib.job is None, 180)
    assert lib.job_plate.label.text() == "Roll ready." and errors == []


def _multi_roll(window, tmp_path):
    root = tmp_path / "multi"
    (root / "s1").mkdir(parents=True)
    for name in "ABCDEF":
        (root / "s1" / f"{name}.CR3").write_bytes(b"x")
    window.library.auto_resume = False
    roll_id = window.catalog.add_roll(import_roll_data(root, [ImportSession(root / "s1")], "kodak-gold-200"),
                                      root, "multi")
    window.library.reload_rolls(roll_id)
    return roll_id


def _click(sheet, row, modifiers=Qt.NoModifier):
    from PySide6.QtTest import QTest

    rect = sheet.visualItemRect(sheet.item(row))
    QTest.mouseClick(sheet.viewport(), Qt.LeftButton, modifiers, rect.center())


def _picks(window, roll_id):
    return "".join({PICK: "P", REJECT: "X"}.get(f.pick, "-") for f in window.catalog.frames(roll_id))


def test_multi_selection_mouse_and_keys(window, tmp_path):
    from PySide6.QtTest import QTest

    roll_id = _multi_roll(window, tmp_path)
    lib, sheet = window.library, window.library.sheet
    window.resize(1440, 900)
    window.show()
    _click(sheet, 1)
    assert lib.selected_names() == ["B"] and not lib.d_selected.isVisibleTo(lib)
    _click(sheet, 3, Qt.ControlModifier)  # Ctrl+clic aggiunge
    assert lib.selected_names() == ["B", "D"]
    assert lib.d_selected.isVisibleTo(lib) and lib.d_selected.text().startswith("2 selected")
    # Maiusc+clic: dall'ultimo selezionato (D) a quello cliccato; comportamento standard di Qt:
    # l'intervallo si AGGIUNGE a quanto già scelto con Ctrl+clic (B resta)
    _click(sheet, 5, Qt.ShiftModifier)
    assert lib.selected_names() == ["B", "D", "E", "F"]
    _click(sheet, 4, Qt.ControlModifier)  # Ctrl+clic toglie
    assert lib.selected_names() == ["B", "D", "F"]
    _click(sheet, 2)
    _click(sheet, 4, Qt.ShiftModifier)  # dopo un clic semplice: solo l'intervallo
    assert lib.selected_names() == ["C", "D", "E"]
    _click(sheet, 0)  # clic semplice: solo quello
    assert lib.selected_names() == ["A"]
    sheet.setFocus()
    QTest.keyClick(sheet, Qt.Key_Right, Qt.ShiftModifier)  # Maiusc+frecce estendono
    QTest.keyClick(sheet, Qt.Key_Right, Qt.ShiftModifier)
    assert lib.selected_names() == ["A", "B", "C"]
    QTest.keyClick(sheet, Qt.Key_Escape)  # Esc: resta il corrente
    assert lib.selected_names() == [lib.current_name()] == ["C"]
    QTest.keyClick(sheet, Qt.Key_A, Qt.ControlModifier)
    assert lib.selected_names() == list("ABCDEF")
    window.close()


def test_multi_selection_pick_reject_rules(window, tmp_path):
    roll_id = _multi_roll(window, tmp_path)
    lib, sheet = window.library, window.library.sheet
    for row in (0, 1, 2):
        sheet.item(row).setSelected(True)
    window.actions["pick"].trigger()  # P su tre: tutti scelti
    assert _picks(window, roll_id) == "PPP---"
    window.actions["pick"].trigger()  # di nuovo P, tutti già scelti: segno tolto a tutti
    assert _picks(window, roll_id) == "------"
    sheet.clearSelection()
    sheet.item(1).setSelected(True)
    window.actions["reject"].trigger()
    for row in (0, 1, 2):
        sheet.item(row).setSelected(True)
    window.actions["reject"].trigger()  # selezione mista: X a tutti
    assert _picks(window, roll_id) == "XXX---"
    window.actions["unflag"].trigger()
    assert _picks(window, roll_id) == "------"
    lib.pick_button.click()  # i pulsanti del pannello agiscono su tutti
    assert _picks(window, roll_id) == "PPP---"


def test_multi_selection_edge_cases(window, tmp_path, monkeypatch):
    errors = _errors(monkeypatch)
    roll_id = _multi_roll(window, tmp_path)
    lib, sheet = window.library, window.library.sheet
    sheet.clearSelection()  # selezione vuota: P agisce sul corrente
    assert lib.selected_names() == ["A"]
    window.actions["pick"].trigger()
    assert _picks(window, roll_id) == "P-----"
    # filtro "Con avvisi": Ctrl+A e P solo sui visibili; i nascosti escono dalla selezione
    for name in ("C", "E"):
        window.catalog.thumbnails.write_frame(roll_id, name, FrameInfo(True, True, ("frame_cut",)))
    lib.show_roll(roll_id)
    sheet.select_visible()
    lib.filters.button(FILTER_WARNINGS).click()
    assert lib.selected_names() == ["C", "E"]
    sheet.select_visible()
    window.actions["reject"].trigger()
    assert _picks(window, roll_id) == "P-X-X-"
    # frecce ai bordi: restano al primo / ultimo visibile
    lib.sheet.setCurrentRow(2)
    window.actions["previous"].trigger()
    assert lib.current_name() == "C"
    window.actions["next"].trigger()
    window.actions["next"].trigger()
    assert lib.current_name() == "E"
    # un solo fotogramma visibile, poi nessuno
    lib.filters.button(FILTER_PICKED).click()
    sheet.select_visible()
    assert lib.selected_names() == ["A"]
    window.actions["pick"].trigger()  # tolto: con il filtro "Scelti" non c'è più nulla da selezionare
    lib.filters.button(FILTER_PICKED).click()
    assert lib.selected_names() == [] and lib.current_name() is None
    for action in ("pick", "reject", "unflag", "next", "previous"):
        window.actions[action].trigger()
    assert errors == []


def test_seen_badge_below_and_centered(window, tmp_path):
    """Il riquadro dei testi si apre SOTTO il "!" grigio; il "!" è un'icona disegnata (centrata)."""
    roll_id = _multi_roll(window, tmp_path)
    lib = window.library
    window.catalog.thumbnails.write_frame(roll_id, "A", FrameInfo(True, True, ("frame_cut",)))
    window.catalog.acknowledge(roll_id, "A", ["frame_cut"])
    lib.show_roll(roll_id)
    window.resize(1440, 900)
    window.show()
    assert lib.seen_badge.isVisible() and lib.seen_badge.text() == "" and not lib.seen_badge.icon().isNull()
    lib.seen_badge.click()
    app_ = lib.seen_badge  # posizioni nello stesso pannello
    assert lib.d_warnings.isVisible() and lib.d_warnings.y() > app_.y()
    window.close()
