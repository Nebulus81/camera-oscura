"""Interfaccia "Provino": testata, pannelli laterali chiudibili e ridimensionabili,
confronti compatti, con gli errori voluti: preferenze rovinate, finestra
piccola, carattere mancante, tema rovinato. Piattaforma offscreen, nessuna scansione vera."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QSettings, Qt
from PySide6.QtGui import QEnterEvent, QFont, QFontMetrics
from PySide6.QtWidgets import QLabel, QMessageBox

from camera_oscura.ui.app import create_app
from camera_oscura.ui.develop.page import LEFT_KEY, LEFT_WIDTHS, RIGHT_KEY, RIGHT_WIDTHS
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, THEME_KEY, MainWindow
from camera_oscura.ui.themes import theme as th
from camera_oscura.ui.widgets.side_panel import RAIL_WIDTH, stored_open, stored_width


@pytest.fixture(scope="module")
def app():
    return create_app([])


def _window(app, settings, size=(1440, 900)) -> MainWindow:
    w = MainWindow(settings)
    w.resize(*size)
    w.show()
    w.show_module(DEVELOP)
    for _ in range(5):
        app.processEvents()
    return w


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)


# --------------------------------------------------------------------------- larghezze salvate

@pytest.mark.parametrize("value, expected", [
    ("abc", 300), ("", 300), ("nan", 300), ("inf", 300), ("-inf", 300), ("1e999", 300),
    ("-5", 260), ("0", 260), ("99999", 420), ("259.6", 260), ("421", 420), ("333", 333), (333, 333),
])
def test_stored_width_always_inside_limits(settings, value, expected):
    """Testo, vuoto, infinito, negativo, fuori dai limiti: mai un errore, sempre nei limiti."""
    settings.setValue("k/width", value)
    assert stored_width(settings, "k", 300, 260, 420) == expected


def test_stored_width_missing_key(settings):
    assert stored_width(settings, "nessuno", 300, 260, 420) == 300


@pytest.mark.parametrize("value, expected", [("false", False), (False, False), ("0", True), ("False", True),
                                             ("true", True), ("boh", True), ("", True), (None, True)])
def test_stored_open(settings, value, expected):
    """Chiuso solo con un "false" vero; tutto il resto (anche rovinato, "0" compreso: una sola
    regola per tutte le preferenze) = aperto."""
    if value is not None:
        settings.setValue("k/open", value)
    assert stored_open(settings, "k") is expected


def test_bad_widths_in_preferences_fall_back(app, settings):
    """File delle preferenze con larghezze sbagliate: l'app si apre con i pannelli nei limiti."""
    settings.setValue(LEFT_KEY + "/width", "-120")
    settings.setValue(RIGHT_KEY + "/width", "molto larga")
    settings.setValue(LEFT_KEY + "/open", "forse")
    w = _window(app, settings)
    left, center, right = w.develop.splitter.sizes()
    # sul Mac il contenuto chiede qualche punto più del minimo, e il pannello lo segue
    mac = sys.platform == "darwin"
    low = max(LEFT_WIDTHS[1], w.develop.left_panel.open_minimum()) if mac else LEFT_WIDTHS[1]
    start = max(RIGHT_WIDTHS[0], w.develop.right_panel.open_minimum()) if mac else RIGHT_WIDTHS[0]
    assert left == low <= LEFT_WIDTHS[1] + 10 and right == start <= RIGHT_WIDTHS[0] + 10
    assert w.develop.left_panel.is_open and w.develop.right_panel.is_open
    w.close()


