"""Interfaccia: Sviluppo (anteprima, prima/dopo, sfondi, striscia, rotazione,
"Re-measure the roll"), con gli errori voluti. Piattaforma offscreen.

I test con fotogrammi veri COPIANO le scansioni in una cartella temporanea (si spostano e si
rinominano file: mai nella cartella delle scansioni di prova)."""

from __future__ import annotations

import os
import shutil
import sys
import time
from contextlib import contextmanager
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QToolTip

from camera_oscura.catalog.catalog import REJECT
from camera_oscura.ui.library.contact_sheet import ROLE_NAME, ROLE_PICK

from camera_oscura.catalog.catalog import PICK
from camera_oscura.catalog import thumbnails
from camera_oscura.catalog.thumbnails import MEASURES, FrameInfo
from camera_oscura.core.roll_batch import ImportSession, import_roll_data, measured_from_dict, measures_to_dict
from camera_oscura.ui.app import create_app
from camera_oscura.ui.develop.page import BACKGROUND_KEY
from camera_oscura.ui.develop.preview import BACKGROUNDS
from camera_oscura.ui.develop.preview_job import COMPARE_BEFORE, COMPARE_NEGATIVE, COMPARE_NONE
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow

ROLL = Path(__file__).parent.parent / "test_data" / "roll" / "session_a"
needs_roll = pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def window(app, tmp_path):
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    yield w
    w.close()
    w.deleteLater()


@pytest.fixture
def errors(monkeypatch):
    """Le eccezioni negli slot e nei paintEvent (che nell'app aprono la finestra d'errore):
    alla fine del test non ce ne deve essere nessuna."""
    caught = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, tb: caught.append(value))
    yield caught
    assert caught == [], caught


def _wait(app, predicate, seconds: float) -> bool:
    end = time.perf_counter() + seconds
    while not predicate() and time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.02)
    return predicate()


def _copy_scans(folder: Path, frames=("scan_03.CR3", "scan_04.CR3")) -> Path:
    folder.mkdir(parents=True)
    for name in ("scan_06.CR3", *frames):  # scan_06 = campo piatto della sessione
        shutil.copy2(ROLL / name, folder / name)
    return folder


# Misure dei rullini veri condivise tra i test: le stesse scansioni copiate danno
# sempre le stesse misure, quindi la misura (la parte lunga dell'import) si fa una volta per
# insieme di file; le miniature e tutto il resto dell'import si rifanno a ogni test. Le misure
# tornano dal loro formato salvato, come quando lo Sviluppo apre un rullino.
_SHARED_MEASURES: dict[tuple, dict] = {}


@contextmanager
def shared_measures():
    real = thumbnails.measure_roll

    def measure(spec, progress=print, manual_crops=None):
        key = (tuple((f.name, f.session, f.path.name, f.path.stat().st_size) for f in spec.frames),
               tuple((name, s.flat and s.flat.name, s.base_file and s.base_file.name)
                     for name, s in sorted(spec.sessions.items())),
               tuple(sorted((manual_crops or {}).items())))
        if key not in _SHARED_MEASURES:
            measured = real(spec, progress, manual_crops)
            _SHARED_MEASURES[key] = measures_to_dict(measured)
            return measured
        for frame in spec.frames:  # stessi passi di avanzamento della misura vera
            if progress is not None:
                progress(f"{frame.name}: misure condivise")
        return measured_from_dict(spec, _SHARED_MEASURES[key])

    thumbnails.measure_roll = measure
    try:
        yield
    finally:
        thumbnails.measure_roll = real


def _import(app, window, folder: Path) -> int:
    data = import_roll_data(folder, [ImportSession(folder, folder / "scan_06.CR3")], "kodak-gold-200")
    with shared_measures():
        roll_id = window.add_imported_roll(data, folder, "prova", confirm=False)
        assert _wait(app, lambda: window.library.job is None, 180)
    return roll_id


def _preview_done(app, develop, seconds: float = 60) -> bool:
    return _wait(app, lambda: not develop.job.running and develop.preview.busy is False, seconds)


# --------------------------------------------------------------------------- senza scansioni vere
def _fake_roll(window, tmp_path) -> int:
    folder = tmp_path / "finte"
    folder.mkdir()
    for name in ("A.CR3", "B.CR3"):
        (folder / name).write_bytes(b"x")
    window.library.auto_resume = False
    roll_id = window.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"),
                                      folder, "finte")
    window.library.reload_rolls(roll_id)
    return roll_id


