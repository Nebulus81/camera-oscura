"""Base da file dedicato: scan_20, coda d'inizio del rullino.

scan_20 è di una sessione con un altro obiettivo: pellicola non esposta, con una fascia
velata a sinistra (più densa), i fori bruciati e le scritte nelle fasce KODAK. La
base si misura sulla scansione corretta dal campo piatto della stessa sessione.

Cosa controlliamo:
- la base del file ha gli stessi rapporti tra i canali della base automatica nei
  fotogrammi della stessa sessione (entro il 2%);
- un fotogramma vero passato come "file dedicato" dà l'avviso;
- la base di una sessione NON vale per un'altra con un obiettivo diverso: i rapporti
  differiscono di circa il 2% (misurato anche senza campo
  piatto). Per questo la base da file, come il campo piatto, è per sessione.

I file di prova non vanno nel repository: se mancano, i test vengono saltati.
"""

from pathlib import Path

import numpy as np
import pytest

from camera_oscura.core.film_base_auto import (
    METHOD_FILE,
    WARN_FILE_NOT_BLANK,
    find_base_auto,
    find_base_in_file,
)
from camera_oscura.core.flat_field import apply_flat_field, load_flat_field
from camera_oscura.core.raw_io import load_linear

ROLL = Path(__file__).parent.parent / "test_data" / "roll"
SESSION_2 = ROLL / "session_b"
SESSION_3 = ROLL / "session_c"
BASE_FILE = SESSION_3 / "scan_20.CR3"
FLATS = {SESSION_2: SESSION_2 / "scan_09.CR3", SESSION_3: SESSION_3 / "scan_14.CR3"}

pytestmark = pytest.mark.skipif(not BASE_FILE.exists(), reason="scansioni del rullino non presenti")


def _corrected(path: Path):
    image = load_linear(path, half_size=True)
    image.pixels = apply_flat_field(image.pixels, load_flat_field(FLATS[path.parent]))
    return image


def _ratios(rgb) -> np.ndarray:
    rgb = np.asarray(rgb)
    return np.array([rgb[0] / rgb[1], rgb[2] / rgb[1]])


@pytest.fixture(scope="module")
def file_base():
    image = _corrected(BASE_FILE)
    return find_base_in_file(image.pixels, image.info.xyz_to_camera)


def test_base_file_is_clean(file_base):
    """Base trovata, uniforme, nessun avviso; la pellicola vuota è la maggior parte."""
    assert file_base.method == METHOD_FILE
    assert file_base.warnings() == []
    assert file_base.base.variation < 0.03
    assert file_base.blank_fraction > 0.5


@pytest.mark.parametrize("name", ["scan_15", "scan_18", "scan_19"])
def test_same_session_frames_agree(file_base, name):
    """Stessi rapporti tra i canali della base automatica nei fotogrammi della stessa sessione."""
    image = _corrected(SESSION_3 / f"{name}.CR3")
    auto = find_base_auto(image.pixels, image.info.xyz_to_camera, uniform_light=True).base
    np.testing.assert_allclose(_ratios(auto.rgb), _ratios(file_base.base.rgb), rtol=0.02)


def test_real_frame_is_not_a_base_file():
    """Un fotogramma vero passato come file dedicato: avviso."""
    image = _corrected(SESSION_2 / "scan_07.CR3")
    result = find_base_in_file(image.pixels, image.info.xyz_to_camera)
    assert WARN_FILE_NOT_BLANK in result.warnings()


def test_other_session_has_a_different_base(file_base):
    """La base di una sessione non vale per un'altra: il blu rispetto al verde
    differisce di circa il 2-3% (obiettivo e tubi diversi)."""
    other = []
    for name in ["scan_07", "scan_12"]:
        image = _corrected(SESSION_2 / f"{name}.CR3")
        other.append(_ratios(find_base_auto(image.pixels, image.info.xyz_to_camera, uniform_light=True).base.rgb))
    blue_diff = _ratios(file_base.base.rgb)[1] / np.mean(other, axis=0)[1] - 1
    assert 0.01 < blue_diff < 0.05
