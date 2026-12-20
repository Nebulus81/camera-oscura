"""Test dei metadati del rullino: fotocamera, obiettivo, pellicola, ISO, data,
luogo scritti nell'XMP di DNG, TIFF e JPEG (e nell'EXIF del JPEG), riletti dal file.

Regole: campi vuoti = non scritti; mai una fotocamera DIGITALE reale. La fotocamera a
pellicola va in Make/Model.
Immagini sintetiche: non servono i file di prova. Che Lightroom li legga si verifica a mano.
"""

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
import tifffile
from PIL import Image

from camera_oscura.core import adjustments
from camera_oscura.core.export.dng import write_rendered_dng
from camera_oscura.core.export.files import write_jpeg, write_tiff
from camera_oscura.core.export.metadata import MetadataError, RollMetadata, metadata_from_dict
from camera_oscura.core.export.xmp import development_xmp
from camera_oscura.core.render import DEST_DNG, Rendered
from camera_oscura.core.roll_batch import RollSpecError, load_roll_spec

RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
NAMESPACES = {
    "http://ns.adobe.com/camera-raw-settings/1.0/": "crs",
    "http://ns.adobe.com/exif/1.0/": "exif",
    "http://ns.adobe.com/exif/1.0/aux/": "aux",
    "http://cipa.jp/exif/1.0/": "exifEX",
    "http://purl.org/dc/elements/1.1/": "dc",
    "http://ns.adobe.com/photoshop/1.0/": "photoshop",
    "http://ns.adobe.com/tiff/1.0/": "tiff",
}

FULL = {
    "camera": "Olympus OM-1",
    "lens": "Zuiko 50mm f/1.8",
    "film": "Kodak Gold 200",
    "iso": 200,
    "date": "2026-10-12T15:30",
    "place": "Lecce",
    "latitude": 44.8015,
    "longitude": -10.3279,
}


def _full() -> RollMetadata:
    return metadata_from_dict(FULL, film_profile="kodak-gold-200")


def _read_xmp(packet: bytes) -> dict[str, object]:
    """Rilegge il pacchetto con un lettore XML vero: {prefisso:nome: testo o lista}."""
    text = packet.decode("utf-8")
    start, end = text.index("<x:xmpmeta"), text.index("</x:xmpmeta>") + len("</x:xmpmeta>")
    descriptions = ET.fromstring(text[start:end]).findall(f"{RDF}RDF/{RDF}Description")
    assert len(descriptions) == 1

    def short(tag: str) -> str:
        uri, name = tag[1:].split("}")
        return f"{NAMESPACES.get(uri, uri)}:{name}"

    out: dict[str, object] = {short(k): v for k, v in descriptions[0].attrib.items() if not k.startswith(RDF)}
    for child in descriptions[0]:
        out[short(child.tag)] = [li.text for li in child.iter(f"{RDF}li")]
    return out


def _metadata_part(fields: dict) -> dict:
    """Solo i campi dei metadati del rullino (senza quelli di sviluppo crs:)."""
    return {k: v for k, v in fields.items() if not k.startswith("crs:")}


def _app_version() -> str:
    """Nei file si scrive la versione MOSTRATA, non quella PEP 440 di pyproject.toml."""
    from importlib.metadata import version
    assert version("camera-oscura") == "0.2.0b2"
    return "0.2.0-beta.2"


EXPECTED_FULL = {
    "tiff:Make": "Olympus",
    "tiff:Model": "Olympus OM-1",
    "exif:DateTimeOriginal": "2026-10-12T15:30:00",
    "exif:ISOSpeedRatings": ["200"],
    "exifEX:PhotographicSensitivity": "200",
    "exifEX:LensModel": "Zuiko 50mm f/1.8",
    "aux:Lens": "Zuiko 50mm f/1.8",
    "exif:GPSVersionID": "2.2.0.0",
    "exif:GPSLatitude": "44,48.090000N",
    "exif:GPSLongitude": "10,19.674000W",
    "photoshop:City": "Lecce",
    "dc:subject": ["Kodak Gold 200", "Olympus OM-1"],
}


# L'indirizzo definitivo dello spazio camoscura:, scritto qui a mano e non preso dal codice: se
# cambiasse per sbaglio, i file nuovi non sarebbero più riconosciuti come quelli già esportati
CAMOSCURA_URI = "https://github.com/Nebulus81/camera-oscura/ns/1.0/"


