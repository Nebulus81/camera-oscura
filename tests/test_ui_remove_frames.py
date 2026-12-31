"""Togliere uno o più fotogrammi dalla Libreria (e dalla striscia dello Sviluppo), riga sui
rullini misti nella finestra Importa. Scansioni finte (solo nomi) tranne la rimisura in fondo."""

from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

from camera_oscura.catalog.catalog import PICK, REJECT
from camera_oscura.core.roll_batch import ImportSession, import_roll_data
from camera_oscura.ui.app import create_app
from camera_oscura.ui.dialogs.import_roll import ImportDialog
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow

ROLL = Path(__file__).parent.parent / "test_data" / "roll" / "session_a"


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


@pytest.fixture
def errors(monkeypatch):
    """Le eccezioni dentro gli slot Qt passano da sys.excepthook."""
    import sys

    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *exc: seen.append(exc[1]))
    return seen


def _roll(window, tmp_path, names="ABCDE") -> tuple[int, Path]:
    root = tmp_path / "rullino"
    (root / "s1").mkdir(parents=True)
    for name in (*names, "FLAT"):
        (root / "s1" / f"{name}.CR3").write_bytes(name.encode() * 50)
    data = import_roll_data(root, [ImportSession(root / "s1", root / "s1" / "FLAT.CR3")], "kodak-gold-200")
    roll_id = window.catalog.add_roll(data, root, "Venice")
    folder = window.catalog.thumbnails.image_path(roll_id, "x").parent
    folder.mkdir(parents=True)
    for name in names:
        (folder / f"{name}.jpg").write_bytes(b"jpg")
    (folder / "measures.json").write_text('{"m": 1}', encoding="utf-8")
    window.library.reload_rolls(roll_id)
    return roll_id, root


def _active(window) -> None:
    window.show()
    window.activateWindow()
    for _ in range(5):
        QApplication.processEvents()


def _hashes(folder: Path) -> dict:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def _snapshot(window, roll_id: int) -> dict:
    """Tutto ciò che Annulla deve lasciare identico: rullini, file del rullino, righe dei
    fotogrammi (scelte, impostazioni, avvisi presi visione), numero di fotogrammi, misure e byte
    di ogni file delle miniature (anche `measures.json` e `stale.json`)."""
    catalog = window.catalog
    folder = catalog.thumbnails.image_path(roll_id, "x").parent
    return {
        "rolls": [(r.id, r.name) for r in catalog.rolls()],
        "spec": catalog._roll_row(roll_id),
        "rows": catalog._db.execute("SELECT * FROM frames WHERE roll_id = ? ORDER BY name", (roll_id,)).fetchall(),
        "frames": [(f.name, f.label, f.pick) for f in catalog.frames(roll_id)],
        "measures": catalog.thumbnails.measures(roll_id),
        "stale": catalog.thumbnails.stale(roll_id),
        "files": _hashes(folder),
    }


def _busy_roll(window, tmp_path, names="ABCDE") -> int:
    """Un rullino con righe vere per ogni fotogramma: scelte, impostazioni, miniature da rifare."""
    roll_id, _root = _roll(window, tmp_path, names)
    catalog = window.catalog
    for name, pick in zip(names, (PICK, REJECT, PICK, "", REJECT)):
        catalog.set_pick(roll_id, name, pick)
    catalog.set_frame_settings(roll_id, names[0], catalog.frame_settings(roll_id, names[0]))
    catalog.thumbnails.set_stale(roll_id, set(names[:2]))
    window.library.reload_rolls(roll_id)
    return roll_id


def _select(sheet, rows) -> None:
    sheet.clearSelection()
    sheet.setCurrentRow(rows[0])
    for row in rows:
        sheet.item(row).setSelected(True)


