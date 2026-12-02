"""Test delle regolazioni a moduli (core/adjustments/)."""

import numpy as np
import pytest

from camera_oscura.core import adjustments
from camera_oscura.core.adjustments import (
    ERR_DUPLICATE_ID,
    ERR_INVALID_RULE,
    ERR_INVALID_VALUE,
    ERR_STAGE_ORDER,
    ERR_UNKNOWN_PARAMETER,
    PANEL_BASIC,
    PANEL_CHANNEL_BALANCE,
    STAGE_CONVERSION,
    STAGE_DEVELOPMENT,
    AdjustmentError,
    Module,
    Parameter,
    Registry,
)
from camera_oscura.core.adjustments.basic import MIDDLE_GREY, white_balance_matrix
from camera_oscura.core.color import PROPHOTO_LUMINANCE, planckian_xy


def _pixels(*rgb) -> np.ndarray:
    """Immagine 1 x N di colori dati: _pixels((r, g, b), (r, g, b), ...)."""
    return np.array([rgb], dtype=np.float32)


def _grey(value: float) -> np.ndarray:
    return _pixels((value, value, value))


def _random_image(seed: int = 0) -> np.ndarray:
    # Valori anche oltre il bianco, come escono dall'inversione
    return np.random.default_rng(seed).uniform(0.0, 1.5, (16, 16, 3)).astype(np.float32)


# ---------------------------------------------------------------------------
# Registro
# ---------------------------------------------------------------------------
def test_basic_panel_has_the_ten_sliders_in_lightroom_order():
    ids = [p.id for m in adjustments.modules(PANEL_BASIC) for p in m.parameters]
    assert ids == [
        "temperature", "tint", "exposure", "contrast", "highlights",
        "shadows", "whites", "blacks", "vibrance", "saturation",
    ]


def test_channel_balance_panel():
    ids = [p.id for m in adjustments.modules(PANEL_CHANNEL_BALANCE) for p in m.parameters]
    assert ids == ["balance_red", "balance_green", "balance_blue"]


def test_every_parameter_is_ready_for_the_interface():
    for module in adjustments.modules():
        assert module.label
        for p in module.parameters:
            assert p.label and p.help
            assert p.minimum < p.maximum
            assert p.minimum <= p.default <= p.maximum


def test_defaults_change_nothing_and_never_touch_the_original():
    image = _random_image()
    original = image.copy()
    result = adjustments.apply(image, {})
    assert result is not image
    np.testing.assert_array_equal(result, original)
    # Anche con regolazioni vere l'originale resta com'era
    adjustments.apply(image, {"exposure": 1.0, "saturation": 50, "contrast": 30})
    np.testing.assert_array_equal(image, original)


def test_check_fills_defaults_and_refuses_bad_values():
    values = adjustments.check({"exposure": 1})
    assert values["exposure"] == 1.0 and values["contrast"] == 0.0
    assert len(values) == 16  # 10 del pannello Base + 3 del bilanciamento canali + 3 della grana

    def code(settings) -> str:
        with pytest.raises(AdjustmentError) as info:
            adjustments.check(settings)
        return info.value.code

    assert code({"clarity": 10}) == ERR_UNKNOWN_PARAMETER
    assert code({"exposure": 6}) == ERR_INVALID_VALUE
    assert code({"contrast": "molto"}) == ERR_INVALID_VALUE
    assert code({"contrast": True}) == ERR_INVALID_VALUE
    assert code({"contrast": float("nan")}) == ERR_INVALID_VALUE


def test_modules_run_in_order_and_neutral_ones_are_skipped():
    calls = []

    def recorder(name):
        def apply(image, values):
            calls.append(name)
            return image
        return apply

    registry = Registry()
    for name, order in (("second", 20), ("first", 10), ("third", 30)):
        registry.register(Module(name, name, PANEL_BASIC, STAGE_CONVERSION, order,
                                 (Parameter(f"{name}_amount", "x", -1, 1),), recorder(name)))
    registry.apply(_grey(0.5), {"first_amount": 1, "second_amount": 1, "third_amount": 1})
    assert calls == ["first", "second", "third"]

    calls.clear()
    registry.apply(_grey(0.5), {"second_amount": 0.5})
    assert calls == ["second"]


