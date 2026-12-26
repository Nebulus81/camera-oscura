"""Test della geometria del fotogramma (core/geometry)."""

import math
from pathlib import Path

import cv2
import numpy as np
import pytest

from camera_oscura.core.geometry import (
    SIDES,
    WARN_CUT,
    WARN_NOT_FOUND,
    FrameDetection,
    GeometrySettings,
    apply_geometry,
    detect_frame,
    plan_geometry,
    transform,
)
from camera_oscura.core.raw_io import load_linear

TEST_DATA = Path(__file__).parent.parent / "test_data"
TEST_RAF = TEST_DATA / "sample_negative.RAF"
TEST_CR3 = TEST_DATA / "setup_test" / "scan_01.CR3"
TEST_SCAN_11 = TEST_DATA / "roll" / "session_b" / "scan_11.CR3"
TEST_SCAN_08 = TEST_DATA / "roll" / "session_b" / "scan_08.CR3"
TEST_SCAN_07 = TEST_DATA / "roll" / "session_b" / "scan_07.CR3"
TEST_SCAN_13 = TEST_DATA / "roll" / "session_b" / "scan_13.CR3"
TEST_SCAN_17 = TEST_DATA / "roll" / "session_c" / "scan_17.CR3"
TEST_EMPTY_LEADER = TEST_DATA / "roll" / "session_c" / "scan_20.CR3"

# Matrice della X-T5 (come negli altri test): il suo bianco vale circa R 0.43, G 1, B 0.65.
XT5_MATRIX = np.array([
    [1.1809, -0.5358, -0.1141],
    [-0.4248, 1.2164, 0.2343],
    [-0.0514, 0.1097, 0.5848],
])
BASE = np.array([0.115, 0.110, 0.033], dtype=np.float32)  # arancione
HOLDER = 0.0005  # il supporto nero
HEIGHT, WIDTH = 900, 1350  # sotto i 1500 pixel: il rilevamento lavora senza ridurre


# ---------------------------------------------------------------- negativi finti


