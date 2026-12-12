"""Regola di sicurezza del ritaglio automatico.

Il ritaglio NON si applica (scansione intera, avviso `frame_crop_rejected`, nessuna correzione
automatica dai bordi) se le proporzioni del fotogramma trovato sono lontane da tutti i formati
veri, o se tiene troppo poco della pellicola visibile. Soglie in resources/geometry_defaults.json.
"""

import copy
import json
from importlib import resources
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from camera_oscura.core.film_base_auto import find_base_auto
from camera_oscura.core.geometry import GeometrySettings, detect_frame, plan_geometry
from camera_oscura.core.geometry.detection import (
    WARN_CROP_REJECTED,
    WARN_SECOND_ATTEMPT,
    FrameDetection,
    GeometryDefaultsError,
    _crop_is_credible,
    geometry_defaults,
    geometry_defaults_from_dict,
)
from camera_oscura.core.raw_io import load_linear

CINESTILL = Path(__file__).parent.parent / "test_data" / "cinestill_samples"


def _data() -> dict:
    path = resources.files("camera_oscura") / "resources" / "geometry_defaults.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _maps(film_area: float = 1_000_000.0):
    """Mappe finte: conta solo la regione della pellicola (un quadrato con quell'area)."""
    side = int(round(film_area ** 0.5))
    return SimpleNamespace(region=np.ones((side, side), dtype=bool))


def _rect(width: float, height: float) -> np.ndarray:
    return np.array([(0, 0), (width, 0), (width, height), (0, height)], dtype=np.float64)


def _credible(aspect: float, vertical: bool = False, kept: float = 0.9) -> bool:
    """Un fotogramma con quelle proporzioni che tiene `kept` della pellicola visibile."""
    area = kept * 1_000_000.0
    short = (area / aspect) ** 0.5
    w, h = short * aspect, short
    corners = _rect(h, w) if vertical else _rect(w, h)
    return _crop_is_credible(_maps(), corners, geometry_defaults())


# ---------------------------------------------------------------------------
# Le soglie come dati
# ---------------------------------------------------------------------------
def test_thresholds_come_from_the_data_file():
    d = geometry_defaults()
    assert d.aspect_tolerance == 0.055 and d.min_kept_film == 0.4
    assert len(d.format_aspects) == 10
    assert min(d.format_aspects) == 1.0 and max(d.format_aspects) == 3.0  # 6x6 e 6x17


def _broken(change):
    data = copy.deepcopy(_data())
    change(data)
    return data


@pytest.mark.parametrize("data", [
    _broken(lambda d: d.update(schema_version=1)),  # schema vecchio
    _broken(lambda d: d.pop("crop_safety")),  # blocco mancante
    _broken(lambda d: d["crop_safety"].pop("aspect_tolerance")),  # soglia mancante
    _broken(lambda d: d["crop_safety"].pop("min_kept_film")),
    _broken(lambda d: d["crop_safety"].pop("formats")),
    _broken(lambda d: d["crop_safety"].update(aspect_tolerance=-0.05)),  # negativa
    _broken(lambda d: d["crop_safety"].update(aspect_tolerance=0.0)),  # zero: nessun formato passa
    _broken(lambda d: d["crop_safety"].update(aspect_tolerance=0.5)),  # assurda
    _broken(lambda d: d["crop_safety"].update(aspect_tolerance=float("nan"))),
    _broken(lambda d: d["crop_safety"].update(aspect_tolerance="0.055")),  # testo
    _broken(lambda d: d["crop_safety"].update(min_kept_film=-0.4)),
    _broken(lambda d: d["crop_safety"].update(min_kept_film=1.2)),
    _broken(lambda d: d["crop_safety"].update(min_kept_film=1.0)),  # nessun ritaglio passerebbe
    _broken(lambda d: d["crop_safety"].update(min_kept_film=True)),  # booleano
    _broken(lambda d: d["crop_safety"].update(formats={})),  # nessun formato
    _broken(lambda d: d["crop_safety"]["formats"].update({"35 mm": [36, -24]})),  # misura negativa
    _broken(lambda d: d["crop_safety"]["formats"].update({"35 mm": [36, 0]})),
    _broken(lambda d: d["crop_safety"]["formats"].update({"35 mm": [36]})),  # un solo numero
    _broken(lambda d: d["crop_safety"]["formats"].update({"35 mm": [36, True]})),
    _broken(lambda d: d["crop_safety"]["formats"].update({"striscia": [500, 10]})),  # 50:1 assurdo
    _broken(lambda d: d["crop_safety"].update(aspect_tolerence=0.05)),  # nome sbagliato
    _broken(lambda d: d.update(margine=0.01)),
    _broken(lambda d: d["crop_safety"].pop("second_attempt")),  # interruttore mancante
    _broken(lambda d: d["crop_safety"].update(second_attempt="false")),  # testo
    _broken(lambda d: d["crop_safety"].update(second_attempt=1)),  # numero
])
def test_invalid_crop_safety_data_is_refused(data):
    with pytest.raises(GeometryDefaultsError):
        geometry_defaults_from_dict(data)


