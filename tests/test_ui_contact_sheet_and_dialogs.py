"""Interfaccia "Provino": provino della Libreria, finestre e preferenze.
Errori voluti: preferenze vecchie o rovinate, attributi DWM mancanti, cambio rapido di modulo,
provini di 0, 1, 6, 7 e 36 fotogrammi, finestre strette e larghe. Piattaforma offscreen."""

import os
import re
import tomllib
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QFontMetrics, QPixmap
from PySide6.QtWidgets import QApplication, QListWidgetItem, QWidget

from camera_oscura.catalog.catalog import PICK, REJECT
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.render import Settings
from camera_oscura.ui import titlebar
from camera_oscura.ui.app import create_app
from camera_oscura.ui.develop.panels import CHANNELS_KEY, ONE_OPEN_KEY, stored_channels, stored_one_open
from camera_oscura.ui.dialogs.export import FORMAT_JPEG, ExportDialog, stored_compress
from camera_oscura.ui.library.contact_sheet import (
    PER_STRIP, ROLE_LABEL, ROLE_NAME, ROLE_PICK, ContactSheet, brand_label,
)
from camera_oscura.ui.library.page import changed_groups, elide_words
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow, app_version
from camera_oscura.ui.themes import theme as th

ROOT = Path(__file__).parents[1]


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)


@pytest.fixture
def window(app, settings):
    w = MainWindow(settings)
    w.resize(1440, 900)
    w.show()
    yield w
    w.close()


@pytest.fixture
def errors(monkeypatch):
    """Eccezioni negli slot di Qt (che altrimenti si perdono)."""
    import sys
    caught = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: caught.append(args))
    return caught


# --------------------------------------------------------------------------- compressione del DNG

@pytest.mark.parametrize("value, expected", [
    (None, False), ("false", False), (False, False), ("true", True), (True, True),
    ("1", False), ("yes", False), ("", False), ("TRUE", False), (3, False),
])
def test_compress_one_value_spenta_di_partenza(settings, value, expected):
    """Preferenze vecchie o rovinate: spento; acceso solo con un vero "true"."""
    if value is not None:
        settings.setValue("export/compress_dng", value)
    assert stored_compress(settings) is expected


def test_compress_shared_between_export_and_settings(app, window, settings):
    """UNA chiave: cambiata in Esporta (anche con Annulla) la vedono le Impostazioni, e viceversa."""
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    dialog = ExportDialog(window, settings, "r", [], None, [])
    assert not dialog.compress.isChecked()  # spenta di partenza
    dialog.compress.setChecked(True)
    dialog.reject()  # anche annullando la finestra Esporta
    prefs = SettingsDialog(window)
    assert prefs.compress.isChecked()
    prefs.compress.setChecked(False)
    prefs.reject()
    again = ExportDialog(window, settings, "r", [], None, [])
    assert not again.compress.isChecked()
    again.reject()


# --------------------------------------------------------------------------- un solo pannello, canali

@pytest.mark.parametrize("value, expected", [(None, False), ("true", True), (True, True), ("forse", False),
                                             ("", False), (7, False)])
def test_stored_one_open(settings, value, expected):
    if value is not None:
        settings.setValue(ONE_OPEN_KEY, value)
    assert stored_one_open(settings) is expected


@pytest.mark.parametrize("value, expected", [(None, "LRGB"), ("rg", "RG"), ("BL", "LB"), ("xyz", "LRGB"),
                                             ("", "LRGB"), (42, "LRGB")])
def test_stored_channels(settings, value, expected):
    if value is not None:
        settings.setValue(CHANNELS_KEY, value)
    assert stored_channels(settings) == expected


