"""Export di un fotogramma (core/export/frame_export.py) e cornice pellicola
(core/export/film_frame.py), senza interfaccia.

- Senza cornice i file sono IDENTICI al byte a quelli della sequenza del comando del rullino
  (quella del comando del rullino, riscritta qui com'era).
- Con la cornice: foto centrata nella zona nera (margini misurati), proporzioni intatte,
  nessun pixel della foto toccato; cornici non valide rifiutate con il loro codice.
"""

import errno
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from render_reference import XYZ_TO_CAMERA, flat_frame, roll_levels, synthetic_base, synthetic_negative

from camera_oscura.core.export import film_frame as ff
from camera_oscura.core.export.dng import write_rendered_dng
from camera_oscura.core.export.files import SPACE_ADOBE_RGB, ExportError, write_jpeg
from camera_oscura.core.export.frame_export import (
    ERR_BAD_FILE_NAME,
    ERR_FILE_NAME_TOO_LONG,
    ERR_UNKNOWN_PLACEHOLDER,
    ERR_BAD_FORMAT,
    FORMAT_DNG,
    FORMAT_JPEG,
    FORMAT_TIFF,
    ExportOptions,
    check_stem,
    export_frame,
    file_stems,
    frame_steps,
    free_stem,
    target_paths,
)
from camera_oscura.core.export.metadata import metadata_from_dict
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.flat_field import build_flat_field
from camera_oscura.core.geometry import GeometrySettings
from camera_oscura.core.render import DEST_DNG, DEST_JPEG, Scan, Settings, convert, develop

METADATA = metadata_from_dict({"film": "Kodak Gold 200", "iso": 200, "place": "Lecce"}, "kodak-gold-200")


def _scan() -> Scan:
    return Scan(pixels=synthetic_negative(), xyz_to_camera=XYZ_TO_CAMERA, detection=None,
                base=synthetic_base(), flat=build_flat_field(flat_frame()), roll=roll_levels())


def _settings(**geometry) -> Settings:
    return Settings(builtin_profiles()["kodak-gold-200"], geometry=GeometrySettings(**geometry))


# ---------------------------------------------------------------------------
# Export di un fotogramma
# ---------------------------------------------------------------------------
def test_same_bytes_as_the_roll_command_sequence(tmp_path):
    """DNG e JPEG uguali al byte alla sequenza del comando del rullino."""
    scan, settings = _scan(), _settings(rotation=1)
    old = tmp_path / "old"
    old.mkdir()
    converted = convert(scan, settings, DEST_DNG)
    write_rendered_dng(old / "f.dng", develop(converted.pixels, settings, DEST_DNG,
                                              converted.baseline_exposure, converted.framing), metadata=METADATA)
    converted = convert(scan, settings, DEST_JPEG)
    jpeg = develop(converted.pixels, settings, DEST_JPEG, converted.baseline_exposure)
    write_jpeg(old / "f.jpg", jpeg.pixels, 92, long_side=1080, metadata=METADATA)

    new = tmp_path / "new"
    new.mkdir()
    done = export_frame(scan, settings, ExportOptions(FORMAT_DNG, also_jpeg=True, long_side=1080),
                        new, "f", METADATA)
    assert [p.name for p in done.paths] == ["f.dng", "f.jpg"]
    assert (new / "f.dng").read_bytes() == (old / "f.dng").read_bytes()
    assert (new / "f.jpg").read_bytes() == (old / "f.jpg").read_bytes()
    assert done.baseline_exposure == converted.baseline_exposure


def test_formats_and_options(tmp_path):
    scan, settings = _scan(), _settings()
    done = export_frame(scan, settings, ExportOptions(FORMAT_TIFF, also_jpeg=True, long_side=30,
                                                      write_metadata=False), tmp_path, "t")
    assert [p.suffix for p in done.paths] == [".tif", ".jpg"]
    with Image.open(tmp_path / "t.jpg") as image:  # la scansione finta è piccola: lato lungo 30
        assert max(image.size) == 30 and "xmp" not in image.info  # metadati spenti
    only = export_frame(scan, settings, ExportOptions(FORMAT_JPEG, also_jpeg=True), tmp_path, "j")
    assert [p.suffix for p in only.paths] == [".jpg"]  # "anche un JPEG" con JPEG principale: uno solo
    with pytest.raises(ExportError) as error:
        ExportOptions("png").formats()
    assert error.value.code == ERR_BAD_FORMAT


