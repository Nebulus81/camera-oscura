"""Interfaccia: finestra Esporta, avanzamento con Annulla, file già presenti, errori
voluti. Piattaforma offscreen, clic e tasti veri (QTest).

I test veloci usano un rullino finto e sostituiscono la conversione (export_frame) con una
finta che scrive file piccoli: si prova il flusso dell'interfaccia. Il test lento con le
scansioni vere controlla che il JPEG della finestra sia identico al byte a quello del comando
del rullino e il DNG identico a quello della sequenza del comando.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from camera_oscura import cli
from camera_oscura.catalog.catalog import PICK, REJECT
from camera_oscura.core.export.frame_export import FORMAT_DNG, FORMAT_JPEG, FORMAT_TIFF, MAIN_FORMATS
from camera_oscura.core.roll_batch import ImportSession, import_roll_data
from camera_oscura.ui import export_job
from camera_oscura.ui.export_job import CANCEL_AFTER_FRAME, CANCEL_NOW
from camera_oscura.ui.app import create_app
from camera_oscura.ui.dialogs import export as dialog_module
from camera_oscura.ui.dialogs.export import (
    BORDER_CUSTOM, BORDER_NONE, BORDER_STANDARD, KEY, SCOPE_CURRENT, SCOPE_PICKED, SCOPE_ROLL, SCOPE_SELECTED, SCOPES, ExportDialog,
)
from camera_oscura.ui.main_window import DEVELOP, MainWindow

ROLL = Path(__file__).parent.parent / "test_data" / "roll" / "session_a"
needs_builtin = pytest.mark.skipif(
    not __import__("camera_oscura.core.export.film_frame", fromlist=["x"]).builtin_available(),
    reason="cornice incorporata (resources/film_frames/standard.png) mancante")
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


def _fake_roll(window, tmp_path, names=("A", "B", "C", "D")) -> int:
    folder = tmp_path / "finte"
    folder.mkdir(parents=True)
    for name in names:
        (folder / f"{name}.CR3").write_bytes(b"x")
    window.library.auto_resume = False
    roll_id = window.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"),
                                      folder, "finte")
    window.library.reload_rolls(roll_id)
    return roll_id


@pytest.fixture
def fake_engine(monkeypatch):
    """Conversione finta: misure finte (con `errors` per fotogramma) e un export che segue i passi
    veri (frame_steps, con la chiamata `step` prima di ognuno), aspetta `delay` secondi per passo
    (`slow[(nome, passo)]` per uno solo) e scrive file piccoli ai passi di scrittura; o solleva
    l'errore di `fail[nome]`. `current` = (nome, passo) in corso; `calls` = fotogrammi iniziati.
    `hold[(nome, passo)]` = evento: il passo aspetta lì finché il test non lo libera (al massimo
    10 s), così un clic del test non dipende da quanto è veloce il PC."""
    state = SimpleNamespace(errors={}, fail={}, delay=0.0, slow={}, hold={}, calls=[], current=None)

    def measured(spec, data):
        frames = {f.name: SimpleNamespace(error=state.errors.get(f.name, "")) for f in spec.frames}
        return SimpleNamespace(frames=frames, scan_for=lambda frame: frame.name)

    def export(scan, settings, options, folder, stem, metadata=None, step=None):
        from camera_oscura.core.export.frame_export import STEP_WRITE, FrameExport, frame_steps, target_paths
        state.calls.append(scan)
        if scan in state.fail:
            raise state.fail[scan]
        paths = dict(zip(options.formats(), target_paths(folder, stem, options)))
        for name in frame_steps(options):
            if step is not None:
                step(name)
            state.current = (scan, name)
            if (scan, name) in state.hold:
                state.hold[scan, name].wait(10)
            else:
                time.sleep(state.slow.get((scan, name), state.delay))
            for fmt, path in paths.items():
                if STEP_WRITE[fmt] == name:
                    path.write_bytes(b"new")
        return FrameExport(tuple(paths.values()), 0.0, None)

    monkeypatch.setattr(export_job, "measured_from_dict", measured)
    monkeypatch.setattr(export_job, "export_frame", export)
    return state


def _dialog(window, roll_id, current="A", selected=("A",)):
    return ExportDialog(window, window.settings, "finte", window.catalog.frames(roll_id), current,
                        list(selected), "Kodak Gold 200 · ISO 200", "Kodak Gold 200")


def _click(widget):
    """Clic vero vicino al bordo sinistro (le caselle reagiscono solo su casella e testo)."""
    QTest.mouseClick(widget, Qt.LeftButton, pos=QPoint(8, widget.height() // 2))


def _card(d, fmt):
    """Clic vero sulla scheda del formato, lontano dal pallino (in basso a destra)."""
    card = d.formats.button(MAIN_FORMATS.index(fmt)).parentWidget()
    QTest.mouseClick(card, Qt.LeftButton, pos=card.rect().bottomRight() - QPoint(6, 4))


# --------------------------------------------------------------------------- finestra
def test_shortcut_opens_the_dialog(window, app, tmp_path, monkeypatch, errors):
    """Ctrl+Shift+E (menu File › Export…) apre la finestra sul rullino mostrato."""
    _fake_roll(window, tmp_path)
    opened = []
    monkeypatch.setattr(ExportDialog, "exec", lambda self: opened.append(self) or QDialog.Rejected)
    window.show()
    window.activateWindow()
    for _ in range(5):
        app.processEvents()
    QTest.keyClick(window.library.sheet, Qt.Key_E, Qt.ControlModifier | Qt.ShiftModifier)
    assert len(opened) == 1 and opened[0].names() == ["A"]
    assert window.actions["export"].isEnabled()


def test_no_roll_no_export(window, monkeypatch, errors):
    shown = []
    monkeypatch.setattr(dialog_module.QMessageBox, "information", lambda *a: shown.append(a[2]))
    monkeypatch.setattr("camera_oscura.ui.main_window.QMessageBox.information", lambda *a: shown.append(a[2]))
    window.export()
    assert shown and "Open a roll" in shown[0]


def test_roll_being_measured_is_refused(window, tmp_path, monkeypatch, errors):
    """ERRORE VOLUTO: rullino in misura → messaggio, nessuna finestra."""
    roll_id = _fake_roll(window, tmp_path)
    window.library.job = SimpleNamespace(roll_id=roll_id)
    shown = []
    monkeypatch.setattr("camera_oscura.ui.main_window.QMessageBox.information", lambda *a: shown.append(a[2]))
    monkeypatch.setattr(ExportDialog, "exec", lambda self: pytest.fail("non deve aprirsi"))
    window.export()
    window.library.job = None
    assert "being measured" in shown[0]


def test_choosing_formats_with_clicks(window, tmp_path, errors):
    roll_id = _fake_roll(window, tmp_path)
    d = _dialog(window, roll_id)
    d.show()
    _card(d, FORMAT_TIFF)
    assert d.main_format() == FORMAT_TIFF and d.also_jpeg.isEnabled() and not d.compress.isEnabled()
    _card(d, FORMAT_JPEG)
    assert not d.also_jpeg.isEnabled() and d.jpeg_options.isEnabled()
    assert d.options().formats() == (FORMAT_JPEG,)
    _card(d, FORMAT_DNG)
    _click(d.also_jpeg)  # tolto: niente JPEG, opzioni JPEG spente, lato lungo spento (DNG originale)
    assert d.options().formats() == (FORMAT_DNG,) and not d.jpeg_options.isEnabled()
    assert not d.long_side.isEnabled() and d.compress.isEnabled()
    _click(d.also_jpeg)
    assert d.options().formats() == (FORMAT_DNG, FORMAT_JPEG)


def test_scope_and_rejected(window, tmp_path, errors):
    """Gli scartati (X) restano fuori di partenza; il corrente si esporta sempre."""
    roll_id = _fake_roll(window, tmp_path)
    window.catalog.set_pick(roll_id, "B", PICK)
    window.catalog.set_pick(roll_id, "C", REJECT)
    d = _dialog(window, roll_id, current="C", selected=("A", "C"))
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_ROLL))
    assert d.names() == ["A", "B", "D"]
    _click(d.include_rejected)
    assert d.names() == ["A", "B", "C", "D"]
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_PICKED))
    assert d.names() == ["B"]
    d.scope.setCurrentIndex(0)  # corrente, anche se scartato
    assert d.names() == ["C"] and not d.include_rejected.isEnabled()


def test_counts_follow_rejected_frames(window, tmp_path, errors):
    """Ogni voce e il pulsante dicono quanti fotogrammi si esportano DAVVERO."""
    roll_id = _fake_roll(window, tmp_path, names=("A", "B", "C", "D", "E"))
    window.catalog.set_pick(roll_id, "B", PICK)
    window.catalog.set_pick(roll_id, "C", REJECT)
    window.catalog.set_pick(roll_id, "D", REJECT)
    window.catalog.set_pick(roll_id, "E", PICK)
    d = _dialog(window, roll_id, current="C", selected=("A", "C", "E"))
    d.set_folder(tmp_path)
    texts = lambda: [d.scope.itemText(i) for i in range(d.scope.count())]  # noqa: E731
    assert texts() == ["Current frame (1)", "Selected frames (2)", "Picked frames (P) (2)", "Whole roll (3)"]
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_ROLL))
    assert d.export_button.text() == "Export 3 frames"
    _click(d.include_rejected)
    assert texts() == ["Current frame (1)", "Selected frames (3)", "Picked frames (P) (2)", "Whole roll (5)"]
    assert d.export_button.text() == "Export 5 frames" and d.title.text() == "Export 5 frames"


def test_chosen_format_card_is_highlighted(window, tmp_path, errors):
    roll_id = _fake_roll(window, tmp_path)
    d = _dialog(window, roll_id)
    d.show()
    cards = [d.formats.button(i).parentWidget() for i in range(3)]
    _card(d, FORMAT_TIFF)
    assert [bool(c.property("selected")) for c in cards] == [False, True, False]
    image = cards[1].grab().toImage()
    inside = image.pixelColor(image.width() // 2, image.height() - 4)
    outside = cards[0].grab().toImage().pixelColor(image.width() // 2, image.height() - 4)
    assert inside != outside  # il fondo della scheda scelta cambia davvero, non solo il pallino


@pytest.mark.parametrize("template, error", [
    ("foto:1", "This name cannot be used"),
    ("a/b", "This name cannot be used"),
    ("CON", "This name cannot be used"),
    ("{nome}", "Unknown placeholder"),
    ("x" * 160, "too long"),
])
def test_bad_file_name(window, tmp_path, errors, template, error):
    """ERRORE VOLUTO: nome del file non valido → errore sotto il campo, Export spento."""
    roll_id = _fake_roll(window, tmp_path)
    d = _dialog(window, roll_id)
    d.set_folder(tmp_path)
    d.file_name.clear()
    QTest.keyClicks(d.file_name, template)
    assert error in d.file_name_error.text() and not d.export_button.isEnabled()
    d.file_name.setText("{name}")
    assert d.file_name_error.text() == "" and d.export_button.isEnabled()


@pytest.mark.parametrize("typed", ["", "   "])
def test_empty_file_name_keeps_scan_names(window, tmp_path, errors, typed):
    """Campo vuoto o di soli spazi: nessun errore, Export
    acceso, ogni file con il nome della sua scansione (DNG + JPEG)."""
    roll_id = _fake_roll(window, tmp_path)
    d = _dialog(window, roll_id, current="B", selected=("A", "B"))
    d.set_folder(tmp_path)
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_SELECTED))
    d.file_name.clear()
    QTest.keyClicks(d.file_name, typed)
    assert d.file_name_error.text() == "" and d.export_button.isEnabled()
    assert d.stems() == {"A": "A", "B": "B"}
    assert "First file: A (.dng, .jpg)" in d.file_name_preview.text()
    assert d.files_box.text().splitlines()[:3] == ["A.dng", "A.jpg", "B.dng"]
    assert "{name}" not in d.file_name.placeholderText()  # i segnaposto solo nel pallino ⓘ


def test_old_saved_name_template_becomes_empty(window, tmp_path, errors):
    """Un "{name}" da solo salvato nelle preferenze diventa un campo vuoto (stesso risultato)."""
    roll_id = _fake_roll(window, tmp_path)
    window.settings.setValue(KEY + "file_name", "{name}")
    d = _dialog(window, roll_id)
    assert d.file_name.text() == "" and d.stems() == {"A": "A"}
    d.set_folder(tmp_path)
    _click(d.export_button)
    assert window.settings.value(KEY + "file_name") == ""


def test_file_name_template(window, tmp_path, errors):
    roll_id = _fake_roll(window, tmp_path)
    d = _dialog(window, roll_id, current="B", selected=("A", "B"))
    d.set_folder(tmp_path)
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_ROLL))
    d.file_name.setText("{roll}_{n}_{name}")
    assert d.stems() == {"A": "finte_01_A", "B": "finte_02_B", "C": "finte_03_C", "D": "finte_04_D"}
    assert "First file: finte_01_A (.dng, .jpg)" in d.file_name_preview.text()
    d.file_name.setText("Lecce")  # più fotogrammi senza segnaposto: numero in coda
    assert d.stems() == {"A": "Lecce_01", "B": "Lecce_02", "C": "Lecce_03", "D": "Lecce_04"}
    d.scope.setCurrentIndex(0)  # un solo fotogramma: il nome intero
    assert d.stems() == {"B": "Lecce"}
    assert "First file: Lecce (.dng, .jpg)" in d.file_name_preview.text()
    d.file_name.setText("{name}")
    _click(d.export_button)
    assert d.result() == QDialog.Accepted
    window.settings.setValue(KEY + "file_name", "{roll}-{n}")
    assert _dialog(window, roll_id).file_name.text() == "{roll}-{n}"  # ricordato


def test_file_name_template_used_by_export(window, tmp_path, fake_engine, monkeypatch, errors):
    roll_id = _fake_roll(window, tmp_path / "rullino")
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: None)
    _export(window, roll_id, out, ["A", "B"], stems={"A": "Lecce_01", "B": "Lecce_02"})
    assert sorted(p.name for p in out.iterdir()) == ["Lecce_01.dng", "Lecce_01.jpg", "Lecce_02.dng",
                                                     "Lecce_02.jpg"]


def test_no_folder_no_export(window, tmp_path, errors):
    """ERRORE VOLUTO: nessuna cartella → Export spento, spiegazione in fondo."""
    roll_id = _fake_roll(window, tmp_path)
    d = _dialog(window, roll_id)
    assert not d.export_button.isEnabled() and "destination folder" in d.count_hint.text()
    d.set_folder(tmp_path)
    assert d.export_button.isEnabled()


def test_folder_deleted_or_not_writable(window, tmp_path, monkeypatch, errors):
    """ERRORE VOLUTO: cartella sparita o senza permessi → errore sotto la cartella, la finestra resta."""
    roll_id = _fake_roll(window, tmp_path)
    d = _dialog(window, roll_id)
    gone = tmp_path / "sparita"
    gone.mkdir()
    d.set_folder(gone)
    gone.rmdir()
    _click(d.export_button)
    assert d.result() != QDialog.Accepted and "does not exist" in d.folder_error.text()
    d.set_folder(tmp_path)
    monkeypatch.setattr(dialog_module, "writable_folder", lambda folder: "folder_not_writable")
    _click(d.export_button)
    assert d.result() != QDialog.Accepted and "cannot write" in d.folder_error.text()


@needs_builtin
def test_settings_are_remembered_and_bad_values_ignored(window, tmp_path, errors):
    roll_id = _fake_roll(window, tmp_path)
    d = _dialog(window, roll_id)
    d.set_folder(tmp_path)
    _card(d, FORMAT_TIFF)
    d.long_side.setCurrentIndex(2)
    _click(d.border.button(d._ids[BORDER_STANDARD]))
    _click(d.export_button)
    assert d.result() == QDialog.Accepted
    again = _dialog(window, roll_id)
    assert again.main_format() == FORMAT_TIFF and again.long_side.currentData() == 1080
    assert again.film_frame() is not None and again.folder == tmp_path
    # ERRORE VOLUTO: preferenze rovinate a mano (lato lungo non numerico, formato sconosciuto)
    for key, value in (("long_side", "lungo"), ("main_format", "png"), ("quality_custom", "x"),
                       ("border", "???"), ("scope", 7)):
        window.settings.setValue(KEY + key, value)
    third = _dialog(window, roll_id)
    assert third.long_side.currentData() is None and third.main_format() == FORMAT_DNG
    assert third.film_frame() is None


@pytest.mark.parametrize("content, message", [
    (b"\x89PNG\r\n\x1a\nrotto", "cannot be opened"),
    (None, "No large black area"),
])
def test_bad_custom_border(window, tmp_path, monkeypatch, errors, content, message):
    """ERRORE VOLUTO: cornice dell'utente non valida → errore sotto il campo, Export spento."""
    roll_id = _fake_roll(window, tmp_path)
    path = tmp_path / "cornice.png"
    if content is None:
        Image.new("RGB", (600, 400), (220, 220, 220)).save(path)
    else:
        path.write_bytes(content)
    monkeypatch.setattr(dialog_module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), ""))
    d = _dialog(window, roll_id)
    d.set_folder(tmp_path)
    _click(d.border.button(d._ids[BORDER_CUSTOM]))
    assert not d.export_button.isEnabled() and "Choose an image" in d.border_error.text()
    _click(d.border_file)
    assert message in d.border_error.text() and not d.export_button.isEnabled()


