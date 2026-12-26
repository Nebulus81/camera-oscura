"""Interfaccia: menu a tendina compatti in tutta l'app (sotto o sopra il campo, al
massimo maxVisibleItems voci con la barra di scorrimento, voce scelta in vista). Errori
voluti. Piattaforma offscreen."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRect, QSettings
from PySide6.QtWidgets import QComboBox

from camera_oscura.ui.develop.roll_panel import RollPanel
from camera_oscura.ui.main_window import LIBRARY, MainWindow
from test_ui_develop import _fake_roll, _shown, app, errors, window  # noqa: F401

THEMES = ["camera_oscura", "tavolo_luminoso"]


def _popup_checks(app, box: QComboBox) -> dict:
    """Apre il menu come un clic e ne misura la lista; lo richiude."""
    box.showPopup()
    app.processEvents()
    view = box.view()
    popup = view.window()
    top_left = popup.mapToGlobal(QPoint(0, 0))
    field = box.mapToGlobal(QPoint(0, 0))
    row = view.sizeHintForRow(0)
    current = view.visualRect(view.currentIndex())
    result = {
        "rows_shown": view.viewport().height() / row,
        "screen_tall": popup.height() > box.screen().availableGeometry().height() * 0.6,
        "scrollbar": view.verticalScrollBar().isVisible(),
        "current_visible": view.viewport().rect().contains(current.center()),
        "current_row": current.center().y() / row,  # 0 = in cima alla lista aperta
        "below": abs(top_left.y() - (field.y() + box.height())) <= 4,
        "above": abs(top_left.y() + popup.height() - field.y()) <= 4,
    }
    box.hidePopup()
    app.processEvents()
    return result


@pytest.mark.parametrize("theme_id", THEMES)
def test_year_menu_is_compact_with_scrollbar(app, window, theme_id, errors):
    """L'anno del pannello Dati (130 voci) si apriva alto tutto lo schermo."""
    window.set_theme(theme_id)
    panel = window.develop.roll_panel
    panel.set_roll({"date": "1975-05-01"}, "kodak-gold-200")
    _shown(app, window)
    box = panel.year
    assert box.count() > 50
    checks = _popup_checks(app, box)
    assert not checks["screen_tall"], checks
    assert checks["rows_shown"] <= box.maxVisibleItems() + 0.5, checks
    assert checks["scrollbar"] and checks["current_visible"], checks  # 1975 è in fondo, eppure in vista
    assert 3 <= checks["current_row"] <= checks["rows_shown"] - 3, checks  # al centro, vicine sopra e sotto
    assert checks["below"] or checks["above"], checks


def test_every_menu_of_the_app_is_compact(app, window, tmp_path, errors):
    """Tutti i menu della finestra principale e delle finestre Impostazioni, Esporta, Importa."""
    from camera_oscura.ui.dialogs.export import ExportDialog
    from camera_oscura.ui.dialogs.import_roll import ImportDialog
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    owners = [window, SettingsDialog(window),
              ImportDialog(window, tmp_path / "finte", film_profile="kodak-gold-200"),
              ExportDialog(window, window.settings, "finte", window.catalog.frames(roll_id), "A", ["A"],
                           "Kodak Gold 200 · ISO 200", "Kodak Gold 200")]
    for owner in owners[1:]:
        owner.show()
        app.processEvents()
    boxes = [b for owner in owners for b in owner.findChildren(QComboBox)]
    opened = 0
    for box in boxes:
        if not box.isVisible() or box.count() == 0:
            continue
        opened += 1
        checks = _popup_checks(app, box)
        assert not checks["screen_tall"], (box.accessibleName() or box.objectName(), checks)
        assert checks["rows_shown"] <= box.maxVisibleItems() + 0.5, (box.objectName(), checks)
        assert checks["current_visible"], (box.objectName(), checks)
        if box.count() > box.maxVisibleItems():
            assert checks["scrollbar"], (box.objectName(), checks)
        assert checks["below"] or checks["above"], (box.objectName(), checks)
    assert opened >= 10  # data, ora, tempo, diaframma, Roll, Striscia, lingua, pellicola, Esporta…
    for owner in owners[1:]:
        owner.close()


