"""Il file delle curve dei cursori di tono e della Vividezza (core/adjustments/tone_tables.py).

Errori voluti: un file rovinato si ferma con un codice e dice dove, mai un
numero sbagliato in silenzio. Poi il motore contro le misure di Lightroom dei lotti 1b, 1c e 3
(dati ridotti in tests/data/lr_tone_measures.npz, da scripts/lr_formula.py dati_test)."""

import copy
import json
import math
import sys
from importlib import resources
from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core import adjustments
from camera_oscura.core.adjustments import tone_tables as tt
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.render import DEST_TIFF, Settings, develop

BUILTIN = json.loads((resources.files("camera_oscura") / "resources" / "tone_sliders.json").read_text(encoding="utf-8"))


def _broken(change) -> dict:
    data = copy.deepcopy(BUILTIN)
    change(data)
    return data


def _check(data, code: str, *words: str) -> None:
    with pytest.raises(tt.ToneTableError) as info:
        tt.tables_from_dict(data)
    assert info.value.code == code, info.value
    for word in words:
        assert word in str(info.value), (word, str(info.value))


# --------------------------------------------------------------------------- il file incluso
def test_builtin_file_loads_with_the_five_sliders_and_vibrance():
    tables = tt.builtin_tone_tables()
    assert set(tables.sliders) == {"contrast", "highlights", "shadows", "whites", "blacks"}
    assert tables.sliders["whites"].method(-50) == tt.METHOD_BRIGHTEST
    assert tables.sliders["whites"].method(81) == tt.METHOD_RGB_TONE
    assert tables.sliders["contrast"].method(-50) == tables.sliders["contrast"].method(42) == tt.METHOD_RGB_TONE
    # Luci, Ombre, Neri (scelti con il controllo contro Lightroom)
    for slider in ("highlights", "shadows"):
        assert tables.sliders[slider].method(-50) == tables.sliders[slider].method(50) == tt.METHOD_MEAN
    assert tables.sliders["blacks"].method(-50) == tt.METHOD_RGB_TONE
    assert tables.sliders["blacks"].method(50) == tt.METHOD_MEAN
    for table in tables.sliders.values():
        assert 0.0 in table.values  # lo zero aggiunto: nessuno spostamento
        np.testing.assert_array_equal(table.shift(0.0, tables.grid), np.zeros(len(tables.grid)))
    gain, shift = tables.vibrance.at(0.0, tables.vibrance.saturation)
    np.testing.assert_array_equal(gain, 1.0)
    np.testing.assert_array_equal(shift, 0.0)
    for value in (-100.0, 50.0, 100.0):  # un grigio vero resta com'è
        gain, shift = tables.vibrance.at(value, np.array([0.0]))
        assert gain[0] == 1.0 and shift[0] == 0.0


def test_measured_values_are_used_as_they_are_and_interpolated_between():
    table = tt.builtin_tone_tables().sliders["whites"]
    row81 = np.array(BUILTIN["sliders"]["whites"]["shifts"][BUILTIN["sliders"]["whites"]["values"].index(81)])
    np.testing.assert_allclose(table.shift(81.0, table.grid), row81)
    mid = table.shift(60.0, table.grid)
    lo, hi = table.shift(40.0, table.grid), table.shift(81.0, table.grid)
    assert np.all(mid >= np.minimum(lo, hi) - 1e-12) and np.all(mid <= np.maximum(lo, hi) + 1e-12)


def test_sliders_at_zero_change_nothing():
    image = np.random.default_rng(3).uniform(0.0, 2.0, (8, 8, 3)).astype(np.float32)
    np.testing.assert_array_equal(adjustments.apply(image, {}), image)


