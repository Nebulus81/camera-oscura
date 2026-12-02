"""Test dell'istogramma (core/histogram.py)."""

import numpy as np

from camera_oscura.core.histogram import MAX_PIXELS, compute_histogram


def test_grey_falls_in_one_bin():
    grey = np.full((10, 10, 3), 0.18, dtype=np.float32)
    hist = compute_histogram(grey)
    # 0,18 lineare = circa 46% a schermo (curva sRGB) -> livello 118 su 256
    for counts in (hist.red, hist.green, hist.blue, hist.luminance):
        assert counts.sum() == 100
        assert np.argmax(counts) == 118 and counts.max() == 100
    assert hist.highlights_clipped == 0 and hist.shadows_clipped == 0


def test_clipping_warnings():
    image = np.zeros((10, 10, 3), dtype=np.float32)  # tutto nero
    image[:2] = 1.5  # 20% oltre il bianco
    hist = compute_histogram(image)
    assert abs(hist.highlights_clipped - 0.2) < 1e-9
    assert abs(hist.shadows_clipped - 0.8) < 1e-9


def test_large_images_are_sampled():
    big = np.random.default_rng(0).uniform(0, 1, (2000, 1500, 3)).astype(np.float32)
    hist = compute_histogram(big, bins=64)
    assert hist.bins == 64
    assert 0 < hist.red.sum() <= MAX_PIXELS
