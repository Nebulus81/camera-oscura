"""Interfaccia piccola della 0.2: separatori del pannello Base, link in Informazioni, finestra
sugli schermi stretti, bordo dei pannelli dopo una perdita di focus, miniature da rifare dopo un
riavvio, avvisi sul colore della base senza doppioni, riquadro delle impostazioni illeggibili.
Ogni test ha l'errore voluto che deve vedere. Piattaforma offscreen."""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame

from camera_oscura.ui.develop.panels import SliderRow
from camera_oscura.ui.main_window import DEVELOP
from camera_oscura.ui.themes.theme import load_theme
from test_ui_develop import _shown, app, errors, needs_roll, window  # noqa: F401


def _layout_order(layout) -> list:
    """Gli elementi del contenuto in ordine: id del cursore oppure "rule" per un separatore."""
    order = []
    for i in range(layout.count()):
        item = layout.itemAt(i)
        widget = item.widget()
        if isinstance(widget, SliderRow):
            order.append(widget.parameter.id)
        elif item.layout() is not None:
            inner = item.layout()
            if any(isinstance(inner.itemAt(j).widget(), QFrame)
                   and inner.itemAt(j).widget().objectName() == "panelRule" for j in range(inner.count())):
                order.append("rule")
    return order


# --------------------------------------------------------------------------- 1. separatori
@pytest.mark.parametrize("theme_id", ["camera_oscura", "tavolo_luminoso"])
def test_basic_panel_rules(app, window, errors, theme_id):
    """Riga grigia breve tra Temperatura/Tinta, i cursori di tono e Vividezza/Saturazione, nel
    colore `line2` del tema, larga circa metà del pannello (non a tutta larghezza)."""
    window.set_theme(theme_id)
    window.show_module(DEVELOP)
    section = window.develop.panel.slider_sections["basic"]
    section.header.setChecked(True)
    _shown(app, window)
    order = _layout_order(section.content)
    assert order == ["temperature", "tint", "rule", "exposure", "contrast", "highlights", "shadows",
                     "whites", "blacks", "rule", "vibrance", "saturation"]
    rules = [w for w in section.body.findChildren(QFrame) if w.objectName() == "panelRule"]
    assert len(rules) == 2
    line2 = QColor(load_theme(theme_id).colors["line2"])
    for rule in rules:
        assert rule.height() == 2 and 0.3 < rule.width() / window.develop.panel.sliders["exposure"].width() < 0.7
        pixel = rule.grab().toImage().pixelColor(rule.width() // 2, 0)
        assert pixel.rgb() == line2.rgb()
    # un po' più d'aria tra i cursori del pannello Base che negli altri pannelli
    others = window.develop.panel.slider_sections["channel_balance"].content.spacing()
    assert section.content.spacing() > others


# --------------------------------------------------------------------------- 2. link in Informazioni
def test_project_url_only_https():
    """Errori voluti: indirizzo vuoto, non https, chiave mancante, testo senza virgola → None."""
    from camera_oscura.version import project_url
    good = ["Homepage, https://github.com/Nebulus81/camera-oscura", "Issues, https://github.com/x/y/issues"]
    assert project_url("Homepage", good) == "https://github.com/Nebulus81/camera-oscura"
    assert project_url("Issues", good) == "https://github.com/x/y/issues"
    for wrong in (["Homepage, "], ["Homepage, http://example.com"], ["Homepage, javascript:alert(1)"],
                  ["Homepage https://example.com"], ["Homepage, https://"], ["Issues, https://a.b"], []):
        assert project_url("Homepage", wrong) is None, wrong
    assert project_url("Homepage") == "https://github.com/Nebulus81/camera-oscura"  # da pyproject.toml


def test_about_links(app, window, errors, monkeypatch):
    """Pagina Informazioni delle Impostazioni e Aiuto › Informazioni: "Project page" e "Report a
    problem" aprono il browser; con un indirizzo che non va il pulsante è spento, nessun crash."""
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    from camera_oscura.ui.dialogs import settings as settings_module
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    dialog = SettingsDialog(window)
    buttons = dialog.link_buttons
    assert [b.text() for b in buttons.values()] == ["Project page", "Report a problem", "Check for updates"]
    QTest.mouseClick(buttons["Homepage"], Qt.LeftButton)
    QTest.mouseClick(buttons["Issues"], Qt.LeftButton)
    assert opened == ["https://github.com/Nebulus81/camera-oscura", "https://github.com/Nebulus81/camera-oscura/issues"]
    dialog.deleteLater()
    assert 'href="https://github.com/Nebulus81/camera-oscura/issues"' in window.about_text()
    # Errore voluto: indirizzi spariti (copia senza metadati) → pulsanti spenti, testo senza link
    monkeypatch.setattr(settings_module, "project_url", lambda key: None)
    monkeypatch.setattr(settings_module, "releases_url", lambda url=None: None)  # anche quello fisso
    dialog = SettingsDialog(window)
    assert not any(b.isEnabled() for b in dialog.link_buttons.values())
    QTest.mouseClick(dialog.link_buttons["Homepage"], Qt.LeftButton)
    assert len(opened) == 2 and "href" not in window.about_text()
    dialog.deleteLater()


# --------------------------------------------------------------------------- 3. schermi stretti
# Lo schermo più stretto da provare: 1366 × 768 al 125% su Windows; sul Mac 1280 punti (13 pollici)
NARROW_WIDTH = 1280 if sys.platform == "darwin" else 1093

NARROW_SCRIPT = r'''
import json, os, sys, tempfile, time
from PySide6.QtCore import QSettings
from camera_oscura.ui import app as app_module, motion
from camera_oscura.ui.language import install_translation
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow
from camera_oscura.ui.dialogs.import_roll import ImportDialog
from camera_oscura.ui.dialogs.settings import SettingsDialog
from camera_oscura.ui.dialogs.export import ExportDialog
lang = sys.argv[1]
prefs = QSettings(os.path.join(tempfile.mkdtemp(), "p.ini"), QSettings.IniFormat)
app = app_module.create_app([]); install_translation(app, lang); motion.ENABLED = False
def settle(s=0.5):
    end = time.perf_counter() + s
    while time.perf_counter() < end: app.processEvents(); time.sleep(0.01)
w = MainWindow(prefs); w.show_saved(); settle()
out = {"screen": [app.primaryScreen().availableGeometry().width(), app.primaryScreen().availableGeometry().height()],
       "min_height": w.minimumHeight(), "pages": {}, "dialogs": {}}
for name, page, index in (("library", w.library, LIBRARY), ("develop", w.develop, DEVELOP)):
    w.show_module(index); settle(0.3)
    state = {"open": [page.left_panel.is_open, page.right_panel.is_open], "min": w.minimumSizeHint().width()}
    page.left_panel.set_open(True); settle(0.3)  # come il clic sulla striscia
    state["after_left"] = [page.left_panel.is_open, page.right_panel.is_open, w.minimumSizeHint().width()]
    page.right_panel.set_open(True); settle(0.3)
    state["after_right"] = [page.left_panel.is_open, page.right_panel.is_open, w.minimumSizeHint().width()]
    out["pages"][name] = state
for name, make in (("import", lambda: ImportDialog(w)), ("settings", lambda: SettingsDialog(w)),
                   ("export", lambda: ExportDialog(w, prefs, "Roll", [], None, []))):
    d = make(); d.show(); settle(0.2)
    out["dialogs"][name] = [d.width(), d.height(), d.minimumWidth(), d.minimumHeight()]
    d.reject()
w.close()
print("RESULT" + json.dumps(out))
'''


def _narrow(tmp_path, lang: str, width: int = NARROW_WIDTH, height: int = 576, script: str = NARROW_SCRIPT,
            args: list[str] | None = None) -> dict:
    """La finestra in un processo con uno schermo finto (offscreen) di width × height px logici:
    1366 × 768 al 125% meno la barra di Windows = 1093 × 576."""
    import json
    import subprocess
    screen = tmp_path / "screen.json"
    screen.write_text(json.dumps({"screens": [{"name": "s", "x": 0, "y": 0, "width": width, "height": height,
                                               "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1.25}]}))
    path = tmp_path / "narrow.py"
    path.write_text(script, encoding="utf-8")
    # percorso relativo: i due punti di "C:" separerebbero le opzioni della piattaforma
    env = {**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={screen.name}"}
    done = subprocess.run([sys.executable, str(path), *(args or [lang])], capture_output=True, text=True, env=env,
                          timeout=120, cwd=tmp_path)
    line = next((l for l in done.stdout.splitlines() if l.startswith("RESULT")), None)
    assert line is not None, done.stderr[-2000:]
    return json.loads(line[len("RESULT"):])


@pytest.mark.parametrize("lang", ["en", "it"])
def test_narrow_screen_window_fits(tmp_path, lang):
    """1366 × 768 al 125%: finestra e dialoghi ci stanno; nella Libreria un pannello laterale
    alla volta (resta il destro), aprendo l'altro il primo si chiude; lo Sviluppo ci sta con
    tutti e due. Errore voluto: senza la regola la Libreria chiede 1290 (en) / 1364 (it) px."""
    result = _narrow(tmp_path, lang)
    room_w, room_h = result["screen"]
    assert result["min_height"] + 40 <= room_h
    library, develop = result["pages"]["library"], result["pages"]["develop"]
    assert library["open"] == [False, True] and library["min"] <= room_w
    assert library["after_left"][:2] == [True, False] and library["after_left"][2] <= room_w
    assert library["after_right"][:2] == [False, True] and library["after_right"][2] <= room_w
    assert develop["open"] == [True, True] and develop["min"] <= room_w
    for name, (w, h, min_w, min_h) in result["dialogs"].items():
        assert w <= room_w and h + 40 <= room_h and min_h + 40 <= room_h, name


def test_wide_screen_keeps_both_panels(tmp_path):
    """Errore voluto al contrario: su uno schermo largo la regola non chiude nulla."""
    result = _narrow(tmp_path, "it", 1920, 1040)
    assert result["pages"]["library"]["open"] == [True, True]
    assert result["pages"]["library"]["after_right"][:2] == [True, True]


BOUNCE_SCRIPT = r'''
import json, os, sys, tempfile, time
from pathlib import Path
from PySide6.QtCore import QRect, QSettings
from camera_oscura.catalog.catalog import Catalog
from camera_oscura.ui import app as app_module, motion
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow
page_name, mode, anim = sys.argv[1], sys.argv[2], sys.argv[3] == "anim"
folder = Path(tempfile.mkdtemp())
# un nome di scansione lungo e senza spazi
(folder / "s1").mkdir()
long_name = "SampleScans-Roll-09-LongestNAMES_EVER-extra-long-name.DNG"
for name in (long_name, "B.DNG"):
    (folder / "s1" / name).write_bytes(b"x" * 100)
prefs = QSettings(str(folder / "p.ini"), QSettings.IniFormat)
for key in ("library/panels/right/width", "develop/panels/right/width"):
    prefs.setValue(key, 470)  # larghezza ricordata grande
with Catalog(folder / "catalog.sqlite") as catalog:
    catalog.add_roll({"schema_version": 1, "film_profile": "generic-c41",
                      "sessions": {"s1": {"folder": "s1"}},
                      "frames": [{"session": "s1", "file": long_name}, {"session": "s1", "file": "B.DNG"}]},
                     folder, name="Roll")
app = app_module.create_app([]); motion.ENABLED = anim
def settle(s=0.6):
    end = time.perf_counter() + s
    while time.perf_counter() < end: app.processEvents(); time.sleep(0.01)
w = MainWindow(prefs); w.library.auto_resume = False; w.show_saved(); settle()
room = app.primaryScreen().availableGeometry()
page = w.library if page_name == "library" else w.develop
if page_name == "develop":
    w.open_in_develop(w.library.roll_id, w.library.current_name()); settle()
if mode == "max":
    w.showMaximized()
else:
    w.showNormal()
    w.setGeometry(QRect(room.width() // 2 if mode == "half" else 0, 0,
                        room.width() // 2 if mode == "half" else room.width(), room.height() - 40))
settle()
steps = []
def step(tag):
    f = w.geometry()  # l'area della finestra (i bordi invisibili di Windows possono uscire di poco)
    steps.append([tag, page.left_panel.is_open, page.right_panel.is_open, f.left(), f.right(), f.width()])
for tag, panel, on in (("left", page.left_panel, True), ("right", page.right_panel, True),
                       ("right_closed", page.right_panel, False), ("right_again", page.right_panel, True)):
    panel.set_open(on); settle(); step(tag)
w.close()
print("RESULT" + json.dumps({"room": [room.left(), room.right(), room.width()], "steps": steps}))
'''


@pytest.mark.parametrize("page_name, mode", [("library", "snap"), ("library", "max"),
                                             ("develop", "half"), ("develop", "max")])
@pytest.mark.parametrize("anim", ["anim", "still"])
def test_narrow_screen_panels_never_push_the_window_off_screen(tmp_path, page_name, mode, anim):
    """1366 × 768 al 125%: pannello sinistro aperto, destro aperto, chiuso,
    riaperto. La finestra non esce mai dallo schermo e non resta allargata. Errore voluto: con il
    nome lungo della scansione la scheda del fotogramma chiedeva 470 px e la finestra 1232."""
    result = _narrow(tmp_path, "en", script=BOUNCE_SCRIPT, args=[page_name, mode, anim])
    left, right, width = result["room"]
    for tag, left_open, right_open, f_left, f_right, f_width in result["steps"]:
        assert f_width <= width and f_left >= left and f_right <= right, (tag, result)
    if page_name == "library":  # uno solo alla volta: con la scheda del fotogramma insieme non ci stanno
        assert [s[1:3] for s in result["steps"]] == [[True, False], [False, True], [False, False], [False, True]]


# --------------------------------------------------------------------------- 4. bordo dopo Alt+Tab
def _mouse(widget, kind, pos, buttons):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    local = QPointF(pos)
    button = Qt.LeftButton if kind in (QMouseEvent.Type.MouseButtonPress, QMouseEvent.Type.MouseButtonRelease) \
        else Qt.NoButton
    event = QMouseEvent(kind, local, QPointF(widget.mapToGlobal(pos)), button, buttons, Qt.NoModifier)
    QApplication.sendEvent(widget, event)


def test_panel_edge_released_after_alt_tab(app, window, errors):
    """Trascinando il bordo di un pannello, Alt+Tab porta il rilascio del tasto a un'altra
    finestra: Qt non lo riceve e la maniglia restava "premuta". Con il mouse che la segue
    (mouse tracking, acceso per il colore al passaggio) il bordo seguiva il puntatore anche a
    tasto su. Errore voluto: movimento SENZA tasto dopo una pressione → il bordo non si muove e
    la maniglia è rilasciata."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QMouseEvent
    window.show_module(DEVELOP)
    _shown(app, window)
    splitter = window.develop.splitter
    handle = splitter.handle(2)  # tra anteprima e pannello destro
    centre = handle.rect().center()
    before = splitter.sizes()
    _mouse(handle, QMouseEvent.Type.MouseButtonPress, centre, Qt.LeftButton)
    _mouse(handle, QMouseEvent.Type.MouseMove, centre + QPoint(-30, 0), Qt.LeftButton)
    app.processEvents()
    dragged = splitter.sizes()
    assert dragged[2] == before[2] + 30  # col tasto giù il bordo segue
    # Alt+Tab: il rilascio va a un'altra finestra; poi il mouse torna e si muove a tasto su
    _mouse(handle, QMouseEvent.Type.MouseMove, centre + QPoint(-90, 0), Qt.NoButton)
    _mouse(handle, QMouseEvent.Type.MouseMove, centre + QPoint(-120, 0), Qt.NoButton)
    app.processEvents()
    assert splitter.sizes() == dragged and not handle.pressed and not splitter.dragging()
    # un trascinamento nuovo funziona ancora
    _mouse(handle, QMouseEvent.Type.MouseButtonPress, centre, Qt.LeftButton)
    _mouse(handle, QMouseEvent.Type.MouseMove, centre + QPoint(10, 0), Qt.LeftButton)
    _mouse(handle, QMouseEvent.Type.MouseButtonRelease, centre + QPoint(10, 0), Qt.NoButton)
    assert splitter.sizes()[2] == dragged[2] - 10


# --------------------------------------------------------------------------- 5. miniature dopo un riavvio
@pytest.mark.slow
@needs_roll
def test_stale_thumbnails_after_restart_without_develop(app, tmp_path, errors):
    """Impostazioni cambiate e app chiusa prima che la miniatura si rifacesse (`stale.json`):
    al riavvio, restando nella Libreria, la miniatura si rifà da sola; quelle già valide NON si
    riscrivono (stessi byte e stessa data). Errori voluti in `stale.json`: un fotogramma che non
    c'è più nel rullino e un secondo rullino senza misure valide → ignorati, nessun crash."""
    from dataclasses import replace
    from PySide6.QtCore import QSettings
    from camera_oscura.ui.main_window import MainWindow
    from test_ui_develop import _copy_scans, _fake_roll, _import, _wait
    prefs = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    first = MainWindow(prefs)
    roll_id = _import(app, first, _copy_scans(tmp_path / "scansioni"))
    other = _fake_roll(first, tmp_path)  # misure assenti: non si può rifare nulla
    catalog = first.catalog
    store = catalog.thumbnails
    changed, kept = "scan_04", "scan_03"
    settings = catalog.frame_settings(roll_id, changed)
    catalog.set_frame_settings(roll_id, changed, replace(settings, adjustments={**settings.adjustments, "exposure": 1.5}))
    store.set_stale(roll_id, {changed, "scan_32"})
    store.set_stale(other, {"A"})
    paths = {n: store.image_path(roll_id, n) for n in (changed, kept)}
    before = {n: (p.read_bytes(), p.stat().st_mtime_ns) for n, p in paths.items()}
    prefs.setValue("session/page", 0)  # si riparte nella Libreria
    first.close()
    first.deleteLater()
    app.processEvents()

    window = MainWindow(prefs)
    try:
        window.show_saved()
        assert window.pages.currentIndex() == 0
        assert _wait(app, lambda: store.stale(roll_id) == set(), 90), store.stale(roll_id)
        assert paths[changed].read_bytes() != before[changed][0]
        assert (paths[kept].read_bytes(), paths[kept].stat().st_mtime_ns) == before[kept]
        # il rullino senza misure: la Libreria lo rimisura da sola (ripresa dell'import), le
        # miniature in sospeso non danno errori (fixture `errors`)
        assert window.develop.roll_id is None  # lo Sviluppo non si è aperto
    finally:
        window.close()
        window.deleteLater()


# --------------------------------------------------------------------------- 7. avvisi sul colore della base
def test_base_colour_warnings_shown_once(app):
    """Due o più avvisi sul colore della base → UN avviso con i motivi (etichetta vera "Film base",
    nessun codice interno); uno solo → il suo testo di sempre; gli altri avvisi restano a parte;
    nessun doppione. ERRORE VOLUTO: codici ripetuti e un codice sconosciuto."""
    from camera_oscura.ui.library.page import BASE_COLOUR_CODES, warning_text, warning_texts
    one = warning_texts(["not_uniform"])
    assert one == [warning_text("not_uniform")]
    many = warning_texts(["frame_cut", "auto_uncertain", "too_dark", "not_uniform", "too_dark", "clipped"])
    assert len(many) == 2 and many[0] == warning_text("frame_cut")
    assert "Film base" in many[1] and "estimated" in many[1] and "very dark scan" in many[1]
    # i motivi sulla stessa voce: un avviso, un pallino
    assert many[1].endswith(": estimated, very dark scan, uneven base, base overexposed in places.")
    assert "\n" not in many[1] and "•" not in many[1]
    assert all("_" not in text for text in many)
    every = warning_texts(list(BASE_COLOUR_CODES) + ["qualcosa_di_nuovo", "qualcosa_di_nuovo"])
    assert len(every) == 2 and every[1] == warning_text("qualcosa_di_nuovo")
    assert warning_texts([]) == []


def test_base_colour_warnings_same_in_library_and_develop(app, window, tmp_path, errors):
    """Lo stesso fotogramma con tre avvisi della base: nella scheda della Libreria una sola voce
    della base, e lo Sviluppo conta "1 warning" con lo stesso testo."""
    from camera_oscura.catalog.thumbnails import FrameInfo
    from test_ui_develop import _fake_roll
    roll_id = _fake_roll(window, tmp_path)
    store = window.catalog.thumbnails
    info = FrameInfo(found=True, in_analysis=True, warnings=["auto_uncertain", "not_uniform", "too_small"])
    store.write_frame(roll_id, "A", info)
    window.library.reload_rolls(roll_id)
    window.library.select_frame(roll_id, "A")
    app.processEvents()
    text = window.library.d_warnings.text()
    assert text.count("Film base") == 1 and "uneven base" in text and "little base visible" in text
    assert "The film base is not even" not in text  # il testo singolo non si ripete
    assert "estimated, uneven base, little base visible." in text and "•" not in text  # uno solo: senza pallino
    develop = window.develop
    window.open_in_develop(roll_id, "A")
    app.processEvents()
    assert develop.chip.text().endswith("1 warning")
    assert develop.chip.toolTip().count("Film base") == 1
    assert develop.chip.toolTip().endswith(": estimated, uneven base, little base visible.")


def test_warnings_are_a_bulleted_list(app, window, tmp_path, errors):
    """Più avvisi: un pallino ciascuno nella scheda della Libreria, nel suggerimento del rullino,
    nel suggerimento e nel riquadro dello Sviluppo; i lettori di schermo leggono testo semplice.
    ERRORE VOLUTO: un testo con caratteri HTML non rompe l'elenco."""
    from camera_oscura.catalog.thumbnails import FrameInfo, RollInfo
    from camera_oscura.ui.library.page import bulleted, warning_text
    from test_ui_develop import _fake_roll
    assert bulleted([]) == "" and bulleted(["a < b"]) == "a < b"  # uno solo: testo semplice, senza pallino
    risky = bulleted(["a <b>\nfile & co", "due"])
    assert risky.count("•") == 2 and "a &lt;b&gt;<br>file &amp; co" in risky
    roll_id = _fake_roll(window, tmp_path)
    store = window.catalog.thumbnails
    store.write_frame(roll_id, "A", FrameInfo(True, True, ("frame_cut", "auto_uncertain", "not_uniform", "too_dark")))
    store.write_roll(roll_id, RollInfo(2, 1, ("roll_white_single_frame", "flat_too_dark")))
    window.library.reload_rolls(roll_id)
    window.library.select_frame(roll_id, "A")
    app.processEvents()
    library = window.library
    assert library.d_warnings.text().count("•") == 2 and "estimated, uneven base, very dark scan." in library.d_warnings.text()
    tip = library.sum_levels.toolTip()
    assert tip.count("•") == 2 and warning_text("roll_white_single_frame") in tip
    assert "<" not in library.sum_levels.accessibleDescription()
    window.open_in_develop(roll_id, "A")
    app.processEvents()
    develop = window.develop
    assert develop.chip.text().endswith("2 warnings") and develop.chip.toolTip().count("•") == 2
    assert "<" not in develop.chip.accessibleName() + develop.chip.accessibleDescription()
    develop.chip.click()
    assert develop.warnings_popup.text().count("•") == 2
    develop.close_warnings()


@pytest.mark.slow
@needs_roll
def test_stale_round_survives_an_interrupted_request(app, window, tmp_path, errors, monkeypatch):
    """La richiesta solo di miniature fermata da una richiesta dell'utente
    PRIMA di fare una miniatura (nessun `thumbnailsMade`): il giro riparte quando il lavoro torna
    libero e le rifà. ERRORE VOLUTO: una scansione che dà sempre errore di scrittura → si
    rinuncia al rullino quando torna con gli stessi nomi dopo un tentativo, nessun giro infinito."""
    from dataclasses import replace
    from camera_oscura.ui.develop import preview_job
    from test_ui_develop import _copy_scans, _import, _wait
    roll_id = _import(app, window, _copy_scans(tmp_path / "scansioni"))
    catalog, develop = window.catalog, window.develop
    store = catalog.thumbnails
    name = "scan_04"
    settings = catalog.frame_settings(roll_id, name)
    catalog.set_frame_settings(roll_id, name, replace(settings, adjustments={**settings.adjustments, "exposure": 1.0}))
    real = preview_job.make_thumbnail
    calls = []

    def first_interrupted(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:  # come un clic dell'utente proprio adesso
            develop.job._worker.interrupted = True
            raise preview_job._Superseded
        return real(*args, **kwargs)

    monkeypatch.setattr(preview_job, "make_thumbnail", first_interrupted)
    store.set_stale(roll_id, {name})
    assert develop.roll_id != roll_id
    develop.refresh_other_thumbnails()
    assert _wait(app, lambda: store.stale(roll_id) == set(), 60), store.stale(roll_id)
    assert len(calls) == 2

    def always_fails(*args, **kwargs):
        calls.append(args)
        raise OSError("disco bloccato")

    monkeypatch.setattr(preview_job, "make_thumbnail", always_fails)
    calls.clear()
    develop._set_stale(roll_id, add=[name])  # di nuovo da rifare, con lo stesso nome: si riprova
    develop.refresh_other_thumbnails()
    assert _wait(app, lambda: roll_id in develop._others_gave_up, 30), (len(calls), develop._others_sent, develop.job.running, store.stale(roll_id), develop.roll_id)
    _wait(app, lambda: False, 4)  # più di due giri del timer: nessun altro tentativo
    assert len(calls) == 1 and store.stale(roll_id) == {name}  # un tentativo; resta da rifare al prossimo avvio
