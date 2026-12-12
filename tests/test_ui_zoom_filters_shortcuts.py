"""Zoom, filtri della striscia, scorciatoie e altri comandi dello Sviluppo e della Libreria.

Fit | 1:1 con zoom e trascinamento, "Optimized preview", filtro della striscia, titoli dei
canali con il complementare, Esc, Tab, L, F, Ctrl+Z / Ctrl+Y, Reset, Rifletti dal menu,
"As shot / Custom", "!" grigio senza suggerimento e con il lampeggio, Esc nel provino senza
selezione, "Empty the cache", ingranaggio, "Upright strip → landscape", voci spente tolte.
Errori voluti: zoom oltre i limiti e trascinamento fuori dalla foto, filtro rovinato nelle
preferenze, annulla senza passi, cache con un file bloccato, Tab con Maiusc. Piattaforma
offscreen; rullini finti (file di 1 byte) dove non servono pixel veri."""

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QWheelEvent
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from camera_oscura.catalog.catalog import PICK, REJECT
from camera_oscura.catalog.previews import PreviewCache
from camera_oscura.core import adjustments
from camera_oscura.core.controls import GEOMETRY_TOGGLES
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.roll_batch import ImportSession, import_roll_data
from camera_oscura.ui import motion
from camera_oscura.ui.app import create_app
from camera_oscura.ui.develop.page import OPTIMIZED_KEY, STRIP_FILTER_KEY, STRIP_PICKED, STRIP_UNREJECTED
from camera_oscura.ui.develop.panels import EDIT_ADJUSTMENT
from camera_oscura.ui.develop.preview import PreviewView
from camera_oscura.ui.develop.preview_job import COMPARE_NONE
from camera_oscura.ui.dialogs.settings import SettingsDialog
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow
from camera_oscura.ui.library.contact_sheet import ROLE_NAME

ICONS = Path(__file__).parent.parent / "src" / "camera_oscura" / "resources" / "icons"


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)


@pytest.fixture
def errors(monkeypatch):
    caught = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, tb: caught.append(value))
    yield caught
    assert caught == [], caught


def _window(app, settings, module=DEVELOP) -> MainWindow:
    w = MainWindow(settings)
    w.resize(1440, 900)
    w.show()
    w.show_module(module)
    app.processEvents()
    return w


def _fake_roll(window, tmp_path, names=("A", "B", "C", "D")) -> int:
    folder = tmp_path / "finte"
    folder.mkdir()
    for name in names:
        (folder / f"{name}.CR3").write_bytes(b"x")
    window.library.auto_resume = False
    roll_id = window.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"),
                                      folder, "finte")
    window.library.reload_rolls(roll_id)
    return roll_id


def _image(w=800, h=500) -> QImage:
    image = QImage(w, h, QImage.Format_RGB888)
    image.fill(QColor("#808080"))
    return image


# --------------------------------------------------------------------------- titoli e testi

def test_channel_titles_with_complementary_and_direction():
    """Titoli con il solo colore principale; il
    complementare resta all'estremo della barra, la direzione nella spiegazione."""
    from camera_oscura.ui.develop.panels import TRACK_ENDS
    params = {p.id: p for m in adjustments.modules("channel_balance") for p in m.parameters}
    assert [params[f"balance_{c}"].label for c in ("red", "green", "blue")] == ["Red", "Green", "Blue"]
    assert TRACK_ENDS["balance_red"] == ("More cyan", "More red")
    assert "Towards + more red, towards − more cyan" in params["balance_red"].help
    assert "more magenta" in params["balance_green"].help and "more yellow" in params["balance_blue"].help


def test_upright_strip_toggle_name():
    toggle = next(t for t in GEOMETRY_TOGGLES if t.id == "auto_rotate")
    assert toggle.label == "Upright strip → landscape" and "standing up" in toggle.help


def test_gear_icon_is_valid_and_symmetric():
    text = (ICONS / "settings.svg").read_text(encoding="utf-8")
    assert QSvgRenderer(text.encode()).isValid()
    assert text.count(" A5.0 5.0 ") == 8 and text.count(" A6.7 6.7 ") == 8  # 8 denti uguali, archi veri


