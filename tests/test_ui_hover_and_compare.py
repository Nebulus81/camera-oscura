"""Pulsanti al passaggio del mouse, confronti, barra del titolo, pannello Dati.

- Nessun riempimento arancione al passaggio del mouse su caselle, radio, schede dei formati,
  "Export…" e sugli altri controlli che con il mouse sopra NON diventano pieni (due temi).
- N | P e B | A con eventi veri di entrata e uscita, anche rapidi, ad animazioni ACCESE:
  bordo sinistro fermo, larghezza che non torna indietro, una sola animazione.
- Barra del titolo solo sulle finestre vere; una sola animazione del colore per
  pulsante, che riparte dal colore raggiunto.
- Pannello Dati (busta del rullino, data e luogo, etichetta "estimate").
Errori voluti: entrate e uscite a 20-30 ms, pulsanti spenti o già accesi, finestre senza cornice,
data non valida nel pannello. Piattaforma offscreen."""

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QEnterEvent
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QDialog, QLabel, QMenu, QPushButton, QRadioButton, QToolTip,
    QWidget,
)

from camera_oscura.ui import motion, titlebar
from camera_oscura.ui.app import create_app
from camera_oscura.ui.dialogs.export import ExportDialog
from camera_oscura.ui.dialogs.settings import SettingsDialog
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow
from camera_oscura.ui.themes.theme import load_theme


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)


@pytest.fixture
def animations(monkeypatch):
    """Animazioni ACCESE (i test le spengono di solito: qui si prova proprio il movimento)."""
    monkeypatch.setattr(motion, "ENABLED", True)
    monkeypatch.setattr(motion, "reduced_motion", lambda: False)
    monkeypatch.setattr(motion, "busy", None)


def _window(app, settings, module=DEVELOP) -> MainWindow:
    w = MainWindow(settings)
    w.resize(1440, 900)
    w.show()
    w.show_module(module)
    for _ in range(5):
        app.processEvents()
    end = time.perf_counter() + 1  # finiscono le animazioni dell'apertura (cambio di scheda)
    while motion._running and time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.01)
    return w


def _run(app, ms: float, record=None) -> None:
    end = time.perf_counter() + ms / 1000
    while time.perf_counter() < end:
        app.processEvents()
        if record is not None:
            record()
        time.sleep(0.004)


def _enter(app, widget, x=4) -> None:
    point = QPointF(x, widget.height() / 2)
    app.sendEvent(widget, QEnterEvent(point, point, QPointF(widget.mapToGlobal(point.toPoint()))))


def _leave(app, widget) -> None:
    """Uscita dal widget; per N | P e B | A anche dalla loro fila, come fa Qt quando il mouse
    esce del tutto (si ricompattano solo uscendo dalla fila)."""
    app.sendEvent(widget, QEvent(QEvent.Leave))
    parent = widget.parentWidget()
    if type(parent).__name__ == "CompareRow":
        app.sendEvent(parent, QEvent(QEvent.Leave))


# --------------------------------------------------------------------------- C5

@pytest.mark.parametrize("which", ["negative", "before_after"])
def test_compare_button_grows_to_the_right_without_bouncing(app, settings, animations, which):
    """Il mouse entra direttamente sulla scritta: la larghezza cresce sempre (mai indietro), il
    bordo sinistro e l'altro pulsante a sinistra restano fermi, alla fine la scritta intera."""
    w = _window(app, settings)
    buttons = w.develop.compare_buttons
    button = buttons[which]
    left = buttons["negative"]
    start_x, left_x = button.x(), left.x()
    title_x = w.develop.title.x()
    full = button.width_for(button.full)
    widths, xs, others = [], [], []
    record = lambda: (widths.append(button.width()), xs.append(button.x()),
                      others.append((left.x(), w.develop.title.x())))
    _enter(app, button)
    record()
    _run(app, motion.EXPAND_MS + 150, record)
    assert button.text() in ("Negative | Positive", "Before | After")
    assert set(xs) == {start_x}, "il bordo sinistro si è mosso"
    assert all(b >= a for a, b in zip(widths, widths[1:])), widths  # nessun ping-pong
    assert widths[-1] == full
    assert {o[1] for o in others} == {title_x}  # la barra intorno non si sposta
    if which == "before_after":
        assert {o[0] for o in others} == {left_x}
    w.close()


