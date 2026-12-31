"""Zoom come Lightroom
Classic (livelli sempre attivi, anche sotto "Fit"), F che alterna l'anteprima a tutto schermo,
zoom e scorciatoie dentro di essa, animazione del pannellino più rapida, menu "Roll" e barra dei
filtri della Libreria, limite del nome del rullino, focale minima 4 mm. Errori
voluti. Piattaforma offscreen, nessun file vero (scansioni finte)."""

from __future__ import annotations

import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from camera_oscura.ui import motion
from camera_oscura.ui.develop.preview import ZOOM_LEVELS, zoom_label
from test_ui_frame_data import _open
from test_ui_zoom_and_plate import _image, _wheel
from test_ui_develop import app, errors, window  # noqa: F401


# --------------------------------------------------------------------------- 1. zoom
def test_zoom_levels_are_those_of_lightroom_and_never_disabled(app, window, tmp_path, errors):
    _open(app, window, tmp_path)
    develop, preview = window.develop, window.develop.preview
    assert [zoom_label(x) for x in ZOOM_LEVELS] == [
        "6%", "12%", "25%", "33%", "50%", "66%", "100%", "200%", "300%", "400%", "800%", "1600%"]
    texts = [a.text() for a in develop.zoom_menu.actions()]
    assert texts == ["Fit"] + [zoom_label(x) for x in ZOOM_LEVELS]
    for size in ((6000, 4000), (800, 500), (300, 200)):  # anteprime grandi, piccole, minuscole
        preview.set_images(_image(*size), None)
        develop._show_zoom()
        assert all(a.isEnabled() for a in develop.zoom_menu.actions()), size


def test_a_level_smaller_than_fit_shrinks_the_photo(app, window, tmp_path, errors):
    _open(app, window, tmp_path)
    develop, preview = window.develop, window.develop.preview
    preview.set_images(_image(1200, 800), None)
    fit_width = preview.image_rect().width()
    assert preview.fit_scale() / preview.one_to_one() > 0.25  # 25% è sotto "Fit" qui
    develop.zoom_actions[ZOOM_LEVELS[2]].trigger()  # 25%
    assert preview.level() == pytest.approx(0.25)
    assert preview.image_rect().width() == round(1200 * 0.25 * preview.one_to_one()) < fit_width
    assert develop.zoom_group.button(1).text() == "25%" and develop.zoom_group.checkedId() == 1
    rect = preview.image_rect()  # più piccola dell'area: al centro
    assert abs(rect.center().x() - preview.rect().center().x()) <= 1


def test_ctrl_wheel_walks_every_level_and_stops_at_the_ends(app, window, tmp_path, errors):
    _open(app, window, tmp_path)
    preview = window.develop.preview
    preview.set_images(_image(3000, 2000), None)
    point = preview.rect().center()
    fit = preview.fit_scale() / preview.one_to_one()
    _wheel(app, preview, point, 120)  # da "Fit": il primo livello più grande
    assert preview.level() == pytest.approx(min(x for x in ZOOM_LEVELS if x > fit))
    for _ in range(30):  # ERRORE VOLUTO: ben oltre il massimo
        _wheel(app, preview, point, 120)
    assert preview.level() == pytest.approx(16.0)
    seen = []
    for _ in range(40):  # ERRORE VOLUTO: ben oltre il minimo, passando da tutti i livelli
        _wheel(app, preview, point, -120)
        seen.append(round(preview.level(), 4))
    assert preview.level() == pytest.approx(1 / 16) and preview.zoom is not None
    assert sorted(set(seen), reverse=True) == [round(x, 4) for x in reversed(ZOOM_LEVELS[:-1])]
    _wheel(app, preview, point, 120 * 3)  # più scatti in un evento solo
    assert preview.level() == pytest.approx(ZOOM_LEVELS[3])
    preview.set_level(100.0)  # ERRORE VOLUTO: livelli fuori dalla lista, chiesti dal codice
    assert preview.level() == pytest.approx(16.0)
    preview.set_level(0.001)
    assert preview.level() == pytest.approx(1 / 16)