def test_corrupted_preferences_file(app, tmp_path):
    """Preferenze illeggibili (byte a caso, righe spezzate, chiavi mancanti): si apre come nuova."""
    path = tmp_path / "prefs.ini"
    path.write_bytes(b"\xff\xfe\x00[develop\npanels/left/width=\x00\x01\nGarbage ==== ]]]\n" + bytes(range(256)))
    w = _window(app, QSettings(str(path), QSettings.IniFormat))
    sizes = w.develop.splitter.sizes()
    assert LEFT_WIDTHS[1] <= sizes[0] <= LEFT_WIDTHS[2] and RIGHT_WIDTHS[1] <= sizes[2] <= RIGHT_WIDTHS[2]
    assert w.theme_id == th.DEFAULT_THEME
    w.close()


# --------------------------------------------------------------------------- pannelli

def test_panels_close_reopen_and_remember(app, settings):
    w = _window(app, settings)
    develop = w.develop
    develop.left_panel.close_button.click()
    app.processEvents()
    assert not develop.left_panel.is_open and develop.splitter.sizes()[0] == RAIL_WIDTH
    assert not develop.splitter.handle(1).isEnabled()  # accanto al pannello chiuso non si trascina
    develop.splitter.moveSplitter(1000, 2)  # pannello destro allargato col trascinamento
    app.processEvents()
    width = develop.splitter.sizes()[2]
    assert RIGHT_WIDTHS[1] <= width <= RIGHT_WIDTHS[2] and width != RIGHT_WIDTHS[0]
    w.close()
    w = _window(app, settings)  # riaperta: tutto come lasciato
    assert not w.develop.left_panel.is_open
    assert w.develop.splitter.sizes()[2] == width
    w.develop.left_panel.open_button.click()
    app.processEvents()
    assert w.develop.left_panel.is_open and w.develop.splitter.sizes()[0] == LEFT_WIDTHS[0]
    assert w.develop.splitter.handle(1).isEnabled()
    w.close()


def test_panels_never_beyond_limits_when_dragged(app, settings):
    w = _window(app, settings)
    splitter = w.develop.splitter
    splitter.moveSplitter(5, 1)  # tutto a sinistra
    splitter.moveSplitter(5000, 1)  # tutto a destra
    app.processEvents()
    assert LEFT_WIDTHS[1] <= splitter.sizes()[0] <= LEFT_WIDTHS[2]
    assert LEFT_WIDTHS[1] <= int(settings.value(LEFT_KEY + "/width")) <= LEFT_WIDTHS[2]
    w.close()


@pytest.mark.parametrize("size", [(1024, 640), (900, 560)])
def test_small_window_with_wide_panels(app, settings, size):
    """Finestra piccola (anche sotto il minimo) con i pannelli al massimo: nessuna
    sovrapposizione, l'anteprima mai a zero, il centro tra i due pannelli."""
    settings.setValue(LEFT_KEY + "/width", LEFT_WIDTHS[2])
    settings.setValue(RIGHT_KEY + "/width", RIGHT_WIDTHS[2])
    w = _window(app, settings, size)
    develop = w.develop
    left, center, right = develop.left_panel, develop.splitter.widget(1), develop.right_panel
    assert left.geometry().right() < center.geometry().left()
    assert center.geometry().right() < right.geometry().left()
    assert right.geometry().right() <= develop.splitter.width()
    assert develop.preview.width() >= develop.preview.minimumWidth() > 0
    assert develop.preview.height() >= develop.preview.minimumHeight() > 0
    assert left.width() >= LEFT_WIDTHS[1] and right.width() >= RIGHT_WIDTHS[1]
    w.close()


def test_library_panels(app, settings):
    """Libreria: archivio e fotogramma chiudibili, larghezze nei limiti anche con preferenze
    sbagliate, stato ricordato, finestra piccola senza sovrapposizioni."""
    from camera_oscura.ui.library.page import ARCHIVE_KEY, ARCHIVE_WIDTHS, DETAIL_KEY, DETAIL_WIDTHS
    settings.setValue(ARCHIVE_KEY + "/width", "-3")
    settings.setValue(DETAIL_KEY + "/width", "1e9")
    w = _window(app, settings, (1024, 640))
    w.show_module(LIBRARY)
    app.processEvents()
    lib = w.library
    left, center, right = lib.left_panel, lib.splitter.widget(1), lib.right_panel
    assert left.width() == ARCHIVE_WIDTHS[1] and DETAIL_WIDTHS[1] <= right.width() <= DETAIL_WIDTHS[2]
    assert left.geometry().right() < center.geometry().left() < center.geometry().right() < right.geometry().left()
    assert center.width() > 200
    lib.right_panel.close_button.click()
    app.processEvents()
    assert lib.splitter.sizes()[2] == RAIL_WIDTH
    w.close()
    w = _window(app, settings)
    assert not w.library.right_panel.is_open and w.library.left_panel.is_open
    w.close()