def _strip_file(path: Path, fmt=None) -> Path:
    """Cornice finta valida: nero, due file di fori chiari ai lati, zona nera x 70-530."""
    import numpy as np
    pixels = np.full((800, 600, 3), 8, np.uint8)
    for y in range(25, 760, 90):
        pixels[y:y + 40, 20:70] = 245
        pixels[y:y + 40, 530:580] = 245
    Image.fromarray(pixels).save(path, format=fmt)
    return path


def test_good_custom_border_with_preview(window, tmp_path, monkeypatch, errors):
    roll_id = _fake_roll(window, tmp_path)
    path = _strip_file(tmp_path / "cornice.png")
    monkeypatch.setattr(dialog_module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), ""))
    d = _dialog(window, roll_id)
    d.set_folder(tmp_path)
    d.show()
    _click(d.border.button(d._ids[BORDER_CUSTOM]))
    _click(d.border_file)
    assert d.border_error.text() == "" and d.export_button.isEnabled()
    assert d.preview.isVisible() and not d.preview.pixmap().isNull()
    assert d.options().film_frame.window[0] == 70


def test_photo_as_border_is_refused(window, tmp_path, monkeypatch, errors):
    """ERRORE VOLUTO: una foto con il fondo scuro scelta come cornice:
    errore chiaro sotto il campo, niente anteprima, Export spento finché non se ne sceglie un'altra."""
    import numpy as np
    roll_id = _fake_roll(window, tmp_path)
    photo = np.random.default_rng(1).integers(0, 255, (800, 600, 3), dtype=np.uint8)
    photo[450:] = 4
    bad = tmp_path / "foto.jpg"
    Image.fromarray(photo).save(bad)
    good = _strip_file(tmp_path / "cornice.png")
    chosen = [bad]
    monkeypatch.setattr(dialog_module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(chosen[0]), ""))
    d = _dialog(window, roll_id)
    d.set_folder(tmp_path)
    d.show()
    _click(d.border.button(d._ids[BORDER_CUSTOM]))
    _click(d.border_file)
    assert "does not look like a film strip" in d.border_error.text()
    assert not d.preview.isVisible() and not d.export_button.isEnabled()
    chosen[0] = good
    _click(d.border_file)
    assert d.border_error.text() == "" and d.export_button.isEnabled() and d.preview.isVisible()


