"""Test del campionamento della base pellicola (core/film_base.py)."""

from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core.film_base import (
    WARN_CLIPPED,
    WARN_NOT_UNIFORM,
    WARN_TOO_DARK,
    WARN_TOO_SMALL,
    Region,
    divide_by_base,
    sample_base,
)
from camera_oscura.core.raw_io import load_linear

TEST_RAW = Path(__file__).parent.parent / "test_data" / "sample_negative.RAF"
# Strisce di pellicola vuota tra i fotogrammi nel file di prova.
LEFT_GAP = Region(0.03, 0.15, 0.07, 0.85)
RIGHT_GAP = Region(0.88, 0.15, 0.895, 0.85)

ORANGE = (0.115, 0.110, 0.033)  # colore tipico della base (lineare, senza bilanciamento)


def _synthetic_negative(height=200, width=300) -> np.ndarray:
    """Un'immagine finta: tutta base arancione, con un "fotogramma" più scuro al centro."""
    img = np.empty((height, width, 3), dtype=np.float32)
    img[:] = ORANGE
    img[50:150, 80:220] = (0.04, 0.03, 0.01)
    return img


def test_region_rejects_invalid_values():
    with pytest.raises(ValueError):
        Region(0.5, 0.1, 0.4, 0.9)  # destra prima di sinistra
    with pytest.raises(ValueError):
        Region(0.0, 0.0, 1.2, 0.5)  # fuori dall'immagine


def test_sample_uniform_base():
    base = sample_base(_synthetic_negative(), Region(0.0, 0.0, 0.2, 1.0))
    np.testing.assert_allclose(base.rgb, ORANGE, rtol=1e-6)
    assert base.variation < 1e-6
    assert base.warnings() == []


def test_sample_ignores_dust():
    """Pochi pixel di polvere (scuri) nella zona non cambiano il risultato."""
    img = _synthetic_negative()
    img[10:13, 10:13] = 0.0  # un granello di polvere
    base = sample_base(img, Region(0.0, 0.0, 0.2, 1.0))
    np.testing.assert_allclose(base.rgb, ORANGE, rtol=1e-6)
    assert WARN_NOT_UNIFORM not in base.warnings()


def test_same_region_at_any_resolution():
    """Lo stesso rettangolo relativo dà lo stesso colore su anteprima e originale."""
    big = _synthetic_negative(400, 600)
    small = big[::2, ::2]
    region = Region(0.0, 0.0, 0.2, 1.0)
    assert sample_base(big, region).rgb == sample_base(small, region).rgb


def test_warnings():
    img = _synthetic_negative()
    # Zona a cavallo tra base e fotogramma: non uniforme
    assert WARN_NOT_UNIFORM in sample_base(img, Region(0.2, 0.2, 0.4, 0.5)).warnings()
    # Zona molto scura
    dark = np.full((50, 50, 3), 0.005, dtype=np.float32)
    assert WARN_TOO_DARK in sample_base(dark, Region(0, 0, 1, 1)).warnings()
    # Zona satura
    bright = np.full((50, 50, 3), 1.0, dtype=np.float32)
    assert WARN_CLIPPED in sample_base(bright, Region(0, 0, 1, 1)).warnings()
    # Zona minuscola
    assert WARN_TOO_SMALL in sample_base(img, Region(0, 0, 0.01, 0.01)).warnings()


def test_divide_makes_base_white_and_keeps_values_above_one():
    img = _synthetic_negative()
    img[0, 0] = (0.2, 0.2, 0.2)  # più chiaro della base (es. foro della pellicola)
    base = sample_base(img, Region(0.0, 0.0, 0.2, 1.0))
    out = divide_by_base(img, base)
    np.testing.assert_allclose(out[100, 10], (1, 1, 1), rtol=1e-6)  # base -> bianco neutro
    assert out[0, 0, 2] > 1.0  # non tagliato
    assert out.dtype == np.float32


@pytest.mark.skipif(not TEST_RAW.exists(), reason="file di prova non presente")
def test_real_film_base_is_orange_and_uniform():
    pixels = load_linear(TEST_RAW, half_size=True).pixels
    left = sample_base(pixels, LEFT_GAP)
    right = sample_base(pixels, RIGHT_GAP)
    for base in (left, right):
        r, g, b = base.rgb
        assert b < g and b < r  # arancione: poco blu
        assert base.warnings() == []
    # Le due strisce sono simili (la piccola differenza è la luce non uniforme)
    np.testing.assert_allclose(left.rgb, right.rgb, rtol=0.05)
    # Dopo la divisione la striscia vale circa (1, 1, 1)
    divided = divide_by_base(pixels, left)
    np.testing.assert_allclose(sample_base(divided, LEFT_GAP).rgb, (1, 1, 1), rtol=1e-3)
