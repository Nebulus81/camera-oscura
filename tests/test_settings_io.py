"""Le impostazioni di un fotogramma in JSON versionato (core/settings_io.py)."""

import json

import pytest

from camera_oscura.core import settings_io as sio
from camera_oscura.core.adjustments import REGISTRY
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.geometry import GeometrySettings
from camera_oscura.core.render import Settings


def _settings(**changes) -> Settings:
    base = dict(profile=builtin_profiles()["kodak-gold-200"],
                adjustments={"exposure": 0.5, "temperature": 6500},
                geometry=GeometrySettings(rotation=3, flip=True, angle=-1.25, straighten=False),
                use_flat_field=False, use_roll_levels=True, frame_only=False)
    base.update(changes)
    return Settings(**base)


def _error(data) -> str:
    with pytest.raises(sio.SettingsError) as info:
        sio.settings_from_dict(data)
    return info.value.code


def test_round_trip_through_json():
    settings = _settings()
    data = json.loads(json.dumps(sio.settings_to_dict(settings)))
    back = sio.settings_from_dict(data)
    assert back.profile.id == "kodak-gold-200"
    assert back.rendering_profile.id == settings.rendering_profile.id
    assert back.geometry == settings.geometry
    assert (back.use_flat_field, back.use_roll_levels, back.frame_only) == (False, True, False)
    # Tutti i cursori del registro, con gli id del registro: anche quelli al default
    assert back.adjustments == REGISTRY.check(settings.adjustments)
    assert set(data["adjustments"]) == set(REGISTRY.defaults())


def test_written_format():
    data = sio.settings_to_dict(_settings())
    assert data["schema_version"] == 1  # senza ritaglio manuale resta la versione 1
    assert set(data) == {"schema_version", "film_profile", "rendering_profile", "adjustments",
                         "geometry", "use_flat_field", "use_roll_levels", "frame_only"}
    assert data["geometry"]["rotation"] == 3


def test_linear_rendering_profile_is_null():
    data = sio.settings_to_dict(_settings(rendering_profile=None))
    assert data["rendering_profile"] is None
    assert sio.settings_from_dict(data).rendering_profile is None


def test_minimal_file_takes_defaults():
    back = sio.settings_from_dict({"schema_version": 1, "film_profile": "generic-c41"})
    default = Settings(builtin_profiles()["generic-c41"])
    assert back.geometry == default.geometry
    assert back.rendering_profile.id == default.rendering_profile.id
    assert back.adjustments == REGISTRY.defaults()
    assert (back.use_flat_field, back.use_roll_levels, back.frame_only) == (True, True, True)


def test_schema_version_is_required():
    assert _error({"film_profile": "generic-c41"}) == sio.ERR_MISSING_FIELD


@pytest.mark.parametrize("version", [3, 99])
def test_newer_version_rejected(version):
    assert _error({"schema_version": version, "film_profile": "generic-c41"}) == sio.ERR_UNSUPPORTED_VERSION


@pytest.mark.parametrize("version", [0, "1", True, 1.0, None])
def test_bad_version_rejected(version):
    assert _error({"schema_version": version, "film_profile": "generic-c41"}) == sio.ERR_INVALID_VALUE


def test_not_a_dict():
    assert _error([1, 2]) == sio.ERR_INVALID_VALUE


def test_unknown_top_field_rejected():
    assert _error({"schema_version": 1, "film_profile": "generic-c41", "texture": 3}) == sio.ERR_UNKNOWN_FIELD


def test_unknown_geometry_field_rejected():
    data = {"schema_version": 1, "film_profile": "generic-c41", "geometry": {"zoom": 2}}
    assert _error(data) == sio.ERR_UNKNOWN_FIELD


def test_slider_no_longer_in_registry():
    data = {"schema_version": 1, "film_profile": "generic-c41", "adjustments": {"clarity": 10}}
    with pytest.raises(sio.SettingsError) as info:
        sio.settings_from_dict(data)
    assert info.value.code == sio.ERR_UNKNOWN_PARAMETER
    assert "clarity" in info.value.detail


@pytest.mark.parametrize("value", [500, "0.5", True, float("nan")])
def test_bad_slider_value(value):
    data = {"schema_version": 1, "film_profile": "generic-c41", "adjustments": {"exposure": value}}
    assert _error(data) == sio.ERR_INVALID_VALUE


def test_unknown_profiles():
    assert _error({"schema_version": 1, "film_profile": "portra-400"}) == sio.ERR_UNKNOWN_PROFILE
    data = {"schema_version": 1, "film_profile": "generic-c41", "rendering_profile": "vivido"}
    assert _error(data) == sio.ERR_UNKNOWN_PROFILE


@pytest.mark.parametrize("geometry", [{"rotation": 4}, {"rotation": True}, {"angle": 50},
                                      {"crop": 1}, {"inset": "0.01"}, {"angle": float("inf")}])
def test_bad_geometry(geometry):
    data = {"schema_version": 1, "film_profile": "generic-c41", "geometry": geometry}
    assert _error(data) == sio.ERR_INVALID_VALUE


@pytest.mark.parametrize("flag", ["use_flat_field", "use_roll_levels", "frame_only"])
def test_flags_must_be_booleans(flag):
    assert _error({"schema_version": 1, "film_profile": "generic-c41", flag: 1}) == sio.ERR_INVALID_VALUE


def test_conversion_key_ignores_development_sliders():
    a = _settings(adjustments={"exposure": 0.0})
    b = _settings(adjustments={"exposure": 1.0, "contrast": 20})
    balance = REGISTRY.modules(stage="conversion")[0].parameters[0].id  # bilanciamento canali
    c = _settings(adjustments={balance: 30})
    assert sio.conversion_dict(a) == sio.conversion_dict(b)
    assert sio.conversion_dict(a) != sio.conversion_dict(c)  # bilanciamento canali = conversione
    assert sio.conversion_dict(a) != sio.conversion_dict(_settings(frame_only=True))
    assert sio.conversion_dict(a) != sio.conversion_dict(_settings(rendering_profile=None))
