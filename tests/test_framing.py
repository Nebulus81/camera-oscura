"""Geometria nei metadati del DNG e spunta "solo fotogramma".

- DNG: pixel = scansione intera corretta da prospettiva e curvatura (bordi veri);
  ritaglio e raddrizzamento nei campi crs:Crop*, rotazione e Rifletti nel tag Orientation.
- JPEG/TIFF/anteprima: con la spunta il fotogramma ritagliato come prima; senza, tutta
  la scansione.
Dati sintetici. Che Lightroom legga il ritaglio come noi (coordinate e verso dell'angolo)
si verifica a mano in Lightroom.
"""

import math
import xml.etree.ElementTree as ET

import cv2
import numpy as np
import pytest
import tifffile
from PIL import Image, ImageOps

from camera_oscura.core.color import XYZ_D50_TO_PROPHOTO
from camera_oscura.core.export.dng import ILLUMINANT_D50, DngColor, write_linear_dng
from camera_oscura.core.export.xmp import CRS_NAMESPACE, development_xmp, format_value
from camera_oscura.core.adjustments import XMP_BOOLEAN, XMP_REAL
from camera_oscura.core.film_base import FilmBase
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.geometry import (
    FrameDetection,
    GeometrySettings,
    orientation_code,
    plan_canvas,
    transform,
)
from camera_oscura.core.geometry.framing import CROP_ANGLE_SIGN, ORIENTATION_CODES
from camera_oscura.core.inversion import Levels
from camera_oscura.core.render import (
    DEST_DNG,
    DEST_JPEG,
    DEST_PREVIEW,
    DEST_TIFF,
    Scan,
    Settings,
    convert,
    render,
)
from camera_oscura.core.roll_analysis import RollAnalysis

FILM = builtin_profiles()["kodak-gold-200"]
H, W = 300, 400
BASE = (0.62, 0.36, 0.16)
ROLL = RollAnalysis(levels=Levels(black=(0.05, 0.06, 0.08), white=(1.2, 1.4, 1.7)),
                    axis=None, used=("a",), median=(0.5, 0.6, 0.55))
XYZ_TO_CAMERA = np.array([[1.1809, -0.5358, -0.1141], [-0.4248, 1.2164, 0.2343],
                          [-0.0514, 0.1097, 0.5848]])
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"

# Un fotogramma inclinato, in prospettiva e con i lati curvi (pixel della scansione)
TILTED = ((60, 50), (342, 62), (335, 250), (55, 240))
CURVED = FrameDetection(corners=tuple((x / W, y / H) for x, y in TILTED),
                        bows=(0.010, -0.008, 0.012, 0.004), angle=1.5)
# Un fotogramma dritto, angoli su pixel interi: il ritaglio è un semplice taglio
STRAIGHT = FrameDetection(corners=((40 / W, 30 / H), (360 / W, 30 / H), (360 / W, 260 / H),
                                   (40 / W, 260 / H)))


def _negative() -> np.ndarray:
    """Una scansione di negativo liscia (nessun rumore: i confronti dopo il
    ricampionamento restano precisi)."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    density = 0.3 + 0.9 * (xx / W) + 0.6 * (yy / H) ** 2
    density = density[..., None] * np.array([0.84, 1.0, 1.18], dtype=np.float32)
    return (np.array(BASE, dtype=np.float32) * 10.0 ** (-density)).astype(np.float32)


def _scan(detection, roll=ROLL) -> Scan:
    base = FilmBase(rgb=BASE, variation=0.0, clipped_fraction=0.0, pixel_count=0)
    return Scan(_negative(), XYZ_TO_CAMERA, detection, base, roll=roll)


def _settings(**kwargs) -> Settings:
    geometry = kwargs.pop("geometry", GeometrySettings())
    return Settings(FILM, geometry=geometry, rendering_profile=None, **kwargs)


def _crop_from_metadata(pixels: np.ndarray, framing, out_w: int, out_h: int) -> np.ndarray:
    """Ritaglia i pixel del DNG leggendo SOLO i metadati, con il modello scritto in
    framing.py: angoli (sinistra, alto) e (destra, basso) del rettangolo ruotato, in
    coordinate relative dell'immagine salvata; CropAngle in gradi."""
    height, width = pixels.shape[:2]
    x0, y0 = framing.left * width, framing.top * height
    x1, y1 = framing.right * width, framing.bottom * height
    angle = math.radians(framing.angle / CROP_ANGLE_SIGN)
    cos, sin = math.cos(angle), math.sin(angle)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    dx, dy = x1 - x0, y1 - y0
    rect_w, rect_h = cos * dx + sin * dy, -sin * dx + cos * dy  # diagonale nel verso del rettangolo
    gx, gy = np.meshgrid((np.arange(out_w) + 0.5 - out_w / 2) * rect_w / out_w,
                         (np.arange(out_h) + 0.5 - out_h / 2) * rect_h / out_h)
    sx, sy = cx + cos * gx - sin * gy, cy + sin * gx + cos * gy
    return cv2.remap(pixels, (sx - 0.5).astype(np.float32), (sy - 0.5).astype(np.float32),
                     interpolation=cv2.INTER_CUBIC)


