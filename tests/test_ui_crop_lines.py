"""Le linee per comporre nel ritaglio a mano: geometria, menu, O e Maiusc+O, Impostazioni,
icone. Foto finte: qui il motore non serve."""
import math
import os
import sys
import shutil
from itertools import combinations

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QLineEdit

import camera_oscura.ui.develop.page as page
from camera_oscura.core.geometry import ManualCrop
from camera_oscura.ui.develop.crop_lines import (
    ICON_SIZE, LINE_KEY, LINE_KEYS, LINES_KEY, TURN_KEY, TURNS, composition, line_names, stored_line, stored_lines,
    stored_turns,
)
from camera_oscura.ui.dialogs.settings import PAGE_DEVELOP, PAGE_SHORTCUTS, SettingsDialog
from camera_oscura.ui.language import install_translation
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow
from camera_oscura.ui.themes.theme import THEME_IDS, icon_path, load_theme, svg_icon
from tests.test_ui_develop import _fake_roll, app, errors, window  # noqa: F401

SIZES = ((300.0, 200.0), (200.0, 300.0), (240.0, 240.0), (320.0, 180.0))
PHI = (1 + math.sqrt(5)) / 2
WHOLE = ManualCrop(0.5, 0.5, 1.0, 1.0)


def _points(key, turn, w, h):
    main, light = composition(key, turn, w, h)
    return [p for line in main + light for p in line]


# --------------------------------------------------------------------------- geometria
@pytest.mark.parametrize("key", LINE_KEYS)
@pytest.mark.parametrize("w, h", SIZES)
def test_lines_stay_inside_the_crop(key, w, h):
    for turn in range(TURNS.get(key, 1)):
        for x, y in _points(key, turn, w, h):
            assert -1e-6 <= x <= w + 1e-6 and -1e-6 <= y <= h + 1e-6


@pytest.mark.parametrize("key, parts", (("thirds", (1 / 3, 2 / 3)), ("golden_ratio", (1 - 1 / PHI, 1 / PHI))))
def test_thirds_and_golden_ratio_are_where_they_belong(key, parts):
    main, light = composition(key, 0, 300.0, 200.0)
    upright = sorted(a[0] for a, b in main if a[0] == b[0])
    level = sorted(a[1] for a, b in main if a[1] == b[1])
    assert upright == pytest.approx([300 * p for p in parts]) and level == pytest.approx([200 * p for p in parts])
    assert len(main) == 4 and not light


@pytest.mark.parametrize("w, h", SIZES)
def test_grid_cells_are_almost_square(w, h):
    main, _light = composition("grid", 0, w, h)
    columns = 1 + sum(a[0] == b[0] for a, b in main)
    rows = 1 + sum(a[1] == b[1] for a, b in main)
    assert min(columns, rows) == 6 and (w / columns) / (h / rows) == pytest.approx(1, abs=0.1)


@pytest.mark.parametrize("w, h", SIZES)
def test_diagonals_leave_every_corner_at_45_degrees(w, h):
    main, _light = composition("diagonals", 0, w, h)
    corners = {(0, 0), (w, 0), (0, h), (w, h)}
    assert {p for line in main for p in line} >= corners and len(main) == (2 if w == h else 4)
    for (x0, y0), (x1, y1) in main:
        assert abs(x1 - x0) == pytest.approx(abs(y1 - y0)) == pytest.approx(min(w, h))


@pytest.mark.parametrize("turn", range(2))
@pytest.mark.parametrize("w, h", SIZES)
def test_triangles_meet_the_diagonal_at_right_angles(turn, w, h):
    (a, b), *sides = composition("triangles", turn, w, h)[0]
    along = (b[0] - a[0], b[1] - a[1])
    assert abs(along[0]) == pytest.approx(w) and abs(along[1]) == pytest.approx(h) and len(sides) == 2
    for corner, foot in sides:
        assert corner[0] in (0, w) and corner[1] in (0, h)
        assert (foot[0] - corner[0]) * along[0] + (foot[1] - corner[1]) * along[1] == pytest.approx(0, abs=1e-6)
        assert (foot[0] - a[0]) * along[1] == pytest.approx((foot[1] - a[1]) * along[0])  # sulla diagonale


