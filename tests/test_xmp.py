"""Test del pacchetto XMP nel DNG (core/export/xmp.py: temperatura e tinta).

Immagini sintetiche: non servono i file di prova. Che Lightroom legga davvero i campi
si verifica a mano in Lightroom.
"""

import xml.etree.ElementTree as ET

import numpy as np
import pytest
import rawpy
import tifffile

from camera_oscura.core import adjustments
from camera_oscura.core.color import XYZ_D50_TO_PROPHOTO
from camera_oscura.core.export.dng import ILLUMINANT_D50, DngColor, write_linear_dng
from camera_oscura.core.export.xmp import (
    CRS_NAMESPACE,
    PROCESS_VERSION,
    development_xmp,
    signed,
    white_balance_fields,
    xmp_packet,
)
from camera_oscura.core.white_balance import (
    neutral_from_temperature_tint,
    temperature_tint_from_neutral,
)

RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"


def _crs_fields(packet: bytes) -> dict[str, str]:
    """Rilegge il pacchetto con un lettore XML vero: {nome senza prefisso: valore}."""
    text = packet.decode("utf-8")
    assert text.startswith('<?xpacket begin="﻿"') and text.endswith('<?xpacket end="w"?>')
    start, end = text.index("<x:xmpmeta"), text.index("</x:xmpmeta>") + len("</x:xmpmeta>")
    root = ET.fromstring(text[start:end])
    descriptions = root.findall(f"{RDF}RDF/{RDF}Description")
    assert len(descriptions) == 1
    prefix = "{" + CRS_NAMESPACE + "}"
    return {k[len(prefix):]: v for k, v in descriptions[0].attrib.items() if k.startswith(prefix)}


# Gli altri cursori a zero come li ha scritti Lightroom (Ctrl+S su un DNG)
SLIDERS_AT_ZERO = {
    "Exposure2012": "0.00", "Contrast2012": "0", "Highlights2012": "0", "Shadows2012": "0",
    "Whites2012": "0", "Blacks2012": "0", "Vibrance": "0", "Saturation": "0",
}
# Riduzione rumore a 0 in ogni DNG, campi fissi dai dati
# (resources/export_defaults.json); Lightroom scrive gli stessi campi come interi ("25")
NOISE_REDUCTION_ZERO = {"LuminanceSmoothing": "0", "ColorNoiseReduction": "0",
                        "LensProfileEnable": "0"}  # profilo obiettivo spento
# La grana ai valori di partenza, sempre scritta; Lightroom
# la legge così
GRAIN_AT_DEFAULTS = {"GrainAmount": "0", "GrainSize": "25", "GrainFrequency": "50"}


def test_as_shot_at_defaults():
    """Cursori alla partenza: "Come scattato", nessun kelvin scritto; gli altri cursori
    scritti a zero nel formato di Lightroom."""
    fields = _crs_fields(development_xmp(adjustments.xmp_values({})))
    assert fields == {"HasSettings": "True", "ProcessVersion": PROCESS_VERSION,
                      "WhiteBalance": "As Shot", **SLIDERS_AT_ZERO, **GRAIN_AT_DEFAULTS,
                      **NOISE_REDUCTION_ZERO}


def test_custom_temperature_and_tint():
    xmp = adjustments.xmp_values({"temperature": 6500, "tint": 10})
    fields = _crs_fields(development_xmp(xmp))
    assert fields["WhiteBalance"] == "Custom"
    assert fields["Temperature"] == "6500"
    assert fields["Tint"] == "+10"


# I campi di temperatura e tinta come li ha scritti Lightroom Classic 15.6
# (Ctrl+S su un nostro DNG portato a mano a 6500 K / +10; valori trascritti a mano).
LIGHTROOM_STOP1 = {
    "ProcessVersion": "15.4",
    "WhiteBalance": "Custom",
    "Temperature": "6500",
    "Tint": "+10",
    "HasSettings": "True",
}


