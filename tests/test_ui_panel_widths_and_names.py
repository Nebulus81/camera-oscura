"""Pannelli laterali mai
tagliati alla larghezza minima, barra dei filtri della Libreria compatta e ferma, avvisi del
nome del rullino sotto il campo, nome vuoto rifiutato (Importa e Rinomina), focale a un
decimale. Errori voluti. Piattaforma offscreen, nessun file vero."""

from __future__ import annotations

import sys

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow
from test_ui_frame_data import ROLL_DATA, _open, _own
from test_ui_develop import _fake_roll, _shown, _wait, app, errors, window  # noqa: F401


# --------------------------------------------------------------------------- 1. pannelli al minimo
def _outside(panel) -> list[str]:
    """Gli elementi visibili del contenuto che escono dal bordo destro dello spazio visibile."""
    viewport, content = panel.scroll.viewport(), panel.scroll.widget()
    out = []
    for widget in [content] + content.findChildren(QWidget):
        if widget.isVisibleTo(content) and widget.width() > 0:
            right = widget.mapTo(viewport, QPoint(widget.width(), 0)).x()
            if right > viewport.width():
                out.append(f"{type(widget).__name__} {widget.objectName()} {right} > {viewport.width()}")
    return out


def _to_minimum(app, page) -> None:
    for index in (0, 2):  # ERRORE VOLUTO: trascinati molto sotto il minimo
        sizes = page.splitter.sizes()
        sizes[1] += sizes[index] - 10
        sizes[index] = 10
        page.splitter.setSizes(sizes)
        app.processEvents()


def _check_panels(app, window, label: str) -> None:
    for module in (DEVELOP, LIBRARY):
        window.switch_module(module)
        page = window.develop if module == DEVELOP else window.library
        _to_minimum(app, page)
        for panel in (page.left_panel, page.right_panel):
            assert panel.width() == panel.minimumWidth(), (label, panel.key)
            assert not _outside(panel), (label, panel.key, _outside(panel))


def test_side_panels_at_minimum_cut_nothing_first_and_second_window(app, tmp_path, errors):
    """Prima e seconda finestra, finestra strettissima, tema scuro e chiaro."""
    windows = []
    try:
        for number in (1, 2):
            window = MainWindow(QSettings(str(tmp_path / f"prefs{number}.ini"), QSettings.IniFormat))
            windows.append(window)
            folder = tmp_path / f"w{number}"
            folder.mkdir()
            _open(app, window, folder)
            window.resize(window.minimumSize())  # ERRORE VOLUTO: la finestra più stretta possibile
            _shown(app, window)
            for theme in ("camera_oscura", "tavolo_luminoso"):
                window.set_theme(theme)
                app.processEvents()
                _check_panels(app, window, f"finestra {number}, {theme}")
    finally:
        for window in windows:
            window.close()
            window.deleteLater()


def test_panel_minimum_follows_content_that_grows_after_showing(app, window, tmp_path, errors):
    """La causa vera: nella prima finestra le voci segmentate si rimisurano DOPO la comparsa del
    pannello e il contenuto cresceva senza che il minimo del pannello lo seguisse (al minimo
    tagliati "B", "WHITES", le luci, "Vivido"). Qui una voce cresce a pannello già mostrato."""
    _open(app, window, tmp_path)
    window.resize(1600, 900)
    _shown(app, window)
    page = window.develop
    _to_minimum(app, page)
    panel = page.right_panel
    before = panel.minimumWidth()
    from camera_oscura.ui.widgets.segments import _measure
    content = panel.scroll.widget()
    buttons = [w for w in content.findChildren(QWidget, "segment") if w.isVisibleTo(content)]
    assert [b.text() for b in buttons] == ["Neutro", "Standard", "Vivido"]
    buttons[2].setText("Vivido più largo")  # la stessa rimisura tardiva delle voci, ma più larga
    _measure(buttons)
    app.processEvents()
    _to_minimum(app, page)
    assert panel.minimumWidth() > before
    assert not _outside(panel), _outside(panel)


# --------------------------------------------------------------------------- 2. barra dei filtri
def _library(app, window, tmp_path, width: int):
    _fake_roll(window, tmp_path)
    window.resize(width, 900)
    _shown(app, window)
    window.switch_module(LIBRARY)
    _wait(app, lambda: False, 0.3)
    return window.library


def _shape(app, lib):
    _wait(app, lambda: False, 0.15)
    for _ in range(10):  # su una macchina lenta 0,15 s sono un solo giro: la disposizione arriva al dopo
        app.processEvents()
    seg = lib.filters.button(0).parentWidget()
    picker = lib.window().roll_picker
    return (seg.geometry().getRect(), [b.width() for b in lib.filters.buttons()],
            picker.mapTo(lib.libbar, picker.rect().center()).x(), picker.mapTo(lib.libbar, QPoint(0, 0)).x())


