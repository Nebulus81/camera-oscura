"""Test di core/white_balance.py: temperatura e tinta con il modello del formato DNG.

Valori noti usati come riferimento:
- luce D65 (x 0,3127, y 0,3290): temperatura correlata 6504 K, un po' sopra la curva
  del corpo nero (Lightroom: circa +10 di tinta, come tutte le luci del giorno);
- illuminante A (lampadina, x 0,44757, y 0,40745): 2856 K, praticamente sulla curva;
- la curva del corpo nero calcolata con una formula indipendente (Kim et al.): tinta 0.
"""

import numpy as np
import pytest

from camera_oscura.core import adjustments
from camera_oscura.core.color import (
    PROPHOTO_TO_XYZ_D50,
    WHITE_D50,
    XYZ_D50_TO_PROPHOTO,
    bradford_adaptation,
    planckian_xy,
    xy_to_xyz,
)
from camera_oscura.core.white_balance import (
    AS_SHOT_KELVIN,
    AS_SHOT_TINT,
    DEFAULT_KELVIN,
    DEFAULT_TINT,
    MAX_KELVIN,
    MAX_TINT,
    MIN_KELVIN,
    MIN_NEUTRAL,
    light_xyz,
    neutral_from_temperature_tint,
    temperature_tint_from_neutral,
    temperature_tint_to_xy,
    white_balance_matrix,
    xy_to_temperature_tint,
)

# La matrice di una fotocamera vera (Fujifilm X-T5): il modello deve valere per
# qualunque ColorMatrix1, non solo per la nostra (XYZ -> ProPhoto).
XT5 = np.array([
    [1.1809, -0.5358, -0.1141],
    [-0.4248, 1.2164, 0.2343],
    [-0.0514, 0.1097, 0.5848],
])

KELVINS = np.geomspace(MIN_KELVIN, MAX_KELVIN, 120)
TINTS = np.linspace(-MAX_TINT, MAX_TINT, 31)


# ---------------------------------------------------------------------------
# Kelvin e tinta <-> colore della luce
# ---------------------------------------------------------------------------
def test_known_lights():
    kelvin, tint = xy_to_temperature_tint(0.3127, 0.3290)  # D65
    assert abs(kelvin - 6504) < 5 and 9 < tint < 11
    kelvin, tint = xy_to_temperature_tint(0.44757, 0.40745)  # illuminante A
    assert abs(kelvin - 2856) < 5 and abs(tint) < 0.5


def test_black_body_has_no_tint():
    """Un'altra formula (Kim et al.) per la curva del corpo nero: stessa temperatura
    entro lo 0,3% e tinta quasi zero (le due approssimazioni differiscono di poco)."""
    for kelvin in (2000, 2856, 3500, 4000, 5000, 6500, 10000, 25000):
        found, tint = xy_to_temperature_tint(*planckian_xy(kelvin))
        assert abs(found - kelvin) / kelvin < 0.003, kelvin
        assert abs(tint) < 0.5, kelvin


def test_round_trip_temperature_tint_xy():
    """Andata e ritorno su tutto l'intervallo dei cursori: errore molto sotto il kelvin
    e il centesimo di tinta (Lightroom mostra numeri interi)."""
    for kelvin in KELVINS:
        for tint in TINTS:
            back_k, back_t = xy_to_temperature_tint(*temperature_tint_to_xy(kelvin, tint))
            assert abs(back_k - kelvin) / kelvin < 1e-4, (kelvin, tint)
            assert abs(back_t - tint) < 0.01, (kelvin, tint)


def test_tint_scale_and_direction():
    """1 unità di tinta = 1/3000 nel diagramma uv; positiva = luce più verde (v più alto)."""
    def uv(x, y):
        d = -2 * x + 12 * y + 3
        return np.array([4 * x / d, 6 * y / d])

    for kelvin in (2500, 5000, 9000):
        plain = uv(*temperature_tint_to_xy(kelvin, 0))
        green = uv(*temperature_tint_to_xy(kelvin, 30))
        assert np.linalg.norm(green - plain) == pytest.approx(30 / 3000, rel=1e-9)
        assert green[1] > plain[1]