def test_one_panel_open_and_channels_live(app, window, settings):
    panel = window.develop.panel
    for section in panel.sections():
        section.header.setChecked(True)
    panel.one_open.setChecked(True)
    assert settings.value(ONE_OPEN_KEY) in (True, "true")
    panel.geometry.header.setChecked(False)
    panel.geometry.header.setChecked(True)  # aperta questa: le altre si chiudono
    assert [s.header.isChecked() for s in panel.sections()].count(True) == 1 and panel.geometry.header.isChecked()
    # canali: l'ultimo acceso non si spegne
    for key in "LRG":
        panel.channel_buttons[key].setChecked(False)
    panel.channel_buttons["B"].setChecked(False)
    assert panel.channel_buttons["B"].isChecked() and panel.histogram.channels == "B"
    assert settings.value(CHANNELS_KEY) == "B"
    # dalle Impostazioni: la stessa impostazione, subito nel pannello
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    prefs = SettingsDialog(window)
    assert prefs.one_open.isChecked() and [k for k, b in prefs.channels.items() if b.isChecked()] == ["B"]
    prefs.channels["R"].setChecked(True)
    assert panel.histogram.channels == "RB" and panel.channel_buttons["R"].isChecked()
    prefs.one_open.setChecked(False)
    assert not panel.one_open.isChecked()
    prefs.reject()


# --------------------------------------------------------------------------- versione

def test_version_from_one_source():
    """La versione viene SOLO da pyproject.toml (metadati del pacchetto): 0.1.0, mai scritta nel codice."""
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert declared == "0.1.0" and app_version() == declared
    literal = re.compile(r"[\"']0\.\d+\.\d+[\"']")
    offenders = [str(p.relative_to(ROOT)) for p in (ROOT / "src").rglob("*.py") if literal.search(p.read_text(encoding="utf-8"))]
    assert offenders == []


# --------------------------------------------------------------------------- barra del titolo

def test_title_bar_never_fails(app, monkeypatch):
    widget = QWidget()
    colors = th.load_theme("camera_oscura").colors
    assert titlebar.apply_title_bar(widget, colors, True) == {}  # offscreen: nulla, nessun errore
    monkeypatch.setattr(titlebar.QApplication, "platformName", staticmethod(lambda: "windows"))
    monkeypatch.setattr(titlebar.sys, "platform", "win32")
    calls = []

    def unsupported(hwnd, attribute, value):  # Windows 10: colori non supportati
        calls.append(attribute)
        if attribute in (titlebar.CAPTION_COLOR, titlebar.TEXT_COLOR, titlebar.BORDER_COLOR):
            return False
        return attribute == titlebar.DARK_MODE_OLD

    monkeypatch.setattr(titlebar, "_dwm_set", unsupported)
    done = titlebar.apply_title_bar(widget, colors, True)
    assert done[titlebar.CAPTION_COLOR] is False and done[titlebar.DARK_MODE_OLD] is True
    monkeypatch.setattr(titlebar, "_dwm_set", lambda *a: (_ for _ in ()).throw(OSError("dwmapi")))
    assert set(titlebar.apply_title_bar(widget, colors, False).values()) == {False}

    class NoHandle(QWidget):
        def winId(self):
            raise RuntimeError("no handle")

    assert titlebar.apply_title_bar(NoHandle(), colors, True) == {}
    monkeypatch.setattr(titlebar.sys, "platform", "linux")
    assert titlebar.apply_title_bar(widget, colors, True) == {}
    assert titlebar.colorref("#102030") == 0x302010


def test_title_bars_follow_the_theme(app, window, monkeypatch):
    seen = []
    monkeypatch.setattr(titlebar, "apply_title_bar", lambda w, colors, dark: seen.append((dark, colors["top"])))
    window.set_theme("tavolo_luminoso")
    assert (False, th.load_theme("tavolo_luminoso").colors["top"]) in seen
    window.set_theme("camera_oscura")


# --------------------------------------------------------------------------- cambio di modulo

