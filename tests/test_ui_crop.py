"""Ritaglio a mano nello Sviluppo: il rettangolo e il righello da soli, poi nell'app
con mouse e tasti veri, la copia sugli altri fotogrammi e gli avvisi. Con gli errori voluti."""

from __future__ import annotations

import math
import sys
from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QComboBox, QLabel, QPushButton, QStyle, QStyleOptionButton, QToolButton,
)

import camera_oscura.ui.develop.page as page
from camera_oscura.catalog.thumbnails import FrameInfo
from camera_oscura.core.geometry import GeometrySettings, ManualCrop, automatic_crop
from camera_oscura.core.raw_io import scan_size
from camera_oscura.core.settings_io import settings_to_dict
from camera_oscura.ui.develop.crop_view import ASPECTS, FREE, MIN_SIDE, CropView, kept_inside, resized, straightening
from camera_oscura.ui.develop.preview import PreviewView
from camera_oscura.ui.keys import native_keys
from camera_oscura.ui.library.contact_sheet import ROLE_NAME
from camera_oscura.ui.library.page import warning_text
from camera_oscura.ui.main_window import DEVELOP, LIBRARY
from tests.test_ui_develop import (_copy_scans, _fake_roll, _import, _preview_done, _wait, app, errors,  # noqa: F401
                                   needs_roll, window)

SCAN = (6000, 4000)
WHOLE = ManualCrop(0.5, 0.5, 1.0, 1.0)
CENTRE = ManualCrop(0.5, 0.5, 0.5, 0.5)
ASPECT = {key: i for i, (key, _ratio) in enumerate(ASPECTS)}


# --------------------------------------------------------------------------- geometria pura
@pytest.mark.parametrize("turns", range(-3, 5))
def test_turned_and_mirrored_come_back(turns):
    crop = ManualCrop(0.3, 0.6, 0.4, 0.2, 7.0)
    back = crop.turned(turns).turned(-turns)
    assert back.to_dict() == pytest.approx(crop.to_dict())
    assert crop.mirrored().mirrored().to_dict() == pytest.approx(crop.to_dict())


def test_resize_keeps_the_opposite_corner_and_the_ratio():
    rect = (-300.0, -200.0, 300.0, 200.0)
    assert resized(rect, "rb", 60, 10, False, 50) == (-300, -200, 360, 210)
    left, top, right, bottom = resized(rect, "lt", -60, 0, True, 50)
    assert (right, bottom) == (300, 200) and (right - left) / (bottom - top) == pytest.approx(1.5)
    side = resized(rect, "r", 60, 0, True, 50)  # un lato con le proporzioni bloccate: l'altro asse dal centro
    assert side[1] == pytest.approx(-side[3]) and (side[2] - side[0]) / (side[3] - side[1]) == pytest.approx(1.5)


@pytest.mark.parametrize("zone", ("l", "r", "t", "b", "lt", "rt", "lb", "rb"))
@pytest.mark.parametrize("locked", (True, False))
def test_resize_never_collapses_or_flips(zone, locked):
    """ERRORE VOLUTO: trascinare oltre il lato opposto non rovescia il rettangolo."""
    far = 5000 * (1 if "l" in zone else -1), 5000 * (1 if "t" in zone else -1)
    left, top, right, bottom = resized((-300.0, -200.0, 300.0, 200.0), zone, *far, locked, 64)
    assert right - left >= 63.999 and bottom - top >= 63.999


def test_growing_stops_at_the_scan_edge():
    old, new = (-100.0, -100.0, 100.0, 100.0), (-100.0, -100.0, 900.0, 100.0)
    assert kept_inside(old, new, 0.0, 1000, 1000)[2] == pytest.approx(500)
    turned = kept_inside(old, new, 30.0, 1000, 1000)
    angle, corners = math.radians(30), [(turned[i], turned[j]) for i in (0, 2) for j in (1, 3)]
    reach = max(max(abs(math.cos(angle) * u - math.sin(angle) * v), abs(math.sin(angle) * u + math.cos(angle) * v))
                for u, v in corners)
    assert reach == pytest.approx(500)


@pytest.mark.parametrize("line, angle", [((100, 5), 2.86), ((-100, -5), 2.86), ((100, -5), -2.86),
                                         ((5, 100), -2.86), ((-5, -100), -2.86), ((-5, 100), 2.86)])
def test_ruler_reads_horizons_and_walls_either_way(line, angle):
    assert straightening(QPointF(0, 0), QPointF(*line)) == pytest.approx(angle, abs=0.01)


# --------------------------------------------------------------------------- il rettangolo sullo schermo
@pytest.fixture
def view(app):
    parent = PreviewView()
    parent.resize(1000, 700)
    crop = CropView(parent)
    parent.show()

    def start(rect=CENTRE, turns=0, flip=False, automatic=WHOLE):
        crop.start(SCAN, turns, flip, rect, automatic)
        size = SCAN if turns % 2 == 0 else SCAN[::-1]
        image = QImage(size[0] // 10, size[1] // 10, QImage.Format_RGB888)
        image.fill(QColor("#808080"))
        crop.set_image(image)
        return crop

    start.view = crop
    yield start
    parent.close()
    parent.deleteLater()


def _drag(view, a: QPointF, b: QPointF, steps: int = 6) -> None:
    QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, a.toPoint())
    for i in range(1, steps + 1):
        QTest.mouseMove(view, (a + (b - a) * i / steps).toPoint())
    QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, b.toPoint())


def test_handles_move_the_crop(view):
    v = view()
    v._aspect_chosen(FREE)
    before = v.screen_rect()
    _drag(v, before.bottomRight(), before.bottomRight() + QPointF(60, 30))
    after = v.screen_rect()
    assert after.topLeft().toPoint() == before.topLeft().toPoint()
    assert after.width() - before.width() == pytest.approx(60, abs=1.5)
    assert after.height() - before.height() == pytest.approx(30, abs=1.5)
    _drag(v, after.center(), after.center() + QPointF(-2000, 0))  # spostare: si ferma al bordo della scansione
    crop = v.engine_crop()
    assert crop.x == pytest.approx(crop.width / 2, abs=1e-6)
    assert v.screen_rect().width() == pytest.approx(after.width(), abs=0.5)