def _expected_camoscura(fields: dict, **expected) -> None:
    """I campi del nostro spazio, con l'indirizzo esatto."""
    ours = {k[len(CAMOSCURA_URI) + 1:]: v for k, v in fields.items() if k.startswith(CAMOSCURA_URI + ":")}
    assert ours == expected
    assert not [k for k in fields if "camera-oscura" in k and not k.startswith(CAMOSCURA_URI + ":")]


# ---------------------------------------------------------------------------
# I tre formati
# ---------------------------------------------------------------------------
def _pixels() -> np.ndarray:
    return np.random.default_rng(2).uniform(0.05, 0.6, (24, 36, 3)).astype(np.float32)


def _dng(path: Path, metadata) -> Path:
    rendered = Rendered(DEST_DNG, _pixels(), adjustments.xmp_values({}))
    write_rendered_dng(path, rendered, metadata=metadata)
    return path


def _tag_700(path: Path) -> bytes:
    with tifffile.TiffFile(path) as tif:
        return bytes(tif.pages[0].tags[700].value)


def _file_xmp(kind: str, tmp_path: Path, metadata) -> tuple[Path, bytes | None]:
    path = tmp_path / f"prova.{kind}"
    if kind == "dng":
        _dng(path, metadata)
    elif kind == "tif":
        write_tiff(path, _pixels(), metadata=metadata)
    else:
        write_jpeg(path, _pixels(), 90, metadata=metadata)
    if kind == "jpg":
        return path, Image.open(path).info.get("xmp")
    with tifffile.TiffFile(path) as tif:
        tag = tif.pages[0].tags.get(700)
        return path, None if tag is None else bytes(tag.value)


@pytest.mark.parametrize("kind", ["dng", "tif", "jpg"])
def test_full_metadata_read_back_from_file(tmp_path, kind):
    _, packet = _file_xmp(kind, tmp_path, _full())
    fields = _read_xmp(packet)
    _expected_camoscura(fields, FilmCamera="Olympus OM-1", Film="Kodak Gold 200",
                        FilmProfile="kodak-gold-200", AppVersion=_app_version())
    others = {k: v for k, v in _metadata_part(fields).items() if not k.startswith(CAMOSCURA_URI)}
    assert others == EXPECTED_FULL


def test_dng_keeps_development_settings(tmp_path):
    """Nel DNG i metadati si aggiungono ai campi crs: dello sviluppo, che restano identici."""
    _, packet = _file_xmp("dng", tmp_path, _full())
    fields = _read_xmp(packet)
    alone = _read_xmp(development_xmp(adjustments.xmp_values({})))
    assert {k: v for k, v in fields.items() if k.startswith("crs:")} == alone


@pytest.mark.parametrize("kind", ["tif", "jpg"])
def test_tiff_and_jpeg_have_no_development_settings(tmp_path, kind):
    """Nei TIFF/JPEG lo sviluppo è già nei pixel: nessun campo crs: (Lightroom lo rifarebbe)."""
    _, packet = _file_xmp(kind, tmp_path, _full())
    assert not [k for k in _read_xmp(packet) if k.startswith("crs:")]


@pytest.mark.parametrize("kind", ["dng", "tif", "jpg"])
def test_empty_fields_are_not_written(tmp_path, kind):
    """Solo l'ISO: niente data, obiettivo, luogo, fotocamera o pellicola nel file."""
    metadata = metadata_from_dict({"iso": 400, "camera": "  "}, film_profile="kodak-gold-200")
    path, packet = _file_xmp(kind, tmp_path, metadata)
    fields = _metadata_part(_read_xmp(packet))
    _expected_camoscura(fields, FilmProfile="kodak-gold-200", AppVersion=_app_version())
    assert {k: v for k, v in fields.items() if not k.startswith(CAMOSCURA_URI)} == {
        "exif:ISOSpeedRatings": ["400"], "exifEX:PhotographicSensitivity": "400"}
    if kind == "jpg":
        exif = Image.open(path).getexif().get_ifd(0x8769)
        assert dict(exif) == {34855: 400}
        assert not Image.open(path).getexif().get_ifd(0x8825)