def _conversion_scale(dng):
    """I pixel del DNG nella scala della conversione (divisi per 2^k, esatto)."""
    return dng.pixels * np.float32(2.0**dng.highlights.headroom_stops)


def _read_back(path) -> tuple[int, dict[str, str]]:
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        orientation = int(page.tags[274].value)
        text = bytes(page.tags[700].value).decode("utf-8")
    start, end = text.index("<x:xmpmeta"), text.index("</x:xmpmeta>") + len("</x:xmpmeta>")
    (description,) = ET.fromstring(text[start:end]).findall(f"{RDF}RDF/{RDF}Description")
    prefix = "{" + CRS_NAMESPACE + "}"
    return orientation, {"crs:" + k[len(prefix):]: v for k, v in description.attrib.items()
                         if k.startswith(prefix)}


def _write_dng(tmp_path, rendered, name="prova.dng"):
    path = tmp_path / name
    profile = rendered.rendering_profile
    write_linear_dng(path, rendered.pixels, DngColor(XYZ_D50_TO_PROPHOTO, ILLUMINANT_D50, (1, 1, 1)),
                     xmp=development_xmp(rendered.xmp, profile and profile.name, rendered.framing),
                     orientation=rendered.framing.orientation)
    return path


# ---------------------------------------------------------------------------
# I pixel del DNG: la scansione intera, bordi compresi
# ---------------------------------------------------------------------------
def test_dng_keeps_the_whole_scan():
    dng = render(_scan(CURVED), _settings(geometry=GeometrySettings(rotation=1, flip=True)), DEST_DNG)
    assert dng.pixels.shape == (H, W, 3)  # stesse dimensioni, stesso verso della scansione
    tiff = render(_scan(CURVED), _settings(geometry=GeometrySettings(rotation=1, flip=True)), DEST_TIFF)
    assert tiff.pixels.shape[0] > tiff.pixels.shape[1]  # nel TIFF ritagliato e girato
    assert dng.framing.has_crop and dng.framing.orientation == 5
    assert tiff.framing is None


def test_pure_crop_dng_pixels_are_the_old_conversion_plus_borders():
    """Fotogramma dritto, prospettiva e curvatura spente: nessun ricampionamento; il
    fotogramma dentro il DNG è identico, bit per bit, alla conversione ritagliata."""
    geometry = GeometrySettings(perspective=False, curvature=False, inset=0.0)
    dng = convert(_scan(STRAIGHT), _settings(geometry=geometry), DEST_DNG)
    tiff = convert(_scan(STRAIGHT), _settings(geometry=geometry), DEST_TIFF)
    np.testing.assert_array_equal(_conversion_scale(dng)[30:260, 40:360], tiff.pixels)
    assert (dng.framing.left, dng.framing.top) == pytest.approx((0.1, 0.1))
    assert (dng.framing.right, dng.framing.bottom) == pytest.approx((0.9, 260 / 300))
    assert dng.framing.angle == 0.0


def test_no_frame_and_no_corrections_is_the_scan_itself():
    plan = plan_canvas(None, GeometrySettings(), W, H)
    assert plan.is_identity
    off = GeometrySettings(perspective=False, curvature=False)
    assert plan_canvas(CURVED, off, W, H).is_identity
    assert not plan_canvas(CURVED, GeometrySettings(), W, H).is_identity