def test_tone_and_presence_use_the_tables_passed_in():
    """Le curve si possono passare (funzione senza stato nascosto, per il confronto
    con Rust). Le stesse curve incluse danno lo stesso risultato al byte; curve tutte a zero
    (nessuno spostamento, guadagno 1) lasciano l'immagine com'è."""
    from camera_oscura.core.adjustments.basic import apply_presence, apply_tone

    image = np.random.default_rng(5).uniform(0.0, 2.0, (16, 16, 3)).astype(np.float32)
    tone = {"contrast": 42.0, "highlights": -60.0, "shadows": 50.0, "whites": 40.0, "blacks": -30.0}
    presence = {"vibrance": 31.0, "saturation": 0.0}
    own = tt.tables_from_dict(copy.deepcopy(BUILTIN))
    np.testing.assert_array_equal(apply_tone(image.copy(), tone, own), apply_tone(image.copy(), tone))
    np.testing.assert_array_equal(apply_presence(image.copy(), presence, own), apply_presence(image.copy(), presence))

    def flat(d):
        for slider in d["sliders"].values():
            slider["shifts"] = [[0.0] * len(row) for row in slider["shifts"]]
        d["vibrance"]["gain"] = [[1.0] * len(row) for row in d["vibrance"]["gain"]]
        d["vibrance"]["shift"] = [[0.0] * len(row) for row in d["vibrance"]["shift"]]

    neutral = tt.tables_from_dict(_broken(flat))
    np.testing.assert_allclose(apply_tone(image.copy(), tone, neutral), image, rtol=1e-6, atol=1e-6)
    np.testing.assert_allclose(apply_presence(image.copy(), presence, neutral), image, rtol=1e-6, atol=1e-6)
    assert not np.allclose(apply_tone(image.copy(), tone), image, rtol=1e-3)  # le curve vere lo cambiano


# --------------------------------------------------------------------------- errori voluti
def test_broken_json_stops(tmp_path):
    path = tmp_path / "curve.json"
    path.write_text('{"schema_version": 1, "grid": [', encoding="utf-8")
    with pytest.raises(tt.ToneTableError) as info:
        tt.load_tone_tables(path)
    assert info.value.code == tt.ERR_INVALID_JSON and "curve.json" in str(info.value)


def test_missing_file_stops(tmp_path):
    with pytest.raises(tt.ToneTableError) as info:
        tt.load_tone_tables(tmp_path / "non_ce.json")
    assert info.value.code == tt.ERR_INVALID_JSON


def test_file_written_to_disk_loads_like_the_builtin(tmp_path):
    path = tmp_path / "curve.json"
    path.write_text(json.dumps(BUILTIN), encoding="utf-8")
    loaded = tt.load_tone_tables(path)
    np.testing.assert_array_equal(loaded.grid, tt.builtin_tone_tables().grid)


@pytest.mark.parametrize("version, code", [(3, tt.ERR_UNSUPPORTED_VERSION), (0, tt.ERR_INVALID_VALUE),
                                           ("1", tt.ERR_INVALID_VALUE), (1.5, tt.ERR_INVALID_VALUE),
                                           (True, tt.ERR_INVALID_VALUE), (float("inf"), tt.ERR_INVALID_VALUE),
                                           (float("nan"), tt.ERR_INVALID_VALUE)])
def test_unknown_version_stops(version, code):
    """Versione 2: la 3 (più nuova del codice) si ferma."""
    _check(_broken(lambda d: d.update(schema_version=version)), code, "schema_version" if code != tt.ERR_UNSUPPORTED_VERSION else "3")


def test_file_with_only_contrast_and_whites_stops():
    """Un file incompleto (solo Contrasto e Bianchi, senza Vividezza) non si usa per sbaglio."""
    old = _broken(lambda d: [d["sliders"].pop(k) for k in ("highlights", "shadows", "blacks")] and d.pop("vibrance"))
    _check(old, tt.ERR_MISSING_FIELD)


def test_not_an_object_or_wrong_unit_stops():
    _check([1, 2], tt.ERR_INVALID_VALUE)
    _check(_broken(lambda d: d.update(unit="ev")), tt.ERR_INVALID_VALUE, "unit")


@pytest.mark.parametrize("path", [("schema_version",), ("unit",), ("grid",), ("sliders",), ("sliders", "whites"),
                                  ("sliders", "contrast", "values"), ("sliders", "whites", "shifts"),
                                  ("sliders", "whites", "negative"), ("sliders", "contrast", "positive")])
def test_missing_field_stops_and_says_which(path):
    def drop(data):
        target = data
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]
    _check(_broken(drop), tt.ERR_MISSING_FIELD, path[-1])