def _content(rng, height, width):
    """Un "fotogramma" finto: macchie di densità diverse più la grana, con zone
    chiare quasi come la base (come le ombre profonde di un negativo vero)."""
    blobs = rng.uniform(0.0, 1.0, (height // 30 + 2, width // 30 + 2)).astype(np.float32)
    blobs = cv2.resize(blobs, (width, height), interpolation=cv2.INTER_CUBIC)
    density = 0.05 + 1.6 * np.clip(blobs, 0, 1) ** 2  # stop sopra la base
    density += rng.normal(0, 0.12, (height, width)).astype(np.float32)  # grana e dettagli
    transmission = 2.0 ** -np.maximum(density, 0.03)
    return BASE * transmission[..., None]


def _polygon(corners, bows=(0.0, 0.0, 0.0, 0.0), steps=200):
    """Contorno del fotogramma: lati dritti o curvi (curvatura come FrameDetection.bows)."""
    tl, tr, br, bl = (np.asarray(c, dtype=np.float64) for c in corners)
    height = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    width = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    u = np.linspace(0, 1, steps)
    arch = (4 * u * (1 - u))[:, None]
    top = tl + (tr - tl) * u[:, None] + np.array([0, -1]) * bows[0] * height * arch
    right = tr + (br - tr) * u[:, None] + np.array([1, 0]) * bows[1] * width * arch
    bottom = br + (bl - br) * u[:, None] + np.array([0, 1]) * bows[2] * height * arch
    left = bl + (tl - bl) * u[:, None] + np.array([-1, 0]) * bows[3] * width * arch
    return np.concatenate([top, right, bottom, left])


def _scan(corners, bows=(0.0, 0.0, 0.0, 0.0), cut_right=None, seed=0):
    """Una scansione finta: supporto nero, striscia di pellicola, un fotogramma.

    corners: angoli del fotogramma in coordinate continue (pixel).
    cut_right: se dato, da quella colonna in poi c'è il supporto (fotogramma tagliato).
    """
    rng = np.random.default_rng(seed)
    image = np.full((HEIGHT, WIDTH, 3), HOLDER, dtype=np.float32)
    image[int(0.1 * HEIGHT) : int(0.9 * HEIGHT)] = BASE  # la striscia di pellicola
    # Un pezzo del fotogramma precedente a sinistra, come nelle scansioni vere.
    image[int(0.15 * HEIGHT) : int(0.85 * HEIGHT), : int(0.04 * WIDTH)] = _content(
        rng, int(0.85 * HEIGHT) - int(0.15 * HEIGHT), int(0.04 * WIDTH)
    )
    mask = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
    # Il centro del pixel i sta in i+0,5; fillPoly vuole i centri: togliamo 0,5.
    # shift=4: posizione al sedicesimo di pixel.
    points = np.round((_polygon(corners, bows) - 0.5) * 16).astype(np.int32)
    cv2.fillPoly(mask, [points], 1, lineType=cv2.LINE_8, shift=4)
    content = _content(rng, HEIGHT, WIDTH)
    image[mask.astype(bool)] = content[mask.astype(bool)]
    if cut_right is not None:
        image[:, cut_right:] = HOLDER
    image *= 1 + rng.normal(0, 0.01, image.shape).astype(np.float32)  # rumore del sensore
    return np.maximum(image, 0)


def _rotated_rect(cx, cy, width, height, degrees):
    """Angoli di un rettangolo girato in senso orario (alto-sx, alto-dx, basso-dx, basso-sx)."""
    a = math.radians(degrees)
    cos, sin = math.cos(a), math.sin(a)
    out = []
    for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        x, y = dx * width / 2, dy * height / 2
        out.append((cx + cos * x - sin * y, cy + sin * x + cos * y))
    return out


def _assert_corners(detection, corners, tolerance_px=1.5):
    assert detection.found
    found = detection.corners_px(WIDTH, HEIGHT)
    error = np.abs(found - np.asarray(corners)).max()
    assert error < tolerance_px, f"errore {error:.2f} px\n{found}\n{np.asarray(corners)}"


# ---------------------------------------------------------------- rilevamento


def test_finds_a_tilted_frame():
    corners = _rotated_rect(700, 450, 900, 600, 1.5)
    detection = detect_frame(_scan(corners), XT5_MATRIX)
    _assert_corners(detection, corners)
    assert detection.warnings() == []
    assert detection.angle == pytest.approx(1.5, abs=0.1)
    assert detection.bows == (0.0, 0.0, 0.0, 0.0)


def test_finds_a_frame_in_perspective():
    corners = [(250, 160), (1150, 175), (1140, 745), (260, 735)]  # un trapezio leggero
    detection = detect_frame(_scan(corners), XT5_MATRIX)
    _assert_corners(detection, corners)
    assert detection.warnings() == []


def test_measures_curved_sides():
    corners = _rotated_rect(700, 450, 900, 600, 0.0)
    bows = (-0.01, -0.008, -0.01, -0.008)  # lati curvi verso l'interno (cuscinetto)
    detection = detect_frame(_scan(corners, bows), XT5_MATRIX)
    _assert_corners(detection, corners)
    for found, expected in zip(detection.bows, bows):
        assert found == pytest.approx(expected, abs=0.002)


def test_frame_cut_by_the_holder():
    corners = _rotated_rect(750, 450, 900, 600, 0.0)  # il lato destro sarebbe a 1200
    detection = detect_frame(_scan(corners, cut_right=1100), XT5_MATRIX)
    assert detection.cut_sides == ("right",)
    assert WARN_CUT in detection.warnings()
    found = detection.corners_px(WIDTH, HEIGHT)
    # Il ritaglio si ferma dove inizia il supporto; gli altri lati restano giusti.
    assert found[1][0] == pytest.approx(1100, abs=2)
    assert found[2][0] == pytest.approx(1100, abs=2)
    assert found[0] == pytest.approx(corners[0], abs=1.5)
    assert found[3] == pytest.approx(corners[3], abs=1.5)


def test_cut_warning_only_when_anomalous():
    """Lati coperti dalla finestra del supporto: avviso solo se il taglio è anomalo."""
    frame = ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9))
    window = FrameDetection(corners=frame, cut_sides=SIDES, aspect_error=0.01)
    assert window.warnings() == []  # finestra del porta-strisce: normale
    short = FrameDetection(corners=frame, cut_sides=("right",), aspect_error=0.08)
    assert short.warnings() == [WARN_CUT]  # proporzioni lontane dal 3:2
    film_end = FrameDetection(corners=frame, cut_sides=SIDES, film_end_sides=("right",), aspect_error=0.02)
    assert film_end.warnings() == [WARN_CUT]  # la pellicola finisce dentro la finestra
    unknown = FrameDetection(corners=frame, cut_sides=("right",))
    assert unknown.warnings() == [WARN_CUT]  # proporzioni non controllate: prudenza


