"""Freccia dei menu a tendina dal tema, barra della striscia nei colori del tema, cambio
di tema più veloce (filtro unico sospeso durante setStyleSheet). Con gli errori voluti.
Piattaforma offscreen."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QObject, QSettings
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QComboBox, QWidget

from camera_oscura.ui import event_router
from camera_oscura.ui.app import create_app
from camera_oscura.ui.develop.filmstrip import STRIP_PAD
from camera_oscura.ui.library.contact_sheet import ROLE_NAME
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow
from camera_oscura.ui.themes import theme as th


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
def log(monkeypatch, tmp_path):
    """Registro degli errori e icone (accanto al registro) in una cartella temporanea pulita."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    th._icon_source.cache_clear()
    yield tmp_path / "appdata" / "CameraOscura" / "error.log"
    th._icon_source.cache_clear()


def _icons(monkeypatch, tmp_path, svg: str | None) -> None:
    """La cartella delle icone sostituita: `svg` None = chevron_down.svg mancante."""
    folder = tmp_path / "icons"
    folder.mkdir(exist_ok=True)
    if svg is not None:
        (folder / "chevron_down.svg").write_text(svg, encoding="utf-8")
    monkeypatch.setattr(th, "icon_path", lambda name: folder / f"{name}.svg")
    th._icon_source.cache_clear()


def _usable_combo(app, theme_id: str = "tavolo_luminoso") -> QComboBox:
    app.setStyleSheet(th.stylesheet(th.load_theme(theme_id)))
    box = QComboBox()
    box.addItems(["As shot", "Custom"])
    box.show()
    app.processEvents()
    box.showPopup()
    app.processEvents()
    assert box.view().isVisible()
    box.setCurrentIndex(1)
    box.hidePopup()
    assert box.currentText() == "Custom"
    return box


# --------------------------------------------------------------------------- freccia dei menu
@pytest.mark.parametrize("theme_id", th.THEME_IDS)
def test_arrow_comes_from_the_theme(app, log, theme_id):
    """Freccia = chevron_down.svg nei colori text2 / text / text3 del tema, PNG 1x e @2x."""
    theme = th.load_theme(theme_id)
    qss = th.stylesheet(theme)
    assert "QComboBox::down-arrow" in qss and "QComboBox::drop-down" in qss
    for state, token in (("normal", "text2"), ("hover", "text"), ("disabled", "text3")):
        path = th.themed_icon_file(th.ARROW_ICON, theme.colors[token], th.ARROW_SIZE)
        assert path in qss
        image = QImage(path)
        assert image.width() == th.ARROW_SIZE
        colors = {image.pixelColor(x, y).name() for x in range(image.width()) for y in range(image.height())
                  if image.pixelColor(x, y).alpha() == 255}
        assert colors == {theme.colors[token]}, state
        assert Path(path.replace(".png", "@2x.png")).is_file()
    assert not log.exists()  # icona buona: nessuna riga nel registro


def test_arrow_keeps_the_combo_size(app, log):
    """La freccia nuova non allarga i menu (finestra minima e pannelli invariati)."""
    theme = th.load_theme("camera_oscura")
    full = th.stylesheet(theme)
    widths = []
    for qss in (full, full.split("\nQComboBox::drop-down")[0]):
        app.setStyleSheet(qss)
        for name in ("", "dateField"):
            box = QComboBox()
            box.setObjectName(name)
            box.addItems(["Personalizzato", "31"])
            box.show()
            app.processEvents()
            widths.append((box.sizeHint().width(), box.sizeHint().height()))
            box.close()
    assert widths[:2] == widths[2:]


@pytest.mark.parametrize("svg, reason", [
    (None, "cannot be read"),  # ERRORE VOLUTO: icona tolta
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path stroke="#zz00zz" d="M3 6 8 10 13 6"/></svg>',
     "colours not drawn by the theme: #zz00zz"),  # ERRORE VOLUTO: colore non valido
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path stroke="currentColor" d="M3 6',
     "not a valid SVG"),  # ERRORE VOLUTO: SVG rotto
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path stroke="red" d="M3 6 8 10 13 6"/></svg>',
     "colours not drawn by the theme: red"),  # colore fisso: il tema non potrebbe ricolorarla
])
def test_broken_arrow_icon_uses_the_fallback(app, log, monkeypatch, tmp_path, svg, reason):
    """Icona mancante o rovinata: freccia di riserva (stesso disegno), riga nel registro, menu
    usabile, nessun crash."""
    _icons(monkeypatch, tmp_path, svg)
    theme = th.load_theme("tavolo_luminoso")
    qss = th.stylesheet(theme)
    assert "QComboBox::down-arrow" in qss
    assert th._icon_source(th.ARROW_ICON) == th._FALLBACK_ARROW
    assert reason in log.read_text(encoding="utf-8")
    _usable_combo(app)


