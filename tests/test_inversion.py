"""Test dell'inversione (core/inversion.py).

Il test principale costruisce un negativo "finto" a partire da una scena di
cui conosciamo la luce esatta, e controlla che l'inversione la ritrovi.
"""

from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core.color import PROPHOTO_TO_SRGB, srgb_encode
from camera_oscura.core.film_base import Region, divide_by_base, sample_base
from camera_oscura.core.inversion import MAX_OVER_WHITE, Levels, auto_levels, invert, to_density
from camera_oscura.core.raw_io import load_linear

TEST_RAW = Path(__file__).parent.parent / "test_data" / "sample_negative.RAF"
WHOLE = Region(0.0, 0.0, 1.0, 1.0)


def _scene() -> np.ndarray:
    """Una scena con luce nota: una scala di grigi (sinistra) e dei colori (destra).
    Luce da 0.01 a 1 = circa 6,6 stop di escursione."""
    ramp = np.geomspace(0.01, 1.0, 64, dtype=np.float32)
    grey = np.stack([ramp, ramp, ramp], axis=-1)  # 64 x 3
    colors = np.stack([ramp, ramp[::-1], np.sqrt(ramp)], axis=-1)  # 64 x 3, colorati
    return np.stack([grey, colors], axis=1)  # 64 x 2 x 3


def _negative_of(scene: np.ndarray, gammas, base) -> np.ndarray:
    """Simula la pellicola: densità = gamma × log10(luce), poi la maschera arancione."""
    gammas = np.array(gammas, dtype=np.float32)
    density = gammas * np.log10(scene / scene.min())  # 0 nelle ombre più scure
    return (np.array(base, dtype=np.float32) * 10.0 ** (-density)).astype(np.float32)


def test_density_scale():
    t = np.array([[[1.0, 0.1, 0.01]]], dtype=np.float32)
    np.testing.assert_allclose(to_density(t), [[[0.0, 1.0, 2.0]]], atol=1e-6)


def test_levels_must_be_ordered():
    with pytest.raises(ValueError):
        Levels(black=(0.5, 0.0, 0.0), white=(0.4, 1.0, 1.0))


def test_inversion_recovers_the_scene():
    """Con contrasti diversi per canale e base arancione, ritroviamo la luce della scena
    (normalizzata: ombra più scura = 0, luce più forte = 1)."""
    scene = _scene()
    gammas = (0.55, 0.60, 0.65)  # ogni strato della pellicola ha il suo contrasto
    negative = _negative_of(scene, gammas, base=(0.115, 0.110, 0.033))
    base = sample_base(negative[:1, :1], WHOLE)  # pixel più chiaro = base (ombra più scura)
    divided = divide_by_base(negative, base)

    levels = auto_levels(divided, WHOLE, black_percentile=0, white_percentile=100)
    positive = invert(divided, levels, film_gamma=float(np.mean(gammas)))

    expected = (scene - scene.min()) / (scene.max() - scene.min())
    # La scala di grigi esce perfettamente neutra e lineare
    np.testing.assert_allclose(positive[:, 0], expected[:, 0], atol=1e-4)
    # e anche i colori tornano quelli della scena
    np.testing.assert_allclose(positive, expected, atol=1e-4)


def test_grey_stays_neutral():
    scene = _scene()
    negative = _negative_of(scene, (0.55, 0.60, 0.65), base=(0.115, 0.110, 0.033))
    divided = divide_by_base(negative, sample_base(negative[:1, :1], WHOLE))
    levels = auto_levels(divided, Region(0.0, 0.0, 0.5, 1.0), 0, 100)  # solo la colonna dei grigi
    grey = invert(divided, levels)[:, 0]
    np.testing.assert_allclose(grey[:, 0], grey[:, 1], atol=1e-5)
    np.testing.assert_allclose(grey[:, 1], grey[:, 2], atol=1e-5)


def test_denser_negative_gives_brighter_positive_and_no_clipping():
    divided = np.array([[[1.0, 1.0, 1.0], [0.3, 0.3, 0.3], [0.1, 0.1, 0.1], [0.05, 0.05, 0.05]]],
                       dtype=np.float32)
    levels = Levels(black=(0.0, 0.0, 0.0), white=(1.0, 1.0, 1.0))  # bianco a densità 1 (= 0.1)
    out = invert(divided, levels)[0, :, 1]
    assert out[0] == pytest.approx(0.0, abs=1e-6)  # base = nero
    assert out[2] == pytest.approx(1.0, abs=1e-5)  # punto di bianco = 1
    assert out[0] < out[1] < out[2] < out[3]  # più denso = più chiaro
    assert out[3] > 1.0  # oltre il bianco: NON tagliato


def test_opaque_speck_stays_bounded():
    """Un punto nero della scansione (polvere, o 0 dopo il ricampionamento) diventa
    molto chiaro ma resta entro il tetto: 16 volte il bianco, non 10^10."""
    divided = np.array([[[1.0] * 3, [0.1] * 3, [0.05] * 3, [0.0] * 3]], dtype=np.float32)
    levels = Levels(black=(0.0, 0.0, 0.0), white=(1.0, 1.0, 1.0))
    out = invert(divided, levels)[0, :, 1]
    assert out[1] == pytest.approx(1.0, abs=1e-5)  # il bianco non cambia
    assert 1.0 < out[2] <= MAX_OVER_WHITE * 1.0001  # sopra il bianco, non tagliato a 1
    assert out[3] == pytest.approx(MAX_OVER_WHITE, rel=1e-4)  # il pixel nero si ferma al tetto
    assert np.isfinite(out).all()


def test_prophoto_to_srgb_keeps_white():
    np.testing.assert_allclose(PROPHOTO_TO_SRGB @ np.ones(3), [1, 1, 1], atol=1e-3)
    assert srgb_encode(np.array([0.0, 0.18, 1.0, 2.0])).tolist() == pytest.approx(
        [0.0, 0.4613, 1.0, 1.0], abs=1e-3
    )


@pytest.mark.skipif(not TEST_RAW.exists(), reason="file di prova non presente")
def test_real_negative_inversion():
    pixels = load_linear(TEST_RAW, half_size=True).pixels
    divided = divide_by_base(pixels, sample_base(pixels, Region(0.03, 0.15, 0.07, 0.85)))
    frame = Region(0.09, 0.10, 0.87, 0.88)
    levels = auto_levels(divided, frame)
    positive = invert(divided, levels)
    inside = frame.crop(positive).reshape(-1, 3)[::7]
    # Dentro il fotogramma: quasi tutto tra 0 e 1, come chiesto ai punti automatici
    assert np.mean((inside >= -0.01) & (inside <= 1.01)) > 0.99
    # In ogni canale le ombre arrivano a 0 e le luci a 1: estremi neutri.
    # (Le medie dei canali invece possono differire: questa foto è piena di rossi.)
    low = np.percentile(inside, 0.1, axis=0)
    high = np.percentile(inside, 99.9, axis=0)
    np.testing.assert_allclose(low, 0.0, atol=0.02)
    np.testing.assert_allclose(high, 1.0, atol=0.05)