# ---------------------------------------------------------------------------
# Proporzioni
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("vertical", [False, True])
def test_35mm_just_inside_and_just_outside_the_tolerance(vertical):
    assert _credible(1.5 * 1.054, vertical)
    assert _credible(1.5 * 0.979, vertical)  # finestra del porta-strisce (1,469)
    assert not _credible(1.5 * 1.056, vertical)  # appena fuori dal 3:2
    # tra 3:2 (fino a 1,5825) e 6x12 (da 1,89) nessun formato vero
    assert not _credible(1.60, vertical)
    assert not _credible(1.757, vertical)  # CineStill 10: fascia senza il fondo


@pytest.mark.parametrize("aspect, ok", [
    (2.708 * 0.946, True), (2.708 * 1.054, True),  # XPan ai due estremi
    (3.0 * 1.054, True), (3.0 * 0.946, True),  # 6x17 ai due estremi
    (3.0 * 1.056, False),  # appena fuori dal 6x17
    (3.175, False),  # CineStill 01: fascia di 3,2:1 (5,8% dal 6x17)
    (2.0 * 1.054, True), (2.0 * 1.056, False),  # 6x12
    (2.4, False),  # tra 6x12 e XPan
])
def test_panoramic_formats_are_never_blocked(aspect, ok):
    assert _credible(aspect) is ok
    assert _credible(aspect, vertical=True) is ok


@pytest.mark.parametrize("aspect, ok", [
    (1.0, True), (1.054, True), (1.057, False),  # 6x6
    (1.124, False),  # CineStill 11: tra 6x6 e 4x5
    (1.25, True), (1.333, True), (1.349, True),  # 4x5 / 6x7, mezzo formato, 6x4,5
])
def test_square_and_medium_formats(aspect, ok):
    assert _credible(aspect) is ok


# ---------------------------------------------------------------------------
# Pellicola tolta
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("vertical", [False, True])
def test_crop_keeping_too_little_film_is_refused(vertical):
    assert _credible(1.0, vertical, kept=0.41)
    assert not _credible(1.0, vertical, kept=0.39)
    assert not _credible(1.5, vertical, kept=0.27)  # CineStill 13: quadrato dentro la foto


def test_no_visible_film_is_not_credible():
    assert not _crop_is_credible(SimpleNamespace(region=np.zeros((10, 10), bool)), _rect(3, 2), geometry_defaults())


# ---------------------------------------------------------------------------
# Effetto del ritaglio scartato
# ---------------------------------------------------------------------------
def test_rejected_crop_uses_the_whole_scan_without_automatic_corrections():
    rejected = FrameDetection(corners=None, crop_rejected=True)
    assert rejected.warnings() == [WARN_CROP_REJECTED] and not rejected.found
    plan = plan_geometry(rejected, GeometrySettings(), 3000, 2000)
    assert (plan.width, plan.height) == (3000, 2000)
    assert plan.delta == 0.0 and plan.quarter_turns == 0 and not any(plan.bows)
    # L'angolo a mano resta possibile
    assert plan_geometry(rejected, GeometrySettings(angle=2.0), 3000, 2000).delta != 0.0


def test_old_saved_detections_still_load():
    data = FrameDetection(corners=((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9))).to_dict()
    data.pop("crop_rejected")
    data.pop("second_attempt")
    loaded = FrameDetection.from_dict(data)
    assert not loaded.crop_rejected and not loaded.second_attempt
    second = FrameDetection(corners=((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)), second_attempt=True)
    assert FrameDetection.from_dict(json.loads(json.dumps(second.to_dict()))) == second
    round_trip = FrameDetection(corners=None, crop_rejected=True)
    assert FrameDetection.from_dict(json.loads(json.dumps(round_trip.to_dict()))) == round_trip