def test_duplicate_ids_are_refused():
    registry = Registry()
    registry.register(Module("a", "A", PANEL_BASIC, STAGE_CONVERSION, 1,
                             (Parameter("x", "X", 0, 1),), None))
    with pytest.raises(AdjustmentError) as info:
        registry.register(Module("a", "A", PANEL_BASIC, STAGE_CONVERSION, 2, (), None))
    assert info.value.code == ERR_DUPLICATE_ID
    with pytest.raises(AdjustmentError) as info:
        registry.register(Module("b", "B", PANEL_BASIC, STAGE_CONVERSION, 2,
                                 (Parameter("x", "X", 0, 1),), None))
    assert info.value.code == ERR_DUPLICATE_ID


# ---------------------------------------------------------------------------
# Regole di scrittura: fase e campo XMP
# ---------------------------------------------------------------------------
def test_writing_rules_of_the_app_modules():
    """La tabella completa: chi va sempre nei pixel e chi nel DNG diventa un campo XMP."""
    rules = {p.id: (m.stage, p.xmp) for m in adjustments.modules() for p in m.parameters}
    assert rules == {
        "balance_red": (STAGE_CONVERSION, ""),
        "balance_green": (STAGE_CONVERSION, ""),
        "balance_blue": (STAGE_CONVERSION, ""),
        "temperature": (STAGE_DEVELOPMENT, "crs:Temperature"),
        "tint": (STAGE_DEVELOPMENT, "crs:Tint"),
        "exposure": (STAGE_DEVELOPMENT, "crs:Exposure2012"),
        "contrast": (STAGE_DEVELOPMENT, "crs:Contrast2012"),
        "highlights": (STAGE_DEVELOPMENT, "crs:Highlights2012"),
        "shadows": (STAGE_DEVELOPMENT, "crs:Shadows2012"),
        "whites": (STAGE_DEVELOPMENT, "crs:Whites2012"),
        "blacks": (STAGE_DEVELOPMENT, "crs:Blacks2012"),
        "vibrance": (STAGE_DEVELOPMENT, "crs:Vibrance"),
        "saturation": (STAGE_DEVELOPMENT, "crs:Saturation"),
        "grain_amount": (STAGE_DEVELOPMENT, "crs:GrainAmount"),
        "grain_size": (STAGE_DEVELOPMENT, "crs:GrainSize"),
        "grain_roughness": (STAGE_DEVELOPMENT, "crs:GrainFrequency"),
    }


def test_xmp_values_has_every_development_slider_with_the_same_number():
    fields = adjustments.xmp_values({"exposure": 0.5, "contrast": -20, "balance_red": 40})
    assert fields["crs:Exposure2012"] == 0.5
    assert fields["crs:Contrast2012"] == -20
    assert fields["crs:Saturation"] == 0  # anche quelli al default
    assert len(fields) == 13  # Base + grana; il bilanciamento canali (conversione) non c'è
    with pytest.raises(AdjustmentError):
        adjustments.xmp_values({"exposure": 99})


def test_apply_by_stage_is_the_same_as_apply_all():
    image = _random_image(3)
    settings = {"balance_green": 30, "exposure": 0.4, "contrast": 25, "vibrance": 20}
    converted = adjustments.apply(image, settings, stage=STAGE_CONVERSION)
    both = adjustments.apply(converted, settings, stage=STAGE_DEVELOPMENT)
    np.testing.assert_array_equal(both, adjustments.apply(image, settings))


def _noop(image, values):
    return image


def test_development_slider_needs_an_xmp_field():
    registry = Registry()
    with pytest.raises(AdjustmentError) as info:
        registry.register(Module("m", "M", PANEL_BASIC, STAGE_DEVELOPMENT, 1,
                                 (Parameter("x", "X", 0, 1),), _noop))
    assert info.value.code == ERR_INVALID_RULE


def test_conversion_slider_cannot_have_an_xmp_field():
    registry = Registry()
    with pytest.raises(AdjustmentError) as info:
        registry.register(Module("m", "M", PANEL_BASIC, STAGE_CONVERSION, 1,
                                 (Parameter("x", "X", 0, 1, xmp="crs:X"),), _noop))
    assert info.value.code == ERR_INVALID_RULE


def test_unknown_stage_is_refused():
    with pytest.raises(AdjustmentError) as info:
        Registry().register(Module("m", "M", PANEL_BASIC, "creative", 1, (), _noop))
    assert info.value.code == ERR_INVALID_RULE


