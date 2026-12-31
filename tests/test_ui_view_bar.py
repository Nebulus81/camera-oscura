"""Pannellino della vista, `\\` come in Lightroom, animazioni con la scala di Windows.

1. Pannellino della vista stretto attorno ai suoi elementi; N | P e B | A lo allargano verso
   destra senza spostare il pulsante sotto il mouse; si nasconde con T / View / Impostazioni.
2. `\\` come in Lightroom: tutta l'anteprima con il "prima", cartellino "Before" nella fascia alta.
3. Animazioni stabili con la scala di Windows al 125-175% (processi separati con QT_SCALE_FACTOR).
4. "i" dei pallini ⓘ più piccola, con margine dal bordo.
5. Esporta: stacco tra "2 / 4 · nome" e "Files that will be created".
6. Finestra all'avvio: ingrandita la prima volta, poi come era (anche con preferenze assurde).
7. Barra dei menu nei colori del tema.
Errori voluti: `\\` premuto in fretta e durante un trascinamento, pannellino nascosto con la
finestra alla misura minima, preferenze della finestra rovinate, entrate e uscite dal bordo del
pulsante a 150%. Piattaforma offscreen."""

import os
import subprocess
import sys
import textwrap
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QByteArray, QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QEnterEvent, QFont, QFontMetricsF, QImage
from PySide6.QtWidgets import QApplication, QWidget

from camera_oscura.ui import motion
from camera_oscura.ui.app import create_app
from camera_oscura.ui.develop.page import VIEW_BAR_KEY
from camera_oscura.ui.develop.preview import COUNTER_BAND, PreviewView
from camera_oscura.ui.develop.preview_job import COMPARE_BEFORE
from camera_oscura.ui.dialogs.export import FILES_GAP, ExportDialog
from camera_oscura.ui.dialogs.settings import SettingsDialog
from camera_oscura.ui.main_window import (
    DEVELOP, WINDOW_GEOMETRY_KEY, WINDOW_MAXIMIZED_KEY, MainWindow,
)
from camera_oscura.ui.themes.theme import FONT_MONO, load_theme, stylesheet


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)


@pytest.fixture
def animations(monkeypatch):
    monkeypatch.setattr(motion, "ENABLED", True)
    monkeypatch.setattr(motion, "reduced_motion", lambda: False)
    monkeypatch.setattr(motion, "busy", None)


@pytest.fixture
def errors(monkeypatch):
    caught = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, tb: caught.append(value))
    yield caught
    assert caught == [], caught


def _run(app, ms: float, record=None) -> None:
    end = time.perf_counter() + ms / 1000
    while time.perf_counter() < end:
        app.processEvents()
        if record is not None:
            record()
        time.sleep(0.004)


def _window(app, settings) -> MainWindow:
    w = MainWindow(settings)
    w.resize(1440, 900)
    w.show()
    w.show_module(DEVELOP)
    _run(app, 300)
    return w


def _enter(app, widget, x=4.0) -> None:
    point = QPointF(x, widget.height() / 2)
    app.sendEvent(widget, QEnterEvent(point, point, QPointF(widget.mapToGlobal(point.toPoint()))))


def _leave_all(app, develop) -> None:
    """Il mouse esce del tutto dai confronti (Qt manda Leave al pulsante e alla fila)."""
    for button in develop.compare_buttons.values():
        app.sendEvent(button, QEvent(QEvent.Leave))
    app.sendEvent(develop.plate.compare_row, QEvent(QEvent.Leave))


# --------------------------------------------------------------------------- 1. pannellino