def test_roll_without_saved_measures(window, tmp_path):
    """ERRORE VOLUTO: rullino senza misure salvate (versione vecchia): nessun
    crash, messaggio e "Re-measure the roll", che avvia il lavoro della Libreria come ripresa."""
    roll_id = _fake_roll(window, tmp_path)
    window.show_module(DEVELOP)
    develop = window.develop
    assert develop.current() == (roll_id, "A")
    assert "measurements of this roll are missing" in develop.preview.message
    assert develop.preview.action_button.isVisibleTo(develop.preview)
    assert develop.preview.action_button.text() == "Re-measure the roll"
    develop.preview.action_button.click()
    assert window.library.job is not None and window.library.job.resuming  # Annulla non toglie il rullino
    assert develop.measuring_text.startswith("Re-measuring")
    window.library.cancel_job(wait=True)


def test_frame_with_active_warnings(window, tmp_path):
    """ERRORE VOLUTO: fotogramma con avvisi non presi visione: etichetta ambra con il numero,
    testi tradotti nel suggerimento, "!" sulla striscia; con "I'm aware" la striscia lo toglie."""
    roll_id = _fake_roll(window, tmp_path)
    store = window.catalog.thumbnails
    store.write_frame(roll_id, "A", FrameInfo(True, False, ("frame_cut", "roll_excluded:scan_underexposed")))
    store.write_frame(roll_id, "B", FrameInfo(True, True, ()))
    develop = window.develop
    develop.open_frame(roll_id, "A")
    assert develop.chip.objectName() == "chipWarn" and "2 warnings" in develop.chip.text()
    assert "more than usual" in develop.chip.toolTip() and "too dark" in develop.chip.toolTip()
    assert develop.filmstrip.item(0).data(0x0100 + 2)  # ROLE_WARN
    develop.move(1)
    assert develop.chip.objectName() == "chipOk" and "Frame found" in develop.chip.text()
    # "Frame found" non si mostra, l'etichetta solo se c'è un problema
    assert develop.chip.isHidden()
    develop.move(-1)
    assert not develop.chip.isHidden()
    develop.move(1)
    window.catalog.acknowledge(roll_id, "A", ["frame_cut", "roll_excluded:scan_underexposed"])
    develop.open_frame(roll_id, "A")
    assert not develop.filmstrip.item(0).data(0x0100 + 2)


def test_backgrounds_are_remembered(app, tmp_path):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    w = MainWindow(settings)
    assert w.develop.background_id() == "dark"  # grigio scuro di partenza
    w.develop.backgrounds.button(0).click()
    assert w.develop.background_id() == "white" and w.develop.preview.background.name() == BACKGROUNDS[0][2]
    w.close()
    again = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    assert again.develop.background_id() == "white"
    again.close()
    settings.setValue(BACKGROUND_KEY, "viola")  # valore sconosciuto: si torna al predefinito
    third = MainWindow(settings)
    assert third.develop.background_id() == "dark"
    third.close()


def test_develop_without_rolls(window):
    window.show_module(DEVELOP)
    assert "No frame to develop" in window.develop.preview.message
    for key in ("rotate_left", "rotate_right", "before_after"):
        window.actions[key].trigger()  # nessun errore senza fotogramma
    window.actions["pick"].trigger()
    window.actions["next"].trigger()
    window.show_module(LIBRARY)
    assert window.actions["rotate_left"].isEnabled()  # anche nella Libreria
    window.actions["rotate_left"].trigger()  # senza fotogramma: nessun errore
    assert not window.actions["undo"].isEnabled()  # questi restano dello Sviluppo