def test_fallback_draws_like_the_real_icon(app, log):
    """La freccia di riserva è lo stesso disegno dell'icona vera (nessuna differenza visibile)."""

    a = QImage(th.themed_icon_file(th.ARROW_ICON, "#123456", 24))
    th._icon_source.cache_clear()
    original = th._icon_source
    th._icon_source = lambda name: th._FALLBACK_ARROW
    try:
        b = QImage(th.themed_icon_file(th.ARROW_ICON, "#123456", 24))
    finally:
        th._icon_source = original
    assert a == b


def test_icons_live_next_to_the_log(app, log):
    """I PNG stanno nella cartella icons accanto al registro (%APPDATA%, non %TEMP%)."""
    path = Path(th.themed_icon_file(th.ARROW_ICON, "#123456", th.ARROW_SIZE))
    assert path.parent == log.parent / "icons"
    assert not list(path.parent.glob("*.tmp"))  # nessun file provvisorio rimasto


@pytest.mark.parametrize("damage", ["vuoto", "troncato", "altra misura"])
def test_damaged_icon_file_is_written_again(app, log, damage):
    """ERRORE VOLUTO: PNG della freccia già presente ma vuoto, troncato a metà o di un'altra
    misura: riconosciuto e riscritto (riga nel registro), mai una freccia vuota in silenzio."""
    color = th.load_theme("camera_oscura").colors["text2"]
    path = Path(th.themed_icon_file(th.ARROW_ICON, color, th.ARROW_SIZE))
    good = path.read_bytes()
    for target in (path, path.with_name(path.stem + "@2x.png")):
        if damage == "vuoto":
            target.write_bytes(b"")
        elif damage == "troncato":
            target.write_bytes(target.read_bytes()[: len(target.read_bytes()) // 2])
        else:
            QImage(3, 3, QImage.Format_ARGB32).save(str(target), "PNG")
    assert th.themed_icon_file(th.ARROW_ICON, color, th.ARROW_SIZE) == str(path).replace("\\", "/")
    assert path.read_bytes() == good
    assert QImage(str(path.with_name(path.stem + "@2x.png"))).width() == 2 * th.ARROW_SIZE
    assert "is damaged: written again" in log.read_text(encoding="utf-8")


def test_icons_cannot_be_written_keeps_fusion_arrow(app, monkeypatch, tmp_path):
    """ERRORE VOLUTO: cartella delle icone non creabile (al suo posto c'è un file): nessuna
    regola della freccia (resta quella di Fusion), riga nel registro, menu usabile."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    blocker = tmp_path / "appdata" / "CameraOscura" / "icons"
    blocker.parent.mkdir(parents=True)
    blocker.write_text("x")
    qss = th.stylesheet(th.load_theme("camera_oscura"))
    assert "QComboBox::down-arrow" not in qss
    assert "standard arrow used" in (tmp_path / "appdata" / "CameraOscura" / "error.log").read_text(encoding="utf-8")
    _usable_combo(app, "camera_oscura")


# --------------------------------------------------------------------------- barra della striscia
def _fake_roll(window, tmp_path, names=("A.CR3", "B.CR3")) -> int:
    from camera_oscura.core.roll_batch import ImportSession, import_roll_data
    folder = tmp_path / "finte"
    folder.mkdir()
    for name in names:
        (folder / name).write_bytes(b"x")
    window.library.auto_resume = False
    roll_id = window.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"),
                                      folder, "finte")
    window.library.reload_rolls(roll_id)
    return roll_id


@pytest.mark.parametrize("theme_id", th.THEME_IDS)
def test_filmstrip_bar_takes_the_theme_colour(app, window, tmp_path, theme_id):
    """Pellicola scura, barra attorno nel grigio del tema (sopra, sotto e ai lati con pochi
    fotogrammi); la barra stacca dalla pellicola. Anche con un solo fotogramma."""
    roll_id = _fake_roll(window, tmp_path, ("A.CR3",))
    window.set_theme(theme_id)
    window.resize(1400, 900)
    window.show()
    develop = window.develop
    develop.open_frame(roll_id, "A")
    window.show_module(DEVELOP)
    for _ in range(20):
        app.processEvents()
    colors = th.load_theme(theme_id).colors
    strip = develop.filmstrip
    image = strip.grab().toImage()
    bar, film = QColor(colors["hover"]), QColor(colors["film"])
    mid_x, mid_y = image.width() // 2, image.height() // 2
    assert image.pixelColor(mid_x, 2 + STRIP_PAD // 2) == bar  # sopra (sotto il filo di 2 px)
    assert image.pixelColor(5, mid_y) == bar  # di lato: un solo fotogramma, la striscia è al centro
    row = [image.pixelColor(x, 2 + STRIP_PAD + 2) for x in range(image.width())]
    assert sum(c == film for c in row) > 0  # la pellicola resta del suo colore
    assert bar != film


def test_filmstrip_empty_with_the_filter(app, window, tmp_path):
    """ERRORE VOLUTO: filtro che non mostra nessun fotogramma: nessun errore, barra disegnata."""
    roll_id = _fake_roll(window, tmp_path)
    window.show()
    window.develop.open_frame(roll_id, "A")
    window.show_module(DEVELOP)
    strip = window.develop.filmstrip
    for row in range(strip.count()):
        strip.item(row).setHidden(True)
    strip.center_current()
    app.processEvents()
    assert not strip.grab().isNull()


# --------------------------------------------------------------------------- cambio di tema
def _assert_theme_everywhere(app, window, theme_id):
    """Nessun colore mescolato tra i due temi: foglio di stile, tavolozza e colori delle pagine."""
    theme = th.load_theme(theme_id)
    assert app.styleSheet() == th.stylesheet(theme)
    assert app.palette().color(app.palette().ColorRole.Window) == th.palette(theme).color(
        app.palette().ColorRole.Window)
    assert window.develop.filmstrip.strip_delegate.colors == theme.colors
    assert window.topbar.sheet == QColor(theme.colors["panel"])
    assert window.theme_id == theme_id


class _Probe(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.seen = 0

    def eventFilter(self, obj, event) -> bool:
        self.seen += 1
        return False


def test_router_is_back_after_the_theme_change(app, window):
    """Il filtro unico torna al suo posto dopo il cambio di tema: i filtri dell'app ricevono
    ancora i loro eventi (rottura voluta verificata: senza reinstallarlo il test cade)."""
    probe = _Probe()
    event_router.route_events(probe, (QEvent.Show,))
    for theme_id in ("tavolo_luminoso", "camera_oscura"):
        window.set_theme(theme_id)
    widget = QWidget()
    widget.show()
    app.processEvents()
    assert probe.seen > 0
    widget.close()
    app.event_router._routes[QEvent.Show].remove(probe)


def test_pause_skipped_when_a_filter_wants_those_events(app):
    """Se un filtro chiede uno dei tipi del cambio di tema, nulla si toglie: riceve tutto."""
    probe = _Probe()
    event_router.route_events(probe, (QEvent.StyleChange,))
    widget = QComboBox()
    widget.show()
    app.processEvents()
    try:
        for theme_id in th.THEME_IDS:
            with event_router.paused_for(event_router.STYLE_STORM):
                app.setStyleSheet(th.stylesheet(th.load_theme(theme_id)))
        assert probe.seen > 0
    finally:
        widget.close()
        app.event_router._routes[QEvent.StyleChange].remove(probe)
        if not app.event_router._routes[QEvent.StyleChange]:
            del app.event_router._routes[QEvent.StyleChange]


def test_theme_change_sends_only_the_paused_kinds(app, window, tmp_path):
    """Dentro il blocco sospeso Qt manda solo eventi di STYLE_STORM (Libreria e Sviluppo):
    togliere il filtro non salta nessun evento che un filtro dell'app aspetta."""
    roll_id = _fake_roll(window, tmp_path)
    window.show()
    seen: set = set()

    class Spy(QObject):
        def eventFilter(self, obj, event) -> bool:
            seen.add(event.type())
            return False

    spy = Spy()
    for module in (LIBRARY, DEVELOP):
        if module == DEVELOP:
            window.develop.open_frame(roll_id, "A")
        window.show_module(module)
        for _ in range(10):
            app.processEvents()
        for theme_id in ("tavolo_luminoso", "camera_oscura"):
            app.installEventFilter(spy)
            app.setPalette(th.palette(th.load_theme(theme_id)))
            app.setStyleSheet(th.stylesheet(th.load_theme(theme_id)))
            app.removeEventFilter(spy)
    assert seen and seen <= set(event_router.STYLE_STORM), seen - set(event_router.STYLE_STORM)


def test_theme_change_20_times_fast(app, window, tmp_path):
    """ERRORE VOLUTO: 20 cambi di tema di fila, in Libreria e Sviluppo: colori finali giusti."""
    roll_id = _fake_roll(window, tmp_path)
    window.show()
    window.develop.open_frame(roll_id, "A")
    for module in (LIBRARY, DEVELOP):
        window.show_module(module)
        for i in range(20):
            window.set_theme(th.THEME_IDS[i % 2])
            if i % 3 == 0:
                app.processEvents()
        _assert_theme_everywhere(app, window, th.THEME_IDS[1])
        window.set_theme(th.THEME_IDS[0])
        _assert_theme_everywhere(app, window, th.THEME_IDS[0])


ROLL = Path(__file__).parent.parent / "test_data" / "roll" / "session_a"


@pytest.mark.slow
@pytest.mark.skipif(not (ROLL / "scan_03.CR3").exists(), reason="scansioni del rullino non presenti")
def test_theme_storm_while_measuring_and_previewing(app, window, tmp_path, monkeypatch):
    """ERRORE VOLUTO: cambi di tema veloci durante la misura del rullino e con l'anteprima in
    calcolo: nessuna eccezione, nessun crash, colori finali del tema giusto."""
    import shutil

    from camera_oscura.core.roll_batch import ImportSession, import_roll_data
    caught = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, tb: caught.append(value))
    folder = tmp_path / "rullino"
    folder.mkdir()
    for name in ("scan_06.CR3", "scan_03.CR3", "scan_04.CR3"):
        shutil.copy2(ROLL / name, folder / name)
    window.show()
    data = import_roll_data(folder, [ImportSession(folder, folder / "scan_06.CR3")], "kodak-gold-200")
    roll_id = window.add_imported_roll(data, folder, "prova", confirm=False)
    i = 0
    end = time.perf_counter() + 180
    while window.library.job is not None and time.perf_counter() < end:  # misura in corso
        window.set_theme(th.THEME_IDS[i % 2])
        i += 1
        app.processEvents()
    assert window.library.job is None and i >= 5, i
    window.develop.open_frame(roll_id, "scan_03")
    window.show_module(DEVELOP)
    for k in range(20):  # anteprima in calcolo
        window.set_theme(th.THEME_IDS[k % 2])
        if k == 10:
            window.develop.open_frame(roll_id, "scan_04")
        app.processEvents()
    end = time.perf_counter() + 60
    while (window.develop.job.running or window.develop.preview.busy) and time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.02)
    _assert_theme_everywhere(app, window, th.THEME_IDS[1])
    assert caught == []