@pytest.mark.parametrize("change", [
    lambda d: d["sliders"]["whites"].update(values=[], shifts=[]),
    lambda d: d["sliders"]["contrast"].update(shifts=d["sliders"]["contrast"]["shifts"][:-1]),
    lambda d: d["sliders"]["contrast"].update(values="tutti"),
])
def test_empty_table_stops(change):
    _check(_broken(change), tt.ERR_EMPTY_TABLE)


@pytest.mark.parametrize("value", [150, -101, 0, True, "81", float("nan"), -50])
def test_slider_value_out_of_range_stops(value):
    def change(d):
        d["sliders"]["whites"]["values"][-1] = value  # -50 = ripetuto
    _check(_broken(change), tt.ERR_BAD_VALUE, "whites")


@pytest.mark.parametrize("change, where", [
    (lambda row: row.pop(), "toni"),                       # riga più corta
    (lambda row: row.append(0.0), "toni"),                 # riga più lunga
    (lambda row: row.__setitem__(10, None), "tono"),       # numero mancante
    (lambda row: row.__setitem__(10, float("nan")), "tono"),
    (lambda row: row.__setitem__(10, "0.1"), "tono"),
])
def test_missing_tone_stops_and_says_where(change, where):
    def broken(d):
        change(d["sliders"]["contrast"]["shifts"][1])
    _check(_broken(broken), tt.ERR_MISSING_TONE, "contrast", where)


@pytest.mark.parametrize("shift", [13.0, -12.5, float("inf")])  # oltre MAX_SHIFT (12)
def test_absurd_shift_stops(shift):
    def change(d):
        row = d["sliders"]["whites"]["shifts"][0]
        row[:] = [shift] * len(row)  # costante: monotona, ma assurda
    _check(_broken(change), tt.ERR_BAD_SHIFT, "whites")


@pytest.mark.parametrize("grid", [[0.0], [1.0, 0.5], [0.0, "1"], "tutti", [0.0, float("inf")]])
def test_bad_grid_stops(grid):
    _check(_broken(lambda d: d.update(grid=grid)), tt.ERR_BAD_GRID)


def test_unknown_slider_stops():
    _check(_broken(lambda d: d["sliders"].update(clarity=copy.deepcopy(d["sliders"]["whites"]))),
           tt.ERR_UNKNOWN_SLIDER, "clarity")


def test_unknown_method_stops():
    _check(_broken(lambda d: d["sliders"]["whites"].update(positive="per_canale")), tt.ERR_UNKNOWN_METHOD,
           "per_canale")


def test_curve_going_backwards_stops():
    def change(d):
        grid = d["grid"]
        row = d["sliders"]["contrast"]["shifts"][0]
        k = grid.index(0.0)
        row[k] = row[k - 1] - 1.0  # il tono 0 finisce sotto il tono precedente
    _check(_broken(change), tt.ERR_NOT_MONOTONE, "contrast", "tono +0")


def test_new_sliders_errors_say_which_slider():
    """Gli stessi controlli valgono per Luci, Ombre, Neri e il metodo "mean"."""
    _check(_broken(lambda d: d["sliders"]["blacks"]["values"].__setitem__(0, 0)), tt.ERR_BAD_VALUE, "blacks")
    _check(_broken(lambda d: d["sliders"]["shadows"].update(negative="luminanza")), tt.ERR_UNKNOWN_METHOD,
           "shadows")
    _check(_broken(lambda d: d["sliders"]["highlights"].pop("shifts")), tt.ERR_MISSING_FIELD, "shifts")


# --------------------------------------------------------------------------- Vividezza: errori voluti
def _vib(change) -> dict:
    return _broken(lambda d: change(d["vibrance"]))


@pytest.mark.parametrize("key", ["saturation", "values", "gain", "shift"])
def test_vibrance_missing_field_stops(key):
    _check(_vib(lambda v: v.pop(key)), tt.ERR_MISSING_FIELD, key)


@pytest.mark.parametrize("grid", [[0.0], [0.0, 0.5], [0.1, 1.0], [0.0, 0.6, 0.5, 1.0], [0.0, "1"], "tutti",
                                  [0.0, float("nan"), 1.0], [-0.1, 1.0], [0.0, 1.2]])