# --------------------------------------------------------------------------- con scansioni vere
@needs_roll
def test_preview_rotation_and_thumbnail(app, window, tmp_path):
    """Anteprima (di partenza solo il positivo) e confronto con il negativo; Ruota a
    destra: rotazione nel file del rullino, anteprima e miniatura del provino girate, P/X
    intatti; `\\` alterna il solo positivo e l'ultimo confronto."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans"))
    window.catalog.set_pick(roll_id, "scan_03", PICK)
    window.library.select_frame(roll_id, "scan_03")
    window.show_module(DEVELOP)
    develop = window.develop
    assert _preview_done(app, develop)
    preview = develop.preview
    assert preview.positive is not None and preview.left is None and preview.compare == COMPARE_NONE
    develop.compare_buttons[COMPARE_NEGATIVE].click()  # il negativo si calcola solo ora
    assert _preview_done(app, develop)
    assert preview.left is not None and preview.left.size() == preview.positive.size()
    landscape = preview.positive.size()
    assert landscape.width() > landscape.height() and preview.compare == COMPARE_NEGATIVE
    # `\` (come Lightroom): spegne la vista divisa
    # e mostra tutta l'anteprima con il "prima"; di nuovo: il "dopo"
    window.actions["before_after"].trigger()
    assert develop.compare == COMPARE_NONE and not develop.compare_buttons[COMPARE_NEGATIVE].isChecked()
    assert develop.before_view and _preview_done(app, develop) and preview._showing_before()
    window.actions["before_after"].trigger()
    assert not develop.before_view and not preview._showing_before()

    window.actions["rotate_right"].trigger()
    # la miniatura si rifà 1 s dopo l'ultima modifica (timer), poi in pochi secondi
    assert _preview_done(app, develop) and _wait(app, lambda: not develop.stale_thumbnails, 30)
    assert preview.positive.size().width() == landscape.height()
    spec = window.catalog.roll_spec(roll_id)
    assert {f.name: f.rotation for f in spec.frames}["scan_03"] == 1
    thumb = window.catalog.thumbnails.image_path(roll_id, "scan_03")
    from PIL import Image
    with Image.open(thumb) as image:
        assert image.height > image.width  # miniatura del provino rifatta, in verticale
    assert window.catalog.frames(roll_id)[0].pick == PICK
    window.actions["rotate_left"].trigger()
    assert _preview_done(app, develop)
    assert window.catalog.roll_spec(roll_id).frames[0].rotation == 0


@needs_roll
def test_scan_moved_after_import_in_develop(app, window, tmp_path):
    """ERRORE VOLUTO: RAW spostato dopo l'import: messaggio con il percorso, gli altri
    fotogrammi si sviluppano, la rotazione di quello mancante non si fa, nessun file creato
    accanto alle scansioni."""
    folder = _copy_scans(tmp_path / "scans")
    roll_id = _import(app, window, folder)
    (folder / "scan_03.CR3").rename(tmp_path / "scan_03.CR3")
    before = sorted(p.name for p in folder.iterdir())
    develop = window.develop
    window.open_in_develop(roll_id, "scan_03")
    assert "no longer where it was" in develop.preview.message and "scan_03.CR3" in develop.preview.message
    assert "!" in develop.chip.text()
    window.actions["rotate_right"].trigger()
    assert window.catalog.roll_spec(roll_id).frames[0].rotation == 0
    window.actions["next"].trigger()
    assert develop.name == "scan_04" and _preview_done(app, develop)
    assert develop.preview.positive is not None and not develop.preview.message
    assert sorted(p.name for p in folder.iterdir()) == before


@needs_roll
def test_single_frame_roll(app, window, tmp_path):
    """ERRORE VOLUTO: rullino di un solo fotogramma: frecce ferme, rotazione e prima/dopo vanno."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans", frames=("scan_03.CR3",)))
    window.open_in_develop(roll_id, "scan_03")
    develop = window.develop
    assert _preview_done(app, develop) and develop.filmstrip.count() == 1
    for key in ("previous", "next", "previous"):
        window.actions[key].trigger()
        assert develop.name == "scan_03"
    window.actions["rotate_left"].trigger()
    assert _preview_done(app, develop) and develop.preview.positive.height() > develop.preview.positive.width()