# --------------------------------------------------------------------------- striscia filtrata al centro
def _long_roll(window, tmp_path, picks=(5, 10, 14, 16), count=36) -> int:
    """Rullino finto di `count` fotogrammi (F01…), scelti quelli in `picks` (4 su 36,
    sparsi nel rullino)."""
    from camera_oscura.catalog.catalog import PICK
    roll_id = _fake_roll(window, tmp_path, tuple(f"F{n:02d}.CR3" for n in range(1, count + 1)))
    for n in picks:
        window.catalog.set_pick(roll_id, f"F{n:02d}", PICK)
    return roll_id


def _gaps(strip) -> tuple[int, int]:
    """Spazio vuoto a sinistra e a destra dei fotogrammi visibili, in px della striscia."""
    viewport, margins = strip.viewport().geometry(), strip.viewportMargins()
    rects = [strip.visualItemRect(strip.item(r)) for r in range(strip.count()) if not strip.item(r).isHidden()]
    left = min(r.left() for r in rects) + viewport.left()
    right = max(r.right() for r in rects) + viewport.left()
    return left - (viewport.left() - margins.left()), viewport.right() + margins.right() - right


def _assert_centred(app, strip) -> None:
    for _ in range(5):
        app.processEvents()
    left, right = _gaps(strip)
    assert left > 20 and abs(left - right) <= 1, (left, right)


