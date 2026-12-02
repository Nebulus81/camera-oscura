"""I valori di partenza dell'export (qualità e nitidezza del JPEG, riduzione rumore
del DNG) sono DATI in resources/export_defaults.json, controllati alla lettura."""

import copy
import json
from importlib import resources

import pytest

from camera_oscura.core.export import defaults as export_defaults
from camera_oscura.core.export.defaults import ExportDefaultsError, defaults_from_dict


def _builtin_data() -> dict:
    path = resources.files("camera_oscura") / "resources" / "export_defaults.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_builtin_defaults_are_the_chosen_values():
    d = export_defaults.builtin_export_defaults()
    # JPEG: nitidezza leggera nostra; qualità in ordine
    assert d.jpeg_sharpening.amount > 0
    assert 0 < d.jpeg_sharpening.radius_px <= 2
    assert 0 < d.jpeg_quality["low"] < d.jpeg_quality["medium"] < d.jpeg_quality["high"] <= 100
    assert d.jpeg_default_quality in d.jpeg_quality
    # DNG: riduzione rumore a 0 (anche il colore), nessuna nitidezza nostra
    assert d.dng_xmp == {"crs:LuminanceSmoothing": "0", "crs:ColorNoiseReduction": "0",
                         "crs:LensProfileEnable": "0"}  # profilo obiettivo spento
    assert not any("Sharpness" in name for name in d.dng_xmp)


def test_unknown_schema_version_is_refused():
    data = _builtin_data()
    data["schema_version"] = 99
    with pytest.raises(ExportDefaultsError) as error:
        defaults_from_dict(data)
    assert error.value.code == "unsupported_version"


@pytest.mark.parametrize("change", [
    lambda d: d["jpeg"]["quality"].update(high=101),
    lambda d: d["jpeg"]["quality"].pop("low"),
    lambda d: d["jpeg"].update(default_quality="massima"),
    lambda d: d["jpeg"]["sharpening"].update(amount=-1),
    lambda d: d["jpeg"]["sharpening"].update(radius_px=0),
    lambda d: d["dng"]["xmp"].update({"crs:Sharpness": 40}),  # la nitidezza non si scrive
    lambda d: d["dng"]["xmp"].update({"Sharpness": 0}),
])
def test_invalid_values_are_refused(change):
    data = copy.deepcopy(_builtin_data())
    change(data)
    with pytest.raises(ExportDefaultsError):
        defaults_from_dict(data)
