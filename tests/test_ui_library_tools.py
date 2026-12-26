"""Scansioni spostate, Ruota e Rifletti dalla Libreria, Mostra nella cartella, pulsante che
nasconde gli scartati. Scansioni finte (solo nomi)."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6.QtCore import QEvent, QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from camera_oscura.catalog.catalog import PICK, REJECT, SIZES
from camera_oscura.catalog.relink import Search
from camera_oscura.catalog.thumbnails import FrameInfo, RollInfo
from camera_oscura.core.geometry import GeometrySettings, ManualCrop
from camera_oscura.core.roll_batch import ImportSession, import_roll_data
from camera_oscura.ui import reveal as reveal_module
from camera_oscura.ui.app import create_app
from camera_oscura.ui.dialogs import find_scans
from camera_oscura.ui.library import page as library_page
from camera_oscura.ui.library.contact_sheet import ROLE_NAME
from camera_oscura.ui.library.page import FILTER_ALL, FILTER_PICKED, FILTER_REJECTED
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow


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


@pytest.fixture(autouse=True)
def errors(monkeypatch):
    """Le eccezioni dentro gli slot Qt passano da sys.excepthook: nessuna deve scappare."""
    import sys

    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *exc: seen.append(exc[1]))
    yield seen
    assert not seen


def _roll(window, tmp_path, names="ABCDE") -> tuple[int, Path]:
    root = tmp_path / "rullino"
    (root / "s1").mkdir(parents=True)
    for name in (*names, "FLAT"):
        (root / "s1" / f"{name}.CR3").write_bytes(name.encode() * 50)
    data = import_roll_data(root, [ImportSession(root / "s1", root / "s1" / "FLAT.CR3")], "kodak-gold-200")
    roll_id = window.catalog.add_roll(data, root, "Venice")
    for name in names:
        path = window.catalog.thumbnails.image_path(roll_id, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        picture = Image.new("RGB", (60, 40), "blue")
        picture.paste("red", (0, 0, 20, 40))  # rosso a sinistra
        picture.save(path, quality=95)
    window.library.reload_rolls(roll_id)
    return roll_id, root


def _select(lib, rows) -> None:
    lib.sheet.clearSelection()
    lib.sheet.setCurrentRow(rows[0])
    for row in range(lib.sheet.count()):
        lib.sheet.item(row).setSelected(row in rows)


def _choose(monkeypatch, *folders) -> list:
    """La finestra di sistema che sceglie la cartella: risponde nell'ordine dato."""
    answers = [str(f) if f else "" for f in folders]
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_k: answers.pop(0))
    return answers


def _answer(monkeypatch, *outcomes, doubtful: bool = False) -> list:
    """La finestra "Trovate in parte": preme i pulsanti nell'ordine dato; ricorda i testi."""
    todo, seen = list(outcomes), []

    def fake(dialog):
        dialog.accept_doubtful.setChecked(doubtful)
        seen.append(" ".join(label.text() for label in dialog.findChildren(library_page.QLabel)))
        button = {"cancel": dialog.cancel_button, "another": dialog.another_button, "link": dialog.link_button}
        button[todo.pop(0)].click()

    monkeypatch.setattr(find_scans.FindScansDialog, "exec", fake)
    return seen


def _shown(lib) -> str:
    items = [lib.sheet.item(r) for r in range(lib.sheet.count())]
    return "".join(i.data(ROLE_NAME) for i in items if not i.isHidden())


# ---------------------------------------------------------------- scansioni spostate

def test_moved_folder_linked_from_the_notice(window, tmp_path, monkeypatch):
    roll_id, root = _roll(window, tmp_path)
    lib = window.library
    assert lib.missing_box.isHidden()
    window.catalog.set_pick(roll_id, "B", PICK)
    shutil.move(root, tmp_path / "altrove" / "Venezia")
    lib.show_roll(roll_id)
    assert not lib.missing_box.isHidden() and lib.missing_box.text.text().startswith("5 scans out of 5")
    _choose(monkeypatch, tmp_path / "altrove")
    lib.missing_box.ok.click()  # trovate tutte e riconosciute: nessuna altra domanda
    assert lib.missing_box.isHidden() and all(f.exists for f in lib.frames.values())
    assert lib.frames["B"].pick == PICK and lib.job_plate.label.text() == "6 files linked."


