"""I due temi dell'app: colori come DATI, aspetto Qt generato da quei dati.

File: resources/themes/<id>.json (schema versionato), uno per tema. Colori ("token") in due
gruppi, controllati da due test diversi:
- i 21 di partenza (docs/design/theme-reference/mockup.css, classi .dark e .light);
- i 7 dell'interfaccia "Provino" (docs/design/theme-reference/provino.css) solo per il
  contrasto: `edge` (bordi dei controlli ≥ 3:1), `ok_text`, `hover_bg` / `hover_ink` (pulsante
  con il mouse sopra), `paper` (carta del provino), `neutral`, `film_accent` (fotogramma
  corrente sulla pellicola nera).
Il token accent-soft non c'è: è l'arancione trasparente, si ricava dall'arancione.

Dai token nascono:
- la tavolozza Qt (QPalette), per i controlli che non hanno uno stile nostro;
- il foglio di stile (QSS, simile al CSS) di menu, barra superiore, pulsanti, focus...;
- le icone SVG ricolorate con il colore del tema.

I caratteri (Fraunces, IBM Plex Sans e Mono, licenza OFL) stanno in resources/fonts/.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path
from string import Template

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

from camera_oscura.core.errors import CodedError
from camera_oscura.ui.crash import log_path, note

SCHEMA_VERSION = 1
THEME_IDS = ("camera_oscura", "tavolo_luminoso")
DEFAULT_THEME = "camera_oscura"

# I token che ogni tema deve avere (nomi delle variabili CSS con "_" al posto di "-")
TOKENS = (
    "menubar", "top", "panel", "canvas", "raised", "hover", "line", "line2",
    "text", "text2", "text3", "accent", "accent_ink", "pick", "wax_white", "wax_red",
    "warn", "ok", "film", "hole", "tipbg",
    # interfaccia "Provino"
    "edge", "ok_text", "hover_bg", "hover_ink", "paper", "neutral", "film_accent",
)
# Se un carattere incluso non si carica: famiglia di sistema al suo posto (sempre leggibile)
FONT_FALLBACKS = {"Fraunces": ("Georgia", "Times New Roman", "serif"),
                  "IBMPlexSans": ("Segoe UI", "Arial", "sans-serif"),
                  "IBMPlexMono": ("Consolas", "Courier New", "monospace")}

# Famiglie dei caratteri come le registra Qt dai TTF inclusi
FONT_TITLE = "Fraunces 9pt"  # taglio ottico "9pt": il più leggibile alle dimensioni dell'interfaccia
FONT_TEXT = "IBM Plex Sans"
FONT_MONO = "IBM Plex Mono"

# Codici di errore (l'interfaccia li traduce)
ERR_INVALID_JSON = "invalid_json"
ERR_UNKNOWN_THEME = "unknown_theme"
ERR_UNSUPPORTED_VERSION = "unsupported_version"
ERR_MISSING_FIELD = "missing_field"
ERR_INVALID_VALUE = "invalid_value"

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class ThemeError(CodedError):
    """Tema non valido. `code` è uno dei codici ERR_*."""


@dataclass(frozen=True)
class Theme:
    id: str
    name: str  # nome italiano anche nell'interfaccia inglese (scelta del progetto)
    dark: bool
    colors: dict[str, str]  # token -> "#rrggbb"


def theme_from_dict(data: dict) -> Theme:
    """Controlla un tema (già letto dal JSON)."""
    if not isinstance(data, dict):
        raise ThemeError(ERR_INVALID_VALUE, "theme")
    for key in ("schema_version", "id", "name", "dark", "colors"):
        if key not in data:
            raise ThemeError(ERR_MISSING_FIELD, key)
    version = data["schema_version"]
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ThemeError(ERR_INVALID_VALUE, "schema_version")
    if version > SCHEMA_VERSION:
        raise ThemeError(ERR_UNSUPPORTED_VERSION, f"{version} > {SCHEMA_VERSION}")
    if not isinstance(data["name"], str) or not data["name"].strip():
        raise ThemeError(ERR_INVALID_VALUE, "name")
    if not isinstance(data["dark"], bool):
        raise ThemeError(ERR_INVALID_VALUE, "dark")
    colors = data["colors"]
    if not isinstance(colors, dict):
        raise ThemeError(ERR_INVALID_VALUE, "colors")
    for token in TOKENS:
        if token not in colors:
            raise ThemeError(ERR_MISSING_FIELD, f"colors.{token}")
        if not isinstance(colors[token], str) or not _HEX.match(colors[token]):
            raise ThemeError(ERR_INVALID_VALUE, f"colors.{token} (#rrggbb)")
    unknown = sorted(set(colors) - set(TOKENS))
    if unknown:
        raise ThemeError(ERR_INVALID_VALUE, f"colors: token sconosciuti {unknown}")
    return Theme(data["id"], data["name"], data["dark"], {t: colors[t].lower() for t in TOKENS})


@lru_cache(maxsize=None)
def load_theme(theme_id: str) -> Theme:
    """Uno dei temi inclusi nell'app."""
    if theme_id not in THEME_IDS:
        raise ThemeError(ERR_UNKNOWN_THEME, theme_id)
    path = resources.files("camera_oscura") / "resources" / "themes" / f"{theme_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ThemeError(ERR_INVALID_JSON, str(error)) from error
    theme = theme_from_dict(data)
    if theme.id != theme_id:
        raise ThemeError(ERR_INVALID_VALUE, f"id {theme.id!r} nel file {theme_id}.json")
    return theme


