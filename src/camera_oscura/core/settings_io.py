"""Le impostazioni di modifica di un fotogramma in JSON versionato.

È il contenuto di `render.Settings` scritto come dati semplici, per il catalogo (e per
chi vuole leggerlo a mano). Esempio:

    {
      "schema_version": 1,
      "film_profile": "kodak-gold-200",
      "rendering_profile": "neutro",          # null = nessun profilo (positivo lineare)
      "adjustments": {"exposure": 0.5, ...},  # tutti i cursori, con gli id del registro
      "geometry": {"crop": true, ..., "rotation": 3, "flip": false, "angle": 0.0, "inset": 0.01},
      "use_flat_field": true,
      "use_roll_levels": true,
      "frame_only": true
    }

Regole:
- `schema_version` è obbligatoria; una versione più recente di quella che conosciamo si
  rifiuta (nessuna migrazione in v0.1). Anche `film_profile` è obbligatorio; gli altri
  campi mancanti prendono il valore di partenza.
- Versione 2: `geometry.manual_crop`, il ritaglio manuale. Senza, si scrive ancora
  la versione 1: le modifiche restano leggibili anche dalle versioni precedenti dell'app.
- Un campo sconosciuto si rifiuta (`unknown_field`): un file scritto da un'app più
  recente o modificato a mano non deve perdere dati in silenzio.
- I cursori si scrivono tutti, anche al default (come nell'XMP del DNG): un cambio dei
  default in una versione futura non cambia l'aspetto delle modifiche già salvate. Un
  cursore che il registro non conosce più dà `unknown_parameter` con il suo id.
"""

from __future__ import annotations

import math
from dataclasses import fields, replace

from camera_oscura.core import adjustments
from camera_oscura.core.adjustments import AdjustmentError
from camera_oscura.core.adjustments.registry import STAGE_CONVERSION, STAGE_DEVELOPMENT
from camera_oscura.core.errors import CodedError
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.geometry import GeometrySettings
from camera_oscura.core.render import Settings
from camera_oscura.core.rendering_profiles import builtin_rendering_profiles, default_rendering_profile

SCHEMA_VERSION = 2

# Codici di errore (l'interfaccia li traduce)
ERR_MISSING_FIELD = "missing_field"
ERR_UNSUPPORTED_VERSION = "unsupported_version"
ERR_INVALID_VALUE = "invalid_value"
ERR_UNKNOWN_FIELD = "unknown_field"
ERR_UNKNOWN_PROFILE = "unknown_profile"
ERR_UNKNOWN_PARAMETER = "unknown_parameter"  # un cursore che il registro non conosce

_FLAGS = ("use_flat_field", "use_roll_levels", "frame_only")
_FIELDS = {"schema_version", "film_profile", "rendering_profile", "adjustments", "geometry", *_FLAGS}


class SettingsError(CodedError):
    """Impostazioni non valide. `code` è uno dei codici ERR_*, `detail` dice dove."""


def settings_to_dict(settings: Settings) -> dict:
    """Le impostazioni come dizionario pronto per json.dumps."""
    profile = settings.rendering_profile
    return {
        "schema_version": 1 if settings.geometry.manual_crop is None else SCHEMA_VERSION,
        "film_profile": settings.profile.id,
        "rendering_profile": None if profile is None else profile.id,
        "adjustments": adjustments.check(settings.adjustments),
        "geometry": settings.geometry.to_dict(),
        **{flag: getattr(settings, flag) for flag in _FLAGS},
    }


def settings_from_dict(data) -> Settings:
    """Controlla un dizionario letto dal JSON e restituisce le `Settings`."""
    if not isinstance(data, dict):
        raise SettingsError(ERR_INVALID_VALUE, "settings")
    if "schema_version" not in data:
        raise SettingsError(ERR_MISSING_FIELD, "schema_version")
    version = data["schema_version"]
    if type(version) is not int or version < 1:
        raise SettingsError(ERR_INVALID_VALUE, "schema_version")
    if version > SCHEMA_VERSION:
        raise SettingsError(ERR_UNSUPPORTED_VERSION, f"{version} > {SCHEMA_VERSION}")
    unknown = sorted(set(data) - _FIELDS)
    if unknown:
        raise SettingsError(ERR_UNKNOWN_FIELD, ", ".join(unknown))

    if "film_profile" not in data:
        raise SettingsError(ERR_MISSING_FIELD, "film_profile")
    films = builtin_profiles()
    if not isinstance(data["film_profile"], str) or data["film_profile"] not in films:
        raise SettingsError(ERR_UNKNOWN_PROFILE, f"film_profile {data['film_profile']!r}")

    rendering = default_rendering_profile()
    if "rendering_profile" in data and data["rendering_profile"] is None:
        rendering = None
    elif "rendering_profile" in data:
        known = builtin_rendering_profiles()
        if not isinstance(data["rendering_profile"], str) or data["rendering_profile"] not in known:
            raise SettingsError(ERR_UNKNOWN_PROFILE, f"rendering_profile {data['rendering_profile']!r}")
        rendering = known[data["rendering_profile"]]

    flags = {}
    for flag in _FLAGS:
        value = data.get(flag, True)
        if not isinstance(value, bool):
            raise SettingsError(ERR_INVALID_VALUE, flag)
        flags[flag] = value

    return Settings(films[data["film_profile"]], adjustments=_sliders(data.get("adjustments", {})),
                    geometry=_geometry(data.get("geometry", {})), rendering_profile=rendering, **flags)


