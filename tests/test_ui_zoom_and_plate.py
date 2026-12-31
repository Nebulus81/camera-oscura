"""Pannellino, zoom a livelli, tutto schermo, scorciatoie, pannello Dati, menu "Roll":
N | P e B | A senza tremolio, freccina del pannellino, zoom a livelli, uscita da F,
Ctrl+Shift+Z, elenco delle scorciatoie, pannello Dati fermo, pannelli mai tagliati, menu "Roll"
al centro della barra, focale, errore della data a scelta finita. Errori
voluti. Piattaforma offscreen, nessun file vero (scansioni finte)."""

from __future__ import annotations

import os
import sys

import pytest
from PySide6.QtCore import QAbstractAnimation, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QKeySequence, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from camera_oscura.ui.develop.page import CompareButton
from camera_oscura.ui.develop.preview import ZOOM_LEVELS, PreviewView
from camera_oscura.ui.main_window import DEVELOP, LIBRARY
from test_ui_frame_data import ROLL_DATA, _open, _own
from test_ui_hover_and_compare import choose
from test_ui_develop import _fake_roll, _shown, _wait, app, errors, window  # noqa: F401


def _image(w=800, h=500) -> QImage:
    image = QImage(w, h, QImage.Format_RGB888)
    image.fill(QColor("#808080"))
    return image


def _wheel(app, view, point: QPoint, delta: int) -> None:
    app.sendEvent(view, QWheelEvent(QPointF(point), QPointF(view.mapToGlobal(point)), QPoint(), QPoint(0, delta),
                                    Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False))


# --------------------------------------------------------------------------- 1. tremolio
def test_compare_widths_do_not_depend_on_the_text_shown(app):
    """La larghezza di una scritta non dipende da quella mostrata, ed è quella vera di Qt."""
    for short, full in (("N | P", "Negative | Positive"), ("B | A", "Before | After")):
        button = CompareButton(short, full, "")
        widths = (button.width_for(short), button.width_for(full))
        assert button.sizeHint().width() == widths[0]
        button.setText(full)
        assert (button.width_for(short), button.width_for(full)) == widths
        assert button.sizeHint().width() == widths[1]


def test_compare_text_stays_still_while_the_button_grows(app):
    """Niente tremolio a fine animazione: la scritta non scorre mentre il pulsante cresce
    (a 150% andrebbe a passi irregolari). I pixel già scoperti non cambiano a nessuna larghezza, e a
    movimento finito il pulsante è identico al disegno di Qt."""
    from PySide6.QtWidgets import QToolButton
    button = CompareButton("B | A", "Before | After", "")
    button.setText(button.full)
    start, end = button.width_for(button.short), button.width_for(button.full)
    button.setFixedWidth(end)
    final = button.grab().toImage()
    button.paintEvent = lambda event: QToolButton.paintEvent(button, event)
    assert button.grab().toImage() == final
    del button.paintEvent
    middle = final.height() // 2
    for width in range(start, end):
        button.setFixedWidth(width)
        image = button.grab().toImage()
        for x in range(6, image.width() - 8, 3):  # fuori dai bordi arrotondati
            for y in (middle - 3, middle, middle + 3):
                assert image.pixel(x, y) == final.pixel(x, y), (width, x, y)


# --------------------------------------------------------------------------- 2. freccina
def test_plate_arrow_closes_into_a_tab_and_the_tab_reopens(app, window, tmp_path, errors):
    _open(app, window, tmp_path)
    develop, preview = window.develop, window.develop.preview
    assert develop.plate.isVisible() and not preview.reopen_tab.isVisible()
    QTest.mouseClick(develop.plate_close, Qt.LeftButton)
    assert not develop.plate.isVisible() and preview.reopen_tab.isVisible()
    assert window.settings.value("develop/view_bar") in (False, "false")  # la stessa preferenza di T
    assert not window.actions["view_bar"].isChecked()
    tab = preview.reopen_tab.geometry()
    assert abs(tab.x() + tab.width() / 2 - preview.width() / 2) <= 1 and tab.bottom() == preview.height() - 1
    assert preview.image_rect().bottom() < tab.top()  # la linguetta non copre la foto
    window.resize(window.minimumSize())  # ERRORE VOLUTO: finestra alla misura minima
    app.processEvents()
    assert preview.reopen_tab.isVisible() and preview.rect().contains(preview.reopen_tab.geometry())
    QTest.mouseClick(preview.reopen_tab, Qt.LeftButton)
    assert develop.plate.isVisible() and not preview.reopen_tab.isVisible() and window.actions["view_bar"].isChecked()
    window.set_view_bar(False)  # T
    window.toggle_full_preview()  # F: nella sola anteprima nessuna linguetta
    assert not preview.reopen_tab.isVisible()
    window.toggle_full_preview()
    assert preview.reopen_tab.isVisible()


