"""Scansioni circa 1:1 e margine fisso: il fotogramma riempie il
sensore (bordi della pellicola e fori non si vedono).

Nessun fotogramma inventato, avviso `frame_edges_not_visible`.
Margine fisso: se la pellicola riempie DAVVERO il sensore (cornice esterna tutta pellicola
E nessuna striscia di base su nessun lato), il "fotogramma" è l'immagine meno un margine fisso
per lato (resources/geometry_defaults.json), per togliere la fascia chiara dell'ombra della
finestra del porta-strisce; secondo avviso `frame_fixed_margin`. Se si vede una striscia di base, o se il
rilevamento fallisce per altri motivi, tutto come prima.

Misura (pellicola nella cornice esterna dell'1%, lato per lato): nelle
scansioni del rullino almeno un lato è sempre senza pellicola (0,00: supporto nero o luce
dei fori), nelle 1:1 tutti i lati hanno almeno il 71% di pellicola.
"""

import json
from importlib import resources
from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core.film_base_auto import find_base_auto
from camera_oscura.core.geometry import GeometrySettings, detect_frame, plan_geometry
from camera_oscura.core.geometry.detection import (
    WARN_EDGES_NOT_VISIBLE,
    WARN_FIXED_MARGIN,
    GeometryDefaultsError,
    fills_sensor_margin,
    geometry_defaults_from_dict,
)
from camera_oscura.core.geometry.transform import DEFAULT_INSET
from camera_oscura.core.raw_io import load_linear

ROLL = Path(__file__).parent.parent / "test_data" / "roll"
ONE_TO_ONE = ROLL / "session_d"

needs_one_to_one = pytest.mark.skipif(not (ONE_TO_ONE / "scan_21.CR3").exists(),
                                      reason="scansioni 1:1 non presenti")


def _detect_pixels(pixels, m):
    return detect_frame(pixels, m, find_base_auto(pixels, m, wide=True).base)


def _detect(path: Path):
    image = load_linear(path, half_size=True)
    return image.pixels.shape, _detect_pixels(image.pixels, image.info.xyz_to_camera)


@needs_one_to_one
@pytest.mark.parametrize("name", ["scan_21", "scan_22", "scan_23"])
def test_frame_filling_the_sensor_gets_the_fixed_margin(name):
    shape, detection = _detect(ONE_TO_ONE / f"{name}.CR3")
    margin = fills_sensor_margin()
    assert detection.fills_sensor and detection.found
    assert detection.warnings() == [WARN_EDGES_NOT_VISIBLE, WARN_FIXED_MARGIN]
    assert detection.corners == ((margin, margin), (1 - margin, margin), (1 - margin, 1 - margin), (margin, 1 - margin))
    height, width = shape[:2]
    plan = plan_geometry(detection, GeometrySettings(), width, height)
    # Solo un ritaglio dritto: nessun raddrizzamento, nessuna rotazione automatica
    assert plan.delta == 0.0 and plan.quarter_turns == 0 and not any(plan.bows)
    # In tutto, con il margine normale di ogni fotogramma, circa il 2,5% per lato
    total = 1 - plan.width / width
    assert total / 2 == pytest.approx(margin + (1 - 2 * margin) * DEFAULT_INSET, abs=0.001)
    assert 0.02 < total / 2 < 0.03
    # Il raddrizzamento a mano resta possibile
    assert plan_geometry(detection, GeometrySettings(angle=1.0), width, height).delta != 0.0


@needs_one_to_one
def test_blank_film_filling_the_sensor_gets_no_invented_frame():
    """scan_24 (striscia vuota): tutta base, quindi nessun fotogramma e
    nessun margine (senza questa regola diventava un "fotogramma" largo il 29%)."""
    _, detection = _detect(ONE_TO_ONE / "scan_24.CR3")
    assert not detection.found
    assert detection.warnings() == [WARN_EDGES_NOT_VISIBLE]


