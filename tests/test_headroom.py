"""Le luci oltre il bianco entrano nei 16 bit del DNG.

Nel DNG i pixel si dividono per 2^k (k stop interi: la divisione è esatta) e la
BaselineExposure cresce di k, così la resa non cambia. k e la stima delle luci si
misurano SOLO sul fotogramma: il supporto nero invertito, fuori dal fotogramma, è bianco
pieno e non deve contare.
"""

import numpy as np
import pytest
import tifffile

from camera_oscura.core.color import XYZ_D50_TO_PROPHOTO
from camera_oscura.core.export.dng import ILLUMINANT_D50, DngColor, write_linear_dng
from camera_oscura.core.film_base import FilmBase
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.geometry import FrameDetection, GeometrySettings
from camera_oscura.core.inversion import Levels
from camera_oscura.core.render import (
    DEST_DNG,
    DEST_JPEG,
    DEST_PREVIEW,
    DEST_TIFF,
    Scan,
    Settings,
    convert,
    highlight_stats,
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
# Fotogramma dritto su pixel interi: con prospettiva e curvatura spente il DNG contiene
# il fotogramma del TIFF bit per bit (test_framing.py)
FRAME = (slice(30, 260), slice(40, 360))
DETECTION = FrameDetection(corners=((40 / W, 30 / H), (360 / W, 30 / H), (360 / W, 260 / H),
                                    (40 / W, 260 / H)))
PURE_CROP = GeometrySettings(perspective=False, curvature=False, inset=0.0)


def _negative(patch_density=1.65, dust=0) -> np.ndarray:
    """Fotogramma sotto il bianco, una zona di luci oltre il bianco (circa 2,6 volte,
    il 2% del fotogramma), `dust` granelli di polvere (densità altissima) e, fuori dal
    fotogramma, il supporto nero (dopo l'inversione bianco pieno, al tetto)."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    density = 4.0 + 0 * xx  # supporto
    density[FRAME] = (0.3 + 0.5 * xx / W + 0.2 * (yy / H) ** 2)[FRAME]
    density[100:130, 100:150] = patch_density
    density[200, 60:60 + dust] = 4.0
    density = density[..., None] * np.array([0.84, 1.0, 1.18], dtype=np.float32)
    return (np.array(BASE, dtype=np.float32) * 10.0 ** (-density)).astype(np.float32)


def _scan(**kwargs) -> Scan:
    base = FilmBase(rgb=BASE, variation=0.0, clipped_fraction=0.0, pixel_count=0)
    return Scan(_negative(**kwargs), XYZ_TO_CAMERA, DETECTION, base, roll=ROLL)


def _settings(**kwargs) -> Settings:
    return Settings(FILM, geometry=kwargs.pop("geometry", PURE_CROP), rendering_profile=None, **kwargs)


def test_dng_highlights_fit_with_exact_scale():
    dng = convert(_scan(), _settings(), DEST_DNG)
    tiff = convert(_scan(), _settings(), DEST_TIFF)
    k = dng.highlights.headroom_stops
    assert k == 2  # luci a circa 2,6 volte il bianco: 4 = 2 stop
    assert tiff.pixels.max() > 2.0  # nel TIFF (prima della spalla) le luci sono oltre il bianco
    # Il DNG è il TIFF diviso per 4, esattamente; la BaselineExposure compensa
    np.testing.assert_array_equal(dng.pixels[FRAME] * np.float32(2.0**k), tiff.pixels)
    assert dng.baseline_exposure == tiff.baseline_exposure + k
    assert dng.pixels[FRAME].max() <= 1.0  # nel file non si perde nulla del fotogramma
    # Il supporto fuori dal fotogramma resta oltre il massimo: si taglia (non è la foto)
    assert dng.pixels.max() > 1.0


def test_headroom_ignores_the_support_and_borders():
    """Stessa stima in tutte le destinazioni, con e senza "solo fotogramma", girata e
    riflessa: il supporto bianco fuori dal fotogramma non conta."""
    reference = convert(_scan(), _settings(), DEST_PREVIEW).highlights
    for destination in (DEST_DNG, DEST_TIFF, DEST_JPEG):
        for frame_only in (True, False):
            geometry = GeometrySettings(perspective=False, curvature=False, inset=0.0,
                                        rotation=1, flip=True)
            stats = convert(_scan(), _settings(geometry=geometry, frame_only=frame_only),
                            destination).highlights
            assert stats == reference, (destination, frame_only)
    assert reference.lost_percent == 0.0
    assert reference.recoverable_percent == pytest.approx(100 * 30 * 50 / (230 * 320), rel=0.05)


def test_dust_does_not_raise_the_scale():
    """Pochi granelli di polvere (sotto lo 0,01% del fotogramma) restano tagliati nel
    file e non costano bit a tutta la foto."""
    clean = convert(_scan(), _settings(), DEST_DNG).highlights
    dusty = convert(_scan(dust=5), _settings(), DEST_DNG).highlights
    assert dusty.headroom_stops == clean.headroom_stops
    assert 0.0 < dusty.lost_percent <= 0.01


def test_no_highlights_no_scale():
    """Fotogramma tutto sotto il bianco: nessuna scala, pixel del DNG come prima."""
    dng = convert(_scan(patch_density=0.5), _settings(), DEST_DNG)
    tiff = convert(_scan(patch_density=0.5), _settings(), DEST_TIFF)
    assert dng.highlights.headroom_stops == 0
    np.testing.assert_array_equal(dng.pixels[FRAME], tiff.pixels)
    assert dng.baseline_exposure == tiff.baseline_exposure


def test_render_passes_the_scale_to_the_file():
    dng = render(_scan(), _settings(), DEST_DNG)
    converted = convert(_scan(), _settings(), DEST_DNG)
    assert dng.baseline_exposure == converted.baseline_exposure
    np.testing.assert_array_equal(dng.pixels, converted.pixels)


def test_highlight_stats_reads_the_conversion():
    converted = convert(_scan(), _settings(), DEST_PREVIEW)
    assert highlight_stats(converted) == converted.highlights


# ---------------------------------------------------------------------------
# Compressione senza perdita (Deflate): opzione, spenta di partenza (LibRaw non la legge)
# ---------------------------------------------------------------------------
def test_compressed_dng_is_lossless(tmp_path):
    pixels = np.random.default_rng(1).random((70, 90, 3), dtype=np.float32)
    color = DngColor(XYZ_D50_TO_PROPHOTO, ILLUMINANT_D50, (1, 1, 1))
    write_linear_dng(tmp_path / "plain.dng", pixels, color)  # default = non compresso
    write_linear_dng(tmp_path / "zip.dng", pixels, color, compress=True)
    with tifffile.TiffFile(tmp_path / "plain.dng") as plain, tifffile.TiffFile(tmp_path / "zip.dng") as zipped:
        np.testing.assert_array_equal(plain.pages[0].asarray(), zipped.pages[0].asarray())
        page = zipped.pages[0]
        assert (page.compression, page.predictor) == (8, 2)  # Deflate, differenza orizzontale
        assert tuple(page.tags[50707].value) == (1, 4, 0, 0)  # DNGBackwardVersion 1.4
        assert plain.pages[0].compression == 1
        assert tuple(plain.pages[0].tags[50707].value) == (1, 1, 0, 0)