def _develop_on(app, window, roll_id, name, theme_id="camera_oscura"):
    window.set_theme(theme_id)
    window.resize(1500, 900)
    window.show()
    window.show_module(DEVELOP)
    window.develop.open_frame(roll_id, name)
    for _ in range(20):
        app.processEvents()
    assert window.develop.name == name
    return window.develop


@pytest.mark.parametrize("theme_id", th.THEME_IDS)
def test_filtered_strip_is_centred_and_comes_back(app, window, tmp_path, theme_id):
    """ERRORE VOLUTO: la striscia filtrata non deve restare a sinistra: 4 scelti
    su 36 al centro; tutti i fotogrammi = a scorrimento con il corrente in vista (non il primo);
    di nuovo "Solo scelti" = al centro."""
    from camera_oscura.ui.develop.page import STRIP_ALL, STRIP_PICKED
    roll_id = _long_roll(window, tmp_path)
    develop = _develop_on(app, window, roll_id, "F14", theme_id)
    strip = develop.filmstrip
    develop.set_strip_filter(STRIP_PICKED)
    assert sum(not strip.item(r).isHidden() for r in range(strip.count())) == 4
    _assert_centred(app, strip)
    develop.set_strip_filter(STRIP_ALL)
    for _ in range(5):
        app.processEvents()
    assert strip.viewportMargins().left() == 0
    current = strip.visualItemRect(strip.currentItem())
    assert strip.currentItem().data(ROLE_NAME) == "F14" and develop.name == "F14"
    assert strip.horizontalScrollBar().value() > 0  # non tornata al primo fotogramma
    assert 0 <= current.left() and current.right() <= strip.viewport().width()
    develop.set_strip_filter(STRIP_PICKED)
    _assert_centred(app, strip)