def test_locked_ratio_survives_a_drag_past_the_edge(view):
    v = view()
    v._aspect_chosen(ASPECT["3:2"])
    rect = v.screen_rect()
    _drag(v, rect.bottomRight(), rect.bottomRight() + QPointF(900, 40))
    assert v._ratio(v.fitted()) == pytest.approx(1.5, rel=1e-3)
    _drag(v, v.screen_rect().bottomRight(), v.screen_rect().topLeft() + QPointF(1, 1))
    assert min(v.screen_rect().width(), v.screen_rect().height()) >= MIN_SIDE - 0.5  # si afferra ancora


def test_dragging_outside_turns_the_photo_with_the_mouse(view):
    v = view()
    centre, radius = v.screen_rect().center(), 280
    end = QPointF(radius * math.cos(math.radians(10)), radius * math.sin(math.radians(10)))
    assert v.zone_at(centre + QPointF(radius, 0)) == "turn"
    _drag(v, centre + QPointF(radius, 0), centre + end)  # in senso orario
    assert v.shown_angle() == pytest.approx(10, abs=0.3)
    assert v.engine_crop().angle == pytest.approx(-10, abs=0.3)
    v.undo()
    assert v.engine_crop() == CENTRE and not v.touched


def test_a_click_is_not_a_change(view):
    """ERRORE VOLUTO: senza il controllo un clic a vuoto trasformerebbe il ritaglio automatico in uno a mano."""
    v = view()
    QTest.mouseClick(v, Qt.LeftButton, Qt.NoModifier, v.screen_rect().center().toPoint())
    v.set_ruler(True)
    QTest.mouseClick(v, Qt.LeftButton, Qt.NoModifier, v.screen_rect().center().toPoint())
    assert not v.touched and v.engine_crop() == CENTRE and v.ruler


@pytest.mark.parametrize("flip", (False, True))
def test_ruler_makes_the_line_level(view, flip):
    v = view(flip=flip)
    v.set_ruler(True)
    at = v.screen_rect().center()
    _drag(v, at - QPointF(100, 10), at + QPointF(100, 10))  # orizzonte che scende verso destra di 5,7°
    assert v.shown_angle() == pytest.approx(-math.degrees(math.atan(0.1)), abs=0.1)
    assert not v.ruler  # un raddrizzamento, poi si torna al rettangolo
    v.set_ruler(True)  # ora quella linea è orizzontale: tirarla di nuovo non cambia nulla
    _drag(v, at - QPointF(100, 0), at + QPointF(100, 0))
    assert v.shown_angle() == pytest.approx(-math.degrees(math.atan(0.1)), abs=0.1)


@pytest.mark.parametrize("turns, flip", [(1, False), (3, False), (0, True), (1, True)])
def test_orientation_keeps_the_same_part_of_the_scan(view, turns, flip):
    start = ManualCrop(0.3, 0.6, 0.4, 0.2, 7.0)
    v = view(start)
    v.set_orientation(turns, flip)
    assert v.engine_crop().to_dict() == pytest.approx(start.to_dict(), abs=1e-6)
    size = SCAN if turns % 2 == 0 else SCAN[::-1]
    assert (v.image.width(), v.image.height()) == (size[0] // 10, size[1] // 10)
    assert v.shown_angle() == pytest.approx(7.0 if flip else -7.0)


def test_aspects_keep_the_area_and_the_orientation(view):
    v = view(ManualCrop(0.5, 0.5, 0.3, 0.6))  # verticale: 1800 × 2400
    area = 0.3 * 0.6
    v._aspect_chosen(ASPECT["16:9"])
    assert v._ratio(v.fitted()) == pytest.approx(9 / 16, rel=1e-3)
    assert v.fitted().width * v.fitted().height == pytest.approx(area, rel=1e-3)
    v.swap.click()
    assert v._ratio(v.fitted()) == pytest.approx(16 / 9, rel=1e-3)
    v.undo()
    v.undo()
    assert v.engine_crop() == ManualCrop(0.5, 0.5, 0.3, 0.6) and v.aspect.currentIndex() == ASPECT["free"]


def test_keyboard_does_everything_the_mouse_does(view):
    v = view()
    v._aspect_chosen(FREE)
    QTest.keyClick(v, Qt.Key_Right)
    small = v.engine_crop().x - 0.5
    QTest.keyClick(v, Qt.Key_Right, Qt.ShiftModifier)
    assert small > 0 and v.engine_crop().x - 0.5 == pytest.approx(small * 11, rel=1e-3)
    width = v.engine_crop().width
    QTest.keyClick(v, Qt.Key_Left, Qt.ControlModifier)
    assert v.engine_crop().width < width
    answers = []
    v.finished.connect(answers.append)
    QTest.keyClick(v, Qt.Key_Return)
    QTest.keyClick(v, Qt.Key_Escape)
    assert answers == [True, False]


@pytest.mark.parametrize("width", (320, 420, 560, 1000))
def test_plate_stays_inside_a_narrow_preview(view, width):
    v = view()
    v.parentWidget().resize(width, 500)
    assert v.width() == width
    if width >= 560:
        assert v.plate.x() >= 0 and v.plate.geometry().right() < width
    assert v.done_button.isVisibleTo(v) and v.cancel_button.isVisibleTo(v)


@pytest.mark.parametrize("width", (402, 440, 480, 520, 640, 1100))  # 402 = la più stretta che la finestra permette
def test_crop_bar_only_has_what_cropping_needs(view, width):
    """Proporzioni, scambio, linee, Annulla e Fatto, su una riga e interi anche con la finestra stretta;
    la misura si legge in alto a destra, non nella barra, e la foto non finisce sotto la barra."""
    v = view()
    v.set_image(QImage(300, 200, QImage.Format_RGB32))
    v.parentWidget().resize(width, 560)
    QApplication.processEvents()
    buttons = [v.aspect, v.swap, v.lines, v.cancel_button, v.done_button]
    assert {b for kind in (QPushButton, QToolButton, QComboBox) for b in v.plate.findChildren(kind)} == set(buttons)
    assert v.plate.x() >= 0 and v.plate.geometry().right() < width and v.plate.height() < 60
    assert all(b.isVisibleTo(v) and b.width() >= b.minimumSizeHint().width() for b in buttons if b is not v.lines)
    named = v.lines.width() == v.lines.sizeHint().width()  # il nome accanto all'icona
    shown = v.aspect_label.isVisibleTo(v), named, "(" in v.done_button.text() and "(" in v.cancel_button.text()
    assert shown == tuple(sorted(shown))  # sparisce una cosa per volta: scritta, nome delle linee, tasti
    assert (width < 1100 or all(shown)) and (width > 402 or not shown[0])
    assert v._area().bottom() < v.plate.y()
    assert "px" in v.size_text and not any("px" in label.text() for label in v.plate.findChildren(QLabel))
    corner = QRect(width - 120, 9, 100, 18)
    with_size = v.grab(corner).toImage()
    v.size_text = ""
    assert v.grab(corner).toImage() != with_size


@pytest.mark.parametrize("language", ("en", "it"))
def test_paste_buttons_fit_the_narrowest_panel(app, window, five, errors, language):
    """Copia, Incolla con il numero, la freccia (attaccata e alta uguale) e Automatico, interi."""
    d, _roll_id, _crops = five
    panel = d.panel
    window.resize(window.minimumWidth(), 900)
    window.show()
    window.show_module(DEVELOP)
    panel.geometry.header.setChecked(True)
    panel.set_paste(True, 36)
    if language == "it":  # i testi più lunghi della traduzione, senza cambiare lingua a tutta l'app
        for button, text in ((panel.copy_button, "Copia ritaglio"), (panel.paste_button, "Incolla su 36 foto"),
                             (panel.automatic_button, "Torna all'automatico")):
            button.setText(text)
    app.processEvents()
    for button in (panel.copy_button, panel.paste_button, panel.automatic_button):
        assert button.isVisible() and button.width() >= button.fontMetrics().horizontalAdvance(button.text()) + 12
    right = panel.crop_button.geometry().right()
    paste, arrow = panel.paste_button.geometry(), panel.paste_more.geometry()
    assert (arrow.top(), arrow.height()) == (paste.top(), paste.height()) and arrow.left() == paste.right() + 1
    assert arrow.right() == right == panel.automatic_button.geometry().right()
    assert panel.copy_button.y() > panel.crop_button.y() and panel.automatic_button.y() > paste.bottom()


def test_the_paste_arrow_is_grey_when_off(window, five, errors):
    """ERRORE VOLUTO: freccia chiara anche da spenta."""
    d, _roll_id, _crops = five
    icon, colors = d.panel.paste_more.icon(), d.panel.colors

    def ink(mode):
        image = icon.pixmap(QSize(22, 22), mode).toImage()
        return max((image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())),
                   key=lambda c: c.alpha()).name()
    assert ink(QIcon.Normal) == QColor(colors["text"]).name()
    assert ink(QIcon.Disabled) == QColor(colors["text3"]).name()