def test_rapid_switching_library_develop(app, window, errors):
    for i in range(30):
        window.switch_module(DEVELOP if i % 2 == 0 else LIBRARY)
        if i % 7 == 0:
            app.processEvents()
    window.switch_module(DEVELOP)
    for _ in range(5):
        app.processEvents()
    assert errors == []
    assert window.pages.currentIndex() == DEVELOP == window.tab_buttons.checkedId()
    on, off = window.tab_buttons.button(DEVELOP), window.tab_buttons.button(LIBRARY)
    assert on.height() > off.height() and window.actions["develop"].isChecked()
    assert window.pages.graphicsEffect() is None  # nessuna dissolvenza rimasta a metà


# --------------------------------------------------------------------------- provino

def _sheet(count: int, width: int, film: str = "Kodak Gold 200", labels: bool = True) -> ContactSheet:
    sheet = ContactSheet()
    sheet.set_colors(th.load_theme("camera_oscura").colors)
    sheet.set_film(film)
    picture = QPixmap(60, 40)
    picture.fill()
    for n in range(count):
        item = QListWidgetItem()
        item.setData(ROLE_NAME, f"F{n}")
        item.setData(ROLE_LABEL, f"{n + 1}A" if labels else str(n + 1))
        item.setData(ROLE_PICK, (PICK, REJECT, "")[n % 3])
        item.setData(0x1, picture)  # Qt.DecorationRole
        sheet.addItem(item)
    sheet.resize(width, 600)
    sheet.show()
    QApplication.processEvents()
    sheet.fit_strips()
    QApplication.processEvents()
    return sheet


@pytest.mark.parametrize("count", [0, 1, 6, 7, 36])
@pytest.mark.parametrize("width", [560, 900, 2400])
def test_contact_sheet_six_per_strip(app, count, width):
    """Sempre 6 per striscia (l'ultima anche incompleta) a ogni larghezza; con la finestra più
    larga le foto crescono."""
    sheet = _sheet(count, width, film="Kodak Gold 200 " * 8, labels=count % 2 == 0)  # nome lunghissimo
    rows: dict[int, list[int]] = {}
    for n in range(count):
        rect = sheet.visualItemRect(sheet.item(n))
        rows.setdefault(rect.y(), []).append(n)
    sizes = [len(r) for _, r in sorted(rows.items())]
    assert sizes == [min(PER_STRIP, count - i) for i in range(0, count, PER_STRIP)]
    sheet.grab()  # disegno completo (scritte, segni a gessetto) senza errori
    sheet.close()


def test_contact_sheet_grows_with_the_window(app):
    small, large = _sheet(12, 700), _sheet(12, 1800)
    assert large.sheet_delegate.width > small.sheet_delegate.width > 0
    large.set_zoom(50)  # cursore Dimensione: strisce più strette, sempre 6
    assert large.sheet_delegate.width < 1800 // 6
    rows = {large.visualItemRect(large.item(n)).y() for n in range(6)}
    assert len(rows) == 1
    small.close()
    large.close()


def test_brand_label():
    assert brand_label("Kodak Gold 200") == "KODAK 5"
    assert brand_label("Generic C-41") == "" and brand_label("") == "" and brand_label("   ") == ""


def test_elide_words_never_cuts_a_word(app):
    metrics = QFontMetrics(app.font())
    text = "KODAK GOLD 200 · 36 EXP."
    for width in range(30, metrics.horizontalAdvance(text) + 10, 7):
        shown = elide_words(metrics, text, width)
        if shown != text and " " in shown:
            kept = shown.removesuffix(" …").split()
            assert kept == text.split()[:len(kept)]  # solo parole intere dall'inizio


# --------------------------------------------------------------------------- modificati

def test_changed_groups():
    profile = next(iter(builtin_profiles().values()))
    start = Settings(profile)
    assert changed_groups(start, start) == []
    from dataclasses import replace
    from camera_oscura.core.geometry.transform import GeometrySettings
    edited = replace(start, adjustments={"exposure": 0.5, "balance_red": 10}, geometry=GeometrySettings(flip=True),
                     use_flat_field=False)
    assert changed_groups(edited, start) == ["Conversion", "Geometry", "Channel balance", "Basic"]


# --------------------------------------------------------------------------- Esporta