def test_compare_button_fast_in_and_out_one_animation(app, settings, animations):
    """ERRORE VOLUTO: entrate e uscite a 25 ms. Mai due animazioni sullo stesso pulsante, il
    colore al passaggio non si anima su N | P (ha già la larghezza), alla fine lo stato giusto."""
    w = _window(app, settings)
    button = w.develop.compare_buttons["before_after"]
    short = button.width()
    running = []
    for event in (_enter, _leave, _enter, _leave, _enter):
        event(app, button)
        _run(app, 25, lambda: running.append(len(motion._running)))
        assert button.styleSheet() == ""  # nessuno stile intermedio del colore
    assert max(running) <= 1
    _run(app, motion.EXPAND_MS + 150)
    assert button.width() == button.width_for(button.full) and not motion._running
    _leave(app, button)
    _run(app, motion.EXPAND_MS + 150)
    assert button.width() == short and button.text() == "B | A"
    w.close()


# --------------------------------------------------------------------------- colore al passaggio

def _fills_on_hover(sheet: str, button, hover_bg: str) -> bool:
    """C'è una regola :hover per questo pulsante con il fondo `hover_bg`? (offscreen lo stato
    :hover non si disegna: si legge la regola del tema)."""
    import re
    kind = "QToolButton" if button.objectName() in motion.HoverFade.TOOL_NAMES else "QPushButton"
    wanted = {f"{kind}:hover"} if kind == "QPushButton" else set()
    if button.objectName():
        wanted |= {f"{kind}#{button.objectName()}:hover", f"{kind}#{button.objectName()}:!checked:hover"}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", sheet):
        names = {part.strip() for part in selectors.split(",")}
        if names & wanted and re.search(r"background:\s*" + re.escape(hover_bg), body, re.I):
            return True
    return False


def _all_buttons(*roots):
    for root in roots:
        yield from (b for b in root.findChildren(QAbstractButton) if b.isVisible())


@pytest.mark.parametrize("theme_id", ["camera_oscura", "tavolo_luminoso"])
def test_only_buttons_that_fill_on_hover_fade(app, settings, animations, theme_id):
    """Mai un rettangolo arancione pieno per un istante su "Linear DNG" ecc. e sulle
    caselle delle Impostazioni. Per TUTTI i pulsanti visibili della finestra, di Esporta e delle
    Impostazioni: chi non diventa pieno con il mouse sopra non prende mai uno stile intermedio;
    chi lo prende, con il mouse sopra è davvero pieno del colore del tema (hover_bg)."""
    settings.setValue("appearance/theme", theme_id)
    w = _window(app, settings, LIBRARY)
    w.set_theme(theme_id)
    colors = load_theme(theme_id).colors
    export = ExportDialog(w, settings, "r", [], None, [])
    export.show()
    prefs = SettingsDialog(w)
    prefs.show()
    app.processEvents()
    fade = motion.hover_fade()
    checked_kinds = 0

    def check(*roots) -> None:
        nonlocal checked_kinds
        for button in _all_buttons(*roots):
            if not button.isEnabled() or button.isChecked():
                continue
            _enter(app, button)
            if not fade.fades(button):
                assert button.styleSheet() == "", (type(button).__name__, button.objectName(), button.text())
            else:
                # il foglio di stile del tema lo rende davvero pieno con il mouse sopra (:hover)
                assert _fills_on_hover(app.styleSheet(), button, colors["hover_bg"]), (
                    type(button).__name__, button.objectName(), button.text())
                checked_kinds += 1
            _leave(app, button)
            button.setStyleSheet("")

    check(w, export)
    for index in range(prefs.stack.count()):
        prefs.nav.setCurrentRow(index)
        prefs.stack.setCurrentIndex(index)
        app.processEvents()
        check(prefs.stack.currentWidget())
    assert checked_kinds > 0
    for checkbox in prefs.findChildren(QCheckBox) + export.findChildren(QRadioButton):
        _enter(app, checkbox)
        assert checkbox.styleSheet() == ""
    for dialog in (export, prefs):
        dialog.reject()
    _run(app, motion.HOVER_MS + 50)
    w.close()