@pytest.mark.parametrize("kind", ["dng", "tif", "jpg"])
def test_film_camera_in_make_model(tmp_path, kind):
    """La fotocamera a PELLICOLA in Make (271) e Model (272), come l'ha scritta l'utente; UniqueCameraModel resta l'app."""
    path, packet = _file_xmp(kind, tmp_path, _full())
    if kind == "jpg":
        exif = Image.open(path).getexif()
        assert exif[271] == "Olympus" and exif[272] == "Olympus OM-1"
    else:
        with tifffile.TiffFile(path) as tif:
            tags = tif.pages[0].tags
            assert tags[271].value == "Olympus" and tags[272].value == "Olympus OM-1"
            assert tags[305].value == "Camera Oscura"  # Software, come nel DNG
            if kind == "dng":
                assert tags[50708].value == "Camera Oscura"  # UniqueCameraModel: i profili restano i nostri
    fields = _read_xmp(packet)
    assert fields["tiff:Make"] == "Olympus" and fields["tiff:Model"] == "Olympus OM-1"


@pytest.mark.parametrize("camera, make", [
    ("AE-1 Program", None),            # ERRORE VOLUTO: senza marca → solo Model
    ("canon ae-1", "canon"),            # marca nota anche in minuscolo, scritta come l'ha scritta
    ("Kodak Retina IIa", "Kodak"),
    ("Macchina di mio nonno", None),    # marca sconosciuta: Make non si scrive
])
@pytest.mark.parametrize("kind", ["dng", "tif", "jpg"])
def test_make_only_for_known_brands(tmp_path, kind, camera, make):
    metadata = metadata_from_dict({"camera": camera}, film_profile="kodak-gold-200")
    path, packet = _file_xmp(kind, tmp_path, metadata)
    if kind == "jpg":
        tags = dict(Image.open(path).getexif())
    else:
        with tifffile.TiffFile(path) as tif:
            tags = {k: tif.pages[0].tags[k].value for k in (271, 272) if k in tif.pages[0].tags}
    assert tags.get(272) == camera and tags.get(271) == make
    fields = _read_xmp(packet)
    assert fields.get("tiff:Make") == make and fields["tiff:Model"] == camera


@pytest.mark.parametrize("camera", [None, "", "   "])
@pytest.mark.parametrize("kind", ["dng", "tif", "jpg"])
def test_no_camera_no_make_model(tmp_path, kind, camera):
    """ERRORE VOLUTO: fotocamera vuota o di soli spazi → né Make né Model (come prima)."""
    data = {"iso": 200} if camera is None else {"iso": 200, "camera": camera}
    path, packet = _file_xmp(kind, tmp_path, metadata_from_dict(data, film_profile="kodak-gold-200"))
    if kind == "jpg":
        exif = Image.open(path).getexif()
        assert 271 not in exif and 272 not in exif
    else:
        with tifffile.TiffFile(path) as tif:
            assert 271 not in tif.pages[0].tags and 272 not in tif.pages[0].tags
    assert not [k for k in _read_xmp(packet) if k in ("tiff:Make", "tiff:Model")]


def test_lens_profile_correction_off_in_dng(tmp_path):
    """Con Make/Model Lightroom non deve proporre una correzione del profilo obiettivo."""
    _, packet = _file_xmp("dng", tmp_path, _full())
    assert _read_xmp(packet)["crs:LensProfileEnable"] == "0"


def test_jpeg_exif(tmp_path):
    """Nel JPEG anche un EXIF vero (molti programmi leggono solo quello)."""
    path, _ = _file_xmp("jpg", tmp_path, _full())
    exif = Image.open(path).getexif()
    main = exif.get_ifd(0x8769)
    assert main[36867] == "2026:10:12 15:30:00"  # DateTimeOriginal
    assert main[34855] == 200  # ISOSpeedRatings
    assert main[42036] == "Zuiko 50mm f/1.8"  # LensModel
    gps = exif.get_ifd(0x8825)
    assert gps[1] == "N" and gps[3] == "W"
    degrees = [float(v) for v in gps[2]]
    assert degrees[0] + degrees[1] / 60 + degrees[2] / 3600 == pytest.approx(44.8015, abs=1e-6)
    degrees = [float(v) for v in gps[4]]
    assert degrees[0] + degrees[1] / 60 + degrees[2] / 3600 == pytest.approx(10.3279, abs=1e-6)


