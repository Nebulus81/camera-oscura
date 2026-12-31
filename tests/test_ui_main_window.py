"""Temi come dati e finestra principale (senza finestre visibili: piattaforma offscreen)."""

import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QFontDatabase, QPalette

from camera_oscura.ui.app import create_app
from camera_oscura.ui.dialogs.settings import SettingsDialog
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, THEME_KEY, MainWindow
from camera_oscura.ui.themes import theme as th

MOCKUP_CSS = Path(__file__).parents[1] / "docs" / "design" / "theme-reference" / "mockup.css"
PROVINO_CSS = Path(__file__).parents[1] / "docs" / "design" / "theme-reference" / "provino.css"


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)


@pytest.fixture
def window(app, settings):
    w = MainWindow(settings)
    yield w
    w.close()
    w.deleteLater()


# --------------------------------------------------------------------------- temi come dati

def _mockup_tokens(css_class: str, css: Path = MOCKUP_CSS) -> dict[str, str]:
    block = re.search(r"^\.%s \{(.*?)\}" % css_class, css.read_text(encoding="utf-8"),
                      re.S | re.M).group(1)
    return {name.replace("-", "_"): value.lower()
            for name, value in re.findall(r"--([\w-]+):(#[0-9a-fA-F]{6})", block)}


# Due confronti separati: i 21 colori di partenza vengono da docs/design/theme-reference/mockup.css,
# i 7 per il contrasto dell'interfaccia "Provino" da docs/design/theme-reference/provino.css.
NEW_TOKENS = ("edge", "ok_text", "hover_bg", "hover_ink", "paper", "neutral", "film_accent")


@pytest.mark.parametrize("theme_id, css_class",
                         [("camera_oscura", "dark"), ("tavolo_luminoso", "light")])
def test_theme_equals_mockup_css(theme_id, css_class):
    """I 21 colori di partenza = mockup.css, uno per uno e tutti."""
    colors = th.load_theme(theme_id).colors
    assert {k: v for k, v in colors.items() if k not in NEW_TOKENS} == _mockup_tokens(css_class)


@pytest.mark.parametrize("theme_id, css_class",
                         [("camera_oscura", "dark"), ("tavolo_luminoso", "light")])
def test_contrast_tokens_equal_provino_css(theme_id, css_class):
    """I 7 colori per il contrasto = provino.css; nessun altro colore in più."""
    colors = th.load_theme(theme_id).colors
    provino = _mockup_tokens(css_class, PROVINO_CSS)
    assert set(colors) - set(_mockup_tokens(css_class)) == set(NEW_TOKENS)
    assert {k: colors[k] for k in NEW_TOKENS} == {k: provino[k] for k in NEW_TOKENS}


def test_light_theme_contrast_choice():
    """Arancione e ambra del tema chiaro più scuri."""
    colors = th.load_theme("tavolo_luminoso").colors
    assert (colors["accent"], colors["warn"]) == ("#a95416", "#8f6410")


def _luminance(hex_color: str) -> float:
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    rgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


@pytest.mark.parametrize("theme_id", th.THEME_IDS)
@pytest.mark.parametrize("fg, bg", [("text", "top"), ("text", "panel"), ("text", "tipbg"),
                                    ("text2", "top"), ("text2", "menubar"), ("text2", "panel"),
                                    ("accent_ink", "accent"), ("accent", "panel"),
                                    ("accent", "top"),
                                    ("warn", "panel"),
                                    # Bottoni e schede: testo sul fondo neutro, al
                                    # passaggio del mouse e premuto; attivo/principale pieno arancione
                                    ("text", "raised"), ("text", "hover"), ("text", "line2")])
def test_contrast_at_least_4_5(theme_id, fg, bg):
    """WCAG AA per il testo normale; text3 è solo per testi disattivati e segnaposto."""
    c = th.load_theme(theme_id).colors
    assert _contrast(c[fg], c[bg]) >= 4.5


@pytest.mark.parametrize("theme_id", th.THEME_IDS)
@pytest.mark.parametrize("fg, bg", [("accent", "raised"), ("accent", "panel"), ("accent", "top"),
                                    ("text", "raised"), ("accent_ink", "accent")])