def test_hover_fade_restarts_from_the_reached_colour(app, animations):
    """Entrando e uscendo in fretta la seconda animazione riparte dal valore raggiunto
    dalla prima (che si ferma), mai due animazioni sullo stesso pulsante; alla fine nessuno stile."""
    fade = motion.hover_fade()
    fade.colors = load_theme("camera_oscura").colors
    host = QWidget()
    button = QPushButton("Prova", host)
    host.show()
    _enter(app, button)
    _run(app, motion.HOVER_MS / 2)
    reached = fade._fading[button][1]
    assert 0 < reached < 1
    _leave(app, button)
    assert fade._fading[button][1] == reached  # parte da lì, non da 1
    assert sum(1 for a in motion._running if a.state() == a.State.Running) == 1
    _run(app, motion.HOVER_MS + 60)
    assert button not in fade._fading and button.styleSheet() == "" and not motion._running
    disabled = QPushButton("Spento", host)
    disabled.setEnabled(False)
    _enter(app, disabled)
    assert disabled not in fade._fading and disabled.styleSheet() == ""
    host.close()


# --------------------------------------------------------------------------- barra del titolo

def test_title_bar_only_on_real_windows(app, monkeypatch):
    """ERRORE VOLUTO: suggerimenti, menu e finestre senza cornice non chiamano mai DWM."""
    calls = []
    monkeypatch.setattr(titlebar, "apply_title_bar", lambda widget, *a: calls.append(widget) or {})
    bars = titlebar.title_bars()
    bars.colors, bars.dark = load_theme("camera_oscura").colors, True
    window = QWidget()
    dialog = QDialog()
    menu = QMenu()
    menu.addAction("Voce")
    frameless = QWidget(None, Qt.Window | Qt.FramelessWindowHint)
    tip_like = QLabel("suggerimento", None, Qt.ToolTip)
    for widget in (window, dialog, menu, frameless, tip_like):
        widget.show()
        app.processEvents()
    QToolTip.showText(QPoint(10, 10), "un suggerimento vero")
    app.processEvents()
    assert window in calls and dialog in calls
    assert all(titlebar.has_title_bar(c) for c in calls)
    assert menu not in calls and frameless not in calls and tip_like not in calls
    assert not titlebar.has_title_bar(None) and not titlebar.has_title_bar(QLabel("figlio", window))
    QToolTip.hideText()
    for widget in (window, dialog, menu, frameless, tip_like):
        widget.close()


# --------------------------------------------------------------------------- C6

def choose(box, value) -> None:
    """Sceglie una voce di un menu come un clic (segnale `activated`)."""
    index = box.findData(value)
    assert index >= 0, value
    box.setCurrentIndex(index)
    box.activated.emit(index)


@pytest.mark.parametrize("theme_id", ["camera_oscura", "tavolo_luminoso"])
def test_data_panel_layout(app, settings, theme_id):
    """Busta del rullino con i soli dati della macchina, poi la sezione dei dati (senza fotogramma:
    "Whole roll"; con la data a tre menu); "estimate" non nel testo ma come etichetta
    disegnata nel colore degli avvisi; ERRORE VOLUTO: data non valida = errore sotto la data,
    nulla salvato."""
    from camera_oscura.ui.develop.roll_panel import ENVELOPE_FIELDS, PLACE_FIELDS, ROLE_TAG, RollPanel
    panel = RollPanel()
    colors = load_theme(theme_id).colors
    panel.set_colors(colors)
    panel.resize(300, 700)
    panel.set_roll({"film": "Kodak Gold 200", "place": "Lecce"}, "kodak-gold-200")
    panel.show()
    app.processEvents()
    titles = [label.text() for label in panel.findChildren(QLabel) if label.objectName() == "cardTitle"]
    assert titles == ["Roll envelope", "Whole roll", "Film profile"]
    assert [k for k, *_ in ENVELOPE_FIELDS] == ["camera", "lens", "film", "iso"]
    assert [k for k, *_ in PLACE_FIELDS] == ["place", "coordinates"]
    assert panel.day.mapTo(panel, panel.day.rect().topLeft()).y() > panel.edits["iso"].y()
    gold = next(panel.profiles.item(r) for r in range(panel.profiles.count())
                if panel.profiles.item(r).data(Qt.UserRole) == "kodak-gold-200")
    assert "estimate" not in gold.text() and gold.data(ROLE_TAG) == "estimate"
    rect = panel.profiles.visualItemRect(gold)
    image = panel.profiles.viewport().grab().toImage()
    warn = QColor(colors["warn"])
    tag_pixels = sum(1 for x in range(rect.right() - 80, rect.right() - 8) for y in range(rect.top(), rect.bottom())
                     if max(abs(image.pixelColor(x, y).red() - warn.red()), abs(image.pixelColor(x, y).green() - warn.green()),
                            abs(image.pixelColor(x, y).blue() - warn.blue())) < 50)
    assert tag_pixels > 20  # l'etichetta c'è, a destra, nel colore degli avvisi
    saved = []
    panel.metadataEdited.connect(saved.append)
    for box, value in ((panel.day, 31), (panel.month, 2), (panel.year, 2026)):
        choose(box, value)
    assert panel.errors["date"].isVisibleTo(panel) and saved == []
    for box, value in ((panel.day, 12), (panel.month, 10)):
        choose(box, value)
    assert not panel.errors["date"].isVisibleTo(panel) and saved[-1]["date"] == "2026-10-12"
    assert saved[-1]["place"] == "Lecce" and saved[-1]["film"] == "Kodak Gold 200"  # il resto non si perde
    panel.close()