def test_remove_selected_frames_from_the_library(window, tmp_path, errors):
    """Togliere due fotogrammi selezionati: via dal provino e dal catalogo, il resto (scelte,
    numeri, livelli) non cambia, il corrente diventa il vicino, le scansioni restano intatte."""
    lib = window.library
    roll_id, root = _roll(window, tmp_path)
    scans = _hashes(root)
    window.catalog.set_pick(roll_id, "D", PICK)
    window.catalog.set_pick(roll_id, "E", REJECT)
    seen = []
    lib.framesRemoved.connect(lambda r, n: seen.append((r, n)))
    _select(lib.sheet, [1, 2])  # B e C
    assert lib.frame_menu().actions()[-1].text() == "Remove 2 Frames from Catalog…"
    assert lib.remove_frames(confirm=False)
    assert [f.name for f in window.catalog.frames(roll_id)] == ["A", "D", "E"]
    assert [f.label for f in window.catalog.frames(roll_id)] == ["1", "4", "5"]  # numeri invariati
    assert [f.pick for f in window.catalog.frames(roll_id)] == ["", PICK, REJECT]
    assert lib.sheet.count() == 3 and lib.current_name() == "D"
    assert "3 frames" in lib.roll_list.currentItem().text()  # la busta conta i rimasti
    assert seen == [(roll_id, ["B", "C"])]
    assert _hashes(root) == scans
    assert window.catalog.thumbnails.measures(roll_id) == {"m": 1}  # livelli comuni invariati
    assert errors == []


def test_cancel_changes_nothing(window, tmp_path, monkeypatch):
    """ERRORE VOLUTO: Annulla nella conferma (Canc sul provino) = catalogo, file del rullino e
    miniature identici al byte."""
    lib = window.library
    roll_id = _busy_roll(window, tmp_path)
    before = _snapshot(window, roll_id)
    assert len(before["rows"]) == 5 and before["measures"] == {"m": 1} and before["stale"]  # confronto non vuoto
    asked = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: asked.append(box) or 0)  # nessun pulsante premuto
    _active(window)
    lib.sheet.setFocus()
    _select(lib.sheet, [2])
    QTest.keyClick(lib.sheet, Qt.Key_Delete)
    assert len(asked) == 1 and "“C”" in asked[0].text()
    assert asked[0].defaultButton() is asked[0].button(QMessageBox.Cancel)  # Invio non toglie nulla
    assert "Re-measure the roll" in asked[0].informativeText()
    assert "scans are not touched" in asked[0].informativeText()
    assert _snapshot(window, roll_id) == before
    assert lib.sheet.count() == 5 and lib.current_name() == "C"
    # lo stesso con più fotogrammi selezionati e con il menu File
    _select(lib.sheet, [0, 3, 4])
    window.remove_frames()
    assert len(asked) == 2 and _snapshot(window, roll_id) == before and lib.sheet.count() == 5


def test_delete_on_roll_list_still_removes_the_roll(window, tmp_path, monkeypatch):
    """Canc sull'elenco dei rullini resta "togli il rullino" (con la sua conferma)."""
    lib = window.library
    roll_id = _busy_roll(window, tmp_path)
    before = _snapshot(window, roll_id)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Cancel)
    _active(window)
    lib.roll_list.setFocus()
    QTest.keyClick(lib.roll_list, Qt.Key_Delete)
    assert len(asked) == 1 and "Remove “Venice” from the catalog?" in asked[0]
    assert _snapshot(window, roll_id) == before  # Annulla: rullino, fotogrammi, misure identici