def test_frame_only_off_exports_the_whole_scan(tmp_path):
    scan, settings = _scan(), _settings()
    export_frame(scan, settings, ExportOptions(FORMAT_JPEG, frame_only=False), tmp_path, "whole")
    converted = convert(scan, Settings(settings.profile, frame_only=False), DEST_JPEG)
    with Image.open(tmp_path / "whole.jpg") as image:
        assert image.size == converted.pixels.shape[1::-1]


@pytest.mark.parametrize("stem", ["a:b", "a?b", "a*b", 'a"b', "a<b", "a>b", "a|b", "a/b", "a\\b",
                                  "", "CON", "nul", "LPT1.txt", "nome.", "nome "])
def test_windows_forbidden_names(stem, tmp_path):
    with pytest.raises(ExportError) as error:
        check_stem(stem)
    assert error.value.code == ERR_BAD_FILE_NAME
    with pytest.raises(ExportError):
        target_paths(tmp_path, stem, ExportOptions())


def test_free_stem_never_overwrites(tmp_path):
    options = ExportOptions(FORMAT_DNG, also_jpeg=True)
    (tmp_path / "IMG.jpg").write_bytes(b"x")  # basta uno dei due file
    assert free_stem(tmp_path, "IMG", options) == "IMG (2)"
    (tmp_path / "IMG (2).dng").write_bytes(b"x")
    assert free_stem(tmp_path, "IMG", options) == "IMG (3)"
    assert free_stem(tmp_path, "ALTRO", options) == "ALTRO"


def test_disk_full_leaves_no_half_file(tmp_path, monkeypatch):
    """Disco pieno durante il JPEG: il DNG finito resta, il JPEG a metà no; l'errore risale."""
    import camera_oscura.core.export.frame_export as fe

    def full(path, *args, **kwargs):
        Path(path).write_bytes(b"half")
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(fe, "write_jpeg", full)
    with pytest.raises(OSError) as error:
        export_frame(_scan(), _settings(), ExportOptions(FORMAT_DNG, also_jpeg=True), tmp_path, "f")
    assert error.value.errno == errno.ENOSPC
    assert (tmp_path / "f.dng").is_file() and not (tmp_path / "f.jpg").exists()


# ---------------------------------------------------------------------------
# Cornice pellicola
# ---------------------------------------------------------------------------
needs_builtin = pytest.mark.skipif(
    not ff.builtin_available(),
    reason="cornice incorporata (resources/film_frames/standard.png) mancante")


def _photo(h, w, seed=0):
    return np.random.default_rng(seed).integers(1, 255, (h, w, 3), dtype=np.uint8)


def _strip(width=600, height=800, holes=True, dark=(8, 8, 8), seed=0) -> np.ndarray:
    """Striscia finta in verticale: nero con un po' di rumore, due file di fori chiari ai lati
    (x 20-70 e 530-580, alti 40, ogni 90 px). Zona nera della foto: x 70-530."""
    rng = np.random.default_rng(seed)
    pixels = np.clip(np.full((height, width, 3), dark, np.int16) + rng.integers(-4, 5, (height, width, 3)),
                     0, 255).astype(np.uint8)
    if holes:
        for y in range(25, height - 40, 90):
            pixels[y:y + 40, 20:70] = 245
            pixels[y:y + 40, width - 70:width - 20] = 245
    return pixels


def _save(pixels, path, fmt=None, mode="RGB"):
    Image.fromarray(pixels, "RGB").convert(mode).save(path, format=fmt)
    return path


def test_user_frame_is_found_and_used_as_is(tmp_path):
    frame = ff.load_film_frame(_save(_strip(), tmp_path / "f.png"))
    assert frame.window[0] == 70 and frame.window[2] == 530 and not frame.builtin
    assert frame.holes == ((20, 70), (530, 580))
    photo = _photo(600, 400)
    out = ff.apply_film_frame(photo, frame, "testo ignorato", "michroma")
    ys, xs = np.nonzero((out == photo[0, 0]).all(axis=2))
    assert any(np.array_equal(out[y:y + 600, x:x + 400], photo) for y, x in zip(ys, xs))


def test_horizontal_user_frame_is_accepted(tmp_path):
    """Una cornice orizzontale (fori sopra e sotto) si gira in verticale e vale lo stesso."""
    frame = ff.load_film_frame(_save(np.ascontiguousarray(np.rot90(_strip())), tmp_path / "h.png"))
    assert frame.pixels.shape[0] > frame.pixels.shape[1] and frame.holes[0][1] <= frame.window[0]


