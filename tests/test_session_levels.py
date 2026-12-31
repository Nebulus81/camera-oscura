"""Livelli del rullino con più sessioni: una sessione con la base sbagliata usa i livelli di ogni foto.

Se TUTTI i fotogrammi trovati di una sessione sono più chiari della sua base, la base è sbagliata e
i livelli presi dalle altre sessioni non valgono per lei: le foto sarebbero verdi o nere. In tutti gli
altri casi (sessione sottoesposta, fotogrammi non trovati, un solo fotogramma buono) valgono quelli del rullino.
Rullini finti: negativi sfumati con densità note, base "misurata" giusta o sbagliata apposta.

In fondo, i fotogrammi NON trovati: livelli e margine delle luci si misurano sulla parte centrale
della scansione. Con i bordi neri del supporto nel conto, nel DNG resterebbero poche decine di livelli.
"""

import json
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from camera_oscura.catalog.catalog import Catalog
from camera_oscura.catalog.thumbnails import build_thumbnails
from camera_oscura.core import roll_batch
from camera_oscura.core.export.dng import dng_data
from camera_oscura.core.film_base import FilmBase
from camera_oscura.core.geometry import FrameDetection, GeometrySettings, ManualCrop
from camera_oscura.core.render import DEST_DNG, DEST_JPEG, DEST_PREVIEW, DEST_TIFF, convert
from camera_oscura.core.roll_analysis import WARN_NO_FRAMES
from camera_oscura.core.roll_batch import (
    WARN_OWN_LEVELS, FrameSpec, ImportSession, RollSpec, RollSpecError, SessionSpec, find_sessions, import_roll_data,
    measure_roll, measured_from_dict, measures_to_dict,
)
from test_framing import BASE, STRAIGHT, XYZ_TO_CAMERA, _settings

NOT_FOUND = FrameDetection(corners=None)
WRONG = 0.4  # base misurata troppo scura: tutte le densità scendono di 0,4
DENSE = ManualCrop(0.88, 0.5, 0.1, 0.1)  # ritaglio stretto sulla parte più densa: sembra una foto valida


def _pixels(low: float, high: float, light: float = 1.0) -> np.ndarray:
    """Un negativo con densità da `low` (a sinistra) a `high` (a destra)."""
    density = np.linspace(low, high, 400, dtype=np.float32)[None, :, None] * np.array([0.85, 1.0, 1.15], np.float32)
    return np.broadcast_to(light * np.array(BASE, np.float32) * 10.0 ** -density, (300, 400, 3)).astype(np.float32).copy()


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """Costruisce un rullino: nome -> (sessione, pixel, luce, quanto è sbagliata la base, trovato)."""
    scans = {}
    info = SimpleNamespace(xyz_to_camera=XYZ_TO_CAMERA)

    def item_of(pixels):
        return next(i for i in scans.values() if i[0] is pixels)

    def base_auto(pixels, *_a, **_k):
        _px, light, wrong, _found = item_of(pixels)
        rgb = tuple(float(v * light * 10.0 ** -wrong) for v in BASE)
        return SimpleNamespace(base=FilmBase(rgb, 0.0, 0.0, 1), warnings=lambda: [])

    monkeypatch.setattr(roll_batch, "load_linear", lambda path, half_size=False: SimpleNamespace(
        pixels=scans[path.stem][0], info=info, name=path.stem))
    monkeypatch.setattr(roll_batch, "find_base_auto", base_auto)
    monkeypatch.setattr(roll_batch, "detect_frame", lambda pixels, *_a, **_k: STRAIGHT if item_of(pixels)[3] else NOT_FOUND)

    def build(frames: dict) -> RollSpec:
        for name, (_session, low, high, light, wrong, found, *border) in frames.items():
            pixels = _pixels(low, high, light)
            if border:  # il supporto nero attorno alla pellicola: quasi nessuna luce
                y, x = int(300 * border[0]), int(400 * border[0])
                holder = np.full_like(pixels, 1e-4)
                holder[y:300 - y, x:400 - x] = pixels[y:300 - y, x:400 - x]
                pixels = holder
            scans[name] = (pixels, light, wrong, found)
        sessions = {s: SessionSpec(s, tmp_path) for s in dict.fromkeys(f[0] for f in frames.values())}
        return RollSpec("generic-c41", sessions,
                        tuple(FrameSpec(f[0], tmp_path / f"{n}.CR3") for n, f in frames.items()))

    return build