def test_automatic_is_always_there_and_grey_without_a_manual_crop(window, five, errors, monkeypatch):
    d, roll_id, crops = five
    button = d.panel.automatic_button
    assert button.isEnabled()  # A ha un ritaglio a mano
    d.open_frame(roll_id, "B")
    assert not button.isEnabled() and not button.isHidden()
    button.click()  # ERRORE VOLUTO: spento non fa nulla
    assert crops() == BEFORE
    d.open_frame(roll_id, "A")
    button.click()
    assert crops()["A"] is None and not button.isEnabled() and not button.isHidden()
    d.undo()
    assert crops()["A"] == COPIED and button.isEnabled()

    d.open_frame(roll_id, "B")  # mentre si ritaglia: si accende appena si tocca il rettangolo
    d.preview.set_images(QImage(300, 200, QImage.Format_RGB32), None)
    monkeypatch.setattr(d, "_request_preview", lambda *args, **kw: None)  # foto finte: niente da sviluppare
    d.start_crop()
    assert d.cropping and not button.isEnabled()
    QTest.keyClick(d.crop_view, Qt.Key_Left, Qt.ControlModifier)
    assert d.crop_view.touched and button.isEnabled()
    button.click()
    assert not d.cropping and not button.isEnabled() and crops()["B"] is None


# --------------------------------------------------------------------------- avvisi e spunte
@pytest.mark.parametrize("theme", ("camera_oscura", "tavolo_luminoso"))
def test_disabled_toggle_does_not_look_active(app, window, theme):
    """ERRORE VOLUTO: una spunta che non agisce disegnata identica a una accesa. Con il
    tema dell'app: accesa si vede il segno, spenta la casella è vuota (un solo colore dentro)."""
    window.set_theme(theme)
    window.show()
    window.show_module(DEVELOP)
    window.develop.panel.geometry.header.setChecked(True)
    app.processEvents()
    row = window.develop.panel.geometry_rows["crop"]
    inside = {}
    for enabled in (True, False):
        row.set_state(True, "", enabled=enabled)
        option = QStyleOptionButton()
        row.box.initStyleOption(option)
        rect = row.box.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, row.box).adjusted(3, 3, -3, -3)
        image = row.box.grab(rect).toImage()
        inside[enabled] = {image.pixel(x, y) for x in range(image.width()) for y in range(image.height())}
        assert row.box.isChecked()  # la scelta resta: torna valida con "Back to automatic"
    assert len(inside[True]) > 1 and len(inside[False]) == 1


def _save_crop(window, roll_id, name, crop) -> None:
    settings = window.catalog.frame_settings(roll_id, name)
    window.catalog.set_frame_settings(roll_id, name, replace(settings, geometry=replace(settings.geometry, manual_crop=crop)))