def load_fonts() -> list[str]:
    """Registra i caratteri inclusi (una volta sola per processo). Un file mancante o rovinato
    non ferma l'app: la sua famiglia viene sostituita da una di sistema (FONT_FALLBACKS) e il
    nome del file torna nell'elenco dei problemi."""
    folder = resources.files("camera_oscura") / "resources" / "fonts"
    loaded, failed = set(), []
    try:
        entries = [e for e in folder.iterdir() if e.name.endswith(".ttf")]
    except OSError:
        entries = []
    for entry in entries:
        try:  # dai byte e non dal percorso: funziona anche dentro l'installer
            ok = QFontDatabase.addApplicationFontFromData(QByteArray(entry.read_bytes())) >= 0
        except OSError:
            ok = False
        if ok:
            loaded.add(entry.name)
        else:
            failed.append(entry.name)
    for prefix, family in (("Fraunces", FONT_TITLE), ("IBMPlexSans", FONT_TEXT), ("IBMPlexMono", FONT_MONO)):
        if not any(name.startswith(prefix) for name in loaded):
            QFont.insertSubstitutions(family, list(FONT_FALLBACKS[prefix]))
            failed.append(family)
    return failed


def palette(theme: Theme) -> QPalette:
    """La tavolozza Qt del tema (con lo stile Fusion la usano tutti i controlli)."""
    c = {k: QColor(v) for k, v in theme.colors.items()}
    p = QPalette()
    roles = {
        QPalette.Window: c["panel"], QPalette.WindowText: c["text"],
        QPalette.Base: c["raised"], QPalette.AlternateBase: c["hover"],
        QPalette.Text: c["text"], QPalette.Button: c["raised"], QPalette.ButtonText: c["text"],
        QPalette.BrightText: c["text"], QPalette.Highlight: c["accent"],
        QPalette.HighlightedText: c["accent_ink"], QPalette.ToolTipBase: c["tipbg"],
        QPalette.ToolTipText: c["text"], QPalette.PlaceholderText: c["text3"],
        QPalette.Link: c["accent"], QPalette.Mid: c["line2"], QPalette.Midlight: c["line"],
        QPalette.Dark: c["line2"], QPalette.Light: c["hover"], QPalette.Shadow: c["menubar"],
    }
    for role, color in roles.items():
        p.setColor(role, color)
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, c["text3"])
    return p