def test_text_empty_by_default_with_film_as_hint(window, tmp_path, errors):
    """Testo vuoto di partenza; il nome della pellicola solo come suggerimento,
    mai scritto se l'utente non lo digita. Il carattere si sceglie tra quelli inclusi."""
    roll_id = _fake_roll(window, tmp_path)
    d = _dialog(window, roll_id)
    assert d.border_text.text() == "" and d.border_text.placeholderText() == "e.g. Kodak Gold 200"
    assert "shrinks to the holes" in d.border_text.toolTip()
    assert d.options().frame_text == ""
    assert [d.border_font.itemText(i) for i in range(d.border_font.count())] == [
        "Archivo Expanded Bold", "Saira Expanded Bold", "Michroma", "Chakra Petch Bold", "Oxanium Bold"]
    assert d.border_font.currentData() == "archivo"
    d.border_font.setCurrentIndex(2)
    d.set_folder(tmp_path)
    _click(d.export_button)
    assert _dialog(window, roll_id).border_font.currentData() == "michroma"  # ricordato


def test_film_strip_off_when_the_builtin_is_missing(window, tmp_path, monkeypatch, errors):
    """Cornice incorporata fuori da Git: "Film strip" spenta con la spiegazione, nessun errore;
    una scelta salvata "Film strip" torna a "None"."""
    roll_id = _fake_roll(window, tmp_path)
    window.settings.setValue(KEY + "border", BORDER_STANDARD)
    monkeypatch.setattr(dialog_module, "builtin_available", lambda: False)
    d = _dialog(window, roll_id)
    strip = d.border.button(d._ids[BORDER_STANDARD])
    assert not strip.isEnabled() and "not included" in strip.toolTip()
    assert d.film_frame() is None and d.options().film_frame is None


