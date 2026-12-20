"""Le curve dei cinque cursori dei toni tarate su Lightroom: DATI, non formule.

Per ogni cursore e ogni valore misurato in Lightroom il file dice di quanti stop si sposta ogni
tono (tono = stop rispetto al grigio 18% sul positivo lineare, dopo l'esposizione di base e
prima della spalla e del profilo di resa). Tra due valori misurati si interpola; a 0 nessuno
spostamento. Le curve sono ricavate dai pixel quasi neutri delle foto "normali" del rullino
Gold 200 (scripts/lr_formula.py tabelle), come la curva del Neutro è un dato e non codice.

Per ogni cursore e segno il file dice anche COME si applica la curva ai tre canali:
- "brightest": un fattore dal canale più alto, uguale sui tre: la saturazione non cambia
  (Bianchi negativi, come in Lightroom);
- "mean": lo stesso, con il tono dalla media dei tre canali (misurato: sui pixel colorati è più
  vicino a Lightroom per Ombre, Neri positivi e Luci; a differenza della luminanza non esplode
  sui blu puri);
- "rgb_tone": curva sul canale più alto e sul più basso, quello di mezzo in proporzione (il
  metodo del profilo Neutro): la saturazione cresce con il contrasto (Contrasto, Bianchi
  positivi, come in Lightroom).

Il file si controlla tutto alla lettura; un errore è un codice (ToneTableError), mai un numero
sbagliato in silenzio. Il file è già monotono (un tono più chiaro resta più chiaro): il motore
non corregge i dati.

Uso:
    tables = builtin_tone_tables()
    shift = tables.sliders["whites"].shift(81.0, stops)   # stop di spostamento
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path

import numpy as np

from camera_oscura.core.errors import CodedError

SCHEMA_VERSION = 2  # 2: Luci, Ombre, Neri, metodo "mean" e la tabella della Vividezza
UNIT = "stops"
MAX_GAIN = 4.0  # Vividezza: oltre è un file rovinato (Lightroom a +100 resta sotto 2)
METHOD_BRIGHTEST = "brightest"
METHOD_MEAN = "mean"
METHOD_RGB_TONE = "rgb_tone"
METHODS = (METHOD_BRIGHTEST, METHOD_MEAN, METHOD_RGB_TONE)  # anche l'ordine in cui si applicano
SLIDERS = ("contrast", "highlights", "shadows", "whites", "blacks")  # i cinque cursori dei toni
# stop: oltre è un file rovinato, non una misura. Neri −100 in Lightroom porta le ombre
# profonde a nero: fino a circa −9 stop sul tono −3 (la misura si ferma a −12 stop).
MAX_SHIFT = 12.0
_MONOTONE_SLACK = 1e-9

# Codici d'errore
ERR_INVALID_JSON = "invalid_json"  # file illeggibile o JSON rovinato
ERR_UNSUPPORTED_VERSION = "unsupported_version"  # schema_version più nuovo di questo codice
ERR_INVALID_VALUE = "invalid_value"  # schema_version o unit non validi
ERR_MISSING_FIELD = "missing_field"  # manca un campo obbligatorio
ERR_BAD_GRID = "bad_grid"  # griglia dei toni: meno di 2, non crescente, non numeri
ERR_UNKNOWN_SLIDER = "unknown_slider"  # cursore senza curve in questa versione
ERR_UNKNOWN_METHOD = "unknown_method"  # metodo che non è in METHODS
ERR_EMPTY_TABLE = "empty_table"  # nessun valore, o valori e righe in numero diverso
ERR_BAD_VALUE = "bad_value"  # valore del cursore: 0, fuori da -100..100, doppio, non numero
ERR_MISSING_TONE = "missing_tone"  # riga più corta o più lunga della griglia, null o NaN
ERR_BAD_SHIFT = "bad_shift"  # spostamento infinito o oltre MAX_SHIFT
ERR_NOT_MONOTONE = "not_monotone"  # tono + spostamento che torna indietro
ERR_BAD_GAIN = "bad_gain"  # guadagno della Vividezza negativo, infinito o oltre MAX_GAIN


class ToneTableError(CodedError):
    """File delle curve non valido. `code` è uno dei codici ERR_*, `detail` dice dove."""


@dataclass(frozen=True, eq=False)
class SliderTable:
    """Le curve di un cursore: righe di spostamenti (stop) sulla griglia, una per valore."""

    grid: np.ndarray  # toni, crescenti
    values: np.ndarray  # valori misurati, crescenti, con lo 0 aggiunto (riga di zeri)
    shifts: np.ndarray  # len(values) x len(grid)
    negative: str  # metodo per i valori negativi
    positive: str  # metodo per i valori positivi

    def method(self, value: float) -> str:
        return self.negative if value < 0 else self.positive

    def shift(self, value: float, stops: np.ndarray) -> np.ndarray:
        """Spostamento in stop per `value`, interpolato tra i due valori misurati più vicini.
        Fuori dalla griglia lo spostamento resta quello dell'estremo (curva a pendenza 1)."""
        return np.interp(stops, self.grid, _between(self.values, value, self.shifts))