# --------------------------------------------------------------------------- zoom (Fit | 1:1)

def test_zoom_one_to_one_keeps_the_point_under_the_mouse(app):
    view = PreviewView()
    view.resize(900, 600)
    view.set_images(_image(2000, 1300), None)
    fit = view.image_rect()
    assert view.zoom is None and fit.width() < 2000
    anchor = QPointF(fit.left() + fit.width() * 0.25, fit.top() + fit.height() * 0.75)
    view.set_zoom(view.one_to_one(), anchor)
    rect = view.image_rect()
    assert (rect.width(), rect.height()) == (2000, 1300)
    # il punto della foto sotto il mouse resta sotto il mouse (entro un pixel)
    assert abs(rect.left() + 0.25 * rect.width() - anchor.x()) <= 1.5
    assert abs(rect.top() + 0.75 * rect.height() - anchor.y()) <= 1.5


def test_zoom_limits_and_drag_out_of_the_photo(app):
    """ERRORE VOLUTO: zoom sotto il livello più piccolo (fermo al 6%, più piccolo di "Fit": come
    Lightroom Classic; prima tornava a Fit), oltre il più grande
    (fermo al 1600%), trascinamento di migliaia di pixel (la foto non lascia mai un
    vuoto da un lato)."""
    from camera_oscura.ui.develop.preview import ZOOM_LEVELS
    view = PreviewView()
    view.resize(900, 600)
    view.set_images(_image(), None)
    fit = view.image_rect()
    view.set_zoom(0.01)
    assert view.zoom == pytest.approx(ZOOM_LEVELS[0] * view.one_to_one())
    small = view.image_rect()
    assert small.width() < fit.width() and small.height() < fit.height()
    assert view._area().contains(small)  # più piccola di Fit: sta tutta dentro
    view.set_zoom(99.0)
    assert view.zoom == pytest.approx(ZOOM_LEVELS[-1] * view.one_to_one())
    area = view._area()
    start = view.image_rect().center()
    QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, start)
    for dx in (5000, -5000, 3000):
        QTest.mouseMove(view, start + QPoint(dx, dx))
        rect = view.image_rect()
        assert rect.left() <= area.left() and rect.right() >= area.right()
        assert rect.top() <= area.top() and rect.bottom() >= area.bottom()
    QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, start)
    view.toggle_zoom()
    assert view.zoom is None