def test_warnings_follow_the_manual_crop(window, tmp_path, errors):
    """Ritagliato a mano: via gli avvisi del ritaglio automatico; se il fotogramma non era stato
    trovato resta quello della rimisura, in Libreria e nello Sviluppo; tornano con l'automatico."""
    roll_id = _fake_roll(window, tmp_path)
    store = window.catalog.thumbnails
    store.write_frame(roll_id, "A", FrameInfo(True, True, ("frame_cut",)))
    store.write_frame(roll_id, "B", FrameInfo(False, False, ("frame_crop_rejected",)))
    for name in "AB":
        _save_crop(window, roll_id, name, CENTRE)
    window.library.show_roll(roll_id)
    window.develop.open_frame(roll_id, "A")
    for view in (window.library, window.develop):
        assert view._warning_codes("A") == []
        assert view._warning_codes("B") == ["crop_needs_remeasure"]
    window.develop.open_frame(roll_id, "B")
    assert "Frame not found" not in window.develop.chip.text()
    assert not window.develop.panel.remeasure_note.isHidden()
    assert "measure the roll again" in warning_text("crop_needs_remeasure")
    store.write_frame(roll_id, "B", FrameInfo(False, True, ("frame_crop_rejected",), measured_crop=CENTRE.to_dict()))
    assert window.develop._warning_codes("B") == []  # rimisurato con questo ritaglio
    _save_crop(window, roll_id, "B", None)
    window.develop.edit = window.catalog.frame_settings(roll_id, "B")
    window.develop.refresh_frames()
    assert window.develop._warning_codes("B") == ["frame_crop_rejected", "crop_needs_remeasure"]


def test_panel_says_what_is_off(window, tmp_path):
    roll_id = _fake_roll(window, tmp_path)
    _save_crop(window, roll_id, "A", CENTRE)
    window.develop.open_frame(roll_id, "A")
    panel = window.develop.panel
    panel.set_crop_state(True, False, False, 3.0, False)
    for key in ("crop", "straighten"):
        assert not panel.geometry_rows[key].box.isEnabled()
    assert not panel.geometry_sliders["inset"].isEnabled() and not panel.crop_note.isHidden()
    panel.set_crop_state(False, False, False, None, False)
    assert panel.crop_note.isHidden() and not panel.automatic_button.isHidden()


def test_crop_without_a_photo_does_nothing(window, tmp_path, errors):
    """ERRORE VOLUTO: R senza rullini, e su scansioni che non si leggono: niente ritaglio, niente crash."""
    window.show_module(DEVELOP)
    window.develop.toggle_crop()
    assert not window.develop.cropping
    roll_id = _fake_roll(window, tmp_path)
    window.develop.open_frame(roll_id, "A")
    window.develop.panel.crop_button.click()
    assert not window.develop.cropping and not window.develop.panel.crop_button.isChecked()
    assert scan_size(tmp_path / "finte" / "A.CR3") is None


# --------------------------------------------------------------------------- copia e incolla
@pytest.fixture
def five(window, tmp_path, monkeypatch):
    """Cinque scansioni finte: B come A, C quadrata, D illeggibile, E con lo stesso rapporto. A ed E
    ritagliate a mano, B girata e specchiata."""
    from camera_oscura.core.roll_batch import ImportSession, import_roll_data
    folder = tmp_path / "copia"
    folder.mkdir()
    for name in "ABCDE":
        (folder / f"{name}.CR3").write_bytes(b"x")
    window.library.auto_resume = False
    roll_id = window.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"), folder, "copia")
    window.library.reload_rolls(roll_id)
    sizes = {"A": SCAN, "B": SCAN, "C": (4000, 4000), "D": None, "E": (3000, 2000)}
    monkeypatch.setattr(page, "scan_size", lambda path: sizes[path.stem])
    _save_crop(window, roll_id, "A", COPIED)
    _save_crop(window, roll_id, "E", OLD)
    settings = window.catalog.frame_settings(roll_id, "B")
    window.catalog.set_frame_settings(roll_id, "B", replace(settings, geometry=replace(settings.geometry, rotation=1, flip=True)))
    window.develop.open_frame(roll_id, "A")
    monkeypatch.setattr(window.develop, "can_rotate", lambda: True)
    crops = lambda: {n: window.catalog.frame_settings(roll_id, n).geometry.manual_crop for n in "ABCDE"}  # noqa: E731
    return window.develop, roll_id, crops


COPIED, OLD = ManualCrop(0.4, 0.6, 0.3, 0.3, 5.0), ManualCrop(0.5, 0.5, 0.2, 0.2)
BEFORE = {"A": COPIED, "B": None, "C": None, "D": None, "E": OLD}


def _select(develop, names: str) -> None:
    for row in range(develop.filmstrip.count()):
        develop.filmstrip.item(row).setSelected("ABCDE"[row] in names)


def test_paste_skips_and_undoes(window, five, errors):
    """Incolla su tutto il rullino: stessa posizione e misura, rotazione e Rifletti restano; altre
    proporzioni e scansioni illeggibili saltate e dette; Ctrl+Z rimette tutti com'erano."""
    d, roll_id, crops = five
    d.panel.copy_button.click()
    assert crops() == BEFORE and d.edit.geometry.manual_crop == COPIED  # copiare non cambia nulla
    d.paste_menu().actions()[-1].trigger()
    assert crops() == {"A": COPIED, "B": COPIED, "C": None, "D": None, "E": COPIED}
    kept = window.catalog.frame_settings(roll_id, "B").geometry
    assert (kept.rotation, kept.flip) == (1, True)
    text = d.note.label.text()
    assert "3 frames" in text and native_keys("Ctrl+Z") in text and "proportions: C." in text and "read: D." in text
    assert {"B", "E"} <= set(d.stale_thumbnails) and not {"C", "D"} & set(d.stale_thumbnails)
    d.undo()
    assert crops() == BEFORE
    d.redo()
    assert crops()["B"] == COPIED and crops()["E"] == COPIED