# ---------------------------------------------------------------------------
# Kelvin e tinta <-> neutro della fotocamera
# ---------------------------------------------------------------------------
def test_as_shot_of_our_dng_is_d50():
    """AsShotNeutral (1, 1, 1) con ColorMatrix1 = XYZ -> ProPhoto = luce D50:
    5002 K e +10 come li mostra Lightroom (valori esatti 5001,8 e +9,6)."""
    assert AS_SHOT_KELVIN == pytest.approx(5001.8, abs=0.1)
    assert AS_SHOT_TINT == pytest.approx(9.6, abs=0.05)
    assert (DEFAULT_KELVIN, DEFAULT_TINT) == (5002.0, 10.0)
    np.testing.assert_allclose(neutral_from_temperature_tint(AS_SHOT_KELVIN, AS_SHOT_TINT),
                               np.ones(3), atol=1e-6)


def _is_real_light(kelvin, tint, matrix=XYZ_D50_TO_PROPHOTO) -> bool:
    """Vero se la luce esiste davvero (dentro il triangolo dei colori reali) e il file
    la registra con tre valori positivi: lì le protezioni non intervengono."""
    x, y = temperature_tint_to_xy(kelvin, tint)
    if x + y >= 1.0:
        return False
    neutral = matrix @ xy_to_xyz(x, y)
    return bool(neutral.min() / neutral.max() > MIN_NEUTRAL)


@pytest.mark.parametrize("matrix", [XYZ_D50_TO_PROPHOTO, XT5], ids=["prophoto", "xt5"])
def test_round_trip_temperature_tint_neutral(matrix):
    tested = 0
    for kelvin in KELVINS[::6]:
        for tint in TINTS[::3]:
            neutral = neutral_from_temperature_tint(kelvin, tint, matrix)
            assert neutral.max() == pytest.approx(1.0) and neutral.min() >= MIN_NEUTRAL
            if not _is_real_light(kelvin, tint, matrix):
                continue
            back_k, back_t = temperature_tint_from_neutral(neutral, matrix)
            assert abs(back_k - kelvin) / kelvin < 1e-4 and abs(back_t - tint) < 0.01
            tested += 1
    assert tested >= 180  # su 220: restano fuori solo gli angoli "impossibili"


def test_impossible_lights_are_tamed():
    """2000 K con tinta +150: un colore fuori dal triangolo dei colori reali (x + y > 1).
    Lightroom lo permette; come nel kit DNG il conto resta sensato."""
    x, y = temperature_tint_to_xy(2000, 150)
    assert x + y > 1.0
    xyz = light_xyz(x, y)
    assert np.all(xyz >= 0)
    neutral = neutral_from_temperature_tint(2000, 150)
    assert neutral.min() == pytest.approx(MIN_NEUTRAL)
    assert np.all(np.isfinite(white_balance_matrix(2000, 150)))


def test_neutral_scale_does_not_matter():
    """AsShotNeutral si può scrivere con il verde = 1 o con il massimo = 1: stessa luce."""
    neutral = neutral_from_temperature_tint(3200, -12)
    a = temperature_tint_from_neutral(neutral)
    b = temperature_tint_from_neutral(neutral / neutral[1])
    np.testing.assert_allclose(a, b, rtol=1e-12)
    np.testing.assert_allclose(a, (3200, -12), rtol=1e-4, atol=0.01)


# ---------------------------------------------------------------------------
# La matrice di bilanciamento
# ---------------------------------------------------------------------------
def test_as_shot_is_the_identity():
    np.testing.assert_allclose(white_balance_matrix(AS_SHOT_KELVIN, AS_SHOT_TINT),
                               np.eye(3), atol=1e-6)
    # I default arrotondati (5002, +10) sono a meno dello 0,3% dall'identità,
    # ma al default il modulo viene saltato: i pixel non cambiano affatto.
    np.testing.assert_allclose(white_balance_matrix(DEFAULT_KELVIN, DEFAULT_TINT),
                               np.eye(3), atol=0.003)


def test_default_changes_no_pixel():
    image = np.random.default_rng(18).uniform(0, 1.5, (8, 8, 3)).astype(np.float32)
    out = adjustments.apply(image, {"temperature": DEFAULT_KELVIN, "tint": DEFAULT_TINT})
    np.testing.assert_array_equal(out, image)