def test_filters_compact_each_as_wide_as_its_text(app, window, tmp_path, errors):
    lib = _library(app, window, tmp_path, 1900)
    widths = [b.width() for b in lib.filters.buttons()]
    margins = {b.width() - b.fontMetrics().horizontalAdvance(reserve)
               for b, (_n, _f, reserve) in zip(lib.filters.buttons(), lib._filter_texts)}
    assert len(set(widths)) > 1  # non tutti larghi come il più largo
    # lo stesso margine attorno a ogni scritta (sul Mac l'arrotondamento può dare 1 punto)
    assert max(margins) - min(margins) <= (1 if sys.platform == "darwin" else 0), margins
    for button in lib.filters.buttons():
        assert button.width() >= button.fontMetrics().horizontalAdvance(button.text())


@pytest.mark.parametrize("width", [1900, 1600, 1300])
def test_filters_do_not_move_with_counts(app, window, tmp_path, errors, monkeypatch, width):
    """ERRORE VOLUTO: conteggi a 0, a 1, a 2 cifre e a 3 cifre: cornice e menu fermi."""
    lib = _library(app, window, tmp_path, width)
    shapes = []
    for counts in ([0] * 5, [1, 1, 0, 1, 0], [36, 12, 3, 32, 7], [999, 999, 999, 999, 999], [0] * 5):
        monkeypatch.setattr(lib, "_counts", lambda visible=False, c=counts: list(c))
        lib._update_summary()
        shapes.append(_shape(app, lib))
        if counts[3] == 999:
            assert lib.filters.button(3).text() in ("With warnings 999", "Warnings")
    assert all(shape == shapes[0] for shape in shapes), shapes


@pytest.mark.parametrize("width", range(1300, 2101, 50))
def test_roll_menu_does_not_jump_with_the_name(app, window, tmp_path, errors, width):
    """ERRORE VOLUTO: catalogo con un nome corto e uno di 40 caratteri; passando dall'uno
    all'altro i filtri restano fermi e il menu resta al centro (finestra larga) o con il bordo
    sinistro accanto ai filtri (finestra stretta), mai l'uno o l'altro a seconda del nome.
    La scelta non usa la misura del nome precedente (Qt la aggiorna di un solo livello)."""
    from camera_oscura.core.roll_batch import ImportSession, import_roll_data
    lib = _library(app, window, tmp_path, width)
    short_id = lib.roll_id
    window.catalog.rename_roll(short_id, "R")
    folder = tmp_path / "finte"
    long_id = window.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"),
                                      folder, "Un rullino dal nome lungo quaranta car.")
    lib.reload_rolls(short_id)
    window.develop.reload_rolls()  # come nell'app: il menu con i nomi nuovi
    shapes = []
    for roll_id in (short_id, long_id, short_id):
        lib.select_roll(roll_id)
        assert lib.roll_id == roll_id
        shapes.append(_shape(app, lib))
    centres, lefts = [s[2] for s in shapes], [s[3] for s in shapes]
    assert max(centres) - min(centres) <= 1 or len(set(lefts)) == 1, (centres, lefts)
    assert all(s[:2] == shapes[0][:2] for s in shapes), shapes


# --------------------------------------------------------------------------- 3-4. nome del rullino
def _below(field) -> bool:
    edit, error = field.edit, field.error
    return error.isVisibleTo(field) and error.mapTo(field, QPoint(0, 0)).y() >= edit.mapTo(field, QPoint(0, edit.height())).y()


def test_import_name_counter_and_limit_warning_below_the_field(app, window, errors):
    from camera_oscura.ui.dialogs.import_roll import ImportDialog
    dialog = ImportDialog(window)
    dialog.resize(900, 560)  # la misura minima della finestra
    dialog.show()
    app.processEvents()
    field, edit = dialog.name_field, dialog.name_edit
    edit.setText("Lecce")
    assert dialog.name_count.text() == "5/40" and dialog.name_count.objectName() == "hint"
    assert not field.error.isVisibleTo(field)
    edit.setText("x" * 39)
    assert dialog.name_count.text() == "39/40" and not field.error.isVisibleTo(field)
    edit.clear()
    QTest.keyClicks(edit, "y" * 41)  # ERRORE VOLUTO: 41 caratteri scritti
    assert edit.text() == "y" * 40 and dialog.name_count.text() == "40/40"
    assert dialog.name_count.objectName() == "nameCountFull"  # ambra
    app.processEvents()
    assert _below(field) and "40" in field.error.text() and field.error.objectName() == "fieldError"
    QApplication.clipboard().setText("Rullino " * 25)  # ERRORE VOLUTO: 200 caratteri incollati
    edit.clear()
    edit.paste()
    app.processEvents()
    assert len(edit.text()) == 40 and dialog.name_count.text() == "40/40" and _below(field)
    count = dialog.name_count
    assert count.width() >= count.fontMetrics().horizontalAdvance(count.text())
    assert count.mapTo(dialog, QPoint(count.width(), 0)).x() <= dialog.width()
    dialog.close()


