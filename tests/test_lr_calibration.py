"""I controlli di scripts/lr_calibration.py (misura contro Lightroom).

Errori voluti: lo script deve FERMARSI con un messaggio chiaro, mai dare
numeri sbagliati, se un TIFF è a 8 bit o in un altro spazio colore, se mancano o avanzano file,
se le dimensioni non tornano, se un cursore è fuori scala o è stato toccato in Lightroom."""

import sys
from pathlib import Path

import numpy as np
import pytest
import tifffile

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import lr_calibration as lc  # noqa: E402

from camera_oscura.core.color import PROPHOTO_TO_XYZ_D50  # noqa: E402
from camera_oscura.core.export import icc  # noqa: E402
from camera_oscura.core.export.jpeg import srgb_icc  # noqa: E402

GREY = 0.18


def _tiff(path: Path, dtype=np.uint16, profile: bytes | None = None, xmp: str | None = None,
          shape=(8, 12, 3)) -> Path:
    peak = np.iinfo(dtype).max if np.issubdtype(dtype, np.integer) else 1.0
    value = icc.encode(np.array(GREY), icc.PROPHOTO_GAMMA) * peak
    data = np.full(shape, value).astype(dtype)
    tags = [(700, "B", len(xmp.encode()), xmp.encode(), True)] if xmp else []
    tifffile.imwrite(path, data, photometric="rgb", iccprofile=profile, extratags=tags, metadata=None)
    return path


def _lightroom_xmp(**fields: str) -> str:
    """Come un TIFF esportato da Lightroom: i cursori come attributi crs: (con il segno)."""
    attrs = " ".join(f'crs:{k}="{v}"' for k, v in fields.items())
    return f'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description {attrs}/></x:xmpmeta>'


def test_good_tiff_reads_linear_prophoto(tmp_path):
    path = _tiff(tmp_path / "ok.tif", profile=icc.prophoto_icc())
    assert lc.read_tiff(path) == pytest.approx(np.full((8, 12, 3), GREY), abs=2e-4)


def test_lightroom_xmp_with_the_same_sliders_passes(tmp_path):
    xmp = _lightroom_xmp(Whites2012="+81", Contrast2012="0", Exposure2012="0.00", GrainAmount="0")
    path = _tiff(tmp_path / "ok.tif", profile=icc.prophoto_icc(), xmp=xmp)
    lc.read_tiff(path, {"whites": 81.0})


def test_8_bit_tiff_stops(tmp_path):
    path = _tiff(tmp_path / "otto.tif", dtype=np.uint8, profile=icc.prophoto_icc())
    with pytest.raises(lc.CalibrationError, match=r"otto\.tif.*8 bit.*16 bit"):
        lc.read_tiff(path)


def test_float_tiff_stops(tmp_path):
    path = _tiff(tmp_path / "float.tif", dtype=np.float32, profile=icc.prophoto_icc())
    with pytest.raises(lc.CalibrationError, match="16 bit"):
        lc.read_tiff(path)


@pytest.mark.parametrize("profile, name", [
    (srgb_icc(), "sRGB"),
    (icc.adobe_rgb_icc(), "Adobe RGB"),
    (icc.matrix_profile("ProPhoto gamma 2.2", PROPHOTO_TO_XYZ_D50, 2.2), "gamma"),
])
def test_wrong_color_profile_stops(tmp_path, profile, name):
    path = _tiff(tmp_path / "profilo.tif", profile=profile)
    with pytest.raises(lc.CalibrationError, match=r"profilo\.tif.*ProPhoto RGB"):
        lc.read_tiff(path)


def test_missing_color_profile_stops(tmp_path):
    path = _tiff(tmp_path / "senza.tif")
    with pytest.raises(lc.CalibrationError, match="nessun profilo colore"):
        lc.read_tiff(path)


def test_not_a_tiff_stops(tmp_path):
    path = tmp_path / "finto.tif"
    path.write_bytes(b"non sono un TIFF")
    with pytest.raises(lc.CalibrationError, match=r"finto\.tif.*non è un TIFF"):
        lc.read_tiff(path)


def test_slider_touched_in_lightroom_stops(tmp_path):
    xmp = _lightroom_xmp(Whites2012="+81", Contrast2012="+5")
    path = _tiff(tmp_path / "toccato.tif", profile=icc.prophoto_icc(), xmp=xmp)
    with pytest.raises(lc.CalibrationError, match=r"toccato\.tif.*Contrast2012.*\+5.*0"):
        lc.read_tiff(path, {"whites": 81.0})


def test_missing_tiffs_are_listed(tmp_path):
    _tiff(tmp_path / "a.tif", profile=icc.prophoto_icc())
    with pytest.raises(lc.CalibrationError, match=r"mancano.*b, c"):
        lc.check_names(["a", "b", "c"], tmp_path, known={"a", "b", "c"})


def test_tiffs_without_a_dng_are_listed(tmp_path):
    for name in ("a", "a-Modifica", "tavola_mdia-zero"):
        _tiff(tmp_path / f"{name}.tif", profile=icc.prophoto_icc())
    with pytest.raises(lc.CalibrationError, match=r"a-Modifica, tavola_mdia-zero"):
        lc.check_names(["a"], tmp_path, known={"a"})


def test_missing_lightroom_folder_stops(tmp_path):
    with pytest.raises(lc.CalibrationError, match="da_lightroom"):
        lc.check_names(["a"], tmp_path / "da_lightroom", known={"a"})