@pytest.mark.parametrize("ends, warned", [(("right",), True), (("right", "bottom"), True),
                                          (("right", "bottom", "left"), False), (SIDES, False)])
def test_film_held_by_its_edges_is_not_a_cut_frame(ends, warned):
    """La pellicola finisce su 3 o 4 lati: tenuta per i bordi. Su 1 o 2: tagliata, avviso."""
    frame = ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9))
    detection = FrameDetection(corners=frame, cut_sides=SIDES, film_end_sides=ends, aspect_error=0.076)
    assert (WARN_CUT in detection.warnings()) is warned


@pytest.mark.parametrize("cut_right, warned", [(1040, False), (1020, True)])
def test_square_frame_is_not_compared_with_3_2(cut_right, warned):
    """Un 6x6 appena coperto a destra (1,02:1) è normale; se perde il 5% l'avviso resta."""
    detection = detect_frame(_scan(_rotated_rect(750, 450, 600, 600, 0.0), cut_right=cut_right), XT5_MATRIX)
    assert detection.cut_sides == ("right",)
    assert (WARN_CUT in detection.warnings()) is warned


def test_nothing_to_find():
    black = np.full((HEIGHT, WIDTH, 3), HOLDER, dtype=np.float32)
    assert detect_frame(black, XT5_MATRIX).warnings() == [WARN_NOT_FOUND]
    # Solo pellicola vuota (base), nessun fotogramma
    empty = np.full((HEIGHT, WIDTH, 3), HOLDER, dtype=np.float32)
    empty[100:800] = BASE
    empty *= 1 + np.random.default_rng(1).normal(0, 0.01, empty.shape).astype(np.float32)
    assert not detect_frame(empty, XT5_MATRIX).found