def test_the_light_neutral_becomes_white():
    """Il modello del DNG SDK: un grigio fotografato sotto la luce scelta (il suo neutro,
    con il canale più alto = 1) diventa il bianco (1, 1, 1)."""
    for kelvin in (2000, 3200, 5002, 6500, 15000, 50000):
        for tint in (-150, -20, 0, 10, 150):
            if not _is_real_light(kelvin, tint):
                continue
            matrix = white_balance_matrix(kelvin, tint)
            np.testing.assert_allclose(matrix @ neutral_from_temperature_tint(kelvin, tint),
                                       np.ones(3), atol=1e-9)


def test_matrix_is_the_dng_formula():
    """Scritta per esteso: ProPhoto <- XYZ <- inversa[ColorMatrix1 · Bradford(D50 -> luce)] / scala."""
    kelvin, tint = 3800, 25
    light = xy_to_xyz(*temperature_tint_to_xy(kelvin, tint))
    camera_neutral = XYZ_D50_TO_PROPHOTO @ light
    expected = (camera_neutral.max() * XYZ_D50_TO_PROPHOTO
                @ bradford_adaptation(light, WHITE_D50) @ PROPHOTO_TO_XYZ_D50)
    np.testing.assert_allclose(white_balance_matrix(kelvin, tint), expected, atol=1e-12)


def _grey_after(kelvin, tint):
    return white_balance_matrix(kelvin, tint) @ np.ones(3)


def test_temperature_is_monotone_warmer_to_the_right():
    """Più kelvin = la foto diventa sempre più calda (rosso/blu cresce), senza salti."""
    for tint in (-100, 0, 10, 100):
        red_over_blue = [(_grey_after(k, tint)[0] / _grey_after(k, tint)[2]) for k in KELVINS]
        assert np.all(np.diff(red_over_blue) > 0), tint


def test_tint_is_monotone_magenta_to_the_right():
    """Più tinta = sempre più magenta (il verde scende rispetto a rosso e blu)."""
    for kelvin in (2500, 5002, 8000, 30000):
        greens = []
        for tint in TINTS:
            r, g, b = _grey_after(kelvin, tint)
            greens.append(g / np.sqrt(r * b))
        assert np.all(np.diff(greens) < 0), kelvin


def test_xy_to_temperature_is_monotone():
    temperatures = [xy_to_temperature_tint(*planckian_xy(k))[0] for k in np.geomspace(1800, 25000, 200)]
    assert np.all(np.diff(temperatures) > 0)


@pytest.mark.parametrize("kelvin, tint", [
    (MIN_KELVIN, -MAX_TINT), (MIN_KELVIN, MAX_TINT), (MAX_KELVIN, -MAX_TINT), (MAX_KELVIN, MAX_TINT),
    (MIN_KELVIN, 0), (MAX_KELVIN, 0),
])
def test_range_limits_give_sane_matrices(kelvin, tint):
    matrix = white_balance_matrix(kelvin, tint)
    assert np.all(np.isfinite(matrix))
    grey = matrix @ np.ones(3)
    assert np.all(grey > 0.5)  # nessun canale si spegne
    image = np.full((2, 2, 3), 0.18, dtype=np.float32)
    out = adjustments.apply(image, {"temperature": kelvin, "tint": tint})
    assert np.all(np.isfinite(out)) and np.all(out > 0)


def test_values_outside_the_range_are_refused():
    for bad in ({"temperature": MIN_KELVIN - 1}, {"temperature": MAX_KELVIN + 1},
                {"tint": MAX_TINT + 1}, {"tint": -MAX_TINT - 1}):
        with pytest.raises(adjustments.AdjustmentError) as info:
            adjustments.check(bad)
        assert info.value.code == adjustments.ERR_INVALID_VALUE


def test_xmp_value_is_the_slider_value():
    fields = adjustments.xmp_values({"temperature": 6500, "tint": -7})
    assert fields["crs:Temperature"] == 6500 and fields["crs:Tint"] == -7
    fields = adjustments.xmp_values({})
    assert fields["crs:Temperature"] == DEFAULT_KELVIN and fields["crs:Tint"] == DEFAULT_TINT
