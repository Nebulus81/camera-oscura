"""Test della lettura lineare dei RAW (core/raw_io.py).

Usano un file di prova: se manca, vengono saltati.
L'idea centrale: l'immagine che otteniamo deve corrispondere ai dati grezzi
del sensore, senza curve, senza bilanciamento del bianco e senza clipping.
"""

from pathlib import Path

import numpy as np
import pytest
import rawpy

from camera_oscura.core.raw_io import load_linear, read_info

TEST_RAW = Path(__file__).parent.parent / "test_data" / "sample_negative.RAF"

pytestmark = pytest.mark.skipif(not TEST_RAW.exists(), reason="file di prova non presente")


def _channel_means(pixels: np.ndarray) -> np.ndarray:
    """Media di R, G, B. In float64: con milioni di pixel il float32
    accumula errori di arrotondamento e darebbe una media sbagliata."""
    return pixels.reshape(-1, 3).mean(axis=0, dtype=np.float64)


def _expected_means_from_sensor(path: Path) -> np.ndarray:
    """Calcola a mano, dai dati grezzi del sensore, la media attesa di R, G, B:
    valore grezzo meno il nero, diviso per l'intervallo nero-saturazione."""
    with rawpy.imread(str(path)) as raw:
        data = raw.raw_image_visible.astype(np.float64)
        colors = raw.raw_colors_visible
        means = []
        for c in range(3):  # 0 = R, 1 = G, 2 = B
            black = raw.black_level_per_channel[c]
            values = (data[colors == c] - black) / (raw.white_level - black)
            means.append(np.clip(values, 0, None).mean())
        return np.array(means)


@pytest.fixture(scope="module")
def half_image():
    """Immagine a metà risoluzione, caricata una volta sola per tutti i test."""
    return load_linear(TEST_RAW, half_size=True)


def test_info_reads_camera_data():
    info = read_info(TEST_RAW)
    assert info.sensor == "xtrans"  # Fujifilm X-T5
    assert info.white_level > max(info.black_level)
    assert info.xyz_to_camera.shape == (3, 3)
    assert np.abs(info.xyz_to_camera).sum() > 0  # la matrice colore c'è davvero
    assert info.as_shot_wb[1] == 1.0  # verde normalizzato a 1


def test_image_shape_and_type(half_image):
    p = half_image.pixels
    assert p.ndim == 3 and p.shape[2] == 3
    assert p.dtype == np.float32
    # metà risoluzione = circa metà dei lati del sensore
    assert abs(p.shape[1] - half_image.info.width / 2) <= 2


def test_values_in_range_and_not_clipped(half_image):
    p = half_image.pixels
    assert p.min() >= 0.0
    assert p.max() <= 1.0
    # questo file è ben lontano dalla saturazione: nessun pixel deve arrivare a 1
    assert (p >= 1.0).sum() == 0


def test_linear_no_white_balance(half_image):
    """Le medie per canale coincidono con quelle calcolate dal sensore:
    vuol dire niente curve e niente bilanciamento del bianco (tolleranza 2%)."""
    got = _channel_means(half_image.pixels)
    expected = _expected_means_from_sensor(TEST_RAW)
    np.testing.assert_allclose(got, expected, rtol=0.02)


def test_full_size_matches_sensor():
    """Stesso controllo a piena risoluzione (quella usata per l'export)."""
    full = load_linear(TEST_RAW)
    assert full.pixels.shape[:2] == (full.info.height, full.info.width)
    got = _channel_means(full.pixels)
    expected = _expected_means_from_sensor(TEST_RAW)
    np.testing.assert_allclose(got, expected, rtol=0.02)