def test_spiral_is_one_curve_that_closes_on_a_different_corner_each_turn():
    w, h = 300.0, 200.0
    ends = []
    for turn in range(4):
        (curve,), light = composition("golden_spiral", turn, w, h)
        assert light and curve[0][0] in (0, w) and curve[0][1] == pytest.approx(h if turn < 2 else 0, abs=1e-6)
        steps = [math.dist(a, b) for a, b in zip(curve, curve[1:])]
        assert max(steps) < 25  # nessun salto tra un arco e l'altro
        ends.append((curve[-1][0] > w / 2, curve[-1][1] > h / 2))
    assert ends == [(True, True), (False, True), (False, False), (True, False)]  # in senso orario


@pytest.mark.parametrize("key", [k for k in LINE_KEYS if k not in TURNS])
def test_the_others_have_one_direction(key):
    assert composition(key, 0, 300.0, 200.0) == composition(key, 1, 300.0, 200.0)


# --------------------------------------------------------------------------- preferenze
@pytest.fixture
def prefs(tmp_path):
    return QSettings(str(tmp_path / "linee.ini"), QSettings.IniFormat)


def test_every_line_is_on_at_first(prefs):
    assert stored_lines(prefs) == LINE_KEYS and stored_line(prefs) == "thirds"


@pytest.mark.parametrize("value", ("", "xyz", "thirds2,,", 7, ["grid", "xyz"], b"\xff"))
def test_damaged_preferences_never_leave_an_empty_menu(prefs, value):
    """ERRORE VOLUTO: preferenze scritte a mano o rovinate."""
    prefs.setValue(LINES_KEY, value)
    prefs.setValue(LINE_KEY, value)
    assert stored_lines(prefs) and set(stored_lines(prefs)) <= set(LINE_KEYS)
    assert stored_line(prefs) in stored_lines(prefs)


# --------------------------------------------------------------------------- nello Sviluppo
@pytest.fixture
def cropping(app, window, tmp_path, monkeypatch):
    """A in ritaglio nell'app a schermo; il motore non parte (foto finte)."""
    monkeypatch.setattr(page, "scan_size", lambda path: (6000, 4000))
    roll_id = _fake_roll(window, tmp_path)
    window.resize(1500, 950)
    window.show()
    window.show_module(DEVELOP)
    d = window.develop
    d.open_frame(roll_id, "A")
    monkeypatch.setattr(d, "_request_preview", lambda *args, **kw: d._ensure_edit())
    d.preview.set_images(QImage(300, 200, QImage.Format_RGB32), None)
    d.start_crop()
    assert d.cropping
    grey = QImage(300, 200, QImage.Format_RGB888)
    grey.fill(QColor("#808080"))
    d.crop_view.set_image(grey)
    app.processEvents()
    return d


def _inside(view) -> bytes:
    """I pixel dentro il ritaglio, senza maniglie."""
    rect = view.screen_rect().toRect().adjusted(8, 8, -8, -8)
    image = view.grab(rect).toImage().convertToFormat(QImage.Format_RGB888)
    return bytes(image.constBits())


def test_o_goes_round_the_lines_and_shift_o_turns_them(cropping, errors):
    view, seen, crop = cropping.crop_view, [], cropping.crop_view.engine_crop()
    for key in LINE_KEYS:
        assert view.line == key == view.lines.currentData()
        before = _inside(view)
        seen.append(before)
        QTest.keyClick(view, Qt.Key_O, Qt.ShiftModifier)
        assert view.line == key and (_inside(view) != before) == (key in TURNS)
        for _ in range(TURNS.get(key, 1) - 1):
            QTest.keyClick(view, Qt.Key_O, Qt.ShiftModifier)
        assert _inside(view) == before  # giro completo
        QTest.keyClick(view, Qt.Key_O)
    assert view.line == LINE_KEYS[0] and len(set(seen)) == len(LINE_KEYS)
    assert cropping.cropping and view.engine_crop() == crop and not view.touched  # il ritaglio non cambia