def test_partial_wrong_folder_and_cancel(window, tmp_path, monkeypatch):
    roll_id, root = _roll(window, tmp_path)
    lib = window.library
    place = tmp_path / "nuova"
    shutil.move(root, place)
    (place / "s1" / "C.CR3").unlink()
    (tmp_path / "sbagliata").mkdir()
    lib.show_roll(roll_id)
    before = window.catalog._roll_row(roll_id)

    _choose(monkeypatch, None)  # Annulla nella scelta della cartella
    assert not lib.find_scans() and window.catalog._roll_row(roll_id) == before
    _choose(monkeypatch, place)
    seen = _answer(monkeypatch, "cancel")
    assert not lib.find_scans() and window.catalog._roll_row(roll_id) == before
    assert "Found 5 files out of 6" in seen[0] and "C.CR3" in seen[0]

    left = _choose(monkeypatch, tmp_path / "sbagliata", place)
    seen = _answer(monkeypatch, "another", "link")  # cartella sbagliata, poi quella giusta
    assert lib.find_scans() and not left and "Found 0 files out of 6" in seen[0]
    assert [n for n, f in lib.frames.items() if not f.exists] == ["C"]
    assert not lib.missing_box.isHidden() and lib.missing_box.text.text().startswith("1 scan")


def test_nothing_found_offers_no_link(app, window, tmp_path):
    roll_id, root = _roll(window, tmp_path)
    shutil.rmtree(root)
    result = library_page.search(tmp_path, window.catalog.roll_files(roll_id))
    dialog = find_scans.FindScansDialog(window, tmp_path, result)
    assert dialog.link_button.isHidden() and not dialog.choice()
    dialog.deleteLater()


def test_same_name_other_photo_needs_a_yes(window, tmp_path, monkeypatch):
    roll_id, root = _roll(window, tmp_path)
    lib = window.library
    place = tmp_path / "nuova"
    shutil.move(root, place)
    (place / "s1" / "D.CR3").write_bytes(b"un'altra foto")
    lib.show_roll(roll_id)
    _choose(monkeypatch, place)
    _answer(monkeypatch, "link")
    assert lib.find_scans() and not lib.frames["D"].exists and lib.frames["A"].exists
    _choose(monkeypatch, place)
    _answer(monkeypatch, "link", doubtful=True)
    assert lib.find_scans() and lib.frames["D"].exists and lib.missing_box.isHidden()


def test_old_roll_asks_before_linking(window, tmp_path, monkeypatch):
    roll_id, root = _roll(window, tmp_path)
    spec = json.loads(window.catalog._roll_row(roll_id)[1])
    del spec[SIZES]
    window.catalog._db.execute("UPDATE rolls SET spec = ? WHERE id = ?", (json.dumps(spec), roll_id))
    shutil.move(root, tmp_path / "nuova")
    window.library.show_roll(roll_id)
    _choose(monkeypatch, tmp_path / "nuova")
    seen = _answer(monkeypatch, "cancel")
    assert not window.library.find_scans() and "earlier version" in seen[0]


# ---------------------------------------------------------------- Ruota e Rifletti

def _geometry(window, roll_id, name) -> GeometrySettings:
    return window.catalog.frame_settings(roll_id, name).geometry