# Il foglio di stile: $token = colore del tema. Misure dell'interfaccia "Provino":
# bordi dei controlli di 2 px nel colore `edge`
# (≥ 3:1), pulsanti pieni arancioni con il mouse sopra (`hover_bg` / `hover_ink`), titoli in
# Fraunces, schede d'archivio per le sezioni dello Sviluppo.
_QSS = Template("""
/* Barra dei menu nei colori della testata (era l'unica striscia
   quasi nera fuori dal tema); voce aperta piena come la voce scelta del menu a tendina */
QMenuBar { background: $top; color: $text2; font-size: 12px; padding: 2px 8px; border: none; }
QMenuBar::item { background: transparent; padding: 4px 9px; border-radius: 4px; }
QMenuBar::item:selected { background: $hover; color: $text; }
QMenuBar::item:pressed { background: $hover_bg; color: $hover_ink; }
QMenu { background: $tipbg; color: $text; border: 2px solid $edge; padding: 4px; }
QMenu::item { padding: 5px 28px 5px 24px; border-radius: 4px; }
QMenu::item:selected { background: $hover_bg; color: $hover_ink; }
QMenu::item:disabled { color: $text3; background: transparent; }
QMenu::separator { height: 1px; background: $line2; margin: 4px 6px; }

QToolTip { background: $tipbg; color: $text; border: 2px solid $edge; padding: 5px 8px; }

/* ---- Testata: nome, linguette del raccoglitore (la riga di base la disegna TopBar) ---- */
#topbar { background: $top; }
#brand { font-family: "$font_title"; font-size: 21px; font-weight: 600; color: $text; }
#placeholder { color: $text2; font-size: 13px; }
#sectionTitle { font-family: "$font_mono"; font-size: 11px; font-weight: 500; color: $text2; }
#muted { color: $text2; font-size: 12px; }
QToolButton#tab { font-family: "$font_title"; font-size: 15px; font-weight: 600; color: $text2;
    background: $hover; border: 2px solid $edge; border-bottom: none;
    border-top-left-radius: 9px; border-top-right-radius: 9px; padding: 0 18px; }
QToolButton#tab:checked { background: $panel; color: $text; border-top: 4px solid $accent; }
QToolButton#tab:!checked:hover { background: $hover_bg; color: $hover_ink; border-color: $hover_bg; }
#rollLabel { color: $text2; font-size: 12px; }

/* ---- Pulsanti: bordo 2 px; con il mouse sopra pieni arancioni, testo a contrasto ---- */
QPushButton { background: $raised; color: $text; border: 2px solid $accent; border-radius: 7px;
              padding: 0 14px; min-height: 30px; font-weight: 500; }
QPushButton:hover { background: $hover_bg; color: $hover_ink; border-color: $hover_bg; }
QPushButton:pressed { background: $line2; color: $text; }
QPushButton:disabled { color: $text3; border: 2px solid $line2; background: $raised; }
QPushButton:default, QPushButton#accentButton { background: $accent; color: $accent_ink; border: 2px solid $accent;
                                                font-weight: 600; }
QPushButton:default:hover, QPushButton#accentButton:hover { background: $accent; color: $accent_ink; }
QPushButton:default:disabled, QPushButton#accentButton:disabled { background: $raised; color: $text3;
                                                                  border: 2px solid $line2; }
QPushButton#quietButton { border-color: $edge; }  /* Export… in alto: sobrio, si accende col mouse */
QPushButton#quietButton:hover { border-color: $hover_bg; }

QToolButton#iconButton, QToolButton#collapseButton { background: $raised; border: 2px solid $edge; border-radius: 7px;
                                                     padding: 0; }
QToolButton#collapseButton { border-radius: 6px; }
QToolButton#iconButton:hover, QToolButton#collapseButton:hover { background: $hover_bg; border-color: $hover_bg; }
QToolButton#iconButton:pressed, QToolButton#collapseButton:pressed { background: $line2; }
QToolButton#iconButton:checked { background: $accent; border-color: $accent; }  /* acceso: pieno come i filtri */
QToolButton#iconButton::menu-indicator { image: none; width: 0; }
QToolButton#iconButton:disabled { background: transparent; border-color: $line2; }
QToolButton#previewArrow { background: transparent; border: none; color: $text2; font-size: 26px; }
QToolButton#previewArrow:hover { color: $accent; }
QToolButton#previewArrow:disabled { color: $text3; }

/* Confronti compatti N | P e B | A: l'acceso pieno arancione (le scritte intere le mette la pagina
   con il mouse sopra o il focus) */
QToolButton#compareButton { font-family: "$font_mono"; font-size: 12px; font-weight: 600; color: $text;
    background: $raised; border: 2px solid $edge; border-radius: 7px; padding: 3px 9px; }
QToolButton#compareButton:checked { background: $accent; color: $accent_ink; border-color: $accent; }
QToolButton#compareButton:!checked:hover { background: $hover_bg; color: $hover_ink; border-color: $hover_bg; }

QToolButton#themeCard { background: $raised; color: $text; border: 2px solid $edge;
                        border-radius: 8px; padding: 10px; font-size: 12px; }
QToolButton#themeCard:hover { background: $hover; }
QToolButton#themeCard:checked { border: 2px solid $accent; background: $accent_soft; }

QListWidget#settingsNav { background: $panel; border: none; outline: none; }
QListWidget#settingsNav::item { padding: 7px 10px; border-radius: 6px; color: $text; border: 2px solid transparent;
                                margin-bottom: 3px; }
QListWidget#settingsNav::item:selected { background: $accent_soft; border: 2px solid $accent; color: $text; }
QListWidget#settingsNav::item:hover:!selected { background: $hover; }
#settingsSide { background: $panel; border-right: 2px solid $edge; }
#settingsKey { font-size: 12px; color: $text2; }
#aboutTitle { font-family: "$font_title"; font-size: 30px; font-weight: 600; color: $text; padding-top: 14px; }
#dottedRow { border-bottom: 1px dotted $line2; }

/* ---- Pannelli laterali: intestazione con il tasto per chiudere, striscia sottile da chiusi ---- */
#sidePanel { background: $panel; }
#panelHead { border-bottom: 1px solid $line; }
#panelName { font-family: "$font_mono"; font-size: 11px; font-weight: 500; color: $text2; letter-spacing: 2px; }
#panelRail { background: $panel; }
QSplitter#sideSplitter::handle { background: $panel; }

/* Libreria */
#libraryCenter { background: $canvas; }
#libbar { background: $panel; border-bottom: 1px solid $line; }
#segmented { background: $raised; border: 2px solid $edge; border-radius: 8px; }
/* La voce scelta segue gli angoli del contenitore, concentrica: 8 px fuori, meno 2 di bordo e 2 di
   margine = 4 px */
QToolButton#segment { color: $text; background: transparent; border: 2px solid transparent; border-radius: 4px;
                      padding: 3px 9px; font-size: 12px; }
QToolButton#segment:hover { background: $hover; }
QToolButton#segment:checked { background: $accent; color: $accent_ink; font-weight: 600; }
QToolButton#segment:disabled { color: $text3; }
QListWidget#rollList { background: transparent; border: none; outline: none; }
QListWidget#rollList::item { padding: 7px 8px; border-radius: 6px; color: $text; margin-bottom: 2px; }
QListWidget#rollList::item:selected { background: $hover; border-left: 3px solid $accent; }
/* Il provino su carta fotografica appoggiata sul tavolo (.table / .paper) */
#sheetTable { background: $canvas; }
#paper { background: $paper; border: 1px solid $line2; }
#paperHead { font-family: "$font_mono"; font-size: 11px; font-weight: 500; color: $text2; letter-spacing: 1px; }
QListWidget#contactSheet { background: $paper; border: none; outline: none; padding: 4px 0; }
#kvValue, #kvOk, #kvWarn { font-size: 12px; font-weight: 500; color: $text; }
#kvMono { font-family: "$font_mono"; font-size: 11px; color: $text; }
#kvOk { color: $ok_text; }
#kvWarn { color: $warn; }
#frameTitle { font-family: "$font_title"; font-size: 24px; font-weight: 600; color: $text; }
#frameImage { background: #000000; border: 2px solid $edge; }
/* Pulsanti con il tasto rapido disegnato a destra (KeyButton): spazio per il riquadrino */
QPushButton#actionRow { border-radius: 6px; min-height: 30px; padding: 0 30px 0 6px; }
QPushButton#accentButton { padding: 0 34px; }
QPushButton#actionRow[compact="true"], QPushButton#accentButton[compact="true"] { padding: 0 6px; }  /* schermo stretto */
#kbd { font-family: "$font_mono"; font-size: 10px; font-weight: 500; color: $text2;
       border: 1px solid $edge; border-radius: 3px; padding: 0 4px; }
#warnNote, #seenNote { color: $warn; font-size: 12px; border: 2px solid $warn; border-radius: 6px; padding: 8px; }
#seenNote { color: $text2; border-color: $edge; }  /* avvisi già presi visione */
#warnPopup { color: $text; font-size: 12px; background: $tipbg; border: 2px solid $warn; border-radius: 8px;
             padding: 10px 12px; }  /* riquadro degli avvisi dello Sviluppo, sopra l'anteprima */
QToolButton#seenBadge { background: transparent; border: 2px solid $edge; border-radius: 10px; padding: 0; }
#selectedNote { color: $accent; font-size: 12px; font-weight: 500; }
QToolButton#seenBadge:hover, QToolButton#seenBadge:checked { background: $hover; color: $text; }
QToolButton#seenBadge[kbd="true"] { border: 2px solid $accent; }
QSplitter#librarySplitter::handle { background: $line; }
QSplitter#librarySplitter::handle:hover { background: $accent; }
QCheckBox { color: $text; font-size: 12px; }
QCheckBox:disabled, QLineEdit#sliderValue:disabled { color: $text3; }
/* Spunta che qui non agisce (es. Auto crop con il ritaglio a mano): casella vuota e grigia */
QCheckBox[inactive="true"]::indicator { image: none; border: 1px solid $text3; border-radius: 2px;
                                        background: transparent; width: 12px; height: 12px; }
QProgressBar#jobProgress { background: $raised; border: none; border-radius: 3px; }
QProgressBar#jobProgress::chunk { background: $accent; border-radius: 3px; }
#plate QProgressBar#jobProgress { background: $line2; }  /* sul fondo del riquadro (raised) */
/* I cursori li disegna ui/develop/panels._Slider (traccia sfumata, riempimento, pallino): qui
   solo le misure, uguali al disegno, che Qt usa per il clic e il trascinamento */
QSlider::groove:horizontal { height: 6px; background: $line2; border-radius: 3px; }
QSlider::sub-page:horizontal { background: $line2; border-radius: 3px; }
QSlider::handle:horizontal { background: $wax_white; width: 12px; height: 12px; margin: -5px 0;
                             border-radius: 8px; border: 2px solid #1b1209; }
#trackEnd { font-family: "$font_mono"; font-size: 9px; font-weight: 500; color: $text2; letter-spacing: 1px; }

/* ---- Sviluppo: barra del fotogramma, anteprima su fondo neutro, piastra dei
   comandi al centro, striscia di pellicola. Lo sfondo dell'anteprima lo disegna
   ui/develop/preview.py (5 grigi neutri, uguali nei due temi). ---- */
#developCenter { background: $panel; }
#devbar { background: $panel; border-bottom: 1px solid $line; }
#plate { background: $raised; border: 1px solid $edge; border-radius: 9px; }
QToolButton#viewTab { background: $raised; border: 1px solid $edge; border-bottom: none; padding: 0;
                      border-top-left-radius: 7px; border-top-right-radius: 7px; }
QToolButton#viewTab:hover { background: $hover_bg; border-color: $hover_bg; }
#devTitle { font-family: "$font_mono"; font-size: 12px; color: $text; }
#chipOk, #chipWarn, #chipMuted { font-size: 12px; font-weight: 600; border: 2px solid $edge; border-radius: 11px;
                                 padding: 1px 9px; }
QToolButton#chipOk, QToolButton#chipWarn, QToolButton#chipMuted { background: $raised; }
QToolButton#chipOk:hover, QToolButton#chipWarn:hover { background: $hover; }
QToolButton#chipOk[kbd="true"], QToolButton#chipWarn[kbd="true"], QToolButton#chipMuted[kbd="true"] { border: 2px solid $text; }
#chipOk { color: $ok_text; border-color: $ok_text; }
#chipWarn { color: $warn; border-color: $warn; }
#chipMuted { color: $text2; }
/* Barra della striscia: la pellicola resta scura (la disegna la cella), la barra attorno
   prende il grigio delle linguette non scelte, così la striscia stacca nei due temi */
QListWidget#filmstrip { background: $hover; border: none; border-top: 2px solid $edge; outline: none; }
QScrollArea#sideScroll { background: $panel; border: none; }
QScrollArea#sideScroll > QWidget > QWidget { background: $panel; }
/* Titoletti in Fraunces con il filo, come le schede d'archivio */
#cardTitle { font-family: "$font_title"; font-size: 15px; font-weight: 600; color: $text; }
#titleRule { background: $line2; max-height: 1px; min-height: 1px; }
#panelRule { background: $line2; max-height: 2px; min-height: 2px; }
#histFrame { background: $raised; border: 2px solid $edge; border-radius: 6px; }
/* Interruttori L R G B dell'istogramma (.chan): acceso = testo pieno e fascia colorata */
QToolButton#chanButton { font-family: "$font_mono"; font-size: 10px; font-weight: 600; color: $text2;
                         background: transparent; border: 2px solid $edge; border-radius: 4px; padding: 0; }
QToolButton#chanButton:checked { color: $text; border-color: $text2; }
QToolButton#chanButton[channel="L"]:checked { border-bottom: 3px solid #cfc8b8; }
QToolButton#chanButton[channel="R"]:checked { border-bottom: 3px solid #d0583f; }
QToolButton#chanButton[channel="G"]:checked { border-bottom: 3px solid #6f9a4f; }
QToolButton#chanButton[channel="B"]:checked { border-bottom: 3px solid #4f7cb0; }
QToolButton#chanButton[kbd="true"] { border-color: $accent; }
#histTitle { font-family: "$font_title"; font-size: 13px; font-weight: 600; color: $text; }
#histScale { font-family: "$font_mono"; font-size: 10px; color: $text2; }
/* Sezioni dei pannelli di destra come schede d'archivio: aperta = bordo arancione */
#sectionCard { background: $raised; border: 2px solid $edge; border-top-left-radius: 4px;
               border-top-right-radius: 10px; border-bottom-left-radius: 4px; border-bottom-right-radius: 4px; }
#sectionCard[open="true"] { border-color: $accent; }
#sectionHead { background: transparent; min-height: 34px; }
#sectionCard[open="true"] #sectionHead { border-bottom: 1px solid $line2; }
#sectionBody { background: transparent; }
QPushButton#sectionHeader { font-family: "$font_title"; color: $text; background: transparent;
                            border: 2px solid transparent; border-radius: 5px; min-height: 26px;
                            font-weight: 600; font-size: 14px; padding: 0 4px; text-align: left; }
QPushButton#sectionHeader:hover { color: $accent; background: transparent; border-color: transparent; }
QPushButton#sectionHeader:checked { background: transparent; }
QPushButton#sectionHeader[kbd="true"] { border: 2px solid $accent; }
QToolButton#linkButton[kbd="true"], QToolButton#toolButton[kbd="true"] { border: 2px solid $text; }
QToolButton#linkButton, QToolButton#toolButton { color: $text; background: $raised; border: 2px solid $accent;
                                                 border-radius: 6px; font-size: 12px; padding: 3px 9px; }
QToolButton#linkButton:hover, QToolButton#toolButton:hover { background: $hover_bg; color: $hover_ink;
                                                             border-color: $hover_bg; }
QToolButton#linkButton:disabled, QToolButton#toolButton:disabled { color: $text3; border: 2px solid $line2; }
QToolButton#toolButton:checked, QPushButton#cropButton:checked { background: $accent; color: $accent_ink; font-weight: 600; }
/* Valore del cursore, scrivibile: sembra un'etichetta, il bordo compare al passaggio */
QLineEdit#sliderValue { font-family: "$font_mono"; font-size: 12px; color: $text; background: transparent;
                        border: 2px solid transparent; border-radius: 4px; padding: 0 3px; min-height: 0; }
QLineEdit#sliderValue:hover { border: 2px solid $edge; }
QLineEdit#sliderValue:focus { background: $raised; border: 2px solid $accent; }
/* Campi della busta del rullino: una riga da compilare, come su un modulo stampato */
QLineEdit#lineField { background: transparent; border: none; border-bottom: 2px solid $edge; border-radius: 0;
                      padding: 2px 2px; min-height: 24px; }
QLineEdit#lineField:focus { border-bottom: 2px solid $accent; }
QLineEdit#lineField:disabled { color: $text3; }
/* Dati del fotogramma: menu compatti; un valore del rullino in grigio corsivo con
   l'etichetta "ROLL" (.inh e .from) */
QComboBox#dateField { padding: 2px 6px; }
QComboBox#dateField[inherited="true"], QLineEdit#lineField[inherited="true"] { color: $text2; font-style: italic; }
#rollTag { font-family: "$font_mono"; font-size: 9px; font-weight: 600; color: $text2;
           border: 1px solid $edge; border-radius: 3px; padding: 0 4px; }
#ownMark { color: $text; font-size: 15px; padding: 0 2px; }
#fieldLabel { color: $text2; font-size: 12px; }
#fieldError { color: $warn; font-size: 12px; }
#settingsBanner { border-bottom: 1px solid $line; }
QListWidget#profileList { background: transparent; border: none; outline: none; }
QListWidget#profileList::item { padding: 7px 10px; border-radius: 6px; color: $text; border: 2px solid transparent;
                                margin-bottom: 3px; }
QListWidget#profileList::item:selected { background: $accent_soft; border: 2px solid $accent; color: $text; }
QListWidget#profileList[kbd="true"] { border: 1px solid $accent; }
QCheckBox[kbd="true"] { border: 1px solid $accent; border-radius: 3px; }

/* Finestra Importa: intestazione, piede, riquadri dei file, suggerimenti */
#dialogHeader { background: $top; border-bottom: 2px solid $edge; }
#dialogFooter { background: $top; border-top: 2px solid $edge; }
#dialogTitle { font-family: "$font_title"; font-size: 19px; font-weight: 600; color: $text; }
/* Esporta come "ordine di stampa": passi numerati, colonna dell'anteprima a destra */
#orderHeader { background: $top; border-bottom: 2px dashed $edge; }
#orderTitle { font-family: "$font_title"; font-size: 22px; font-weight: 600; color: $text; }
#orderSide { background: $raised; border-left: 2px solid $edge; }
#stepNumber { font-family: "$font_title"; font-size: 13px; font-weight: 600; color: $text;
              border: 2px solid $accent; border-radius: 13px; }
/* Avvisi da prendere visione (ui/widgets/notes.py): bordo SOTTILE ambra e "!" pieno, mai il
   bordo arancione spesso dei campi: si capisce che è un avviso e non un campo */
#warnBox { background: $raised; border: 1px solid $warn; border-radius: 6px; }
#warnMark { background: $warn; color: $panel; border-radius: 10px; font-weight: 700; font-size: 13px; }
#warnText { color: $text; font-size: 12px; }
QPushButton#smallButton { min-height: 22px; padding: 0 10px; font-size: 12px; border-radius: 5px; }
/* Esporta: campo della cartella neutro e sottile, "Browse…" a pillola piena, file */
QPushButton#folderField { background: $raised; color: $text; border: 1px solid $edge; border-radius: 6px;
                          min-height: 32px; padding: 0; text-align: left; font-weight: 400; }
QPushButton#folderField:hover { background: $hover; color: $text; border-color: $text2; }
QPushButton#folderField[kbd="true"] { border: 2px solid $accent; }
QPushButton#pillButton { background: $accent; color: $accent_ink; border: 2px solid $accent; border-radius: 15px;
                         min-height: 26px; padding: 0 14px; font-weight: 600; }
QPushButton#pillButton:hover { background: $accent; color: $accent_ink; }
QPushButton#pillButton[kbd="true"] { border: 2px solid $accent_ink; }
#filesBox { font-family: "$font_mono"; font-size: 11px; color: $text; background: $panel;
            border: 1px solid $edge; border-radius: 6px; padding: 6px 9px; }
QScrollArea#dialogBody, QScrollArea#dialogBody > QWidget > QWidget { background: $panel; }
#mono { font-family: "$font_mono"; font-size: 11px; color: $text2; }
#hint { font-size: 12px; color: $text2; }
#nameCountFull { font-size: 12px; color: $warn; }
#fileBox, #sessionBox { background: $raised; border: 1px solid $edge; border-radius: 7px; }  /* contenitori neutri e sottili */
/* Scheda del formato scelta nella finestra Esporta: bordo arancione
   di 2 px e fondo arancione tenue (l'arancione al 14% / 12%) */
#formatCard { background: $raised; border: 2px solid $edge; border-radius: 7px; }
#creditsBox { background: $raised; border: 2px solid $edge; border-radius: 7px; }
#formatCard:hover { background: $hover; }
#formatCard[selected="true"] { background: $accent_soft; border: 2px solid $accent; }
#sessionTitle, #folderTitle { font-weight: 600; color: $text; }
QPushButton#folderButton { background: $raised; border: 2px solid $accent; border-radius: 7px;
                           padding: 0; min-height: 56px; text-align: left; }
QPushButton#folderButton[kbd="true"] { border: 2px solid $text; }  /* l'id vincerebbe su QPushButton[kbd="true"] */
#changeChip { color: $text; font-size: 11px; font-weight: 500; border: 2px solid $accent; border-radius: 5px;
              padding: 1px 8px; }  /* "Change" dentro il riquadro della cartella (che è il bottone) */
QPushButton#folderButton:hover { background: $hover; color: $text; border-color: $accent; }
#fileThumb { background: #000000; border-radius: 3px; }
/* Pallino ⓘ: disegno di 14 px,
   area cliccabile 20 x 20 grazie al margine di 3 px */
/* "i" a 8 px (a 10 px i tratti toccavano il bordo): margine visibile dentro */
QToolButton#infoButton { font-family: "$font_mono"; font-size: 8px; font-style: italic; font-weight: 600;
                         color: $text; background: $raised; border: 2px solid $edge; border-radius: 7px;
                         margin: 3px; padding: 0;
                         min-width: 10px; max-width: 10px; min-height: 10px; max-height: 10px; }
QToolButton#removeButton { color: $text2; background: transparent; border: 2px solid transparent;
                           border-radius: 5px; font-size: 16px; padding: 0 6px; }
QToolButton#removeButton:hover { background: $hover; color: $text; }
QToolButton#infoButton:hover { background: $accent; color: $accent_ink; border-color: $accent; }
QLineEdit, QComboBox { background: $raised; color: $text; border: 2px solid $edge; border-radius: 6px;
                       padding: 3px 8px; min-height: 22px; }
QComboBox:disabled, QLineEdit:disabled { color: $text3; border-color: $line2; }
/* Menu a tendina compatti: con lo stile Fusion la lista si apriva alta quanto lo
   schermo; così si apre sotto il campo (sopra se manca spazio), maxVisibleItems voci (10 di
   Qt) con la barra di scorrimento e la voce scelta già in vista */
QComboBox { combobox-popup: 0; }
QComboBox QAbstractItemView { background: $tipbg; color: $text; border: 2px solid $edge;
                              selection-background-color: $hover_bg; selection-color: $hover_ink; }

/* Focus da tastiera: bordo arancione di 2 px su ogni controllo (lo stile toglie quello di Qt).
   SOLO da tastiera: la proprietà kbd la accende
   ui/app.FocusRing quando il focus arriva con Tab / Maiusc+Tab, mai con il clic del mouse.
   Eccezione: i campi di testo (QLineEdit, pseudo-stato focus) mostrano sempre dove si scrive.
   Nell'elenco solo sulla voce scelta; sulle schede del tema tratteggiato, perché il bordo
   pieno arancione indica già la scheda scelta. */
QToolButton#iconButton[kbd="true"], QToolButton#collapseButton[kbd="true"],
QListWidget#settingsNav[kbd="true"]::item:selected, QToolButton#segment[kbd="true"], QToolButton#infoButton[kbd="true"],
QToolButton#removeButton[kbd="true"], QLineEdit:focus, QComboBox[kbd="true"] { border: 2px solid $accent; }
/* Bottoni con il bordo già arancione: il focus è un bordo del colore del testo; su quelli pieni
   arancioni del colore del loro testo (il testo chiaro del tema scuro sull'arancione è sotto 3:1) */
QPushButton[kbd="true"], QToolButton#tab[kbd="true"], QToolButton#compareButton[kbd="true"] { border: 2px solid $text; }
QToolButton#tab[kbd="true"]:checked { border-top: 4px solid $accent; }
QPushButton[kbd="true"]:default, QPushButton#accentButton[kbd="true"],
QToolButton#compareButton[kbd="true"]:checked, QToolButton#toolButton[kbd="true"]:checked,
QToolButton#segment[kbd="true"]:checked, QToolButton#iconButton[kbd="true"]:checked { border: 2px solid $accent_ink; }
QSlider[kbd="true"] { border: 1px solid $accent; border-radius: 4px; }
QListWidget#rollList[kbd="true"] { border: 1px solid $accent; }
QListWidget#contactSheet[kbd="true"] { border: 1px solid $edge; }
QToolButton#themeCard[kbd="true"] { border: 2px dashed $accent; }
""")