@needs_one_to_one
@pytest.mark.parametrize("side", ["left", "right", "top"])
def test_visible_base_strip_means_no_fixed_margin(side):
    """Una striscia di base su un lato (qui incollata da scan_24 dentro scan_21): la
    pellicola riempie ancora la cornice, ma il fotogramma non riempie il sensore, quindi
    niente margine fisso: come prima, nessun fotogramma. (scan_21 da sola ha una fascia
    scura uniforme DENTRO la foto, in alto, che non conta: vedi il test sopra.)"""
    frame = load_linear(ONE_TO_ONE / "scan_21.CR3", half_size=True)
    blank = load_linear(ONE_TO_ONE / "scan_24.CR3", half_size=True)
    pixels = frame.pixels.copy()
    height, width = pixels.shape[:2]
    if side == "left":
        pixels[:, :width // 12] = blank.pixels[:, :width // 12]
    elif side == "right":
        pixels[:, -width // 12:] = blank.pixels[:, -width // 12:]
    else:
        pixels[:height // 12] = blank.pixels[:height // 12]
    detection = _detect_pixels(pixels, frame.info.xyz_to_camera)
    assert detection.fills_sensor and not detection.found
    assert detection.warnings() == [WARN_EDGES_NOT_VISIBLE]


# Il rilevamento senza margine fisso, su file con un bordo incerto
# o tagliato: non deve cambiare.
BEFORE = {
    "session_a/scan_02": (
        ((0.17137163732979077, 0.1731399979878457), (0.8050352453863922, 0.1781310336356438),
         (0.8016561840660518, 0.7983354398394001), (0.17137163732979077, 0.802870000008077)),
        ["frame_edge_uncertain"]),
    "session_b/scan_12": (
        ((0.18473884922577155, 0.15820958321943823), (0.8299075794794154, 0.1595535518968279),
         (0.8318683008983654, 0.7962946039688921), (0.18881607644150503, 0.8078049476205502)),
        ["frame_edge_uncertain"]),
    "session_b/scan_08": (
        ((0.16367036883433675, 0.17889256432099784), (0.7972271170143737, 0.16343932722286086),
         (0.8045870940004626, 0.802271746040111), (0.17382651074317898, 0.8232072479643271)),
        ["frame_cut", "frame_edge_uncertain"]),
}


@pytest.mark.skipif(not (ROLL / "session_a" / "scan_02.CR3").exists(), reason="rullino non presente")
@pytest.mark.parametrize("name", sorted(BEFORE))
def test_uncertain_edges_are_unchanged(name):
    _, detection = _detect(ROLL / f"{name}.CR3")
    corners, warnings = BEFORE[name]
    assert not detection.fills_sensor
    assert np.allclose(detection.corners, corners, rtol=0, atol=1e-12)
    assert detection.warnings() == warnings


@pytest.mark.skipif(not (ROLL / "session_b" / "scan_07.CR3").exists(), reason="rullino non presente")
@pytest.mark.parametrize("path", [ROLL / "session_b" / "scan_07.CR3",
                                  ROLL / "session_c" / "scan_17.CR3"])
def test_normal_scans_are_unchanged(path):
    _, detection = _detect(path)
    assert detection.found and not detection.fills_sensor
    assert WARN_FIXED_MARGIN not in detection.warnings()


# ---------------------------------------------------------------------------
# Il margine come dato
# ---------------------------------------------------------------------------
def test_margin_comes_from_the_data_file():
    assert fills_sensor_margin() == 0.015


def _with_margin(**change) -> dict:
    """Il file vero con il solo margine cambiato (schema 2 con la regola del ritaglio)."""
    path = resources.files("camera_oscura") / "resources" / "geometry_defaults.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(change)
    return {k: v for k, v in data.items() if v is not None}


@pytest.mark.parametrize("data", [
    _with_margin(schema_version=1),
    _with_margin(fills_sensor_margin=None),
    _with_margin(fills_sensor_margin=-0.01),
    _with_margin(fills_sensor_margin=0.2),
    _with_margin(fills_sensor_margin="0.015"),
])
def test_invalid_geometry_defaults_are_refused(data):
    with pytest.raises(GeometryDefaultsError):
        geometry_defaults_from_dict(data)


def test_valid_geometry_defaults_are_accepted():
    assert geometry_defaults_from_dict(_with_margin()).fills_sensor_margin == 0.015
