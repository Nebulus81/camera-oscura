"""I profili ICC scritti da noi (ProPhoto per i TIFF, compatibile Adobe RGB per i
JPEG da stampa). Si controllano con LittleCMS (in Pillow): il profilo si legge e porta i
colori dove li porta la nostra matematica (matrici di core/color.py)."""

import io

import numpy as np
import pytest
from PIL import Image, ImageCms

from camera_oscura.core.color import PROPHOTO_TO_SRGB, srgb_encode
from camera_oscura.core.export import icc
from camera_oscura.core.export.jpeg import srgb_icc

# Colori di prova in ProPhoto lineare (dentro sRGB, così il confronto non dipende dal taglio)
SAMPLES = np.array([
    [1.0, 1.0, 1.0], [0.18, 0.18, 0.18], [0.02, 0.02, 0.02],
    [0.30, 0.20, 0.12], [0.12, 0.16, 0.22], [0.25, 0.28, 0.12],
], dtype=np.float64)


def _through_lcms(profile_bytes: bytes, encoded: np.ndarray) -> np.ndarray:
    """Valori 8 bit nello spazio del profilo -> sRGB 8 bit, con LittleCMS."""
    source = ImageCms.ImageCmsProfile(io.BytesIO(profile_bytes))
    target = ImageCms.ImageCmsProfile(io.BytesIO(srgb_icc()))
    image = Image.fromarray(encoded.reshape(1, -1, 3).astype(np.uint8), "RGB")
    out = ImageCms.profileToProfile(image, source, target, renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC)
    return np.asarray(out, dtype=np.float64).reshape(-1, 3)


def _expected_srgb(prophoto: np.ndarray) -> np.ndarray:
    return srgb_encode(prophoto @ PROPHOTO_TO_SRGB.T) * 255


def test_prophoto_profile_matches_our_matrices():
    encoded = np.round(icc.encode(SAMPLES, icc.PROPHOTO_GAMMA) * 255)
    got = _through_lcms(icc.prophoto_icc(), encoded)
    # 8 bit in ingresso: errore di quantizzazione di un paio di livelli
    assert np.abs(got - _expected_srgb(SAMPLES)).max() <= 3


def test_adobe_rgb_profile_matches_our_matrices():
    adobe = SAMPLES @ icc.PROPHOTO_TO_ADOBE_RGB.T
    encoded = np.round(icc.encode(adobe, icc.ADOBE_RGB_GAMMA) * 255)
    got = _through_lcms(icc.adobe_rgb_icc(), encoded)
    assert np.abs(got - _expected_srgb(SAMPLES)).max() <= 3


@pytest.mark.parametrize("make, name", [(icc.prophoto_icc, "ProPhoto RGB"),
                                        (icc.adobe_rgb_icc, "Compatible with Adobe RGB (1998)")])
def test_profile_is_readable_and_named(make, name):
    data = make()
    assert len(data) % 4 == 0 and int.from_bytes(data[:4], "big") == len(data)
    profile = ImageCms.ImageCmsProfile(io.BytesIO(data))
    assert ImageCms.getProfileDescription(profile).strip() == name
    assert data == make()  # sempre gli stessi byte (nessuna data dell'orologio)


def test_white_and_black_stay_put():
    for gamma in (icc.PROPHOTO_GAMMA, icc.ADOBE_RGB_GAMMA):
        assert icc.encode(np.array([0.0, 1.0, 2.0, -1.0]), gamma).tolist() == [0.0, 1.0, 1.0, 0.0]
    assert icc.PROPHOTO_GAMMA == 461 / 256  # quello dei TIFF ProPhoto di Lightroom