# --------------------------------------------------------------------------- 3. zoom
def test_zoom_levels_menu_wheel_and_z(app, window, tmp_path, errors):
    _open(app, window, tmp_path)
    develop, preview = window.develop, window.develop.preview
    preview.set_images(_image(3000, 2000), None)
    assert develop.zoom_group.button(1).text() == "100%"
    develop.zoom_actions[2.0].trigger()  # 200% dal menu
    assert preview.level() == pytest.approx(2.0) and develop.zoom_group.button(1).text() == "200%"
    window.actions["zoom"].trigger()  # Z: Fit
    assert preview.zoom is None and develop.zoom_group.checkedId() == 0
    window.actions["zoom"].trigger()  # Z: torna all'ultimo livello usato
    assert preview.level() == pytest.approx(2.0)
    develop.zoom_actions[None].trigger()
    point = preview.rect().center()
    _wheel(app, preview, point, 120)  # un livello per scatto, dal più piccolo sopra "Fit"
    fit = preview.fit_scale() / preview.one_to_one()
    assert preview.level() == pytest.approx(min(x for x in ZOOM_LEVELS if x > fit))
    for _ in range(20):  # ERRORE VOLUTO: oltre il massimo resta all'ultimo livello (1600%)
        _wheel(app, preview, point, 120)
    assert preview.level() == pytest.approx(ZOOM_LEVELS[-1])
    for _ in range(20):  # e sotto "Fit" scende fino al più piccolo
        _wheel(app, preview, point, -120)
    assert preview.level() == pytest.approx(ZOOM_LEVELS[0])
    preview.set_images(_image(1600, 1000), None)  # (la scansione finta può aver messo un messaggio)
    develop._show_zoom()  # menu: nessun livello spento, nemmeno sotto "Fit"
    for key, action in develop.zoom_actions.items():
        assert action.isEnabled(), key


def test_zoom_buttons_show_their_whole_text(app, window):
    """Le larghezze fisse di "Fit" e del livello si misuravano prima del foglio di stile del tema:
    "Fit" diventava "…". Con ogni livello, nei due
    temi, ogni pulsante è largo almeno quanto chiede il suo testo."""
    window.resize(1440, 900)
    _shown(app, window)
    window.show_module(DEVELOP)
    app.processEvents()
    develop = window.develop
    for theme in ("camera_oscura", "tavolo_luminoso"):
        window.set_theme(theme)
        app.processEvents()
        for level in (None,) + tuple(ZOOM_LEVELS):
            develop.preview.last_level = level or develop.preview.last_level
            develop._show_zoom()
            for index in (0, 1):
                button = develop.zoom_group.button(index)
                needed = button.fontMetrics().horizontalAdvance(button.text())
                assert button.width() >= button.sizeHint().width() and button.width() > needed + 8, (
                    theme, level, button.text(), button.width(), button.sizeHint().width())


def test_zoomed_photo_moves_in_the_whole_preview_area(app):
    """ERRORE VOLUTO: al livello massimo, trascinata migliaia di pixel oltre i bordi: la foto
    copre sempre TUTTA l'area con lo sfondo (anche sotto contafotogrammi e pannellino)."""
    view = PreviewView()
    view.resize(900, 600)
    view.set_images(_image(), None)
    view.set_level(ZOOM_LEVELS[-1])
    start = view.rect().center()
    QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, QPoint(5, 5))  # anche da un angolo dello sfondo
    for dx in (5000, -5000, 3000, -40):
        QTest.mouseMove(view, start + QPoint(dx, -dx))
        rect = view.image_rect()
        assert rect.left() <= 0 and rect.top() <= 0 and rect.right() >= 899 and rect.bottom() >= 599
    QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, start)
    # un trascinamento verso un angolo arriva fino al bordo della foto (non solo al
    # riquadro della foto adattata)
    QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(view, start + QPoint(9000, 9000))
    assert view.image_rect().topLeft() == QPoint(0, 0)
    QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, start)