def test_menu_near_the_bottom_opens_above(app, window, errors):
    """ERRORE VOLUTO: campo in fondo allo schermo, senza spazio sotto: la lista si apre sopra."""
    window.set_theme("camera_oscura")
    panel = RollPanel()
    panel.setStyleSheet("")  # foglio di stile dell'app (messo dalla finestra)
    screen = window.screen().availableGeometry()
    panel.set_roll({"date": "2000-05-01"}, "kodak-gold-200")
    panel.show()
    panel.move(screen.left() + 20, screen.bottom() - panel.height() + 10)
    app.processEvents()
    box = panel.year
    if box.mapToGlobal(QPoint(0, box.height())).y() + 100 < screen.bottom():
        panel.move(panel.x(), panel.y() + (screen.bottom() - box.mapToGlobal(QPoint(0, box.height())).y()) - 5)
        app.processEvents()
    checks = _popup_checks(app, box)
    assert checks["above"] and not checks["screen_tall"], checks
    panel.close()


def test_without_the_style_rule_the_year_menu_fills_the_screen(app, window, errors):
    """Controllo del test: senza la regola `combobox-popup: 0` la lista è alta
    quanto lo schermo. Se Qt un giorno cambia, questo test lo dice."""
    panel = window.develop.roll_panel
    panel.set_roll({"date": "1975-05-01"}, "kodak-gold-200")
    _shown(app, window)
    app.setStyleSheet(app.styleSheet().replace("combobox-popup: 0;", ""))
    app.processEvents()
    assert _popup_checks(app, panel.year)["screen_tall"]


# --------------------------------------------------------------------------- filtri della Libreria
def _filters_whole(window) -> bool:
    """Filtri interi: nessuno esce dalla sua cornice, la cornice non tocca il menu "Roll" né la
    Dimensione, tutto dentro la barra. (I filtri hanno larghezza fissa: quando manca posto Qt li
    sovrappone ai vicini invece di stringerli, la larghezza da sola non basta.)"""
    lib = window.library
    bar = lib.libbar
    buttons = lib.filters.buttons()
    seg = buttons[0].parentWidget()
    if any(not seg.rect().contains(b.geometry()) for b in buttons):
        return False
    parts = [w for w in (seg, window.roll_picker, lib.size_slider) if w.isVisible() and bar.isAncestorOf(w)]
    rects = [QRect(w.mapTo(bar, QPoint(0, 0)), w.size()) for w in parts]
    inside = all(bar.rect().contains(r) for r in rects)
    apart = all(not a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])
    return inside and apart


def _settle(app, n=30):
    for _ in range(n):
        app.processEvents()


@pytest.fixture
def language(app, request):
    """L'interfaccia nella lingua del parametro per un test, poi di nuovo in inglese."""
    from camera_oscura.ui.language import ENGLISH, install_translation
    if request.param == "it":
        assert install_translation(app, "it")
    yield request.param
    for translator in getattr(app, "translators", []):
        app.removeTranslator(translator)
    app.translators, app.language = [], ENGLISH


@pytest.mark.parametrize("language", ["en", "it"], indirect=True)
def test_filters_never_cut_at_the_narrowest_window(app, tmp_path, language, errors):
    """La finestra non scende sotto la misura che serve ai filtri (senza
    conteggi) con i pannelli aperti. ERRORE VOLUTO: ridimensionare a 800 e 1024 px."""
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    assert (w.library.filters.button(0).text().startswith("Tutti")) == (language == "it")
    roll_id = _fake_roll(w, tmp_path)
    w.library.select_roll(roll_id)
    _shown(app, w)
    for width in (800, 1024, 1150):
        w.resize(width, 800)
        _settle(app)
        assert w.width() >= 1024
        assert _filters_whole(w), (width, w.width(), w.library.libbar.width())
    w.close()