# =========================================================================== pannellino della vista

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QHBoxLayout  # noqa: E402

from camera_oscura.ui.dialogs.export import CARD_H, CARD_W, MAIN_FORMATS  # noqa: E402


def _format_card(dialog, index):
    return dialog.formats.button(index).parentWidget()


def test_export_format_change_never_moves_or_scrolls(app, settings):
    """Cambio di formato ripetuto, con clic veri sulle schede: misure delle schede fisse, nessuna
    barra orizzontale, "Quality" fermo; alla misura di partenza e alla larghezza minima."""
    from PySide6.QtTest import QTest
    dialog = ExportDialog(None, settings, "r", [], None, [])
    dialog.show()
    app.processEvents()
    for width in (dialog.width(), dialog.minimumWidth()):
        dialog.resize(width, dialog.height())
        app.processEvents()
        quality_x = set()
        for index in (0, 1, 2, 0, 2, 1, 2, 0):
            card = _format_card(dialog, index)
            QTest.mouseClick(card, Qt.LeftButton, pos=QPoint(card.width() - 10, card.height() - 8))
            app.processEvents()
            assert dialog.main_format() == MAIN_FORMATS[index]
            sizes = {(_format_card(dialog, i).width(), _format_card(dialog, i).height()) for i in range(3)}
            assert sizes == {(CARD_W, CARD_H)}
            assert not dialog.scroll.horizontalScrollBar().isVisible()
            assert dialog.body.width() <= dialog.scroll.viewport().width()
            quality_x.add(dialog.quality.buttons()[0].parentWidget().mapTo(dialog, QPoint(0, 0)).x())
        assert len(quality_x) == 1  # "Also a JPEG" nascosto ma con il suo spazio: niente salti
    dialog.reject()


class _Screen:
    def __init__(self, width, height):
        self.rect = QRect(0, 0, width, height)

    def availableGeometry(self):
        return self.rect


@pytest.mark.parametrize("width, height", [(1024, 640), (2560, 1400)])
def test_export_start_size_from_content(app, settings, monkeypatch, width, height):
    """Schermo piccolo: al massimo il 90% dell'altezza (poi si scorre). Schermo grande: tutto il
    contenuto senza scorrere. La misura scelta trascinando si ricorda."""
    monkeypatch.setattr(ExportDialog, "screen", lambda self: _Screen(width, height))
    dialog = ExportDialog(None, settings, "r", [], None, [])
    assert dialog.height() <= max(dialog.minimumHeight(), int(height * 0.9))
    dialog.show()
    app.processEvents()
    if height > 1000:
        assert dialog.scroll.verticalScrollBar().maximum() == 0  # le quattro sezioni senza scorrere
    else:
        assert dialog.height() == max(dialog.minimumHeight(), int(height * 0.9))
    dialog.resize(dialog.minimumWidth() + 37, 610)
    dialog.reject()
    again = ExportDialog(None, settings, "r", [], None, [])
    expected = max(again.minimumHeight(), min(610, int(height * 0.9)))  # mai oltre il 90% dello schermo
    assert (again.width(), again.height()) == (dialog.minimumWidth() + 37, expected)
    again.reject()