# ---------------------------------------------------------------------------
# Secondo tentativo (interruttore crop_safety.second_attempt, spento nel file)
# ---------------------------------------------------------------------------
def test_second_attempt_is_on_in_the_data_file():
    """Acceso: recupera i fotogrammi recuperabili; quando sbaglia l'avviso
    "trovato al secondo tentativo" dice di controllare il ritaglio."""
    assert geometry_defaults().second_attempt is True


def _candidate(spec):
    """(proporzioni, pellicola tenuta) -> un risultato finto di _find_frame; None = nessuno."""
    if spec is None:
        return None
    aspect, kept = spec
    short = (kept * 1_000_000.0 / aspect) ** 0.5
    return _rect(short * aspect, short), (0.0, 0.0, 0.0, 0.0), (), (), ()


def _detect_two(monkeypatch, first, second, switch=True):
    """detect_frame con mappe finte (pellicola visibile 1 000 000 px): il primo candidato è
    `first`, il secondo tentativo dà `second`. Restituisce (rilevamento, secondo chiamato?)."""
    import dataclasses

    from camera_oscura.core.geometry import detection as det

    maps = SimpleNamespace(fills_sensor=False, region=np.ones((1000, 1000), dtype=bool),
                           rotation=np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]))
    calls = []
    real = geometry_defaults()
    monkeypatch.setattr(det._Maps, "build", lambda *args: maps)
    monkeypatch.setattr(det, "_find_frame", lambda *args: _candidate(first))
    monkeypatch.setattr(det, "_second_candidate", lambda *args: calls.append(1) or _candidate(second))
    monkeypatch.setattr(det, "geometry_defaults", lambda: dataclasses.replace(real, second_attempt=switch))
    detection = det.detect_frame(np.zeros((1000, 1500, 3), np.float32), np.eye(3), base=object())
    return detection, bool(calls)


def test_first_rejected_second_valid(monkeypatch):
    detection, called = _detect_two(monkeypatch, (3.175, 0.96), (1.5, 0.9))
    assert called and detection.found and detection.second_attempt and not detection.crop_rejected
    assert detection.warnings() == [WARN_SECOND_ATTEMPT]
    assert detection.angle == 0.0  # raddrizzamento dai bordi del secondo candidato


def test_both_rejected(monkeypatch):
    detection, called = _detect_two(monkeypatch, (3.175, 0.96), (1.124, 0.9))
    assert called and detection.crop_rejected and not detection.found and not detection.second_attempt
    assert detection.warnings() == [WARN_CROP_REJECTED]
    detection, _ = _detect_two(monkeypatch, (3.175, 0.96), None)  # nessun secondo candidato
    assert detection.crop_rejected


@pytest.mark.parametrize("second, ok", [
    ((1.5 * 1.054, 0.9), True), ((1.5 * 1.056, 0.9), False),  # proporzioni appena dentro / fuori
    ((1.5, 0.41), True), ((1.5, 0.39), False),  # pellicola tenuta appena sopra / sotto
    ((3.0 * 1.054, 0.9), True),  # panoramico vero al limite
])
def test_second_candidate_uses_the_same_rule(monkeypatch, second, ok):
    detection, _ = _detect_two(monkeypatch, (1.124, 0.58), second)
    assert detection.found is ok and detection.second_attempt is ok and detection.crop_rejected is not ok


def test_first_valid_never_starts_the_second_attempt(monkeypatch):
    detection, called = _detect_two(monkeypatch, (1.5, 0.92), (1.5, 0.99))
    assert not called and detection.found and not detection.second_attempt
    assert WARN_SECOND_ATTEMPT not in detection.warnings()


def test_switch_off_keeps_the_whole_scan(monkeypatch):
    detection, called = _detect_two(monkeypatch, (3.175, 0.96), (1.5, 0.9), switch=False)
    assert not called and detection.crop_rejected and not detection.second_attempt


