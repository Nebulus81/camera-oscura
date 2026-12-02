"""Analisi del rullino su dati sintetici: la retta dei grigi, nero e bianco
comuni "senza taglio", le esclusioni, la spunta e il formato del dizionario.
Le verifiche sulle scansioni vere stanno nei test con i file di prova."""

import numpy as np
import pytest

from camera_oscura.core.film_base import FilmBase, Region
from camera_oscura.core.inversion import Levels, auto_levels
from camera_oscura.core.roll_analysis import (
    EXCLUDED_BRIGHTER_THAN_BASE,
    EXCLUDED_UNDEREXPOSED,
    WARN_NO_FRAMES,
    WARN_SINGLE_WHITE,
    FrameStats,
    GrayAxis,
    RollAnalysis,
    analyze_roll,
    choose_levels,
    measure_frame,
    session_base,
)

# Una retta dei grigi simile a quella di un rullino reale
AXIS = GrayAxis(offset=(0.0, -0.01), slope=(0.84, 1.18))


def _frame(black_g: float, white_g: float, base_green: float = 0.7, tint=(0.0, 0.0, 0.0, 0.0)) -> FrameStats:
    """Un fotogramma con nero e bianco sulla retta, più una piccola dominante
    (tint: R e B del nero, R e B del bianco)."""
    black = np.array(AXIS.at(black_g)) + np.array([tint[0], 0, tint[1]])
    white = np.array(AXIS.at(white_g)) + np.array([tint[2], 0, tint[3]])
    return FrameStats(tuple(map(float, black)), tuple(map(float, white)), base_green)


def test_single_frame_gives_its_own_levels():
    """Con un solo fotogramma i livelli del rullino sono i suoi (anche con una dominante)."""
    frame = FrameStats(black=(0.02, 0.01, 0.0), white=(0.8, 1.0, 1.3), base_green=0.7)
    roll = analyze_roll({"a": frame})
    np.testing.assert_allclose(roll.levels.black, frame.black, atol=1e-9)
    np.testing.assert_allclose(roll.levels.white, frame.white, atol=1e-9)


def test_axis_is_found_and_colored_frames_average_out():
    """Fotogrammi con ombre e luci un po' colorate (foglie, cielo), in versi diversi:
    la retta del rullino resta quella vera."""
    rng = np.random.default_rng(1)
    frames = {}
    for i in range(30):
        tint = tuple(rng.normal(0, 0.02, 4))
        frames[f"f{i}"] = _frame(rng.uniform(-0.02, 0.08), rng.uniform(0.5, 1.15), tint=tint)
    roll = analyze_roll(frames)
    np.testing.assert_allclose(roll.axis.slope, AXIS.slope, atol=0.03)
    np.testing.assert_allclose(roll.axis.offset, AXIS.offset, atol=0.02)


def test_no_frame_is_clipped():
    """Nero sotto tutti i neri e bianco sopra tutti i bianchi, in ogni canale."""
    rng = np.random.default_rng(2)
    frames = {f"f{i}": _frame(rng.uniform(-0.02, 0.08), rng.uniform(0.5, 1.15), tint=tuple(rng.normal(0, 0.02, 4)))
              for i in range(20)}
    roll = analyze_roll(frames)
    for stats in frames.values():
        assert all(r <= f + 1e-9 for r, f in zip(roll.levels.black, stats.black))
        assert all(r >= f - 1e-9 for r, f in zip(roll.levels.white, stats.white))
    # I livelli stanno sulla retta del rullino: i grigi restano grigi
    np.testing.assert_allclose(roll.levels.black, roll.axis.at(roll.levels.black[1]))
    np.testing.assert_allclose(roll.levels.white, roll.axis.at(roll.levels.white[1]))


def test_white_and_black_come_from_the_extreme_frames():
    frames = {"scuro": _frame(-0.03, 0.6), "chiaro": _frame(0.05, 1.1), "medio": _frame(0.0, 1.05)}
    roll = analyze_roll(frames)
    assert roll.black_from == "scuro" and roll.white_from == "chiaro"
    np.testing.assert_allclose(roll.levels.black[1], -0.03, atol=1e-6)
    np.testing.assert_allclose(roll.levels.white[1], 1.1, atol=1e-6)
    assert roll.warnings == ()