KEYBOARD_REASONS = (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)


def keyboard_focus(widget) -> bool:
    """Il widget ha il focus arrivato dalla tastiera (anello visibile; vedi ui/app.FocusRing)."""
    return widget.hasFocus() and widget.property("kbd") is True


def stylesheet(theme: Theme) -> str:
    qss = _QSS.substitute(theme.colors, font_title=FONT_TITLE, font_mono=FONT_MONO,
                          accent_soft=_soft(theme.colors["accent"], theme.colors["raised"]))
    return qss + _combo_arrow_rules(theme)


# ---- Freccia dei menu a tendina: dentro il riquadro arrotondato, stesso fondo, nessun
# bordo separato; disegno di resources/icons/chevron_down.svg nei colori del tema (normale text2,
# mouse sopra text, disattivata text3). Il foglio di stile di Qt vuole un FILE: PNG (1x e @2x per
# gli schermi ad alta densità, nessun plugin d'immagine in più) in %APPDATA%\CameraOscura\icons
# (accanto al registro: la pulizia dei file temporanei di Windows non li toglie a app aperta), con
# il colore e il disegno nel nome; scritti su un file provvisorio e poi rinominati, e un file già
# presente si riusa solo se si legge con la misura giusta (troncato o vuoto = si riscrive). Icona mancante o rovinata: freccia di riserva qui sotto + riga nel
# registro; se non si può nemmeno scrivere il PNG, la freccia di Fusion di prima (menu usabile).
ARROW_ICON = "chevron_down"
ARROW_SIZE = 12  # px logici
_FALLBACK_ARROW = ('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16" '
                   'fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" '
                   'stroke-linejoin="round"><path d="M3.5 6 8 10.5 12.5 6"/></svg>')