def test_the_menu_chooses_the_line(cropping, errors):
    view = cropping.crop_view
    index = view.lines.findData("golden_spiral")
    view.lines.setCurrentIndex(index)
    view.lines.activated.emit(index)
    assert view.line == "golden_spiral" and stored_line(cropping.settings) == "golden_spiral"
    assert [view.lines.itemText(i) for i in range(view.lines.count())] == [line_names()[k] for k in LINE_KEYS]


@pytest.mark.skipif(sys.platform == "darwin" and os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                    reason="sul Mac lo schermo finto non ridà il focus; con quello vero passa")
@pytest.mark.parametrize("close", ("choose", "escape", "outside"))
@pytest.mark.parametrize("name", ("aspect", "lines"))
def test_arrows_move_the_crop_after_using_a_menu(cropping, app, errors, name, close):
    """Chiusa la lista la tastiera torna alla foto: ↓ sposta il ritaglio, non cambia la voce (nelle
    proporzioni cambiava anche il rettangolo)."""
    view = cropping.crop_view
    view.start((6000, 4000), 0, False, ManualCrop(0.5, 0.5, 0.5, 0.5), WHOLE)
    menu = getattr(view, name)
    QTest.mouseClick(menu, Qt.LeftButton)
    QTest.qWait(app.doubleClickInterval() + 50)  # prima Qt ignora il clic: lo crede quello che ha aperto la lista
    items = menu.view()
    assert items.isVisible()
    if close == "choose":
        QTest.mouseClick(items.viewport(), Qt.LeftButton, pos=items.visualRect(menu.model().index(2, 0)).center())
    elif close == "escape":
        QTest.keyClick(items, Qt.Key_Escape)
    else:
        QTest.mouseClick(items.window(), Qt.LeftButton, pos=items.window().rect().bottomRight() + QPoint(40, 40))
    QTest.qWait(50)
    assert not items.isVisible() and menu.currentIndex() == (2 if close == "choose" else 0)
    assert app.focusWidget() is view
    before, index = view.engine_crop(), menu.currentIndex()
    QTest.keyClick(app.focusWidget(), Qt.Key_Down)
    after = view.engine_crop()
    assert after.y > before.y and after.height == pytest.approx(before.height) and menu.currentIndex() == index


@pytest.mark.parametrize("name", ("aspect", "lines"))
def test_the_closed_menus_still_work_from_the_keyboard(cropping, app, errors, name):
    """Arrivati con Tab, le frecce scorrono le voci e il focus resta sul menu."""
    menu = getattr(cropping.crop_view, name)
    menu.setFocus(Qt.TabFocusReason)
    for index in (1, 2):
        QTest.keyClick(app.focusWidget(), Qt.Key_Down)
        assert app.focusWidget() is menu and menu.currentIndex() == index


def test_the_keys_work_from_the_panel_but_not_while_typing_nor_outside_the_crop(cropping, window, errors):
    """ERRORE VOLUTO: "o" scritta in un campo resta una lettera; senza ritaglio O non fa nulla."""
    view, field = cropping.crop_view, window.develop.roll_panel.findChild(QLineEdit)
    cropping.panel.copy_button.setFocus()
    QTest.keyClick(cropping.panel.copy_button, Qt.Key_O)
    assert view.line == "grid"
    field.clear()
    field.setFocus()
    QTest.keyClicks(field, "oO")
    assert field.text() == "oO" and view.line == "grid"
    cropping.end_crop(False)
    cropping.preview.setFocus()
    QTest.keyClick(cropping.preview, Qt.Key_O)
    window.show_module(LIBRARY)
    QTest.keyClick(window.library.sheet, Qt.Key_O)
    assert view.line == "grid" == stored_line(cropping.settings)