def test_ctrl_wheel_zooms_and_fit_segment_follows(app, settings):
    w = _window(app, settings)
    develop = w.develop
    preview = develop.preview
    preview.set_images(_image(), None)
    point = preview.image_rect().center()
    event = QWheelEvent(QPointF(point), QPointF(preview.mapToGlobal(point)), QPoint(), QPoint(0, 360),
                        Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False)
    app.sendEvent(preview, event)
    assert preview.zoom is not None and develop.zoom_group.checkedId() == 1
    w.actions["zoom"].trigger()  # Z
    assert preview.zoom is None and develop.zoom_group.checkedId() == 0
    # il secondo pulsante (e Z) torna all'ULTIMO livello usato, non sempre a 1:1
    develop.zoom_group.button(1).click()
    assert preview.zoom == pytest.approx(preview.last_level * preview.one_to_one())
    develop.zoom_actions[1.0].trigger()  # 100% dal menu dei livelli
    assert preview.zoom == pytest.approx(preview.one_to_one()) and develop.zoom_group.button(1).text() == "100%"
    plain = QWheelEvent(QPointF(point), QPointF(preview.mapToGlobal(point)), QPoint(), QPoint(0, -120),
                        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    app.sendEvent(preview, plain)  # senza Ctrl la rotellina non tocca lo zoom
    assert preview.zoom == pytest.approx(preview.one_to_one())
    preview.positive = None


# --------------------------------------------------------------------------- anteprima ottimizzata

def test_optimized_preview_one_preference(app, settings, errors):
    """Pannellino e Impostazioni › Develop: la stessa preferenza, ricordata; spenta cambia la
    chiave delle richieste (niente anteprime dell'altra risoluzione dalla memoria)."""
    w = _window(app, settings)
    develop = w.develop
    assert develop.optimized and develop.optimized_box.isChecked()
    develop.optimized_box.click()
    assert not develop.optimized and settings.value(OPTIMIZED_KEY) in (False, "false")
    dialog = SettingsDialog(w)
    dialog.open_page("develop")
    assert not dialog.optimized.isChecked()
    dialog.optimized.setChecked(True)
    assert develop.optimized and develop.optimized_box.isChecked()
    dialog.reject()
    w.close()
    settings.setValue(OPTIMIZED_KEY, "boh")  # ERRORE VOLUTO: valore rovinato = accesa
    again = _window(app, settings)
    assert again.develop.optimized
    again.close()


# --------------------------------------------------------------------------- striscia

def test_filmstrip_filter_and_arrows(app, settings, tmp_path, errors):
    """Scelti / non scartati: gli altri spariscono dalla striscia tranne il fotogramma mostrato;
    le frecce saltano i nascosti; ricordato. ERRORE VOLUTO: nessun fotogramma scelto, e un
    valore rovinato nelle preferenze (= tutti)."""
    w = _window(app, settings)
    roll_id = _fake_roll(w, tmp_path)
    w.catalog.set_pick(roll_id, "B", REJECT)
    w.catalog.set_pick(roll_id, "D", PICK)
    develop = w.develop
    develop.open_frame(roll_id, "A")
    strip = develop.filmstrip
    shown = lambda: [strip.item(r).data(ROLE_NAME) for r in range(strip.count()) if not strip.item(r).isHidden()]
    develop.set_strip_filter(STRIP_UNREJECTED)
    assert shown() == ["A", "C", "D"]
    develop.move(1)
    assert develop.name == "C"
    develop.set_strip_filter(STRIP_PICKED)
    assert shown() == ["C", "D"]  # C resta: è quello mostrato
    develop.move(1)
    assert develop.name == "D"
    assert shown() == ["D"]
    w.catalog.set_pick(roll_id, "D", "")  # nessuno scelto: resta solo il mostrato
    develop.refresh_frames()
    assert shown() == ["D"]
    develop.move(1)
    develop.move(-1)
    assert develop.name == "D"
    assert settings.value(STRIP_FILTER_KEY) == STRIP_PICKED
    w.close()
    settings.setValue(STRIP_FILTER_KEY, "<rovinato>")
    again = _window(app, settings)
    again.develop.open_frame(roll_id, "A")
    assert again.develop.strip_filter == "all" and len(
        [r for r in range(again.develop.filmstrip.count()) if not again.develop.filmstrip.item(r).isHidden()]) == 4
    again.close()


# --------------------------------------------------------------------------- Ctrl+Z, reset, Rifletti, As shot

def test_undo_redo_reset_and_flip(app, settings, tmp_path, errors):
    """Un trascinamento (stesso cursore, movimenti vicini) è un passo; Ctrl+Z / Ctrl+Y per
    fotogramma; Reset annullabile; Rifletti dal menu. ERRORE VOLUTO: annulla e ripeti senza
    passi, annulla dopo aver cambiato fotogramma (vale la storia di quel fotogramma)."""
    w = _window(app, settings)
    roll_id = _fake_roll(w, tmp_path)
    develop = w.develop
    develop.open_frame(roll_id, "A")
    w.actions["undo"].trigger()  # nessun passo: niente
    w.actions["redo"].trigger()
    for value in (0.2, 0.4, 0.6):  # un trascinamento
        develop._edited(EDIT_ADJUSTMENT, "exposure", value)
    develop._edited(EDIT_ADJUSTMENT, "contrast", 20)
    assert develop.edit.adjustments["contrast"] == 20
    w.actions["undo"].trigger()
    assert develop.edit.adjustments.get("contrast", 0) == 0 and develop.edit.adjustments["exposure"] == 0.6
    w.actions["undo"].trigger()
    assert develop.edit.adjustments.get("exposure", 0) == 0
    w.actions["redo"].trigger()
    assert develop.edit.adjustments["exposure"] == 0.6
    assert w.catalog.frame_settings(roll_id, "A").adjustments["exposure"] == 0.6  # salvato subito
    w.actions["flip"].trigger()
    assert develop.edit.geometry.flip
    w.actions["reset"].trigger()
    assert not develop.edit.geometry.flip and develop.edit.adjustments.get("exposure", 0) == 0
    w.actions["undo"].trigger()
    assert develop.edit.geometry.flip and develop.edit.adjustments["exposure"] == 0.6
    develop.move(1)  # B: storia sua, vuota
    w.actions["undo"].trigger()
    assert develop.name == "B" and develop.edit.adjustments.get("exposure", 0) == 0
    develop.move(-1)
    w.actions["undo"].trigger()  # A: di nuovo la sua storia
    assert not develop.edit.geometry.flip
    # ERRORE VOLUTO: profilo pellicola cambiato per il rullino, poi Ctrl+Z: il profilo vecchio
    # non torna su un solo fotogramma (la storia del rullino si svuota)
    other = next(p for p in builtin_profiles() if p != develop.edit.profile.id)
    develop._edited(EDIT_ADJUSTMENT, "exposure", 0.3)
    develop._profile_chosen(other, confirm=False)
    w.actions["undo"].trigger()
    assert develop.edit.profile.id == other and develop.edit.adjustments["exposure"] == 0.3
    develop.flush_save()
    w.close()


def test_white_balance_as_shot_and_custom(app, settings, tmp_path, errors):
    w = _window(app, settings)
    roll_id = _fake_roll(w, tmp_path)
    develop = w.develop
    develop.open_frame(roll_id, "A")
    panel = develop.panel
    assert panel.wb_combo.currentText() == "As shot"
    panel.sliders["temperature"]._emit(6500)
    assert panel.wb_combo.currentText() == "Custom" and develop.edit.adjustments["temperature"] == 6500
    panel.wb_combo.activated.emit(0)  # "As shot"
    assert panel.wb_combo.currentText() == "As shot"
    assert develop.edit.adjustments.get("temperature", 5002) == panel.sliders["temperature"].parameter.default
    develop.flush_save()
    w.close()


# --------------------------------------------------------------------------- Esc, Tab, L, F

def test_escape_leaves_view_modes_one_at_a_time(app, settings, tmp_path, errors):
    w = _window(app, settings)
    roll_id = _fake_roll(w, tmp_path)
    develop = w.develop
    develop.open_frame(roll_id, "A")
    develop.preview.set_images(_image(), None)
    develop.preview.set_zoom(develop.preview.one_to_one())
    develop.set_compare("before_after")
    w.cycle_lights()
    esc = lambda: QTest.keyClick(develop.preview, Qt.Key_Escape)
    esc()
    assert w.lights.level == 0 and develop.compare == "before_after"
    esc()
    assert develop.compare == COMPARE_NONE and develop.preview.zoom is not None
    esc()
    assert develop.preview.zoom is None
    esc()  # nulla da chiudere: nessun errore
    w.toggle_full_preview()
    assert w.isFullScreen() and develop.filmstrip.isHidden() and w.topbar.isHidden()
    esc()
    assert not w.isFullScreen() and develop.filmstrip.isVisible() and w.topbar.isVisible()
    develop.preview.positive = None
    develop.flush_save()
    w.close()


def test_lights_cycle_and_full_preview_only_in_develop(app, settings, errors):
    w = _window(app, settings, LIBRARY)
    w.cycle_lights()
    w.toggle_full_preview()
    assert w.lights.level == 0 and w._full_preview is None  # nella Libreria non fanno nulla
    w.show_module(DEVELOP)
    levels = []
    for _ in range(3):
        w.actions["lights_out"].trigger()
        levels.append((w.lights.level, w.lights.isVisible()))
    assert levels == [(1, True), (2, True), (0, False)]
    w.actions["lights_out"].trigger()
    shot = w.centralWidget().grab().toImage()
    preview = w.develop.preview
    inside = preview.mapTo(w.centralWidget(), preview.rect().center())
    assert shot.pixelColor(5, 5).lightness() < 60  # testata velata
    assert shot.pixelColor(inside) != QColor(0, 0, 0) or preview.background == QColor(0, 0, 0)
    w.close()


def test_tab_on_preview_toggles_panels_shift_tab_does_not(app, settings, errors):
    w = _window(app, settings)
    develop = w.develop
    develop.preview.setFocus()
    QTest.keyClick(develop.preview, Qt.Key_Tab)
    assert not develop.left_panel.is_open and not develop.right_panel.is_open
    QTest.keyClick(develop.preview, Qt.Key_Tab)
    assert develop.left_panel.is_open and develop.right_panel.is_open
    develop.preview.setFocus()
    app.sendEvent(develop.preview, QKeyEvent(QEvent.KeyPress, Qt.Key_Backtab, Qt.ShiftModifier))
    assert develop.left_panel.is_open  # Maiusc+Tab: solo il focus
    w.show_module(LIBRARY)
    w.library.sheet.setFocus()
    QTest.keyClick(w.library.sheet, Qt.Key_Tab)
    assert not w.library.left_panel.is_open and not w.library.right_panel.is_open
    w.toggle_panels()
    assert w.library.left_panel.is_open
    w.close()


# --------------------------------------------------------------------------- Libreria

def test_escape_in_contact_sheet_clears_even_one(app, settings, tmp_path, errors):
    w = _window(app, settings, LIBRARY)
    roll_id = _fake_roll(w, tmp_path)
    lib = w.library
    lib.select_frame(roll_id, "B")
    sheet = lib.sheet
    assert len(sheet.selectedItems()) == 1
    QTest.keyClick(sheet, Qt.Key_Escape)
    assert sheet.selectedItems() == [] and lib.current_name() == "B"
    w.close()


def test_seen_badge_no_tooltip_and_flash(app, settings, tmp_path, monkeypatch, errors):
    """Il "!" grigio: nessun suggerimento (solo il clic); preso visione degli avvisi lampeggia
    (animazioni accese); con le animazioni spente nessun lampeggio."""
    from camera_oscura.catalog.thumbnails import FrameInfo
    w = _window(app, settings, LIBRARY)
    roll_id = _fake_roll(w, tmp_path)
    w.catalog.thumbnails.write_frame(roll_id, "A", FrameInfo(True, False, ("frame_cut",)))
    lib = w.library
    lib.reload_rolls(roll_id)
    lib.select_frame(roll_id, "A")
    lib.ack_check.setChecked(True)
    monkeypatch.setattr(motion, "ENABLED", True)
    monkeypatch.setattr(motion, "reduced_motion", lambda: False)
    monkeypatch.setattr(motion, "busy", None)
    lib._acknowledge() if hasattr(lib, "_acknowledge") else lib.ack_button.click()
    badge = lib.seen_badge
    assert badge.isVisible() and badge.toolTip() == "" and "more than usual" in badge.accessibleDescription()
    flashes = []
    end = time.perf_counter() + motion.FLASH_MS / 1000 + 0.6  # lampeggio in dissolvenza, più lento
    while time.perf_counter() < end:
        app.processEvents()
        flashes.append(badge.property("flash"))
        time.sleep(0.01)
    assert True in flashes and flashes[-1] is False and badge.styleSheet() == ""
    w.close()


# --------------------------------------------------------------------------- cache

def test_empty_the_cache_keeps_thumbnails_and_a_locked_file(tmp_path):
    """Solo le anteprime (.npz, .tmp) della cartella; miniature e misure restano. ERRORE
    VOLUTO: un file bloccato (aperto) resta, nessun errore; cartella che non esiste."""
    cache = PreviewCache(tmp_path / "cat_previews")
    assert cache.clear() == 0 and cache.size() == 0  # cartella mancante
    (cache.folder / "thumbnails" / "1").mkdir(parents=True)
    (cache.folder / "thumbnails" / "1" / "measures.json").write_text("{}")
    for name in ("a_1.npz", "b_2.npz", "c.tmp"):
        (cache.folder / name).write_bytes(b"0" * 1000)
    (cache.folder / "nota.txt").write_text("non mia")
    assert cache.size() == 3000
    locked = (cache.folder / "b_2.npz").open("rb")
    try:
        removed = cache.clear()
    finally:
        locked.close()
    left = sorted(p.name for p in cache.folder.iterdir())
    assert (cache.folder / "thumbnails" / "1" / "measures.json").exists() and "nota.txt" in left
    if sys.platform == "win32":
        assert removed == 2 and "b_2.npz" in left
    assert cache.clear() >= 0 and not list(cache.folder.glob("*.npz"))


def test_settings_cache_row(app, settings, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    w = _window(app, settings, LIBRARY)
    folder = w.catalog.previews.folder
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "x_1.npz").write_bytes(b"0" * 2_000_000)
    dialog = SettingsDialog(w)
    dialog.open_page("catalog")
    assert dialog.cache_size.text() == "2 MB"
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Cancel)
    dialog.clear_cache.click()
    assert (folder / "x_1.npz").exists()  # Annulla: nulla
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    dialog.clear_cache.click()
    assert not (folder / "x_1.npz").exists() and dialog.cache_size.text() == "0 MB"
    dialog.reject()
    w.close()