def test_same_xmp_field_twice_is_refused():
    registry = Registry()
    registry.register(Module("a", "A", PANEL_BASIC, STAGE_DEVELOPMENT, 1,
                             (Parameter("x", "X", 0, 1, xmp="crs:X"),), _noop))
    with pytest.raises(AdjustmentError) as info:
        registry.register(Module("b", "B", PANEL_BASIC, STAGE_DEVELOPMENT, 2,
                                 (Parameter("y", "Y", 0, 1, xmp="crs:X"),), _noop))
    assert info.value.code == ERR_DUPLICATE_ID


def test_conversion_must_come_before_development():
    """Nel DNG Lightroom sviluppa DOPO la conversione già nei pixel: nei JPEG l'ordine
    deve essere lo stesso, quindi una conversione dopo uno sviluppo è rifiutata."""
    registry = Registry()
    registry.register(Module("dev", "D", PANEL_BASIC, STAGE_DEVELOPMENT, 20,
                             (Parameter("x", "X", 0, 1, xmp="crs:X"),), _noop))
    with pytest.raises(AdjustmentError) as info:
        registry.register(Module("conv", "C", PANEL_BASIC, STAGE_CONVERSION, 30, (), _noop))
    assert info.value.code == ERR_STAGE_ORDER
    registry.register(Module("conv", "C", PANEL_BASIC, STAGE_CONVERSION, 10, (), _noop))
    with pytest.raises(AdjustmentError) as info:
        registry.register(Module("dev2", "D2", PANEL_BASIC, STAGE_DEVELOPMENT, 5,
                                 (Parameter("y", "Y", 0, 1, xmp="crs:Y"),), _noop))
    assert info.value.code == ERR_STAGE_ORDER


def test_parameter_default_must_be_in_range():
    with pytest.raises(ValueError):
        Parameter("x", "X", minimum=0, maximum=10, default=20)


# ---------------------------------------------------------------------------
# Bilanciamento canali
# ---------------------------------------------------------------------------
def test_channel_balance_moves_only_the_midtones():
    image = _pixels((0, 0, 0), (0.18, 0.18, 0.18), (1, 1, 1), (2, 2, 2))
    out = adjustments.apply(image, {"balance_red": 50})
    np.testing.assert_allclose(out[0, 0], 0.0)  # il nero resta nero
    np.testing.assert_allclose(out[0, 2], 1.0, rtol=1e-6)  # il bianco resta bianco
    assert out[0, 1, 0] > 0.18  # il grigio diventa un po' più rosso
    np.testing.assert_allclose(out[0, 1, 1:], 0.18, rtol=1e-6)  # verde e blu fermi
    assert out[0, 3, 0] > 1.0  # oltre il bianco: non tagliato


# ---------------------------------------------------------------------------
# Temperatura e tinta (i conti del formato DNG sono in test_white_balance.py)
# ---------------------------------------------------------------------------
def test_planckian_locus_matches_known_lights():
    # Illuminante A (lampadina a incandescenza, 2856 K): x = 0,4476, y = 0,4074
    x, y = planckian_xy(2856)
    assert abs(x - 0.4476) < 0.001 and abs(y - 0.4074) < 0.001


def test_white_balance_sliders_are_in_kelvin_and_lightroom_tint():
    temperature = adjustments.parameter("temperature")
    tint = adjustments.parameter("tint")
    assert (temperature.minimum, temperature.maximum, temperature.default) == (2000, 50000, 5002)
    assert temperature.unit == "K"
    assert (tint.minimum, tint.maximum, tint.default) == (-150, 150, 10)


def test_temperature_warms_and_cools():
    grey = _grey(0.18)
    warm = adjustments.apply(grey, {"temperature": 7500})[0, 0]
    cool = adjustments.apply(grey, {"temperature": 3500})[0, 0]
    assert warm[0] > warm[2]  # più rosso che blu
    assert cool[2] > cool[0]  # più blu che rosso


def test_tint_towards_magenta_and_green():
    grey = _grey(0.18)
    magenta = adjustments.apply(grey, {"tint": 60})[0, 0]
    green = adjustments.apply(grey, {"tint": -40})[0, 0]
    assert magenta[1] < min(magenta[0], magenta[2])
    assert green[1] > max(green[0], green[2])


def test_white_balance_matrix_is_used_by_the_module():
    image = _random_image(4)
    out = adjustments.apply(image, {"temperature": 4100, "tint": -5})
    expected = np.einsum("ij,hwj->hwi", white_balance_matrix(4100, -5).astype(np.float32), image)
    np.testing.assert_allclose(out, expected, rtol=1e-6)