def _sliders(values) -> dict[str, float]:
    if not isinstance(values, dict):
        raise SettingsError(ERR_INVALID_VALUE, "adjustments")
    try:
        return adjustments.check(values)
    except AdjustmentError as error:
        code = ERR_UNKNOWN_PARAMETER if error.code == ERR_UNKNOWN_PARAMETER else ERR_INVALID_VALUE
        raise SettingsError(code, f"adjustments: {error.detail}") from error


def _geometry(values) -> GeometrySettings:
    if not isinstance(values, dict):
        raise SettingsError(ERR_INVALID_VALUE, "geometry")
    types = {f.name: f.type for f in fields(GeometrySettings)}
    unknown = sorted(set(values) - set(types))
    if unknown:
        raise SettingsError(ERR_UNKNOWN_FIELD, "geometry: " + ", ".join(unknown))
    for key, value in values.items():
        if key == "manual_crop":  # lo controlla ManualCrop.from_dict
            continue
        kind = types[key]
        if kind == "bool":
            ok = isinstance(value, bool)
        elif kind == "int":
            ok = type(value) is int
        else:  # float: un numero finito (anche scritto senza decimali)
            ok = type(value) in (int, float) and math.isfinite(value)
        if not ok:
            raise SettingsError(ERR_INVALID_VALUE, f"geometry.{key}")
    try:
        return GeometrySettings.from_dict(values)
    except ValueError as error:  # rotazione, angolo, margine o ritaglio manuale non validi
        raise SettingsError(ERR_INVALID_VALUE, f"geometry: {error}") from error


def conversion_dict(settings: Settings) -> dict:
    """Solo le impostazioni che cambiano i pixel della conversione dell'anteprima
    (`render.convert`): tutto tranne i cursori di sviluppo, che si applicano dopo, a ogni
    movimento. Il profilo di resa resta: decide l'esposizione di base. Serve per la chiave
    delle anteprime in cache (catalog/previews.py)."""
    data = settings_to_dict(settings)
    development = _development_ids()
    data["adjustments"] = {k: v for k, v in data["adjustments"].items() if k not in development}
    return data


def before_settings(settings: Settings) -> Settings:
    """Il "prima" del confronto Prima/Dopo: la foto
    come è stata importata, cioè TUTTI i cursori del registro al valore di partenza (Base,
    temperatura e tinta, bilanciamento canali). Restano come nel "dopo" geometria (ritaglio,
    rotazione, Rifletti), campo piatto, livelli del rullino e profili, così le due metà si
    sovrappongono. Non dipende da nessun cursore: non cambia mai muovendoli."""
    return replace(settings, adjustments={})


def without_conversion_sliders(settings: Settings) -> Settings:
    """Le impostazioni senza i cursori della fase di conversione (bilanciamento canali). Lo
    Sviluppo converte (e tiene in memoria) con queste, poi applica quei cursori sopra: in
    `render.convert` sono l'ultimo passo sui pixel, quindi il risultato è lo stesso, e
    muovere il bilanciamento non costa una conversione dal RAW)."""
    ids = {p.id for m in adjustments.REGISTRY.modules(stage=STAGE_CONVERSION) for p in m.parameters}
    return _without(settings, ids)


def _without(settings: Settings, ids: set[str]) -> Settings:
    return replace(settings, adjustments={k: v for k, v in settings.adjustments.items() if k not in ids})


def _development_ids() -> set[str]:
    return {p.id for m in adjustments.REGISTRY.modules(stage=STAGE_DEVELOPMENT) for p in m.parameters}