def test_jpeg_only_without_also_a_jpeg(app, window, settings):
    """Con "JPEG only" la voce "Also a JPEG" non si offre (prima: visibile, spenta e spuntata)."""
    settings.setValue("export/also_jpeg", True)
    dialog = ExportDialog(window, settings, "r", [], None, [])
    dialog.show()
    dialog.formats.button(2).setChecked(True)  # JPEG only
    app.processEvents()
    assert dialog.main_format() == FORMAT_JPEG and not dialog.also_jpeg.isVisible()
    assert dialog.options().formats() == (FORMAT_JPEG,) and dialog.jpeg_options.isEnabled()
    dialog.formats.button(0).setChecked(True)
    app.processEvents()
    assert dialog.also_jpeg.isVisible()
    dialog.reject()


def test_show_folder_missing_folder(window, tmp_path):
    """"Show the folder at the end" con la cartella sparita: nulla, nessun errore."""
    assert window.show_folder(tmp_path / "non-esiste") is False


def test_files_box_uses_the_real_names(app, window, settings, tmp_path):
    from camera_oscura.catalog.catalog import CatalogFrame
    frames = [CatalogFrame(f"IMG_{n}", "s", tmp_path / f"IMG_{n}.CR3", True, 0, "", "", False) for n in range(5)]
    settings.setValue("export/file_name", "{roll}_{n}")
    dialog = ExportDialog(window, settings, "Lecce", frames, "IMG_0", [], thumbnail_of=None)
    dialog.scope.setCurrentIndex(3)  # rullino intero
    text = dialog.files_box.text().splitlines()
    assert text[0] == "Lecce_01.dng" and text[1] == "Lecce_01.jpg" and "7 more files" in text[-1]
    assert "5 DNG + 5 JPEG" in dialog.order_summary.text()
    dialog.reject()


# --------------------------------------------------------------------------- preferenze e segni

@pytest.mark.parametrize("value", [None, "1", "0", "yes", "True", "", 3, "false ", "TRUE"])
def test_one_rule_for_yes_no_preferences(settings, value):
    """Una sola regola (ui/prefs.pref_bool) per tutte le preferenze sì/no: un valore che non è
    true/false dà la partenza, ovunque uguale."""
    from camera_oscura.ui.dialogs.settings import tips_on
    from camera_oscura.ui.prefs import pref_bool
    from camera_oscura.ui.widgets.side_panel import stored_open
    for key in ("k/open", ONE_OPEN_KEY, "general/show_tips", "export/compress_dng"):
        if value is not None:
            settings.setValue(key, value)
    assert pref_bool(settings, "k/open", True) is True and stored_open(settings, "k") is True
    assert stored_one_open(settings) is False and stored_compress(settings) is False and tips_on(settings) is True


def test_roll_edits_one_read(tmp_path):
    """Segni "modificato" da una sola lettura del rullino: Reset = nessun segno; impostazioni
    rovinate = nessun segno (e nessun errore)."""
    from camera_oscura.catalog.catalog import Catalog
    from camera_oscura.core.roll_batch import ImportSession, import_roll_data
    from camera_oscura.ui.library.page import roll_edits
    from dataclasses import replace
    folder = tmp_path / "s"
    folder.mkdir()
    for name in ("A.CR3", "B.CR3", "C.CR3"):
        (folder / name).write_bytes(b"x")
    with Catalog(tmp_path / "c.sqlite") as catalog:
        roll = catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"), folder, "r")
        start = catalog.default_settings(roll, "A")
        catalog.set_frame_settings(roll, "A", replace(start, adjustments={"exposure": 0.5}))
        catalog.set_frame_settings(roll, "B", start)  # modificato e poi riportato alla partenza
        catalog._db.execute("UPDATE frames SET settings = ? WHERE roll_id = ? AND name = 'C'", ("{rotto", roll))
        assert roll_edits(catalog, roll) == {"A": ["Basic"]}
        assert set(catalog.saved_settings(roll)) == {"A", "B", "C"}  # salvate tutte e tre, una query
