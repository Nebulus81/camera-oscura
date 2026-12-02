"""Test della ricerca automatica della base (core/film_base_auto.py)."""

from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core.film_base import Region, sample_base
from camera_oscura.core.film_base_auto import (
    METHOD_BANDS,
    METHOD_BRIGHTEST,
    METHOD_NONE,
    WARN_NOT_FOUND,
    WARN_UNCERTAIN,
    find_base_auto,
)
from camera_oscura.core.raw_io import load_linear

TEST_RAW = Path(__file__).parent.parent / "test_data" / "sample_negative.RAF"

# Matrice della X-T5: il suo bianco (luce diurna) vale circa R 0.43, G 1, B 0.65.
XT5_MATRIX = np.array([
    [1.1809, -0.5358, -0.1141],
    [-0.4248, 1.2164, 0.2343],
    [-0.0514, 0.1097, 0.5848],
])
BASE = np.array([0.115, 0.110, 0.033], dtype=np.float32)  # arancione
LIGHT = np.array([0.43, 1.0, 0.65], dtype=np.float32) * 0.5  # luce diretta del pannello


def _strip(height=300, width=900, seed=0) -> np.ndarray:
    """Una striscia di pellicola finta: supporto nero sopra e sotto, base arancione,
    un fotogramma al centro con "ombre" più chiare della base (luce più forte al centro)."""
    rng = np.random.default_rng(seed)
    img = np.zeros((height, width, 3), dtype=np.float32) + 0.001  # supporto
    img[30:270] = BASE  # la pellicola
    # Fotogramma: densità varie, con macchie d'ombra 6% più chiare della base
    frame = rng.uniform(0.3, 0.9, (220, 700, 1)).astype(np.float32) * BASE
    frame[50:120, 100:300] = BASE * 1.06
    img[40:260, 100:800] = frame
    img *= rng.normal(1.0, 0.02, img.shape).astype(np.float32)  # un po' di rumore
    return img


def test_finds_gaps_between_frames():
    result = find_base_auto(_strip(), XT5_MATRIX)
    assert result.method == METHOD_BANDS
    assert result.warnings() == []
    # Il colore è quello della base vera, non quello delle ombre più chiare
    np.testing.assert_allclose(result.base.rgb, BASE, rtol=0.02)
    # Le zone trovate stanno fuori dal fotogramma (righe 40-260, colonne 100-800):
    # le strisce ai lati e i bordi sopra e sotto.
    for r in result.regions:
        outside_x = r.right <= 100 / 900 + 0.02 or r.left >= 800 / 900 - 0.02
        outside_y = r.bottom <= 40 / 300 + 0.02 or r.top >= 260 / 300 - 0.02
        assert outside_x or outside_y, r


def test_ignores_direct_light_through_holes():
    """I fori della pellicola sono più chiari della base ma bianchi, non arancioni."""
    img = _strip()
    img[60:90, 20:60] = LIGHT  # un "foro"
    img[200:230, 20:60] = LIGHT
    result = find_base_auto(img, XT5_MATRIX)
    np.testing.assert_allclose(result.base.rgb, BASE, rtol=0.02)


def test_falls_back_when_no_band():
    """Fotogramma ritagliato stretto: niente strisce, solo qualche zona di base."""
    img = _strip()[40:260, 100:800].copy()  # solo l'immagine
    result = find_base_auto(img, XT5_MATRIX)
    assert result.method == METHOD_BRIGHTEST
    assert WARN_UNCERTAIN in result.warnings()


def test_nothing_found_on_non_orange_image():
    grey = np.full((200, 300, 3), 0.2, dtype=np.float32) * np.array([0.43, 1.0, 0.65], np.float32)
    result = find_base_auto(grey, XT5_MATRIX)
    assert result.method == METHOD_NONE
    assert result.warnings() == [WARN_NOT_FOUND]


@pytest.mark.skipif(not TEST_RAW.exists(), reason="file di prova non presente")
def test_real_file_finds_both_gaps():
    image = load_linear(TEST_RAW, half_size=True)
    result = find_base_auto(image.pixels, image.info.xyz_to_camera)
    assert result.method == METHOD_BANDS
    assert result.warnings() == []
    # Trova la striscia di sinistra e quella di destra
    lefts = sorted(r.left for r in result.regions)
    assert lefts[0] < 0.08 and lefts[-1] > 0.85
    # Il colore concorda (entro il 3%) con il campione fatto a mano
    manual = sample_base(image.pixels, Region(0.03, 0.15, 0.07, 0.85))
    np.testing.assert_allclose(result.base.rgb, manual.rgb, rtol=0.03)


@pytest.mark.skipif(not TEST_RAW.exists(), reason="file di prova non presente")
def test_same_result_at_full_and_half_resolution():
    """A piena risoluzione i pixel sono più rumorosi: il risultato deve restare lo stesso."""
    half = load_linear(TEST_RAW, half_size=True)
    full = load_linear(TEST_RAW)
    a = find_base_auto(half.pixels, half.info.xyz_to_camera)
    b = find_base_auto(full.pixels, full.info.xyz_to_camera)
    assert a.method == b.method == METHOD_BANDS
    np.testing.assert_allclose(a.base.rgb, b.base.rgb, rtol=0.01)