@pytest.mark.parametrize("system, works", [("darwin", True), ("win32", False)])
def test_backspace_removes_only_on_the_mac(app, tmp_path, monkeypatch, system, works):
    """Sul Mac il tasto ⌫ vale come Canc (che lì è fn+⌫), con le stesse conferme; su Windows resta
    senza effetto. ERRORE VOLUTO: in un campo di testo ⌫ cancella solo il testo."""
    monkeypatch.setattr(sys, "platform", system)  # i tasti si collegano quando nasce la finestra
    window = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    window.library.auto_resume = False
    try:
        lib = window.library
        roll_id = _busy_roll(window, tmp_path)
        before = _snapshot(window, roll_id)
        frames, rolls = [], []
        monkeypatch.setattr(QMessageBox, "exec", lambda box: frames.append(box.text()) or 0)
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: rolls.append(a[2]) or QMessageBox.Cancel)
        _active(window)
        lib.sheet.setFocus()
        _select(lib.sheet, [2])
        for key in (Qt.Key_Backspace, Qt.Key_Delete):
            QTest.keyClick(lib.sheet, key)
        assert len(frames) == 1 + works and all("“C”" in text for text in frames) and rolls == []
        lib.roll_list.setFocus()
        for key in (Qt.Key_Backspace, Qt.Key_Delete):
            QTest.keyClick(lib.roll_list, key)
        assert len(rolls) == 1 + works and all("“Venice”" in text for text in rolls)
        asked = len(frames), len(rolls)
        for parent in (lib.sheet, lib.roll_list, lib):  # anche dentro il provino e l'elenco
            field = QLineEdit("abc", parent)
            field.show()
            field.setFocus()
            QTest.keyClick(field, Qt.Key_Backspace)
            assert field.text() == "ab"
        assert (len(frames), len(rolls)) == asked
        assert _snapshot(window, roll_id) == before  # sempre Annulla: niente è cambiato
    finally:
        window.close()
        window.deleteLater()


@pytest.mark.parametrize("answer", [QMessageBox.Cancel, QMessageBox.Yes])
def test_last_frame_removes_the_roll(window, tmp_path, monkeypatch, answer):
    """ERRORE VOLUTO: togliere l'ultimo fotogramma rimasto (o tutti) = togliere il rullino, con la
    conferma del rullino; mai un rullino vuoto."""
    lib = window.library
    roll_id, root = _roll(window, tmp_path, names="AB")
    scans = _hashes(root)
    assert lib.remove_frames(roll_id, ["A"], confirm=False)
    window.catalog.set_pick(roll_id, "B", PICK)
    before = _snapshot(window, roll_id)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or answer)
    removed = lib.remove_frames()  # l'ultimo, B
    assert len(asked) == 1 and "Venice" in asked[0]
    ids = [r.id for r in window.catalog.rolls()]
    if answer == QMessageBox.Yes:
        assert removed and roll_id not in ids and lib.roll_id is None
    else:
        assert not removed and [f.name for f in window.catalog.frames(roll_id)] == ["B"]
        assert _snapshot(window, roll_id) == before
    assert _hashes(root) == scans


def test_flat_field_or_unknown_names_are_refused(window, tmp_path):
    """ERRORE VOLUTO: il campo piatto non è un fotogramma del provino: nulla si toglie."""
    lib = window.library
    roll_id, _root = _roll(window, tmp_path)
    assert not lib.remove_frames(roll_id, ["FLAT"], confirm=False)
    assert not lib.remove_frames(roll_id, [], confirm=False)
    assert len(window.catalog.frames(roll_id)) == 5
    assert window.catalog.roll_data(roll_id)["sessions"]["s1"]["flat"] == "FLAT.CR3"


def test_no_removal_while_the_roll_is_measured(window, tmp_path, monkeypatch):
    """ERRORE VOLUTO: durante la misura (o la rimisura) del rullino il comando è spento."""
    lib = window.library
    roll_id, _root = _roll(window, tmp_path)

    class Busy:
        def __init__(self, roll):
            self.roll_id = roll

    monkeypatch.setattr(lib, "job", Busy(roll_id))
    lib.sheet.setCurrentRow(1)
    assert not lib.frame_menu().actions()[-1].isEnabled()
    window._update_remove_frames()
    assert not window.actions["remove_frames"].isEnabled()
    assert not lib.remove_frames(confirm=False)
    assert len(window.catalog.frames(roll_id)) == 5
    monkeypatch.setattr(lib, "job", Busy(roll_id + 1))  # un altro rullino in misura: si può
    window._update_remove_frames()
    assert window.actions["remove_frames"].isEnabled()
    assert window.actions["remove_frames"].text() == "Remove Frame from Catalog…"