def test_jpeg_and_tiff_frames_pass_the_same_checks(tmp_path):
    for name, fmt in (("f.jpg", "JPEG"), ("f.tif", "TIFF"), ("f_jpeg_ma.png", "JPEG")):  # anche estensione sbagliata
        assert ff.load_film_frame(_save(_strip(), tmp_path / name, fmt)).window[0] == 70


def _dark_bottom_photo():
    photo = _photo(800, 600, seed=3)
    photo[400:] = 5  # una foto con la parte bassa tutta nera
    return photo


@pytest.mark.parametrize("make, code", [
    (lambda p: _save(_photo(800, 600), p), ff.ERR_NO_WINDOW),                     # foto qualsiasi
    (lambda p: _save(_dark_bottom_photo(), p), ff.ERR_NO_HOLES),                  # foto con il fondo nero
    (lambda p: _save(np.zeros((800, 600, 3), np.uint8), p), ff.ERR_NO_HOLES),     # tutta nera
    (lambda p: _save(np.full((800, 600, 3), 255, np.uint8), p), ff.ERR_NO_WINDOW),  # tutta bianca
    (lambda p: _save(_strip(holes=False), p), ff.ERR_NO_HOLES),                   # nera senza fori
    (lambda p: _save(_strip(dark=(70, 20, 20), seed=1) // 1 + 0, p) and _sky(p), ff.ERR_NO_WINDOW),  # cielo
    (lambda p: _save(_strip(width=150, height=190), p), ff.ERR_TOO_SMALL),
    (lambda p: p.write_bytes(b"\x89PNG\r\n\x1a\nrotto"), ff.ERR_UNREADABLE),
    (lambda p: p.write_bytes(b""), ff.ERR_UNREADABLE),
    (lambda p: p.write_text("non sono un'immagine", encoding="utf-8"), ff.ERR_UNREADABLE),  # estensione sbagliata
    (lambda p: _save(_strip(), p, "BMP"), ff.ERR_FORMAT),
    (lambda p: _save(_strip(), p, mode="RGBA") and _with_hole(p), ff.ERR_TRANSPARENT),
])
def test_invalid_user_frames(tmp_path, make, code):
    """ERRORI VOLUTI (una foto con il fondo scuro non va accettata)."""
    path = tmp_path / "bad.png"
    make(path)
    with pytest.raises(ff.FilmFrameError) as error:
        ff.load_film_frame(path)
    assert error.value.code == code


def _sky(path):
    """Al posto del nero della zona centrale un cielo sfumato (non uniforme)."""
    pixels = np.asarray(Image.open(path)).copy()
    ramp = np.linspace(10, 75, pixels.shape[0], dtype=np.float32)[:, None, None]
    pixels[:, 75:525] = np.clip(ramp * np.array([0.4, 0.6, 1.0]), 0, 255).astype(np.uint8)
    Image.fromarray(pixels).save(path)
    return path


def _with_hole(path):
    pixels = np.asarray(Image.open(path)).copy()
    pixels[300:340, 200:280, 3] = 0  # un buco trasparente nella zona nera
    Image.fromarray(pixels, "RGBA").save(path)
    return path


def test_opaque_rgba_frame_is_accepted(tmp_path):
    assert ff.load_film_frame(_save(_strip(), tmp_path / "f.png", mode="RGBA")).window[0] == 70


def test_missing_frame_file(tmp_path):
    with pytest.raises(ff.FilmFrameError) as error:
        ff.load_film_frame(tmp_path / "non_esiste.png")
    assert error.value.code == ff.ERR_UNREADABLE


def test_builtin_missing_is_a_clear_error(tmp_path, monkeypatch):
    """Senza il PNG incorporato (fuori da Git): errore chiaro, nessun crash."""
    (tmp_path / "camera_oscura" / "resources" / "film_frames").mkdir(parents=True)
    monkeypatch.setattr(ff.resources, "files", lambda package: tmp_path / package)
    ff.builtin_film_frame.cache_clear()
    try:
        with pytest.raises(ff.FilmFrameError) as error:
            ff.builtin_film_frame()
        assert error.value.code == ff.ERR_BUILTIN_MISSING and not ff.builtin_available()
    finally:
        ff.builtin_film_frame.cache_clear()


@pytest.mark.parametrize("change, detail", [
    (lambda d: d.update(schema_version=3), "schema_version"),
    (lambda d: d["strip_135"].update(aspects=[]), "strip_135"),
    (lambda d: d["strip_135"].update(aspects=[0.5]), "strip_135"),
    (lambda d: d["medium_format"].update(side=2), "medium_format"),
    (lambda d: d.update(min_photo_side=True), "min_photo_side"),
    (lambda d: d.pop("max_aspect"), "max_aspect"),
    (lambda d: d["margins"].update(holes_side=-0.1), "tra 0 e 1"),
    (lambda d: d["text"].update(color=[300, 0, 0]), "text.color"),
    (lambda d: d.update(default_font="nessuno"), "default_font"),
    (lambda d: d.pop("margins"), "margins"),
])
def test_bad_frame_data(change, detail):
    """ERRORI VOLUTI nel file dei dati della cornice (film_frame.json)."""
    import copy
    import json
    from importlib import resources
    data = json.loads((resources.files("camera_oscura") / "resources" / "film_frames" / "film_frame.json")
                      .read_text(encoding="utf-8"))
    bad = copy.deepcopy(data)
    change(bad)
    with pytest.raises(ff.FilmFrameError) as error:
        ff.data_from_dict(bad)
    assert error.value.code == ff.ERR_BAD_DATA and detail in str(error.value)
    assert ff.data_from_dict(data).default_font == "archivo"


def test_every_bundled_font_draws(tmp_path):
    """I cinque caratteri inclusi si aprono e scrivono (anche con gli assi Width/Weight)."""
    data = ff.frame_data()
    assert len(data.fonts) == 5
    for font in data.fonts:
        assert ff._font(font, 40).getlength("Gold 200") > 0


@needs_builtin
def test_builtin_frame_is_valid():
    frame = ff.builtin_film_frame()
    left, top, right, bottom = frame.window
    height, width = frame.pixels.shape[:2]
    assert frame.builtin and height > width  # striscia verticale
    assert (bottom - top) == height and frame.holes[0][1] <= left and frame.holes[1][0] >= right


@needs_builtin
@pytest.mark.parametrize("h, w", [(2000, 3000), (3000, 2000), (1000, 2700), (2010, 3000)])
def test_photo_centered_untouched_with_margins(h, w):
    """Foto identica, intera, centrata nella zona nera; tra fori e foto il margine dei dati
    (almeno holes_side x lato lungo), verso le estremità almeno ends x lato lungo."""
    frame = ff.builtin_film_frame()
    photo = _photo(h, w)
    out = ff.apply_film_frame(photo, frame, "Gold 200")
    pixels, (left, top, right, bottom), scale = ff._layout(frame, h, w, "Gold 200", None)
    assert out.shape[:2] == (round(pixels.shape[0] * scale), round(pixels.shape[1] * scale))
    x = round(left * scale + ((right - left) * scale - w) / 2)
    y = round(top * scale + ((bottom - top) * scale - h) / 2)
    assert np.array_equal(out[y:y + h, x:x + w], photo)
    margins = (x - left * scale, right * scale - x - w, y - top * scale, bottom * scale - y - h)
    assert abs(margins[0] - margins[1]) <= 1.5 and abs(margins[2] - margins[3]) <= 1.5
    data = ff.frame_data()
    across = margins[2] if w > h else margins[0]  # i fori sono sopra e sotto per le foto orizzontali
    along = margins[0] if w > h else margins[2]
    assert across >= data.holes_side * max(h, w) - 1 and along >= data.ends * max(h, w) - 1


@needs_builtin
def test_landscape_photo_gets_a_rotated_frame():
    out = ff.apply_film_frame(_photo(200, 300), ff.builtin_film_frame())
    assert out.shape[1] > out.shape[0]
    out = ff.apply_film_frame(_photo(300, 200), ff.builtin_film_frame())
    assert out.shape[0] > out.shape[1]


@needs_builtin
def test_empty_text_shrinks_to_the_holes():
    """Testo vuoto: la striscia si stringe ai fori, con lo stesso bordo nero sui due lati.
    Con un testo i due lati si allargano dello STESSO spazio: la striscia resta simmetrica."""
    frame = ff.builtin_film_frame()
    plain, window, _s = ff._layout(frame, 300, 200, "", None)
    (a0, _a1), (_b0, b1) = ff.find_holes(plain, window)  # stessa misura dei fori dell'app
    assert abs(a0 - (plain.shape[1] - b1)) <= 2  # stesso bordo nero ai due lati
    assert np.array_equal(ff._layout(frame, 300, 200, "   ", None)[0], plain)  # solo spazi = vuoto
    for text_value in ("Gold 200", "Una pellicola dal nome lunghissimo ok"):  # anche un testo molto lungo
        text, text_window, _s = ff._layout(frame, 300, 200, text_value, None)
        (t0, _t1), (_u0, u1) = ff.find_holes(text, text_window)
        assert text.shape[1] > plain.shape[1]
        assert abs(t0 - (text.shape[1] - u1)) <= 2  # stesso spazio a sinistra e a destra
        assert t0 - a0 == (text.shape[1] - plain.shape[1]) // 2


@needs_builtin
def test_very_long_text_stays_on_the_edge():
    """ERRORE VOLUTO: testo oltre il massimo (40 caratteri) o lunghissimo: si tronca e si
    rimpicciolisce, resta sul bordo (mai sopra i fori o la foto) e la striscia resta simmetrica."""
    frame = ff.builtin_film_frame()
    long_text = "KODAK GOLD 200 " * 10
    text, window, _s = ff._layout(frame, 300, 200, long_text, None)
    plain, _w, _s = ff._layout(frame, 300, 200, long_text[:40], None)
    assert np.array_equal(text, plain)  # oltre i 40 caratteri non cambia nulla
    (t0, _t1), _right = ff.find_holes(text, window)
    short, _w, _s = ff._layout(frame, 300, 200, "x", None)  # stesso bordo, testo diverso
    changed = np.flatnonzero((text != short).any(axis=(0, 2)))
    assert changed.size and changed.max() < t0  # cambia solo il bordo a sinistra dei fori


@needs_builtin
def test_fonts_change_only_the_text():
    frame = ff.builtin_film_frame()
    a = ff._layout(frame, 300, 200, "Gold 200", "archivo")[0]
    b = ff._layout(frame, 300, 200, "Gold 200", "michroma")[0]
    changed = np.flatnonzero((a != b).any(axis=(0, 2)))
    assert changed.size and changed.max() < np.flatnonzero((a.min(axis=2) > 190).mean(axis=0) > 0.2)[0]


@needs_builtin
def test_jpeg_long_side_includes_the_frame(tmp_path):
    pixels = np.full((900, 1350, 3), 0.18, np.float32)
    write_jpeg(tmp_path / "c.jpg", pixels, 92, long_side=1080, film_frame=ff.builtin_film_frame())
    with Image.open(tmp_path / "c.jpg") as image:
        assert 1070 <= max(image.size) <= 1080
    write_jpeg(tmp_path / "a.jpg", pixels, 92, SPACE_ADOBE_RGB, film_frame=ff.builtin_film_frame(),
               frame_text="Gold 200", frame_font="oxanium")
    with Image.open(tmp_path / "a.jpg") as image:
        assert max(image.size) > 1350  # senza lato lungo la foto resta intera, la cornice si aggiunge


# ---------------------------------------------------------------------------
# Passi dell'export e nome dei file
# ---------------------------------------------------------------------------
def test_frame_steps_follow_the_formats():
    assert frame_steps(ExportOptions(FORMAT_DNG, also_jpeg=True)) == ["convert_dng", "write_dng", "convert",
                                                                      "write_jpeg"]
    assert frame_steps(ExportOptions(FORMAT_TIFF, also_jpeg=True)) == ["convert", "write_tiff", "write_jpeg"]
    assert frame_steps(ExportOptions(FORMAT_JPEG)) == ["convert", "write_jpeg"]


def test_step_callback_and_stop_before_writing(tmp_path):
    """`step` arriva prima di ogni passo, in ordine; un'eccezione lì ferma l'export: nessun file a
    metà, un file che c'era già NON si tocca."""
    seen = []
    export_frame(_scan(), _settings(), ExportOptions(FORMAT_DNG, also_jpeg=True), tmp_path, "f", step=seen.append)
    assert seen == frame_steps(ExportOptions(FORMAT_DNG, also_jpeg=True))
    old = tmp_path / "g.dng"
    old.write_bytes(b"old")

    def stop(name):
        if name == "write_dng":
            raise RuntimeError("Annulla")

    with pytest.raises(RuntimeError):
        export_frame(_scan(), _settings(), ExportOptions(FORMAT_DNG, also_jpeg=True), tmp_path, "g", step=stop)
    assert old.read_bytes() == b"old" and not (tmp_path / "g.jpg").exists()


@pytest.mark.parametrize("template, frames, expected", [
    ("{name}", [("A", 1), ("B", 2)], {"A": "A", "B": "B"}),
    ("{roll}_{n}", [("A", 1), ("B", 12)], {"A": "Rullino 5 1-1_01", "B": "Rullino 5 1-1_12"}),
    ("Lecce", [("A", 1), ("B", 2)], {"A": "Lecce_01", "B": "Lecce_02"}),     # più fotogrammi: numero in coda
    ("Lecce", [("A", 3)], {"A": "Lecce"}),                                  # uno solo: nome intero
    ("{roll}", [("A", 1), ("B", 2)], {"A": "Rullino 5 1-1_01", "B": "Rullino 5 1-1_02"}),
    ("  {name}  ", [("A", 1)], {"A": "A"}),
    # regole del nome dei file
    ("", [("IMG_1", 1), ("IMG_2", 2)], {"IMG_1": "IMG_1", "IMG_2": "IMG_2"}),   # vuoto: nome della scansione
    ("   ", [("IMG_1", 4)], {"IMG_1": "IMG_1"}),                               # solo spazi: idem
    ("PROVA RINOMINA", [("A", 7)], {"A": "PROVA RINOMINA"}),                   # una foto: nome esatto
    ("PROVA RINOMINA", [("A", 7), ("B", 30)], {"A": "PROVA RINOMINA_01", "B": "PROVA RINOMINA_02"}),
    ("{name}_v", [("A", 1), ("B", 2)], {"A": "A_v", "B": "B_v"}),              # segnaposto: come scritto
    ("{n}", [("A", 3), ("B", 12)], {"A": "03", "B": "12"}),
])
def test_file_stems(template, frames, expected):
    assert file_stems(template, frames, "Rullino 5 1:1", 36) == expected


def test_progressive_number_width_follows_the_count():
    """Nome semplice su molti fotogrammi: zeri in base a QUANTI sono (2 cifre fino a 99, poi 3)."""
    frames = [(f"F{i}", i) for i in range(1, 101)]
    stems = file_stems("Lecce", frames, "r", 100)
    assert stems["F1"] == "Lecce_001" and stems["F100"] == "Lecce_100"
    assert file_stems("Lecce", frames[:9], "r", 100)["F9"] == "Lecce_09"


def test_file_stems_never_duplicate():
    """Due fotogrammi con lo stesso nome risultante: numero in coda, mai uno sopra l'altro."""
    stems = file_stems("{name}x", [("a", 1), ("a ", 2)], "r", 36)  # "a" e "a " -> stesso nome dopo il modello?
    assert len(set(stems.values())) == len(stems)
    stems = file_stems("{roll}-{name}", [("A", 1), ("B", 2)], "R", 36)
    assert stems == {"A": "R-A", "B": "R-B"}


@pytest.mark.parametrize("template, code", [
    ("a:b", ERR_BAD_FILE_NAME), ("a?{n}", ERR_BAD_FILE_NAME), ("CON", ERR_BAD_FILE_NAME),
    ("nome.", ERR_BAD_FILE_NAME), ("{nome}", ERR_UNKNOWN_PLACEHOLDER), ("x" * 151, ERR_FILE_NAME_TOO_LONG),
])
def test_bad_file_name_templates(template, code):
    """ERRORI VOLUTI: caratteri e nomi vietati da Windows, segnaposto sconosciuto, nome troppo
    lungo (il modello vuoto non è più un errore: vale il nome della scansione)."""
    with pytest.raises(ExportError) as error:
        file_stems(template, [("A", 1)], "rullino", 36)
    assert error.value.code == code


@needs_builtin
def test_scaled_frame_gives_the_same_layout_in_proportion():
    """L'anteprima compone su una copia ridotta della cornice; stessa
    composizione in proporzione (margini, testo, foto centrata), molto più leggera."""
    frame = ff.builtin_film_frame()
    small = ff.scaled(frame, 1000)
    assert max(small.pixels.shape[:2]) == 1000 and small.builtin
    assert ff.scaled(small, 2000) is small  # mai ingrandire
    full = ff.framed_size(frame, 300, 200, "Gold 200")
    reduced = ff.framed_size(small, 300, 200, "Gold 200")
    assert abs(full[0] / full[1] - reduced[0] / reduced[1]) < 0.01
    photo = _photo(300, 200)
    out = ff.apply_film_frame(photo, small, "Gold 200")
    ys, xs = np.nonzero((out == photo[0, 0]).all(axis=2))
    assert any(np.array_equal(out[y:y + 300, x:x + 200], photo) for y, x in zip(ys, xs))



def test_user_frame_gets_the_same_margin_as_the_film_strip(tmp_path):
    """Anche la cornice dell'utente ha il margine nero tra fori e foto (stesso dato
    della cornice incorporata), anche con i fori attaccati ai bordi dell'immagine."""
    pixels = _strip()
    pixels[:, :20] = pixels[:, 30:50]   # fori a filo del bordo sinistro...
    pixels[:, 580:] = pixels[:, 30:50]  # ...e del destro (ERRORE VOLUTO: niente nero fuori dai fori)
    for y in range(25, 760, 90):
        pixels[y:y + 40, 0:70] = 245
        pixels[y:y + 40, 530:600] = 245
    frame = ff.load_film_frame(_save(pixels, tmp_path / "f.png"))
    assert frame.holes[0][0] == 0 and frame.holes[1][1] == 600
    photo = _photo(600, 400)
    out = ff.apply_film_frame(photo, frame)
    pixels_l, (left, top, right, bottom), scale = ff._layout(frame, 600, 400, "", None)
    x = round(left * scale + ((right - left) * scale - 400) / 2)
    assert np.array_equal(out[:, x:x + 400][round(top * scale + ((bottom - top) * scale - 600) / 2):][:600], photo)
    data = ff.frame_data()
    assert x - left * scale >= data.holes_side * 600 - 1  # nero tra fori e foto, come la Film strip


# --------------------------------------------------------------------------- formati non 35 mm
@needs_builtin
@pytest.mark.parametrize("h, w, kind", [
    (2000, 3000, ff.STRIP_135),   # 35 mm
    (1000, 2708, ff.STRIP_135),   # XPan
    (3000, 3000, ff.STRIP_120),   # 6x6
    (2240, 2780, ff.STRIP_120),   # 6x7
    (2075, 2800, ff.STRIP_120),   # 6x4,5
    (1000, 3000, ff.STRIP_120),   # 6x17
    (3000, 1000, ff.STRIP_120),   # 6x17 in verticale
])
def test_frame_follows_the_photo_proportions(h, w, kind):
    """La cornice incorporata segue le proporzioni della foto: con i fori solo vicino al 3:2 e
    all'XPan, senza fori (120) per gli altri; foto sempre identica e intera, nero attorno su
    tutti i lati, e il JPEG ha all'incirca le proporzioni della foto (mai una striscia 3:2
    attorno a un quadrato; la striscia 135 è lunga quanto la foto più al massimo un passo)."""
    frame = ff.builtin_film_frame()
    assert ff.strip_kind(h, w) == kind
    photo = _photo(h, w)
    out = ff.apply_film_frame(photo, frame, "Ektar 100")
    found = np.argwhere(np.all(out == photo[0, 0], axis=2))
    y, x = next((int(a), int(b)) for a, b in found if np.array_equal(out[a:a + h, b:b + w], photo))
    assert 0 < y and y + h < out.shape[0] and 0 < x and x + w < out.shape[1]
    along = (out.shape[1] - w) if w > h else (out.shape[0] - h)  # nero in più lungo la striscia
    _start, pitch = ff._hole_band(frame)
    scale = ff._layout(frame, h, w, "", None)[2]
    assert along <= 2 * ff.frame_data().ends * max(h, w) + pitch * scale + 2  # al massimo un passo in più
    if kind == ff.STRIP_120:  # niente fori: proporzioni della foto e nessuna zona quasi bianca
        assert abs((out.shape[1] / out.shape[0]) / (w / h) - 1) < 0.15
        mask = np.ones(out.shape[:2], bool)
        mask[y:y + h, x:x + w] = False
        assert not (out.min(axis=2)[mask] > ff.HOLE_LEVEL).any()


@needs_builtin
@pytest.mark.parametrize("h, w", [(1000, 3000), (3000, 3000), (2240, 2780)])
def test_medium_border_without_hole_glow(h, w):
    """Variante 120: il bordo è nero uniforme. Errore voluto (prova del 6x17): il nero preso fino
    ai lati della zona nera portava l'alone arancione dei fori sul bordo (sfocato 26 contro 4).
    Sfocatura 25 px: i puntini chiari isolati del nero (voluti) spariscono, una macchia no."""
    import cv2
    photo = np.full((h, w, 3), 128, np.uint8)
    out = ff.apply_film_frame(photo, ff.builtin_film_frame())
    blur = cv2.blur(out.max(axis=2).astype(np.float32), (25, 25))
    ys, xs = np.nonzero(np.all(out == 128, axis=2))
    blur[ys.min() - 15:ys.max() + 16, xs.min() - 15:xs.max() + 16] = 0  # la foto e il suo contorno
    assert blur.max() < 10


@needs_builtin
@pytest.mark.parametrize("h, w", [(2000, 3000), (1000, 2708), (2100, 3000), (3000, 1900)])
def test_holes_whole_and_never_stretched(h, w):
    """Striscia 135 allungata o accorciata: i fori sono interi, tutti della stessa misura e a
    passo regolare (si ripete un passo intero, mai si stira)."""
    import cv2
    frame = ff.builtin_film_frame()
    out = ff.apply_film_frame(_photo(h, w), frame)
    if w > h:
        out = np.rot90(out, k=1)
    bright = (out.min(axis=2) > ff.HOLE_LEVEL).astype(np.uint8)
    count, _l, stats, centers = cv2.connectedComponentsWithStats(bright)
    keep = stats[1:, cv2.CC_STAT_AREA] > 50
    heights = stats[1:, cv2.CC_STAT_HEIGHT][keep]
    assert len(heights) >= 2 * ff.MIN_HOLES
    assert heights.max() - heights.min() <= 3  # nessun foro tagliato o stirato
    left_column = np.sort(centers[1:][keep][centers[1:][keep][:, 0] < out.shape[1] / 2][:, 1])
    gaps = np.diff(left_column)
    assert gaps.max() - gaps.min() <= 3  # passo regolare anche dove la striscia si ripete
    _start, pitch = ff._hole_band(frame)
    scale = ff._layout(frame, h, w, "", None)[2]
    assert abs(np.median(gaps) - pitch * scale) <= 2  # stessa scala dei fori: mai stirati


@needs_builtin
@pytest.mark.parametrize("h, w, code", [
    (100, 1000, ff.ERR_BAD_ASPECT),       # 10:1
    (3000, 290, ff.ERR_BAD_ASPECT),       # verticale oltre 4:1
    (1, 5, ff.ERR_PHOTO_TOO_SMALL),
    (7, 1, ff.ERR_PHOTO_TOO_SMALL),
    (15, 15, ff.ERR_PHOTO_TOO_SMALL),
])
def test_absurd_photo_gives_an_error_not_a_deformed_frame(h, w, code):
    """ERRORI VOLUTI: proporzioni assurde o foto minuscola → codice d'errore, mai una cornice
    deformata né un crash; anche per la misura del JPEG (lato lungo)."""
    frame = ff.builtin_film_frame()
    for call in (lambda: ff.apply_film_frame(_photo(h, w), frame),
                 lambda: ff.photo_long_side(frame, h, w, 1080)):
        with pytest.raises(ff.FilmFrameError) as error:
            call()
        assert error.value.code == code


def test_user_frame_mismatch_only_for_other_proportions():
    """Cornice dell'utente: resta com'è; `user_frame_mismatch` dice se la sua zona
    nera ha proporzioni diverse dalla foto (la finestra Esporta lo mostra)."""
    user = ff.FilmFrame(np.zeros((600, 400, 3), np.uint8), (50, 0, 350, 450), ((0, 40), (360, 400)))
    assert not ff.user_frame_mismatch(user, 2000, 3000)   # 3:2 in una zona 3:2
    assert not ff.user_frame_mismatch(user, 3000, 2000)   # anche girata
    assert ff.user_frame_mismatch(user, 3000, 3000)       # quadrato
    assert ff.user_frame_mismatch(user, 1000, 2708)       # XPan
    builtin = ff.FilmFrame(user.pixels, user.window, user.holes, builtin=True)
    assert not ff.user_frame_mismatch(builtin, 3000, 3000)  # la incorporata si adatta da sola


@needs_builtin
@pytest.mark.parametrize("h, w", [(1443, 1443), (1443, 1790), (1790, 1443), (797, 2160), (1440, 2160), (2160, 1440)])
def test_framed_size_matches_the_real_frame(h, w):
    """`framed_size` (per la variante 120 solo aritmetica, senza costruire i pixel) = misura
    vera del JPEG con la cornice: quadrato, 6×7 orizzontale e verticale, XPan, 3:2."""
    frame = ff.builtin_film_frame()
    assert ff.framed_size(frame, h, w, "Ektar") == ff.apply_film_frame(_photo(h, w), frame, "Ektar").shape[:2]


def test_medium_frame_not_kept_in_memory():
    """La variante 120 è grande quanto la foto: nessuna cache che la tenga dopo l'export."""
    assert not hasattr(ff._medium, "cache_info")