# --------------------------------------------------------------------------- testata e confronti

def test_header(app, settings):
    w = _window(app, settings)
    on, off = w.tab_buttons.button(DEVELOP), w.tab_buttons.button(LIBRARY)
    assert on.height() > off.height()
    assert w.roll_picker.isVisible()  # il menu dei rullini nella testata, nello Sviluppo
    w.show_module(LIBRARY)
    app.processEvents()
    # il menu "Roll" c'è anche nella Libreria
    assert w.roll_picker.isVisible() and on.height() < off.height()
    assert w.export_button.text() == "Export…" and w.export_button.objectName() == "quietButton"
    w.close()


def test_compare_buttons_expand_and_delay_tip(app, settings):
    w = _window(app, settings)
    button = w.develop.compare_buttons["negative"]
    assert button.text() == "N | P"
    app.sendEvent(button, QEnterEvent(QPoint(3, 3), QPoint(3, 3), button.mapToGlobal(QPoint(3, 3))))
    assert button.text() == "Negative | Positive" and button.tip_timer.isActive()
    assert button.tip_timer.interval() == 1500  # 1,5 s
    app.sendEvent(button, QEvent(QEvent.ToolTip))  # il suggerimento immediato di Qt non passa
    app.sendEvent(button, QEvent(QEvent.Leave))
    app.sendEvent(button.parentWidget(), QEvent(QEvent.Leave))  # si ricompatta uscendo dalla fila
    assert button.text() == "N | P" and not button.tip_timer.isActive()
    button.setFocus(Qt.TabFocusReason)
    app.processEvents()
    assert button.text() == "Negative | Positive"  # anche da tastiera
    w.close()


def test_frame_counter_never_over_the_photo(app):
    """Il contafotogrammi sta nella fascia alta: la foto comincia sotto."""
    from PySide6.QtGui import QImage
    from camera_oscura.ui.develop.preview import COUNTER_BAND, PreviewView
    view = PreviewView()
    view.resize(500, 400)
    view.set_images(QImage(1000, 400, QImage.Format_RGB888), None)  # foto molto larga
    view.set_counter("13A / 36")
    assert view.image_rect().top() >= COUNTER_BAND
    view.resize(300, 900)  # e molto alta
    view.set_images(QImage(200, 2000, QImage.Format_RGB888), None)
    assert view.image_rect().top() >= COUNTER_BAND


# --------------------------------------------------------------------------- focus solo da tastiera

def _near(widget, x, y, color: str) -> bool:
    from PySide6.QtGui import QColor
    pixel, want = widget.grab().toImage().pixelColor(x, y), QColor(color)
    return max(abs(pixel.red() - want.red()), abs(pixel.green() - want.green()),
               abs(pixel.blue() - want.blue())) <= 8