GOOD = {"G1": ("good", 0.05, 1.1, 1.0, 0.0, True), "G2": ("good", 0.1, 1.3, 1.0, 0.0, True)}
BAD = {"B1": ("bad", 0.0, 0.9, 1.0, WRONG, True), "B2": ("bad", 0.1, 1.2, 1.0, WRONG, True)}
LOST = {"L1": ("bad", 0.0, 1.0, 1.0, WRONG, False)}  # come i fotogrammi senza ritaglio valido


def _measure(spec, crops=None):
    return measure_roll(spec, progress=None, manual_crops=crops)


def _converted(measured, name, destination=DEST_PREVIEW, **settings):
    frame = next(f for f in measured.spec.frames if f.name == name)
    return convert(measured.scan_for(frame), _settings(**settings), destination)


def _same(a, b) -> bool:
    return a.levels == b.levels and a.baseline_exposure == b.baseline_exposure and np.array_equal(a.pixels, b.pixels)


@pytest.mark.parametrize("destination", [DEST_PREVIEW, DEST_JPEG, DEST_TIFF, DEST_DNG])
def test_session_with_a_wrong_base_uses_the_levels_of_each_frame(fake, destination):
    """ERRORE VOLUTO: una sessione senza nessuna foto valida non prende i livelli dell'altra."""
    measured = _measure(fake({**GOOD, **BAD, **LOST}))
    assert measured.roll.used == ("G1", "G2") and measured.own_levels == {"bad"}
    for name in (*BAD, *LOST):
        mine = _converted(measured, name, destination)
        assert mine.levels != measured.roll.levels
        assert _same(mine, _converted(measured, name, destination, use_roll_levels=False))


def test_the_other_session_does_not_change(fake):
    alone, both = _measure(fake(GOOD)), _measure(fake({**GOOD, **BAD}))
    assert both.roll.levels == alone.roll.levels and both.roll.median == alone.roll.median
    for name in GOOD:
        assert _converted(both, name).levels == both.roll.levels
        assert _same(_converted(both, name), _converted(alone, name))


def test_the_warning_is_on_the_roll_and_on_the_frames_of_that_session(fake):
    measured = _measure(fake({**GOOD, **BAD, **LOST}))
    assert WARN_OWN_LEVELS in measured.roll.warnings
    assert {n for n, m in measured.frames.items() if WARN_OWN_LEVELS in m.warnings} == {"B1", "B2", "L1"}


@pytest.mark.parametrize("second", [
    {**BAD, "ONE": ("bad", 0.6, 1.4, 1.0, WRONG, True)},  # un solo fotogramma valido
    {"U1": ("dark", 0.05, 1.0, 0.1, 0.0, True)},  # sottoesposta di oltre 3 stop, ma con la base giusta
    {"N1": ("lost", 0.05, 1.0, 1.0, 0.0, False), "N2": ("lost", 0.1, 1.2, 1.0, 0.0, False)},  # nessuno trovato
], ids=["one_valid", "underexposed", "none_found"])
def test_other_sessions_keep_the_roll_levels(fake, second):
    measured = _measure(fake({**GOOD, **second}))
    assert measured.own_levels == frozenset() and WARN_OWN_LEVELS not in measured.roll.warnings
    for name in second:
        assert _converted(measured, name).levels == measured.roll.levels
    assert "own_levels" not in measures_to_dict(measured)  # la voce si scrive solo se serve
    if "U1" in second:
        assert measured.roll.excluded == {"U1": "scan_underexposed"}


def test_roll_without_any_valid_frame(fake):
    """ERRORE VOLUTO: nessuna foto valida in tutto il rullino: livelli di ogni foto e un solo avviso."""
    measured = _measure(fake(BAD))
    assert measured.roll.levels is None and measured.roll.warnings == (WARN_NO_FRAMES,)
    assert not any(WARN_OWN_LEVELS in m.warnings for m in measured.frames.values())
    assert _same(_converted(measured, "B1"), _converted(measured, "B1", use_roll_levels=False))


@pytest.mark.parametrize("others", [GOOD, {}], ids=["two_sessions", "one_session"])
def test_a_tight_manual_crop_does_not_make_the_base_good(fake, others):
    """ERRORE VOLUTO: un ritaglio a mano stretto sulla parte densa sembra una foto valida. Non deve
    riportare gli altri ai livelli del rullino, né entrare nei livelli della sessione buona."""
    frames = {**others, **BAD, **LOST}
    plain, cropped = _measure(fake(frames)), _measure(fake(frames), {"L1": DENSE})
    stats = cropped.frames["L1"].stats
    assert min(stats.black) > 0  # da solo sembrerebbe valido
    assert cropped.own_levels == {"bad"} and "L1" not in cropped.roll.used
    assert cropped.roll.levels == plain.roll.levels
    for name in BAD:
        assert _same(_converted(cropped, name), _converted(plain, name))