@needs_roll
def test_rapid_changes_while_computing(app, window, tmp_path):
    """ERRORE VOLUTO: cambio rapido di fotogramma e di sfondo mentre l'anteprima si calcola:
    alla fine si vede l'ultimo fotogramma chiesto con l'ultimo sfondo; nessun thread vivo."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans", frames=("scan_03.CR3", "scan_04.CR3",
                                                                            "scan_05.CR3")))
    develop = window.develop
    window.open_in_develop(roll_id, "scan_03")
    shown = []
    develop.job.finished.connect(lambda result: shown.append(result.name))
    for step, background in ((1, 0), (1, 4), (-1, 2), (1, 1)):
        window.actions["next" if step > 0 else "previous"].trigger()
        develop.backgrounds.button(background).click()
        app.processEvents()
    assert develop.name == "scan_05"
    assert _preview_done(app, develop, 90)
    assert shown and shown[-1] == "scan_05"  # mai un fotogramma superato dopo l'ultimo
    assert develop.background_id() == BACKGROUNDS[1][0]
    assert develop.preview.background.name() == BACKGROUNDS[1][2]
    window.develop.open_frame(roll_id, "scan_03")
    window.close()  # con un'anteprima in calcolo: si aspetta, nessun thread resta vivo
    assert not develop.job.running


@needs_roll
def test_remeasure_keeps_picks_and_rotations(app, window, tmp_path):
    """Misure cancellate (come un rullino di una versione vecchia): "Re-measure the roll" rifà misure e
    miniature; P/X e rotazioni restano; poi l'anteprima si vede."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans", frames=("scan_03.CR3",)))
    window.open_in_develop(roll_id, "scan_03")
    develop = window.develop
    assert _preview_done(app, develop)
    window.actions["rotate_right"].trigger()
    assert _preview_done(app, develop)
    window.actions["reject"].trigger()
    (window.catalog.thumbnails.folder / str(roll_id) / MEASURES).unlink()
    develop.open_frame(roll_id, "scan_03")
    assert develop.preview.action_button.isVisibleTo(develop.preview)
    develop.preview.action_button.click()
    assert _wait(app, lambda: window.library.job is None, 180)
    assert _preview_done(app, develop) and develop.preview.positive is not None, develop.preview.message
    assert develop.preview.positive.height() > develop.preview.positive.width()  # rotazione rimasta
    frame = window.catalog.frames(roll_id)[0]
    assert frame.pick == "reject" and frame.rotation == 1
    assert window.catalog.rolls()[0].id == roll_id  # stesso rullino, nessun duplicato


# --------------------------------------------------------------------------- clic e tasti veri
# Clic e tasti VERI (QTest), disegno
# vero (grab) mentre l'anteprima si calcola, eccezioni intercettate (fixture `errors`).

def _shown(app, window):
    window.show()
    window.activateWindow()
    for _ in range(5):
        app.processEvents()


def _paint_while_busy(app, develop) -> None:
    """Disegna l'anteprima dopo i 300 ms della scritta "in calcolo"."""
    end = time.perf_counter() + 0.45
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.02)
    develop.preview.grab()


def _lightness(widget, inset: int = 4) -> float:
    """Luminosità media dell'interno: senza i bordi, dove con il focus c'è l'anello arancione di
    2 px (con l'anteprima più stretta la griglia ci cadeva sopra, +10% senza difetti)."""
    image = widget.grab().toImage()
    values = [image.pixelColor(x, y).lightness() for x in range(inset, image.width() - inset, 16)
              for y in range(inset, image.height() - inset, 16)]
    return sum(values) / len(values)


