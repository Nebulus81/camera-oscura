"""Lingua dell'interfaccia (inglese di base, italiano dai file di traduzione di Qt).
Anche con errori voluti: file di traduzione mancante o rovinato, valore della lingua non valido,
Windows in un'altra lingua, plurali e segnaposto, cambio di lingua con riavvio."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QLocale, QSettings
from PySide6.QtWidgets import QApplication

from camera_oscura.ui.app import create_app
from camera_oscura.ui.language import (
    ENGLISH, ITALIAN, LANGUAGE_KEY, LANGUAGE_NAMES, TRANSLATIONS, chosen_language, install_translation,
    restart_command, system_language,
)

ROOT = Path(__file__).resolve().parent.parent
TS = TRANSLATIONS / "camera_oscura_it.ts"
QM = TRANSLATIONS / "camera_oscura_it.qm"
sys.path.insert(0, str(ROOT / "scripts"))


@pytest.fixture(scope="module")
def app():
    return create_app([])


@pytest.fixture
def italian(app):
    """L'interfaccia in italiano per un test, poi di nuovo in inglese (le altre prove sono in inglese)."""
    assert install_translation(app, ITALIAN)
    yield
    for translator in getattr(app, "translators", []):
        app.removeTranslator(translator)
    app.translators = []
    app.language = ENGLISH


def prefs(tmp_path) -> QSettings:
    return QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)


# ------------------------------------------------------------------ regola della lingua

@pytest.mark.parametrize("language, expected", [
    (QLocale.Italian, ITALIAN), (QLocale.English, ENGLISH), (QLocale.German, ENGLISH),
    (QLocale.French, ENGLISH), (QLocale.Japanese, ENGLISH),
])
def test_first_start_follows_windows(tmp_path, language, expected):
    """ERRORE VOLUTO (Windows in tedesco, francese, giapponese): l'app parte in inglese."""
    assert system_language(QLocale(language)) == expected
    assert chosen_language(prefs(tmp_path), QLocale(language)) == expected


def test_windows_menu_language_not_regional_format():
    """Conta la lingua dei menu di Windows, non il formato regionale: un locale con il formato
    italiano ma la lingua dell'interfaccia inglese resta in inglese (e viceversa)."""
    class Locale(QLocale):
        def __init__(self, ui, region):
            super().__init__(region)
            self.ui = ui

        def uiLanguages(self, *_):
            return self.ui

    assert system_language(Locale(["en-US", "en"], QLocale.Italian)) == ENGLISH
    assert system_language(Locale(["it-IT", "it"], QLocale.English)) == ITALIAN


@pytest.mark.parametrize("saved", ["xx", "", "IT", "italiano", 3, "true"])
def test_invalid_saved_language_falls_back_to_windows(tmp_path, saved):
    """ERRORE VOLUTO: valore della lingua non valido nel file delle Impostazioni = regola del
    primo avvio (lingua di Windows)."""
    p = prefs(tmp_path)
    p.setValue(LANGUAGE_KEY, saved)
    assert chosen_language(p, QLocale(QLocale.Italian)) == ITALIAN
    assert chosen_language(p, QLocale(QLocale.German)) == ENGLISH


def test_saved_choice_wins_over_windows(tmp_path):
    p = prefs(tmp_path)
    p.setValue(LANGUAGE_KEY, ENGLISH)
    assert chosen_language(p, QLocale(QLocale.Italian)) == ENGLISH
    p.setValue(LANGUAGE_KEY, ITALIAN)
    assert chosen_language(p, QLocale(QLocale.German)) == ITALIAN


# ------------------------------------------------------------------ file di traduzione

def test_missing_translation_file_starts_in_english(app, tmp_path):
    """ERRORE VOLUTO: cartella senza il file .qm: nessuna traduzione installata, si resta in
    inglese senza eccezioni."""
    assert not install_translation(app, ITALIAN, folder=tmp_path)
    assert QCoreApplication.translate("MainWindow", "&Edit") == "&Edit"


@pytest.mark.parametrize("content", [b"", b"non sono un file qm", bytes(range(256)) * 40])
def test_damaged_translation_file_starts_in_english(app, tmp_path, content):
    """ERRORE VOLUTO: .qm vuoto o rovinato: si resta in inglese."""
    (tmp_path / "camera_oscura_it.qm").write_bytes(content)
    assert not install_translation(app, ITALIAN, folder=tmp_path)
    assert QCoreApplication.translate("MainWindow", "&Edit") == "&Edit"