# --------------------------------------------------------------------------- export
def _export(window, roll_id, folder, names, fmt=FORMAT_DNG, also_jpeg=True, stems=None):
    from camera_oscura.core.export.frame_export import ExportOptions
    spec = window.catalog.roll_spec(roll_id)
    window.start_export(roll_id, spec, {}, names, ExportOptions(fmt, also_jpeg=also_jpeg), folder, stems)


def test_export_with_missing_scan_in_the_middle(window, tmp_path, fake_engine, monkeypatch, errors):
    """ERRORE VOLUTO: scansione mancante (scan_missing) a metà rullino → nel riepilogo, gli altri sì."""
    roll_id = _fake_roll(window, tmp_path)
    fake_engine.errors = {"B": "scan_missing"}
    fake_engine.fail = {"C": OSError("disco rotto")}
    summary = []
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: summary.append((text, problems)))
    out = tmp_path / "out"
    out.mkdir()
    _export(window, roll_id, out, ["A", "B", "C", "D"])
    assert sorted(p.name for p in out.iterdir()) == ["A.dng", "A.jpg", "D.dng", "D.jpg"]
    text, problems = summary[0]
    assert problems and "2 frames exported" in text and "B: the scan is missing" in text and "C: " in text
    assert window.export_job is None


def test_disk_full_stops_the_rest(window, tmp_path, fake_engine, monkeypatch, errors):
    """ERRORE VOLUTO: disco pieno simulato → si ferma, i successivi "non esportati"."""
    roll_id = _fake_roll(window, tmp_path)
    fake_engine.fail = {"B": OSError(errno.ENOSPC, "No space left on device")}
    summary = []
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: summary.append(text))
    _export(window, roll_id, tmp_path, ["A", "B", "C", "D"])
    assert fake_engine.calls == ["A", "B"]
    assert "B: the disk is full" in summary[0] and "2 frames not exported" in summary[0]