def test_zoom_while_the_preview_is_computing(app):
    """ERRORE VOLUTO: zoom con l'anteprima ancora in calcolo: la bozza (più piccola, stessa
    forma) e il segnaposto si disegnano alla misura dell'anteprima intera: niente salti."""
    view = PreviewView()
    view.resize(900, 600)
    view.set_images(_image(2560, 1600), None)
    view.set_level(1.0)
    full = view.image_rect()
    view.set_images(_image(512, 320), None, draft=True)  # bozza durante un cursore
    assert view.image_rect().size() == full.size()
    view.set_images(_image(2560, 1600), None)
    assert view.image_rect() == full
    view.set_images(_image(1600, 2560), None)  # ruotata: forma nuova, nuova misura
    assert view.image_rect().width() == round(1600 * view.zoom)
    view.set_images(_image(2560, 1600), None)
    view.set_images(_image(1000, 625), None)  # finale più piccola ("Optimized preview" riaccesa)
    assert view.image_rect().width() == round(1000 * view.zoom)


# --------------------------------------------------------------------------- 4. F
@pytest.mark.parametrize("maximized", [False, True])
def test_full_preview_returns_exactly_as_before(app, window, tmp_path, errors, maximized):
    _open(app, window, tmp_path)
    if maximized:
        window.showMaximized()
    else:
        window.showNormal()
        window.setGeometry(120, 90, 1180, 760)
    app.processEvents()
    geometry = window.geometry()
    for _ in range(5):  # ERRORE VOLUTO: F premuto più volte in fretta (dispari = dentro)
        window.toggle_full_preview()
    assert window._full_preview is not None
    QTest.keyClick(window, Qt.Key_Escape)  # Esc esce
    app.processEvents()
    assert window._full_preview is None and window.isMaximized() == maximized
    if not maximized:  # offscreen lo schermo è piccolo e Qt adatta la misura: si controlla la
        # posizione solo se ci sta
        screen = window.screen().availableGeometry()
        if screen.contains(geometry):
            assert window.geometry() == geometry
        assert not window.isFullScreen()
    assert window.develop.plate.isVisible() and window.menuBar().isVisible()


# --------------------------------------------------------------------------- 5-6. scorciatoie
def test_redo_shortcuts_and_nothing_to_redo(app, window, tmp_path, errors):
    _open(app, window, tmp_path)
    redo = window.actions["redo"]
    assert [s.toString() for s in redo.shortcuts()] == ["Ctrl+Shift+Z", "Ctrl+Y"]
    assert redo.shortcut() == QKeySequence("Ctrl+Shift+Z")  # quella che si vede nel menu
    window.develop.preview.setFocus()
    QTest.keyClick(window.develop.preview, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)  # nulla da rifare
    QTest.keyClick(window.develop.preview, Qt.Key_Y, Qt.ControlModifier)
    app.processEvents()


def test_shortcut_list_has_every_new_key(app, window):
    from camera_oscura.ui.dialogs.settings import PAGE_SHORTCUTS, SettingsDialog
    from PySide6.QtWidgets import QLabel
    dialog = SettingsDialog(window)
    dialog.open_page(PAGE_SHORTCUTS)
    texts = [label.text() for label in dialog.findChildren(QLabel)]
    for key in ("Tab", "T", "\\", "Z", "F", "L", "Esc"):
        assert key in texts, key
    assert ("Y" in texts) is (sys.platform != "darwin")  # Ctrl+Y: solo dove è lo standard
    rows = " | ".join(texts)
    assert "Redo" in rows and "Zoom: Fit / 100%" in rows and "Move the zoomed photo" in rows
    # Ctrl+Shift+Z: tre tasti di fila nella riga di Redo
    keys = ["⇧⌘Z"] if sys.platform == "darwin" else ["Ctrl", "Shift", "Z"]
    assert any(texts[i:i + 1 + len(keys)] == ["Redo", *keys] for i in range(len(texts)))
    dialog.close()


# --------------------------------------------------------------------------- 9. pannello Dati fermo
def test_data_panel_does_not_move_switching_frame_and_roll(app, window, tmp_path, errors):
    roll_id, panel = _open(app, window, tmp_path)
    window.catalog.set_frame_metadata(roll_id, "A", {"exposure_time": "1/60"})
    window.develop._refresh_panels()
    app.processEvents()
    widgets = [panel.day, panel.year, panel.hour, panel.shutter, panel.aperture, panel.edits["focal_length"],
               panel.edits["place"], panel.edits["coordinates"], panel.profiles]

    def shape():
        return [(w.mapTo(panel, QPoint(0, 0)), w.size()) for w in widgets]

    before = shape()
    panel.scope.button(1).click()  # Whole roll
    app.processEvents()
    assert shape() == before and panel.frame_title.title.text() == "Whole roll"
    panel.scope.button(0).click()
    app.processEvents()
    assert shape() == before