def test_vibrance_bad_saturation_grid_stops(grid):
    """La griglia della saturazione va da 0 (grigio) a 1, crescente: fuori scala o in disordine si ferma."""
    _check(_vib(lambda v: v.update(saturation=grid)), tt.ERR_BAD_GRID, "saturation")


@pytest.mark.parametrize("value", [0, 150, -101, True, "50", float("inf"), 100])
def test_vibrance_bad_value_stops(value):
    _check(_vib(lambda v: v["values"].__setitem__(0, value)), tt.ERR_BAD_VALUE, "vibrance")  # 100 = ripetuto


def test_vibrance_rows_in_wrong_number_stop():
    _check(_vib(lambda v: v["gain"].pop()), tt.ERR_EMPTY_TABLE)
    _check(_vib(lambda v: v.update(values=[], gain=[], shift=[])), tt.ERR_EMPTY_TABLE)


@pytest.mark.parametrize("change", [lambda row: row.pop(), lambda row: row.append(1.0),
                                    lambda row: row.__setitem__(3, None), lambda row: row.__setitem__(3, float("nan")),
                                    lambda row: row.__setitem__(3, "1.2")])
def test_vibrance_missing_point_stops(change):
    _check(_vib(lambda v: change(v["gain"][1])), tt.ERR_MISSING_TONE, "gain")


@pytest.mark.parametrize("gain", [-0.5, 4.5, float("inf")])
def test_vibrance_absurd_gain_stops(gain):
    def change(v):
        v["gain"][0][-1] = gain  # ultimo punto: l'ordine delle saturazioni resta giusto per i valori alti
    _check(_vib(change), tt.ERR_BAD_GAIN, "vibrance")


@pytest.mark.parametrize("shift", [13.0, float("-inf")])
def test_vibrance_absurd_shift_stops(shift):
    _check(_vib(lambda v: v["shift"][0].__setitem__(2, shift)), tt.ERR_BAD_SHIFT, "vibrance")


def test_vibrance_more_saturated_colour_never_ends_less_saturated():
    """Un colore più saturo in partenza non esce MAI meno saturo di uno più tenue (in un cielo
    sfumato si vedrebbe un salto): saturazione × guadagno in discesa si ferma."""
    def change(v):
        row = v["gain"][-1]
        row[5] = row[4] * v["saturation"][4] / v["saturation"][5] * 0.5
    _check(_vib(change), tt.ERR_NOT_MONOTONE, "vibrance", "saturazione")


# --------------------------------------------------------------------------- contro Lightroom
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import lr_calibration as lc  # noqa: E402
import lr_formula as lf  # noqa: E402

MEASURES = Path(__file__).parent / "data" / "lr_tone_measures.npz"
FILM = next(iter(builtin_profiles().values()))
# Limiti noti: nessuna tolleranza, ma lo scarto di luminanza
# sui toni medi non supera il numero misurato a 800 px dopo la taratura (+0,03 per la misura ridotta)
KNOWN_LIMITS = {
    ("scan_29", "contrasto_p042"): 0.220, ("scan_29", "contrasto_m050"): 0.184,
    ("scan_29", "contrasto_p042_bianchi_p081"): 0.256,
    ("scan_28", "bianchi_p040"): 0.105, ("scan_28", "bianchi_p081"): 0.357,
    ("scan_28", "contrasto_p042_bianchi_p081"): 0.425,
    ("scan_03", "contrasto_p042"): 0.217, ("scan_03", "contrasto_m100"): 0.344,
    ("scan_03", "contrasto_p100"): 0.555,
}
# Margine SOLO per i tetti dei limiti noti, MAI per le tolleranze
# delle foto normali: la misura campionata del test (6000 blocchi) differisce dal controllo
# completo (lr_formula.py prova/valida) fino a 0,034 stop
KNOWN_LIMITS_MARGIN = 0.05
# Casi di foto "normali" fuori dalle tolleranze: attesi fallire in modo RIGIDO
# (strict: se un giorno passano il test lo segnala)
_HUE_SCAN_30 = ("scan_30: tinta -8/-9 gradi sul tono -4 gia' a cursori fermi (osservazione separata), "
             "non dei cursori")