@pytest.mark.parametrize("typed", ["", "   ", "\t", " \t  ", "\n"])
def test_import_refuses_an_empty_name(app, window, errors, typed):
    from camera_oscura.ui.dialogs.import_roll import ImportDialog
    dialog = ImportDialog(window)
    dialog.show()
    dialog.name_edit.setText(typed)  # ERRORE VOLUTO: vuoto, spazi, tab, a capo
    dialog.accept()
    app.processEvents()
    assert dialog.isVisible() and dialog.result() != QDialog.Accepted
    assert _below(dialog.name_field) and "empty" in dialog.name_field.error.text()
    dialog.name_edit.setText("  Lecce 2026  ")
    assert not dialog.name_field.error.isVisibleTo(dialog.name_field)
    dialog.accept()
    assert dialog.result() == QDialog.Accepted and dialog.roll_name == "Lecce 2026"


def _drive_rename(steps):
    """La finestra VERA della Rinomina: `steps(dialog)` a finestra aperta."""
    from camera_oscura.ui.widgets.name_field import RenameDialog

    def run():
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, RenameDialog):
            QTimer.singleShot(10, run)
            return
        steps(dialog)
    QTimer.singleShot(30, run)


@pytest.mark.parametrize("typed", ["", "   ", "\t \t"])
def test_rename_with_an_empty_name_stays_open_with_an_error(app, window, tmp_path, errors, typed):
    roll_id = _fake_roll(window, tmp_path)
    seen = {}

    def steps(dialog):
        edit = dialog.field.edit
        edit.setText(typed)  # ERRORE VOLUTO (setText: un Tab cliccato sposterebbe il focus)
        QTest.keyClick(edit, Qt.Key_Return)  # OK: la finestra resta aperta
        app.processEvents()
        seen["open"] = dialog.isVisible()
        seen["error"] = dialog.field.error.text() if _below(dialog.field) else ""
        QTest.keyClick(edit, Qt.Key_Escape)  # Annulla
    _drive_rename(steps)
    assert not window.library.rename_current_roll()
    assert seen["open"] and "empty" in seen["error"]
    assert next(r.name for r in window.catalog.rolls() if r.id == roll_id) == "finte"


def test_rename_counter_limit_and_trimmed_name(app, window, tmp_path, errors):
    roll_id = _fake_roll(window, tmp_path)
    seen = {}

    def steps(dialog):
        field = dialog.field
        field.edit.clear()
        QTest.keyClicks(field.edit, "z" * 41)  # ERRORE VOLUTO: 41 caratteri
        seen["count"], seen["kind"], seen["below"] = field.count.text(), field.count.objectName(), _below(field)
        field.edit.setText("   Lago 2026   ")
        QTest.keyClick(field.edit, Qt.Key_Return)
    _drive_rename(steps)
    assert window.library.rename_current_roll()
    assert seen == {"count": "40/40", "kind": "nameCountFull", "below": True}
    assert next(r.name for r in window.catalog.rolls() if r.id == roll_id) == "Lago 2026"


# --------------------------------------------------------------------------- 5. focale
@pytest.mark.parametrize("text, saved", [("24", 24.0), ("10,5", 10.5), ("10.5", 10.5), ("85 mm", 85.0),
                                         ("4,0 mm", 4.0)])
def test_focal_length_one_decimal_accepted(app, window, tmp_path, errors, text, saved):
    roll_id, panel = _open(app, window, tmp_path)
    edit = panel.edits["focal_length"]
    edit.setText(text)
    edit.editingFinished.emit()
    assert _own(window, roll_id) == {"focal_length": saved}
    window.develop._refresh_panels()  # rilette dal catalogo
    app.processEvents()
    assert ",0" not in edit.text() and ".0 " not in edit.text()


@pytest.mark.parametrize("text, words", [("24,37", "one decimal"), ("10,55", "one decimal"),
                                         ("0,5", "from 4 to 2000"), ("10.", "one decimal")])
def test_focal_length_too_many_decimals_refused(app, window, tmp_path, errors, text, words):
    roll_id, panel = _open(app, window, tmp_path)
    edit = panel.edits["focal_length"]
    edit.setText(text)  # ERRORE VOLUTO
    edit.editingFinished.emit()
    assert _own(window, roll_id) == {}
    assert panel.errors["focal_length"].isVisibleTo(panel) and words in panel.errors["focal_length"].text()


def test_focal_length_saved_with_more_decimals_is_rounded_on_opening(app, window, tmp_path, errors):
    from camera_oscura.core.export.metadata import frame_metadata_from_dict, metadata_from_dict
    roll_id = _fake_roll(window, tmp_path)
    window.catalog.set_roll_metadata(roll_id, {**ROLL_DATA, "focal_length": 24.37})  # salvato prima
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    assert window.develop.roll_panel.edits["focal_length"].text() == "24.4 mm"
    checked = metadata_from_dict({**ROLL_DATA, "focal_length": 24.37}, "kodak-gold-200")
    assert checked.focal_length == 24.4 and checked.camera == ROLL_DATA.get("camera")
    assert frame_metadata_from_dict({"focal_length": 85.04, "place": "Lecce"}) == {"focal_length": 85.0,
                                                                                   "place": "Lecce"}
    assert window.catalog.roll_data(roll_id)["metadata"]["focal_length"] == 24.37  # nulla riscritto