def test_empty_film_in_a_window_is_not_a_frame():
    """Pellicola vuota dietro la finestra di un supporto (come la coda d'inizio rullino),
    con la luce un po' non uniforme: la finestra ha le proporzioni giuste, ma dentro
    c'è solo base. Nessun fotogramma."""
    rng = np.random.default_rng(2)
    image = np.full((HEIGHT, WIDTH, 3), HOLDER, dtype=np.float32)
    image[150:750, 225:1125] = BASE  # finestra 900x600, 3:2
    light = np.linspace(0.92, 1.08, WIDTH, dtype=np.float32)  # luce più forte a destra
    image *= light[None, :, None]
    # Chiazze leggere (entro ±0,1 stop, come la luce di un pannello LED vero): le
    # colonne non sono più "piatte" e il rilevamento trova la finestra come fotogramma.
    blobs = rng.uniform(-1.0, 1.0, (HEIGHT // 60 + 2, WIDTH // 60 + 2)).astype(np.float32)
    blobs = cv2.resize(blobs, (WIDTH, HEIGHT), interpolation=cv2.INTER_CUBIC)
    image *= (2.0 ** (0.08 * np.clip(blobs, -1, 1)))[..., None]
    image *= 1 + rng.normal(0, 0.01, image.shape).astype(np.float32)
    detection = detect_frame(image, XT5_MATRIX)
    assert detection.warnings() == [WARN_NOT_FOUND]


def test_detection_independent_of_resolution():
    """Stessa scansione a risoluzione doppia: stessi angoli relativi."""
    corners = _rotated_rect(700, 450, 900, 600, -1.0)
    small = _scan(corners)
    large = cv2.resize(small, (WIDTH * 2, HEIGHT * 2), interpolation=cv2.INTER_LINEAR)
    a = np.array(detect_frame(small, XT5_MATRIX).corners)
    b = np.array(detect_frame(large, XT5_MATRIX).corners)
    assert np.abs(a - b).max() < 2 / WIDTH


# ---------------------------------------------------------------- impostazioni


def test_settings_validation_and_dict():
    with pytest.raises(ValueError):
        GeometrySettings(rotation=4)
    with pytest.raises(ValueError):
        GeometrySettings(angle=50)
    with pytest.raises(ValueError):
        GeometrySettings(inset=0.5)
    settings = GeometrySettings(flip=True, rotation=3, angle=-2.5, perspective=False)
    assert GeometrySettings.from_dict(settings.to_dict()) == settings
    assert GeometrySettings.from_dict({}) == GeometrySettings()
    with pytest.raises(ValueError):
        GeometrySettings.from_dict({"specchio": True})


# ---------------------------------------------------------------- trasformazione


def _gradient_image(height=60, width=90):
    """Un'immagine dove ogni pixel è diverso: si vede subito se qualcosa si sposta."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    return np.stack([x, y, x + 1000 * y], axis=-1)


def test_identity_when_everything_is_off():
    image = _gradient_image()
    out = transform(image, None, GeometrySettings())  # nessun fotogramma trovato
    np.testing.assert_array_equal(out, image)
    detection = FrameDetection(corners=((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)), angle=3.0)
    off = GeometrySettings(crop=False, straighten=False, auto_rotate=False)
    np.testing.assert_array_equal(transform(image, detection, off), image)


def test_quarter_turns_and_flip():
    image = _gradient_image()
    for turns in range(4):
        out = transform(image, None, GeometrySettings(rotation=turns))
        np.testing.assert_array_equal(out, np.rot90(image, k=-turns))
    # Rifletti: specchio orizzontale, dopo la rotazione (sull'immagine come si vede).
    np.testing.assert_array_equal(transform(image, None, GeometrySettings(flip=True)), image[:, ::-1])
    out = transform(image, None, GeometrySettings(rotation=1, flip=True))
    np.testing.assert_array_equal(out, np.rot90(image, k=-1)[:, ::-1])
    # Un quarto di giro in senso orario: la colonna di sinistra diventa la riga in alto.
    np.testing.assert_array_equal(np.rot90(image, k=-1)[0], image[::-1, 0])


def test_manual_angle_turns_clockwise():
    image = np.zeros((300, 300, 1), dtype=np.float32)
    image[145:155, 20:280] = 1.0  # una barra orizzontale
    out = transform(image, None, GeometrySettings(angle=10.0))[..., 0]
    rows, cols = np.nonzero(out > 0.5)
    left = rows[cols < out.shape[1] / 2].mean()
    right = rows[cols > out.shape[1] / 2].mean()
    assert right > left  # girata in senso orario: a destra scende
    slope = np.polyfit(cols, rows, 1)[0]
    assert math.degrees(math.atan(slope)) == pytest.approx(10.0, abs=0.5)
    # Niente angoli vuoti: l'immagine si restringe quanto serve.
    assert out.shape[0] < 300 and out.shape[1] < 300


def test_perspective_rectifies_the_frame():
    """Un trapezio pieno di 1 su fondo 0: dopo la correzione deve restare solo 1."""
    corners = [(100, 80), (520, 95), (500, 400), (115, 380)]
    image = np.zeros((480, 640, 1), dtype=np.float32)
    cv2.fillPoly(image, [np.round((np.array(corners) - 0.5) * 16).astype(np.int32)], 1.0, shift=4)
    detection = FrameDetection(corners=tuple((x / 640, y / 480) for x, y in corners))
    out = transform(image, detection, GeometrySettings(inset=0.005))
    assert out.min() > 0.99
    # Dimensioni: quelle medie del fotogramma, meno il margine.
    plan = plan_geometry(detection, GeometrySettings(inset=0.005), 640, 480)
    assert plan.frame_size[0] == pytest.approx(
        (math.dist(corners[0], corners[1]) + math.dist(corners[3], corners[2])) / 2
    )
    # Senza correzione della prospettiva il rettangolo medio esce dal trapezio.
    flat = transform(image, detection, GeometrySettings(inset=0.005, perspective=False))
    assert flat.min() < 0.5


def test_curvature_straightens_curved_sides():
    corners = [(100.0, 100.0), (540.0, 100.0), (540.0, 400.0), (100.0, 400.0)]
    bows = (-0.02, -0.02, -0.02, -0.02)  # tutti i lati curvi verso l'interno
    image = np.zeros((500, 640, 1), dtype=np.float32)
    points = np.round((_polygon(corners, bows) - 0.5) * 16).astype(np.int32)
    cv2.fillPoly(image, [points], 1.0, shift=4)
    detection = FrameDetection(corners=tuple((x / 640, y / 500) for x, y in corners), bows=bows)
    curved = transform(image, detection, GeometrySettings(inset=0.003))
    assert curved.min() > 0.99  # i bordi seguono le curve: niente fondo
    straight = transform(image, detection, GeometrySettings(inset=0.003, curvature=False))
    assert straight.min() < 0.5  # con i lati dritti si vede il fondo a metà dei lati


def test_plan_maps_corners_to_the_frame():
    corners = [(100.0, 80.0), (520.0, 95.0), (500.0, 400.0), (115.0, 380.0)]
    detection = FrameDetection(corners=tuple((x / 640, y / 480) for x, y in corners))
    plan = plan_geometry(detection, GeometrySettings(inset=0.0, straighten=True), 640, 480)
    # Con il raddrizzamento la zona campionata segue il fotogramma: gli angoli coincidono.
    sx, sy = plan.source_points(np.array([0.0, plan.width]), np.array([0.0, plan.height]))
    assert (sx[0], sy[0]) == pytest.approx(corners[0], abs=0.6)
    assert (sx[1], sy[1]) == pytest.approx(corners[2], abs=0.6)


def test_straighten_off_keeps_scan_axes():
    """Raddrizzamento spento: l'immagine resta con gli assi della scansione."""
    corners = _rotated_rect(320, 240, 400, 260, 3.0)
    detection = FrameDetection(corners=tuple((x / 640, y / 480) for x, y in corners), angle=3.0)
    plan = plan_geometry(detection, GeometrySettings(straighten=False, inset=0.0), 640, 480)
    sx, sy = plan.source_points(np.array([0.0, plan.width]), np.array([0.0, 0.0]))
    assert sy[1] - sy[0] == pytest.approx(0.0, abs=1e-3)  # la riga in alto è orizzontale
    assert plan.delta == pytest.approx(math.radians(-3.0))


def test_auto_rotate_portrait_frame():
    corners = _rotated_rect(320, 240, 200, 400, 0.0)  # fotogramma verticale
    detection = FrameDetection(corners=tuple((x / 640, y / 480) for x, y in corners))
    plan = plan_geometry(detection, GeometrySettings(), 640, 480)
    assert plan.quarter_turns == 1
    assert plan.output_size[0] > plan.output_size[1]  # ora è orizzontale
    plan = plan_geometry(detection, GeometrySettings(auto_rotate=False), 640, 480)
    assert plan.quarter_turns == 0


def test_large_images_are_processed_in_strips():
    """Il ricampionamento a strisce dà lo stesso risultato di uno unico."""
    image = _gradient_image(700, 500)
    detection = FrameDetection(corners=((0.1, 0.1), (0.9, 0.12), (0.88, 0.9), (0.12, 0.88)))
    plan = plan_geometry(detection, GeometrySettings(auto_rotate=False), 500, 700)
    out = apply_geometry(image, plan)
    assert out.shape[0] > 256  # più di una striscia
    sx, sy = plan.source_points(np.array([10.5, 200.5]), np.array([100.5, 500.5]))
    # Il gradiente è lineare: il valore ricampionato è la posizione stessa
    # (una riga nella prima striscia, una nella seconda).
    assert out[100, 10, 0] == pytest.approx(sx[0] - 0.5, abs=0.05)
    assert out[500, 200, 1] == pytest.approx(sy[1] - 0.5, abs=0.05)


# ---------------------------------------------------------------- file veri


@pytest.fixture(scope="module")
def raf():
    return load_linear(TEST_RAF, half_size=True)


@pytest.fixture(scope="module")
def cr3():
    return load_linear(TEST_CR3, half_size=True)


@pytest.mark.skipif(not TEST_RAF.exists(), reason="file di prova non presente")
def test_real_raf_frame(raf):
    """sample_negative.RAF: fotogramma tra due spazi di base, lati un po' curvi (cuscinetto).
    Valori specifici di questo file."""
    detection = detect_frame(raf.pixels, raf.info.xyz_to_camera)
    assert detection.warnings() == []
    expected = [(0.0775, 0.0960), (0.8827, 0.0935), (0.8809, 0.8960), (0.0791, 0.8949)]
    assert np.abs(np.array(detection.corners) - expected).max() < 0.003
    for bow in detection.bows:
        assert -0.015 < bow < -0.003
    out = transform(raf.pixels, detection, GeometrySettings())
    assert out.shape[1] > out.shape[0]  # orizzontale


@pytest.mark.skipif(not TEST_CR3.exists(), reason="file di prova non presente")
def test_real_cr3_frame_cut_on_the_right(cr3):
    """scan_01 (setup provvisorio): fotogramma nella finestra del supporto, con fori,
    pezzo del fotogramma precedente a sinistra, lato destro coperto dal supporto."""
    detection = detect_frame(cr3.pixels, cr3.info.xyz_to_camera)
    assert detection.cut_sides == ("right",)
    assert detection.warnings() == [WARN_CUT]
    expected = [(0.2770, 0.2441), (0.7542, 0.2422), (0.7515, 0.7559), (0.2770, 0.7512)]
    assert np.abs(np.array(detection.corners) - expected).max() < 0.003


@pytest.mark.skipif(not TEST_CR3.exists(), reason="file di prova non presente")
def test_real_cr3_full_resolution_matches_preview(cr3):
    """Sull'originale a piena risoluzione il fotogramma è lo stesso dell'anteprima."""
    full = load_linear(TEST_CR3)
    a = np.array(detect_frame(cr3.pixels, cr3.info.xyz_to_camera).corners)
    b = np.array(detect_frame(full.pixels, full.info.xyz_to_camera).corners)
    assert np.abs(a - b).max() < 0.003
    assert SIDES == ("top", "right", "bottom", "left")


@pytest.mark.skipif(not TEST_SCAN_11.exists(), reason="file di prova non presente")
def test_real_cr3_light_background_is_not_a_base_band():
    """scan_11: lo sfondo chiaro e sfocato in alto è quasi al livello della
    base e sembrava una striscia di base: il ritaglio perdeva il 30% (proporzioni 1,89,
    curvatura 2,6%). Con il controllo di plausibilità il fotogramma arriva alla finestra."""
    image = load_linear(TEST_SCAN_11, half_size=True)
    detection = detect_frame(image.pixels, image.info.xyz_to_camera)
    assert detection.found
    corners = detection.corners_px(image.pixels.shape[1], image.pixels.shape[0])
    width = np.linalg.norm(corners[1] - corners[0])
    height = np.linalg.norm(corners[3] - corners[0])
    assert 1.45 < width / height < 1.55
    # Il lato alto sta sul bordo della finestra del porta-strisce, non a 0,29.
    assert detection.corners[0][1] < 0.17 and detection.corners[1][1] < 0.17
    assert detection.corners[3][1] == pytest.approx(0.806, abs=0.005)  # il basso non cambia
    assert max(abs(b) for b in detection.bows) < 0.015


@pytest.mark.skipif(not TEST_SCAN_07.exists(), reason="file di prova non presente")
def test_strip_holder_window_is_not_a_warning():
    """scan_07: la finestra del porta-strisce copre i 4 bordi, ma è normale: nessun avviso."""
    image = load_linear(TEST_SCAN_07, half_size=True)
    detection = detect_frame(image.pixels, image.info.xyz_to_camera)
    assert detection.cut_sides == SIDES
    assert detection.film_end_sides == ()
    assert detection.warnings() == []


@pytest.mark.skipif(not TEST_SCAN_08.exists(), reason="file di prova non presente")
def test_real_cr3_strip_end_cut_short():
    """scan_08: fine striscia tagliata corta. A destra la
    pellicola finisce dentro la finestra e passa la luce: avviso."""
    image = load_linear(TEST_SCAN_08, half_size=True)
    detection = detect_frame(image.pixels, image.info.xyz_to_camera)
    assert detection.film_end_sides == ("right",)
    assert WARN_CUT in detection.warnings()


@pytest.mark.skipif(
    not (TEST_SCAN_17.exists() and TEST_SCAN_13.exists()), reason="file di prova non presente"
)
def test_real_cr3_dense_sky_at_the_window_edge():
    """scan_17 (50 mm) è lo stesso negativo di scan_13 (35 mm). Il cielo denso al
    bordo destro cala verso la fascia grigia della finestra del porta-strisce di soli 1,0-1,4 stop:
    il bordo si trova lo stesso, e il ritaglio resta fuori dalla fascia grigia (che darebbe una
    striscia chiara nel positivo e livelli con altri colori)."""
    image = load_linear(TEST_SCAN_17, half_size=True)
    detection = detect_frame(image.pixels, image.info.xyz_to_camera)
    assert detection.warnings() == []
    assert detection.uncertain_sides == ()
    # Il lato destro sta dentro la fascia grigia, non a 0,835-0,841.
    assert detection.corners[1][0] == pytest.approx(0.827, abs=0.003)
    assert detection.corners[2][0] == pytest.approx(0.829, abs=0.003)
    # Stesso negativo: le proporzioni del ritaglio sono le stesse dell'altra scansione (±0,02).
    other = load_linear(TEST_SCAN_13, half_size=True)
    other_detection = detect_frame(other.pixels, other.info.xyz_to_camera)

    def aspect(d, img):
        c = d.corners_px(img.pixels.shape[1], img.pixels.shape[0])
        return np.linalg.norm(c[1] - c[0]) / np.linalg.norm(c[3] - c[0])

    assert aspect(detection, image) == pytest.approx(aspect(other_detection, other), abs=0.02)


@pytest.mark.skipif(not TEST_EMPTY_LEADER.exists(), reason="file di prova non presente")
def test_real_cr3_empty_leader_has_no_frame():
    """scan_20: coda d'inizio rullino, solo base: "nessun fotogramma" (mai un fotogramma finto
    grande quanto la finestra)."""
    image = load_linear(TEST_EMPTY_LEADER, half_size=True)
    detection = detect_frame(image.pixels, image.info.xyz_to_camera)
    assert not detection.found
    assert detection.warnings() == [WARN_NOT_FOUND]


# ---------------------------------------------------------------- ricampionamento
def test_whole_scan_repeats_the_last_pixel_beyond_the_scan():
    """Nella scansione intera corretta (DNG) i punti presi fuori dalla scansione ripetono l'ultimo
    pixel: uno zero diventerebbe un bianco abbagliante dopo l'inversione."""
    from camera_oscura.core.geometry.transform import CanvasPlan, apply_canvas

    height, width = 30, 40
    pixels = np.full((height, width, 3), 0.5, dtype=np.float32)
    # Fotogramma 20 x 15 al centro, quadrilatero grande il doppio: i bordi si prendono fuori
    unit = np.array([(0, 0), (1, 0), (1, 1), (0, 1)], dtype=np.float32)
    quad = np.array([(0, 0), (width, 0), (width, height), (0, height)], dtype=np.float32)
    homography = cv2.getPerspectiveTransform(unit, quad).astype(np.float64)
    plan = CanvasPlan(width, height, homography, center=(20.0, 15.0), angle=0.0, frame_size=(20.0, 15.0))
    sx, _ = plan.source_points(np.array([0.5]), np.array([15.0]))
    assert sx[0] < 0  # il punto è davvero fuori dalla scansione
    np.testing.assert_allclose(apply_canvas(pixels, plan), 0.5, atol=1e-5)


def test_resampling_never_goes_below_zero():
    """L'interpolazione cubica scende appena sotto zero vicino ai bordi netti: la luce negativa
    non esiste, il ricampionamento si ferma a zero (sia il fotogramma sia la scansione intera)."""
    checker = (np.indices((60, 80)).sum(axis=0) // 4 % 2).astype(np.float32)
    pixels = np.repeat(checker[..., None], 3, axis=2)
    plan = plan_geometry(None, GeometrySettings(angle=7.0), 80, 60)
    out = apply_geometry(pixels, plan)
    assert out.min() >= 0.0 and out.max() > 1.0  # sopra 1 nessun limite: c'è il rimbalzo


@pytest.mark.skipif(not TEST_SCAN_07.exists(), reason="file di prova non presente")
def test_real_upright_strip_turns_landscape():
    """"Upright strip → landscape". Una COPIA in memoria di scan_07 girata di un quarto (striscia
    verticale nel file): il fotogramma si trova lo stesso e, con la spunta, esce orizzontale e
    uguale a quello della scansione originale; senza la spunta resta verticale."""
    image = load_linear(TEST_SCAN_07, half_size=True)
    matrix = image.info.xyz_to_camera
    upright = np.ascontiguousarray(np.rot90(image.pixels, k=1))  # striscia verticale
    plain = transform(image.pixels, detect_frame(image.pixels, matrix), GeometrySettings())
    detection = detect_frame(upright, matrix)
    assert detection.corners is not None
    turned = transform(upright, detection, GeometrySettings())
    kept = transform(upright, detection, GeometrySettings(auto_rotate=False))
    assert turned.shape[1] > turned.shape[0] and kept.shape[0] > kept.shape[1]
    assert abs(turned.shape[0] - plain.shape[0]) <= 4 and abs(turned.shape[1] - plain.shape[1]) <= 4
    # stessa foto, stesso verso: le due versioni ridotte quasi uguali
    h, w = min(turned.shape[0], plain.shape[0]), min(turned.shape[1], plain.shape[1])
    small = lambda a: cv2.resize(a[:h, :w].mean(axis=2), (64, 40), interpolation=cv2.INTER_AREA)
    assert np.corrcoef(small(turned).ravel(), small(plain).ravel())[0, 1] > 0.98