def test_z_alternates_fit_and_a_level_below_fit(app, window, tmp_path, errors):
    _open(app, window, tmp_path)
    develop, preview = window.develop, window.develop.preview
    preview.set_images(_image(1200, 800), None)
    develop.zoom_actions[1 / 8].trigger()  # 12%, sotto "Fit"
    window.actions["zoom"].trigger()
    assert preview.zoom is None
    window.actions["zoom"].trigger()
    assert preview.level() == pytest.approx(1 / 8) and develop.zoom_group.button(1).text() == "12%"


# --------------------------------------------------------------------------- 1-2. F
def _key(app, window, key) -> None:
    QTest.keyClick(window.focusWidget() or window, key)
    app.processEvents()


def test_f_alternates_and_z_wheel_drag_work_in_full_preview(app, window, tmp_path, errors):
    _open(app, window, tmp_path)
    preview = window.develop.preview
    preview.set_images(_image(3000, 2000), None)
    preview.setFocus()
    _key(app, window, Qt.Key_F)
    assert window._full_preview is not None and not window.menuBar().isVisible()
    _key(app, window, Qt.Key_Z)  # Z a schermo intero (anche con il menu nascosto)
    assert preview.zoom is not None
    _wheel(app, preview, preview.rect().center(), 120)
    level = preview.level()
    assert level > 1.0
    before = preview.image_rect().topLeft()  # trascinamento della foto ingrandita
    center = preview.rect().center()
    QTest.mousePress(preview, Qt.LeftButton, Qt.NoModifier, center)
    QTest.mouseMove(preview, center + type(center)(-80, -50))
    QTest.mouseRelease(preview, Qt.LeftButton, Qt.NoModifier, center + type(center)(-80, -50))
    assert preview.image_rect().topLeft() != before
    _key(app, window, Qt.Key_F)  # F di nuovo: esce (non solo Esc)
    assert window._full_preview is None and window.menuBar().isVisible() and window.develop.plate.isVisible()
    assert preview.level() == pytest.approx(level)  # lo zoom resta


def test_f_esc_z_mixed_in_a_hurry(app, window, tmp_path, errors):
    """ERRORE VOLUTO: F, Esc e Z mescolati in fretta; alla fine la finestra è com'era."""
    _open(app, window, tmp_path)
    window.develop.preview.set_images(_image(3000, 2000), None)
    window.develop.preview.setFocus()
    shown = window.isFullScreen(), window.isMaximized()
    for key in (Qt.Key_F, Qt.Key_Z, Qt.Key_F, Qt.Key_F, Qt.Key_Escape, Qt.Key_Escape, Qt.Key_F, Qt.Key_Z,
                Qt.Key_Z, Qt.Key_Escape, Qt.Key_F, Qt.Key_F):
        QTest.keyClick(window.focusWidget() or window, key)
    app.processEvents()
    assert window._full_preview is None
    assert (window.isFullScreen(), window.isMaximized()) == shown
    assert window.menuBar().isVisible() and window.topbar.isVisible()


# --------------------------------------------------------------------------- 3. pannellino
def test_plate_animation_is_quicker():
    assert motion.PLATE_MS <= 0.8 * motion.PANEL_MS


# --------------------------------------------------------------------------- 6. focale
@pytest.mark.parametrize("text, saved", [("4", 4.0), ("4 mm", 4.0), ("4,0", 4.0), ("2000", 2000.0)])
def test_focal_length_minimum_4_mm_accepted(app, window, tmp_path, errors, text, saved):
    from test_ui_frame_data import _own
    roll_id, panel = _open(app, window, tmp_path)
    edit = panel.edits["focal_length"]
    edit.setText(text)
    edit.editingFinished.emit()
    assert _own(window, roll_id) == {"focal_length": saved}