def test_remove_the_frame_open_in_develop(window, tmp_path, errors, monkeypatch):
    """Togliere dalla striscia dello Sviluppo il fotogramma aperto (anche con un Ctrl+Z in sospeso):
    si apre il vicino, niente errori, Libreria aggiornata."""
    roll_id, _root = _roll(window, tmp_path)
    develop = window.develop
    window.open_in_develop(roll_id, "E")
    assert window.pages.currentIndex() == DEVELOP and develop.name == "E"
    develop._undo[(roll_id, "E")] = ["step"]
    develop._redo[(roll_id, "E")] = ["step"]
    develop.last_frame[roll_id] = "E"
    menu = develop.frame_menu()
    assert menu.actions()[-1].text() == "Remove Frame from Catalog…" and menu.actions()[-1].isEnabled()
    monkeypatch.setattr(window.library, "_confirm_remove_frames", lambda names: names == ["E"])
    window.remove_frames()  # menu File nello Sviluppo: il fotogramma aperto
    assert [f.name for f in window.catalog.frames(roll_id)] == ["A", "B", "C", "D"]
    assert develop.name == "D" and "E" not in develop.frames
    assert develop.filmstrip.count() == 4
    assert (roll_id, "E") not in develop._undo and (roll_id, "E") not in develop._redo
    assert develop.last_frame.get(roll_id) != "E"
    window.switch_module(LIBRARY)
    assert window.library.sheet.count() == 4
    assert errors == []


def test_import_shows_the_mixed_roll_note(app, tmp_path):
    """La riga sui rullini misti è sempre visibile nella finestra Importa (non un suggerimento)."""
    dialog = ImportDialog(None, None, film_profile="kodak-gold-200")
    dialog.show()
    assert dialog.mixed_note.isVisible() and dialog.mixed_note.wordWrap()
    assert dialog.mixed_note.text().startswith("One roll = one film")
    assert dialog.mixed_note.toolTip() == ""
    # stile "hint" (text2) sul corpo della finestra (panel): coppia nel test di contrasto dei due temi
    assert dialog.mixed_note.objectName() == "hint"
    parent = dialog.mixed_note.parentWidget()
    while parent is not None and parent.objectName() != "dialogBody":
        parent = parent.parentWidget()
    assert parent is not None
    dialog.close()
    dialog.deleteLater()


@pytest.mark.slow
@pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
def test_remeasure_after_removal_leaves_the_frame_out(app, window):
    """Dopo aver tolto un fotogramma i livelli restano; "Re-measure the roll" li rifà senza."""
    data = import_roll_data(ROLL, [ImportSession(ROLL, ROLL / "scan_06.CR3")], "kodak-gold-200")
    data["frames"] = [f for f in data["frames"] if f["file"] in ("scan_03.CR3", "scan_04.CR3")]
    originals = {n: hashlib.sha256((ROLL / n).read_bytes()).hexdigest() for n in ("scan_03.CR3", "scan_04.CR3")}
    window.library.auto_resume = True
    roll_id = window.add_imported_roll(data, ROLL, "prova", confirm=False)
    lib = window.library
    _wait(app, lambda: lib.job is None, 180)
    measures = window.catalog.thumbnails.measures(roll_id)
    assert set(measures["frames"]) == {"scan_03", "scan_04"}
    assert lib.remove_frames(roll_id, ["scan_04"], confirm=False)
    assert window.catalog.thumbnails.measures(roll_id) == measures  # livelli invariati
    window.develop.open_frame(roll_id, "scan_03")  # misure accettate: nessun "Re-measure" obbligato
    assert window.develop._make_request("scan_03", 1) is not None
    assert lib.remeasure_roll(roll_id)
    _wait(app, lambda: lib.job is None, 180)
    assert set(window.catalog.thumbnails.measures(roll_id)["frames"]) == {"scan_03"}
    assert window.catalog.thumbnails.roll_info(roll_id).frames == 1
    assert {n: hashlib.sha256((ROLL / n).read_bytes()).hexdigest() for n in originals} == originals


