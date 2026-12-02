"""Test della scrittura DNG (core/export/dng.py) e delle matrici colore (core/color.py).

Usano immagini sintetiche, quindi non hanno bisogno dei file di prova.
Il controllo principale: il DNG scritto da noi viene riletto da LibRaw
(lo stesso motore usato da tanti programmi) con dati e colori corretti.
"""

import numpy as np
import pytest
import rawpy
import tifffile

from camera_oscura.core.color import (
    WHITE_D50,
    XYZ_D50_TO_PROPHOTO,
    balanced_camera_to_prophoto,
)
from camera_oscura.core.export.dng import (
    APP_CAMERA_NAME,
    ILLUMINANT_D65,
    DngColor,
    write_linear_dng,
)

# Matrice colore di esempio (quella della Fujifilm X-T5, da LibRaw).
XT5_MATRIX = np.array([
    [1.1809, -0.5358, -0.1141],
    [-0.4248, 1.2164, 0.2343],
    [-0.0514, 0.1097, 0.5848],
])
NEUTRAL = (0.9096, 1.0, 0.3113)

# Da sRGB a XYZ: serve per ricalcolare la matrice nel formato interno di LibRaw.
SRGB_TO_XYZ = np.array([
    [0.412453, 0.357580, 0.180423],
    [0.212671, 0.715160, 0.072169],
    [0.019334, 0.119193, 0.950227],
])


@pytest.fixture
def written_dng(tmp_path):
    """Scrive un piccolo DNG di prova e restituisce (percorso, pixel originali)."""
    rng = np.random.default_rng(0)
    pixels = rng.uniform(0.05, 0.6, (60, 90, 3)).astype(np.float32)
    color = DngColor(XT5_MATRIX, ILLUMINANT_D65, NEUTRAL, baseline_exposure=0.5)
    path = tmp_path / "prova.dng"
    clipped = write_linear_dng(path, pixels, color)
    assert clipped == 0.0
    return path, pixels


def test_dng_tags(written_dng):
    path, _ = written_dng
    with tifffile.TiffFile(path) as tif:
        tags = tif.pages[0].tags
        assert tags["PhotometricInterpretation"].value == 34892  # LinearRaw
        # Lightroom cerca l'immagine principale tramite questo tag: deve esserci.
        assert "NewSubfileType" in tags and tags["NewSubfileType"].value == 0
        # Immagine divisa in strisce piccole, non un unico blocco gigante.
        assert tags["RowsPerStrip"].value == 32
        assert len(tags["StripOffsets"].value) > 1
        assert tags["SamplesPerPixel"].value == 3
        assert "ExtraSamples" not in tags  # nessun canale "extra" fasullo
        assert tags["UniqueCameraModel"].value == APP_CAMERA_NAME
        # Regola del progetto: mai il modello di una fotocamera digitale reale.
        assert "Make" not in tags and "Model" not in tags


def test_libraw_reads_same_pixels(written_dng):
    path, pixels = written_dng
    with rawpy.imread(str(path)) as raw:
        rgb = raw.postprocess(
            gamma=(1, 1), no_auto_bright=True, use_camera_wb=False,
            user_wb=[1, 1, 1, 1], output_color=rawpy.ColorSpace.raw,
            output_bps=16, adjust_maximum_thr=0.0,
        )
    back = rgb.astype(np.float64) / 65535
    # Differenza massima: mezzo gradino a 16 bit
    assert np.abs(back - pixels).max() < 1e-5


def test_libraw_reads_white_balance(written_dng):
    path, _ = written_dng
    with rawpy.imread(str(path)) as raw:
        r, g, b, _ = raw.camera_whitebalance
    # Il bilanciamento "come scattato" è l'inverso di AsShotNeutral.
    np.testing.assert_allclose([r / g, b / g], [1 / NEUTRAL[0], 1 / NEUTRAL[2]], rtol=1e-3)


def test_libraw_reads_color_matrix(written_dng):
    """LibRaw converte la ColorMatrix in una matrice "fotocamera -> sRGB":
    la ricalcoliamo a mano con lo stesso metodo e confrontiamo."""
    path, _ = written_dng
    with rawpy.imread(str(path)) as raw:
        libraw_matrix = np.array(raw.color_matrix)[:, :3]
    cam_rgb = XT5_MATRIX @ SRGB_TO_XYZ
    cam_rgb /= cam_rgb.sum(axis=1, keepdims=True)
    np.testing.assert_allclose(libraw_matrix, np.linalg.inv(cam_rgb), atol=1e-3)


def test_clipping_is_reported(tmp_path):
    pixels = np.full((10, 10, 3), 0.5, dtype=np.float32)
    pixels[0, 0] = 1.5  # un pixel troppo luminoso
    color = DngColor(XT5_MATRIX, ILLUMINANT_D65, NEUTRAL)
    clipped = write_linear_dng(tmp_path / "clip.dng", pixels, color)
    assert clipped == pytest.approx(1.0)  # 3 valori su 300 = 1%


def test_prophoto_white_is_neutral():
    """Il bianco D50 in ProPhoto deve essere (1, 1, 1)."""
    np.testing.assert_allclose(XYZ_D50_TO_PROPHOTO @ WHITE_D50, [1, 1, 1], atol=1e-4)


def test_balanced_grey_stays_grey():
    """Un grigio già bilanciato resta grigio in ProPhoto."""
    matrix = balanced_camera_to_prophoto(XT5_MATRIX)
    np.testing.assert_allclose(matrix @ np.ones(3), [1, 1, 1], atol=1e-9)
