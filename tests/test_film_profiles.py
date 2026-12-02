"""Test dei profili pellicola (core/film_profiles.py)."""

import copy
import json

import numpy as np
import pytest

from camera_oscura.core.film_profiles import (
    ERR_INVALID_JSON,
    ERR_INVALID_VALUE,
    ERR_MISSING_FIELD,
    ERR_UNSUPPORTED_VERSION,
    SCHEMA_VERSION,
    ProfileError,
    apply_film_color,
    builtin_profiles,
    load_profile,
    profile_from_dict,
)

VALID = {
    "schema_version": 1,
    "id": "test-film-400",
    "name": "Test Film 400",
    "manufacturer": "Test",
    "process": "C-41",
    "iso": 400,
    "calibrated": False,
    "notes": "",
    "inversion": {"film_gamma": 0.65},
    "color": {"matrix": [[1.1, -0.05, -0.05], [-0.05, 1.1, -0.05], [-0.05, -0.05, 1.1]]},
}


def _with(change) -> dict:
    """Copia del profilo valido con una modifica."""
    data = copy.deepcopy(VALID)
    change(data)
    return data


def _error_code(data) -> str:
    with pytest.raises(ProfileError) as info:
        profile_from_dict(data)
    return info.value.code


def test_builtin_profiles_are_valid():
    profiles = builtin_profiles()
    assert set(profiles) == {"generic-c41", "kodak-gold-200"}
    assert profiles["kodak-gold-200"].iso == 200
    assert profiles["kodak-gold-200"].manufacturer == "Kodak"
    # Nessun profilo incluso è ancora calibrato su scansioni vere
    assert not any(p.calibrated for p in profiles.values())


def test_valid_profile():
    profile = profile_from_dict(VALID)
    assert profile.id == "test-film-400"
    assert profile.film_gamma == 0.65
    assert profile.color_matrix.shape == (3, 3)


def test_missing_fields():
    assert _error_code(_with(lambda d: d.pop("name"))) == ERR_MISSING_FIELD
    assert _error_code(_with(lambda d: d["inversion"].pop("film_gamma"))) == ERR_MISSING_FIELD
    assert _error_code(_with(lambda d: d.pop("color"))) == ERR_MISSING_FIELD


def test_invalid_values():
    assert _error_code(_with(lambda d: d.update(id="Spazi E Maiuscole"))) == ERR_INVALID_VALUE
    assert _error_code(_with(lambda d: d.update(process="E-6"))) == ERR_INVALID_VALUE
    assert _error_code(_with(lambda d: d.update(iso=-100))) == ERR_INVALID_VALUE
    assert _error_code(_with(lambda d: d["inversion"].update(film_gamma=5))) == ERR_INVALID_VALUE
    # Matrice non 3x3
    assert _error_code(_with(lambda d: d["color"].update(matrix=[[1, 0], [0, 1]]))) == ERR_INVALID_VALUE
    # Righe che non sommano a 1: i grigi non resterebbero grigi
    bad = [[1.2, 0, 0], [0, 1, 0], [0, 0, 1]]
    assert _error_code(_with(lambda d: d["color"].update(matrix=bad))) == ERR_INVALID_VALUE


def test_newer_format_is_refused():
    assert _error_code(_with(lambda d: d.update(schema_version=SCHEMA_VERSION + 1))) == (
        ERR_UNSUPPORTED_VERSION
    )


def test_load_from_file(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(VALID), encoding="utf-8")
    assert load_profile(good).name == "Test Film 400"

    broken = tmp_path / "broken.json"
    broken.write_text("{ questo non è JSON", encoding="utf-8")
    with pytest.raises(ProfileError) as info:
        load_profile(broken)
    assert info.value.code == ERR_INVALID_JSON


def test_film_color_keeps_grey_neutral():
    profile = profile_from_dict(VALID)
    grey = np.full((4, 4, 3), 0.4, dtype=np.float32)
    np.testing.assert_allclose(apply_film_color(grey, profile), grey, atol=1e-6)
    # Un colore invece cambia (la matrice aumenta un po' la saturazione)
    red = np.array([[[0.6, 0.3, 0.3]]], dtype=np.float32)
    out = apply_film_color(red, profile)
    assert out[0, 0, 0] - out[0, 0, 1] > red[0, 0, 0] - red[0, 0, 1]


def test_identity_matrix_changes_nothing():
    generic = builtin_profiles()["generic-c41"]
    image = np.random.default_rng(0).uniform(0, 1, (8, 8, 3)).astype(np.float32)
    assert apply_film_color(image, generic) is image