def test_english_installs_nothing(app):
    assert not install_translation(app, ENGLISH)
    assert QCoreApplication.translate("MainWindow", "Library") == "Library"


def test_italian_translation_loads(italian):
    assert QCoreApplication.translate("MainWindow", "&Edit") == "&Modifica"
    assert QCoreApplication.translate("core", "Highlights") == "Luci"
    assert QCoreApplication.translate("DevelopPage", "B | A") == "Pr | Do"
    # pulsanti standard di Qt (Annulla, Sì...) dalla traduzione di Qt stesso
    assert QCoreApplication.translate("QPlatformTheme", "Cancel") == "Annulla"


def test_every_message_is_translated_with_the_same_placeholders():
    """Ogni testo del file ha la sua traduzione italiana, con gli STESSI segnaposto ({0}, {name},
    {roll}, {n}...): uno perso o tradotto ("{nome}") darebbe un errore o una frase sbagliata."""
    messages = list(ET.parse(TS).getroot().iter("message"))
    assert len(messages) > 600
    for message in messages:
        source, translation = message.findtext("source"), message.find("translation")
        assert translation.get("type") is None and translation.text, source
        assert sorted(re.findall(r"\{[^}]*\}", source)) == sorted(re.findall(r"\{[^}]*\}", translation.text)), source


def test_translation_files_up_to_date(tmp_path):
    """core_texts.py rispecchia il registro e il .qm è quello che lrelease fa dal .ts: chi cambia
    un testo e non rilancia scripts/i18n_update.py lo scopre qui."""
    import i18n_update
    assert i18n_update.main(["--check"]) == 0
    out = tmp_path / "it.qm"
    subprocess.run([str(i18n_update.TOOLS / "pyside6-lrelease"), str(TS), "-qm", str(out)],
                   check=True, capture_output=True)
    assert out.read_bytes() == QM.read_bytes()


def test_core_texts_cover_the_registry():
    """Ogni etichetta e spiegazione dei cursori e delle spunte del motore è nel file di traduzione."""
    import i18n_update
    sources = {m.findtext("source") for m in ET.parse(TS).getroot().iter("message")}
    missing = [t for t in i18n_update.core_texts() if t not in sources]
    assert missing == []


# ------------------------------------------------------------------ plurali e segnaposto

@pytest.mark.parametrize("count, english, italian_text", [
    (0, "0 RAW files found", "0 file RAW trovati"),
    (1, "1 RAW file found", "1 file RAW trovato"),
    (2, "2 RAW files found", "2 file RAW trovati"),
])
def test_raw_files_found_plural(app, tmp_path, count, english, italian_text):
    from camera_oscura.ui.dialogs.import_roll import ImportDialog
    folder = tmp_path / "scansioni"
    folder.mkdir()
    for i in range(count):
        (folder / f"IMG_{i}.CR3").write_bytes(b"x")
    dialog = ImportDialog(None, folder, film_profile="kodak-gold-200")
    assert dialog.found_label.text() == english
    dialog.deleteLater()
    assert install_translation(app, ITALIAN)
    try:
        dialog = ImportDialog(None, folder, film_profile="kodak-gold-200")
        assert dialog.found_label.text() == italian_text
        assert dialog.import_button.text() == {0: "Importa 0 scansioni", 1: "Importa 1 scansione",
                                               2: "Importa 2 scansioni"}[count]
        dialog.deleteLater()
    finally:
        for translator in app.translators:
            app.removeTranslator(translator)
        app.translators = []
    app.language = ENGLISH


@pytest.mark.parametrize("n, english, italian_text", [
    (1, "1 frame exported to C:/out", "1 fotogramma esportato in C:/out"),
    (2, "2 frames exported to C:/out", "2 fotogrammi esportati in C:/out"),
])
def test_export_summary_plural(app, n, english, italian_text):
    """Le frasi con un numero, nelle due lingue: mai "1 frames" / "1 fotogrammi"."""
    def text() -> str:
        tr = lambda s: QCoreApplication.translate("MainWindow", s)  # noqa: E731
        return (tr("1 frame exported to {1}") if n == 1 else tr("{0} frames exported to {1}")).format(n, "C:/out")
    assert text() == english
    assert install_translation(app, ITALIAN)
    try:
        assert text() == italian_text
    finally:
        for translator in app.translators:
            app.removeTranslator(translator)
        app.translators = []
    app.language = ENGLISH


# ------------------------------------------------------------------ Impostazioni e riavvio