def _cancel_at(window, fake_engine, monkeypatch, frame, step, choice):
    """Clic vero su Annulla quando il motore finto è al passo (`frame`, `step`), che resta fermo lì
    finché la domanda non ha avuto risposta; la risposta è `choice` (CANCEL_NOW,
    CANCEL_AFTER_FRAME o None = continua). Niente attese fisse: in fondo alla suite completa il
    thread principale può fermarsi a lungo e il clic andrebbe perso."""
    held = fake_engine.hold[frame, step] = threading.Event()
    asked = []

    def ask(self):
        asked.append(1)
        held.set()  # il passo del motore finto riparte dopo la risposta
        return choice

    monkeypatch.setattr(dialog_module.ExportProgress, "ask_choice", ask)

    def poll():
        if asked:
            return
        if fake_engine.current == (frame, step) and window.export_progress is not None:
            _click(window.export_progress.cancel_button)  # se il clic va a vuoto, si riprova
        QTimer.singleShot(10, poll)

    QTimer.singleShot(10, poll)
    return asked


@pytest.mark.parametrize("step, kept", [
    ("convert_dng", []),             # prima di scrivere: nessun file
    ("write_dng", []),               # a metà fotogramma: il DNG scritto si cancella
    ("write_jpeg", []),              # alla fine dell'unico fotogramma: si cancella anche quello
])
def test_stop_and_delete_with_one_frame(window, tmp_path, fake_engine, monkeypatch, errors, step, kept):
    """Annulla con UN fotogramma e "Stop and delete": nessun file nuovo nella cartella
    (il file non si scrive lo stesso)."""
    roll_id = _fake_roll(window, tmp_path / "rullino")
    out = tmp_path / "out"
    out.mkdir()
    summary = []
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: summary.append(text))
    asked = _cancel_at(window, fake_engine, monkeypatch, "A", step, CANCEL_NOW)
    _export(window, roll_id, out, ["A"])
    assert asked == [1]
    assert sorted(p.name for p in out.iterdir()) == kept
    assert "Export stopped" in summary[0]


def test_stop_and_delete_between_frames(window, tmp_path, fake_engine, monkeypatch, errors):
    """Fra due fotogrammi: anche i file del primo, finito, si cancellano; il secondo non parte."""
    roll_id = _fake_roll(window, tmp_path / "rullino")
    out = tmp_path / "out"
    out.mkdir()
    summary = []
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: summary.append(text))
    _cancel_at(window, fake_engine, monkeypatch, "A", "write_jpeg", CANCEL_NOW)
    _export(window, roll_id, out, ["A", "B", "C"])
    assert list(out.iterdir()) == [] and fake_engine.calls == ["A"]
    assert "2 new files deleted, 3 frames not exported" in summary[0]


def test_finish_current_frame_then_stop(window, tmp_path, fake_engine, monkeypatch, errors):
    """"Finish the current frame": il fotogramma in corso si completa e resta, poi stop."""
    roll_id = _fake_roll(window, tmp_path / "rullino")
    out = tmp_path / "out"
    out.mkdir()
    summary = []
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: summary.append(text))
    _cancel_at(window, fake_engine, monkeypatch, "B", "write_dng", CANCEL_AFTER_FRAME)
    _export(window, roll_id, out, ["A", "B", "C", "D"])
    assert sorted(p.name for p in out.iterdir()) == ["A.dng", "A.jpg", "B.dng", "B.jpg"]
    assert fake_engine.calls == ["A", "B"]
    assert "Export stopped: 2 frames not exported" in summary[0]


def test_keep_exporting(window, tmp_path, fake_engine, monkeypatch, errors):
    """"Keep exporting": il lavoro era in pausa mentre si decideva, poi va avanti fino in fondo."""
    roll_id = _fake_roll(window, tmp_path / "rullino")
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: None)
    _cancel_at(window, fake_engine, monkeypatch, "A", "convert_dng", None)
    _export(window, roll_id, out, ["A", "B"])
    assert fake_engine.calls == ["A", "B"] and len(list(out.iterdir())) == 4


@pytest.mark.parametrize("existing_choice", ["replace", "keep_both"])
def test_stop_and_delete_never_touches_old_files(window, tmp_path, fake_engine, monkeypatch, errors,
                                                 existing_choice):
    """"Stop and delete" con file già presenti: un file sostituito resta (versione nuova) ed è
    nel riepilogo; con "Keep both" i vecchi restano intatti e i nuovi "(2)" si cancellano."""
    roll_id = _fake_roll(window, tmp_path / "rullino")
    out = tmp_path / "out"
    out.mkdir()
    (out / "A.dng").write_bytes(b"old")
    (out / "A.jpg").write_bytes(b"old")
    monkeypatch.setattr(window, "ask_existing", lambda count: existing_choice)
    summary = []
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: summary.append(text))
    _cancel_at(window, fake_engine, monkeypatch, "B", "write_dng", CANCEL_NOW)
    _export(window, roll_id, out, ["A", "B"])
    names = sorted(p.name for p in out.iterdir())
    assert names == ["A.dng", "A.jpg"]
    if existing_choice == "replace":
        assert (out / "A.dng").read_bytes() == b"new"
        assert "Replaced (the old files are gone): A.dng, A.jpg" in summary[0]
    else:
        assert (out / "A.dng").read_bytes() == b"old" and "Replaced" not in summary[0]


