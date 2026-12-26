"""Due pellicole nello stesso rullino, riconosciute dal colore della base.

Perché serve: la base di una sessione è la mediana delle basi dei suoi fotogrammi
(`roll_analysis.session_base`) e i livelli sono comuni a tutto il rullino. Con due pellicole
mescolate base e livelli sono sbagliati per tutte e due, e le foto prendono una dominante.

Come si riconoscono: il colore della base sono due numeri in stop, log2(R/G) e log2(B/G) (il
livello non conta: dipende dalla posa). Due foto della stessa sessione più vicine di
`SAME_FILM_STOPS` sono della stessa pellicola, e così di foto in foto (gruppi a catena). Due gruppi
di almeno `MIN_FRAMES` foto = due pellicole. Una foto isolata non basta: di solito è una base
misurata male.

La soglia viene dalle scansioni vere: dentro una pellicola sola il vuoto più grande
tra due gruppi è 0,09 stop (scansioni senza bordo visibile), tra due pellicole vere 0,24. Con 0,15
i falsi avvisi su parti a caso di un rullino omogeneo sono sotto l'1%; con 0,10 arrivano al 12%.
Limite: due pellicole con basi più vicine di 0,15 stop non si distinguono.

Le basi si confrontano solo DENTRO una sessione: tra sessioni cambiano luce e obiettivo, quindi
anche la base della stessa pellicola.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

SAME_FILM_STOPS = 0.15
MIN_FRAMES = 2


@dataclass(frozen=True)
class TwoFilms:
    """I due gruppi, nell'ordine del rullino; `first` è il più numeroso."""

    first: tuple[str, ...]
    second: tuple[str, ...]
    unsure: frozenset[str]  # da controllare: base non trovata, o lontana dai due gruppi


def base_color(base) -> np.ndarray | None:
    """Il colore della base in stop (R/G, B/G); None se la base manca o non è valida."""
    if not isinstance(base, (list, tuple)) or len(base) != 3:
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0 for v in base):
        return None
    red, green, blue = np.log2(np.asarray(base, dtype=np.float64))
    return np.array([red - green, blue - green])


def _distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.hypot(*(a - b)))


def _groups(colors: Mapping[str, np.ndarray]) -> list[list[str]]:
    """I gruppi di almeno MIN_FRAMES foto della stessa pellicola, dal più numeroso."""
    left, groups = list(colors), []
    while left:
        group = [left.pop(0)]
        for name in group:  # cresce mentre si scorre: le vicine delle vicine
            near = [n for n in left if _distance(colors[n], colors[name]) < SAME_FILM_STOPS]
            group += near
            left = [n for n in left if n not in near]
        groups.append(group)
    return sorted((g for g in groups if len(g) >= MIN_FRAMES), key=len, reverse=True)


def _center(colors: Mapping[str, np.ndarray], names: Sequence[str]) -> np.ndarray:
    return np.median([colors[n] for n in names], axis=0)


def find_two_films(bases: Mapping[str, Sequence[float] | None], sessions: Mapping[str, str]) -> TwoFilms | None:
    """I due gruppi di foto, o None se il rullino sembra di una pellicola sola.

    `bases`: fotogramma -> base RGB (None = non trovata), nell'ordine del rullino; `sessions`:
    fotogramma -> sessione. Con tre pellicole si danno i due gruppi più numerosi: divisi e
    rimisurati i rullini, il terzo si ritrova da solo."""
    colors = {name: color for name, base in bases.items() if (color := base_color(base)) is not None}
    by_session: dict[str, dict[str, np.ndarray]] = {}
    for name, color in colors.items():
        by_session.setdefault(sessions[name], {})[name] = color
    groups = {session: _groups(members) for session, members in by_session.items()}
    mixed = [session for session, found in groups.items() if len(found) >= 2]
    if not mixed:
        return None

    centers = {s: [_center(colors, g) for g in groups[s][:2]] for s in mixed}
    main = max(mixed, key=lambda s: len(groups[s][0]) + len(groups[s][1]))
    step = centers[main][1] - centers[main][0]
    sides: dict[str, int] = {}
    unsure = set(bases) - set(colors)
    for session, members in by_session.items():
        # Una sessione con una pellicola sola si confronta con i gruppi della principale
        pair = centers.get(session, centers[main])
        # La luce sposta tutte le basi allo stesso modo: la DIFFERENZA tra le due pellicole resta,
        # e dice quale gruppo di questa sessione è quale pellicola
        swap = int(np.dot(pair[1] - pair[0], step) < 0)
        for name, color in members.items():
            distances = [_distance(color, center) for center in pair]
            nearest = int(distances[1] < distances[0])
            sides[name] = nearest ^ swap
            known = (name in groups[session][nearest] if session in centers
                     else distances[nearest] < SAME_FILM_STOPS)
            if not known:
                unsure.add(name)
    second_is_larger = sum(sides.values()) * 2 > len(sides)
    split = ([], [])
    for name in bases:  # senza base: con il gruppo più numeroso, da controllare
        split[sides[name] ^ second_is_larger if name in sides else 0].append(name)
    return TwoFilms(tuple(split[0]), tuple(split[1]), frozenset(unsure))


def closest_group(base, first: Sequence, second: Sequence) -> int | None:
    """A quale gruppo di basi (0 o 1) somiglia di più `base`, es. quella dello scatto di pellicola
    vuota; None se non si può dire."""
    color = base_color(base)
    pair = [[c for b in group if (c := base_color(b)) is not None] for group in (first, second)]
    if color is None or not all(pair):
        return None
    distances = [_distance(color, np.median(group, axis=0)) for group in pair]
    return int(distances[1] < distances[0])