# colori scritti nell'SVG: solo currentColor (lo ricolora il tema) o nessun colore
_SVG_COLORS = re.compile(r"""(?:fill|stroke|stop-color|color)\s*[=:]\s*["']?\s*([^"';\s>]+)""")
_SVG_COLOR_OK = {"none", "currentcolor", "transparent", "inherit"}


def icon_path(name: str):
    return resources.files("camera_oscura") / "resources" / "icons" / f"{name}.svg"


@lru_cache(maxsize=8)
def _icon_source(name: str) -> str:
    """Il testo SVG dell'icona, controllato; se manca o non va, la freccia di riserva."""
    try:
        svg = icon_path(name).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        note(f"Icon {name}.svg cannot be read ({error}): fallback arrow used.")
        return _FALLBACK_ARROW
    bad = [c for c in _SVG_COLORS.findall(svg) if c.lower() not in _SVG_COLOR_OK]
    if bad or not QSvgRenderer(QByteArray(svg.encode("utf-8"))).isValid():
        reason = f"colours not drawn by the theme: {', '.join(bad)}" if bad else "not a valid SVG"
        note(f"Icon {name}.svg is unusable ({reason}): fallback arrow used.")
        return _FALLBACK_ARROW
    return svg


def themed_icon_file(name: str, color: str, size: int) -> str | None:
    """Percorso (con "/") di un PNG dell'icona nel colore dato, per il foglio di stile; None se
    non si può scrivere. Un file già presente e leggibile alla misura giusta si riusa (nome =
    disegno + colore + misura); troncato, vuoto o rovinato si riscrive."""
    svg = _icon_source(name).replace("currentColor", color)
    key = hashlib.sha1(f"{svg}|{size}".encode("utf-8")).hexdigest()[:12]
    folder = log_path().parent / "icons"
    base = folder / f"{name}_{key}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        for scale, suffix in ((1, ""), (2, "@2x")):
            target = base.with_name(base.name + suffix + ".png")
            if QImage(str(target)).size() == QSize(size * scale, size * scale):
                continue  # c'è già ed è intero
            if target.exists():
                note(f"Icon file {target.name} is damaged: written again.")
            image = QImage(size * scale, size * scale, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            painter = QPainter(image)
            renderer.render(painter)
            painter.end()
            temporary = target.with_name(f"{target.stem}.{os.getpid()}.tmp")  # un nome per processo
            if not image.save(str(temporary), "PNG"):
                raise OSError(f"cannot write {temporary}")
            os.replace(temporary, target)  # mai un PNG a metà con il nome definitivo
    except OSError as error:
        note(f"Icon {name} cannot be prepared ({error}): standard arrow used.")
        return None
    return (str(base) + ".png").replace("\\", "/")


def _combo_arrow_rules(theme: Theme) -> str:
    c = theme.colors
    files = {state: themed_icon_file(ARROW_ICON, c[token], ARROW_SIZE)
             for state, token in (("normal", "text2"), ("hover", "text"), ("disabled", "text3"))}
    if None in files.values():
        return ""  # freccia di Fusion: il menu resta usabile
    # larghezza 16: stessa misura dei menu di prima (pannelli e finestra minima invariati)
    return f"""
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 16px;
                       border: none; background: transparent; }}
QComboBox::down-arrow {{ image: url("{files['normal']}"); width: {ARROW_SIZE}px; height: {ARROW_SIZE}px; }}
QComboBox::down-arrow:hover, QComboBox::down-arrow:on {{ image: url("{files['hover']}"); }}
QComboBox::down-arrow:disabled {{ image: url("{files['disabled']}"); }}
"""


def _soft(accent: str, base: str, amount: float = 0.14) -> str:
    """L'arancione tenue (arancione al 14% sopra il fondo), come colore pieno."""
    a, b = QColor(accent), QColor(base)
    mix = [round(x * amount + y * (1 - amount)) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])]
    return QColor(*mix).name()