def _red_side(window, roll_id, name) -> str:
    with Image.open(window.catalog.thumbnails.image_path(roll_id, name)) as image:
        w, h = image.size
        points = {"left": (3, h // 2), "right": (w - 4, h // 2), "top": (w // 2, 3), "bottom": (w // 2, h - 4)}
        red = [side for side, p in points.items() if image.getpixel(p)[0] > 150]
    return red[0] if len(red) == 1 else str(red)


def test_turn_acts_on_the_whole_selection(window, tmp_path):
    roll_id, _root = _roll(window, tmp_path)
    lib = window.library
    crop = ManualCrop(0.4, 0.5, 0.5, 0.5)
    settings = window.catalog.frame_settings(roll_id, "B")
    window.catalog.set_frame_settings(
        roll_id, "B", replace(settings, geometry=replace(settings.geometry, manual_crop=crop)))
    _select(lib, [0, 1])
    assert "Rotate and Flip act on all" in lib.d_selected.text()
    lib.turn_buttons["rotate_right"].click()
    assert [_geometry(window, roll_id, n).rotation for n in "ABC"] == [1, 1, 0]
    assert _geometry(window, roll_id, "B").manual_crop == crop  # il ritaglio a mano resta
    assert [_red_side(window, roll_id, n) for n in "ABC"] == ["top", "top", "left"]  # si vede subito
    assert window.catalog.thumbnails.stale(roll_id) == {"A", "B"}  # e si rifanno dalla scansione
    assert lib.selected_names() == ["A", "B"]

    lib.turn_buttons["flip"].click()
    assert [_geometry(window, roll_id, n).flip for n in "ABC"] == [True, True, False]
    window.actions["rotate_right"].trigger()  # Ctrl+] vale anche qui; riflessa, gira comunque a destra
    assert _red_side(window, roll_id, "A") == "right" and _geometry(window, roll_id, "A").rotation == 0
    window.actions["rotate_left"].trigger()
    window.actions["flip"].trigger()
    window.actions["rotate_left"].trigger()
    assert _geometry(window, roll_id, "A") == _geometry(window, roll_id, "C")  # tornata com'era
    assert _red_side(window, roll_id, "A") == "left"


def test_turn_skips_what_it_cannot_change(window, tmp_path):
    """Errori voluti: impostazioni illeggibili, scansione mancante, rullino in misura."""
    roll_id, root = _roll(window, tmp_path)
    lib, catalog = window.library, window.catalog
    catalog.set_frame_settings(roll_id, "B", catalog.frame_settings(roll_id, "B"))
    catalog._db.execute("UPDATE frames SET settings = '{rotto' WHERE roll_id = ? AND name = 'B'", (roll_id,))
    (root / "s1" / "C.CR3").unlink()
    lib.show_roll(roll_id)
    _select(lib, [0, 1, 2])
    lib.turn(1)
    assert _geometry(window, roll_id, "A").rotation == 1
    assert catalog.saved_settings(roll_id)["B"] == "{rotto"  # nulla si riscrive
    assert not lib.progress_label.isHidden() and lib.progress_label.text().startswith("2 frames not changed")
    lib.turn(-1)
    _select(lib, [2])  # solo la mancante: pulsanti spenti
    assert not any(b.isEnabled() for b in lib.turn_buttons.values())

    _select(lib, [0])
    before = catalog._roll_row(roll_id)
    window.develop.set_measuring(roll_id, "Measuring…")
    assert window.develop.turn_frames(roll_id, ["A"], 1) == 1 and catalog._roll_row(roll_id) == before


def test_broken_thumbnail_does_not_stop_the_turn(window, tmp_path):
    roll_id, _root = _roll(window, tmp_path)
    path = window.catalog.thumbnails.image_path(roll_id, "A")
    path.write_bytes(b"non e' un jpeg")
    window.catalog.thumbnails.image_path(roll_id, "B").unlink()
    _select(window.library, [0, 1])
    window.library.turn(flip=True)
    assert _geometry(window, roll_id, "A").flip and _geometry(window, roll_id, "B").flip
    assert path.read_bytes() == b"non e' un jpeg"


def test_turn_reaches_the_open_frame_and_undo(window, tmp_path):
    """Lo Sviluppo ha già aperto la foto: vede la rotazione, e Ctrl+Z la annulla."""
    roll_id, _root = _roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    window.show_module(LIBRARY)
    _select(window.library, [0, 1])
    window.library.turn(1)
    window.show_module(DEVELOP)
    develop = window.develop
    assert develop.edit.geometry.rotation == 1
    develop.undo()
    assert _geometry(window, roll_id, "A").rotation == 0 and _geometry(window, roll_id, "B").rotation == 1
    _select_strip = [develop.filmstrip.item(r) for r in range(3)]
    for item in _select_strip:
        item.setSelected(True)
    menu = {a.text(): a for a in develop.frame_menu().actions()}
    menu["Rotate Left"].trigger()  # stesso menu dalla striscia, su tutta la selezione
    assert [_geometry(window, roll_id, n).rotation for n in "ABC"] == [3, 0, 3]


# ---------------------------------------------------------------- Mostra nella cartella

def test_show_in_folder(window, tmp_path, monkeypatch):
    roll_id, root = _roll(window, tmp_path)
    lib, asked, told = window.library, [], []
    monkeypatch.setattr(library_page, "reveal", lambda path: asked.append(path) or path.exists())
    monkeypatch.setattr(QMessageBox, "information", lambda *args: told.append(args[2]))
    _select(lib, [1])
    {a.text(): a for a in lib.frame_menu().actions()}["Show in Folder"].trigger()
    {a.text(): a for a in lib.roll_menu().actions()}["Show in Folder"].trigger()
    assert asked == [root / "s1" / "B.CR3", root / "s1"] and not told
    (root / "s1" / "B.CR3").unlink()  # errore voluto: la scansione non c'è più
    assert not lib.show_current_in_folder() and "B.CR3" in told[0]


def test_reveal_command(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(reveal_module.subprocess, "Popen", calls.append)
    monkeypatch.setattr(reveal_module.sys, "platform", "win32")
    scan = tmp_path / "Città, 2026 & co" / "A.CR3"
    assert not reveal_module.reveal(scan) and not calls
    scan.parent.mkdir()
    scan.write_bytes(b"x")
    assert reveal_module.reveal(scan) and calls == [f'explorer /select,"{scan}"']


# ---------------------------------------------------------------- nascondi gli scartati

def test_hide_rejected_with_every_filter(window, tmp_path):
    roll_id, _root = _roll(window, tmp_path)
    lib = window.library
    for name, pick in zip("ABCDE", (PICK, REJECT, "", "", PICK)):
        window.catalog.set_pick(roll_id, name, pick)
    lib.show_roll(roll_id)
    assert _shown(lib) == "ABCDE" and lib._filter_texts[0][1] == "All 5"
    lib.hide_button.click()
    assert _shown(lib) == "ACDE" and lib._filter_texts[0][1] == "All 4" and lib._filter_texts[2][1] == "Rejected 1"
    assert lib.sum_frames.text() == "5"  # il riepilogo conta il rullino intero
    lib.filters.button(FILTER_REJECTED).click()
    assert _shown(lib) == "B"
    lib.filters.button(FILTER_PICKED).click()
    assert _shown(lib) == "AE"
    lib.filters.button(FILTER_ALL).click()
    _select(lib, [2])
    lib.set_pick(REJECT)  # sparisce e si passa alla foto dopo
    assert _shown(lib) == "ADE" and lib.current_name() == "D" and lib.selected_names() == ["D"]
    assert lib.prefs.value("library/hide_rejected") in (True, "true")
    lib.hide_button.click()
    assert _shown(lib) == "ABCDE"


def test_everything_rejected_and_hidden(window, tmp_path):
    roll_id, _root = _roll(window, tmp_path)
    lib = window.library
    lib.hide_button.click()
    _select(lib, range(5))
    lib.set_pick(REJECT)
    assert _shown(lib) == "" and lib.current_name() is None and lib._filter_texts[0][1] == "All 0"
    assert not lib.d_selected.isHidden() and "rejected and hidden" in lib.d_selected.text()
    lib.set_pick(PICK)  # nessuna selezione: niente cambia, nessun errore
    lib.turn(1)
    assert not lib.show_current_in_folder()
    assert all(f.pick == REJECT for f in window.catalog.frames(roll_id))
    lib.hide_button.click()
    assert _shown(lib) == "ABCDE"


@pytest.mark.parametrize("theme", ["camera_oscura", "tavolo_luminoso"])
def test_names_in_the_dialog_are_never_cut(app, window, tmp_path, theme):
    """ERRORE VOLUTO: tanti nomi su più righe. Ogni scritta ha tutta l'altezza che le serve: con la
    finestra più bassa il trattino basso dei nomi spariva."""
    names = [f"IMG_{n:04d}" for n in range(1, 20)]
    roll_id, root = _roll(window, tmp_path, names)
    window.set_theme(theme)
    window.show()
    files = window.catalog.roll_files(roll_id)
    result = Search({files[-1]: root}, {f: root for f in files[:2]}, tuple(files[2:-1]), False)
    dialog = find_scans.FindScansDialog(window, tmp_path, result)
    dialog.show()
    app.processEvents()
    labels = [x for x in dialog.findChildren(library_page.QLabel) if x.isVisible()]
    assert len(labels) >= 6 and all(x.height() >= x.heightForWidth(x.width()) for x in labels)
    assert "IMG_0003.CR3" in dialog.names.text() and "more" in dialog.names.text()
    dialog.close()
    dialog.deleteLater()


# ---------------------------------------------------------------- rimisura con scansioni mancanti

def _measured(window, roll_id, missing=()) -> None:
    """Un rullino già misurato; `missing`: i fotogrammi che la misura non ha trovato."""
    store = window.catalog.thumbnails
    frames = {f.name: {"error": "scan_missing" if f.name in missing else ""} for f in window.catalog.frames(roll_id)}
    store.write_roll(roll_id, RollInfo(len(frames), len(frames) - len(missing), ()))
    store.write_measures(roll_id, {"measures_version": 2, "frames": frames})
    for name in frames:
        store.write_frame(roll_id, name, FrameInfo(True, True, (), 0.0, 0.0,
                                                   "scan_missing" if name in missing else ""))


def _jobs(window, monkeypatch) -> list:
    """Le misure che partirebbero da sole."""
    started = []
    window.library.auto_resume = True
    monkeypatch.setattr(window.library, "start_job", lambda roll_id, **how: started.append((roll_id, how)))
    return started


def test_found_scans_without_measures_are_remeasured(window, tmp_path, monkeypatch):
    """Cartella spostata, rimisura con i file mancanti, poi ritrovati (uno manca ancora): la misura
    riparte da sola. Scelte e impostazioni non cambiano."""
    roll_id, root = _roll(window, tmp_path)
    lib = window.library
    _measured(window, roll_id, missing="ABCDE")
    window.catalog.set_pick(roll_id, "B", PICK)
    shutil.move(root, tmp_path / "nuova")
    (tmp_path / "nuova" / "s1" / "E.CR3").unlink()
    lib.show_roll(roll_id)
    started = _jobs(window, monkeypatch)
    lib.show_roll(roll_id)
    assert not started  # nessuna scansione è tornata: non si rimisura in ciclo
    _choose(monkeypatch, tmp_path / "nuova")
    _answer(monkeypatch, "link")
    assert lib.find_scans()
    assert started == [(roll_id, {"resuming": False, "remeasure": True})]
    assert lib.frames["B"].pick == PICK


def test_found_scans_with_measures_need_no_remeasure(window, tmp_path, monkeypatch):
    """Solo spostate: misure e miniature valgono ancora. Una miniatura che manca si rifà da sola."""
    roll_id, root = _roll(window, tmp_path)
    _measured(window, roll_id)
    window.catalog.thumbnails.image_path(roll_id, "C").unlink()
    shutil.move(root, tmp_path / "nuova")
    window.library.show_roll(roll_id)
    started = _jobs(window, monkeypatch)
    _choose(monkeypatch, tmp_path / "nuova")
    assert window.library.find_scans() and not started
    assert window.catalog.thumbnails.stale(roll_id) == {"C"}


def test_notice_appears_as_soon_as_the_scans_go(app, tmp_path, monkeypatch):
    """All'avvio, tornando all'app da Esplora file e tornando dallo Sviluppo: senza rimisurare."""
    prefs = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    window = MainWindow(prefs)
    window.library.auto_resume = False
    roll_id, root = _roll(window, tmp_path)
    lib, away = window.library, tmp_path / "via"
    window.show()
    shutil.move(root, away)
    monkeypatch.setattr(window, "isActiveWindow", lambda: True)
    QApplication.sendEvent(window, QEvent(QEvent.ActivationChange))
    assert not lib.missing_box.isHidden() and not lib.frames["A"].exists
    shutil.move(away, root)  # rimessa a posto: l'avviso se ne va da solo
    QApplication.sendEvent(window, QEvent(QEvent.ActivationChange))
    assert lib.missing_box.isHidden() and lib.frames["A"].exists
    window.open_in_develop(roll_id, "A")
    shutil.move(root, away)
    window.show_module(LIBRARY)
    assert not lib.missing_box.isHidden()
    window.close()

    monkeypatch.undo()
    again = MainWindow(prefs)
    again.show()
    assert again.library.roll_id == roll_id and not again.library.missing_box.isHidden()
    again.close()


def test_remeasure_without_any_scan_is_refused(window, tmp_path):
    """ERRORE VOLUTO: nessuna scansione al suo posto. Misure e miniature restano, byte per byte."""
    roll_id, root = _roll(window, tmp_path)
    lib = window.library
    _measured(window, roll_id)
    shutil.move(root, tmp_path / "via")
    folder = window.catalog.thumbnails.image_path(roll_id, "A").parent
    # il campo piatto c'è ancora: senza, il rullino non si leggerebbe nemmeno
    (root / "s1").mkdir(parents=True)
    shutil.copy(tmp_path / "via" / "s1" / "FLAT.CR3", root / "s1")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    assert not lib.remeasure_roll(roll_id) and lib.job is None
    assert "Find the folder" in lib.progress_label.text() and not lib.missing_box.isHidden()
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


@pytest.mark.parametrize("staging", [True, False])
def test_measuring_with_missing_scans_keeps_the_old_thumbnails(window, tmp_path, monkeypatch, staging):
    """ERRORE VOLUTO: mancano due scansioni su cinque (rimisura, e import ripreso)."""
    from camera_oscura.catalog import thumbnails as module

    roll_id, root = _roll(window, tmp_path)
    catalog, store = window.catalog, window.catalog.thumbnails
    for name in "BD":
        (root / "s1" / f"{name}.CR3").unlink()
    old = {n: store.image_path(roll_id, n).read_bytes() for n in "ABCDE"}
    spec = catalog.roll_spec(roll_id)

    class Measured:
        pass

    def fake_thumbnail(_measured, frame, _settings, target_store, target, read=None):
        info = FrameInfo(True, True, (), error="" if frame.path.is_file() else "scan_missing")
        if not info.error:
            path = target_store.image_path(target, frame.name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"nuova")
        target_store.write_frame(target, frame.name, info)
        return info

    measured = Measured()
    measured.roll = type("Roll", (), {"used": (), "warnings": ()})()
    measured.base_warnings, measured.flat_warnings, measured.session_bases = {}, {}, {}
    measured.frames = {f.name: type("M", (), {"error": ""})() for f in spec.frames}
    monkeypatch.setattr(module, "measure_roll", lambda *_a, **_k: measured)
    monkeypatch.setattr(module, "measures_to_dict", lambda _m: {})
    monkeypatch.setattr(module, "make_thumbnail", fake_thumbnail)
    settings = {f.name: catalog.frame_settings(roll_id, f.name) for f in spec.frames}
    module.build_thumbnails(spec, settings, store, roll_id, staging=staging)
    assert {n: store.image_path(roll_id, n).read_bytes() for n in "ABCDE"} == {
        **old, "A": b"nuova", "C": b"nuova", "E": b"nuova"}


def test_turn_during_the_background_work_never_leaves_a_wrong_thumbnail(window, tmp_path, monkeypatch):
    """ERRORE VOLUTO: il lavoro in background riscrive la miniatura tra due rotazioni e le
    impostazioni finali sono uguali alle sue. Non basta: la miniatura resta da rifare."""
    roll_id, _root = _roll(window, tmp_path)
    develop, store, lib = window.develop, window.catalog.thumbnails, window.library
    _select(lib, [0])
    lib.turn(1)
    used = window.catalog.frame_settings(roll_id, "A")  # quelle del lavoro che parte ora
    made = store.image_path(roll_id, "A").read_bytes()
    monkeypatch.setattr(type(develop.job), "running", property(lambda _self: True))
    lib.turn(-1)
    store.image_path(roll_id, "A").write_bytes(made)  # il lavoro scrive la sua, girata a destra
    lib.turn(1)
    assert _red_side(window, roll_id, "A") == "right"  # sbagliata: dovrebbe essere in alto
    develop._thumbnails_made(roll_id, {"A": used})
    assert store.stale(roll_id) == {"A"}
    monkeypatch.undo()
    develop._thumbnails_made(roll_id, {"A": used})  # quella rifatta dopo: ora è a posto
    assert store.stale(roll_id) == set()


def test_old_result_does_not_confirm_a_newer_request(window, tmp_path):
    """Il risultato vale per le impostazioni con cui è stato fatto, non per le ultime chieste."""
    roll_id, _root = _roll(window, tmp_path)
    old = window.catalog.frame_settings(roll_id, "A")
    _select(window.library, [0])
    window.library.turn(1)
    window.develop._thumbnails_made(roll_id, {"A": old})
    assert window.catalog.thumbnails.stale(roll_id) == {"A"}


GOLD = Path(__file__).parent.parent / "test_data" / "roll" / "session_a"


@pytest.mark.slow
@pytest.mark.skipif(not (GOLD / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
def test_real_roll_moved_remeasured_and_found_again(app, window, tmp_path, monkeypatch):
    """Con scansioni vere: una scansione spostata, rimisura, poi
    ritrovata. La sua miniatura non sparisce mai, e alla fine le misure sono quelle di partenza."""
    import time

    def wait() -> bool:
        end = time.monotonic() + 120
        while (lib.job is not None or window.develop.job.running) and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.02)
        return lib.job is None

    lib, catalog, store = window.library, window.catalog, window.catalog.thumbnails
    lib.auto_resume = True
    folder, names = tmp_path / "scans", ("scan_03", "scan_04", "scan_05")
    folder.mkdir()
    for name in (*names, "scan_06"):
        shutil.copy2(GOLD / f"{name}.CR3", folder)
    data = import_roll_data(folder, [ImportSession(folder, folder / "scan_06.CR3")], "kodak-gold-200")
    roll_id = window.add_imported_roll(data, folder, "prova", confirm=False)
    assert wait()
    settings = catalog.frame_settings(roll_id, "scan_04")
    catalog.set_frame_settings(roll_id, "scan_04", replace(
        settings, geometry=replace(settings.geometry, manual_crop=ManualCrop(0.5, 0.5, 0.4, 0.4))))
    catalog.set_pick(roll_id, "scan_04", PICK)
    saved, measures = catalog.saved_settings(roll_id), store.measures(roll_id)
    before = store.image_path(roll_id, "scan_04").read_bytes()

    (tmp_path / "altrove").mkdir()
    shutil.move(folder / "scan_04.CR3", tmp_path / "altrove")
    lib.check_scans()
    assert not lib.missing_box.isHidden()
    assert lib.remeasure_roll(roll_id) and wait()
    assert store.image_path(roll_id, "scan_04").read_bytes() == before  # mai nera
    assert store.measures(roll_id) != measures  # i livelli ora sono di due foto sole

    _choose(monkeypatch, tmp_path / "altrove")
    assert lib.find_scans() and lib.job is not None  # riparte da sola
    assert wait() and lib.missing_box.isHidden()
    assert store.measures(roll_id) == measures
    assert store.frame_info(roll_id, "scan_04").error == ""
    assert store.image_path(roll_id, "scan_04").read_bytes() != before  # rifatta, con il ritaglio
    assert catalog.saved_settings(roll_id) == saved
    assert {f.name: f.pick for f in catalog.frames(roll_id)}["scan_04"] == PICK


def test_focus_back_while_closing_does_not_touch_the_catalog(window, tmp_path, monkeypatch):
    """ERRORE VOLUTO: alla chiusura Windows ridà il fuoco alla finestra, con il catalogo già chiuso:
    nessun errore (la fixture `errors` li raccoglie)."""
    _roll(window, tmp_path)
    window.show()
    window.close()
    monkeypatch.setattr(window, "isActiveWindow", lambda: True)
    QApplication.sendEvent(window, QEvent(QEvent.ActivationChange))