def test_language_menu_and_restart(app, tmp_path, monkeypatch):
    """Cambio di lingua: salvato subito, avviso con "Restart now"; "Restart now" chiude la
    finestra (sessione salvata) e chiede il riavvio. La scelta resta per il prossimo avvio."""
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    from camera_oscura.ui.main_window import MainWindow

    settings = prefs(tmp_path)
    settings.setValue(LANGUAGE_KEY, ENGLISH)  # come la lingua in cui girano i test
    window = MainWindow(settings)
    window.show()
    seen = {}

    def fake_exec(dialog):
        combo = dialog.language
        seen["items"] = [combo.itemText(i) for i in range(combo.count())]
        seen["note_before"] = dialog.restart_note.isVisibleTo(dialog)
        combo.setCurrentIndex(combo.findData(ITALIAN))
        seen["note_after"] = dialog.restart_note.isVisibleTo(dialog)
        seen["chosen"] = combo.currentData()
        dialog.restart_note.restart.click()
        return dialog.result()

    monkeypatch.setattr(SettingsDialog, "exec", fake_exec)
    window.open_settings()
    assert seen["items"] == [LANGUAGE_NAMES[ITALIAN], LANGUAGE_NAMES[ENGLISH]] == ["Italiano", "English"]
    assert not seen["note_before"] and seen["note_after"]
    assert window.restart_requested and not window.isVisible()
    again = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)  # come al prossimo avvio
    assert again.value(LANGUAGE_KEY) == seen["chosen"]
    assert chosen_language(again, QLocale(QLocale.German)) == seen["chosen"]


def test_language_later_keeps_the_choice(app, tmp_path):
    """"Later": l'avviso si chiude, nessun riavvio, la scelta resta salvata."""
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    from camera_oscura.ui.main_window import MainWindow

    settings = prefs(tmp_path)
    window = MainWindow(settings)
    dialog = SettingsDialog(window)
    dialog.language.setCurrentIndex(dialog.language.findData(ITALIAN))
    dialog.language.setCurrentIndex(dialog.language.findData(ENGLISH))
    assert not dialog.restart_note.isVisibleTo(dialog)  # di nuovo la lingua in uso (inglese): nessun riavvio
    dialog.language.setCurrentIndex(dialog.language.findData(ITALIAN))
    assert dialog.restart_note.isVisibleTo(dialog)
    dialog.restart_note.ok.click()
    assert not dialog.restart_note.isVisibleTo(dialog) and not window.restart_requested
    assert settings.value(LANGUAGE_KEY) == ITALIAN


def test_language_names_never_translated(italian, tmp_path):
    """In italiano il menu mostra ancora "Italiano" e "English", e l'etichetta resta bilingue."""
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    from camera_oscura.ui.main_window import MainWindow

    window = MainWindow(prefs(tmp_path))
    dialog = SettingsDialog(window)
    assert [dialog.language.itemText(i) for i in range(dialog.language.count())] == ["Italiano", "English"]
    assert dialog.language.accessibleName() == "Language / Lingua"
    assert dialog.windowTitle() == "Impostazioni"


def test_restart_uses_the_same_command(monkeypatch):
    """Il riavvio rilancia lo stesso comando (pythonw.exe -m camera_oscura.ui)."""
    monkeypatch.setattr(sys, "orig_argv", ["pythonw.exe", "-m", "camera_oscura.ui"])
    program, arguments = restart_command()
    assert program == sys.executable and arguments == ["-m", "camera_oscura.ui"]


def test_italian_window_keeps_shortcuts_and_english_base(italian, tmp_path):
    """In italiano menu tradotti, scorciatoie uguali; nel codice le scritte restano inglesi."""
    from PySide6.QtGui import QKeySequence
    from camera_oscura.ui.main_window import MainWindow

    window = MainWindow(prefs(tmp_path))
    titles = [a.text() for a in window.menuBar().actions()]
    assert titles == ["&File", "&Modifica", "&Visualizza", "F&otogramma", "Fi&nestra", "&Aiuto"]
    assert window.actions["pick"].text() == "Scegli"
    assert window.actions["pick"].shortcut() == QKeySequence("P")
    assert window.actions["develop"].shortcut() == QKeySequence("D")
    assert window.actions["export"].shortcut() == QKeySequence("Ctrl+Shift+E")