@needs_roll
@pytest.mark.slow
def test_real_clicks_and_keys_in_develop(app, window, tmp_path, errors):
    """Clic sulle celle della striscia, frecce, Ctrl+[ e Ctrl+] veri: nessuna eccezione
    (nemmeno nel disegno "in calcolo").
    Un clic al centro dell'anteprima non la scurisce (resta solo l'anello del focus)."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans", frames=("scan_03.CR3", "scan_04.CR3",
                                                                            "scan_05.CR3")))
    _shown(app, window)
    window.open_in_develop(roll_id, "scan_03")
    develop = window.develop
    assert _preview_done(app, develop)
    strip = develop.filmstrip
    cell = strip.visualItemRect(strip.item(1)).center()
    QTest.mouseClick(strip.viewport(), Qt.LeftButton, Qt.NoModifier, cell)
    assert develop.name == "scan_04"
    _paint_while_busy(app, develop)
    QTest.keyClick(strip, Qt.Key_Right)
    assert develop.name == "scan_05"
    _paint_while_busy(app, develop)
    QTest.keyClick(strip, Qt.Key_Left)
    assert develop.name == "scan_04"
    assert _preview_done(app, develop)
    QTest.keyClick(strip, Qt.Key_BracketRight, Qt.ControlModifier)  # Ctrl+]
    assert window.catalog.roll_spec(roll_id).frames[1].rotation == 1
    _paint_while_busy(app, develop)
    QTest.keyClick(strip, Qt.Key_BracketLeft, Qt.ControlModifier)  # Ctrl+[
    assert window.catalog.roll_spec(roll_id).frames[1].rotation == 0
    _paint_while_busy(app, develop)
    assert _preview_done(app, develop)

    preview = develop.preview
    before = _lightness(preview)
    QTest.mouseClick(preview, Qt.LeftButton, Qt.NoModifier, preview.rect().center())
    assert preview.hasFocus() and not preview.busy
    assert abs(_lightness(preview) - before) < 0.02 * before  # scurita sarebbe circa la metà


def _two_fake_rolls(window, tmp_path) -> tuple[int, int]:
    first = _fake_roll(window, tmp_path)
    folder = tmp_path / "altre"
    folder.mkdir()
    for name in ("C.CR3", "D.CR3"):
        (folder / name).write_bytes(b"x")
    second = window.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"),
                                     folder, "altre")
    window.library.reload_rolls(first)
    return first, second


def test_measuring_state_is_per_roll(app, window, tmp_path, errors):
    """La misura di un rullino blocca solo quel rullino nello Sviluppo; finita la
    misura (anche mentre se ne guardava un altro) lo Sviluppo non resta fermo sul testo."""
    first, second = _two_fake_rolls(window, tmp_path)
    develop = window.develop
    develop.open_frame(first, "A")
    window.library.jobStatus.emit(first, "Resuming import · Measuring the roll… 22 / 36")
    assert develop.preview.message.startswith("Resuming import") and develop.preview.action_button.text() == "Cancel"
    window.show_module(DEVELOP, sync=False)  # il menu "Roll" della testata vale per la pagina mostrata
    develop.roll_combo.setCurrentIndex(develop.roll_combo.findData(second))
    develop.roll_combo.activated.emit(develop.roll_combo.currentIndex())
    assert develop.roll_id == second and not develop.measuring_text  # l'altro rullino si guarda
    assert "Resuming import" not in develop.preview.message
    window.library.jobFinished.emit(first)  # finisce mentre si guarda l'altro
    develop.open_frame(first, None)
    assert develop.name == "A" and not develop.measuring_text
    assert "Resuming import" not in develop.preview.message


def test_roll_menu_remembers_last_frame(window, tmp_path, errors):
    """AGGIUNTA 8: menu "Roll:" con i rullini del catalogo; tornando su un rullino si riapre
    l'ultimo fotogramma guardato."""
    first, second = _two_fake_rolls(window, tmp_path)
    develop = window.develop
    develop.open_frame(first, "B")
    assert [develop.roll_combo.itemData(i) for i in range(develop.roll_combo.count())] == [first, second]
    assert develop.roll_combo.currentData() == first
    develop._roll_chosen(develop.roll_combo.findData(second))
    assert develop.current() == (second, "C")
    develop._roll_chosen(develop.roll_combo.findData(first))
    assert develop.current() == (first, "B")


def test_pick_marks_follow_between_modules(app, window, tmp_path, errors):
    """P/X cambiati nella Libreria si vedono nella striscia dello Sviluppo, e viceversa
    tornando con G (anche con i tasti veri)."""
    roll_id = _fake_roll(window, tmp_path)
    _shown(app, window)
    window.show_module(DEVELOP)
    window.show_module(LIBRARY)
    window.library.sheet.setCurrentRow(0)
    window.library.set_pick(PICK)
    window.show_module(DEVELOP)
    strip = window.develop.filmstrip
    assert strip.item(0).data(ROLE_NAME) == "A" and strip.item(0).data(ROLE_PICK) == PICK
    QTest.keyClick(strip, Qt.Key_X)  # X vero nello Sviluppo
    assert window.catalog.frames(roll_id)[0].pick == REJECT and strip.item(0).data(ROLE_PICK) == REJECT
    QTest.keyClick(strip, Qt.Key_G)  # G vero: si torna alla Libreria
    assert window.pages.currentIndex() == LIBRARY
    app.processEvents()  # il lavoro del cambio di modulo parte dopo il primo disegno
    assert window.library.sheet.item(0).data(ROLE_PICK) == REJECT