def test_a_manual_crop_in_a_good_session_still_counts(fake):
    frames = {**GOOD, "L2": ("good", 0.0, 1.5, 1.0, 0.0, False)}
    assert "L2" in _measure(fake(frames), {"L2": ManualCrop(0.5, 0.5, 0.8, 0.8)}).roll.used


def test_saved_measures_keep_the_choice(fake):
    measured = _measure(fake({**GOOD, **BAD}))
    data = json.loads(json.dumps(measures_to_dict(measured)))
    again = measured_from_dict(measured.spec, data)
    assert again.own_levels == {"bad"}
    assert _same(_converted(again, "B1"), _converted(measured, "B1"))
    # Misure senza la voce: valgono i livelli del rullino, fino a "Rimisura il rullino"
    del data["own_levels"]
    old = measured_from_dict(measured.spec, data)
    assert old.own_levels == frozenset() and _converted(old, "B1").levels == measured.roll.levels


@pytest.mark.parametrize("broken", [3, "bad", [["bad"]], {"bad": 1}], ids=str)
def test_broken_saved_choice_is_refused(fake, broken):
    """ERRORE VOLUTO: file delle misure rovinato: "Rimisura il rullino", mai un crash."""
    measured = _measure(fake({**GOOD, **BAD}))
    data = {**measures_to_dict(measured), "own_levels": broken}
    with pytest.raises(RollSpecError) as error:
        measured_from_dict(measured.spec, data)
    assert error.value.code == "measures_outdated"


def test_folder_with_a_subfolder_from_import_to_thumbnails(fake, tmp_path):
    """Scansioni nella cartella e altre in una sua sottocartella (due sessioni)."""
    fake({**GOOD, **BAD})
    (tmp_path / "roll" / "sub").mkdir(parents=True)
    for name, folder in (("B1", "roll"), ("B2", "roll"), ("G1", "roll/sub"), ("G2", "roll/sub")):
        (tmp_path / folder / f"{name}.CR3").write_bytes(b"")
    root = tmp_path / "roll"
    data = import_roll_data(root, [ImportSession(f) for f in find_sessions(root)], "generic-c41")
    assert list(data["sessions"]) == ["roll", "sub"]
    with Catalog(tmp_path / "c" / "catalog.sqlite") as catalog:
        roll_id = catalog.add_roll(data, root, "x")
        settings = {f.name: catalog.frame_settings(roll_id, f.name) for f in catalog.frames(roll_id)}
        info = build_thumbnails(catalog.roll_spec(roll_id), settings, catalog.thumbnails, roll_id)
        assert info.used == 2 and WARN_OWN_LEVELS in info.warnings
        assert catalog.thumbnails.measures(roll_id)["own_levels"] == ["roll"]
        shown = {n: catalog.thumbnails.frame_info(roll_id, n) for n in settings}
        assert not any(i.error for i in shown.values())
        assert [n for n, i in shown.items() if WARN_OWN_LEVELS in i.warnings] == ["B1", "B2"]


# --------------------------------------------------------------------------- fotogrammi non trovati
HOLDER = {"H1": ("s", 0.05, 1.1, 1.0, 0.0, False, 0.06)}  # non trovato, con il supporto nero attorno
DESTINATIONS = [DEST_PREVIEW, DEST_JPEG, DEST_TIFF, DEST_DNG]


def _tones(converted) -> int:
    """I livelli diversi scritti nel DNG nella parte centrale della foto (canale che ne ha meno)."""
    data = dng_data(converted.pixels)[1][60:240, 80:320]
    return min(len(np.unique(data[..., c])) for c in range(3))


def _scan_of(measured, name):
    return measured.scan_for(next(f for f in measured.spec.frames if f.name == name))


def test_black_holder_does_not_squeeze_the_photo(fake):
    """ERRORE VOLUTO: bordi neri attorno a una foto non trovata. Misurando tutta la
    scansione la foto finirebbe in fondo ai 16 bit: a chiazze in Lightroom."""
    scan = _scan_of(_measure(fake(HOLDER)), "H1")
    assert scan.center_levels
    now, before = (convert(replace(scan, center_levels=c), _settings(), DEST_DNG) for c in (True, False))
    assert before.baseline_exposure > 8 and now.baseline_exposure < 4
    assert _tones(now) > 200 > 20 > _tones(before)  # la sfumatura finta ha 240 colonne
    # Gli stessi livelli di chi ritaglia a mano lasciando fuori i bordi
    by_hand = convert(replace(scan, center_levels=False, measured_crop=ManualCrop(0.5, 0.5, 0.8, 0.8)),
                      _settings(), DEST_DNG)
    assert now.levels == by_hand.levels