def _wait(app, predicate, seconds: float) -> None:
    end = time.perf_counter() + seconds
    while not predicate() and time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.02)


@pytest.mark.parametrize("theme_id", ["camera_oscura", "tavolo_luminoso"])
def test_import_folder_field_fits_its_two_lines(app, theme_id):
    """ERRORE VOLUTO: il campo della cartella non deve restare alto quanto il minimo del foglio
    di stile (32 px), con le due righe sovrapposte. Contiene titolo e riga sotto,
    separati, nei due temi, anche con le scritte più lunghe (italiano) e uno stato con il conteggio."""
    from camera_oscura.ui.themes.theme import load_theme, palette, stylesheet

    theme = load_theme(theme_id)
    app.setPalette(palette(theme))
    app.setStyleSheet(stylesheet(theme))
    dialog = ImportDialog(None, None, film_profile="kodak-gold-200")
    dialog.show()
    for title, line in [(None, None), ("Scegli la cartella con le tue scansioni…",
                                       "Ogni sottocartella con file RAW è una sessione")]:
        if title:
            dialog.found_label.setText(title)
            dialog.folder_label.setText(line)
        app.processEvents()
        top, bottom = dialog.found_label.geometry(), dialog.folder_label.geometry()
        assert top.height() >= dialog.found_label.sizeHint().height()
        assert bottom.height() >= dialog.folder_label.sizeHint().height()
        assert top.bottom() < bottom.top()  # nessuna sovrapposizione
        assert bottom.bottom() < dialog.folder_button.height() - 4  # dentro il bordo, con margine
    dialog.close()
    dialog.deleteLater()


def test_remeasure_button_in_the_library_bar(window, tmp_path, monkeypatch):
    """Pulsante "Re-measure" nella barra, a sinistra di Dimensione: stessa cosa della voce sul
    rullino. ERRORI VOLUTI: senza rullino e durante una misura è spento e il clic non fa nulla."""
    lib = window.library
    button = lib.remeasure_button
    right = button.parentWidget().layout()
    assert right.indexOf(button) >= 0 and lib.size_label.parentWidget() is button.parentWidget()
    window.show()
    QApplication.processEvents()
    assert button.x() + button.width() <= lib.size_label.x() < lib.size_slider.x()  # a sinistra di Size
    assert "roll levels" in button.toolTip()
    # nessun rullino: spento, il suggerimento dice perché
    assert lib.roll_id is None and not button.isEnabled() and "Select a roll" in button.toolTip()
    started = []
    monkeypatch.setattr(lib, "start_job", lambda roll_id, **kw: started.append((roll_id, kw)))
    QTest.mouseClick(button, Qt.LeftButton)
    assert started == []
    roll_id, _root = _roll(window, tmp_path)
    assert button.isEnabled() and "Select a roll" not in button.toolTip()
    QTest.mouseClick(button, Qt.LeftButton)
    assert started == [(roll_id, {"remeasure": True})]

    class Busy:
        def __init__(self, roll):
            self.roll_id = roll

    monkeypatch.setattr(lib, "job", Busy(roll_id))  # misura in corso
    lib._show_progress("Measuring the roll… 1 / 5", 1, 10)
    assert not button.isEnabled() and "being measured" in button.toolTip()
    QTest.mouseClick(button, Qt.LeftButton)
    assert len(started) == 1
    assert not lib.remeasure_roll(roll_id) and len(started) == 1  # anche chiamata diretta: niente
    monkeypatch.setattr(lib, "job", None)
    lib._show_progress("Roll ready.")
    assert button.isEnabled()