def test_progress_bar_moves_by_steps(window, tmp_path, fake_engine, monkeypatch, errors):
    """La barra avanza per passi (conversione e scritture) e mostra fotogramma e passo."""
    roll_id = _fake_roll(window, tmp_path / "rullino")
    out = tmp_path / "out"
    out.mkdir()
    fake_engine.delay = 0.05
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: None)
    seen = []

    def watch():
        progress = window.export_progress
        if progress is not None:
            seen.append((progress.bar.value(), progress.bar.maximum(), progress.label.text(),
                         progress.step_label.text()))
            QTimer.singleShot(15, watch)

    QTimer.singleShot(5, watch)
    _export(window, roll_id, out, ["A", "B"])
    values = [v for v, *_ in seen]
    assert seen and seen[0][1] == 8  # 2 fotogrammi x (converti DNG, scrivi DNG, converti, scrivi JPEG)
    assert values == sorted(values) and len(set(values)) >= 4
    assert any("Frame 2 of 2 · B" in label for _, _, label, _ in seen)
    assert any(step == "Writing the JPEG" for *_, step in seen)


@pytest.mark.parametrize("choice, expected", [
    ("keep_both", ["A (2).dng", "A (2).jpg", "A.dng", "A.jpg", "B.dng", "B.jpg"]),
    ("skip", ["A.dng", "A.jpg", "B.dng", "B.jpg"]),
    ("replace", ["A.dng", "A.jpg", "B.dng", "B.jpg"]),
])
def test_existing_files_are_never_overwritten_silently(window, tmp_path, fake_engine, monkeypatch, errors,
                                                       choice, expected):
    roll_id = _fake_roll(window, tmp_path)
    (tmp_path / "A.dng").write_bytes(b"old")
    (tmp_path / "A.jpg").write_bytes(b"old")
    asked = []
    monkeypatch.setattr(window, "ask_existing", lambda count: asked.append(count) or choice)
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: None)
    _export(window, roll_id, tmp_path, ["A", "B"])
    assert asked == [1]
    names = sorted(p.name for p in tmp_path.iterdir() if p.suffix in (".dng", ".jpg"))
    assert names == expected
    old = (tmp_path / "A.dng").read_bytes()
    assert old == (b"new" if choice == "replace" else b"old")


def test_existing_files_cancel_writes_nothing(window, tmp_path, fake_engine, monkeypatch, errors):
    roll_id = _fake_roll(window, tmp_path)
    (tmp_path / "A.jpg").write_bytes(b"old")
    monkeypatch.setattr(window, "ask_existing", lambda count: None)
    _export(window, roll_id, tmp_path, ["A", "B"])
    assert fake_engine.calls == [] and window.export_job is None


def test_bad_frame_settings_go_in_the_summary(window, tmp_path, fake_engine, monkeypatch, errors):
    roll_id = _fake_roll(window, tmp_path)
    window.catalog._db.execute("UPDATE frames SET settings = '{rotto' WHERE name = 'A'")
    summary = []
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: summary.append(text))
    _export(window, roll_id, tmp_path, ["A", "B"])
    assert fake_engine.calls == ["B"] and "A: its settings cannot be read" in summary[0]


# --------------------------------------------------------------------------- scansioni vere
@needs_roll
@needs_builtin
@pytest.mark.slow
@pytest.mark.modal_limit(120)  # avanzamento aperto per tutta l'esportazione vera
def test_real_export_matches_the_roll_command(window, app, tmp_path, monkeypatch, errors):
    """JPEG della finestra identico al byte a quello del comando del rullino (stesso rullino,
    stesse impostazioni); DNG uguale; con la cornice la foto c'è identica, intera e centrata."""
    folder = tmp_path / "scansioni"
    folder.mkdir()
    for name in ("scan_06.CR3", "scan_03.CR3"):
        shutil.copy2(ROLL / name, folder / name)
    data = import_roll_data(folder, [ImportSession(folder, folder / "scan_06.CR3")], "kodak-gold-200")
    roll_id = window.add_imported_roll(data, folder, "prova", confirm=False)
    assert _wait(app, lambda: window.library.job is None, 180)
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: None)

    from camera_oscura.core.export.film_frame import builtin_film_frame
    from camera_oscura.core.export.frame_export import ExportOptions
    spec = window.catalog.roll_spec(roll_id)
    measures = window.catalog.thumbnails.measures(roll_id)
    ui_out = tmp_path / "ui"
    ui_out.mkdir()
    window.start_export(roll_id, spec, measures, ["scan_03"],
                        ExportOptions(FORMAT_DNG, also_jpeg=True, long_side=1080), ui_out)
    roll_file = folder / "rullino.json"  # percorsi del rullino relativi alla sua cartella
    roll_file.write_text(json.dumps(window.catalog.roll_data(roll_id)), encoding="utf-8")
    cli_out = tmp_path / "cli"
    assert cli.main(["convert", "--roll", str(roll_file), "--out", str(cli_out), "--long-side", "1080"]) == 0
    assert (ui_out / "scan_03.jpg").read_bytes() == (cli_out / "scan_03.jpg").read_bytes()
    assert (ui_out / "scan_03.dng").read_bytes() == (cli_out / "scan_03.dng").read_bytes()

    framed = tmp_path / "framed"
    framed.mkdir()
    window.start_export(roll_id, spec, measures, ["scan_03"],
                        ExportOptions(FORMAT_JPEG, film_frame=builtin_film_frame(), frame_text="Gold 200"), framed)
    plain = tmp_path / "plain"
    plain.mkdir()
    window.start_export(roll_id, spec, measures, ["scan_03"], ExportOptions(FORMAT_JPEG), plain)
    with Image.open(framed / "scan_03.jpg") as a, Image.open(plain / "scan_03.jpg") as b:
        assert a.width > b.width and a.height > b.height
        assert abs(a.width / a.height - b.width / b.height) > 0.01  # la cornice ha le sue proporzioni