def test_highlights_are_the_same_in_every_destination(fake):
    scan = _scan_of(_measure(fake(HOLDER)), "H1")
    for geometry in (GeometrySettings(), GeometrySettings(rotation=1, flip=True)):
        stats = [convert(scan, _settings(geometry=geometry), d).highlights for d in DESTINATIONS]
        assert len({s.headroom_stops for s in stats}) == 1
        assert max(s.recoverable_percent for s in stats) - min(s.recoverable_percent for s in stats) < 0.5


def test_a_bright_light_near_the_edge_is_not_cut(fake):
    """ERRORE VOLUTO: la luce più forte sta fuori dalla parte centrale (ultimo 10% a destra)."""
    spec = fake({"E1": ("s", 0.05, 1.1, 1.0, 0.0, False)})
    converted = convert(_scan_of(_measure(spec), "E1"), _settings(), DEST_DNG)
    assert converted.pixels[:, 365:].max() > converted.pixels[:, 40:360].max()  # è davvero la più forte
    assert dng_data(converted.pixels)[0] == 0.0


def test_with_the_roll_levels_only_the_scale_of_the_dng_changes(fake):
    """Colori identici: cambia solo la scala (una potenza di 2), e il DNG tiene più livelli."""
    measured = _measure(fake({**GOOD, "L2": ("good", 0.05, 1.1, 1.0, 0.0, False, 0.06)}))
    scan = _scan_of(measured, "L2")
    old = replace(scan, center_levels=False)
    for destination in DESTINATIONS[:3]:
        assert _same(convert(scan, _settings(), destination), convert(old, _settings(), destination))
    now, before = convert(scan, _settings(), DEST_DNG), convert(old, _settings(), DEST_DNG)
    k = before.highlights.headroom_stops - now.highlights.headroom_stops
    assert k > 0 and np.array_equal(now.pixels, before.pixels * 2.0**k)
    assert now.baseline_exposure == pytest.approx(before.baseline_exposure - k)


def test_the_scale_is_never_worse_than_on_the_whole_scan(fake):
    """Senza bordi neri il margine in più non deve togliere livelli."""
    scan = _scan_of(_measure(fake({**GOOD, "L3": ("good", 0.05, 0.9, 1.0, 0.0, False)})), "L3")
    now, before = (convert(replace(scan, center_levels=c), _settings(), DEST_DNG) for c in (True, False))
    assert now.highlights.headroom_stops <= before.highlights.headroom_stops


def test_holder_inside_the_central_part_does_not_crash(fake):
    """ERRORE VOLUTO: bordi neri larghi un quarto della scansione. Resta il ritaglio a mano."""
    scan = _scan_of(_measure(fake({"W1": ("s", 0.05, 1.1, 1.0, 0.0, False, 0.25)})), "W1")
    for destination in DESTINATIONS:
        assert np.isfinite(convert(scan, _settings(), destination).pixels).all()


def test_the_central_part_starts_with_a_new_measure(fake):
    """Le misure senza la voce valgono come sono fino a "Rimisura il rullino"."""
    measured = _measure(fake({**GOOD, **HOLDER}))
    data = json.loads(json.dumps(measures_to_dict(measured)))
    assert [n for n, f in data["frames"].items() if "center_levels" in f] == ["H1"]
    assert _scan_of(measured_from_dict(measured.spec, data), "H1").center_levels
    del data["frames"]["H1"]["center_levels"]
    assert not _scan_of(measured_from_dict(measured.spec, data), "H1").center_levels
    data["frames"]["H1"]["center_levels"] = "yes"  # ERRORE VOLUTO: file rovinato
    with pytest.raises(RollSpecError) as error:
        measured_from_dict(measured.spec, data)
    assert error.value.code == "measures_outdated"


def test_a_manual_crop_wins_over_the_central_part(fake):
    crop = ManualCrop(0.5, 0.5, 0.5, 0.5)
    scan = _scan_of(_measure(fake(HOLDER), {"H1": crop}), "H1")
    assert scan.measured_crop == crop and not scan.center_levels