@dataclass(frozen=True, eq=False)
class VibranceTable:
    """Vividezza: per ogni valore misurato, sulla griglia della saturazione di partenza
    del pixel (0 = grigio, 1 = un canale a zero), quanto si moltiplica lo scostamento dal grigio
    (`gain`) e di quanti stop si sposta il pixel (`shift`). Tra due valori si interpola; a 0
    guadagno 1 e nessuno spostamento."""

    saturation: np.ndarray  # griglia, da 0 a 1, crescente
    values: np.ndarray  # con lo 0 aggiunto
    gain: np.ndarray  # len(values) x len(saturation)
    shift: np.ndarray

    def rows(self, value: float) -> tuple[np.ndarray, np.ndarray]:
        """Guadagno e spostamento sulla griglia `saturation` per il valore `value` del cursore."""
        return _between(self.values, value, self.gain), _between(self.values, value, self.shift)

    def at(self, value: float, saturation: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        gain, shift = self.rows(value)
        return (np.interp(saturation, self.saturation, gain).astype(np.float32),
                np.interp(saturation, self.saturation, shift).astype(np.float32))


def _between(values: np.ndarray, value: float, rows: np.ndarray) -> np.ndarray:
    """La riga di `rows` per `value`: in linea retta tra le righe dei due valori misurati più
    vicini (`values` crescenti, uno per riga); oltre l'ultimo valore prosegue la stessa retta."""
    k = int(np.clip(np.searchsorted(values, value), 1, len(values) - 1))
    lo, hi = values[k - 1], values[k]
    w = (value - lo) / (hi - lo)
    return (1.0 - w) * rows[k - 1] + w * rows[k]


@dataclass(frozen=True, eq=False)
class ToneTables:
    grid: np.ndarray
    sliders: dict[str, SliderTable]
    vibrance: VibranceTable


def _field(data: dict, key: str, where: str):
    if not isinstance(data, dict) or key not in data:
        raise ToneTableError(ERR_MISSING_FIELD, f"{where}{key}")
    return data[key]


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def tables_from_dict(data) -> ToneTables:
    """Controlla il contenuto del file (già letto dal JSON) e lo trasforma in ToneTables."""
    if not isinstance(data, dict):
        raise ToneTableError(ERR_INVALID_VALUE, "il file deve essere un oggetto JSON")
    version = _field(data, "schema_version", "")
    if not _is_number(version) or not math.isfinite(version) or version != int(version) or version < 1:
        raise ToneTableError(ERR_INVALID_VALUE, f"schema_version {version!r}")
    if version > SCHEMA_VERSION:
        raise ToneTableError(ERR_UNSUPPORTED_VERSION, f"{version} > {SCHEMA_VERSION}")
    if _field(data, "unit", "") != UNIT:
        raise ToneTableError(ERR_INVALID_VALUE, f"unit {data['unit']!r} (serve {UNIT!r})")

    raw_grid = _field(data, "grid", "")
    if not isinstance(raw_grid, list) or len(raw_grid) < 2 or not all(_is_number(g) and math.isfinite(g)
                                                                      for g in raw_grid):
        raise ToneTableError(ERR_BAD_GRID, "servono almeno 2 toni, numeri")
    grid = np.array(raw_grid, dtype=np.float64)
    if np.any(np.diff(grid) <= 0):
        raise ToneTableError(ERR_BAD_GRID, "i toni devono crescere")

    raw_sliders = _field(data, "sliders", "")
    if not isinstance(raw_sliders, dict):
        raise ToneTableError(ERR_MISSING_FIELD, "sliders")
    for name in raw_sliders:
        if name not in SLIDERS:
            raise ToneTableError(ERR_UNKNOWN_SLIDER, f"{name!r} (curve solo per {', '.join(SLIDERS)})")
    sliders = {name: _slider(name, _field(raw_sliders, name, "sliders."), grid) for name in SLIDERS}
    return ToneTables(grid, sliders, _vibrance(_field(data, "vibrance", "")))


def _numbers(row, length: int, where: str) -> list:
    if not isinstance(row, list) or len(row) != length:
        got = len(row) if isinstance(row, list) else row
        raise ToneTableError(ERR_MISSING_TONE, f"{where}: {got} numeri per {length} punti")
    for x in row:
        if not _is_number(x) or math.isnan(x):
            raise ToneTableError(ERR_MISSING_TONE, f"{where}: {x!r}")
    return row


def _vibrance(raw) -> VibranceTable:
    where = "vibrance."
    raw_grid = _field(raw, "saturation", where)
    if not isinstance(raw_grid, list) or len(raw_grid) < 2 or not all(_is_number(s) and math.isfinite(s)
                                                                      for s in raw_grid):
        raise ToneTableError(ERR_BAD_GRID, f"{where}saturation: servono almeno 2 numeri")
    grid = np.array(raw_grid, dtype=np.float64)
    if np.any(np.diff(grid) <= 0) or grid[0] != 0.0 or grid[-1] != 1.0:
        raise ToneTableError(ERR_BAD_GRID, f"{where}saturation: crescente, da 0 a 1")
    values, gains, shifts = (_field(raw, key, where) for key in ("values", "gain", "shift"))
    if not all(isinstance(x, list) for x in (values, gains, shifts)) or not values \
            or not len(values) == len(gains) == len(shifts):
        raise ToneTableError(ERR_EMPTY_TABLE, "vibrance: servono valori, guadagni e spostamenti, in numero uguale")
    _check_values("vibrance", values)
    for value, gain, shift in zip(values, gains, shifts):
        for x in _numbers(gain, len(grid), f"vibrance {value:+g} gain"):
            if not math.isfinite(x) or not 0 <= x <= MAX_GAIN:
                raise ToneTableError(ERR_BAD_GAIN, f"vibrance {value:+g}: guadagno {x!r} (da 0 a {MAX_GAIN:g})")
        for x in _numbers(shift, len(grid), f"vibrance {value:+g} shift"):
            if not math.isfinite(x) or abs(x) > MAX_SHIFT:
                raise ToneTableError(ERR_BAD_SHIFT, f"vibrance {value:+g}: {x!r} (al massimo {MAX_SHIFT:g} stop)")
        # un colore più saturo resta più saturo: saturazione × guadagno mai in discesa
        back = np.flatnonzero(np.diff(grid * np.array(gain, dtype=np.float64)) < -_MONOTONE_SLACK)
        if back.size:
            raise ToneTableError(ERR_NOT_MONOTONE, f"vibrance {value:+g}, saturazione {grid[back[0] + 1]:g}")
    all_values, all_gains = _with_zero(values, gains, np.ones(len(grid)))
    return VibranceTable(grid, all_values, all_gains, _with_zero(values, shifts, np.zeros(len(grid)))[1])


def _check_values(name: str, values: list) -> None:
    """I valori misurati di un cursore: numeri da -100 a +100, diversi da 0, senza ripetizioni."""
    for value in values:
        if not _is_number(value) or not math.isfinite(value) or value == 0 or not -100 <= value <= 100:
            raise ToneTableError(ERR_BAD_VALUE, f"{name} {value!r} (da -100 a +100, diverso da 0)")
    if len(set(values)) != len(values):
        raise ToneTableError(ERR_BAD_VALUE, f"{name}: valore ripetuto")


def _with_zero(values: list, rows: list, zero_row: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Valori e righe con il valore 0 aggiunto (la sua riga: `zero_row`), in ordine crescente."""
    order = np.argsort([0.0] + values)
    return (np.array([0.0] + values, dtype=np.float64)[order],
            np.vstack([zero_row, np.array(rows, dtype=np.float64)])[order])


def _slider(name: str, raw: dict, grid: np.ndarray) -> SliderTable:
    where = f"sliders.{name}."
    methods = {}
    for sign in ("negative", "positive"):
        method = _field(raw, sign, where)
        if method not in METHODS:
            raise ToneTableError(ERR_UNKNOWN_METHOD, f"{where}{sign} {method!r} (ammessi {', '.join(METHODS)})")
        methods[sign] = method
    values, rows = _field(raw, "values", where), _field(raw, "shifts", where)
    if not isinstance(values, list) or not isinstance(rows, list) or not values or len(values) != len(rows):
        raise ToneTableError(ERR_EMPTY_TABLE, f"{name}: servono valori e righe, in numero uguale")
    _check_values(name, values)
    shifts = []
    for value, row in zip(values, rows):
        if not isinstance(row, list) or len(row) != len(grid):
            got = len(row) if isinstance(row, list) else row
            raise ToneTableError(ERR_MISSING_TONE, f"{name} {value:+g}: {got} numeri per {len(grid)} toni")
        for tone, shift in zip(grid, row):
            if not _is_number(shift) or math.isnan(shift):
                raise ToneTableError(ERR_MISSING_TONE, f"{name} {value:+g}, tono {tone:+g}: {shift!r}")
            if not math.isfinite(shift) or abs(shift) > MAX_SHIFT:
                raise ToneTableError(ERR_BAD_SHIFT, f"{name} {value:+g}, tono {tone:+g}: {shift!r} "
                                                    f"(al massimo {MAX_SHIFT:g} stop)")
        out = grid + np.array(row, dtype=np.float64)
        back = np.flatnonzero(np.diff(out) < -_MONOTONE_SLACK)
        if back.size:
            raise ToneTableError(ERR_NOT_MONOTONE, f"{name} {value:+g}, tono {grid[back[0] + 1]:+g}")
        shifts.append(row)
    all_values, all_shifts = _with_zero(values, shifts, np.zeros(len(grid)))
    return SliderTable(grid, all_values, all_shifts, methods["negative"], methods["positive"])


def load_tone_tables(path: str | Path) -> ToneTables:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ToneTableError(ERR_INVALID_JSON, f"{Path(path).name}: {error}") from None
    return tables_from_dict(data)


@lru_cache(maxsize=1)
def builtin_tone_tables() -> ToneTables:
    """Le curve incluse nell'app (resources/tone_sliders.json)."""
    entry = resources.files("camera_oscura") / "resources" / "tone_sliders.json"
    try:
        data = json.loads(entry.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ToneTableError(ERR_INVALID_JSON, f"tone_sliders.json: {error}") from None
    return tables_from_dict(data)