@pytest.mark.parametrize("text", ["3,9", "3.99", "1", "1 mm"])
def test_focal_length_under_4_mm_refused(app, window, tmp_path, errors, text):
    """ERRORE VOLUTO: sotto i 4 mm: errore chiaro, nulla salvato."""
    from test_ui_frame_data import _own
    roll_id, panel = _open(app, window, tmp_path)
    edit = panel.edits["focal_length"]
    edit.setText(text)
    edit.editingFinished.emit()
    assert _own(window, roll_id) == {}
    message = panel.errors["focal_length"].text()
    assert panel.errors["focal_length"].isVisibleTo(panel) and "from 4 to 2000" in message


# --------------------------------------------------------------------------- 5. Libreria
def test_import_roll_name_limited_with_counter(app, window, errors):
    from PySide6.QtWidgets import QApplication
    from camera_oscura.catalog.catalog import ROLL_NAME_MAX
    from camera_oscura.ui.dialogs.import_roll import ImportDialog
    dialog = ImportDialog(window)
    edit = dialog.name_edit
    assert ROLL_NAME_MAX == 40 and dialog.name_count.text() == "0/40"
    edit.setText("Lecce")
    assert dialog.name_count.text() == "5/40" and dialog.name_count.objectName() == "hint"
    QApplication.clipboard().setText("Rullino " * 60)  # ERRORE VOLUTO: nome incollato lunghissimo
    edit.clear()
    edit.paste()
    assert len(edit.text()) == 40 and len(dialog.roll_name) <= 40
    # il contatore solo "40/40" in ambra, l'avviso sotto il campo
    assert dialog.name_count.text() == "40/40" and dialog.name_count.objectName() == "nameCountFull"
    assert "Maximum" in dialog.name_field.error.text()
    edit.setText(" " * 70)  # ERRORE VOLUTO: soli spazi → nome vuoto (Importa lo rifiuta)
    assert dialog.roll_name == "" and not dialog.name_field.check()
    dialog.close()