def test_checker_finds_english_left_in_italian():
    """Lo script di controllo riconosce una scritta rimasta in inglese (anche con i segnaposto
    riempiti) e non segnala le scritte italiane uguali a parole inglesi ("Data")."""
    import i18n_check
    table = {"Frame {0}": "Fotogramma {0}", "Data": "Dati", "Date": "Data", "Export": "Esporta"}
    found = [("s", "w", "Frame 12"), ("s", "w", "Data"), ("s", "w", "Fotogramma 3"),
             ("s", "w", "Export"), ("s", "w", "Open the roll here")]
    english, suspect = i18n_check.check(found, table)
    assert [t for _, _, t in english] == ["Frame 12", "Export"]
    assert [t for _, _, t in suspect] == ["Open the roll here"]


def test_develop_panels_in_italian(italian, tmp_path):
    """Nomi e spiegazioni dei cursori e delle spunte arrivano dal motore (variabili, non testi
    nel codice dell'interfaccia): in italiano devono essere tradotti anche loro."""
    from PySide6.QtWidgets import QCheckBox, QLabel
    from camera_oscura.ui.develop.panels import DevelopPanel

    panel = DevelopPanel(prefs(tmp_path))
    labels = {w.text() for w in panel.findChildren(QLabel)}
    assert {"Temperatura", "Esposizione", "Luci", "Ombre", "Vividezza", "Quantità", "Ruvidezza",
            "Angolo manuale", "Margine", "PIÙ CIANO"} <= labels
    assert not {"Temperature", "Exposure", "Highlights", "Amount", "Inset"} & labels
    boxes = {w.text() for w in panel.findChildren(QCheckBox)}
    assert {"Campo piatto", "Livelli del rullino", "Ritaglio automatico", "Raddrizza"} <= boxes


def _engine_warning_codes() -> set[str]:
    """Tutti i codici d'avviso che il motore può mettere su un fotogramma o un rullino."""
    from camera_oscura.core import film_base, film_base_auto, flat_field, roll_analysis
    from camera_oscura.core.geometry import detection

    codes = {getattr(m, n) for m in (detection, film_base, film_base_auto, flat_field, roll_analysis)
             for n in dir(m) if n.startswith("WARN_")}
    codes |= {"roll_excluded:" + getattr(roll_analysis, n) for n in dir(roll_analysis) if n.startswith("EXCLUDED_")}
    return codes | {"no_session_base", "scan_missing", "scan_unreadable"}


def _texts(app, codes, italian: bool) -> dict[str, str]:
    from camera_oscura.ui.library.page import warning_text

    if not italian:
        return {c: warning_text(c) for c in codes}
    assert install_translation(app, ITALIAN)
    try:
        return {c: warning_text(c) for c in codes}
    finally:
        for translator in getattr(app, "translators", []):
            app.removeTranslator(translator)
        app.translators = []
        app.language = ENGLISH


@pytest.mark.parametrize("italian", [False, True], ids=["en", "it"])
def test_every_engine_warning_has_its_own_short_text(app, italian):
    """Ogni avviso del motore ha un suo testo breve, in parole semplici, nelle due lingue.
    Errore voluto di prima: "not_uniform" (pellicola vuota non uniforme) non aveva testo e si
    vedeva il codice grezzo."""
    from camera_oscura.ui.library.page import INTERNAL_CODE

    codes = _engine_warning_codes()
    assert "not_uniform" in codes and "frame_second_attempt" in codes and len(codes) >= 25
    texts = _texts(app, codes, italian)
    generic = _texts(app, ["codice_sconosciuto"], italian)["codice_sconosciuto"]
    for code, text in texts.items():
        assert text != generic and not INTERNAL_CODE.fullmatch(text), code
        assert len(text) <= 160, (code, len(text))
        for word in ("white point", "punto di bianco", "shared settings", "regolazioni comuni", "usually", "di solito"):
            assert word not in text.lower(), (code, word)
    # gli stessi nomi delle etichette dell'interfaccia (pannello Conversione, Geometria, Importa)
    labels = (("Roll levels", "Film base", "Manual angle", "Auto crop") if not italian else
              ("Livelli del rullino", "base della pellicola", "Angolo manuale", "Ritaglio automatico"))
    uses = {"roll_white_single_frame": 0, "roll_no_frames": 0, "roll_bad_axis": 0, "roll_excluded:scan_underexposed": 0,
            "auto_uncertain": 1, "not_uniform": 1, "too_small": 1, "frame_crop_rejected": 2, "frame_second_attempt": 3}
    for code, label in uses.items():
        assert labels[label].lower() in texts[code].lower(), (code, labels[label])
    if italian:
        english = _texts(app, codes, False)
        assert all(texts[c] != english[c] for c in codes)  # tutti tradotti