def test_stop_and_delete_too_late_is_said_in_the_summary(window, tmp_path, fake_engine, monkeypatch, errors):
    """"Stop and delete" scelto quando l'export era già finito non cancella
    nulla, e il riepilogo lo dice (la scelta non sparisce in silenzio)."""
    roll_id = _fake_roll(window, tmp_path / "rullino")
    out = tmp_path / "out"
    out.mkdir()
    summary = []
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: summary.append(text))

    def late_exec(progress):
        progress.job.wait()  # il lavoro è già finito...
        progress.job.cancel(CANCEL_NOW)  # ...quando arriva la scelta
        return QDialog.Accepted

    monkeypatch.setattr(dialog_module.ExportProgress, "exec", late_exec)
    _export(window, roll_id, out, ["A"])
    assert sorted(p.name for p in out.iterdir()) == ["A.dng", "A.jpg"]
    assert "already finished when you chose to stop: nothing was deleted" in summary[0]


def test_preview_uses_a_small_copy_of_the_frame(window, tmp_path, monkeypatch, errors):
    """A ogni lettera del testo l'anteprima non rifà la cornice a piena misura."""
    roll_id = _fake_roll(window, tmp_path)
    path = _strip_file(tmp_path / "cornice.png")
    big = Image.open(path).resize((1200, 1600))
    big.save(path)
    monkeypatch.setattr(dialog_module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), ""))
    d = _dialog(window, roll_id)
    d.show()
    _click(d.border.button(d._ids[BORDER_CUSTOM]))
    _click(d.border_file)
    (original, small), = d._small_frames.values()
    assert original is d.custom_frame and max(small.pixels.shape[:2]) == 1000



def test_long_side_menu_keeps_its_width(window, tmp_path, errors):
    """Il menu "Long side" ha la stessa larghezza con DNG, TIFF e JPEG, avanti e indietro;
    la nota sul DNG compare solo con il DNG."""
    roll_id = _fake_roll(window, tmp_path)
    d = _dialog(window, roll_id)
    d.show()
    widths, notes = [], []
    for fmt in (FORMAT_DNG, FORMAT_TIFF, FORMAT_JPEG, FORMAT_TIFF, FORMAT_DNG, FORMAT_JPEG, FORMAT_DNG):
        _card(d, fmt)
        QApplication.processEvents()
        widths.append(d.long_side.width())
        notes.append(d.long_side_note.isVisible())
    assert len(set(widths)) == 1
    assert notes == [True, False, False, False, True, False, True]


def test_preview_navigates_the_batch(window, tmp_path, monkeypatch, errors):
    """UNA anteprima alla volta, ogni foto nel suo verso,
    frecce ai lati (e ← → con il focus sull'anteprima), "2 / 4 · nome.jpg"; si compone solo la
    foto mostrata, la mostrata e la precedente restano pronte; nessuna scritta "vertical".
    ERRORI VOLUTI: fotogramma senza miniatura (foto finta orizzontale), miniatura rovinata,
    frecce oltre la prima e l'ultima foto."""
    roll_id = _fake_roll(window, tmp_path)
    thumbs = tmp_path / "miniature"
    thumbs.mkdir()
    for name, size in {"A": (300, 200), "B": (200, 300), "C": (200, 300)}.items():
        Image.new("RGB", size, (90, 120, 150)).save(thumbs / f"{name}.jpg")
    (thumbs / "D.jpg").write_bytes(b"non un jpeg")
    path = _strip_file(tmp_path / "cornice.png")
    monkeypatch.setattr(dialog_module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), ""))
    calls = []
    real = dialog_module.apply_film_frame
    monkeypatch.setattr(dialog_module, "apply_film_frame", lambda *a, **k: calls.append(1) or real(*a, **k))
    d = ExportDialog(window, window.settings, "finte", window.catalog.frames(roll_id), "A", ["B", "D"],
                     thumbnail_of=lambda name: thumbs / f"{name}.jpg")
    d.show()
    _click(d.border.button(d._ids[BORDER_CUSTOM]))
    _click(d.border_file)
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_ROLL))
    assert not hasattr(d, "vertical_note")
    assert d.preview_prev.isVisible() and d.preview_next.isVisible()
    assert not d.preview_prev.isEnabled() and d.preview_next.isEnabled()  # alla prima
    assert d.preview_info.text() == "1 / 4  ·  A.jpg"
    assert d.preview.pixmap().width() > d.preview.pixmap().height()  # A è orizzontale
    composed = len(calls)
    _click(d.preview_prev)  # oltre la prima: resta lì, niente da comporre
    assert d.preview_index == 0 and len(calls) == composed
    _click(d.preview_next)
    assert d.preview_info.text() == "2 / 4  ·  B.jpg" and len(calls) <= composed + 1
    assert d.preview.pixmap().height() > d.preview.pixmap().width()  # B è verticale
    composed = len(calls)
    _click(d.preview_next)  # C: una composizione, solo quella mostrata
    assert d.preview_info.text() == "3 / 4  ·  C.jpg" and len(calls) == composed + 1
    _click(d.preview_prev)  # indietro: la precedente è pronta, nessuna composizione
    assert d.preview_index == 1 and len(calls) == composed + 1
    d.preview.setFocus()
    for _ in range(5):  # tasti, anche oltre l'ultima
        QTest.keyClick(d.preview, Qt.Key_Right)
    assert d.preview_index == 3 and d.preview_info.text() == "4 / 4  ·  D.jpg"
    assert d.preview_prev.isEnabled() and not d.preview_next.isEnabled()  # all'ultima
    assert d.preview.pixmap().width() > d.preview.pixmap().height()  # D rovinata: foto finta orizzontale
    d.file_name.setText("Lecce")
    assert d.preview_info.text() == "4 / 4  ·  Lecce_04.jpg"  # il nome vero del file
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_SELECTED))  # lotto cambiato: si riparte dalla prima
    assert d.preview_index == 0 and d.preview_info.text() == "1 / 2  ·  Lecce_01.jpg"
    before = len(calls)
    d.include_rejected.setChecked(True)  # nulla di visibile cambia: nessuna composizione
    d.also_jpeg.setChecked(False)  # niente JPEG: niente anteprima né frecce
    assert not d.preview.isVisible() and not d.preview_next.isVisible()
    d.also_jpeg.setChecked(True)
    assert len(calls) == before
    _click(d.border.button(d._ids[BORDER_NONE]))  # nessun bordo: la foto da sola, 2:3
    assert len(calls) == before and d.preview.isVisible()
    assert abs(d.preview.pixmap().width() / d.preview.pixmap().height() - 2 / 3) < 0.02
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_CURRENT))  # una foto: niente frecce
    assert not d.preview_prev.isVisible() and not d.preview_next.isVisible()
    assert d.preview_info.text() == "Lecce.jpg"
    d.reject()