def test_button_disabled_by_its_click_gives_no_ring_to_its_neighbour(app):
    """ERRORE VOLUTO: un pulsante che si spegne con il suo clic non deve passare il
    focus al widget accanto con il motivo "Tab": bordo arancione sul cursore vicino. Dopo un clic
    del mouse nessun bordo e il focus non resta al vicino; con la tastiera il bordo resta."""
    from PySide6.QtWidgets import QPushButton, QSlider, QHBoxLayout, QWidget

    box = QWidget()
    row = QHBoxLayout(box)
    button, slider = QPushButton("Re-measure"), QSlider(Qt.Horizontal)
    button.setFocusPolicy(Qt.StrongFocus)
    button.clicked.connect(lambda: button.setEnabled(False))
    row.addWidget(button)
    row.addWidget(slider)
    box.show()
    box.activateWindow()
    app.processEvents()
    QTest.mouseClick(button, Qt.LeftButton)
    for _ in range(3):
        app.processEvents()
    assert not button.isEnabled()
    assert slider.property("kbd") is not True and not slider.hasFocus()
    # con la tastiera (Spazio sul pulsante) il focus va al vicino CON il bordo: chi usa Tab lo vede
    button.setEnabled(True)
    button.setFocus(Qt.TabFocusReason)
    QTest.keyClick(button, Qt.Key_Space)
    for _ in range(3):
        app.processEvents()
    assert not button.isEnabled() and slider.hasFocus() and slider.property("kbd") is True
    box.close()
    box.deleteLater()


def test_remeasure_click_leaves_no_ring_on_size(window, tmp_path, monkeypatch):
    """Clic su Rimisura, il pulsante si spegne; nessun bordo su Dimensione."""
    lib = window.library
    _roll(window, tmp_path)
    _active(window)

    def busy(roll_id, **_kw):
        lib.job = type("Busy", (), {"roll_id": roll_id})()
        lib._show_progress("Measuring the roll… 0 / 5", 0, 10)

    monkeypatch.setattr(lib, "start_job", busy)
    QTest.mouseClick(lib.remeasure_button, Qt.LeftButton)
    for _ in range(3):
        QApplication.processEvents()
    assert not lib.remeasure_button.isEnabled()
    assert lib.size_slider.property("kbd") is not True and not lib.size_slider.hasFocus()
    lib.job = None


def test_job_plate_cancel_click_leaves_no_ring(window, tmp_path, monkeypatch):
    """Clic su Annulla nel riquadro della misura: il riquadro sparisce, nessun bordo sul vicino."""
    lib = window.library
    roll_id, _root = _roll(window, tmp_path)
    _active(window)
    lib.job = type("Busy", (), {"roll_id": roll_id, "resuming": True})()
    lib._show_progress("Re-measuring · Measuring the roll… 1 / 5", 1, 10)
    assert lib.job_plate.isVisible()
    lib.cancel_button.setFocusPolicy(Qt.StrongFocus)

    def stop(confirm=True):
        lib.job = None
        lib._show_progress("Import paused.")
        return True

    monkeypatch.setattr(lib, "abort_import", stop)
    QTest.mouseClick(lib.cancel_button, Qt.LeftButton)
    for _ in range(3):
        QApplication.processEvents()
    assert not lib.job_plate.isVisible()
    focused = QApplication.focusWidget()
    assert focused is None or focused.property("kbd") is not True


class _FakeJob:
    """Un lavoro di misura finto: basta quello che la Libreria gli chiede."""

    def __init__(self, roll_id):
        self.roll_id, self.resuming, self.cancelled = roll_id, True, False

    def wait(self):
        return True

    def cancel(self):
        self.cancelled = True