def test_frame_cut_and_uncertain_base_texts(app):
    """L'avviso "tagliato" riguarda il ritaglio (non un lato solo) e la base
    incerta non promette nulla sul risultato."""
    codes = ["frame_cut", "auto_uncertain"]
    english, italian_text = _texts(app, codes, False), _texts(app, codes, True)
    assert english["frame_cut"] == "The crop seems to remove more than usual: check it."
    assert italian_text["frame_cut"] == "Il ritaglio sembra togliere più del solito: controllalo."
    assert english["auto_uncertain"] == "The film base colour on this frame is estimated and may not be precise."
    assert italian_text["auto_uncertain"] == ("Il colore della base della pellicola su questo fotogramma è stimato "
                                              "e potrebbe non essere preciso.")


@pytest.mark.parametrize("italian", [False, True], ids=["en", "it"])
@pytest.mark.parametrize("code", ["codice_nuovo", "roll_excluded:motivo_nuovo", "measures_outdated", "scan_9"])
def test_unknown_code_never_shown(app, code, italian):
    """Un codice interno senza testo non si mostra mai: testo generico. Un messaggio libero
    (eccezione con il suo testo) resta com'è, perché è il dettaglio dell'errore."""
    from camera_oscura.ui.library.page import INTERNAL_CODE, warning_text

    text = _texts(app, [code], italian)[code]
    assert code not in text and not INTERNAL_CODE.fullmatch(text)
    assert text == ("Si è verificato un problema imprevisto." if italian else "An unexpected problem occurred.")
    assert warning_text("TypeError: boom") == "TypeError: boom"


def test_crop_safety_warnings(app):
    """I due avvisi del ritaglio scartato e del secondo tentativo, nelle due lingue."""
    codes = ["frame_crop_rejected", "frame_second_attempt"]
    english, italian_text = _texts(app, codes, False), _texts(app, codes, True)
    assert english["frame_second_attempt"] == "Auto crop uncertain: check that it is right."
    assert italian_text["frame_second_attempt"] == "Ritaglio automatico incerto: controlla che sia giusto."
    assert english["frame_crop_rejected"].startswith("Auto crop not applied:")
    assert "whole scan" in english["frame_crop_rejected"] and "Manual angle" in english["frame_crop_rejected"]
    assert italian_text["frame_crop_rejected"].startswith("Ritaglio automatico non applicato:")
    assert "scansione intera" in italian_text["frame_crop_rejected"]
    assert "Angolo manuale" in italian_text["frame_crop_rejected"]


def test_flip_hint_in_both_languages(app, tmp_path):
    """Lo specchiato non si rileva da solo: suggerimento FISSO (non un tooltip) sotto
    Rifletti nel pannello Geometria, in inglese e in italiano."""
    from camera_oscura.ui.develop.panels import DevelopPanel

    panel = DevelopPanel(prefs(tmp_path))
    assert panel.flip_hint.text() == "Edge text reads backwards? Use Flip."
    assert panel.flip_hint.parent() is panel.flip.parent()  # nello stesso pannello di Rifletti
    assert install_translation(app, ITALIAN)
    try:
        italian_panel = DevelopPanel(prefs(tmp_path))
        assert italian_panel.flip_hint.text() == "Le scritte del bordo si leggono al contrario? Usa Rifletti."
    finally:
        for translator in getattr(app, "translators", []):
            app.removeTranslator(translator)
        app.translators = []
        app.language = ENGLISH


def test_checker_finds_text_without_italian_translation():
    """Errore voluto: un testo nuovo ancora senza traduzione (vuota nel file) resta in inglese
    nell'app e va segnalato, anche se non contiene parole dell'elenco di quelle inglesi."""
    import i18n_check
    table = {"Check for updates": "", "Version {0}": "Versione {0}"}
    english, suspect = i18n_check.check([("s", "w", "Check for updates"), ("s", "w", "Versione 2")], table)
    assert [t for _, _, t in english] == ["Check for updates"] and not suspect


def test_about_page_in_italian(italian, tmp_path):
    """Impostazioni › Informazioni in italiano: nessuna scritta rimasta in inglese (compresi il
    pulsante degli aggiornamenti e i suggerimenti dei link)."""
    import i18n_check
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    from camera_oscura.ui.main_window import MainWindow
    window = MainWindow(prefs(tmp_path))
    dialog = SettingsDialog(window)
    found = [("about", where, text) for where, text in i18n_check.texts_of(dialog)]
    english, _ = i18n_check.check(found, i18n_check.translation_table())
    assert not english, english
    assert dialog.link_buttons["Updates"].text() == "Controlla gli aggiornamenti"
    dialog.deleteLater()
    window.close()