@pytest.mark.parametrize("size", [(900, 560), (1440, 900), (2200, 1300)])
def test_develop_view_plate_floats_above_the_background(app, settings, size):
    """Il pannellino (Fit, sfondi, N | P, B | A) sta dentro l'anteprima, in basso, intero e
    centrato quando ci sta, e la foto si calcola sopra di lui. In alto solo titolo e avvisi.
    ERRORE VOLUTO: finestra stretta 900 x 560 (pannellino stretto, appoggiato a sinistra)."""
    w = _window(app, settings)
    w.resize(*size)
    _run(app, 200)
    develop = w.develop
    plate, preview = develop.plate, develop.preview
    assert plate.parentWidget() is preview and plate.isVisible()
    assert all(plate.isAncestorOf(b) for b in develop.compare_buttons.values())
    geometry = plate.geometry()
    assert geometry.bottom() < preview.height() and geometry.top() > preview.height() // 2
    if not plate.compact:
        assert geometry.left() >= 0 and geometry.right() < preview.width()
        assert geometry.left() == max(10, min((preview.width() - plate.compact_width()) // 2, preview.width() - 10 - plate.compact_width() - plate.expand_room()))  # centrato, o spostato a sinistra quanto serve per allargarsi
    else:
        assert not plate.labels[0].isVisible()
        assert geometry.left() == 10
    preview.positive = QImage(300, 200, QImage.Format_RGB888)  # una foto qualsiasi per la geometria
    assert preview.image_rect().bottom() < geometry.top()  # la foto non va mai sotto il pannellino
    preview.positive = None
    if size[0] >= (1500 if sys.platform == "darwin" else 1440):  # sul Mac chiede qualche punto in più
        assert not plate.compact
    w.close()


def test_compare_buttons_in_narrow_plate_fast_in_and_out(app, settings, animations):
    """ERRORE VOLUTO: finestra stretta ed entrate e uscite a 25 ms: con il pannellino stretto il
    bordo sinistro del pannellino e dei pulsanti resta fermo; una sola animazione; alla fine la
    scritta intera."""
    w = _window(app, settings)
    w.resize(900, 560)
    _run(app, 300)
    plate = w.develop.plate
    button = w.develop.compare_buttons["negative"]
    start = (plate.x(), button.mapTo(plate, QPoint(0, 0)).x())
    lefts, running = set(), []

    def record():
        lefts.add((plate.x(), button.mapTo(plate, QPoint(0, 0)).x()))
        running.append(len(motion._running))

    for event in (_enter, _leave, _enter, _leave, _enter):
        event(app, button)
        _run(app, 25, record)
    _run(app, motion.EXPAND_MS + 150, record)
    assert lefts == {start}
    assert max(running) <= 1 and button.width() == button.width_for(button.full)
    w.close()


def test_no_double_close_buttons(app, settings, tmp_path):
    """Nessuna finestra ha una × sua oltre a quella di Windows (le × di "togli la sessione"
    nella finestra Importa non chiudono la finestra)."""
    from camera_oscura.ui.dialogs.import_roll import ImportDialog
    w = _window(app, settings)
    windows = [w, ExportDialog(w, settings, "r", [], None, []), SettingsDialog(w), ImportDialog(w)]
    for window in windows:
        for button in window.findChildren(QAbstractButton):
            words = {button.text().strip().lower(), button.accessibleName().strip().lower(),
                     button.toolTip().strip().lower()}
            assert not words & {"close", "chiudi"}, (type(window).__name__, button.objectName())
            if button.text() in ("×", "✕"):
                assert button.objectName() == "removeButton", (type(window).__name__, button.objectName())
    for window in windows[1:]:
        window.reject()
    w.close()


def _luminance(c: QColor) -> float:
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(c.red()) + 0.7152 * channel(c.green()) + 0.0722 * channel(c.blue())


@pytest.mark.parametrize("theme_id", ["camera_oscura", "tavolo_luminoso"])
def test_info_button_smaller_drawing_same_area(app, theme_id):
    """Il pallino ⓘ si disegna a circa 14 px ma si clicca su 20 x 20; la "i" resta
    leggibile: contrasto del testo sul fondo del pallino ≥ 4,5 nei due temi."""
    from camera_oscura.ui.dialogs.import_roll import info_button
    from camera_oscura.ui.themes import theme as th
    theme = load_theme(theme_id)
    app.setStyleSheet(th.stylesheet(theme))
    host = QWidget()
    button = info_button("prova")
    QHBoxLayout(host).addWidget(button)
    host.show()
    app.processEvents()
    assert (button.width(), button.height()) == (20, 20)
    image = button.grab().toImage()
    paper = QColor(theme.colors["raised"])
    inside = [x for x in range(image.width())
              if image.pixelColor(x, image.height() // 2).name() != image.pixelColor(0, 0).name()]
    assert 12 <= max(inside) - min(inside) + 1 <= 15, inside
    hi, lo = sorted((_luminance(QColor(theme.colors["text"])), _luminance(paper)), reverse=True)
    assert (hi + 0.05) / (lo + 0.05) >= 4.5
    host.close()