def test_plate_hugs_its_elements(app, settings):
    """A riposo nessuno spazio vuoto a destra: il pannellino finisce dopo B | A (più il suo
    margine), ed è centrato; più stacco tra il pallino nero e N | P."""
    w = _window(app, settings)
    if sys.platform == "darwin":  # a 1440 sul Mac il pannellino è già quello stretto, a sinistra
        w.resize(1600, 900)
        _run(app, 200)
    develop = w.develop
    plate = develop.plate
    # l'ultimo elemento VISIBILE: "Optimized preview" sparisce se non c'è posto, e con
    # il livello misurato su "1600%" qui non c'è
    shown = [plate.row.itemAt(i).widget() for i in range(plate.row.count())]
    last = [x for x in shown if x is not None and not x.isHidden()][-1]
    right_of_last = last.mapTo(plate, QPoint(last.width(), 0)).x()
    assert plate.width() - right_of_last <= plate.row.contentsMargins().right() + 2  # margine + bordo di 1 px
    preview = develop.preview
    assert plate.geometry().left() == max(10, min((preview.width() - plate.compact_width()) // 2, preview.width() - 10 - plate.compact_width() - plate.expand_room()))  # centrato, o spostato a sinistra quanto serve per allargarsi
    black = develop.backgrounds.buttons()[-1]
    gap = develop.compare_buttons["negative"].mapTo(plate, QPoint(0, 0)).x() - black.mapTo(plate, QPoint(black.width(), 0)).x()
    assert gap >= 24
    w.close()


def test_plate_grows_to_the_right_and_back(app, settings, animations):
    """Il mouse su N | P: il pannellino si allarga in morbido verso destra (bordo sinistro
    fermo, larghezza che solo cresce), il pulsante non si sposta; poi passa su B | A senza uscire
    dalla fila: B | A non si sposta mentre si allarga. Uscendo, tutto torna com'era."""
    w = _window(app, settings)
    develop = w.develop
    plate, negative, before = develop.plate, develop.compare_buttons["negative"], develop.compare_buttons["before_after"]
    rest = plate.geometry()
    xs, widths = set(), []
    record = lambda: (xs.add((plate.x(), negative.mapTo(plate, QPoint(0, 0)).x())), widths.append(plate.width()))
    _enter(app, negative)
    _run(app, motion.EXPAND_MS + 150, record)
    assert xs == {(rest.x(), negative.mapTo(plate, QPoint(0, 0)).x())}
    assert all(b >= a for a, b in zip(widths, widths[1:])) and widths[-1] > rest.width()
    assert len(set(widths)) > 2  # in morbido, non a scatto
    before_x = {before.mapTo(plate, QPoint(0, 0)).x()}
    _enter(app, before)  # dentro la fila: N | P resta largo, B | A cresce verso destra
    _run(app, motion.EXPAND_MS + 150, lambda: before_x.add(before.mapTo(plate, QPoint(0, 0)).x()))
    assert len(before_x) == 1 and negative.text() == "Negative | Positive" and before.text() == "Before | After"
    shrinking = []
    _leave_all(app, develop)
    _run(app, motion.EXPAND_MS + 150, lambda: shrinking.append(plate.width()))
    assert all(b <= a for a, b in zip(shrinking, shrinking[1:]))
    assert plate.geometry() == rest and negative.text() == "N | P"
    w.close()


def test_plate_fast_in_and_out_at_the_edge(app, settings, animations, errors):
    """ERRORE VOLUTO: il mouse entra ed esce dal bordo destro di B | A ogni 20 ms: il bordo
    sinistro del pannellino e dei pulsanti non si muove mai, una animazione per pulsante, alla
    fine compatti."""
    w = _window(app, settings)
    develop = w.develop
    plate, before = develop.plate, develop.compare_buttons["before_after"]
    lefts, running = set(), []

    def record():
        lefts.add((plate.x(), before.mapTo(plate, QPoint(0, 0)).x()))
        running.append(len(motion._running))

    record()
    for _ in range(6):
        _enter(app, before, x=before.width() - 1)
        _run(app, 20, record)
        _leave_all(app, develop)
        _run(app, 20, record)
    _run(app, motion.EXPAND_MS + 150, record)
    assert len(lefts) == 1 and max(running) <= 2  # al più una per pulsante (i due di N | P e B | A)
    assert before.text() == "B | A" and before.width() == before.width_for("B | A")
    w.close()


def test_view_bar_hides_with_t_menu_and_settings(app, settings, errors):
    """T, View › Show View Bar e la casella delle Impostazioni sono la STESSA preferenza,
    ricordata alla riapertura; nascosto, la foto prende anche il suo spazio e le scorciatoie
    restano. ERRORE VOLUTO: pannellino nascosto e finestra alla misura minima, poi rimostrato."""
    w = _window(app, settings)
    develop = w.develop
    preview = develop.preview
    preview.positive = QImage(300, 200, QImage.Format_RGB888)
    shown_rect = preview.image_rect()
    w.actions["view_bar"].trigger()  # come il tasto T
    assert develop.plate.isHidden() and settings.value(VIEW_BAR_KEY) in (False, "false")
    assert preview.image_rect().height() >= shown_rect.height()
    w.resize(w.minimumSize())
    _run(app, 100)
    assert develop.plate.isHidden()
    dialog = SettingsDialog(w)
    dialog.open_page("develop")
    assert not dialog.view_bar.isChecked()
    dialog.view_bar.setChecked(True)
    assert not develop.plate.isHidden() and w.actions["view_bar"].isChecked()
    dialog.view_bar.setChecked(False)
    dialog.reject()
    w.actions["before_after"].trigger()  # `\` con il pannellino nascosto: nessun errore (nessun fotogramma)
    preview.positive = None
    w.close()
    again = _window(app, settings)
    assert again.develop.plate.isHidden() and not again.actions["view_bar"].isChecked()
    again.actions["view_bar"].trigger()
    _run(app, 50)
    assert again.develop.plate.isVisible()
    again.close()


def test_view_bar_preference_rotten(app, settings):
    """ERRORE VOLUTO: valore rovinato nelle preferenze = mostrato (quello di partenza)."""
    settings.setValue(VIEW_BAR_KEY, "forse")
    w = _window(app, settings)
    assert w.develop.plate.isVisible() and w.actions["view_bar"].isChecked()
    w.close()


# --------------------------------------------------------------------------- 2. `\`

def _image(color: str) -> QImage:
    image = QImage(300, 200, QImage.Format_RGB888)
    image.fill(QColor(color))
    return image


def test_backslash_view_draws_the_whole_before_with_a_tag(app):
    """Il "prima" intero sostituisce tutta l'anteprima (nessuna tendina); il cartellino
    "Before" sta nella fascia alta, accanto al contafotogrammi, mai sopra la foto. Sul "dopo"
    nessun cartellino."""
    view = PreviewView()
    view.resize(800, 600)
    view.set_counter("1A / 2")
    view.set_images(_image("#ff0000"), _image("#0000ff"), COMPARE_BEFORE)
    view.set_before_view(True)
    shot = view.grab().toImage()
    target = view.image_rect()
    for x in (target.left() + 5, target.center().x(), target.right() - 5):
        assert shot.pixelColor(x, target.center().y()) == QColor("#0000ff")  # tutto "prima"
    assert target.top() >= COUNTER_BAND
    band = [shot.pixelColor(x, 18) for x in range(0, 800)]
    dark_boxes = sum(1 for c in band if c.lightness() < 30)
    view.set_before_view(False)
    after = view.grab().toImage()
    assert after.pixelColor(target.right() - 5, target.center().y()) == QColor("#ff0000")  # "dopo" (a destra della tendina)
    after_boxes = sum(1 for x in range(0, 800) if after.pixelColor(x, 18).lightness() < 30)
    assert dark_boxes > after_boxes > 0  # il cartellino in più a sinistra del contafotogrammi


def test_backslash_without_frame_and_fast(app, settings, errors):
    """ERRORE VOLUTO: `\\` premuto molte volte di seguito senza fotogrammi: nessun errore,
    nessun "prima", il messaggio al centro resta."""
    w = _window(app, settings)
    for _ in range(9):
        w.actions["before_after"].trigger()
    assert not w.develop.before_view and "No frame to develop" in w.develop.preview.message
    w.close()


# --------------------------------------------------------------------------- 4. pallini ⓘ

@pytest.mark.parametrize("theme_id", ["camera_oscura", "tavolo_luminoso"])
def test_info_dot_letter_has_room(app, theme_id):
    """La "i" (8 px, corsivo) sta dentro il disegno di 10 px interno con almeno 1 px per lato;
    contrasto del testo sul fondo del pallino ≥ 4,5 nei due temi."""
    sheet = stylesheet(load_theme(theme_id))
    assert "font-size: 8px; font-style: italic" in sheet.split("QToolButton#infoButton {")[1].split("}")[0]
    font = QFont(FONT_MONO)
    font.setPixelSize(8)
    font.setItalic(True)
    box = QFontMetricsF(font).tightBoundingRect("i")
    assert box.height() <= 10 - 2 and box.width() <= 10 - 2
    c = load_theme(theme_id).colors

    def lum(hex_color):
        q = QColor(hex_color)
        parts = [(v / 255) for v in (q.red(), q.green(), q.blue())]
        parts = [p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    a, b = sorted((lum(c["text"]), lum(c["raised"])), reverse=True)
    assert (a + 0.05) / (b + 0.05) >= 4.5


# --------------------------------------------------------------------------- 5. Esporta

def test_export_files_caption_has_room(app, settings):
    dialog = ExportDialog(None, settings, "r", [], None, [])
    dialog.show()
    _run(app, 50)
    caption = next(label for label in dialog.findChildren(type(dialog.preview_info))
                   if label.text() == "FILES THAT WILL BE CREATED")
    gap = caption.y() - dialog.preview_info.geometry().bottom()
    assert gap >= FILES_GAP
    dialog.reject()


# --------------------------------------------------------------------------- 6. finestra

def test_first_start_is_maximized_then_as_left(app, settings):
    w = MainWindow(settings)
    w.show_saved()
    _run(app, 50)
    assert w.isMaximized() and not w.isFullScreen()
    w.showNormal()
    w.setGeometry(40, 50, 1100, 700)
    _run(app, 50)
    w.close()
    assert settings.value(WINDOW_MAXIMIZED_KEY) in (False, "false")
    again = MainWindow(settings)
    again.show_saved()
    _run(app, 50)
    assert not again.isMaximized() and again._title_on_screen()  # lo schermo finto offscreen è piccolo: Qt adatta la misura
    again.showMaximized()
    _run(app, 50)
    again.close()
    third = MainWindow(settings)
    third.show_saved()
    _run(app, 50)
    assert third.isMaximized()
    third.close()


@pytest.mark.parametrize("geometry, maximized", [
    (QByteArray(b"rovinato"), "false"),  # misura illeggibile
    ("una stringa", "forse"),  # tipo sbagliato e sì/no assurdo
    (None, "false"),  # solo il sì/no: non è il primo avvio
])
def test_rotten_window_preferences(app, settings, geometry, maximized):
    """ERRORE VOLUTO: preferenze della finestra assurde: finestra normale centrata sullo
    schermo principale, mai un errore."""
    if geometry is not None:
        settings.setValue(WINDOW_GEOMETRY_KEY, geometry)
    settings.setValue(WINDOW_MAXIMIZED_KEY, maximized)
    w = MainWindow(settings)
    w.show_saved()
    _run(app, 50)
    screen = QApplication.primaryScreen().availableGeometry()
    assert not w.isMaximized()
    assert w.width() == w.minimumWidth()  # centrata già con la larghezza vera, non cresciuta dopo
    # 3 px: la piattaforma "offscreen" sposta ogni finestra di 2 px (cornice finta), più mezzo
    # pixel di arrotondamento con una larghezza dispari (es. 1341 px)
    assert abs(w.geometry().center().x() - screen.center().x()) <= 3
    w.close()


def test_window_on_a_missing_screen_comes_back(app, settings):
    """ERRORE VOLUTO: ultima posizione fuori da tutti gli schermi (monitor staccato) o misura
    negativa: la finestra torna sullo schermo principale."""
    w = MainWindow(settings)
    w.show()
    w.setGeometry(-30000, -30000, 1100, 700)
    _run(app, 50)
    w.close()
    again = MainWindow(settings)
    again.show_saved()
    _run(app, 50)
    assert again._title_on_screen()
    again.close()


def test_empty_or_broken_preferences_file(app, tmp_path):
    """ERRORE VOLUTO: file delle preferenze vuoto o pieno di righe senza senso = primo avvio."""
    for text in ("", "[window]\ngeometry=@ByteArray(\\x01\\x02\nmaximized=\x00\x00\n%%%%\n"):
        path = tmp_path / f"prefs{len(text)}.ini"
        path.write_text(text, encoding="utf-8", errors="ignore")
        prefs = QSettings(str(path), QSettings.IniFormat)
        w = MainWindow(prefs)
        w.show_saved()
        _run(app, 50)
        assert w.isVisible()
        w.close()


# --------------------------------------------------------------------------- 7. barra dei menu

@pytest.mark.parametrize("theme_id", ["camera_oscura", "tavolo_luminoso"])
def test_menu_bar_follows_the_theme(app, settings, theme_id):
    """La barra dei menu ha il colore della testata (non una striscia quasi nera); voce
    aperta piena come la voce scelta del menu a tendina."""
    w = _window(app, settings)
    w.set_theme(theme_id)
    _run(app, 50)
    colors = load_theme(theme_id).colors
    bar = w.menuBar()
    shot = bar.grab().toImage()
    assert shot.pixelColor(bar.width() - 5, bar.height() // 2) == QColor(colors["top"])
    sheet = stylesheet(load_theme(theme_id))
    assert "QMenuBar::item:pressed { background: " + colors["hover_bg"] in sheet
    w.close()


# --------------------------------------------------------------------------- 3. scala di Windows

SCALE_SCRIPT = textwrap.dedent(r"""
    import os, sys, time
    from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings
    from PySide6.QtGui import QEnterEvent
    from camera_oscura.ui import motion
    from camera_oscura.ui.app import create_app
    from camera_oscura.ui.main_window import DEVELOP, MainWindow
    app = create_app([])
    motion.ENABLED = True
    motion.reduced_motion = lambda: False
    motion.busy = None
    w = MainWindow(QSettings(sys.argv[1], QSettings.IniFormat))
    w.resize(1440, 900); w.show(); w.show_module(DEVELOP)
    def run(ms, record=None):
        end = time.perf_counter() + ms / 1000
        while time.perf_counter() < end:
            app.processEvents()
            if record: record()
            time.sleep(0.003)
    run(400)
    d = w.develop
    plate, row = d.plate, d.plate.compare_row
    seen = []
    def record():
        seen.append((plate.x(), [b.mapTo(plate, QPoint(0, 0)).x() for b in row.buttons], plate.width()))
    def enter(b, x):
        p = QPointF(x, b.height() / 2)
        app.sendEvent(b, QEnterEvent(p, p, QPointF(b.mapToGlobal(p.toPoint()))))
    def leave():
        for b in row.buttons:
            app.sendEvent(b, QEvent(QEvent.Leave))
        app.sendEvent(row, QEvent(QEvent.Leave))
    for b in row.buttons:
        for x in (0.5, b.width() - 0.5):  # bordi sinistro e destro, mezzo pixel logico
            for _ in range(3):
                enter(b, x); run(15, record); leave(); run(15, record)
        enter(b, 1); run(motion.EXPAND_MS + 120, record); leave(); run(motion.EXPAND_MS + 120, record)
    lefts = {s[0] for s in seen}
    firsts = {s[1][0] for s in seen}
    # larghezze: mai avanti e indietro dentro un'animazione (al più cambi di verso agli eventi)
    widths = [s[2] for s in seen]
    turns = sum(1 for a, b, c in zip(widths, widths[1:], widths[2:]) if (b - a) * (c - b) < 0)
    ok = len(lefts) == 1 and len(firsts) == 1 and plate.width() == widths[0]
    print("RESULT", ok, len(lefts), len(firsts), turns, widths[0], plate.width())
    w.close()
""")


@pytest.mark.slow
@pytest.mark.parametrize("scale", ["1", "1.25", "1.5", "1.75"])
def test_compare_animation_stable_at_windows_scale(tmp_path, scale):
    """La scala di Windows (QT_SCALE_FACTOR, processo separato perché vale solo all'avvio):
    il bordo sinistro del pannellino e di N | P non si muove mai, entrando e uscendo anche dai
    bordi dei pulsanti a mezzo pixel; alla fine la misura di partenza."""
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=scale,
               QT_SCALE_FACTOR_ROUNDING_POLICY="PassThrough")
    out = subprocess.run([sys.executable, "-c", SCALE_SCRIPT, str(tmp_path / "p.ini")], env=env,
                         capture_output=True, text=True, timeout=180)
    line = next((l for l in out.stdout.splitlines() if l.startswith("RESULT")), out.stdout + out.stderr)
    assert line.startswith("RESULT True"), line


def test_blend_sizes_keeps_the_total_and_moves_edges_one_way():
    """Pannelli che si aprono: somma costante, ogni bordo monotono (prima: misure arrotondate
    da sole, somma sbagliata di un pixel avanti e indietro)."""
    start, target = [300, 701, 318], [36, 965, 318]
    previous = None
    for step in range(0, 101):
        sizes = motion.blend_sizes(start, target, step / 100)
        assert sum(sizes) == sum(start) and all(s >= 0 for s in sizes)
        edges = [sizes[0], sizes[0] + sizes[1]]
        if previous is not None:
            assert all(b <= a for a, b in zip(previous, edges)) or all(b >= a for a, b in zip(previous, edges))
        previous = edges
    assert motion.blend_sizes(start, target, 1.0) == target


# --------------------------------------------------------------------------- 2. `\` con scansioni vere

from test_ui_develop import _copy_scans, _import, _preview_done, needs_roll  # noqa: E402


@pytest.mark.slow
@needs_roll
def test_backslash_with_real_frames(app, tmp_path, errors):
    """`\\` su fotogrammi veri (scan_03 e scan_04, copiati): "prima" intero
    e ritorno; una regolazione o un altro fotogramma riportano al "dopo"; con la vista divisa
    accesa `\\` la spegne e mostra il "prima" intero. ERRORE VOLUTO: `\\` premuto 7 volte di
    fila e durante un trascinamento del cursore dell'esposizione."""
    from camera_oscura.ui.develop.panels import EDIT_ADJUSTMENT
    window = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    try:
        roll_id = _import(app, window, _copy_scans(tmp_path / "scans"))
        window.open_in_develop(roll_id, "scan_03")
        develop = window.develop
        assert _preview_done(app, develop)
        toggle = window.actions["before_after"].trigger
        toggle()
        assert develop.before_view and _preview_done(app, develop) and develop.preview._showing_before()
        toggle()
        assert not develop.before_view and not develop.preview._showing_before()
        for _ in range(7):  # in fretta: dispari = "prima"
            toggle()
        assert develop.before_view and _preview_done(app, develop) and develop.preview._showing_before()
        develop._edited(EDIT_ADJUSTMENT, "exposure", 0.4)  # una regolazione: torna al "dopo"
        assert not develop.before_view and not develop.preview._comparing()  # mai un lampo della tendina
        for value in (0.5, 0.6, 0.7):  # durante il trascinamento `\` e poi un altro movimento
            toggle()
            develop._edited(EDIT_ADJUSTMENT, "exposure", value)
            assert not develop.before_view
        toggle()
        develop.move(1)  # altro fotogramma: "dopo"
        assert not develop.before_view and develop.name == "scan_04"
        develop.compare_buttons["before_after"].click()  # vista divisa
        assert develop.compare == COMPARE_BEFORE
        toggle()  # la spegne e mostra il "prima" intero
        assert develop.compare != COMPARE_BEFORE and develop.before_view
        assert not develop.compare_buttons["before_after"].isChecked()
        assert _preview_done(app, develop) and develop.preview._showing_before()
        develop.flush_save()
    finally:
        window.close()


@pytest.mark.parametrize("hurry", [False, True])
def test_sections_open_and_close_without_squeezing_their_content(app, settings, animations, errors, hurry):
    """Mentre una sezione si apre il layout non comprime pulsanti e scritte: il contenuto ha subito le sue misure e
    si scopre dall'alto, anche con clic ravvicinati a metà animazione."""
    window = _window(app, settings)
    window.show_module(DEVELOP)
    section = window.develop.panel.geometry
    section.header.setChecked(True)
    _run(app, 400)
    body = section.body

    def places():
        return {w: w.geometry() for w in body.findChildren(QWidget, options=Qt.FindDirectChildrenOnly)
                if not w.isHidden()}
    wanted, full = places(), body.height()
    assert len(wanted) > 10 and full > 300
    heights, wrong = [], []

    def record():
        if body.isVisible():
            heights.append(section.clip.height())
            wrong.extend(w for w, place in places().items() if place != wanted.get(w))
    for is_open in (False, True):
        section.header.setChecked(is_open)
        if hurry:  # il clic dopo arriva a metà
            _run(app, 60, record)
            section.header.setChecked(not is_open)
            _run(app, 60, record)
            section.header.setChecked(is_open)
        _run(app, 400, record)
        assert body.isVisible() is is_open
    assert not wrong, {type(w).__name__ for w in wrong}
    assert any(0 < h < full - 20 for h in heights)  # l'animazione c'è ancora
    assert body.height() == full and places() == wanted
    assert section.clip.height() == full and section.clip.maximumHeight() > 10000
    window.close()


def test_open_section_follows_rows_that_appear_or_go(app, settings, animations, errors):
    """Il riquadro che taglia il contenuto segue le righe nascoste o mostrate, anche mentre scorre."""
    window = _window(app, settings)
    section = window.develop.panel.geometry
    section.header.setChecked(True)
    _run(app, 400)
    full, row = section.clip.height(), window.develop.panel.geometry_sliders["angle"]
    row.hide()
    _run(app, 100)
    small = section.clip.height()
    assert small < full - 20 and section.body.height() == small
    section.header.setChecked(False)
    _run(app, 400)
    section.header.setChecked(True)
    _run(app, 60)
    row.show()  # a metà apertura
    _run(app, 500)
    assert section.clip.height() == section.body.height() == full
    window.close()
