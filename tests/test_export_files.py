"""I file TIFF 16 bit (ProPhoto, nessuna nitidezza) e JPEG (sRGB o Adobe RGB,
nitidezza leggera nostra, profilo sempre incorporato, lato lungo a scelta)."""

import numpy as np
import pytest
import tifffile
from PIL import Image

from camera_oscura.core.export import icc
from camera_oscura.core.export.defaults import Sharpening, builtin_export_defaults
from camera_oscura.core.export.files import (
    ERR_BAD_LONG_SIDE,
    ExportError,
    resize_long_side,
    write_jpeg,
    write_tiff,
)
from camera_oscura.core.export.jpeg import srgb_icc


def _gradient(h=60, w=90):
    """Positivo ProPhoto lineare 0..1 con un po' di colore."""
    y, x = np.mgrid[0:h, 0:w]
    r = x / (w - 1)
    return np.stack([r, 0.6 * r + 0.2 * y / (h - 1), 0.3 * r], axis=2).astype(np.float32)


def _edge(h=40, w=80, low=0.05, high=0.4):
    img = np.full((h, w, 3), low, dtype=np.float32)
    img[:, w // 2:] = high
    return img


def test_tiff_is_16_bit_prophoto_and_round_trips(tmp_path):
    pixels = _gradient()
    path = tmp_path / "f.tif"
    write_tiff(path, pixels)
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        data = page.asarray()
        assert page.tags[34675].value == icc.prophoto_icc()
    assert data.dtype == np.uint16 and data.shape == pixels.shape
    back = np.power(data / 65535.0, icc.PROPHOTO_GAMMA)
    assert np.abs(back - pixels).max() < 2e-4


def test_tiff_has_no_sharpening(tmp_path):
    pixels = _edge()
    path = tmp_path / "e.tif"
    write_tiff(path, pixels)
    back = np.power(tifffile.imread(path) / 65535.0, icc.PROPHOTO_GAMMA)
    # Nessun alone ai lati del bordo: i valori restano quelli di partenza
    assert np.abs(back - pixels).max() < 2e-4


@pytest.mark.parametrize("space, profile", [("srgb", srgb_icc), ("adobe_rgb", icc.adobe_rgb_icc)])
def test_jpeg_embeds_its_profile(tmp_path, space, profile):
    path = tmp_path / f"{space}.jpg"
    write_jpeg(path, _gradient(), quality=90, color_space=space)
    with Image.open(path) as image:
        assert image.info["icc_profile"] == profile()
        assert image.size == (90, 60)


def test_jpeg_is_sharpened_but_tiff_is_not(tmp_path):
    pixels = _edge()
    soft, sharp = tmp_path / "soft.jpg", tmp_path / "sharp.jpg"
    write_jpeg(soft, pixels, quality=100, sharpening=Sharpening(radius_px=0.8, amount=0.0))
    write_jpeg(sharp, pixels, quality=100)  # nitidezza di partenza (dati)
    assert builtin_export_defaults().jpeg_sharpening.amount > 0
    a = np.asarray(Image.open(soft), dtype=np.float64)
    b = np.asarray(Image.open(sharp), dtype=np.float64)
    row = 20
    # La nitidezza aumenta il salto ai due lati del bordo, lontano dal bordo non cambia nulla
    # (il bordo è tra le colonne 39 e 40)
    assert b[row, 40, 1] > a[row, 40, 1] + 3 and b[row, 39, 1] < a[row, 39, 1] - 3
    assert np.abs(b[:, :30] - a[:, :30]).max() <= 1 and np.abs(b[:, 52:] - a[:, 52:]).max() <= 1


def test_long_side_resizes_without_enlarging():
    pixels = _gradient(600, 900)
    assert resize_long_side(pixels, None).shape == (600, 900, 3)
    assert resize_long_side(pixels, 300).shape == (200, 300, 3)
    assert resize_long_side(pixels, 2160).shape == (600, 900, 3)  # mai ingrandire
    small = resize_long_side(pixels, 450)
    assert abs(small.mean() - pixels.mean()) < 1e-3  # media dei blocchi, luce conservata
    with pytest.raises(ExportError) as error:
        resize_long_side(pixels, 0)
    assert error.value.code == ERR_BAD_LONG_SIDE


def test_jpeg_long_side(tmp_path):
    path = tmp_path / "small.jpg"
    write_jpeg(path, _gradient(600, 900), quality=80, long_side=300)
    with Image.open(path) as image:
        assert image.size == (300, 200)


def test_unknown_color_space_is_refused(tmp_path):
    with pytest.raises(ExportError):
        write_jpeg(tmp_path / "x.jpg", _gradient(), quality=80, color_space="prophoto")