# --------------------------------------------------------------------------- 10. pannelli interi
@pytest.mark.skipif(sys.platform == "darwin" and os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                    reason="sul Mac lo schermo finto misura il contenuto dopo; con quello vero passa")
@pytest.mark.parametrize("module", [DEVELOP, LIBRARY])
def test_side_panels_never_cut_their_content(app, window, tmp_path, errors, module):
    """ERRORE VOLUTO: ogni pannello trascinato oltre la larghezza massima e sotto la minima: il
    contenuto non è mai più largo dello spazio che ha (alla minima non perde il bordo destro)."""
    _fake_roll(window, tmp_path)
    window.resize(1600, 900)
    _shown(app, window)
    window.switch_module(module)
    page = window.develop if module == DEVELOP else window.library
    for index, panel in ((0, page.left_panel), (2, page.right_panel)):
        for width in (10, panel.minimum, (panel.minimum + panel.maximum) // 2, panel.maximum, panel.maximum + 500):
            sizes = page.splitter.sizes()
            sizes[1] += sizes[index] - width
            sizes[index] = width
            page.splitter.setSizes(sizes)
            app.processEvents()
            content = panel.scroll.widget()
            assert content.width() <= panel.scroll.viewport().width(), (panel.key, width)
            assert content.minimumSizeHint().width() <= panel.scroll.viewport().width(), (panel.key, width)
            assert panel.geometry().right() < page.splitter.width()


# --------------------------------------------------------------------------- 11. menu Roll
def test_roll_menu_in_the_middle_of_the_bar_in_both_modules(app, window, tmp_path, errors):
    _fake_roll(window, tmp_path)
    window.resize(1900, 900)
    _shown(app, window)
    for module, bar in ((DEVELOP, window.develop.devbar), (LIBRARY, window.library.libbar)):
        window.switch_module(module)
        _wait(app, lambda: False, 0.4)  # i filtri della Libreria scelgono la forma a disposizione finita
        picker = window.roll_picker
        assert picker.isVisible() and bar.isAncestorOf(picker)
        centre = picker.mapTo(bar, picker.rect().center()).x()
        assert abs(centre - bar.width() / 2) < bar.width() * 0.08, (module, centre, bar.width())
    assert not window.topbar.isAncestorOf(window.roll_picker)


# --------------------------------------------------------------------------- 12. focale
@pytest.mark.parametrize("text, saved", [("24", 24.0), ("24,5", 24.5), ("85 mm", 85.0), (" 50MM ", 50.0)])
def test_focal_length_written_in_mm(app, window, tmp_path, errors, text, saved):
    roll_id, panel = _open(app, window, tmp_path)
    edit = panel.edits["focal_length"]
    edit.setText(text)
    edit.editingFinished.emit()
    assert _own(window, roll_id) == {"focal_length": saved}
    assert edit.text() == f"{saved:g} mm" and panel.clears["focal_length"].isVisible()
    QTest.mouseClick(panel.clears["focal_length"], Qt.LeftButton)  # × : torna al rullino (vuoto)
    assert _own(window, roll_id) == {} and edit.text() == ""


@pytest.mark.parametrize("text", ["cinquanta", "0", "-50", "1e9", "5000", "50/2", "mm"])
def test_focal_length_bad_values(app, window, tmp_path, errors, text):
    """ERRORE VOLUTO: lettere, zero, negativa, enorme: errore sotto il campo, nulla salvato."""
    roll_id, panel = _open(app, window, tmp_path)
    edit = panel.edits["focal_length"]
    edit.setText(text)
    edit.editingFinished.emit()
    assert _own(window, roll_id) == {}
    assert panel.errors["focal_length"].isVisibleTo(panel) and "2000" in panel.errors["focal_length"].text()


def test_focal_length_of_the_roll_in_grey(app, window, tmp_path, errors):
    roll_id = _fake_roll(window, tmp_path)
    window.catalog.set_roll_metadata(roll_id, {**ROLL_DATA, "lens": "Vivitar FD 24-85mm", "focal_length": 24})
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    panel = window.develop.roll_panel
    edit = panel.edits["focal_length"]
    assert edit.text() == "24 mm" and edit.property("inherited") and panel.tags["focal_length"].isVisible()
    edit.setText("85")
    edit.editingFinished.emit()
    assert _own(window, roll_id) == {"focal_length": 85.0}
    window.develop.undo()  # Ctrl+Z: di nuovo quella del rullino
    assert _own(window, roll_id) == {} and panel.edits["focal_length"].text() == "24 mm"


# --------------------------------------------------------------------------- 13. data a metà
def test_incomplete_date_error_only_when_leaving_the_group(app, window, tmp_path, errors):
    roll_id, panel = _open(app, window, tmp_path)
    window.catalog.set_roll_metadata(roll_id, {"camera": "AE-1"})  # rullino senza data
    _wait(app, lambda: not window.develop.job.running, 10)  # anteprima finita (non ridisegna più i pannelli)
    window.develop._refresh_panels()
    panel.day.setFocus()
    app.processEvents()
    choose(panel.day, 12)  # primo menu scelto, si sta ancora scegliendo
    assert not panel.errors["date"].isVisibleTo(panel) and _own(window, roll_id) == {}
    panel.edits["place"].setFocus()  # finito di scegliere: fuori dal gruppo della data
    app.processEvents()
    assert panel.errors["date"].isVisibleTo(panel) and "day, the month and the year" in panel.errors["date"].text()
    panel.day.setFocus()
    app.processEvents()
    choose(panel.month, 10)
    choose(panel.year, 2026)  # completata: salvata subito, nessun errore
    assert _own(window, roll_id) == {"date": "2026-10-12"} and not panel.errors["date"].isVisibleTo(panel)


def test_plate_slides_to_the_tab_and_back_without_hover(app, window, tmp_path, errors, monkeypatch):
    """Chiusura e apertura animate (animazioni accese
    solo qui). Durante il movimento il pannellino non riceve il mouse e N | P, B | A non si
    allargano anche se il mouse ci passa sopra (il tremolio del punto 1)."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QEnterEvent
    from camera_oscura.ui import motion
    _open(app, window, tmp_path)
    develop, preview = window.develop, window.develop.preview
    monkeypatch.setattr(motion, "ENABLED", True)
    monkeypatch.setattr(motion, "reduced_motion", lambda: False)
    monkeypatch.setattr(motion, "busy", None)
    start_y = develop.plate.y()
    button = develop.compare_buttons["before_after"]

    def halfway():
        # A metà movimento per costruzione, non dopo un'attesa fissa: con il PC carico il
        # primo passo dell'animazione arrivava tardi (pannellino ancora fermo) o un solo giro
        # di eventi lungo la finiva tutta (pannellino già nascosto): il test era intermittente.
        animation = preview._bar_animation
        assert animation is not None and animation.state() == QAbstractAnimation.Running
        animation.pause()
        animation.setCurrentTime(motion.PLATE_MS // 2)
        return animation

    QTest.mouseClick(develop.plate_close, Qt.LeftButton)
    animation = halfway()
    assert develop.plate.isVisible() and develop.plate.y() > start_y  # sta scendendo
    assert develop.plate.testAttribute(Qt.WA_TransparentForMouseEvents) and develop.plate.compare_row.frozen
    point = QPointF(4, 4)
    app.sendEvent(button, QEnterEvent(point, point, QPointF(button.mapToGlobal(point.toPoint()))))
    assert button.text() == button.short  # nessun allargamento a metà movimento
    animation.resume()
    assert _wait(app, lambda: not develop.plate.isVisible(), 2)
    assert preview.reopen_tab.isVisible() and not develop.plate.compare_row.frozen
    QTest.mouseClick(preview.reopen_tab, Qt.LeftButton)
    animation = halfway()
    assert develop.plate.isVisible() and develop.plate.y() > start_y and not preview.reopen_tab.isVisible()
    animation.resume()
    assert _wait(app, lambda: develop.plate.y() == start_y and not develop.plate.compare_row.frozen, 2)
    assert not develop.plate.testAttribute(Qt.WA_TransparentForMouseEvents)
    app.sendEvent(button, QEvent(QEvent.Leave))


def test_error_goes_away_when_the_saved_value_is_typed_again(app, window, tmp_path, errors):
    """Un valore corretto uguale a quello salvato toglie l'errore di prima."""
    roll_id, panel = _open(app, window, tmp_path)
    window.catalog.set_frame_metadata(roll_id, "A", {"latitude": 44.8, "longitude": 10.3})
    window.develop._refresh_panels()
    edit = panel.edits["coordinates"]
    edit.setText("95, 10")  # ERRORE VOLUTO
    edit.editingFinished.emit()
    assert panel.errors["coordinates"].isVisibleTo(panel)
    edit.setText("44.8, 10.3")
    edit.editingFinished.emit()
    assert not panel.errors["coordinates"].isVisibleTo(panel)