@pytest.mark.parametrize("count", [0, 1, 2, 36])
def test_preview_navigation_sizes(window, tmp_path, errors, count):
    """ERRORE VOLUTO: lotti di 0, 1, 2 e 36 foto, orizzontali e verticali alternate."""
    names = [f"F{i:02d}" for i in range(count)]
    if count:
        roll_id = _fake_roll(window, tmp_path, names=tuple(names))
        frames = window.catalog.frames(roll_id)
    else:
        frames = []
    thumbs = tmp_path / "miniature"
    thumbs.mkdir()
    for i, name in enumerate(names):
        Image.new("RGB", (60, 40) if i % 2 == 0 else (40, 60), (90, 120, 150)).save(thumbs / f"{name}.jpg")
    d = ExportDialog(window, window.settings, "finte", frames, names[0] if names else None, names,
                     thumbnail_of=lambda name: thumbs / f"{name}.jpg")
    d.show()
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_ROLL))
    several = count > 1
    assert d.preview_prev.isVisible() == several and d.preview_next.isVisible() == several
    for step in range(count):
        pixmap = d.preview.pixmap()
        assert (pixmap.width() > pixmap.height()) == (step % 2 == 0), step  # ogni foto nel suo verso
        if several:
            assert d.preview_info.text().startswith(f"{step + 1} / {count}")
        _click(d.preview_next)
    if count:
        assert d.preview_index == count - 1 and not d.preview_next.isEnabled()
    else:
        assert d.preview_info.text() == ""
    d.reject()


# --------------------------------------------------------------------------- formati non 35 mm
def test_custom_border_shape_warning_visible(window, tmp_path, monkeypatch, errors):
    """La cornice dell'utente resta com'è; se qualche foto del lotto ha proporzioni
    diverse dalla sua zona nera (quadrato) compare un avviso VISIBILE (non un suggerimento),
    che sparisce con le sole foto 3:2 o con la cornice incorporata. ERRORE VOLUTO: una foto
    panoramica assurda (10:1) nell'anteprima non manda in errore la finestra."""
    import numpy as np
    roll_id = _fake_roll(window, tmp_path)
    shapes = {"A": (230, 400), "B": (300, 300), "C": (100, 1000), "D": (400, 230)}  # A e D come la zona nera
    thumbs = {}
    for name, (h, w) in shapes.items():
        thumbs[name] = tmp_path / f"{name}.jpg"
        Image.fromarray(np.full((h, w, 3), 120, np.uint8)).save(thumbs[name])
    path = _strip_file(tmp_path / "cornice.png")  # zona nera 460 x 800: verticale 1,74
    monkeypatch.setattr(dialog_module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), ""))
    d = ExportDialog(window, window.settings, "finte", window.catalog.frames(roll_id), "A", ["A"],
                     "", "", thumbnail_of=thumbs.get)
    d.set_folder(tmp_path)
    d.show()
    _click(d.border.button(d._ids[BORDER_CUSTOM]))
    _click(d.border_file)
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_ROLL))
    assert d.border_shape_warning.isVisible()  # B quadrata, C panoramica
    assert "different shape" in d.border_shape_warning.findChild(QLabel, "warnText").text()
    d.preview_index = 2  # la panoramica 10:1 nell'anteprima
    d.show_preview(2)
    d.scope.setCurrentIndex(SCOPES.index(SCOPE_CURRENT))  # solo A, proporzioni della zona nera
    assert not d.border_shape_warning.isVisible()
    if d.builtin_ok:
        d.scope.setCurrentIndex(SCOPES.index(SCOPE_ROLL))
        _click(d.border.button(d._ids[BORDER_STANDARD]))
        assert not d.border_shape_warning.isVisible()  # la incorporata si adatta da sola


def test_absurd_photo_with_border_in_the_summary(window, tmp_path, monkeypatch, errors):
    """ERRORE VOLUTO: la cornice rifiuta una foto 10:1 → nel riepilogo un testo semplice, mai il
    codice interno; un errore sconosciuto dà un testo generico."""
    from camera_oscura.core.export.film_frame import FilmFrameError, ERR_BAD_ASPECT
    text = window.export_error_text(FilmFrameError(ERR_BAD_ASPECT, "").code)
    assert "frame_" not in text and "border" in text
    assert window.export_error_text("qualcosa_di_nuovo") == "it could not be exported"