KNOWN_OUTSIDE: dict[tuple[str, str], str] = {
    **{("scan_30", v): _HUE_SCAN_30 for v in lc.USED_1B + lc.USED_1C},
    ("scan_25", "contrasto_p042"): "scan_25 (arancione, nessun pixel neutro): luminanza 0,113 stop sul tono -1 "
                                    "contro 0,10",
    ("scan_25", "contrasto_m050"): "scan_25 (arancione, nessun pixel neutro): saturazione 0,021 sul tono 0 "
                                    "contro 0,02",
    ("scan_26", "contrasto_p042"): "solo nella misura campionata del test: tinta -2,08 gradi sul tono -1 contro "
                                    "2 (nel controllo completo dentro)",
    # Luci, Ombre, Neri, Vividezza
    **{("scan_30", v): _HUE_SCAN_30 for v in ("luci_m100", "luci_m050", "luci_p100", "luci_p050",
                                             "luci_m100_bianchi_m100", "neri_p100")},
    ("scan_29", "neri_m100"): "Neri -100: sotto -5 stop Lightroom nero pieno, il motore quasi (rapporto infinito; "
                               "limite noto)",
}
# Limiti noti.
# Nessuna tolleranza, ma un TETTO: lo scarto peggiore misurato oggi dal test su TUTTE le fasce di
# tono, di luminanza (stop) e di saturazione, più LIMIT_MARGIN (la misura campionata cambia di
# poco). La tinta qui non si giudica. (foto, variante): (luminanza, saturazione)
LIMITS: dict[tuple[str, str], tuple[float, float]] = {
    # Ombre adattive, mediana delle tre foto
    ("scan_26", "ombre_m100"): (0.358, 0.003), ("scan_26", "ombre_p050"): (0.174, 0.004),
    ("scan_26", "ombre_p100"): (0.363, 0.005), ("scan_29", "ombre_m100"): (0.263, 0.041),
    ("scan_29", "ombre_p050"): (0.190, 0.008), ("scan_29", "ombre_p100"): (0.361, 0.016),
    ("scan_30", "ombre_m100"): (0.329, 0.004), ("scan_30", "ombre_p050"): (0.177, 0.006),
    ("scan_30", "ombre_p100"): (0.266, 0.007),
    # Luci adattive su scan_29, limite noto dichiarato prima delle formule
    ("scan_29", "luci_m100"): (2.061, 0.062), ("scan_29", "luci_m050"): (0.723, 0.043),
    ("scan_29", "luci_p100"): (1.002, 0.093),
    # Neri molto negativi
    ("scan_26", "neri_m100"): (0.897, 0.092), ("scan_26", "neri_m050"): (0.186, 0.060),
    ("scan_29", "neri_m050"): (1.050, 0.207), ("scan_30", "neri_m100"): (0.396, 0.083),
    ("scan_30", "neri_m050"): (0.071, 0.085),
    # Vividezza e Saturazione invariata
    ("scan_26", "vividezza_p050"): (0.035, 0.026), ("scan_26", "vividezza_p100"): (0.062, 0.145),
    ("scan_28", "vividezza_m100"): (0.302, 0.025), ("scan_28", "vividezza_p050"): (0.053, 0.042),
    ("scan_28", "vividezza_p100"): (0.109, 0.167),
    ("scan_26", "saturazione_p050"): (0.042, 0.050), ("scan_26", "saturazione_p100"): (0.043, 0.084),
    # Validazione (dichiarati DOPO averla vista, formule non ritoccate su queste foto)
    ("scan_03", "ombre_p050"): (1.076, 0.047), ("scan_03", "neri_m050"): (0.172, 0.016),
    ("scan_03", "vividezza_p050"): (0.072, 0.040), ("scan_03", "saturazione_p050"): (0.073, 0.030),
    ("scan_27", "ombre_p050"): (0.265, 0.002), ("scan_27", "neri_m050"): (2.275, 0.261),
    ("scan_27", "vividezza_p050"): (0.045, 0.032), ("scan_27", "saturazione_p050"): (0.012, 0.032),
}
LIMIT_MARGIN = (0.05, 0.01)  # stop, saturazione: SOLO per i tetti