def svg_icon(name: str, color: str, size: int | tuple[int, int] = 16) -> QIcon:
    """Un'icona di resources/icons/ ridisegnata nel colore dato (anche per schermi ad alta densità);
    `size` = lato, o (larghezza, altezza)."""
    width, height = size if isinstance(size, tuple) else (size, size)
    svg = icon_path(name).read_text(encoding="utf-8").replace("currentColor", color)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    icon = QIcon()
    for scale in (1, 2):
        pixmap = QPixmap(width * scale, height * scale)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        icon.addPixmap(pixmap)
    return icon


def theme_swatch(theme: Theme, width: int = 132, height: int = 64) -> QPixmap:
    """Miniatura del tema per la scelta nelle Impostazioni (barra, pannello, accento)."""
    c = theme.colors
    pixmap = QPixmap(width, height)
    pixmap.fill(QColor(c["panel"]))
    painter = QPainter(pixmap)
    painter.fillRect(0, 0, width, 12, QColor(c["top"]))
    painter.fillRect(0, 12, 30, height - 12, QColor(c["panel"]))
    painter.fillRect(31, 12, width - 31, height - 12, QColor(c["canvas"]))
    painter.fillRect(31, 12, 1, height - 12, QColor(c["line"]))
    painter.fillRect(6, 20, 18, 4, QColor(c["text2"]))
    painter.fillRect(6, 28, 14, 4, QColor(c["text3"]))
    painter.fillRect(width - 34, 3, 28, 6, QColor(c["accent"]))
    painter.setPen(QColor(c["line2"]))
    painter.drawRect(0, 0, width - 1, height - 1)
    painter.end()
    return pixmap
