"""Tutti i cursori del pannello Base come campi crs: nel DNG.

L'XMP si rilegge dal file DNG scritto (tag 700) con un lettore XML vero e si confronta
con le impostazioni: stesso numero e stessa direzione del cursore. Dati sintetici,
nessun file di prova. Che Lightroom legga i valori si verifica a mano.
"""

import xml.etree.ElementTree as ET

import numpy as np
import pytest
import tifffile

from camera_oscura.core import adjustments
from camera_oscura.core.adjustments import (
    ERR_INVALID_RULE,
    PANEL_BASIC,
    STAGE_DEVELOPMENT,
    XMP_SIGNED_2_DECIMALS,
    AdjustmentError,
    Module,
    Parameter,
    Registry,
    basic,
)
from camera_oscura.core.color import XYZ_D50_TO_PROPHOTO
from camera_oscura.core.export import xmp as xmp_module
from camera_oscura.core.export.dng import ILLUMINANT_D50, DngColor, write_linear_dng
from camera_oscura.core.export.xmp import CRS_NAMESPACE, development_xmp, format_value
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.render import DEST_DNG, Settings, develop
from camera_oscura.core.white_balance import DEFAULT_KELVIN, DEFAULT_TINT

RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
FILM = builtin_profiles()["generic-c41"]

# I cursori del pannello Base, con valori mossi in tutte e due le direzioni
MOVED = {
    "temperature": 6500, "tint": -12, "exposure": 0.75, "contrast": 25, "highlights": -60,
    "shadows": 40, "whites": -10, "blacks": 15, "vibrance": 30, "saturation": -20,
}


def _read_back(path) -> dict[str, str]:
    """I campi crs: del DNG scritto, riletti dal tag 700: {campo con prefisso: testo}."""
    with tifffile.TiffFile(path) as tif:
        text = bytes(tif.pages[0].tags[700].value).decode("utf-8")
    start, end = text.index("<x:xmpmeta"), text.index("</x:xmpmeta>") + len("</x:xmpmeta>")
    (description,) = ET.fromstring(text[start:end]).findall(f"{RDF}RDF/{RDF}Description")
    prefix = "{" + CRS_NAMESPACE + "}"
    return {"crs:" + k[len(prefix):]: v for k, v in description.attrib.items()
            if k.startswith(prefix)}


def _dng_with(tmp_path, settings_values, name="prova.dng"):
    """Il percorso vero del DNG: render.develop -> Rendered.xmp -> pacchetto -> file."""
    pixels = np.full((16, 24, 3), 0.3, dtype=np.float32)
    rendered = develop(pixels, Settings(FILM, adjustments=settings_values), DEST_DNG, 1.5)
    path = tmp_path / name
    write_linear_dng(path, rendered.pixels, DngColor(XYZ_D50_TO_PROPHOTO, ILLUMINANT_D50, (1, 1, 1)),
                     xmp=development_xmp(rendered.xmp, rendered.rendering_profile.name))
    return path, rendered


def test_xmp_read_back_matches_settings(tmp_path):
    """Ogni cursore di sviluppo del registro: il numero riletto dal DNG è quello del cursore."""
    path, rendered = _dng_with(tmp_path, MOVED)
    fields = _read_back(path)
    values = adjustments.check(MOVED)
    for module in adjustments.modules(stage=STAGE_DEVELOPMENT):
        for p in module.parameters:
            assert float(fields[p.xmp]) == pytest.approx(values[p.id]), p.id
    assert fields["crs:WhiteBalance"] == "Custom"
    # I pixel del DNG restano quelli della conversione (lo sviluppo è tutto metadati)
    assert rendered.pixels.max() == pytest.approx(0.3)


def test_text_is_lightroom_format(tmp_path):
    fields = _read_back(_dng_with(tmp_path, MOVED)[0])
    assert fields["crs:Temperature"] == "6500"
    assert fields["crs:Tint"] == "-12"
    assert fields["crs:Exposure2012"] == "+0.75"
    assert fields["crs:Contrast2012"] == "+25"
    assert fields["crs:Highlights2012"] == "-60"
    assert fields["crs:Shadows2012"] == "+40"
    assert fields["crs:Whites2012"] == "-10"
    assert fields["crs:Blacks2012"] == "+15"
    assert fields["crs:Vibrance"] == "+30"
    assert fields["crs:Saturation"] == "-20"
    assert fields["crs:CameraProfile"] == "Neutro (Camera Oscura)"