def _luminance(color: QColor) -> float:
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
               for c in (color.redF(), color.greenF(), color.blueF()))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("tone", (20, 128, 165, 235))  # ombre, medi, cielo, quasi bianco
def test_lines_stand_out_on_any_photo(cropping, errors, tone):
    """Attraversando ogni linea, tra il punto più chiaro e il più scuro almeno 3:1, anche nei quadrati
    leggeri della spirale; e la griglia, la più fitta, lascia libera quasi tutta la foto."""
    view = cropping.crop_view
    flat = QImage(300, 200, QImage.Format_RGB888)
    flat.fill(QColor(tone, tone, tone))
    view.set_image(flat)
    for key in ("grid", "golden_spiral"):
        view.set_lines(LINE_KEYS, key)
        image, rect = view.grab().toImage(), view.screen_rect()
        for group in filter(None, composition(key, 0, rect.width(), rect.height())):  # linee, poi quelle leggere
            found = []
            for line in group:
                for (x0, y0), (x1, y1) in zip(line, line[1:]):
                    length = math.dist((x0, y0), (x1, y1))
                    if length < 4:
                        continue
                    dx, dy = (x1 - x0) / length, (y1 - y0) / length
                    x, y = rect.x() + x0 + (x1 - x0) * 0.42, rect.y() + y0 + (y1 - y0) * 0.42  # non su un incrocio
                    across = [_luminance(image.pixelColor(int(x - dy * k / 2), int(y + dx * k / 2))) for k in range(-6, 7)]
                    found.append((max(across) + 0.05) / (min(across) + 0.05))
            assert len(found) > 4 and sorted(found)[len(found) // 10] >= 3, key
        if key == "grid":
            inside = rect.toRect().adjusted(8, 8, -8, -8)
            touched = [abs(image.pixelColor(x, y).red() - tone) > 8 for x in range(inside.left(), inside.right(), 3)
                       for y in range(inside.top(), inside.bottom(), 3)]
            assert sum(touched) / len(touched) < 0.12


def test_the_ruler_hides_the_lines(cropping, errors):
    view = cropping.crop_view
    view.set_ruler(True)
    shown = _inside(view)
    QTest.keyClick(view, Qt.Key_O)
    assert _inside(view) == shown and view.line == "grid"  # si sceglie lo stesso, si vede dopo
    view.set_ruler(False)
    assert _inside(view) != shown


def test_icons_stay_the_same_when_the_lines_turn(cropping, errors):
    view = cropping.crop_view
    view.set_lines(LINE_KEYS, "golden_spiral")
    icon = lambda: view.lines.itemIcon(view.lines.currentIndex()).pixmap(*ICON_SIZE).toImage()  # noqa: E731
    before = icon()
    QTest.keyClick(view, Qt.Key_O, Qt.ShiftModifier)
    assert icon() == before


@pytest.mark.parametrize("theme_id", THEME_IDS)
def test_the_open_list_is_readable(cropping, window, app, errors, theme_id):
    """Nella lista aperta le icone non si toccano e sulla voce accesa hanno il colore del suo testo."""
    window.set_theme(theme_id)
    colors, lines = load_theme(theme_id).colors, cropping.crop_view.lines
    lines.showPopup()
    app.processEvents()
    view = lines.view()
    rows = [view.visualRect(view.model().index(i, 0)) for i in range(lines.count())]
    assert all(b.top() - a.top() >= ICON_SIZE[1] + 6 for a, b in zip(rows, rows[1:]))
    assert view.viewport().rect().contains(rows[-1])  # tutte e sei in vista, senza scorrere
    for index, ink in ((0, "hover_ink"), (1, "text")):  # accesa, spenta
        image, wanted = view.viewport().grab(rows[index]).toImage(), QColor(colors[ink]).getRgb()[:3]
        near = sum(max(abs(a - b) for a, b in zip(image.pixelColor(x, y).getRgb(), wanted)) <= 4
                   for x in range(ICON_SIZE[0] + 6) for y in range(image.height()))
        assert near >= 2 * (ICON_SIZE[0] - 2)  # almeno i due lati lunghi del contorno
    lines.hidePopup()


def test_the_last_line_comes_back_after_a_restart(cropping, window, app, tmp_path, errors):
    QTest.keyClick(cropping.crop_view, Qt.Key_O)
    QTest.keyClick(cropping.crop_view, Qt.Key_O)
    cropping.settings.sync()
    (tmp_path / "riavvio").mkdir()  # un'altra cartella: il catalogo della prima finestra è aperto
    copy = shutil.copy(cropping.settings.fileName(), tmp_path / "riavvio" / "prefs.ini")
    again = MainWindow(QSettings(str(copy), QSettings.IniFormat))
    assert again.develop.crop_view.line == "diagonals"
    again.close()
    again.deleteLater()


def test_the_directions_come_back_after_a_restart(cropping, app, tmp_path, errors):
    """Il verso dei triangoli e l'angolo della spirale, ognuno il suo, come la linea."""
    view = cropping.crop_view
    for key, presses in (("triangles", 1), ("golden_spiral", 3)):
        view.set_lines(LINE_KEYS, key)
        for _ in range(presses):
            QTest.keyClick(view, Qt.Key_O, Qt.ShiftModifier)
    cropping.settings.sync()
    (tmp_path / "riavvio").mkdir()
    copy = shutil.copy(cropping.settings.fileName(), tmp_path / "riavvio" / "prefs.ini")
    again = MainWindow(QSettings(str(copy), QSettings.IniFormat))
    assert again.develop.crop_view.line_turns == {"triangles": 1, "golden_spiral": 3}
    again.close()
    again.deleteLater()


@pytest.mark.parametrize("value", ("", "xyz", "-1", "4", "1.5", ["1", "2"], b"\xff"))
def test_damaged_directions_start_from_the_first(prefs, value):
    """ERRORE VOLUTO: versi scritti a mano, fuori intervallo o rovinati."""
    for key in TURNS:
        prefs.setValue(TURN_KEY.format(key), value)
    assert stored_turns(prefs) == {"triangles": 0, "golden_spiral": 0}


@pytest.mark.parametrize("code", ("en", "it"))
def test_the_bar_fits_the_smallest_window(app, tmp_path, monkeypatch, errors, code):
    """ERRORE VOLUTO: finestra al minimo, con il tema e i testi veri: la barra non esce dalla foto e
    il menu ridotto alla sua icona ha ancora posto per lei."""
    installed = install_translation(app, code)
    w = MainWindow(QSettings(str(tmp_path / "stretta.ini"), QSettings.IniFormat))
    try:
        w.show()
        w.show_module(DEVELOP)
        w.resize(w.minimumWidth(), 760)
        app.processEvents()
        view = w.develop.crop_view
        view.blockSignals(True)  # nessuna foto aperta: la pagina non ha nulla da aggiornare
        view.start((6000, 4000), 0, False, WHOLE, WHOLE)
        app.processEvents()
        assert view.width() < (470 if sys.platform == "darwin" else 460) and view.done_button.text() == {"en": "Done", "it": "Fatto"}[code]
        assert view.plate.x() >= 0 and view.plate.geometry().right() < view.width()
        for button in (view.cancel_button, view.done_button, view.aspect, view.swap):
            assert button.width() >= button.sizeHint().width()
        assert ICON_SIZE[0] + 24 <= view.lines.width() < view.lines.sizeHint().width()
        assert view.lines.view().minimumWidth() >= view.lines.sizeHint().width()
        assert view.done_button.accessibleName() == {"en": "Done (Enter)", "it": "Fatto (Invio)"}[code]
        w.resize(1680, 900)
        app.processEvents()
        assert view.aspect_label.isVisible() and view.lines.width() == view.lines.sizeHint().width()
        assert "(" in view.done_button.text()
    finally:
        for translator in app.translators if installed else ():
            app.removeTranslator(translator)
        app.language = "en"
        w.close()
        w.deleteLater()


# --------------------------------------------------------------------------- Impostazioni
def test_settings_choose_the_menu_while_cropping(cropping, window, errors):
    view = cropping.crop_view
    QTest.keyClick(view, Qt.Key_O)  # griglia
    dialog = SettingsDialog(window)
    dialog.open_page(PAGE_DEVELOP)
    boxes = dialog.crop_lines
    assert list(boxes) == list(LINE_KEYS) and all(isinstance(b, QCheckBox) and b.isChecked() for b in boxes.values())
    boxes["grid"].setChecked(False)
    assert view.line == "thirds" and view.lines.findData("grid") < 0  # quella in uso sparisce: la prima
    boxes["triangles"].setChecked(False)
    seen = [view.line]
    for _ in range(4):
        QTest.keyClick(view, Qt.Key_O)
        seen.append(view.line)
    assert seen == ["thirds", "diagonals", "golden_ratio", "golden_spiral", "thirds"]
    for key in ("thirds", "diagonals", "golden_ratio", "golden_spiral"):
        boxes[key].setChecked(False)
    assert boxes["golden_spiral"].isChecked()  # ERRORE VOLUTO: l'ultima non si può togliere
    assert stored_lines(cropping.settings) == ("golden_spiral",) and view.line == "golden_spiral"
    QTest.keyClick(view, Qt.Key_O)
    assert view.line == "golden_spiral"
    dialog.close()


def test_the_keys_are_in_the_shortcut_list(window, app, errors):
    from PySide6.QtWidgets import QLabel
    dialog = SettingsDialog(window)
    dialog.open_page(PAGE_SHORTCUTS)
    texts = [label.text() for label in dialog.findChildren(QLabel)]
    assert "Crop: next composition lines" in texts and "Crop: turn the triangles or the spiral" in texts
    dialog.close()


# --------------------------------------------------------------------------- icone
def _alpha(key: str) -> np.ndarray:
    image = QImage(*ICON_SIZE, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    p = QPainter(image)
    QSvgRenderer(str(icon_path("lines_" + key))).render(p)
    p.end()
    return np.frombuffer(image.constBits(), np.uint8).reshape(ICON_SIZE[1], ICON_SIZE[0], 4)[..., 3].astype(int)


def test_icons_are_small_frames_and_none_looks_like_another(app):
    drawn = {key: _alpha(key) for key in LINE_KEYS}
    for key in LINE_KEYS:
        size = QSvgRenderer(str(icon_path("lines_" + key))).defaultSize()
        assert (size.width(), size.height()) == ICON_SIZE
        rows, columns = np.nonzero(drawn[key] > 200)
        assert np.ptp(columns) / np.ptp(rows) == pytest.approx(1.5)  # il contorno è 3:2, sui pixel interi
    for a, b in combinations(LINE_KEYS, 2):  # a dimensione reale: almeno un sesto dei pixel cambia
        assert (abs(drawn[a] - drawn[b]) > 96).sum() >= ICON_SIZE[0] * ICON_SIZE[1] / 6, (a, b)


@pytest.mark.parametrize("theme_id", THEME_IDS)
def test_icons_are_readable_in_both_themes(app, theme_id):
    colors = load_theme(theme_id).colors

    def light(name):
        rgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in QColor(name).getRgbF()[:3]]
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    for back in ("raised", "tipbg"):  # pulsante e lista aperta
        a, b = sorted((light(colors["text"]), light(colors[back])))
        assert (b + 0.05) / (a + 0.05) >= 4.5
    for key in LINE_KEYS:
        pixmap = svg_icon("lines_" + key, colors["text"], ICON_SIZE).pixmap(*ICON_SIZE)
        assert (pixmap.width(), pixmap.height()) == ICON_SIZE
        drawn, wanted = pixmap.toImage().pixelColor(0, 2).getRgb(), QColor(colors["text"]).getRgb()
        assert drawn == pytest.approx(wanted, abs=2)  # il lato del contorno è nel colore del testo, pieno
