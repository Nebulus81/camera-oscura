"""Testi pubblici: link "Check for updates" in Informazioni (indirizzo fisso, solo https dentro il
repository), messaggio se il browser non si apre, testi che non promettono una versione precisa,
e controllo dei termini vietati nei README, nelle note di rilascio, nel CHANGELOG e nei testi
dell'interfaccia. Ogni test ha l'errore voluto che deve vedere. Piattaforma offscreen."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QToolButton

from camera_oscura.ui.language import TRANSLATIONS
from test_ui_develop import app, errors, window  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
RELEASES = "https://github.com/Nebulus81/camera-oscura/releases"


# --------------------------------------------------------------------------- 1. link agli aggiornamenti
def test_releases_url_fixed_https_inside_repository():
    """Indirizzo fisso nel codice. Errori voluti: non https, fuori dal repository, con altro dopo."""
    from camera_oscura.version import RELEASES_URL, releases_url
    assert releases_url() == RELEASES_URL == RELEASES
    for wrong in ("http://github.com/Nebulus81/camera-oscura/releases",
                  "https://github.com/someone/camera-oscura/releases",
                  "https://github.com/Nebulus81/camera-oscura-copy/releases",
                  "https://example.com/Nebulus81/camera-oscura/releases",
                  "https://github.com/Nebulus81/camera-oscura/releases/../../x",
                  "https://github.com/Nebulus81/camera-oscura/releases\nhttps://example.com",
                  "javascript:alert(1)", ""):
        assert releases_url(wrong) is None, wrong


def _messages() -> list[QMessageBox]:
    return [w for w in QApplication.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()]


def test_about_page_updates_button(app, window, errors, monkeypatch):
    """Impostazioni › Informazioni: terzo pulsante "Check for updates" che apre solo la pagina
    delle versioni; anche nella finestra Aiuto › Informazioni."""
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    dialog = SettingsDialog(window)
    button = dialog.link_buttons["Updates"]
    assert button.text() == "Check for updates" and button.isEnabled()
    assert "never connects to the internet by itself" in button.toolTip()
    QTest.mouseClick(button, Qt.LeftButton)
    assert opened == [RELEASES] and not _messages()
    dialog.deleteLater()
    assert f'href="{RELEASES}"' in window.about_text()
    # Errore voluto: indirizzo rifiutato dal controllo → pulsante spento, nessun link
    from camera_oscura.ui.dialogs import settings as settings_module
    monkeypatch.setattr(settings_module, "releases_url", lambda url=None: None)
    dialog = SettingsDialog(window)
    assert not dialog.link_buttons["Updates"].isEnabled()
    QTest.mouseClick(dialog.link_buttons["Updates"], Qt.LeftButton)
    assert opened == [RELEASES] and "/releases" not in window.about_text()
    dialog.deleteLater()


@pytest.mark.parametrize("key", ["Homepage", "Issues", "Updates"])
def test_browser_not_opened_shows_message(app, window, errors, monkeypatch, key):
    """Errore voluto: il browser non si apre → messaggio con l'indirizzo da copiare, nessun crash."""
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: False)
    dialog = SettingsDialog(window)
    QTest.mouseClick(dialog.link_buttons[key], Qt.LeftButton)
    shown = _messages()
    assert len(shown) == 1, shown
    url = {"Homepage": "https://github.com/Nebulus81/camera-oscura",
           "Issues": "https://github.com/Nebulus81/camera-oscura/issues", "Updates": RELEASES}[key]
    assert "The browser could not be opened" in shown[0].text() and url in shown[0].text()
    label = shown[0].findChild(QLabel, "qt_msgbox_label")
    assert label.textInteractionFlags() & Qt.TextSelectableByMouse  # l'indirizzo si può copiare
    shown[0].close()
    dialog.deleteLater()


def test_about_box_link_without_browser(app, window, errors, monkeypatch):
    """Aiuto › Informazioni: i link passano da open_link, quindi un link senza browser dà lo
    stesso messaggio dei pulsanti."""
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    box = window.about_box()
    label = box.findChild(QLabel, "qt_msgbox_label")
    assert not label.openExternalLinks()
    label.linkActivated.emit(RELEASES)
    assert opened == [RELEASES] and not _messages()
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: False)
    label.linkActivated.emit(RELEASES)
    shown = [m for m in _messages() if m is not box]
    assert len(shown) == 1 and RELEASES in shown[0].text()
    shown[0].close()
    box.deleteLater()