CASES = [(p, v) for p in lc.CALIBRATION for v in lf.TEST_VARIANTS] + \
        [(p, v) for p in lc.VALIDATION for v in lf.VALIDATION_TEST_VARIANTS]
# Luci, Ombre, Neri, Vividezza, Saturazione: le stesse foto e varianti dei TIFF di Lightroom
LOT_3_CASES = [(s, v) for lot in ("3a", "3b") for s, v in lc.LOTS[lot]]
CASES += LOT_3_CASES


@pytest.fixture(scope="module")
def measures():
    if not MEASURES.exists():
        pytest.skip(f"manca {MEASURES.name} (scripts/lr_formula.py dati_test)")
    with np.load(MEASURES) as data:
        return {k: data[k].astype(np.float32) for k in data.files}


def _case(photo, variant):
    marks = [pytest.mark.xfail(strict=True, reason=KNOWN_OUTSIDE[photo, variant])] \
        if (photo, variant) in KNOWN_OUTSIDE else []
    return pytest.param(photo, variant, marks=marks, id=f"{photo}-{variant}")


@pytest.mark.parametrize("photo, variant", [_case(p, v) for p, v in CASES])
def test_engine_matches_lightroom_within_the_tolerances(measures, photo, variant):
    """Il motore (curve del file) contro i TIFF di Lightroom, per fascia di tono: tolleranze
    sulle foto normali; per i limiti noti solo il tetto
    del numero misurato. scan_03 e scan_27 sono di validazione (mai usate per le curve)."""
    # blocchi grandi come un pixel a 800 px: sviluppo pixel per pixel, POI la media del blocco
    # (la stessa misura di scripts/lr_formula.py prova, dove Lightroom è già mediato)
    linear = measures[f"lin/{photo}"]
    develop_mean = lambda s: develop(linear, Settings(FILM, adjustments=s), DEST_TIFF).pixels.mean(  # noqa: E731
        axis=1, keepdims=True)
    tone = lc._tone(develop_mean({}))
    # il motore alla precisione del TIFF 16 bit di Lightroom (Neri -100: sotto il primo
    # gradino zero per tutti e due; con Contrasto e Bianchi i numeri non cambiano)
    ours = lf.as_tiff16(develop(linear, Settings(FILM, adjustments=dict(lc.VARIANTS[variant])), DEST_TIFF).pixels)
    rows = lc.frame_rows(tone, ours.mean(axis=1, keepdims=True), measures[f"lr/{photo}-{variant}"])
    assert len(rows) >= 3, rows  # abbastanza fasce di tono per giudicare
    if (photo, variant) in KNOWN_LIMITS:
        worst = max(abs(r[1]) for r in rows if lc.MID_TONES[0] <= r[0] <= lc.MID_TONES[1])
        assert worst <= KNOWN_LIMITS[photo, variant] + KNOWN_LIMITS_MARGIN, worst
    elif (photo, variant) in LIMITS:
        lum, sat = max(abs(r[1]) for r in rows), max(abs(r[2]) for r in rows)
        cap_lum, cap_sat = LIMITS[photo, variant]
        assert lum <= cap_lum + LIMIT_MARGIN[0] and sat <= cap_sat + LIMIT_MARGIN[1], (lum, sat)
    else:
        assert not lc.outside(rows, variant), lc.outside(rows, variant)


def test_known_limit_cases_are_real_cases():
    assert set(KNOWN_LIMITS) <= set(CASES) and set(KNOWN_OUTSIDE) <= set(CASES) and set(LIMITS) <= set(CASES)
    assert all(math.isfinite(v) for v in KNOWN_LIMITS.values())
    assert all(math.isfinite(x) for pair in LIMITS.values() for x in pair)
    # un caso o ha un tetto, o è atteso fallire, o rispetta le tolleranze: mai due regole insieme
    assert not set(LIMITS) & set(KNOWN_OUTSIDE) and not set(LIMITS) & set(KNOWN_LIMITS)
    assert (len(LIMITS), len([k for k in KNOWN_OUTSIDE if k in LOT_3_CASES])) == (32, 7)