def test_button_edges_at_least_3(theme_id, fg, bg):
    _assert_edge(theme_id, fg, bg)


# Interfaccia "Provino": testi sui colori per il contrasto ≥ 4,5 e bordi dei controlli ≥ 3
@pytest.mark.parametrize("theme_id", th.THEME_IDS)
@pytest.mark.parametrize("fg, bg", [("hover_ink", "hover_bg"), ("ok_text", "panel"), ("ok_text", "raised"),
                                    ("text", "paper"), ("text2", "paper"), ("text2", "raised"),
                                    ("text", "canvas"), ("accent_ink", "accent")])
def test_text_contrast_at_least_4_5(theme_id, fg, bg):
    c = th.load_theme(theme_id).colors
    assert _contrast(c[fg], c[bg]) >= 4.5


@pytest.mark.parametrize("theme_id", th.THEME_IDS)
@pytest.mark.parametrize("fg, bg", [("edge", "panel"), ("edge", "raised"), ("edge", "top"), ("edge", "canvas"),
                                    ("edge", "tipbg"), ("film_accent", "film"), ("hover_bg", "panel"),
                                    ("hover_bg", "raised"), ("warn", "raised")])
def test_edges_at_least_3(theme_id, fg, bg):
    """Bordi di campi, pulsanti, schede e maniglie (`edge`); contorno del fotogramma corrente
    sulla pellicola nera (`film_accent`); pulsante pieno con il mouse sopra."""
    _assert_edge(theme_id, fg, bg)


def _assert_edge(theme_id, fg, bg):
    """WCAG 1.4.11 (elementi non di testo, almeno 3:1): il bordo arancione dei bottoni si stacca dal
    fondo del bottone e della pagina; il bordo del focus si vede sul bottone neutro (colore del
    testo) e su quello pieno arancione (colore del suo testo; il testo chiaro del tema scuro
    sull'arancione era 1,96:1, trovato da questo test)."""
    c = th.load_theme(theme_id).colors
    assert _contrast(c[fg], c[bg]) >= 3.0