def test_other_filters_one_frame_and_none(app, window, tmp_path):
    """"Non scartati" con pochi fotogrammi al centro; filtro che lascia un solo fotogramma (il
    corrente) al centro; nessun fotogramma visibile: nessun errore."""
    from camera_oscura.catalog.catalog import REJECT
    from camera_oscura.ui.develop.page import STRIP_PICKED, STRIP_UNREJECTED
    roll_id = _long_roll(window, tmp_path, picks=())
    for n in range(7, 37):
        window.catalog.set_pick(roll_id, f"F{n:02d}", REJECT)
    develop = _develop_on(app, window, roll_id, "F02")
    develop.refresh_frames()
    strip = develop.filmstrip
    develop.set_strip_filter(STRIP_UNREJECTED)
    assert sum(not strip.item(r).isHidden() for r in range(strip.count())) == 6
    _assert_centred(app, strip)
    develop.set_strip_filter(STRIP_PICKED)  # nessuno scelto: resta il corrente, da solo
    assert sum(not strip.item(r).isHidden() for r in range(strip.count())) == 1
    _assert_centred(app, strip)
    for r in range(strip.count()):
        strip.item(r).setHidden(True)
    strip.center_current()
    app.processEvents()


def test_filtered_strip_stays_centred_on_resize_and_panels(app, window, tmp_path):
    """Finestra ristretta e allargata, pannelli laterali chiusi e riaperti: sempre al centro."""
    from camera_oscura.ui.develop.page import STRIP_PICKED
    roll_id = _long_roll(window, tmp_path)
    develop = _develop_on(app, window, roll_id, "F05")
    develop.set_strip_filter(STRIP_PICKED)
    strip = develop.filmstrip
    for width in (1300, 1800, 1500):
        window.resize(width, 900)
        _assert_centred(app, strip)
    for panel in develop.findChildren(QWidget, "sidePanel"):
        if hasattr(panel, "set_open"):
            panel.set_open(False)
            _assert_centred(app, strip)
            panel.set_open(True)
            _assert_centred(app, strip)


def test_unpicking_with_the_filter_on_stays_centred(app, window, tmp_path):
    """Un fotogramma tolto dalla scelta con "Solo scelti" attivo: resta finché è il corrente,
    sparisce passando a un altro; la striscia resta al centro."""
    from camera_oscura.catalog.catalog import PICK
    from camera_oscura.ui.develop.page import STRIP_PICKED
    roll_id = _long_roll(window, tmp_path)
    develop = _develop_on(app, window, roll_id, "F10")
    develop.set_strip_filter(STRIP_PICKED)
    strip = develop.filmstrip
    develop.set_pick(PICK)  # già scelto: si toglie
    assert develop.frames["F10"].pick != PICK
    assert sum(not strip.item(r).isHidden() for r in range(strip.count())) == 4  # il corrente resta
    _assert_centred(app, strip)
    develop.move(1)
    assert develop.name == "F14"
    assert sum(not strip.item(r).isHidden() for r in range(strip.count())) == 3
    _assert_centred(app, strip)