@pytest.mark.parametrize("language", ["en", "it"], indirect=True)
def test_size_label_always_whole(app, tmp_path, language, errors):
    """La scritta "Size" / "Miniature" accanto al cursore resta sempre intera: con poco posto si
    accorcia il cursore (mai sotto il minimo), con posto torna alla misura normale. ERRORE VOLUTO:
    finestra ridimensionata sotto il minimo."""
    from camera_oscura.ui.library.page import SIZE_SLIDER_WIDTHS
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    lib = w.library
    assert lib.size_label.text() == ("Miniature" if language == "it" else "Size")
    w.library.select_roll(_fake_roll(w, tmp_path))
    _shown(app, w)
    for width in (800, w.minimumWidth()):
        w.resize(width, 800)
        _settle(app)
        assert lib.size_label.isVisible() and lib.size_label.width() >= lib.size_label.sizeHint().width()
        assert lib.size_slider.width() >= SIZE_SLIDER_WIDTHS[0]
        assert _filters_whole(w)
    w.resize(1900, 900)
    _settle(app)
    assert lib.size_slider.width() == SIZE_SLIDER_WIDTHS[1]
    w.close()


def test_wide_saved_panels_give_way_to_the_filters(app, tmp_path, errors):
    """ERRORE VOLUTO: pannelli salvati al massimo (380 e 440) e finestra al minimo: i pannelli si
    stringono, i filtri restano interi."""
    from camera_oscura.ui.library.page import ARCHIVE_KEY, DETAIL_KEY
    prefs = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    prefs.setValue(ARCHIVE_KEY + "/width", 380)
    prefs.setValue(DETAIL_KEY + "/width", 440)
    w = MainWindow(prefs)
    _fake_roll(w, tmp_path)
    _shown(app, w)
    w.resize(800, 800)
    _settle(app)
    assert _filters_whole(w)
    w.close()


def test_panels_start_narrow_but_saved_widths_stay(app, tmp_path, errors):
    """Pannelli di partenza al minimo del loro contenuto; la larghezza salvata da un utente resta."""
    from camera_oscura.ui.library.page import ARCHIVE_KEY
    fresh = MainWindow(QSettings(str(tmp_path / "a.ini"), QSettings.IniFormat))
    _shown(app, fresh)
    fresh.resize(1800, 900)
    _settle(app)
    for panel in (fresh.library.left_panel, fresh.library.right_panel):
        assert panel.width() == panel.minimumWidth(), (panel.key, panel.width(), panel.minimumWidth())
    fresh.close()
    prefs = QSettings(str(tmp_path / "b.ini"), QSettings.IniFormat)
    prefs.setValue(ARCHIVE_KEY + "/width", 300)
    saved = MainWindow(prefs)
    _shown(app, saved)
    saved.resize(1800, 900)
    _settle(app)
    assert saved.library.left_panel.width() == 300
    saved.close()


def test_window_minimum_same_on_both_pages_lower_with_panels_closed(app, window, tmp_path, errors):
    """Il minimo non cambia passando allo Sviluppo (il menu "Roll" si sposta lì) e scende con i
    pannelli della Libreria chiusi (resta quello dello Sviluppo, almeno 1024); riaprire un pannello
    a finestra stretta allarga la finestra."""
    roll_id = _fake_roll(window, tmp_path)
    _shown(app, window)
    library_min = window.minimumWidth()
    assert library_min > 1024
    window.open_in_develop(roll_id, "A")
    _settle(app)
    assert window.minimumWidth() == library_min
    window.show_module(LIBRARY)
    lib = window.library
    lib.left_panel.set_open(False)
    lib.right_panel.set_open(False)
    _settle(app)
    closed_min = window.minimumWidth()
    assert 1024 <= closed_min < library_min
    window.resize(800, 800)
    _settle(app)
    lib.right_panel.set_open(True)
    _settle(app)
    assert window.width() >= window.minimumWidth() > 1024
    assert _filters_whole(window)