def test_underexposed_scans_are_left_out():
    """Base più di 1,5 stop sotto la mediana del rullino (una scansione sottoesposta: −2,75 stop) →
    fuori dal calcolo; una sessione più scura di 0,6 stop (RF 50) resta dentro."""
    frames = {f"s2_{i}": _frame(0.0, 0.9, base_green=0.70) for i in range(4)}
    frames.update({f"s3_{i}": _frame(0.0, 0.95, base_green=0.46) for i in range(2)})
    frames["s00"] = _frame(-0.09, 1.5, base_green=0.10)
    roll = analyze_roll(frames)
    assert roll.excluded == {"s00": EXCLUDED_UNDEREXPOSED}
    assert "s3_0" in roll.used
    np.testing.assert_allclose(roll.levels.white[1], 0.95, atol=1e-6)


def test_frames_brighter_than_the_base_are_left_out():
    """La pellicola non può essere più chiara della base: nel ritaglio c'è altro."""
    frames = {"a": _frame(0.0, 0.9), "b": _frame(0.01, 1.0), "foro": _frame(-0.3, 0.9)}
    roll = analyze_roll(frames)
    assert roll.excluded == {"foro": EXCLUDED_BRIGHTER_THAN_BASE}
    assert roll.levels.black[1] == pytest.approx(0.0, abs=1e-6)


def test_warning_when_one_frame_decides_the_white():
    frames = {"a": _frame(0.0, 0.8), "b": _frame(0.0, 0.85), "c": _frame(0.0, 1.2)}
    assert WARN_SINGLE_WHITE in analyze_roll(frames).warnings
    frames["c"] = _frame(0.0, 0.9)
    assert WARN_SINGLE_WHITE not in analyze_roll(frames).warnings


def test_no_usable_frames():
    assert analyze_roll({}).warnings == (WARN_NO_FRAMES,)
    roll = analyze_roll({"foro": _frame(-0.3, 0.9)})
    assert roll.levels is None and roll.warnings == (WARN_NO_FRAMES,)


def test_choose_levels_and_the_checkbox():
    """Spunta tolta, nessuna analisi o analisi fallita → livelli del fotogramma."""
    rng = np.random.default_rng(3)
    divided = rng.uniform(0.05, 1.0, (60, 80, 3)).astype(np.float32)
    own = auto_levels(divided, Region(0, 0, 1, 1))
    roll = analyze_roll({"a": _frame(0.0, 1.0), "b": _frame(0.02, 1.1)})
    assert choose_levels(divided, roll) == roll.levels
    assert choose_levels(divided, roll, use_roll_levels=False) == own
    assert choose_levels(divided, None) == own
    assert choose_levels(divided, analyze_roll({})) == own


def test_measure_frame_matches_auto_levels():
    rng = np.random.default_rng(4)
    divided = rng.uniform(0.05, 1.0, (60, 80, 3)).astype(np.float32)
    base = FilmBase(rgb=(0.65, 0.7, 0.3), variation=0.01, clipped_fraction=0.0, pixel_count=1000)
    stats = measure_frame(divided, base)
    own = auto_levels(divided, Region(0, 0, 1, 1))
    assert stats.black == own.black and stats.white == own.white
    assert stats.base_green == 0.7


def test_session_base_is_the_median():
    bases = [FilmBase((0.6 + d, 0.7 + d, 0.3), 0.01, 0.0, 100) for d in (-0.01, 0.0, 0.05)]
    assert session_base(bases).rgb == pytest.approx((0.6, 0.7, 0.3))
    with pytest.raises(ValueError):
        session_base([])


def test_dictionary_round_trip():
    roll = analyze_roll({"a": _frame(0.0, 0.9), "b": _frame(0.02, 1.0, base_green=0.1)})
    again = RollAnalysis.from_dict(roll.to_dict())
    assert again == roll
    data = roll.to_dict()
    data["schema_version"] = 99
    with pytest.raises(ValueError):
        RollAnalysis.from_dict(data)


def test_levels_type_is_the_inversion_one():
    roll = analyze_roll({"a": _frame(0.0, 0.9)})
    assert isinstance(roll.levels, Levels)