# ---------------------------------------------------------------------------
# File veri (fuori dal repository): DNG di esempio CineStill
# ---------------------------------------------------------------------------
def _detect(path: Path) -> FrameDetection:
    image = load_linear(path, half_size=True)
    px, m = image.pixels, image.info.xyz_to_camera
    return detect_frame(px, m, find_base_auto(px, m, wide=True).base)


@pytest.mark.slow
@pytest.mark.skipif(not CINESTILL.exists(), reason="DNG di esempio CineStill non presenti")
@pytest.mark.parametrize("number, rejected, second", [
    ("01", True, False),  # fascia di 3,2:1: proporzioni; il secondo ritrova la fascia
    ("09", False, False),  # limite noto: ritaglio sbagliato con proporzioni e pellicola plausibili
    ("11", False, True),  # 1,12:1 scartato; il secondo trova il fotogramma intero (giusto)
    ("13", True, False),  # quadrato che tiene il 27% della pellicola; il secondo è 2,45:1
    ("03", False, False), ("05", False, False), ("07", False, False),  # ritagli giusti
])
def test_cinestill_samples(number, rejected, second):
    """Con il file dei dati vero (secondo tentativo acceso)."""
    detection = _detect(CINESTILL / f"LightSource-Test-{number}-SpectraCOLOR_COOL.dng")
    assert detection.crop_rejected is rejected and detection.second_attempt is second
    assert (WARN_CROP_REJECTED in detection.warnings()) is rejected
    assert (WARN_SECOND_ATTEMPT in detection.warnings()) is second


@pytest.mark.slow
@pytest.mark.skipif(not CINESTILL.exists(), reason="DNG di esempio CineStill non presenti")
@pytest.mark.parametrize("name, second", [
    ("LightSource-Test-11-SpectraCOLOR_COOL.dng", True),  # trova il fotogramma intero (giusto)
    ("PARI/LightSource-Test-10-HighCRI_WHITE.dng", True),  # SBAGLIATO: taglia il 6% in basso
    ("LightSource-Test-01-SpectraCOLOR_COOL.dng", False),  # stessa fascia: scansione intera
    ("LightSource-Test-13-SpectraCOLOR_COOL.dng", False),  # 2,45:1: scansione intera
])
def test_cinestill_second_attempt(monkeypatch, name, second):
    """Acceso: 11 e 10 dal secondo tentativo; spento (errore voluto): scansione intera per tutti."""
    import dataclasses

    from camera_oscura.core.geometry import detection as det

    detection = _detect(CINESTILL / name)
    assert detection.second_attempt is second and detection.crop_rejected is not second
    real = geometry_defaults()
    monkeypatch.setattr(det, "geometry_defaults", lambda: dataclasses.replace(real, second_attempt=False))
    detection = _detect(CINESTILL / name)
    assert detection.crop_rejected and not detection.second_attempt


def test_geometry_panel_says_not_applied(tmp_path):
    """Pannello Geometria: con il ritaglio scartato la riga dice "not applied", non "not found"
    (l'avviso dice che un fotogramma è stato trovato); senza fotogramma resta "not found"."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings

    from camera_oscura.catalog.thumbnails import FrameInfo
    from camera_oscura.core.roll_batch import ImportSession, import_roll_data
    from camera_oscura.ui.app import create_app
    from camera_oscura.ui.main_window import MainWindow

    create_app([])
    window = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    try:
        folder = tmp_path / "finte"
        folder.mkdir()
        for name in ("A.CR3", "B.CR3"):
            (folder / name).write_bytes(b"x")
        window.library.auto_resume = False
        roll_id = window.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"),
                                          folder, "finte")
        store = window.catalog.thumbnails
        store.write_frame(roll_id, "A", FrameInfo(False, False, (WARN_CROP_REJECTED,)))
        detections = {"A": FrameDetection(corners=None, crop_rejected=True), "B": FrameDetection(corners=None)}
        store.measures = lambda _roll: {"frames": {k: {"detection": d.to_dict()} for k, d in detections.items()}}
        develop = window.develop
        develop.open_frame(roll_id, "A")
        assert develop._frame_info()["crop"] == "not applied"
        assert "Auto crop not applied" in develop.chip.toolTip()
        develop.open_frame(roll_id, "B")
        assert develop._frame_info()["crop"] == "not found"
    finally:
        window.close()
        window.deleteLater()