def test_window_minimum_when_starting_in_develop(app, tmp_path, errors):
    """Avvio nello Sviluppo (il menu "Roll" non è mai stato nella Libreria): il minimo conta già il
    menu, passare alla Libreria non allarga la finestra (può solo restringersi di poco: prima
    della prima comparsa il centro della Libreria chiede circa 20 px in più)."""
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    roll_id = _fake_roll(w, tmp_path)
    w.open_in_develop(roll_id, "A")
    _shown(app, w)
    _settle(app)
    before, bar_before = w.minimumWidth(), w.library.libbar.minimumWidth()
    w.show_module(LIBRARY)
    _settle(app)
    assert w.minimumWidth() <= before
    assert w.library.libbar.minimumWidth() == bar_before  # il menu "Roll" era già nel conto
    assert _filters_whole(w)
    w.close()


# --------------------------------------------------------------------------- Crediti e licenze
def _about(window):
    from camera_oscura.ui.dialogs.settings import PAGE_ABOUT, SettingsDialog
    dialog = SettingsDialog(window)
    dialog.open_page(PAGE_ABOUT)
    return dialog


def _texts(widget) -> list[str]:
    from PySide6.QtWidgets import QLabel
    return [label.text() for label in widget.findChildren(QLabel)]


def test_about_has_credits_and_the_licenses(app, window, errors):
    dialog = _about(window)
    assert "Marco Duranti" in _texts(dialog.credits_box)  # per ora solo l'autore
    texts = _texts(dialog)
    assert "GPL-3.0-or-later" in texts and "CC BY-NC-ND 4.0" in texts
    assert "Open source (project licence, chosen at the release)" not in texts  # la scritta provvisoria
    for button in dialog.legal_buttons.values():
        assert button.isEnabled()
    dialog.legal_buttons["LICENSE"].click()
    assert "GNU GENERAL PUBLIC LICENSE" in dialog.text_dialog.findChild(
        __import__("PySide6.QtWidgets", fromlist=["QTextBrowser"]).QTextBrowser).toPlainText()
    dialog.text_dialog.close()
    dialog.legal_buttons["THIRD_PARTY_NOTICES.md"].click()
    shown = dialog.text_dialog.findChild(__import__("PySide6.QtWidgets", fromlist=["QTextBrowser"]).QTextBrowser)
    assert "LibRaw" in shown.toPlainText() and "|" not in shown.toPlainText()  # tabella impaginata, non grezza
    dialog.text_dialog.close()
    dialog.close()


def test_about_without_the_legal_files(app, window, monkeypatch, errors):
    """ERRORE VOLUTO: LICENSE e THIRD_PARTY_NOTICES.md mancano accanto al programma: i pulsanti
    si spengono e lo dicono, la finestra si apre lo stesso."""
    from camera_oscura.ui.dialogs import settings
    monkeypatch.setattr(settings, "legal_path", lambda name: None)
    dialog = _about(window)
    for name, button in dialog.legal_buttons.items():
        assert not button.isEnabled() and name in button.toolTip()
    dialog.close()


@pytest.mark.parametrize("language", ["it"], indirect=True)
def test_about_in_italian(app, tmp_path, language, errors):
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    dialog = _about(w)
    texts = _texts(dialog)
    assert "Crediti" in texts and "Idea, design e sviluppo" in texts
    assert {b.text() for b in dialog.legal_buttons.values()} == {"Licenza", "Avvisi di terze parti"}
    dialog.close()
    w.close()