@pytest.mark.parametrize("theme_id", th.THEME_IDS)
@pytest.mark.slow
def test_buttons_and_tabs_as_drawn(app, window, theme_id):
    """Sui pixel DISEGNATI (non solo sul foglio di stile):
    linguetta attiva del colore del foglio con il segno arancione in alto, spenta più scura;
    riga di base della testata interrotta sotto la linguetta attiva; confronto acceso pieno
    arancione, spento sul fondo rialzato, due riquadri separati; bottone d'azione con il bordo
    arancione di 2 px."""
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QPushButton
    window.set_theme(theme_id)
    window.resize(1500, 950)
    window.show()
    window.show_module(DEVELOP)
    develop = window.develop
    develop.set_compare("before_after")
    for _ in range(5):
        app.processEvents()
    c = th.load_theme(theme_id).colors

    def near(widget, x, y, token) -> bool:
        pixel = widget.grab().toImage().pixelColor(x, y)
        want = QColor(c[token])
        return max(abs(pixel.red() - want.red()), abs(pixel.green() - want.green()),
                   abs(pixel.blue() - want.blue())) <= 6

    on, off = window.tab_buttons.button(DEVELOP), window.tab_buttons.button(LIBRARY)
    assert on.height() > off.height()  # la linguetta attiva sporge
    assert near(on, on.width() // 2, 1, "accent") and near(on, on.width() // 2, on.height() // 2 + 8, "panel")
    assert near(off, off.width() // 2, off.height() - 4, "hover")
    bar = window.topbar
    under_on = on.mapTo(bar, on.rect().bottomLeft()).x() + on.width() // 2
    under_off = off.mapTo(bar, off.rect().bottomLeft()).x() + off.width() // 2
    assert near(bar, under_on, bar.height() - 1, "panel") and near(bar, under_off, bar.height() - 1, "edge")
    negative, before = develop.compare_buttons["negative"], develop.compare_buttons["before_after"]
    assert near(before, before.width() // 2, 4, "accent") and near(negative, negative.width() // 2, 5, "raised")
    assert near(negative, negative.width() // 2, 0, "edge")
    assert negative.geometry().right() < before.geometry().left()  # due riquadri separati
    action = QPushButton("Choose file…", window)
    action.resize(160, 34)
    action.show()
    app.processEvents()
    assert near(action, action.width() // 2, 1, "accent") and near(action, action.width() // 2, 8, "raised")
    action.deleteLater()
    window.set_theme("camera_oscura")


def test_button_and_tab_styles(app, window):
    """Regole del foglio di stile dei due temi: linguette del raccoglitore,
    pulsanti con il bordo di 2 px pieni arancioni con il mouse sopra (testo a contrasto), il
    principale pieno, controlli con il bordo `edge`, confronti compatti con l'acceso pieno."""
    for theme_id in th.THEME_IDS:
        qss = th.stylesheet(th.load_theme(theme_id))
        c = th.load_theme(theme_id).colors
        flat = " ".join(qss.split())
        assert f"QToolButton#tab:checked {{ background: {c['panel']}; color: {c['text']}; " \
               f"border-top: 4px solid {c['accent']}; }}" in flat
        assert f"QPushButton {{ background: {c['raised']}; color: {c['text']}; border: 2px solid {c['accent']};" in flat
        assert f"QPushButton:hover {{ background: {c['hover_bg']}; color: {c['hover_ink']}; " \
               f"border-color: {c['hover_bg']}; }}" in flat
        assert f"QPushButton:default, QPushButton#accentButton {{ background: {c['accent']}; " \
               f"color: {c['accent_ink']};" in flat
        assert f"QToolButton#compareButton:checked {{ background: {c['accent']}; color: {c['accent_ink']};" in flat
        assert f"QLineEdit, QComboBox {{ background: {c['raised']}; color: {c['text']}; border: 2px solid {c['edge']};" in flat
        # Bottoni con un bordo per id: serve la loro regola del focus, quella generale perderebbe.
        # Focus da tastiera soltanto (kbd, ui/app.FocusRing): nessun :focus fuori dai campi di testo
        assert f"QPushButton#folderButton {{ background: {c['raised']}; border: 2px solid {c['accent']};" in flat
        assert f'QPushButton#folderButton[kbd="true"] {{ border: 2px solid {c["text"]}; }}' in flat
        assert [line for line in qss.splitlines() if ":focus" in line and "QLineEdit" not in line] == []
    buttons = window.develop.compare_buttons.values()
    assert all(b.objectName() == "compareButton" for b in buttons)
    assert [b.text() for b in buttons] == ["N | P", "B | A"]
    assert [b.accessibleName() for b in buttons] == ["Negative | Positive", "Before | After"]


def _theme_data(**changes):
    data = {"schema_version": 1, "id": "x", "name": "X", "dark": True,
            "colors": dict(th.load_theme("camera_oscura").colors)}
    data.update(changes)
    return data


@pytest.mark.parametrize("data, code", [
    (_theme_data(schema_version=2), th.ERR_UNSUPPORTED_VERSION),
    (_theme_data(schema_version=True), th.ERR_INVALID_VALUE),
    (_theme_data(dark="yes"), th.ERR_INVALID_VALUE),
    (_theme_data(name=" "), th.ERR_INVALID_VALUE),
    ({"schema_version": 1, "id": "x", "name": "X", "dark": True}, th.ERR_MISSING_FIELD),
])
def test_theme_errors(data, code):
    with pytest.raises(th.ThemeError) as error:
        th.theme_from_dict(data)
    assert error.value.code == code


def test_theme_color_errors():
    colors = dict(th.load_theme("camera_oscura").colors)
    for bad, code in ((dict(colors, accent="orange"), th.ERR_INVALID_VALUE),
                      (dict(colors, extra="#000000"), th.ERR_INVALID_VALUE),
                      ({k: v for k, v in colors.items() if k != "text"}, th.ERR_MISSING_FIELD)):
        with pytest.raises(th.ThemeError) as error:
            th.theme_from_dict(_theme_data(colors=bad))
        assert error.value.code == code
    with pytest.raises(th.ThemeError) as error:
        th.load_theme("blue")
    assert error.value.code == th.ERR_UNKNOWN_THEME


@pytest.mark.parametrize("theme_id", th.THEME_IDS)
def test_stylesheet_fully_substituted(theme_id):
    qss = th.stylesheet(th.load_theme(theme_id))
    assert "$" not in qss and th.load_theme(theme_id).colors["accent"] in qss


def test_fonts_registered(app):
    families = QFontDatabase.families()
    for family in (th.FONT_TITLE, th.FONT_TEXT, th.FONT_MONO):
        assert family in families


# --------------------------------------------------------------------------- finestra

ENABLED = {"settings", "quit", "library", "develop", "theme_camera_oscura",
           "theme_tavolo_luminoso", "minimize", "full_screen", "about",
           "import", "remove_roll", "pick", "reject", "unflag", "previous", "next",
           "export",
           "remove_frames", "remeasure",
           "panels", "lights_out",  # Tab (sull'anteprima o sul provino) e L
           "rotate_left", "rotate_right", "flip",  # anche nella Libreria
           "view_bar",  # T mostra / nasconde il pannellino della vista
           "shortcuts"}  # Aiuto › Scorciatoie apre la pagina delle Impostazioni


def test_menus(window):
    titles = [a.text().replace("&", "") for a in window.menuBar().actions()]
    assert titles == ["File", "Edit", "View", "Frame", "Window", "Help"]
    enabled = {key for key, action in window.actions.items() if action.isEnabled()}
    assert enabled == ENABLED  # le voci dei passi futuri sono visibili ma disattivate
    assert all(action.text() for action in window.actions.values())


def test_module_switch(window):
    assert window.pages.currentIndex() == LIBRARY
    window.actions["develop"].trigger()
    assert window.pages.currentIndex() == DEVELOP
    assert window.tab_buttons.checkedId() == DEVELOP
    assert window.actions["develop"].isChecked() and not window.actions["library"].isChecked()
    window.tab_buttons.button(LIBRARY).click()
    assert window.pages.currentIndex() == LIBRARY and window.actions["library"].isChecked()


def test_icon_buttons_accessible(window):
    for button, name in ((window.help_button, "Help"), (window.settings_button, "Settings")):
        assert button.accessibleName() == name and button.toolTip() == name
        assert not button.icon().isNull()
    assert window.help_button.menu() is window.help_menu


@pytest.mark.slow
def test_theme_switch_and_saved(app, window, settings):
    assert window.theme_id == th.DEFAULT_THEME  # preferenze vuote
    window.actions["theme_tavolo_luminoso"].trigger()
    light = th.load_theme("tavolo_luminoso").colors
    assert app.palette().color(QPalette.Window).name() == light["panel"]
    assert light["top"] in app.styleSheet()
    assert settings.value(THEME_KEY) == "tavolo_luminoso"
    reopened = MainWindow(settings)
    assert reopened.theme_id == "tavolo_luminoso"
    assert reopened.actions["theme_tavolo_luminoso"].isChecked()
    reopened.close()


def test_unknown_saved_theme_falls_back(app, settings):
    settings.setValue(THEME_KEY, "neon")
    w = MainWindow(settings)
    assert w.theme_id == th.DEFAULT_THEME
    w.close()


@pytest.mark.slow
def test_settings_dialog_applies_theme(window):
    dialog = SettingsDialog(window)
    cards = {b.property("themeId"): b for b in dialog.theme_buttons.buttons()}
    assert cards[th.DEFAULT_THEME].isChecked()
    cards["tavolo_luminoso"].click()
    assert window.theme_id == "tavolo_luminoso"
    window.set_theme("camera_oscura")  # anche dal menu: la scheda scelta segue
    assert cards["camera_oscura"].isChecked() and not cards["tavolo_luminoso"].isChecked()
    dialog.reject()