# --------------------------------------------------------------------------- 2. nessuna versione promessa
def test_rendering_profiles_promise_no_version(app, window, errors):
    """Standard e Vivido: "in una prossima versione", nessun numero di versione."""
    buttons = {b.text(): b for b in window.develop.findChildren(QToolButton) if b.text() in ("Standard", "Vivido")}
    assert set(buttons) == {"Standard", "Vivido"}
    for button in buttons.values():
        assert not button.isEnabled() and button.toolTip() == "Arrives in a later version"
    sources = [m.findtext("source") or "" for m in ET.parse(TRANSLATIONS / "camera_oscura_it.ts").iter("message")
               if not (m.find("translation") is not None and m.find("translation").get("type") in ("vanished", "obsolete"))]
    assert not [s for s in sources if re.search(r"version 0\.\d", s)]


# --------------------------------------------------------------------------- 3. termini vietati
# Scritti a pezzi: questo file è pubblico e non deve contenerli per intero
FORBIDDEN = (
    (r"\bv\d+\.\d+-\d+[a-z]?\b", "numero di passo dello sviluppo"),
    (r"(?i)\bpass" r"o\s+\d", "numero di passo dello sviluppo"),
    (r"(?i)cla" r"ude", "nome dell'assistente"),
    (r"(?i)hand" r"off", "documento privato"),
    (r"(?i)progettazione" r"-privata|piano-v\d", "documento privato"),
    (r"(?i)\b[a-z]:\\" r"users\\", "percorso di un PC"),
    (r"(?i)decisione" r" di\b", "storia dello sviluppo"),
    # il motore Rust non si dice più veloce finché il guadagno non si misura nell'uso vero
    (r"(?i)\brust\b[^.:;\n]{0,80}\b(faster|quicker|più veloce|più rapido)\b", "Rust descritto come più veloce"),
    (r"(?i)\b(faster|quicker|più veloce|più rapido)\b[^.:;\n]{0,40}\brust\b", "Rust descritto come più veloce"),
)


def forbidden_terms(text: str) -> list[str]:
    """I termini vietati trovati in un testo pubblico (vuoto = pulito)."""
    return [f"{why}: {m.group(0)!r}" for pattern, why in FORBIDDEN for m in re.finditer(pattern, text)]


def _public_texts() -> dict[str, str]:
    """README, note di rilascio, CHANGELOG e ogni testo dell'interfaccia (inglese e italiano)."""
    files = [ROOT / "README.md", ROOT / "README.it.md", ROOT / "CHANGELOG.md",
             *sorted((ROOT / "docs").glob("release-notes-*.md"))]
    texts = {f.name: f.read_text(encoding="utf-8") for f in files}
    for m in ET.parse(TRANSLATIONS / "camera_oscura_it.ts").iter("message"):
        texts[f"ts: {(m.findtext('source') or '')[:40]}"] = (m.findtext("source") or "") + "\n" + (m.findtext("translation") or "")
    return texts


def test_public_texts_clean():
    found = {name: hits for name, text in _public_texts().items() if (hits := forbidden_terms(text))}
    assert not found, found
    assert {"README.md", "README.it.md", "CHANGELOG.md", "release-notes-0.2.0-beta.1.md", "release-notes-0.2.0-beta.2.md",
            "release-notes-0.2.0-beta.3.md"} <= set(_public_texts())


@pytest.mark.parametrize("dirty", [
    "Added in v0.2" "-4 together with the filters.",
    "Vedi il pass" "o 33 per i dettagli.",
    "Written with Cla" "ude Code.",
    "See CLA" "UDE.md for the rules.",
    "As in the HAND" "OFF of last week.",
    "Fonts are in C:" "\\" "Users" "\\someone\\Documents.",
    "Spenta per decisione" " di chi sviluppa.",
    "Rust is the faster engine being built in this version.",
    "Rust è il motore più veloce in costruzione.",
    "A faster calculation engine in Rust.",
])
def test_forbidden_terms_found(dirty):
    """Errori voluti: ogni termine vietato fa fallire il controllo; il testo pulito passa."""
    assert forbidden_terms(dirty), dirty
    assert not forbidden_terms("Camera Oscura 0.2.0-beta.1: safer automatic crop, Windows 10 and 11, 1366 × 768 at 125%.")
    assert not forbidden_terms("Rust is the new engine being built. The Export window opens faster.")