def test_legal_path_finds_the_files_next_to_the_executable(tmp_path, monkeypatch):
    """Dentro l'eseguibile (PyInstaller) i testi stanno in sys._MEIPASS e vincono su tutto."""
    import sys
    from camera_oscura.ui.dialogs.settings import legal_path
    (tmp_path / "LICENSE").write_text("x", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert legal_path("LICENSE") == tmp_path / "LICENSE"
    assert legal_path("THIRD_PARTY_NOTICES.md").parent != tmp_path  # non lì: quello del repository
    assert legal_path("nessuno.txt") is None


# --------------------------------------------------------------------------- avvio senza file facoltativi
def test_start_without_optional_files(app, tmp_path, monkeypatch, errors):
    """ERRORE VOLUTO: mancano icona, cornice incorporata, traduzioni di Qt e testi legali (per
    esempio un eseguibile fatto male): l'app parte lo stesso, in inglese se manca la traduzione."""
    from camera_oscura.ui import app as app_module, language
    from camera_oscura.ui.dialogs import settings
    monkeypatch.setattr(app_module, "APP_ICON", tmp_path / "manca.png")
    monkeypatch.setattr(settings, "legal_path", lambda name: None)
    import camera_oscura.core.export.film_frame as film_frame
    from camera_oscura.ui.dialogs import export

    def missing():
        raise film_frame.FilmFrameError(film_frame.ERR_BUILTIN_MISSING, "resources/film_frames/standard.png")

    for module in (film_frame, export):  # cornice incorporata assente
        monkeypatch.setattr(module, "builtin_film_frame", missing)
    app_module.create_app([])
    assert not language.install_translation(app, "it", folder=tmp_path)  # nessun .qm: si resta in inglese
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    roll_id = _fake_roll(w, tmp_path)
    _shown(app, w)
    dialog = _about(w)
    dialog.close()
    exporting = export.ExportDialog(w, w.settings, "finte", w.catalog.frames(roll_id), "A", ["A"],
                                    "Kodak Gold 200 · ISO 200", "Kodak Gold 200")
    assert not film_frame.builtin_available()
    exporting.close()
    w.close()


# --------------------------------------------------------------------------- crash Libreria → Sviluppo
def _wrappers_held_by(layout) -> int:
    """Involucri Python di elementi di layout che PySide tiene legati a `layout`."""
    import gc
    import shiboken6
    return sum(type(item).__name__ == "QWidgetItem" and any(r is layout for r in gc.get_referrers(item))
               for item in shiboken6.getAllValidWrappers())


def test_tab_switches_leave_no_stale_layout_items(app, window, tmp_path, errors):
    """ERRORE VOLUTO (crash nativo in `pyside6.abi3.dll`,
    `SignalManager::retrieveMetaObject`): a ogni cambio di scheda il menu "Roll" passa nell'altra
    pagina e Qt cancella il suo elemento di layout. Se la Libreria lo aveva chiesto a Python
    (`roll_slot.itemAt(0)`), PySide restava legato a un oggetto cancellato; un oggetto nuovo nato
    allo stesso indirizzo mandava l'app in crash. Con il menu nello Sviluppo, il posto del menu
    nella Libreria è vuoto e non deve tenere nessun involucro."""
    from PySide6.QtTest import QTest
    _fake_roll(window, tmp_path)
    _shown(app, window)
    slot = window.library.roll_slot
    for _ in range(3):
        window.show_module(LIBRARY)
        QTest.qWait(30)  # il timer dei filtri (`_fit_filters`) parte a disposizione finita
        assert slot.count() == 1
        window.show_module(1)
        QTest.qWait(30)
        assert slot.count() == 0
        assert _wrappers_held_by(slot) == 0


def test_native_crash_leaves_a_trace_in_error_log(tmp_path):
    """ERRORE VOLUTO: un crash nativo (come uno di PySide) non passa da
    `sys.excepthook` e da solo non lascerebbe nulla in `error.log`. L'avvio vero dell'app
    (`python -m camera_oscura.ui`) accende il faulthandler su quel file: qui `main` simula il crash."""
    import os
    import subprocess
    import sys
    code = ("import faulthandler, runpy, camera_oscura.ui.app as a\n"
            "a.main = lambda: faulthandler._sigsegv()\n"
            "runpy.run_module('camera_oscura.ui', run_name='__main__')\n")
    # il controllo della copia unica spento: con l'app aperta sul PC il processo usciva prima del crash
    env = dict(os.environ, APPDATA=str(tmp_path), QT_QPA_PLATFORM="offscreen", CAMERA_OSCURA_INSTANCE="off")
    done = subprocess.run([sys.executable, "-X", "faulthandler=0", "-c", code], env=env,
                          capture_output=True, timeout=120)
    assert done.returncode != 0  # il processo è caduto davvero
    log = (tmp_path / "CameraOscura" / "error.log").read_text(encoding="utf-8", errors="replace")
    assert "fatal" in log.lower() and "Current thread" in log, log
    assert "camera_oscura" in log  # la pila Python porta al punto del crash