def test_paste_button_says_where(window, five, errors):
    """Spento finché non si copia (ERRORE VOLUTO: incollare senza aver copiato non fa nulla); poi il
    fotogramma mostrato, o i selezionati se sono più di uno, con il numero nel pulsante."""
    d, roll_id, crops = five
    bar = d.panel
    assert not bar.paste_button.isEnabled() and not bar.paste_more.isEnabled()
    d.paste_crop(list("ABCDE"))
    assert crops() == BEFORE and d.note.isHidden()
    bar.copy_button.click()
    assert bar.paste_button.isEnabled() and bar.paste_more.isEnabled()
    assert bar.paste_button.text() == "Paste crop"
    assert [a.text() for a in d.paste_menu().actions()] == ["To the whole roll (5)"]

    d.open_frame(roll_id, "B")  # il ritaglio copiato resta cambiando fotogramma
    assert bar.paste_button.isEnabled()
    bar.paste_button.click()
    assert crops() == {**BEFORE, "B": COPIED} and d.edit.geometry.manual_crop == COPIED
    assert "1 frame." in d.note.label.text() and not d.note.isHidden()
    d.undo()
    assert crops() == BEFORE and d.edit.geometry.manual_crop is None
    d.redo()
    assert d.edit.geometry.manual_crop == COPIED
    d.undo()

    _select(d, "BE")
    assert bar.paste_button.text() == "Paste on 2 photos"
    assert [a.text() for a in d.paste_menu().actions()] == ["To the 2 selected frames", "To the whole roll (5)"]
    bar.paste_button.click()
    assert crops() == {**BEFORE, "B": COPIED, "E": COPIED}
    d.undo()  # un passo solo per tutti, anche quello mostrato
    assert crops() == BEFORE and d.edit.geometry.manual_crop is None
    _select(d, "E")  # uno solo, ma non quello mostrato: si incolla su quello che si vede
    assert bar.paste_button.text() == "Paste crop"
    bar.paste_button.click()
    assert crops() == {**BEFORE, "B": COPIED}


@pytest.mark.parametrize("where", "ABE")
def test_one_undo_takes_back_the_whole_paste(window, five, errors, where):
    """Incollare su tutto il rullino è UNA azione, anche passando a un'altra foto: si annulla e si rifà per intero da qualunque foto, e non resta altrove."""
    d, roll_id, crops = five
    pasted = {"A": COPIED, "B": COPIED, "C": None, "D": None, "E": COPIED}
    d.copy_crop()
    d.paste_crop(list("ABCDE"))
    d.open_frame(roll_id, where)
    d.undo()
    assert crops() == BEFORE and d.edit.geometry.manual_crop == BEFORE[where]
    for name in "ABE":  # già annullata: da nessuna foto si annulla una seconda volta
        d.open_frame(roll_id, name)
        d.undo()
    assert crops() == BEFORE
    d.redo()  # e si rifà tutta, da un'altra foto ancora
    assert crops() == pasted
    d.open_frame(roll_id, "B")
    d.undo()
    assert crops() == BEFORE


def test_undoing_a_paste_keeps_later_edits(window, five, errors):
    """Annullando da un'altra foto restano le regolazioni fatte dopo, e il ritaglio cambiato a mano
    dopo l'incolla; i loro Ctrl+Z non rimettono il ritaglio incollato."""
    d, roll_id, crops = five
    d.copy_crop()
    d.paste_crop(list("ABCDE"))
    d.open_frame(roll_id, "B")
    d._edited("adjustment", "exposure", 1.0)
    d.open_frame(roll_id, "E")
    d._edited("geometry", "manual_crop", WHOLE)
    d.open_frame(roll_id, "A")
    d.undo()
    assert crops() == {**BEFORE, "E": WHOLE}
    assert window.catalog.frame_settings(roll_id, "B").adjustments["exposure"] == 1.0
    d.open_frame(roll_id, "B")
    d.undo()
    assert d.edit.adjustments["exposure"] == 0.0 and d.edit.geometry.manual_crop is None
    d.open_frame(roll_id, "E")
    d.undo()
    assert crops() == BEFORE
    d.open_frame(roll_id, "A")
    d.redo()
    assert crops() == {"A": COPIED, "B": COPIED, "C": None, "D": None, "E": COPIED}
    d.open_frame(roll_id, "B")  # rifatto anche dove c'erano altre modifiche: si annulla di nuovo da lì
    d.undo()
    assert crops() == BEFORE


def _strip_click(develop, name: str, modifiers=Qt.NoModifier, double: bool = False) -> None:
    """Un clic vero sulla striscia, con un piccolo movimento a pulsante premuto."""
    strip = develop.filmstrip
    item = next(strip.item(r) for r in range(strip.count()) if strip.item(r).data(ROLE_NAME) == name)
    strip.scrollToItem(item)
    at = strip.visualItemRect(item).center()
    QTest.mousePress(strip.viewport(), Qt.LeftButton, modifiers, at)
    move = QMouseEvent(QEvent.MouseMove, QPointF(at + QPoint(3, 2)), strip.viewport().mapToGlobal(QPointF(at + QPoint(3, 2))),
                       Qt.NoButton, Qt.LeftButton, modifiers)
    QApplication.sendEvent(strip.viewport(), move)
    QTest.mouseRelease(strip.viewport(), Qt.LeftButton, modifiers, at + QPoint(3, 2))
    if double:  # il secondo clic: QTest manda solo quello
        QTest.mouseDClick(strip.viewport(), Qt.LeftButton, modifiers, at)
        QTest.mouseRelease(strip.viewport(), Qt.LeftButton, modifiers, at)


@pytest.fixture
def cropping(app, window, five, monkeypatch):
    """A in ritaglio nell'app a schermo (foto finte: niente da sviluppare), con il rettangolo già mosso."""
    d, _roll_id, crops = five
    window.resize(1500, 950)
    window.show()
    window.show_module(DEVELOP)
    app.processEvents()
    d.preview.set_images(QImage(300, 200, QImage.Format_RGB32), None)
    monkeypatch.setattr(d, "_request_preview", lambda *args, **kw: d._ensure_edit())
    d.copy_crop()
    d.start_crop()
    QTest.keyClick(d.crop_view, Qt.Key_Right)
    assert d.cropping and d.crop_view.touched
    return d, crops