def test_same_format_as_lightroom():
    """Il nostro pacchetto ha gli stessi campi, con lo stesso testo, di quello di Lightroom
    (verificati in Lightroom)."""
    fields = _crs_fields(development_xmp(adjustments.xmp_values({"temperature": 6500, "tint": 10})))
    assert fields == {**LIGHTROOM_STOP1, **SLIDERS_AT_ZERO, **GRAIN_AT_DEFAULTS, **NOISE_REDUCTION_ZERO}


def test_every_development_slider_is_written():
    """Oltre a temperatura e tinta, tutti i cursori di sviluppo del registro."""
    xmp = adjustments.xmp_values({"temperature": 4200, "tint": -15, "exposure": 1.0, "contrast": 30})
    fields = _crs_fields(development_xmp(xmp))
    expected = {"HasSettings", "ProcessVersion", "WhiteBalance", "Temperature", "Tint",
                *SLIDERS_AT_ZERO, *GRAIN_AT_DEFAULTS, *NOISE_REDUCTION_ZERO}
    assert set(fields) == expected
    assert fields["Tint"] == "-15"
    assert fields["Exposure2012"] == "+1.00"
    assert fields["Contrast2012"] == "+30"


def test_only_tint_changed_is_custom():
    fields = white_balance_fields(adjustments.xmp_values({"tint": 0}))
    assert fields == {"crs:WhiteBalance": "Custom", "crs:Temperature": "5002", "crs:Tint": "0"}


def test_signed_format():
    assert [signed(v) for v in (10, -5, 0)] == ["+10", "-5", "0"]


@pytest.mark.parametrize("name", ["Temperature", "xmp:Rating", "crs:Bad Name", "crs:"])
def test_invalid_field_name(name):
    with pytest.raises(ValueError):
        xmp_packet({name: "1"})


def test_values_are_escaped():
    fields = _crs_fields(xmp_packet({"crs:Test": 'a"<&>b'}))
    assert fields["Test"] == 'a"<&>b'


def _write(tmp_path, name, neutral=(1.0, 1.0, 1.0), xmp=None):
    rng = np.random.default_rng(1)
    pixels = rng.uniform(0.05, 0.6, (40, 60, 3)).astype(np.float32)
    path = tmp_path / name
    write_linear_dng(path, pixels, DngColor(XYZ_D50_TO_PROPHOTO, ILLUMINANT_D50, neutral), xmp=xmp)
    return path, pixels


def test_xmp_tag_in_dng(tmp_path):
    packet = development_xmp(adjustments.xmp_values({"temperature": 6500, "tint": 10}))
    path, pixels = _write(tmp_path, "con_xmp.dng", xmp=packet)
    with tifffile.TiffFile(path) as tif:
        tag = tif.pages[0].tags[700]
        assert tag.dtype == 1  # BYTE
        assert bytes(tag.value) == packet
    # L'XMP non rovina il resto del file: LibRaw legge gli stessi pixel
    with rawpy.imread(str(path)) as raw:
        rgb = raw.postprocess(gamma=(1, 1), no_auto_bright=True, use_camera_wb=False,
                              user_wb=[1, 1, 1, 1], output_color=rawpy.ColorSpace.raw,
                              output_bps=16, adjust_maximum_thr=0.0)
    assert np.abs(rgb / 65535 - pixels).max() < 1e-5


def test_no_xmp_tag_by_default(tmp_path):
    path, _ = _write(tmp_path, "senza_xmp.dng")
    with tifffile.TiffFile(path) as tif:
        assert 700 not in tif.pages[0].tags


def test_as_shot_neutral_round_trip(tmp_path):
    """Variante con il neutro: 6500 K / +10 scritto come frazioni in
    AsShotNeutral e riletto dà di nuovo 6500 K / +10 (quello che deve mostrare Lightroom)."""
    neutral = neutral_from_temperature_tint(6500, 10)
    path, _ = _write(tmp_path, "asshot.dng", neutral=tuple(neutral))
    with tifffile.TiffFile(path) as tif:
        raw = tif.pages[0].tags["AsShotNeutral"].value
    back = np.array(raw[0::2], dtype=np.float64) / np.array(raw[1::2], dtype=np.float64)
    kelvin, tint = temperature_tint_from_neutral(back)
    assert kelvin == pytest.approx(6500, abs=0.5)
    assert tint == pytest.approx(10, abs=0.05)
