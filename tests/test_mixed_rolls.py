"""Riconoscere due pellicole nello stesso rullino dal colore della base.

`tests/data/roll_bases.json`: basi vere misurate da `measure_roll`, un elenco [sessione, base RGB o
null] per rullino, senza i nomi dei file."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core.mixed_rolls import closest_group, find_two_films
from camera_oscura.core.roll_batch import saved_bases

CASES = json.loads((Path(__file__).parent / "data" / "roll_bases.json").read_text(encoding="utf-8"))
GOLD = (0.645, 0.700, 0.300)  # livelli tipici della base del Gold 200


def _case(name):
    names = [f"f{i:02d}" for i in range(1, len(CASES[name]) + 1)]
    return dict(zip(names, (b for _s, b in CASES[name]))), dict(zip(names, (s for s, _b in CASES[name])))


def _film(count, color=(0.0, 0.0), prefix="a", light=GOLD, seed=1):
    """Basi simulate: `color` = spostamento in stop di R/G e B/G, con la dispersione vera (0,01)."""
    noise = np.random.default_rng(seed).normal(0, 0.01, (count, 2))
    return {f"{prefix}{i}": (light[0] * 2 ** (color[0] + n[0]), light[1], light[2] * 2 ** (color[1] + n[1]))
            for i, n in enumerate(noise)}


def _one_session(bases):
    return dict.fromkeys(bases, "s")


# --------------------------------------------------------------------------- scansioni vere
def test_real_roll_with_two_films():
    """Portra 400 (letto sul bordo) e un'altra pellicola; f05, senza base, resta da controllare."""
    films = find_two_films(*_case("two_films_no_flat"))
    assert films.second == ("f01", "f02", "f03", "f04", "f12")
    assert films.first == ("f05", "f06", "f07", "f08", "f09", "f10", "f11")
    assert films.unsure == {"f05"}


def test_real_roll_scanned_with_two_lights():
    films = find_two_films(*_case("two_lights"))
    odd = {f"f{i:02d}" for i in range(1, 14, 2)}
    wrong = min((odd ^ set(films.first), odd ^ set(films.second)), key=len)
    assert len(wrong) == 2 and wrong <= films.unsure  # sbagliate, ma segnate "da controllare"


@pytest.mark.parametrize("name", [n for n in CASES if n.startswith("one_")])
def test_real_single_film_rolls_have_no_warning(name):
    """ERRORE VOLUTO: obiettivi diversi, sottoesposti, senza campo piatto, 1:1: mai un avviso."""
    assert find_two_films(*_case(name)) is None


# --------------------------------------------------------------------------- pellicole simulate
def test_simulated_second_film():
    bases = _film(12) | _film(6, (0.2, 0.1), "b", seed=2)
    films = find_two_films(bases, _one_session(bases))
    assert films.first == tuple(f"a{i}" for i in range(12)) and films.second == tuple(f"b{i}" for i in range(6))
    assert not films.unsure
    assert find_two_films(_film(18), _one_session(_film(18))) is None


def test_most_frames_come_first_and_order_is_the_roll_order():
    bases = _film(2, (0.4, 0), "b") | _film(5) | {"b9": _film(1, (0.4, 0))["a0"]}
    films = find_two_films(bases, _one_session(bases))
    assert films.first == ("a0", "a1", "a2", "a3", "a4") and films.second == ("b0", "b1", "b9")


def test_one_odd_frame_is_not_a_film():
    bases = _film(10) | _film(1, (0.8, 0.5), "b")
    assert find_two_films(bases, _one_session(bases)) is None


def test_odd_and_missing_bases_are_to_check():
    bases = _film(6) | _film(3, (0.6, 0), "b") | _film(1, (1.4, 0), "far") | {"blank": None}
    films = find_two_films(bases, _one_session(bases))
    assert films.unsure == {"far0", "blank"}
    assert "far0" in films.second and "blank" in films.first  # la più vicina; senza base: la più numerosa


def test_same_film_in_two_lights_is_not_mixed():
    """Sessioni diverse = luce e obiettivo diversi: le basi si confrontano solo dentro la sessione."""
    bases = _film(8) | _film(8, prefix="b", light=(0.9, 0.7, 0.2))
    sessions = {n: "s1" if n[0] == "a" else "s2" for n in bases}
    assert find_two_films(bases, sessions) is None


def test_two_mixed_sessions_match_their_films():
    """La differenza tra due pellicole non dipende dalla luce: nelle due sessioni si accoppiano
    le pellicole uguali, non i colori che per caso si somigliano."""
    warm = (GOLD[0] * 2 ** 0.4, GOLD[1], GOLD[2])  # con questa luce la prima pellicola somiglia alla seconda
    s1 = _film(6, prefix="a") | _film(3, (0.4, 0), "b")
    s2 = _film(3, prefix="c", light=warm) | _film(4, (0.4, 0), "d", light=warm)
    bases = s1 | s2
    films = find_two_films(bases, {n: "s1" if n in s1 else "s2" for n in bases})
    assert {n[0] for n in films.first} == {"a", "c"} and {n[0] for n in films.second} == {"b", "d"}


def test_other_session_goes_to_the_closest_film():
    bases = _film(6) | _film(3, (0.4, 0), "b") | _film(2, (0.42, 0), "c") | _film(1, (-0.5, 0), "d")
    films = find_two_films(bases, {n: "s2" if n[0] in "cd" else "s1" for n in bases})
    assert {"c0", "c1"} <= set(films.second) and "d0" in films.first
    assert films.unsure == {"d0"}  # lontana da tutte e due


def test_first_group_counts_every_session():
    """Il rullino di partenza tiene il gruppo più numeroso contando tutte le sessioni."""
    bases = _film(4) | _film(3, (0.4, 0), "b") | _film(5, (0.42, 0), "c")
    films = find_two_films(bases, {n: "s2" if n[0] == "c" else "s1" for n in bases})
    assert {n[0] for n in films.first} == {"b", "c"} and {n[0] for n in films.second} == {"a"}


# --------------------------------------------------------------------------- dati sbagliati
@pytest.mark.filterwarnings("error")  # log2(0) di numpy è solo un avviso
@pytest.mark.parametrize("bad", [None, (0, 0.5, 0.2), (-1, 0.5, 0.2), (math.nan, 0.5, 0.2), (0.5, 0.2),
                                 ("a", "b", "c"), "abc", 3, (math.inf, 1, 1), (True, 0.5, 0.2)])
def test_bad_base_counts_as_missing(bad):
    """ERRORE VOLUTO: una base rovinata nel file delle misure non fa cadere nulla."""
    bases = _film(4) | _film(3, (0.5, 0), "b") | {"x": bad}
    assert find_two_films(bases, _one_session(bases)).unsure == {"x"}
    assert find_two_films({"x": bad}, {"x": "s"}) is None


@pytest.mark.parametrize("measures", [None, {}, [], {"frames": None}, {"frames": {"A": None}}, {"frames": {"A": {}}},
                                      {"measures_version": 2, "frames": {"A": {"detection": None}}}])
def test_measures_without_the_bases(measures):
    """ERRORE VOLUTO: misure senza le basi o rovinate: nessuna base, nessun crash."""
    assert not any(saved_bases(measures).values())


def test_closest_group():
    first, second = list(_film(4).values()), list(_film(3, (0.5, 0)).values())
    assert closest_group(first[0], first, second) == 0
    assert closest_group(second[0], first, second) == 1
    assert closest_group(None, first, second) is None
    assert closest_group(first[0], first, [None]) is None