def test_warning_chip_hover_and_click(app, window, tmp_path, errors):
    """Sull'etichetta degli avvisi il passaggio del mouse mostra i testi e il clic apre
    il riquadro sotto, come il "!" della Libreria."""
    roll_id = _fake_roll(window, tmp_path)
    window.catalog.thumbnails.write_frame(roll_id, "A", FrameInfo(True, True, ("frame_cut", "frame_edge_uncertain")))
    _shown(app, window)
    window.open_in_develop(roll_id, "A")
    chip = window.develop.chip
    app.sendEvent(chip, QEvent(QEvent.Enter))
    assert "more than usual" in QToolTip.text()
    QTest.mouseClick(chip, Qt.LeftButton)
    popup = window.develop.warnings_popup
    assert popup.isVisible() and "more than usual" in popup.text() and "not clearly visible" in popup.text()
    # Il riquadro non deve essere una finestra Qt.Popup, che catturerebbe mouse
    # e tastiera (app bloccata). Ora nessuna cattura: il resto dell'app risponde, un clic fuori
    # o Esc lo chiudono, il clic sul riquadro no.
    assert QApplication.activePopupWidget() is None
    QTest.mouseClick(popup, Qt.LeftButton)
    assert popup.isVisible()
    preview = window.develop.preview
    QTest.mouseClick(preview, Qt.LeftButton, Qt.NoModifier, QPoint(5, 5))
    assert not popup.isVisible() and preview.hasFocus()  # il clic fuori arriva anche all'anteprima
    QTest.mouseClick(chip, Qt.LeftButton)
    assert popup.isVisible()
    QTest.keyClick(preview, Qt.Key_Escape)
    assert not popup.isVisible()
    QTest.mouseClick(chip, Qt.LeftButton)
    QTest.mouseClick(chip, Qt.LeftButton)  # secondo clic sull'etichetta: si chiude
    assert not popup.isVisible()
    QTest.keyClick(window.develop.filmstrip, Qt.Key_X)  # la tastiera funziona dopo la chiusura
    assert window.catalog.frames(roll_id)[0].pick == REJECT


@needs_roll
def test_cancel_remeasure_keeps_the_roll(app, window, tmp_path, monkeypatch, errors):
    """Annulla dentro lo Sviluppo durante la rimisura, con la conferma della Libreria:
    il rullino torna com'era (anteprima, miniature e misure di prima intatte)."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans", frames=("scan_03.CR3", "scan_04.CR3")))
    store = window.catalog.thumbnails
    before = {p.name: p.read_bytes() for p in (store.folder / str(roll_id)).iterdir()}
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kw: asked.append(args[2]) or QMessageBox.Yes)
    window.open_in_develop(roll_id, "scan_03")
    develop = window.develop
    assert _preview_done(app, develop)
    window.remeasure_roll(roll_id)
    assert develop.preview.action_button.text() == "Cancel"
    develop.preview.action_button.click()
    assert asked and "stop re-measuring" in asked[0]
    assert window.library.job is None and not develop.measuring_text
    after = {p.name: p.read_bytes() for p in (store.folder / str(roll_id)).iterdir()}
    assert after == before  # nemmeno un byte cambiato: miniature, informazioni, misure
    assert not (store.folder / store.staging_id(roll_id)).exists()
    assert _preview_done(app, develop) and develop.preview.positive is not None
    assert develop.filmstrip.item(0).data(Qt.DecorationRole) is not None  # la striscia non è nera
    assert [r.id for r in window.catalog.rolls()] == [roll_id]


def test_unflag_button_and_strip_menu(app, window, tmp_path, errors):
    """Pulsante U nella barra della Libreria; tasto destro sulla
    striscia dello Sviluppo, su un fotogramma o su una selezione, con lo stesso menu."""
    roll_id = _fake_roll(window, tmp_path)
    lib = window.library
    lib.sheet.setCurrentRow(0)
    lib.set_pick(PICK)
    assert lib.unflag_button.isEnabled()
    lib.unflag_button.click()
    assert window.catalog.frames(roll_id)[0].pick == "" and lib.sheet.item(0).data(ROLE_PICK) == ""
    _shown(app, window)
    window.open_in_develop(roll_id, "A")
    strip = window.develop.filmstrip
    QTest.mouseClick(strip.viewport(), Qt.LeftButton, Qt.ControlModifier, strip.visualItemRect(strip.item(1)).center())
    assert window.develop.selected_names() == ["A", "B"]
    menu = window.develop.frame_menu()
    # stesso menu della Libreria; la voce "Remove" conta i fotogrammi selezionati qui
    texts = [a.text() for a in menu.actions() if a.text()]
    assert texts[:-1] == [a.text() for a in lib.frame_menu().actions() if a.text()][:-1]
    assert texts[-1] == "Remove 2 Frames from Catalog…"
    menu.actions()[1].trigger()  # Reject su tutti e due
    assert [f.pick for f in window.catalog.frames(roll_id)] == [REJECT, REJECT]
    assert [strip.item(r).data(ROLE_PICK) for r in range(2)] == [REJECT, REJECT]
    menu.actions()[1].trigger()  # di nuovo: tutti già scartati → tolto a tutti
    assert [f.pick for f in window.catalog.frames(roll_id)] == ["", ""]


@needs_roll
@pytest.mark.slow
def test_memory_prefetch_and_instant_rotation(app, window, tmp_path, errors):
    """Velocità: un fotogramma già visto e il vicino preparato in
    anticipo arrivano dalla memoria, subito; la rotazione gira subito l'immagine a schermo;
    un fotogramma nuovo mostra subito la miniatura grande come segnaposto."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans", frames=("scan_03.CR3", "scan_04.CR3",
                                                                            "scan_05.CR3")))
    window.open_in_develop(roll_id, "scan_03")
    develop, preview = window.develop, window.develop.preview
    assert _preview_done(app, develop)
    assert _wait(app, lambda: len(develop.memory) >= 2 and not develop.job.running, 60)  # scan_04 preparato
    first = preview.positive
    develop.move(1)
    assert develop.name == "scan_04" and not develop.job.busy_with_user_request  # dalla memoria
    assert preview.positive is not None and preview.positive is not first
    develop.move(-1)
    assert preview.positive is first  # ritorno: la stessa immagine, dalla memoria
    landscape = preview.positive.size()
    develop.rotate(1)
    assert preview.positive.size() == landscape.transposed()  # girata subito, prima del calcolo
    assert _preview_done(app, develop) and preview.positive.size() == landscape.transposed()
    develop.rotate(-1)
    assert preview.positive is first  # rotazione indietro: dalla memoria
    develop.memory.clear()
    develop.filmstrip.setCurrentRow(2)
    assert develop.name == "scan_05" and preview.positive is not None  # segnaposto: miniatura grande
    placeholder = preview.positive
    assert develop.job.busy_with_user_request
    assert _preview_done(app, develop) and preview.positive is not placeholder