def test_dng_crop_metadata_gives_the_jpeg_frame():
    """Il ritaglio letto dai soli metadati, applicato ai pixel del DNG, dà lo stesso
    fotogramma del TIFF (inclinato, in prospettiva, con i lati curvi, margine 1%,
    raddrizzamento automatico + 2° a mano)."""
    for geometry in (GeometrySettings(angle=2.0), GeometrySettings(straighten=False),
                     GeometrySettings(perspective=False)):
        settings = _settings(geometry=geometry)
        dng = convert(_scan(CURVED), settings, DEST_DNG)
        tiff = convert(_scan(CURVED), settings, DEST_TIFF).pixels
        cropped = _crop_from_metadata(_conversion_scale(dng), dng.framing, tiff.shape[1], tiff.shape[0])
        inner = (slice(4, -4), slice(4, -4))
        np.testing.assert_allclose(cropped[inner], tiff[inner], rtol=0.01, atol=1e-4)


def test_dng_straightening_is_metadata():
    """Inclinazione del fotogramma e angolo a mano finiscono in CropAngle, non nei pixel."""
    plan_angle = math.degrees(math.atan2(62 - 50, 342 - 60))
    tilted = convert(_scan(CURVED), _settings(), DEST_DNG).framing.angle
    by_hand = convert(_scan(CURVED), _settings(geometry=GeometrySettings(angle=3.0)), DEST_DNG)
    assert tilted == pytest.approx(CROP_ANGLE_SIGN * plan_angle, abs=1.5)  # media dei 4 lati
    assert by_hand.framing.angle == pytest.approx(tilted - CROP_ANGLE_SIGN * 3.0)
    off = convert(_scan(CURVED), _settings(geometry=GeometrySettings(straighten=False)), DEST_DNG)
    assert off.framing.angle == pytest.approx(0.0, abs=1e-9)
    # I pixel del DNG non dipendono dal raddrizzamento
    np.testing.assert_array_equal(by_hand.pixels, convert(_scan(CURVED), _settings(), DEST_DNG).pixels)


def test_levels_and_exposure_are_measured_on_the_frame():
    """Senza i livelli del rullino: livelli ed esposizione di base del solo fotogramma,
    uguali nel DNG (che ha anche i bordi) e nel TIFF."""
    settings = _settings(use_roll_levels=False)
    dng = convert(_scan(CURVED, roll=None), settings, DEST_DNG)
    tiff = convert(_scan(CURVED, roll=None), settings, DEST_TIFF)
    assert dng.levels == tiff.levels
    assert dng.baseline_exposure == tiff.baseline_exposure + dng.highlights.headroom_stops
    # Stima delle luci sul solo fotogramma: uguale a meno del diverso ricampionamento
    assert dng.highlights.headroom_stops == tiff.highlights.headroom_stops
    assert dng.highlights.recoverable_percent == pytest.approx(tiff.highlights.recoverable_percent, abs=0.05)
    with_roll = convert(_scan(CURVED), _settings(), DEST_DNG)
    assert with_roll.levels == ROLL.levels


# ---------------------------------------------------------------------------
# La spunta "solo fotogramma"
# ---------------------------------------------------------------------------
def test_frame_only_off_exports_everything():
    """Senza spunta: JPEG/TIFF = scansione intera (girata e riflessa); DNG = stessi pixel
    di quello con la spunta, ritaglio spento e niente raddrizzamento; rotazione sempre."""
    geometry = GeometrySettings(rotation=1, angle=2.0)
    jpeg = render(_scan(CURVED), _settings(geometry=geometry, frame_only=False), DEST_JPEG)
    assert jpeg.pixels.shape == (W, H, 3)
    dng_on = render(_scan(CURVED), _settings(geometry=geometry), DEST_DNG)
    dng_off = render(_scan(CURVED), _settings(geometry=geometry, frame_only=False), DEST_DNG)
    np.testing.assert_array_equal(dng_on.pixels, dng_off.pixels)  # bordi veri sempre presenti
    assert dng_on.framing.has_crop and not dng_off.framing.has_crop
    assert dng_off.framing.angle == 0.0 and dng_off.framing.orientation == 6
    # Il JPEG senza spunta è il DNG girato (stessa scansione corretta)
    np.testing.assert_array_equal(
        convert(_scan(CURVED), _settings(geometry=geometry, frame_only=False), DEST_JPEG).pixels,
        np.rot90(_conversion_scale(convert(_scan(CURVED), _settings(geometry=geometry), DEST_DNG)), k=-1))