def test_job_plate_shows_progress_and_errors_stay_in_the_bar(window, tmp_path, errors):
    """Riquadro della misura: compare solo durante una misura, in basso al centro del provino,
    senza prendere il focus; la barra in alto non ha più barra né scritta di avanzamento.
    Mentre è a schermo il provino tiene in fondo uno spazio vuoto alto quanto lui (l'ultima
    striscia si scorre sopra il riquadro). "Roll ready." resta nel riquadro, poi esce da solo.
    ERRORI VOLUTI: misura che finisce con un errore (niente "Roll ready." nel riquadro, riquadro
    via, errore nella barra in alto), seconda misura subito dopo, margine in fondo che non deve
    restare dopo la fine della misura."""
    lib = window.library
    roll_id, _root = _roll(window, tmp_path)
    _active(window)
    lib.sheet.setFocus()
    plate = lib.job_plate
    plate.ready_timer.setInterval(50)  # nell'app 2 s
    bar = lib.sheet.verticalScrollBar()
    assert not plate.isVisible() and lib.sheet.bottom_room == 0
    assert lib.progress.parentWidget() is plate and lib.cancel_button.parentWidget() is plate
    for _round, (text, failed) in enumerate([("The roll could not be measured: scan missing", True),
                                             ("Roll ready.", False)]):
        job = lib.job = _FakeJob(roll_id)
        lib._show_progress("Re-measuring · Measuring the roll… 2 / 5", 2, 10)
        QApplication.processEvents()
        assert plate.isVisible() and plate.label.text().endswith("2 / 5") and lib.progress.value() == 2
        assert lib.progress.isVisible() and lib.cancel_button.isVisible()
        assert not lib.progress_label.isVisible()  # niente avanzamento nella barra in alto
        area = plate.parentWidget()
        assert abs(plate.geometry().center().x() - area.width() // 2) <= 1
        assert plate.geometry().bottom() == area.height() - 1 - 16 and area is lib.sheet
        assert plate.focusPolicy() == Qt.NoFocus and lib.sheet.hasFocus()  # il focus resta dov'era
        assert lib.sheet.bottom_room == plate.height() + 32
        assert lib.sheet.viewportMargins().bottom() == 0  # nessuna fascia sulla vista
        lib._job_ended(job, text, failed=failed)
        QApplication.processEvents()
        assert lib.job is None
        if failed:
            assert not plate.isVisible() and plate.label.text() != text
            assert lib.progress_label.isVisible() and lib.progress_label.text() == text
        else:
            assert plate.isVisible() and plate.label.text() == text
            assert not lib.progress.isVisible() and not lib.cancel_button.isVisible()
            assert not lib.progress_label.isVisible()  # "Roll ready." solo nel riquadro
            _wait(QApplication.instance(), lambda: not plate.isVisible(), 2)
        assert lib.sheet.bottom_room == 0  # lo spazio non resta
    assert errors == []


def test_plate_room_is_at_the_end_of_the_sheet(window, tmp_path, errors):
    """Lo spazio sotto il riquadro della misura sta DOPO l'ultima striscia, non sulla vista.
    ERRORI VOLUTI: vista a metà rullino col riquadro a schermo (nessuna striscia coperta o
    tagliata da una fascia vuota); in fondo l'ultima striscia sopra il riquadro; a misura finita
    lo spazio sparisce senza far saltare la posizione."""
    names = [f"F{i:02d}" for i in range(36)]
    lib = window.library
    roll_id, _root = _roll(window, tmp_path, names)
    _active(window)
    window.resize(1400, 700)
    for _ in range(10):
        QApplication.processEvents()
    sheet, plate = lib.sheet, lib.job_plate
    bar = sheet.verticalScrollBar()
    plain_max, viewport = bar.maximum(), sheet.viewport().geometry()
    assert plain_max > 0  # il provino scorre
    bar.setValue(plain_max // 2)
    middle = bar.value()
    job = lib.job = _FakeJob(roll_id)
    lib._show_progress("Measuring the roll… 2 / 36", 2, 72)
    for _ in range(5):
        QApplication.processEvents()
    assert plate.isVisible() and bar.value() == middle
    assert sheet.viewport().geometry() == viewport  # la vista non perde altezza
    room = plate.height() + 32
    assert bar.maximum() == plain_max + room
    # a metà rullino le celle visibili riempiono la vista fino in fondo: nessuna fascia vuota
    rows = [sheet.visualRect(sheet.model().index(r, 0)) for r in range(sheet.count())]
    assert max(r.bottom() for r in rows if r.intersects(sheet.viewport().rect())) >= viewport.height() - 2
    bar.setValue(bar.maximum())  # in fondo: l'ultima striscia sopra il riquadro
    for _ in range(3):
        QApplication.processEvents()
    last = rows and sheet.visualRect(sheet.model().index(sheet.count() - 1, 0))
    plate_top = sheet.viewport().mapFrom(sheet, plate.geometry().topLeft()).y()
    assert last.bottom() < plate_top
    before = bar.value()
    lib._job_ended(job, "Roll ready.")
    lib.job_plate.ready_timer.setInterval(10)
    lib.job_plate.ready_timer.start()
    end = time.perf_counter() + 2
    while plate.isVisible() and time.perf_counter() < end:
        QApplication.processEvents()
        time.sleep(0.02)
    sheet.doItemsLayout()
    QApplication.processEvents()
    assert not plate.isVisible() and sheet.bottom_room == 0
    assert bar.value() == before  # in fondo: nessun salto
    bar.setValue(middle)
    sheet.doItemsLayout()
    QApplication.processEvents()
    assert bar.maximum() == plain_max  # risalito, lo spazio in più se ne va
    assert errors == []


def test_close_window_during_a_measure_with_the_plate_animating(app, tmp_path, monkeypatch, errors):
    """ERRORE VOLUTO: chiusura della finestra a misura in corso, con il riquadro che sta entrando:
    nessun errore, il lavoro si ferma, nessuna animazione su oggetti chiusi."""
    from camera_oscura.ui import motion
    from camera_oscura.ui.library import page as library_page

    monkeypatch.setattr(motion, "ENABLED", True)
    monkeypatch.setattr(motion, "reduced_motion", lambda: False)
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    w.library.auto_resume = False
    lib = w.library
    roll_id, _root = _roll(w, tmp_path)
    _active(w)
    job = lib.job = _FakeJob(roll_id)
    lib._show_progress("Measuring the roll… 0 / 5", 0, 10)
    plate = lib.job_plate
    assert plate.isVisible() and plate.effect.opacity() < 1.0  # sta entrando
    _wait(app, lambda: plate.effect.opacity() == 1.0, 2)
    assert plate.lift == 0.0
    lib.job = None
    lib._show_progress("Roll ready.")  # esce in dissolvenza...
    assert plate.isVisible()
    _wait(app, lambda: not plate.isVisible(), 2)
    assert library_page.JOB_PLATE_MS < 200
    lib.job = job
    lib._show_progress("Measuring the roll… 1 / 5", 1, 10)  # ...e una nuova misura la riporta
    w.close()  # a metà dell'entrata
    w.deleteLater()
    for _ in range(20):
        app.processEvents()
        time.sleep(0.02)
    assert job.cancelled and errors == []


def test_dialog_closed_by_click_gives_the_focus_back(app):
    """ERRORE VOLUTO: chiudere una finestra di dialogo con un clic nasconde il suo
    pulsante; il focus torna alla finestra principale (motivo "finestra attivata") e deve restare
    lì: Canc e F2 sul provino devono funzionare dopo una conferma."""
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QFocusEvent, QMouseEvent
    from PySide6.QtWidgets import QLineEdit, QPushButton, QWidget

    box = QWidget()
    edit = QLineEdit(box)
    box.show()
    box.activateWindow()
    edit.setFocus()
    app.processEvents()
    ok = QPushButton("OK")  # il pulsante della finestra appena chiusa: non visibile
    ring = app.focus_ring
    ring.eventFilter(ok, QMouseEvent(QEvent.MouseButtonPress, QPointF(1, 1), QPointF(1, 1),
                                     Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    ring.eventFilter(ok, QFocusEvent(QEvent.FocusOut, Qt.ActiveWindowFocusReason))
    ring.eventFilter(edit, QFocusEvent(QEvent.FocusIn, Qt.ActiveWindowFocusReason))
    for _ in range(3):
        app.processEvents()
    assert edit.hasFocus()
    box.close()
    box.deleteLater()