def test_picking_on_the_strip_keeps_the_crop(cropping, errors):
    """Ritagliando, Ctrl+clic e Maiusc+clic scelgono e basta: foto, rettangolo e focus restano, anche
    togliendo dalla selezione la foto che si ritaglia. Incolla va sui selezionati."""
    d, crops = cropping
    moved = d.crop_view.engine_crop()
    current = d.filmstrip.currentItem()

    def still_there(names):
        assert d.selected_names() == list(names)
        assert d.cropping and d.name == "A" and d.crop_view.engine_crop() == moved
        assert d.filmstrip.currentItem() is current and QApplication.focusWidget() is d.crop_view
    _strip_click(d, "B", Qt.ControlModifier)
    still_there("AB")
    assert "2 photos" in d.panel.paste_button.text()
    _strip_click(d, "B", Qt.ControlModifier, double=True)  # due clic veloci: tolta e rimessa sono due scelte
    _strip_click(d, "E", Qt.ShiftModifier)  # dall'ultima scelta con Ctrl
    still_there("ABCDE")
    _strip_click(d, "C", Qt.ShiftModifier)  # l'intervallo si accorcia
    still_there("ABC")
    for name in "CAE":
        _strip_click(d, name, Qt.ControlModifier)
    still_there("BE")  # la foto che si ritaglia non è più scelta, ma è sempre lei
    d.panel.paste_button.click()
    assert crops() == {**BEFORE, "A": moved, "B": COPIED, "E": COPIED}  # il ritaglio mosso resta su A


def test_paste_goes_to_the_only_selected_photo(window, cropping, errors):
    """Scelta solo B mentre si ritaglia A: Incolla va su B, anche con la scorciatoia e a ritaglio finito."""
    d, crops = cropping
    moved = d.crop_view.engine_crop()
    for name in "BA":
        _strip_click(d, name, Qt.ControlModifier)
    assert d.selected_names() == ["B"] and d.name == "A"
    d.end_crop(True)
    window.actions["paste_crop"].trigger()
    assert crops() == {**BEFORE, "A": moved, "B": COPIED}


def test_shift_click_skips_the_photos_the_filter_hides(cropping, errors):
    d, _crops = cropping
    for row in (1, 3):  # B e D nascoste dal filtro della striscia
        d.filmstrip.item(row).setHidden(True)
    _strip_click(d, "E", Qt.ShiftModifier)
    assert d.selected_names() == ["A", "C", "E"] and d.cropping and d.name == "A"


def test_a_plain_click_still_changes_photo(cropping, errors):
    """Il clic semplice conferma il ritaglio e passa all'altra foto; e fuori dal ritaglio Ctrl+clic
    porta ancora l'anteprima sulla foto cliccata."""
    d, crops = cropping
    moved = d.crop_view.engine_crop()
    _strip_click(d, "B")
    assert not d.cropping and d.name == "B" and d.selected_names() == ["B"]
    d.flush_save()
    assert crops()["A"] == moved
    d.preview.set_images(QImage(300, 200, QImage.Format_RGB32), None)
    d.start_crop()
    _strip_click(d, "C", Qt.ControlModifier)
    _strip_click(d, "B", Qt.ControlModifier, double=True)  # su quella aperta con un clic: tolta e rimessa
    assert d.selected_names() == ["B", "C"] and d.cropping and d.name == "B"
    d.end_crop(False)
    _strip_click(d, "B")
    _strip_click(d, "E", Qt.ControlModifier)
    assert d.name == "E" and d.selected_names() == ["B", "E"]


def test_the_note_floats_above_the_bar(app, window, five, errors):
    """L'esito in un riquadro appena sopra la barra che si vede, che non prende mouse né focus ed
    esce da solo; ERRORE VOLUTO: Ctrl+Shift+V senza aver copiato lo dice, e non cambia nulla."""
    d, _roll_id, crops = five
    window.resize(1500, 950)
    window.show()
    window.show_module(DEVELOP)
    app.processEvents()
    window.actions["paste_crop"].trigger()
    assert "Copy a crop first" in d.note.label.text() and d.note.isVisible() and crops() == BEFORE
    assert window.actions["copy_crop"].shortcut().toString() == "Ctrl+Shift+C"
    window.actions["copy_crop"].trigger()
    assert d.copied_crop[0] == COPIED and "copied" in d.note.label.text()
    _select(d, "ABE")
    window.actions["paste_crop"].trigger()
    assert crops() == {**BEFORE, "B": COPIED, "E": COPIED}
    note, bar = d.note.geometry(), d.plate.geometry()
    assert "3 frames" in d.note.label.text()
    assert 0 < bar.top() - note.bottom() < 15 and abs(note.center().x() - d.preview.width() / 2) <= (2 if sys.platform == "darwin" else 1)
    assert d.note.testAttribute(Qt.WA_TransparentForMouseEvents) and d.note.focusPolicy() == Qt.NoFocus
    assert 1000 < d.note.ready_timer.interval() < 5000
    d.note.ready_timer.setInterval(20)
    d.note.ready_timer.start()
    assert _wait(app, d.note.isHidden, 3)
    window.show_module(LIBRARY)  # le scorciatoie valgono solo nello Sviluppo
    assert not window.actions["paste_crop"].isEnabled() and not window.actions["copy_crop"].isEnabled()


def test_a_long_note_stays_inside(app, window, five, errors):
    d, _roll_id, _crops = five
    window.resize(1024, 700)
    window.show()
    window.show_module(DEVELOP)
    app.processEvents()
    d.note.say("Crop pasted on 30 frames. " + "Skipped, their scan has other proportions: IMG_0001. " * 5)
    assert d.preview.rect().contains(d.note.geometry()) and d.note.ready_timer.interval() == 10000
    assert d.note.label.height() >= d.note.label.heightForWidth(d.note.label.width()) > 30  # a capo, intero


