"""I valori di partenza dell'export: un file di dati, non numeri nel codice.

File: resources/export_defaults.json (schema versionato). Contiene:
- jpeg.quality: la qualità JPEG (1-100) delle scelte Bassa / Media / Alta ("low", "medium",
  "high"); "Personalizzata" è un numero scelto dall'utente, non sta qui.
- jpeg.default_quality: la scelta di partenza.
- jpeg.sharpening: la nitidezza leggera NOSTRA dei soli JPEG (maschera di contrasto:
  raggio in pixel dell'immagine esportata, intensità; 0 = spenta). TIFF e DNG non hanno
  nitidezza nostra: la mettono Lightroom o Photoshop.
- dng.xmp: campi crs: fissi scritti in ogni DNG. Oggi la riduzione rumore a 0
  (crs:LuminanceSmoothing, crs:ColorNoiseReduction), così Lightroom non applica il 25 sul
  colore che mette di default ai RAW e la grana della pellicola resta com'è. La nitidezza
  (crs:Sharpness e simili) NON si può mettere qui: nel DNG resta quella predefinita di
  Lightroom, come per un RAW.

Nella v0.2 questi valori diventeranno un'opzione avanzata dell'esportazione.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from camera_oscura.core.errors import CodedError

SCHEMA_VERSION = 1
QUALITY_CHOICES = ("low", "medium", "high")

# Codici di errore (l'interfaccia li traduce)
ERR_INVALID_JSON = "invalid_json"
ERR_UNSUPPORTED_VERSION = "unsupported_version"
ERR_MISSING_FIELD = "missing_field"
ERR_INVALID_VALUE = "invalid_value"


class ExportDefaultsError(CodedError):
    """Valori di export non validi. `code` è uno dei codici ERR_*."""


@dataclass(frozen=True)
class Sharpening:
    """Maschera di contrasto: immagine + amount × (immagine − immagine sfocata)."""

    radius_px: float  # sigma della sfocatura, in pixel dell'immagine esportata
    amount: float  # 0 = nessuna nitidezza


@dataclass(frozen=True)
class ExportDefaults:
    jpeg_quality: dict[str, int]
    jpeg_default_quality: str
    jpeg_sharpening: Sharpening
    dng_xmp: dict[str, str]  # campo crs: -> testo, nell'ordine del file


def _field(data, key: str, prefix: str = ""):
    if not isinstance(data, dict) or key not in data:
        raise ExportDefaultsError(ERR_MISSING_FIELD, prefix + key)
    return data[key]


def _number(value, name: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ExportDefaultsError(ERR_INVALID_VALUE, name)
    return float(value)


def defaults_from_dict(data: dict) -> ExportDefaults:
    """Controlla i valori (già letti dal JSON)."""
    version = _field(data, "schema_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ExportDefaultsError(ERR_INVALID_VALUE, "schema_version")
    if version > SCHEMA_VERSION:
        raise ExportDefaultsError(ERR_UNSUPPORTED_VERSION, f"{version} > {SCHEMA_VERSION}")

    jpeg = _field(data, "jpeg")
    quality_data = _field(jpeg, "quality", "jpeg.")
    quality = {}
    for choice in QUALITY_CHOICES:
        value = _field(quality_data, choice, "jpeg.quality.")
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 100:
            raise ExportDefaultsError(ERR_INVALID_VALUE, f"jpeg.quality.{choice} (intero 1-100)")
        quality[choice] = value
    default_quality = _field(jpeg, "default_quality", "jpeg.")
    if default_quality not in QUALITY_CHOICES:
        raise ExportDefaultsError(ERR_INVALID_VALUE, "jpeg.default_quality")

    sharp = _field(jpeg, "sharpening", "jpeg.")
    radius = _number(_field(sharp, "radius_px", "jpeg.sharpening."), "jpeg.sharpening.radius_px")
    amount = _number(_field(sharp, "amount", "jpeg.sharpening."), "jpeg.sharpening.amount")
    if not 0 < radius <= 5 or not 0 <= amount <= 3:
        raise ExportDefaultsError(ERR_INVALID_VALUE, "jpeg.sharpening (raggio 0-5, intensità 0-3)")

    xmp_data = _field(_field(data, "dng"), "xmp", "dng.")
    if not isinstance(xmp_data, dict):
        raise ExportDefaultsError(ERR_INVALID_VALUE, "dng.xmp")
    dng_xmp = {}
    for name, value in xmp_data.items():
        if not name.startswith("crs:") or not name[4:].isalnum():
            raise ExportDefaultsError(ERR_INVALID_VALUE, f"dng.xmp ({name}: solo campi crs:)")
        if "Sharpen" in name or "Sharpness" in name:
            raise ExportDefaultsError(ERR_INVALID_VALUE, f"dng.xmp ({name}: nessuna nitidezza nostra nel DNG)")
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ExportDefaultsError(ERR_INVALID_VALUE, f"dng.xmp ({name}: intero >= 0)")
        dng_xmp[name] = str(value)  # interi senza segno, come li scrive Lightroom ("25")

    return ExportDefaults(quality, default_quality, Sharpening(radius, amount), dng_xmp)


@lru_cache(maxsize=1)
def builtin_export_defaults() -> ExportDefaults:
    """I valori inclusi nell'app."""
    path = resources.files("camera_oscura") / "resources" / "export_defaults.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ExportDefaultsError(ERR_INVALID_JSON, str(error)) from error
    return defaults_from_dict(data)