def test_frame_only_is_the_default_and_preview_is_unchanged():
    assert Settings(FILM).frame_only is True
    preview = convert(_scan(CURVED), _settings())  # destinazione di partenza: anteprima
    np.testing.assert_array_equal(preview.pixels, convert(_scan(CURVED), _settings(), DEST_PREVIEW).pixels)
    assert preview.framing is None


def test_no_frame_found_means_no_crop():
    dng = convert(_scan(None), _settings(), DEST_DNG)
    assert not dng.framing.has_crop and dng.framing.orientation == 1
    # Senza fotogramma ma con un angolo a mano: c'è un ritaglio (ristretto e ruotato)
    angled = convert(_scan(None), _settings(geometry=GeometrySettings(angle=3.0)), DEST_DNG)
    assert angled.framing.has_crop and angled.framing.angle == pytest.approx(-3.0 * CROP_ANGLE_SIGN)


# ---------------------------------------------------------------------------
# Rotazione e Rifletti: tag Orientation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("turns,flip", sorted(ORIENTATION_CODES))
def test_orientation_code_matches_the_tiff_standard(turns, flip):
    """Il nostro giro + Rifletti sui pixel = ciò che fa un lettore standard (Pillow) con
    il tag Orientation scritto."""
    stored = np.random.default_rng(3).integers(0, 255, (5, 8, 3), dtype=np.uint8)
    ours = transform(stored, None, GeometrySettings(rotation=turns, flip=flip))
    image = Image.fromarray(stored)
    image.getexif()[0x0112] = orientation_code(turns, flip)
    np.testing.assert_array_equal(np.asarray(ImageOps.exif_transpose(image)), ours)


def test_auto_rotate_goes_into_orientation():
    portrait = FrameDetection(corners=((0.3, 0.05), (0.7, 0.05), (0.7, 0.95), (0.3, 0.95)))
    dng = convert(_scan(portrait), _settings(), DEST_DNG)
    assert dng.framing.orientation == 6 and dng.pixels.shape == (H, W, 3)


# ---------------------------------------------------------------------------
# XMP e tag riletti dal DNG
# ---------------------------------------------------------------------------
def test_xmp_read_back_matches_settings(tmp_path):
    settings = Settings(FILM, adjustments={"exposure": 0.5},
                        geometry=GeometrySettings(rotation=3, flip=True, angle=1.0))
    rendered = render(_scan(CURVED), settings, DEST_DNG)
    orientation, fields = _read_back(_write_dng(tmp_path, rendered))
    framing = rendered.framing
    assert orientation == 7
    assert fields["crs:HasCrop"] == "True"
    for name, value in framing.xmp_values().items():
        if name != "crs:HasCrop":
            assert float(fields[name]) == pytest.approx(value, abs=1e-6), name
    assert 0 < framing.left < framing.right < 1 and 0 < framing.top < framing.bottom < 1
    # Gli altri cursori ci sono ancora
    assert fields["crs:Exposure2012"] == "+0.50"
    assert fields["crs:CameraProfile"] == "Neutro (Camera Oscura)"


def test_xmp_without_frame_only(tmp_path):
    rendered = render(_scan(CURVED), _settings(frame_only=False), DEST_DNG)
    orientation, fields = _read_back(_write_dng(tmp_path, rendered))
    assert orientation == 1
    assert fields["crs:HasCrop"] == "False"
    assert (fields["crs:CropTop"], fields["crs:CropLeft"]) == ("0.000000", "0.000000")
    assert (fields["crs:CropBottom"], fields["crs:CropRight"]) == ("1.000000", "1.000000")
    assert fields["crs:CropAngle"] == "0.000000"


def test_formats_of_the_geometry_fields():
    assert format_value(0.0416666, XMP_REAL) == "0.041667"
    assert format_value(-1.25, XMP_REAL) == "-1.250000"
    assert format_value(-1e-9, XMP_REAL) == "0.000000"
    assert format_value(1.0, XMP_BOOLEAN) == "True"
    assert format_value(0.0, XMP_BOOLEAN) == "False"


def test_orientation_tag_is_checked(tmp_path):
    with pytest.raises(ValueError):
        write_linear_dng(tmp_path / "x.dng", np.zeros((4, 4, 3), np.float32),
                         DngColor(XYZ_D50_TO_PROPHOTO, ILLUMINANT_D50, (1, 1, 1)), orientation=9)
