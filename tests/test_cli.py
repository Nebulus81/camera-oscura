"""Il comando che converte un rullino (python -m camera_oscura.cli convert).

Prova breve su 2 fotogrammi veri di una scansione di prova: per ogni fotogramma un DNG e un JPEG,
più il provino, il riepilogo con gli avvisi e i livelli del rullino; con --only si
riconvertono solo i fotogrammi indicati.
"""

import json
from pathlib import Path

import pytest
import tifffile
from PIL import Image

from camera_oscura import cli
from camera_oscura.core.export.jpeg import srgb_icc

ROLL = Path(__file__).parent.parent / "test_data" / "roll"
pytestmark = [pytest.mark.skipif(not (ROLL / "session_a" / "scan_03.CR3").exists(),
                                 reason="scansioni del rullino non presenti"),
              pytest.mark.slow]  # tutti usano il rullino convertito condiviso (circa 40 s)


@pytest.fixture(scope="module")
def converted(tmp_path_factory):
    out = tmp_path_factory.mktemp("rullino")
    # Il file del rullino fuori dalla cartella delle scansioni, con la cartella della sessione assoluta
    spec = tmp_path_factory.mktemp("spec") / "rullino.json"
    spec.write_text(json.dumps({
        "schema_version": 1, "film_profile": "kodak-gold-200",
        "sessions": {"session_a": {"folder": str(ROLL / "session_a"), "flat": "scan_06.CR3"}},
        "frames": [{"session": "session_a", "file": "scan_03.CR3", "label": "primo"},
                   {"session": "session_a", "file": "scan_04.CR3", "rotation": 1}],
        "metadata": {"film": "Kodak Gold 200", "iso": 200, "place": "Lecce"},
    }), encoding="utf-8")
    assert cli.main(["convert", "--roll", str(spec), "--out", str(out), "--long-side", "1080"]) == 0
    before = (out / "scan_04.jpg").stat().st_mtime_ns
    assert cli.main(["convert", "--roll", str(spec), "--out", str(out), "--long-side", "1080",
                     "--only", "scan_03"]) == 0
    return out, before


def test_one_dng_and_one_jpeg_per_frame(converted):
    out, _ = converted
    for name in ("scan_03", "scan_04"):
        with tifffile.TiffFile(out / f"{name}.dng") as tif:
            xmp = bytes(tif.pages[0].tags[700].value).decode("utf-8")
        assert 'crs:ColorNoiseReduction="0"' in xmp and "Sharpness" not in xmp
        with Image.open(out / f"{name}.jpg") as image:
            assert image.info["icc_profile"] == srgb_icc()
            assert max(image.size) == 1080


def test_roll_metadata_in_every_file(converted):
    """I metadati del file del rullino arrivano nel DNG e nel JPEG."""
    out, _ = converted
    with tifffile.TiffFile(out / "scan_04.dng") as tif:
        dng = bytes(tif.pages[0].tags[700].value).decode("utf-8")
        assert 271 not in tif.pages[0].tags and 272 not in tif.pages[0].tags  # nessuna fotocamera nel rullino: niente Make/Model
    with Image.open(out / "scan_04.jpg") as image:
        jpeg = image.info["xmp"].decode("utf-8")
        assert image.getexif().get_ifd(0x8769)[34855] == 200
    for xmp in (dng, jpeg):
        assert 'photoshop:City="Lecce"' in xmp and "<rdf:li>Kodak Gold 200</rdf:li>" in xmp
        assert 'FilmProfile="kodak-gold-200"' in xmp


def test_rotation_from_the_roll_file(converted):
    out, _ = converted
    with Image.open(out / "scan_03.jpg") as a, Image.open(out / "scan_04.jpg") as b:
        assert a.width > a.height and b.height > b.width  # un quarto di giro: in verticale


def test_contact_sheet_summary_and_levels(converted):
    out, _ = converted
    assert (out / "provino.jpg").exists()
    summary = (out / "riepilogo.txt").read_text(encoding="utf-8")
    assert "scan_03" in summary and "scan_04" in summary and "primo" in summary
    assert "film_profile_not_calibrated" in summary  # Gold 200 non calibrato
    levels = json.loads((out / "livelli_rullino.json").read_text(encoding="utf-8"))
    assert levels["levels"] is not None and set(levels["used"]) == {"scan_03", "scan_04"}


def test_only_reconverts_the_chosen_frames(converted):
    out, before = converted
    assert (out / "scan_04.jpg").stat().st_mtime_ns == before  # non riscritto
    summary = (out / "riepilogo.txt").read_text(encoding="utf-8")
    assert "scan_04" in summary  # il provino e il riepilogo restano del rullino intero