@pytest.mark.parametrize("source", [(0, False), (1, False), (3, True)])
@pytest.mark.parametrize("target", [(0, False), (1, True), (2, False), (3, True)])
def test_paste_never_turns_or_mirrors_the_target(window, five, errors, source, target):
    """Tra foto girate e specchiate in modo diverso: alla foto di arrivo cambia solo il ritaglio, con
    la sua inclinazione; quarto di giro, Rifletti e tutto il resto restano i suoi, anche annullando."""
    d, roll_id, _crops = five
    for name, (turns, flip) in (("A", source), ("E", target)):
        settings = window.catalog.frame_settings(roll_id, name)
        window.catalog.set_frame_settings(roll_id, name, replace(
            settings, geometry=replace(settings.geometry, rotation=turns, flip=flip, curvature=name == "A")))
    d.open_frame(roll_id, "B")
    d.open_frame(roll_id, "A")
    before = window.catalog.frame_settings(roll_id, "E")
    d.copy_crop()
    d.open_frame(roll_id, "E")
    d.paste_selected()
    after = window.catalog.frame_settings(roll_id, "E")
    assert (after.geometry.rotation, after.geometry.flip) == target
    expected = replace(before, geometry=replace(before.geometry, manual_crop=COPIED))
    assert settings_to_dict(after) == settings_to_dict(expected)
    shown = d.panel.geometry_sliders["angle"].value
    assert shown == pytest.approx(COPIED.angle if target[1] else -COPIED.angle)
    d.undo()
    assert settings_to_dict(window.catalog.frame_settings(roll_id, "E")) == settings_to_dict(before)


def test_paste_keeps_unsaved_edits(window, five, errors):
    """Una regolazione appena fatta e non ancora salvata resta, sia incollando sia annullando."""
    d, roll_id, crops = five
    d.copy_crop()
    d.open_frame(roll_id, "B")
    d._edited("adjustment", "exposure", 1.0)
    assert d.dirty
    d.panel.paste_button.click()
    d._edited("adjustment", "contrast", 20)
    d.undo()
    d.undo()
    assert crops() == BEFORE
    assert d.edit.adjustments["exposure"] == 1.0
    assert window.catalog.frame_settings(roll_id, "B").adjustments["exposure"] == 1.0
    d.undo()  # incollare è UN passo anche per la foto mostrata: il prossimo Ctrl+Z toglie l'esposizione
    assert d.edit.adjustments["exposure"] == 0.0 and not d._undo[d.edit_key]


# --------------------------------------------------------------------------- nell'app, con scansioni vere
def _crop_ready(app, develop) -> bool:
    return _wait(app, lambda: develop.crop_view.image is not None and not develop.job.running
                 and not develop.final_timer.isActive(), 60)


@needs_roll
def test_crop_in_the_real_app(app, window, tmp_path, errors):
    """Il giro intero con tasti e mouse veri: R, trascinamento, Invio, Ctrl+Z, Esc, cambio di
    fotogramma e di pagina; la scansione intera non finisce mai al posto della foto."""
    folder = _copy_scans(tmp_path / "vero")
    roll_id = _import(app, window, folder)
    window.show()
    window.show_module(DEVELOP)
    d, view = window.develop, window.develop.crop_view
    d.open_frame(roll_id, "scan_03")
    assert _preview_done(app, d)
    size = scan_size(folder / "scan_03.CR3")
    photo, geometry = d.preview.positive.size(), d.edit.geometry
    saved = lambda name="scan_03": window.catalog.frame_settings(roll_id, name).geometry.manual_crop  # noqa: E731

    folder_previews = window.catalog.previews.folder
    on_disk = {f.name: f.stat().st_mtime_ns for f in folder_previews.glob("*.npz")}
    assert on_disk
    QTest.keyClick(d.preview, Qt.Key_R)
    assert d.cropping and view.isVisible() and _crop_ready(app, d)
    assert view.engine_crop().to_dict() == pytest.approx(
        automatic_crop(d._detection(), geometry, *size).to_dict(), abs=1e-6)  # parte dall'automatico
    assert view.image.width() / view.image.height() == pytest.approx(size[0] / size[1], rel=0.01)
    assert d.preview.positive.size() == photo  # l'anteprima sotto resta la foto

    # la scansione intera non prende il posto dell'anteprima della foto salvata su disco
    assert on_disk.items() <= {f.name: f.stat().st_mtime_ns for f in folder_previews.glob("*.npz")}.items()
    QTest.keyClick(view, Qt.Key_Escape)  # annullato: nulla è cambiato
    assert not d.cropping and view.isHidden() and d.edit.geometry == geometry and _preview_done(app, d)
    assert d.preview.positive.size() == photo

    d.start_crop()
    assert _crop_ready(app, d)
    QTest.keyClick(view, Qt.Key_Return)  # confermato senza toccare nulla: resta automatico
    assert d.edit.geometry.manual_crop is None

    d.start_crop()
    assert _crop_ready(app, d)
    computed = []
    d.job.finished.connect(computed.append)
    rect = view.screen_rect()
    _drag(view, rect.bottomRight(), rect.center() + QPointF(40, 30))
    _wait(app, lambda: bool(computed), 0.4)
    assert computed == [] and not d.job.running  # trascinare è solo disegno: nessun ricalcolo del motore
    chosen = view.engine_crop()
    QTest.keyClick(view, Qt.Key_Return)
    assert not d.cropping and d.edit.geometry.manual_crop == chosen and _preview_done(app, d)
    width, height = size[0] * chosen.width, size[1] * chosen.height
    shown = d.preview.positive
    assert shown.width() / shown.height() == pytest.approx(width / height, rel=0.01)
    assert _wait(app, lambda: "scan_03" not in d.stale_thumbnails, 30)  # miniatura rifatta
    thumb = QImage(str(window.catalog.thumbnails.image_path(roll_id, "scan_03")))
    assert thumb.width() / thumb.height() == pytest.approx(width / height, rel=0.02)
    assert saved() == chosen

    d.undo()
    assert d.edit.geometry.manual_crop is None
    d.redo()
    assert d.edit.geometry.manual_crop == chosen and _preview_done(app, d)

    d.start_crop()  # cambiando fotogramma il ritaglio si conferma, sul fotogramma giusto
    assert _crop_ready(app, d)
    QTest.keyClick(view, Qt.Key_Right)
    assert d.name == "scan_03"  # la freccia muove il ritaglio, non il fotogramma
    moved = view.engine_crop()
    d.move(1)
    assert d.name == "scan_04" and not d.cropping
    assert saved() == moved != chosen and saved("scan_04") is None
    assert _preview_done(app, d)

    d.start_crop()  # e cambiando pagina
    assert _crop_ready(app, d)
    d.panel.geometry_sliders["angle"].edited.emit("angle", 4.0)
    assert view.shown_angle() == pytest.approx(4.0)
    window.show_module(LIBRARY)
    assert not d.cropping and saved("scan_04").angle == pytest.approx(-4.0)
    window.show_module(DEVELOP)
    assert _preview_done(app, d)
    d.automatic_crop()
    assert d.edit.geometry.manual_crop is None and _preview_done(app, d)