def test_rename_keeps_old_long_names_and_limits_new_ones(app, window, tmp_path, errors, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from camera_oscura.ui.widgets.name_field import RenameDialog
    from camera_oscura.catalog.catalog import ROLL_NAME_MAX
    from test_ui_develop import _fake_roll
    roll_id = _fake_roll(window, tmp_path)
    long_name = "Un nome già salvato molto lungo, oltre il limite di 40 caratteri"
    window.catalog.rename_roll(roll_id, long_name)
    window.library.reload_rolls(roll_id)
    seen = {}

    def answer(typed):
        """La finestra VERA della Rinomina: si legge il campo, si scrive e si conferma con Invio."""
        def run():
            dialog = QApplication.activeModalWidget()
            if not isinstance(dialog, RenameDialog):
                QTimer.singleShot(10, run)  # non ancora aperta
                return
            edit = dialog.field.edit
            seen["start"], seen["max"] = edit.text(), edit.maxLength()
            if typed is not None:
                edit.clear()
                QTest.keyClicks(edit, typed)
            QTest.keyClick(edit, Qt.Key_Return)
        QTimer.singleShot(50, run)  # a finestra aperta

    answer(None)  # OK senza cambiare: nome intero, nulla cambia
    assert not window.library.rename_current_roll()
    assert seen["start"] == long_name and seen["max"] == len(long_name)
    assert next(r.name for r in window.catalog.rolls()) == long_name
    answer("Nuovo " * 30)  # ERRORE VOLUTO: 180 caratteri scritti
    assert window.library.rename_current_roll()
    new = next(r.name for r in window.catalog.rolls())
    assert len(new) == len(long_name) and new.startswith("Nuovo")
    window.catalog.rename_roll(roll_id, "Corto")
    window.library.reload_rolls(roll_id)
    answer("Nuovo " * 30)  # nome corto: il limite torna 40
    assert window.library.rename_current_roll()
    assert seen["max"] == ROLL_NAME_MAX
    assert next(r.name for r in window.catalog.rolls()) == ("Nuovo " * 30)[:ROLL_NAME_MAX]


def test_roll_menu_as_wide_as_the_name_then_ellipsis(app, window, tmp_path, errors):
    from camera_oscura.ui.develop.page import ROLL_MENU_MAX
    from camera_oscura.ui.main_window import LIBRARY
    from test_ui_develop import _fake_roll, _shown
    roll_id = _fake_roll(window, tmp_path)
    window.resize(1800, 900)
    _shown(app, window)
    window.show_module(LIBRARY)
    combo = window.develop.roll_combo
    widths = {}
    for name in ("Lecce", "Rullino di prova con il nome più lungo", "X" * 120):
        window.catalog.rename_roll(roll_id, name)
        window.library.reload_rolls(roll_id)
        window.develop.reload_rolls()
        app.processEvents()
        widths[name] = combo.sizeHint().width()
        assert combo.toolTip() == name
    short, long_, huge = widths.values()
    assert short < long_ <= ROLL_MENU_MAX and huge == ROLL_MENU_MAX
    metrics = combo.fontMetrics()
    assert long_ > metrics.horizontalAdvance("Rullino di prova con il nome più lungo")  # intero
    for width in (1024, 800, 640):  # ERRORE VOLUTO: finestra strettissima, nome lunghissimo
        window.resize(width, 700)
        for _ in range(5):
            app.processEvents()
        bar = window.library.libbar
        right = combo.mapTo(bar, combo.rect().topRight()).x()
        assert right <= bar.width() or bar.width() < combo.minimumSizeHint().width(), width


def test_filter_bar_is_compact_and_concentric(app, window, tmp_path, errors):
    from camera_oscura.ui.main_window import LIBRARY
    from test_ui_develop import _fake_roll, _shown
    _fake_roll(window, tmp_path)
    window.resize(1600, 900)
    _shown(app, window)
    window.show_module(LIBRARY)
    app.processEvents()
    bar = window.library.libbar
    button = window.library.filters.button(0)
    frame = button.parentWidget()
    assert bar.height() == window.develop.devbar.height()  # il menu "Roll" alla stessa altezza
    inset_x, inset_y = button.x(), button.y()
    assert inset_x == inset_y  # stesso margine attorno alla voce scelta su tutti i lati
    assert frame.height() == button.height() + 2 * inset_y  # il riquadro non si allunga più
    gap_top, gap_bottom = frame.y(), bar.height() - frame.geometry().bottom() - 1
    assert abs(gap_top - gap_bottom) <= 1  # al centro della barra


def _box_title(title: str) -> str:
    """macOS non dà un titolo ai QMessageBox: Qt lo lascia vuoto."""
    return "" if sys.platform == "darwin" else title


def test_modal_guard_closes_an_unhandled_dialog(app):
    """ERRORE VOLUTO: una finestra aperta con exec() che nessuno chiude (come la Rinomina): la guardia la chiude e la segna, il test non resta appeso."""
    import time
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox
    from modal_guard import ModalGuard
    guard = ModalGuard(0.3)
    try:
        start = time.monotonic()
        box = QMessageBox(QMessageBox.Warning, "Remove Roll", "Sure?")
        box.exec()
        _name, ok = QInputDialog.getText(None, "Rename Roll", "Roll name")
        menu = QMenu()
        menu.addAction("Pick")
        menu.exec(QPoint(10, 10))
        assert not ok
        assert time.monotonic() - start < 10
        assert guard.closed == [f"QMessageBox '{_box_title('Remove Roll')}'", "QInputDialog 'Rename Roll'", "QMenu ''"]
    finally:
        guard.stop()


def _rescue_after(seconds: float, used: list):
    """Rete di sicurezza dei test della guardia: un ALTRO timer (Qt non blocca questo, anche se
    quello della guardia è fermo dentro un exec()) chiude a forza ogni dialogo rimasto aperto.
    Senza la correzione il test fallisce invece di restare appeso. Va fermata alla fine del test
    (`.stop()`), altrimenti scatta nel test dopo."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialog

    def rescue():
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, QDialog) and widget.isVisible():
                used.append(widget.windowTitle())
                QDialog.done(widget, QDialog.Rejected)
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(rescue)
    timer.start(int(seconds * 1000))
    return timer


def test_modal_guard_closes_a_window_that_asks_before_closing(app):
    """ERRORE VOLUTO (una suite ferma per ore): una finestra che alla
    chiusura ne apre un'altra con exec(), come l'avanzamento di Esporta con "Do you want to stop
    the export?". La guardia chiude la domanda (Esc = continua), poi la finestra con done()."""
    import time
    from PySide6.QtWidgets import QDialog, QMessageBox
    from modal_guard import ModalGuard

    class Asking(QDialog):
        def reject(self):
            box = QMessageBox(QMessageBox.Question, "Stop Export", "Stop?", parent=self)
            box.setEscapeButton(box.addButton("Keep exporting", QMessageBox.RejectRole))
            box.exec()  # "continua": la finestra resta aperta

    rescued, stuck = [], []
    guard = ModalGuard(0.3, hard_limit=5.0, on_stuck=stuck.append)
    try:
        dialog = Asking()
        dialog.setWindowTitle("Export")
        net = _rescue_after(8.0, rescued)
        start = time.monotonic()
        dialog.exec()
        assert rescued == [], "la guardia non ha chiuso le finestre: le ha chiuse la rete di sicurezza"
        assert time.monotonic() - start < 5
        assert guard.closed == ["Asking 'Export'", f"QMessageBox '{_box_title('Stop Export')}'", "Asking 'Export'"]
        assert stuck == []
    finally:
        net.stop()
        guard.stop()


def test_modal_guard_reports_a_window_it_cannot_close(app):
    """ERRORE VOLUTO: una finestra che rifiuta ogni chiusura. Dopo `hard_limit` secondi dalla
    prima chiusura a forza la guardia chiama `on_stuck` con i nomi (nella suite: messaggio con il
    nome e suite fermata), una volta sola, invece di riprovare per sempre."""
    import time
    from PySide6.QtWidgets import QDialog
    from modal_guard import ModalGuard

    class Frozen(QDialog):
        release = False

        def reject(self):
            pass

        def done(self, result):
            if self.release:
                super().done(result)

    dialog = Frozen()
    dialog.setWindowTitle("Frozen")
    reports = []

    def on_stuck(names):
        reports.append(names)
        dialog.release = True  # come farebbe la suite fermata: qui si chiude per finire il test
        dialog.done(QDialog.Rejected)

    rescued = []
    guard = ModalGuard(0.2, hard_limit=1.0, on_stuck=on_stuck)
    try:
        net = _rescue_after(8.0, rescued)
        start = time.monotonic()
        dialog.exec()
        assert rescued == []
        assert time.monotonic() - start < 4
        assert len(reports) == 1 and reports[0][-1] == "Frozen 'Frozen'"
        assert set(reports[0]) == {"Frozen 'Frozen'"} and len(reports[0]) >= 3  # reject, done, ... e quella aperta
    finally:
        net.stop()
        guard.stop()


def test_segments_measured_with_the_theme_in_the_first_window(app, tmp_path):
    """Le voci segmentate si misurano al primo show, quando vale il foglio di stile del tema
    (misurate alla creazione, nella prima finestra "Standard" e "This frame" sarebbero più
    strette del loro testo): due finestre di fila, stesse larghezze, mai sotto il testo."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QToolButton

    from camera_oscura.ui.main_window import DEVELOP, MainWindow

    def widths(index: int) -> dict[str, tuple[int, int]]:
        w = MainWindow(QSettings(str(tmp_path / f"{index}.ini"), QSettings.IniFormat))
        w.resize(1440, 900)
        w.show()
        w.show_module(DEVELOP)
        for _ in range(5):
            app.processEvents()
        out = {}
        for button in w.develop.findChildren(QToolButton, "segment"):
            if button.text() in ("Standard", "This frame"):
                fixed = button.width()
                button.setMinimumWidth(0)
                button.setMaximumWidth(16777215)
                out[button.text()] = (fixed, button.sizeHint().width())
                button.setFixedWidth(fixed)
        w.close()
        w.deleteLater()
        return out

    first, second = widths(1), widths(2)
    assert set(first) == {"Standard", "This frame"}
    for text, (fixed, needed) in first.items():
        assert fixed == second[text][0], text
        assert fixed >= needed, text
