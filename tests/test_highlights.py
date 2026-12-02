"""Spalla delle luci come Lightroom (solo anteprima/JPEG/TIFF), JPEG con profilo
sRGB, stima delle luci in due numeri. Dati sintetici, nessun file di prova."""

import numpy as np
import pytest
from PIL import Image, ImageCms

from camera_oscura.core.export.jpeg import save_srgb_jpeg, srgb_icc
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.highlight_shoulder import SHOULDER_STOPS, compress
from camera_oscura.core.inversion import Levels
from camera_oscura.core.render import (
    DEST_DNG,
    DEST_PREVIEW,
    Converted,
    Settings,
    develop,
    highlight_stats,
)
from camera_oscura.core.rendering_profiles import default_rendering_profile

NEUTRO = default_rendering_profile()


# ---------------------------------------------------------------------------
# La spalla
# ---------------------------------------------------------------------------
def test_shoulder_does_nothing_below_the_knee():
    x = np.float32(2.0) ** np.linspace(-12, SHOULDER_STOPS[0, 0], 200).astype(np.float32)
    np.testing.assert_array_equal(compress(x), x)


def test_shoulder_passes_through_the_measured_points():
    """I punti misurati sulla tavola in Lightroom (stop rispetto al bianco)."""
    x = np.exp2(SHOULDER_STOPS[:, 0]).astype(np.float32)
    np.testing.assert_allclose(np.log2(compress(x)), SHOULDER_STOPS[:, 1], atol=1e-4)


def test_shoulder_is_monotone_and_ends_at_white():
    x = np.linspace(0.0, 6.0, 20001, dtype=np.float32)
    y = compress(x)
    assert np.all(np.diff(y) >= 0)
    assert y.max() == 1.0 and np.all(y[x >= 2.0**1.543] == 1.0)
    assert y[np.searchsorted(x, 1.0)] == pytest.approx(2.0**-0.502, abs=1e-3)  # bianco -> 0,707


def test_preview_keeps_detail_above_white():
    """Con la spalla, luci diverse sopra il bianco restano diverse (non tutte bianche);
    il metodo di riferimento DNG (senza spalla) le taglia tutte a 1."""
    image = np.array([[[1.2, 1.1, 1.0], [2.0, 1.8, 1.6]]], dtype=np.float32)
    clipped = NEUTRO.apply(image)
    shouldered = NEUTRO.apply(image, highlights=compress)
    assert np.all(clipped == 1.0)
    assert shouldered.max() < 1.0 and shouldered[0, 1, 0] > shouldered[0, 0, 0]
    assert shouldered[0, 0, 0] > shouldered[0, 0, 2]  # resta un po' di colore


def test_shoulder_is_preview_only():
    """Nel DNG i pixel restano quelli della conversione; la spalla è solo nei pixel."""
    pixels = np.full((2, 2, 3), 0.9, dtype=np.float32)
    settings = Settings(builtin_profiles()["generic-c41"])
    assert develop(pixels, settings, DEST_DNG, 1.5).pixels is pixels
    preview = develop(pixels, settings, DEST_PREVIEW, 1.5).pixels
    expected = NEUTRO.apply(pixels * np.float32(2.0**1.5), highlights=compress)
    np.testing.assert_array_equal(preview, expected)
    assert preview.max() < 1.0  # 0,9 × 2^1,5 = 2,5: dentro la spalla, non tagliato


# ---------------------------------------------------------------------------
# La spalla con il cursore Esposizione mosso
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("ev", [-5.0, -1.0, 0.5, 1.0, 5.0])
def test_shoulder_follows_the_exposure_slider(ev):
    """Nell'anteprima il cursore Esposizione viene PRIMA della spalla: muoverlo equivale
    a spostare l'esposizione di base, e la spalla agisce sul risultato."""
    pixels = (np.float32(2.0) ** np.linspace(-8, 1, 64, dtype=np.float32)).reshape(4, 16, 1)
    pixels = np.repeat(pixels, 3, axis=2) * np.array([1.0, 0.9, 0.7], dtype=np.float32)
    settings = Settings(builtin_profiles()["generic-c41"], adjustments={"exposure": ev})
    moved = develop(pixels, settings, DEST_PREVIEW, 1.5).pixels
    same = develop(pixels, Settings(builtin_profiles()["generic-c41"]), DEST_PREVIEW, 1.5 + ev).pixels
    np.testing.assert_allclose(moved, same, atol=2e-6)
    assert np.isfinite(moved).all() and moved.min() >= 0.0 and moved.max() <= 1.0


def test_shoulder_with_exposure_keeps_tones_in_order():
    """Con l'Esposizione da -5 a +5 un tono più chiaro resta più chiaro (nessuna inversione
    nelle luci) e il DNG non cambia."""
    grey = np.float32(2.0) ** np.linspace(-10, 0.5, 400, dtype=np.float32)
    pixels = np.repeat(grey.reshape(1, -1, 1), 3, axis=2)
    film = builtin_profiles()["generic-c41"]
    for ev in (-5.0, -2.0, 0.0, 2.0, 5.0):
        settings = Settings(film, adjustments={"exposure": ev})
        out = develop(pixels, settings, DEST_PREVIEW, 1.5).pixels[0, :, 1]
        assert np.all(np.diff(out) >= -1e-7), ev
        assert develop(pixels, settings, DEST_DNG, 1.5).pixels is pixels


# ---------------------------------------------------------------------------
# JPEG con profilo sRGB
# ---------------------------------------------------------------------------
def test_jpeg_has_srgb_profile(tmp_path):
    path = tmp_path / "prova.jpg"
    save_srgb_jpeg(Image.new("RGB", (8, 8), (200, 120, 40)), path)
    with Image.open(path) as image:
        icc = image.info.get("icc_profile")
    assert icc == srgb_icc()
    profile = ImageCms.ImageCmsProfile(ImageCms.core.profile_frombytes(icc))
    assert "sRGB" in ImageCms.getProfileDescription(profile)


# ---------------------------------------------------------------------------
# Stima delle luci in due numeri
# ---------------------------------------------------------------------------
def test_highlight_stats():
    """Le luci oltre il bianco (1,4) entrano nel file con 1 stop di margine;
    perso resta solo ciò che supera anche il margine (qui niente)."""
    pixels = np.full((10, 10, 3), 0.1, dtype=np.float32)
    pixels[0, :5] = (0.5, 0.4, 0.3)  # 5%: sopra il bianco con +1,5 stop (0,5 × 2,83), nel file
    pixels[1, :2] = (1.4, 1.0, 0.8)  # 2%: oltre il bianco della conversione: margine di 1 stop
    levels = Levels(black=(0.0, 0.0, 0.0), white=(1.0, 1.0, 1.0))
    stats = highlight_stats(Converted(pixels, levels, baseline_exposure=1.5))
    assert stats.headroom_stops == 1
    assert stats.recoverable_percent == pytest.approx(7.0)
    assert stats.lost_percent == 0.0
    none = highlight_stats(Converted(pixels, levels, baseline_exposure=0.0))
    assert none.recoverable_percent == pytest.approx(2.0) and none.lost_percent == 0.0