@needs_roll
def test_copy_an_untouched_crop_and_paste(app, window, tmp_path, errors):
    """Con il rettangolo non toccato "Copy crop" copia quello che si vede; incollato, la foto mostrata cambia e l'esito resta."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "copia"))
    window.show()
    window.open_in_develop(roll_id, "scan_03")
    d = window.develop
    assert _preview_done(app, d)
    d.start_crop()
    assert _crop_ready(app, d)
    shown = d.crop_view.engine_crop()
    d.panel.copy_button.click()
    assert d.cropping and d.copied_crop[0] == shown  # si resta nel ritaglio
    QTest.keyClick(d.crop_view, Qt.Key_Escape)
    assert d.edit.geometry.manual_crop is None

    d.open_frame(roll_id, "scan_04")
    assert _preview_done(app, d)
    d.panel.paste_button.click()
    assert d.edit.geometry.manual_crop == shown and _preview_done(app, d)
    size = scan_size(d.frames["scan_04"].path)
    photo = d.preview.positive
    ratio = size[0] * shown.width / (size[1] * shown.height)
    assert photo.width() / photo.height() == pytest.approx(ratio if photo.width() > photo.height() else 1 / ratio, rel=0.01)
    assert "1 frame." in d.note.label.text()
    assert _wait(app, lambda: not d.stale_thumbnails and not d.job.running, 30)

    names = ["scan_03", "scan_04"]  # entrando nel ritaglio la selezione non si perde
    for row in range(d.filmstrip.count()):
        d.filmstrip.item(row).setSelected(d.filmstrip.item(row).data(ROLE_NAME) in names)
    QTest.keyClick(d.preview, Qt.Key_R)
    assert _crop_ready(app, d) and d.selected_names() == names
    assert "2" in d.panel.paste_button.text()
    d.panel.paste_button.click()
    assert not d.cropping and window.catalog.frame_settings(roll_id, "scan_03").geometry.manual_crop == shown
    assert "2 frames" in d.note.label.text() and d.note.isVisible()
    d.undo()
    d.filmstrip.clearSelection()
    assert d.edit.geometry.manual_crop == shown and _preview_done(app, d)

    d.start_crop()  # incollando mentre si ritaglia il rettangolo mosso non si perde: è un passo di Ctrl+Z
    assert _crop_ready(app, d)
    QTest.keyClick(d.crop_view, Qt.Key_Right)
    moved = d.crop_view.engine_crop()
    d.panel.paste_button.click()
    assert not d.cropping and d.edit.geometry.manual_crop == shown != moved
    d.undo()
    assert d.edit.geometry.manual_crop == moved


@needs_roll
@pytest.mark.parametrize("leave", ("enter", "frame", "page"))
def test_untouched_crop_is_never_applied(app, window, tmp_path, errors, leave):
    """ERRORE VOLUTO: "Auto crop" spento, R e poi via senza toccare nulla (Invio, altro fotogramma,
    altra pagina): la foto resta intera, non prende il rettangolo mostrato."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "intatto"))
    window.show()
    window.open_in_develop(roll_id, "scan_03")
    d = window.develop
    assert _preview_done(app, d)
    d.panel.geometry_rows["crop"].box.click()
    assert d.edit.geometry.crop is False and _preview_done(app, d)
    d.start_crop()
    assert d.cropping and d.crop_view.engine_crop() != WHOLE  # il rettangolo proposto non è la foto intera
    if leave == "enter":
        QTest.keyClick(d.crop_view, Qt.Key_Return)
    elif leave == "frame":
        d.move(1)
    else:
        window.show_module(LIBRARY)
    assert not d.cropping
    d.flush_save()
    assert window.catalog.frame_settings(roll_id, "scan_03").geometry == GeometrySettings(crop=False)


@needs_roll
def test_whole_scan_arriving_late_never_replaces_the_photo(app, window, tmp_path, monkeypatch, errors):
    """ERRORE VOLUTO: ritaglio confermato mentre la scansione intera è ancora in calcolo: la sua
    bozza arriva dopo e non deve finire nell'anteprima al posto della foto ritagliata."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "tardi", ("scan_03.CR3",)))
    window.show()
    window.open_in_develop(roll_id, "scan_03")
    d = window.develop
    assert _preview_done(app, d)
    shown, real = [], d.preview.set_images
    monkeypatch.setattr(d.preview, "set_images",
                        lambda image, *args, **kw: (shown.append(image.width() / image.height()), real(image, *args, **kw)))
    late = []
    d.job.finished.connect(lambda result: late.append(result.whole))
    d.start_crop()
    d.crop_view._aspect_chosen(ASPECT["1:1"])
    d.end_crop(True)
    assert _preview_done(app, d) and _wait(app, lambda: False in late, 30)
    assert shown and shown == pytest.approx([1.0] * len(shown), abs=0.02)


@needs_roll
def test_close_the_app_while_cropping(app, window, tmp_path, errors):
    """ERRORE VOLUTO: chiudere a metà del ritaglio non lo perde e non va in errore."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "chiusura", ("scan_03.CR3",)))
    window.show()
    d = window.develop
    window.open_in_develop(roll_id, "scan_03")
    assert _preview_done(app, d)
    d.start_crop()  # senza aspettare la scansione intera
    QTest.keyClick(d.crop_view, Qt.Key_Down)
    chosen, path = d.crop_view.engine_crop(), window.catalog.path
    window.close()
    from camera_oscura.catalog.catalog import Catalog
    catalog = Catalog(path)
    assert catalog.frame_settings(roll_id, "scan_03").geometry.manual_crop == chosen
    catalog.close()
    assert GeometrySettings().manual_crop is None
