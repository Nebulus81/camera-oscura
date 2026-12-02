"""Test del campo piatto (core/flat_field.py).

Prima su immagini finte (luce che cala verso i bordi, polvere, zone buie), poi sui
campi piatti veri di una scansione di prova (saltati se i file mancano).
"""

from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core.flat_field import (
    MIN_SHAPE,
    WARN_CLIPPED,
    WARN_SMALL_LIT_AREA,
    WARN_TOO_DARK,
    apply_flat_field,
    build_flat_field,
    load_flat_field,
)
from camera_oscura.core.raw_io import load_linear

ROLL = Path(__file__).parent.parent / "test_data" / "roll"
SESSION_2 = ROLL / "session_b"
SESSION_3 = ROLL / "session_c"
FLAT_2 = SESSION_2 / "scan_09.CR3"
FLAT_3 = SESSION_3 / "scan_14.CR3"
PURE_BASE = SESSION_3 / "scan_20.CR3"  # coda d'inizio rullino: solo base

LIGHT = np.array([0.5, 1.0, 0.7], dtype=np.float32)  # colore del pannello (verdastro, come in una fotocamera vera)


def _falloff(height: int, width: int) -> np.ndarray:
    """Luce che cala verso i bordi (fino a circa -1 stop negli angoli), un po' diversa
    per canale, come sul pannello vero."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    r2 = ((x / width - 0.5) / 0.5) ** 2 + ((y / height - 0.5) / 0.5) ** 2
    shape = np.stack([1 - 0.25 * r2, 1 - 0.27 * r2, 1 - 0.22 * r2], axis=2)
    return shape.astype(np.float32)


def _flat(height=400, width=600, level=0.5, seed=0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = _falloff(height, width) * LIGHT * level
    img *= rng.normal(1.0, 0.01, img.shape).astype(np.float32)  # rumore
    return img


def test_flat_corrected_with_itself_is_uniform():
    flat = _flat()
    corrected = apply_flat_field(flat, build_flat_field(flat))
    green = corrected[20:-20, 20:-20, 1]
    # Uniforme entro l'1% (resta solo il rumore, che la forma smussata non copia)
    assert np.percentile(green, 99) / np.percentile(green, 1) < 1.05
    assert abs(np.median(green[:50, :50]) / np.median(green[175:225, 275:325]) - 1) < 0.01


def test_exposure_of_the_flat_does_not_matter():
    """Campo piatto a 1/40 e fotogramma a 1/6: conta solo la forma."""
    film = np.array([0.4, 0.3, 0.1], dtype=np.float32)  # pellicola arancione uniforme
    scan = _falloff(400, 600) * LIGHT * film * 2.5
    dim = build_flat_field(_flat(level=0.1, seed=1))
    bright = build_flat_field(_flat(level=0.6, seed=2))
    a = apply_flat_field(scan, dim)
    b = apply_flat_field(scan, bright)
    np.testing.assert_allclose(a, b, rtol=0.01)
    # Il colore al centro resta quello della scansione (la forma vale 1 al centro)
    center = scan[195:205, 295:305].reshape(-1, 3).mean(axis=0)
    np.testing.assert_allclose(a[195:205, 295:305].reshape(-1, 3).mean(axis=0), center, rtol=0.01)
    # E gli angoli tornano come il centro, canale per canale
    np.testing.assert_allclose(a[5:15, 5:15].reshape(-1, 3).mean(axis=0), center, rtol=0.02)


def test_dust_on_the_flat_is_not_copied():
    """Un granello di polvere sul campo piatto non deve lasciare una macchia chiara
    nella scansione corretta."""
    flat = _flat()
    flat[200:204, 300:304] *= 0.3  # granello scuro di 4x4 pixel
    clean_scan = _flat(seed=3)
    corrected = apply_flat_field(clean_scan, build_flat_field(flat))
    spot = corrected[200:204, 300:304, 1].mean()
    around = corrected[190:214, 290:314, 1].mean()
    assert abs(spot / around - 1) < 0.02


def test_dark_border_is_not_amplified_without_limit():
    """Il corpo del supporto, buio sul campo piatto: la correzione si ferma a 1/MIN_SHAPE."""
    flat = _flat()
    flat[:, :40] = 0.001  # bordo buio a sinistra
    shape = build_flat_field(flat)
    assert shape.shape.min() >= MIN_SHAPE - 1e-6
    assert shape.shape.max() <= 1.0 + 1e-6
    scan = np.full_like(flat, 0.01)
    corrected = apply_flat_field(scan, shape)
    assert corrected.max() <= 0.01 / MIN_SHAPE * 1.0001


def test_saturated_pixels_stay_saturated():
    """La forma non supera mai 1: un pixel saturo resta >= 1 dopo la correzione."""
    flat = _flat()
    scan = _flat(seed=4)
    scan[100:110, 100:110] = 1.0
    scan[195:205, 295:305] = 1.0  # al centro, dove la forma vale circa 1
    corrected = apply_flat_field(scan, build_flat_field(flat))
    assert corrected[100:110, 100:110].min() >= 1.0
    assert corrected[195:205, 295:305].min() >= 1.0 - 1e-6


def test_same_correction_at_any_resolution():
    """La forma vale in coordinate relative: anteprima e originale ricevono la stessa correzione."""
    flat = build_flat_field(_flat(400, 600))
    big = np.ones((800, 1200, 3), dtype=np.float32)
    small = np.ones((200, 300, 3), dtype=np.float32)
    a = apply_flat_field(big, flat)[::4, ::4]
    b = apply_flat_field(small, flat)
    np.testing.assert_allclose(a, b, rtol=0.01)


def test_wrong_aspect_is_refused():
    flat = build_flat_field(_flat(400, 600))
    with pytest.raises(ValueError):
        apply_flat_field(np.ones((600, 400, 3), dtype=np.float32), flat)  # scansione in verticale


def test_warnings():
    assert build_flat_field(_flat()).warnings() == []
    assert WARN_TOO_DARK in build_flat_field(_flat(level=0.02)).warnings()
    clipped = _flat(level=2.0)
    assert WARN_CLIPPED in build_flat_field(np.minimum(clipped, 1.0)).warnings()
    small_light = _flat()
    small_light[:, :400] = 0.0  # solo un terzo illuminato
    assert WARN_SMALL_LIT_AREA in build_flat_field(small_light).warnings()


# --- File veri del rullino ---------------------------------------------------

needs_roll = pytest.mark.skipif(not FLAT_2.exists(), reason="scansioni del rullino non presenti")


@needs_roll
def test_real_flat_corrected_with_itself_is_uniform():
    """scan_09: senza correzione gli angoli del fotogramma ricevono
    0,5 stop di luce in meno del centro; dopo la correzione la zona illuminata è
    uniforme entro l'1%."""
    pixels = load_linear(FLAT_2, half_size=True).pixels
    flat = load_flat_field(FLAT_2)
    assert flat.warnings() == []
    corrected = apply_flat_field(pixels, flat)
    h, w, _ = corrected.shape
    green = corrected[int(0.05 * h) : int(0.95 * h), int(0.05 * w) : int(0.93 * w), 1]
    grid = green[: green.shape[0] // 8 * 8, : green.shape[1] // 12 * 12]
    grid = grid.reshape(8, green.shape[0] // 8, 12, green.shape[1] // 12).mean(axis=(1, 3))
    assert grid.max() / grid.min() < 1.01


@needs_roll
def test_pure_base_is_more_uniform():
    """scan_20 è solo base (coda del rullino): dopo la correzione la base varia molto
    meno (senza correzione circa 0,2 stop tra centro e bordi, con la correzione meno di 0,07)."""
    image = load_linear(PURE_BASE, half_size=True)
    corrected = apply_flat_field(image.pixels, load_flat_field(FLAT_3))

    def spread(pixels):
        h, w, _ = pixels.shape
        # Zona di sola base: a destra del centro, lontano dalla fascia velata e dai fori
        zone = pixels[int(0.25 * h) : int(0.75 * h), int(0.35 * w) : int(0.75 * w), 1]
        rows, cols = zone.shape[0] // 6, zone.shape[1] // 6
        grid = np.median(zone[: rows * 6, : cols * 6].reshape(6, rows, 6, cols).transpose(0, 2, 1, 3).reshape(6, 6, -1), axis=2)
        return float(np.log2(grid.max() / grid.min()))

    before, after = spread(image.pixels), spread(corrected)
    assert before > 0.15
    assert after < 0.07