# --------------------------------------------------------------------------- menu

def test_menus_without_disabled_future_items(app, settings):
    """Le guide (v0.2) non sono più nel menu; nello Sviluppo tutte le voci funzionano."""
    w = _window(app, settings)
    help_texts = [a.text() for a in w.help_menu.actions() if not a.isSeparator()]
    assert help_texts == ["Keyboard Shortcuts", "About Camera Oscura"]
    disabled = [k for k, a in w.actions.items() if not a.isEnabled()]
    assert disabled == [], disabled
    w.close()


# --------------------------------------------------------------------------- con scansioni vere

from test_ui_develop import _copy_scans, _import, _preview_done, needs_roll  # noqa: E402


@pytest.mark.slow
@needs_roll
def test_full_resolution_preview_with_real_frames(app, tmp_path, errors):
    """"Optimized preview" spenta su scan_03 (copiata): anteprima dalla scansione
    intera, più grande di quella ottimizzata; 1:1 mostra un pixel dell'anteprima per pixel;
    riaccesa torna alla misura di prima. ERRORE VOLUTO: spenta e riaccesa in fretta."""
    window = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    try:
        roll_id = _import(app, window, _copy_scans(tmp_path / "scans"))
        window.open_in_develop(roll_id, "scan_03")
        develop = window.develop
        assert _preview_done(app, develop)
        small = develop.preview.positive.size()
        develop.set_optimized(False)
        develop.set_optimized(True)
        develop.set_optimized(False)
        assert _preview_done(app, develop, 120)
        big = develop.preview.positive.size()
        assert big.width() > small.width() * 1.5 and big.height() > small.height() * 1.5
        # La conversione intera resta in memoria (una sola): un cursore non la rilegge dal disco
        kept = [e for e in develop.job._conversions.values() if e["long_side"] is None]
        assert len(kept) == 1 and len(develop.job._conversions) == 1
        develop.zoom_group.button(1).click()
        rect = develop.preview.image_rect()
        assert (rect.width(), rect.height()) == (big.width(), big.height())
        develop.set_optimized(True)
        assert _preview_done(app, develop, 60) and develop.preview.positive.size() == small
        develop.flush_save()
    finally:
        window.close()


def test_going_to_library_leaves_full_preview_and_lights(app, settings, errors):
    """ERRORE VOLUTO: G (Libreria) con l'anteprima a tutto schermo o le luci spente: si esce da
    tutte e due, la Libreria resta usabile."""
    w = _window(app, settings)
    w.toggle_full_preview()
    w.cycle_lights()
    w.switch_module(LIBRARY)
    app.processEvents()
    assert w._full_preview is None and w.lights.level == 0 and w.topbar.isVisible() and not w.isFullScreen()
    w.close()