def test_coordinates_next_to_a_whole_degree(tmp_path):
    """10,9999999999° non diventa "10 gradi e 60 minuti" (arrotondamento prima della divisione)."""
    metadata = metadata_from_dict({"latitude": 10.9999999999, "longitude": -0.000000001}, film_profile="x")
    path, packet = _file_xmp("jpg", tmp_path, metadata)
    fields = _read_xmp(packet)
    assert fields["exif:GPSLatitude"] == "11,0.000000N"
    assert fields["exif:GPSLongitude"] == "0,0.000000W"
    gps = Image.open(path).getexif().get_ifd(0x8825)
    assert [float(v) for v in gps[2]] == [11.0, 0.0, 0.0]


def test_jpeg_date_without_time_is_midnight_in_exif(tmp_path):
    """EXIF vuole sempre l'ora: con la sola data si scrive mezzanotte; nell'XMP la sola data."""
    metadata = metadata_from_dict({"date": "2026-10-12"}, film_profile="kodak-gold-200")
    path, packet = _file_xmp("jpg", tmp_path, metadata)
    assert Image.open(path).getexif().get_ifd(0x8769)[36867] == "2026:10:12 00:00:00"
    assert _read_xmp(packet)["exif:DateTimeOriginal"] == "2026-10-12"


@pytest.mark.parametrize("kind", ["dng", "tif", "jpg"])
def test_without_metadata_files_are_as_before(tmp_path, kind):
    """Senza metadati (script di verifica, test): DNG con il solo XMP dello sviluppo come
    prima, TIFF e JPEG senza XMP né EXIF."""
    path, packet = _file_xmp(kind, tmp_path, None)
    if kind == "dng":
        assert packet == development_xmp(adjustments.xmp_values({}))
    else:
        assert packet is None
    if kind == "jpg":
        assert not Image.open(path).getexif()


# ---------------------------------------------------------------------------
# Controllo dei dati
# ---------------------------------------------------------------------------
def test_empty_metadata():
    metadata = metadata_from_dict({}, film_profile="kodak-gold-200")
    assert metadata == RollMetadata(film_profile="kodak-gold-200")


def test_text_is_trimmed_and_empty_is_none():
    metadata = metadata_from_dict({"camera": " Nikon FM2 ", "lens": ""}, film_profile="x")
    assert metadata.camera == "Nikon FM2" and metadata.lens is None


@pytest.mark.parametrize("data", [
    {"iso": 0}, {"iso": "200"}, {"iso": True}, {"iso": 200.5},
    {"date": "12/10/2026"}, {"date": "2026-13-01"}, {"date": "2026-10-12 15:30"}, {"date": 2026},
    {"latitude": 91, "longitude": 0}, {"latitude": 0, "longitude": -181},
    {"latitude": 44.8}, {"longitude": 10.3}, {"latitude": "44.8", "longitude": 10.3},
    {"camera": 3}, {"model": "X"},
])
def test_invalid_metadata_is_refused(data):
    with pytest.raises(MetadataError) as error:
        metadata_from_dict(data, film_profile="x")
    assert error.value.code in ("invalid_value", "unknown_field")


# ---------------------------------------------------------------------------
# Il file del rullino
# ---------------------------------------------------------------------------
def _roll_file(tmp_path: Path, **extra) -> Path:
    (tmp_path / "s1").mkdir()
    (tmp_path / "s1" / "A.CR3").write_bytes(b"")
    data = {"schema_version": 1, "film_profile": "kodak-gold-200",
            "sessions": {"s1": {"folder": "s1"}}, "frames": [{"session": "s1", "file": "A.CR3"}], **extra}
    path = tmp_path / "rullino.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_roll_file_metadata(tmp_path):
    spec = load_roll_spec(_roll_file(tmp_path, metadata=FULL))
    assert spec.metadata == _full()


def test_roll_file_without_metadata(tmp_path):
    spec = load_roll_spec(_roll_file(tmp_path))
    assert spec.metadata == RollMetadata(film_profile="kodak-gold-200")


def test_roll_file_with_bad_metadata(tmp_path):
    with pytest.raises(RollSpecError) as error:
        load_roll_spec(_roll_file(tmp_path, metadata={"iso": -1}))
    assert error.value.code == "invalid_value"