def test_no_focus_ring_after_mouse_click_ring_with_tab(app, settings):
    """Dopo un clic del mouse nessun riquadro arancione
    (titolo di una scheda appena aperta, barra di un cursore, pulsanti, linguette, anteprima);
    con Tab il riquadro c'è (accessibilità)."""
    from PySide6.QtTest import QTest
    from camera_oscura.ui.themes.theme import keyboard_focus
    w = _window(app, settings)
    accent = th.load_theme(th.DEFAULT_THEME).colors["accent"]
    panel = w.develop.panel
    header = panel.slider_sections["channel_balance"].header
    slider = panel.geometry_sliders["angle"].slider
    clicked = [header, slider, w.develop.compare_buttons["negative"], w.tab_buttons.button(LIBRARY),
               w.develop.left_panel.close_button]
    for widget in clicked:
        widget.setFocusPolicy(Qt.StrongFocus)  # anche i pulsanti che col clic prendono il focus
        QTest.mouseClick(widget, Qt.LeftButton, Qt.NoModifier, QPoint(4, widget.height() // 2))
        app.processEvents()
        if widget.hasFocus():
            assert widget.property("kbd") is False and not keyboard_focus(widget), widget
    w.show_module(DEVELOP)
    app.processEvents()
    header.setFocus(Qt.MouseFocusReason)
    app.processEvents()
    assert not _near(header, 1, header.height() // 2, accent)  # nessun bordo arancione
    header.clearFocus()
    header.setFocus(Qt.TabFocusReason)
    app.processEvents()
    assert header.property("kbd") is True and _near(header, 1, header.height() // 2, accent)
    # Tab vero: il widget che riceve il focus ha il riquadro, quello lasciato lo perde
    QTest.keyClick(header, Qt.Key_Tab)
    app.processEvents()
    focused = app.focusWidget()
    assert focused is not header and focused.property("kbd") is True
    assert header.property("kbd") is False
    # Anteprima (disegnata a mano): clic = nessun anello, Tab = anello
    preview = w.develop.preview
    from PySide6.QtGui import QImage
    image = QImage(300, 200, QImage.Format_RGB888)
    image.fill(0x404040)
    preview.set_images(image, None)  # l'anello si disegna con un'immagine mostrata
    QTest.mouseClick(preview, Qt.LeftButton, Qt.NoModifier, preview.rect().center())
    app.processEvents()
    assert preview.hasFocus() and not keyboard_focus(preview)
    assert not _near(preview, 1, preview.height() // 2, accent)
    preview.clearFocus()
    preview.setFocus(Qt.TabFocusReason)
    app.processEvents()
    assert keyboard_focus(preview) and _near(preview, 1, preview.height() // 2, accent)
    w.close()


# --------------------------------------------------------------------------- Impostazioni

def test_settings_seven_pages_and_shortcuts_from_help(app, settings, monkeypatch):
    from camera_oscura.ui.dialogs.settings import PAGES, SettingsDialog
    opened = []
    monkeypatch.setattr(SettingsDialog, "exec", lambda self: opened.append(self.current_page()))
    w = _window(app, settings)
    w.actions["shortcuts"].trigger()
    assert opened == ["shortcuts"]
    w.settings_button.click()
    assert opened[-1] == "general"
    dialog = SettingsDialog(w)
    assert [dialog.nav.item(i).text() for i in range(dialog.nav.count())] == [
        "General", "Appearance", "Develop", "Import and export", "Catalog and data", "Keyboard Shortcuts",
        *([] if sys.platform == "darwin" else ["Advanced"]), "About"]  # Avanzate (motore di calcolo)
    assert len(PAGES) == 8 and len(dialog.pages) == dialog.stack.count()
    # nessun comando finto: ogni pulsante e casella della finestra è attivo
    from PySide6.QtWidgets import QAbstractButton
    assert all(b.isEnabled() for b in dialog.findChildren(QAbstractButton))
    dialog.reject()
    w.close()


def test_settings_write_the_same_preferences_as_the_windows(app, settings):
    """Le scelte delle Impostazioni sono quelle della finestra Esporta e dello Sviluppo."""
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    settings.setValue("export/quality", "rovinato")  # valore sbagliato nelle preferenze
    w = _window(app, settings)
    dialog = SettingsDialog(w)
    assert dialog.quality.checkedButton().text() == "High"  # ripiega sul valore di partenza
    dialog.quality.button(0).click()
    dialog.space.button(1).click()
    assert settings.value("export/quality") == "low" and settings.value("export/color_space") == "adobe_rgb"
    dialog.backgrounds.button(0).click()
    assert w.develop.background_id() == "white" and settings.value("develop/background") == "white"
    dialog.file_name.setText("{roll}_{n}")
    dialog.file_name.editingFinished.emit()
    assert settings.value("export/file_name") == "{roll}_{n}"
    dialog.file_name.setText("   ")  # vuoto: il nome della scansione
    dialog.file_name.editingFinished.emit()
    assert settings.value("export/file_name") == ""
    assert dialog.file_example.text() == "IMG_0001.dng"  # esempio fisso dell'interfaccia (settings.py)
    dialog.reject()
    w.close()


def test_compress_warning_only_when_ticked_and_ok_remembered(app, settings):
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    w = _window(app, settings)
    dialog = SettingsDialog(w)
    dialog.open_page("files")
    dialog.show()
    app.processEvents()
    assert not dialog.compress.isChecked() and not dialog.compress_warning.isVisible()
    dialog.compress.setChecked(True)
    assert dialog.compress_warning.isVisible() and settings.value("export/compress_dng") in (True, "true")
    dialog.findChildren(QLabel)  # (solo per l'albero)
    ok = [b for b in dialog.compress_warning.findChildren(type(w.export_button)) if b.text() == "OK"][0]
    ok.click()
    assert not dialog.compress_warning.isVisible()
    dialog.compress.setChecked(False)
    dialog.compress.setChecked(True)
    assert not dialog.compress_warning.isVisible()  # preso visione: non torna
    dialog.reject()
    w.close()


def test_export_compress_warning_and_noise_note(app, settings):
    """Esporta: avviso del DNG compresso solo con la casella spuntata e il DNG scelto; OK =
    preso visione (anche per le Impostazioni); nota su rumore e nitidezza."""
    from camera_oscura.ui.dialogs.export import ExportDialog
    w = _window(app, settings)
    dialog = ExportDialog(w, settings, "r", [], None, [])
    dialog.show()
    app.processEvents()
    assert not dialog.compress_warning.isVisible()
    dialog.compress.setChecked(True)
    assert dialog.compress_warning.isVisible()
    dialog.formats.button(1).setChecked(True)  # TIFF: la compressione non vale, niente avviso
    app.processEvents()
    assert not dialog.compress.isEnabled() and not dialog.compress_warning.isVisible()
    dialog.formats.button(0).setChecked(True)
    app.processEvents()
    assert dialog.compress_warning.isVisible()
    dialog.compress_ok.click()
    assert not dialog.compress_warning.isVisible() and settings.value("export/compress_warning_seen") in (True, "true")
    note = dialog.noise_note.text()
    assert "reduces no noise" in note and "DNG the Lightroom default" in note and "TIFF none" in note
    dialog.reject()
    again = ExportDialog(w, settings, "r", [], None, [])
    again.compress.setChecked(True)
    assert not again.compress_warning.isVisibleTo(again)  # preso visione: non torna
    again.reject()
    w.close()


def test_reopen_last_roll_can_be_switched_off(app, settings, tmp_path):
    from camera_oscura.core.roll_batch import ImportSession, import_roll_data
    from camera_oscura.ui.dialogs.settings import REOPEN_KEY
    folder = tmp_path / "finte"
    folder.mkdir()
    for name in ("A.CR3", "B.CR3"):
        (folder / name).write_bytes(b"x")
    w = _window(app, settings)
    w.library.auto_resume = False
    first = w.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"), folder, "uno")
    w.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"), folder, "due")
    second = max(r.id for r in w.catalog.rolls())
    from camera_oscura.ui.main_window import SESSION_ROLL_KEY
    settings.setValue(SESSION_ROLL_KEY, first)  # la sessione salvata è sul primo rullino
    w.library.reload_rolls(second)
    w._restore_session()
    assert w.library.roll_id == first  # accesa (di partenza): si riapre il rullino salvato
    settings.setValue(REOPEN_KEY, False)
    w.library.reload_rolls(second)
    w._restore_session()
    assert w.library.roll_id == second  # spenta: nessuna riapertura
    w.close()


# --------------------------------------------------------------------------- caratteri e temi

def test_missing_title_font_falls_back(app, monkeypatch):
    """Fraunces non caricabile: nessun errore, un carattere di sistema al suo posto, testo leggibile."""
    from PySide6.QtGui import QFontDatabase
    real = QFontDatabase.addApplicationFontFromData

    def broken(data):
        return -1 if bytes(data[:4096]).find(b"Fraunces") >= 0 or bytes(data).find(b"F\x00r\x00a\x00u\x00n") >= 0 \
            else real(data)

    monkeypatch.setattr(QFontDatabase, "addApplicationFontFromData", staticmethod(broken))
    failed = th.load_fonts()
    assert th.FONT_TITLE in failed
    assert "georgia" in [s.lower() for s in QFont.substitutes(th.FONT_TITLE)]
    label = QLabel("Camera Oscura")
    label.setObjectName("brand")
    font = QFont(th.FONT_TITLE)
    font.setPixelSize(21)
    assert QFontMetrics(font).horizontalAdvance("Camera Oscura") > 50  # si vede, non è vuoto


def test_missing_fonts_folder(app, monkeypatch):
    """Cartella dei caratteri sparita: tutte e tre le famiglie con la riserva, nessuna eccezione."""
    from importlib import resources as res

    class Gone:
        def __truediv__(self, _other):
            return self

        def iterdir(self):
            raise FileNotFoundError("fonts")

    monkeypatch.setattr(res, "files", lambda _pkg: Gone())
    failed = th.load_fonts()
    assert {th.FONT_TITLE, th.FONT_TEXT, th.FONT_MONO} <= set(failed)


@pytest.mark.parametrize("token", ["edge", "hover_ink", "film_accent", "text"])
def test_theme_missing_color_clear_error(token):
    data = {"schema_version": 1, "id": "x", "name": "X", "dark": True,
            "colors": {k: v for k, v in th.load_theme("camera_oscura").colors.items() if k != token}}
    with pytest.raises(th.ThemeError) as error:
        th.theme_from_dict(data)
    assert error.value.code == th.ERR_MISSING_FIELD and error.value.detail == f"colors.{token}"


def test_broken_saved_theme_falls_back_with_message(app, settings, monkeypatch):
    """Il tema scelto ha il file rovinato: messaggio con il codice e il tema predefinito, niente
    schermata a metà."""
    real = th.load_theme

    def load(theme_id):
        if theme_id == "tavolo_luminoso":
            raise th.ThemeError(th.ERR_MISSING_FIELD, "colors.edge")
        return real(theme_id)

    import camera_oscura.ui.main_window as mw
    monkeypatch.setattr(mw, "load_theme", load)
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: shown.append(args[2]))
    settings.setValue(THEME_KEY, "tavolo_luminoso")
    w = MainWindow(settings)
    assert w.theme_id == th.DEFAULT_THEME and settings.value(THEME_KEY) == th.DEFAULT_THEME
    assert shown and "missing_field" in shown[0] and "colors.edge" in shown[0]
    assert real(th.DEFAULT_THEME).colors["edge"] in app.styleSheet()
    w.close()


def test_broken_default_theme_raises(app, settings, monkeypatch):
    """Rovinato anche il predefinito: l'errore arriva alla finestra degli errori d'avvio."""
    import camera_oscura.ui.main_window as mw

    def load(theme_id):
        raise th.ThemeError(th.ERR_INVALID_JSON, theme_id)

    monkeypatch.setattr(mw, "load_theme", load)
    with pytest.raises(th.ThemeError):
        MainWindow(settings)