def test_defaults_read_back_as_shot_and_zero(tmp_path):
    fields = _read_back(_dng_with(tmp_path, {})[0])
    assert fields["crs:WhiteBalance"] == "As Shot"
    assert "crs:Temperature" not in fields and "crs:Tint" not in fields
    assert fields["crs:Exposure2012"] == "0.00"
    for name in ("Contrast2012", "Highlights2012", "Shadows2012", "Whites2012",
                 "Blacks2012", "Vibrance", "Saturation"):
        assert fields["crs:" + name] == "0"


def test_noise_reduction_zero_and_no_sharpening(tmp_path):
    """Nel DNG riduzione rumore a 0, anche sul colore (il 25
    predefinito di Lightroom per i RAW), così la grana resta; nessuna nitidezza nostra."""
    fields = _read_back(_dng_with(tmp_path, MOVED)[0])
    assert fields["crs:LuminanceSmoothing"] == "0"
    assert fields["crs:ColorNoiseReduction"] == "0"
    assert not any("Sharp" in name for name in fields)


@pytest.mark.parametrize("slider", ["exposure", "contrast", "highlights", "shadows",
                                    "whites", "blacks", "vibrance", "saturation"])
def test_same_direction_at_both_ends(tmp_path, slider):
    """Ai due estremi il segno del campo è quello del cursore (stessa direzione)."""
    p = adjustments.parameter(slider)
    for value in (p.minimum, p.maximum):
        fields = _read_back(_dng_with(tmp_path, {slider: value}, f"{slider}_{value}.dng")[0])
        text = fields[p.xmp]
        assert text.startswith("+" if value > 0 else "-")
        assert float(text) == value


@pytest.mark.parametrize(("value", "fmt", "text"), [
    (0.5, XMP_SIGNED_2_DECIMALS, "+0.50"),
    (-1.25, XMP_SIGNED_2_DECIMALS, "-1.25"),
    (0.0, XMP_SIGNED_2_DECIMALS, "0.00"),
    (-0.001, XMP_SIGNED_2_DECIMALS, "0.00"),  # mai "-0.00"
    (5.0, XMP_SIGNED_2_DECIMALS, "+5.00"),
    (2.5, adjustments.XMP_SIGNED_INTEGER, "+3"),  # a metà: lontano dallo zero
    (-2.5, adjustments.XMP_SIGNED_INTEGER, "-3"),
    (-0.4, adjustments.XMP_SIGNED_INTEGER, "0"),
    (6524.6, adjustments.XMP_INTEGER, "6525"),
])
def test_format_value(value, fmt, text):
    assert format_value(value, fmt) == text


def test_unknown_xmp_format_is_refused():
    registry = Registry()
    bad = Module("bad", "Bad", PANEL_BASIC, STAGE_DEVELOPMENT, 10,
                 (Parameter("x", "X", -1, 1, xmp="crs:X", xmp_format="percent"),), lambda i, v: i)
    with pytest.raises(AdjustmentError) as error:
        registry.register(bad)
    assert error.value.code == ERR_INVALID_RULE


def test_unknown_xmp_field_is_refused():
    with pytest.raises(AdjustmentError):
        development_xmp({"crs:Temperature": DEFAULT_KELVIN, "crs:Tint": DEFAULT_TINT,
                         "crs:Nothing": 1.0})


def test_new_slider_needs_no_change_in_render_or_xmp(tmp_path, monkeypatch):
    """Un cursore nuovo (qui una finta "Texture", v0.2) arriva nel DNG solo perché è
    registrato: render.py e xmp.py non lo conoscono."""
    registry = Registry()
    for module in basic.MODULES:
        registry.register(module)
    registry.register(Module(
        "texture", "Texture", PANEL_BASIC, STAGE_DEVELOPMENT, 60,
        (Parameter("texture", "Texture", -100, 100, xmp="crs:Texture"),),
        lambda image, values: image))
    monkeypatch.setattr(adjustments, "xmp_values", registry.xmp_values)
    monkeypatch.setattr(adjustments, "xmp_format", registry.xmp_format)
    fields = _read_back(_dng_with(tmp_path, {"texture": 35, "contrast": -5})[0])
    assert fields["crs:Texture"] == "+35"
    assert fields["crs:Contrast2012"] == "-5"
    assert xmp_module.adjustments.xmp_format("crs:Texture") == adjustments.XMP_SIGNED_INTEGER