# ---------------------------------------------------------------------------
# Esposizione
# ---------------------------------------------------------------------------
def test_exposure_in_stops_without_clipping():
    image = _pixels((0.1, 0.2, 0.3), (0.8, 0.9, 1.2))
    np.testing.assert_allclose(adjustments.apply(image, {"exposure": 1}), image * 2, rtol=1e-6)
    np.testing.assert_allclose(adjustments.apply(image, {"exposure": -2}), image / 4, rtol=1e-6)


# ---------------------------------------------------------------------------
# Toni
# ---------------------------------------------------------------------------
def _grey_ramp(low: float, high: float, count: int) -> tuple[np.ndarray, np.ndarray]:
    stops = np.linspace(low, high, count)
    values = (MIDDLE_GREY * 2.0**stops).astype(np.float32)
    return stops, np.repeat(values[None, :, None], 3, axis=2)


@pytest.mark.parametrize("contrast", [-100, -50, 42, 100])
def test_contrast_pivots_near_minus_06_stop_like_lightroom_and_spreads_the_rest(contrast):
    """In Lightroom il tono che il Contrasto lascia fermo NON è il grigio 18% ma
    circa 0,6 stop sotto (misurato sulle foto normali). Sotto si scurisce e sopra si schiarisce
    (Contrasto positivo), il contrario con il negativo."""
    stops, ramp = _grey_ramp(-3.0, 1.0, 801)
    shift = np.log2(adjustments.apply(ramp, {"contrast": contrast})[0, :, 0] / ramp[0, :, 0])
    crossing = np.flatnonzero(np.diff(np.sign(shift)) != 0)
    assert len(crossing) == 1, crossing  # un solo punto fermo
    pivot = stops[crossing[0]]
    assert -0.8 <= pivot <= -0.4, pivot
    sign = np.sign(contrast)
    assert np.all(sign * shift[stops < pivot - 0.05] < 0)  # i toni sotto si allontanano...
    assert np.all(sign * shift[stops > pivot + 0.05] > 0)  # ...e quelli sopra pure


def test_each_zone_slider_moves_its_zone():
    dark, light = _grey(0.04), _grey(0.5)
    assert adjustments.apply(dark, {"shadows": 50})[0, 0, 0] > 0.04
    assert adjustments.apply(light, {"highlights": -50})[0, 0, 0] < 0.5
    assert adjustments.apply(_grey(1.0), {"whites": 50})[0, 0, 0] > 1.0
    assert adjustments.apply(_grey(0.004), {"blacks": -50})[0, 0, 0] < 0.004
    # Come in Lightroom Luci e Ombre spostano un po' anche il grigio medio
    # (misurato: circa 0,12 e 0,16 stop a ±100), ma molto meno della loro zona.
    for key, zone in (("highlights", 2.0), ("shadows", -3.0)):
        grey = np.log2(adjustments.apply(_grey(MIDDLE_GREY), {key: 100})[0, 0, 0] / MIDDLE_GREY)
        level = MIDDLE_GREY * 2.0 ** zone
        own = np.log2(adjustments.apply(_grey(level), {key: 100})[0, 0, 0] / level)
        assert 0.0 < grey < 0.25 and own > 2 * grey, (key, grey, own)


def test_tone_never_goes_backwards():
    """TUTTI i cursori dei toni insieme (curve misurate in Lightroom): su una rampa di
    grigi da -20 a +8 stop un tono più chiaro resta più chiaro (mai indietro), e i numeri restano
    finiti e positivi."""
    stops, ramp = _grey_ramp(-20.0, 8.0, 5000)
    rng = np.random.default_rng(1)
    keys = ("contrast", "highlights", "shadows", "whites", "blacks")
    extremes = [dict(zip(keys, v)) for v in ((100, -100, 100, -100, 100), (-100, 100, -100, 100, -100),
                                              (100, 0, 0, 100, 0), (-100, 0, 0, -100, 0), (42, 0, 0, 81, 0))]
    for settings in extremes + [dict(zip(keys, rng.uniform(-100, 100, 5))) for _ in range(50)]:
        out = adjustments.apply(ramp, settings)[0, :, 0]
        # mai indietro; ammesso solo l'arrotondamento dei float32 (1e-6 relativo) nei tratti piatti
        # (Neri -100: le ombre profonde vanno a nero, come in Lightroom)
        assert np.all(np.diff(out) >= -1e-6 * out[:-1]), settings
        assert np.all(np.isfinite(out)) and np.all(out > 0), settings