def test_names_that_match_are_returned(tmp_path):
    _tiff(tmp_path / "a.tif", profile=icc.prophoto_icc())
    _tiff(tmp_path / "b.tif", profile=icc.prophoto_icc())  # di un altro lotto: ammesso
    assert lc.check_names(["a"], tmp_path, known={"a", "b"}) == {"a": tmp_path / "a.tif"}


@pytest.mark.parametrize("sliders, word", [
    ({"whites": 150.0}, "whites"),
    ({"contrast": float("nan")}, "contrast"),
    ({"bianchi": 10.0}, "bianchi"),
])
def test_slider_out_of_range_stops(sliders, word):
    with pytest.raises(lc.CalibrationError, match=rf"prova.*{word}"):
        lc.check_sliders({"prova": sliders})


def test_every_planned_variant_is_valid():
    lc.check_sliders(lc.VARIANTS)
    for items in lc.LOTS.values():
        assert all(variant in lc.VARIANTS for _source, variant in items)


def test_validation_photos_never_in_calibration_lots():
    """Le foto di validazione stanno solo in due gruppi di misure (a ±100 e ai valori intermedi)
    e mai nell'elenco delle foto da cui si ricavano le formule."""
    assert not set(lc.VALIDATION) & set(lc.CALIBRATION)
    allowed = {"1c": (12, set(lc.VALIDATION_VARIANTS)), "3b": (10, set(lc.MIDDLE_3))}
    for lot, items in lc.LOTS.items():
        validation = [(s, v) for s, v in items if s in lc.VALIDATION]
        assert not validation or (lot in allowed and len(validation) == allowed[lot][0]
                                  and {v for _s, v in validation} == allowed[lot][1]), lot


def test_lot_3_in_its_own_folder_with_the_expected_files():
    """Il gruppo di misure più recente: 29 + 22 file, cartella separata, foto di taratura scelte."""
    assert (len(lc.LOTS["3a"]), len(lc.LOTS["3b"])) == (29, 22)
    assert lc.lot_folder("3a") == lc.lot_folder("3b") == lc.OUT_3 != lc.OUT
    sources = {s for lot in ("3a", "3b") for s, _v in lc.LOTS[lot]} - set(lc.VALIDATION)
    assert sources == {"scan_26", "scan_29", "scan_30", "scan_28"} <= set(lc.CALIBRATION)
    names = [lc.stem(s, v) for lot in ("3a", "3b") for s, v in lc.LOTS[lot]]
    assert len(set(names)) == len(names)


@pytest.mark.parametrize("where, message", [((), "manca"), ((0, 1), "presente in due cartelle")])
def test_lot_3_tiff_in_one_folder_only(tmp_path, monkeypatch, where, message):
    """Errore voluto: un TIFF del gruppo più recente messo anche nella cartella vecchia (o in nessuna)."""
    import lr_formula as lf
    folders = (tmp_path / "lotto3", tmp_path / "vecchia")
    for k in where:
        folders[k].mkdir()
        (folders[k] / "scan_26-luci_m100.tif").write_bytes(b"")
    monkeypatch.setattr(lf, "LR_FOLDERS", folders)
    with pytest.raises(lc.CalibrationError, match=message):
        lf.lr_path("scan_26-luci_m100")




def test_lots_fit_in_one_batch():
    assert all(len(items) <= 30 for lot, items in lc.LOTS.items() if lot != "1a")


@pytest.mark.parametrize("ours, theirs, exact", [
    ((100, 150), (100, 151), True),     # tavole: niente ritaglio, dimensioni uguali
    ((1000, 1500), (1000, 1300), False),  # proporzioni diverse (ritaglio toccato)
    ((1000, 1500), (500, 750), False),    # stesse proporzioni, metà misura
])
def test_size_mismatch_stops(ours, theirs, exact):
    with pytest.raises(lc.CalibrationError, match="dimensioni"):
        lc.check_shapes("x", ours, theirs, exact=exact)


def test_small_crop_rounding_is_accepted():
    lc.check_shapes("x", (3826, 5725), (3824, 5728), exact=False)


def test_lot_1a_bis_fits_in_one_batch():
    assert len(lc.LOTS["1a-bis"]) <= 30


def test_contexts_change_only_the_surround():
    """Stessi quadrati in tutte le tavole: cambia solo il resto dell'immagine."""
    reference, items = lc._chart("tavola_media")
    y, x = items[0]["box"]
    grid = (slice(y, items[-1]["box"][0] + lc.PATCH), slice(x, x + 16 * lc.PATCH))
    for context in lc.CHARTS:
        image, _ = lc._chart(context)
        assert np.array_equal(image[grid], reference[grid]), context


def test_mixed_contexts_separate_the_median_from_the_means():
    """Il disegno delle tavole: tra chiaro al 60% e al 40% la mediana salta di livello,
    le medie cambiano molto meno (altrimenti la prova non distingue le grandezze)."""
    stats = {c: lc.candidate_statistics(lc._chart(c)[0] * np.float32(2.0**lc.EXPOSURE))
             for c in ("tavola_mista_chiaro60", "tavola_mista_chiaro40")}
    jump = {n: stats["tavola_mista_chiaro60"][n] - stats["tavola_mista_chiaro40"][n] for n in stats["tavola_mista_chiaro40"]}
    assert jump["percentile 50"] > 4
    assert jump["media lineare"] < 1.5