def test_library_context_menus_and_rename(app, window, tmp_path, monkeypatch, errors):
    """AGGIUNTA 10: tasto destro su un fotogramma (P, X, U, Apri in Sviluppo, su tutta la
    selezione) e sul rullino (Rinomina, anche F2; Rimuovi). La rinomina tocca solo il catalogo."""
    first, second = _two_fake_rolls(window, tmp_path)
    lib = window.library
    lib.sheet.setCurrentRow(0)
    lib.sheet.item(0).setSelected(True)
    lib.sheet.item(1).setSelected(True)
    menu = lib.frame_menu()
    assert [a.text() for a in menu.actions() if a.text()] == [
        "Pick", "Reject", "Unflag", "Rotate Left", "Rotate Right", "Flip Horizontal", "Open in Develop",
        "Show in Folder", "Remove 2 Frames from Catalog…"]
    menu.actions()[0].trigger()  # Pick su tutta la selezione
    assert [f.pick for f in window.catalog.frames(first)] == [PICK, PICK]
    menu = lib.roll_menu()
    assert [a.text() for a in menu.actions()] == ["Rename…", "Re-measure the roll", "Show in Folder", "Remove Roll from Catalog…"]

    files = sorted(p.name for p in (tmp_path / "finte").iterdir())
    assert lib.rename_current_roll("Lecce 2026")
    assert {r.id: r.name for r in window.catalog.rolls()}[first] == "Lecce 2026"
    assert window.develop.roll_combo.findText("Lecce 2026") >= 0
    assert lib.rename_current_roll("altre")  # nome già usato da un altro rullino
    assert {r.id: r.name for r in window.catalog.rolls()}[first] == "altre (2)"
    assert not lib.rename_current_roll("   ")
    assert sorted(p.name for p in (tmp_path / "finte").iterdir()) == files  # i file non si toccano
    lib.roll_list.setFocus()
    _shown(app, window)
    monkeypatch.setattr("camera_oscura.ui.library.page.ask_roll_name", lambda *a, **kw: "Da F2")
    QTest.keyClick(lib.roll_list, Qt.Key_F2)
    assert {r.id: r.name for r in window.catalog.rolls()}[first] == "Da F2"