def test_zones_and_negative_whites_keep_colours_and_do_not_clip():
    """Luci, Ombre, Neri e Bianchi negativi (come in Lightroom) non cambiano la tinta né la
    saturazione: un fattore uguale sui tre canali. Il Contrasto no: alza la saturazione
    (test qui sotto)."""
    image = _pixels((0.6, 0.3, 0.1), (3.0, 2.0, 1.5), (0, 0, 0))
    out = adjustments.apply(image, {"highlights": -60, "shadows": 30, "blacks": 15, "whites": -30})
    # Stesso rapporto tra i canali = stessa tinta
    np.testing.assert_allclose(out[0, 0] / out[0, 0, 0], image[0, 0] / image[0, 0, 0], rtol=1e-5)
    assert out[0, 1, 0] > 1.0  # luci oltre il bianco ancora oltre il bianco
    assert np.all(np.isfinite(out)) and np.all(out[0, 2] == 0)


def _saturation(rgb: np.ndarray) -> np.ndarray:
    return 1.0 - rgb.min(axis=-1) / rgb.max(axis=-1)


@pytest.mark.parametrize("settings, more_saturated", [
    ({"contrast": 42}, True), ({"contrast": 100}, True), ({"whites": 81}, True),
    ({"contrast": 42, "whites": 81}, True), ({"contrast": -50}, False),
    ({"blacks": -50}, True),  # Neri negativi, misurato in Lightroom (saturazione fino a +0,6)
])
def test_contrast_and_positive_whites_change_saturation_like_lightroom(settings, more_saturated):
    """In Lightroom il Contrasto positivo e i Bianchi positivi rendono i colori più
    saturi (il negativo meno), la tinta resta quella. Curva sul canale più alto e sul più basso,
    quello di mezzo in proporzione: i grigi restano grigi, il nero resta nero, le luci oltre il
    bianco restano oltre il bianco (nessun taglio)."""
    colours = _pixels((0.30, 0.15, 0.05), (0.10, 0.20, 0.30), (0.05, 0.12, 0.04))
    out = adjustments.apply(colours, settings)
    change = _saturation(out[0]) - _saturation(colours[0])
    assert np.all(change > 0.005) if more_saturated else np.all(change < -0.005), change
    # stessa tinta: l'ordine dei canali non cambia e il canale di mezzo resta in proporzione
    np.testing.assert_array_equal(np.argsort(out[0], axis=1), np.argsort(colours[0], axis=1))
    mid = lambda x: (np.sort(x)[1] - x.min()) / (x.max() - x.min())  # noqa: E731
    for before, after in zip(colours[0], out[0]):
        assert mid(after) == pytest.approx(mid(before), abs=1e-5)
    extremes = adjustments.apply(_pixels((0.4, 0.4, 0.4), (3.0, 2.0, 1.5), (0, 0, 0)), settings)
    assert np.ptp(extremes[0, 0]) < 1e-6  # il grigio resta grigio
    assert extremes[0, 1, 0] > 1.0 and np.all(extremes[0, 2] == 0)
    assert np.all(np.isfinite(out)) and np.all(out >= 0)


# ---------------------------------------------------------------------------
# Vividezza e saturazione
# ---------------------------------------------------------------------------
def test_saturation_extremes():
    colour = _pixels((0.6, 0.3, 0.1))
    luminance = float(PROPHOTO_LUMINANCE @ colour[0, 0])
    bw = adjustments.apply(colour, {"saturation": -100})[0, 0]
    np.testing.assert_allclose(bw, luminance, rtol=1e-5)  # bianco e nero
    strong = adjustments.apply(colour, {"saturation": 50})[0, 0]
    assert strong[0] - strong[2] > 0.6 - 0.1


def test_saturation_leaves_greys_alone_and_never_goes_below_zero():
    grey = _grey(0.3)
    np.testing.assert_allclose(adjustments.apply(grey, {"saturation": 100, "vibrance": 100}),
                               grey, rtol=1e-5)
    image = _random_image(2)
    out = adjustments.apply(image, {"saturation": 100, "vibrance": 100})
    assert out.min() >= -1e-6


def test_vibrance_prefers_muted_colours():
    muted, strong = _pixels((0.35, 0.3, 0.25)), _pixels((0.6, 0.15, 0.05))

    def spread(rgb):
        return rgb[0] - rgb[2]

    gain_muted = spread(adjustments.apply(muted, {"vibrance": 50})[0, 0]) / spread(muted[0, 0])
    gain_strong = spread(adjustments.apply(strong, {"vibrance": 50})[0, 0]) / spread(strong[0, 0])
    assert gain_muted > gain_strong > 1.0
