"""Interfaccia: la sezione dei dati del fotogramma nel pannello Dati (data a tre
menu, ora, tempo di posa, diaframma, luogo, coordinate; "ROLL" e ×; "This frame | Whole roll"),
il formato della data nelle Impostazioni, Ctrl+Z sui dati, l'export con i dati di ogni
fotogramma. Errori voluti. Piattaforma offscreen; i test con fotogrammi veri
COPIANO le scansioni in una cartella temporanea."""

from __future__ import annotations

import json

import pytest
from PIL import Image
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from camera_oscura.catalog.catalog import Catalog
from camera_oscura.ui.develop.roll_panel import (
    APERTURES, DATE_ORDER_KEY, SHUTTER_SPEEDS, RollPanel, compose_date, date_formats,
)
from camera_oscura.ui.main_window import MainWindow
from test_ui_hover_and_compare import choose
from test_ui_develop import (  # noqa: F401  (fixture e aiuti comuni)
    ROLL, _copy_scans, _fake_roll, _import, _preview_done, _shown, _wait, app, errors, needs_roll, window,
)
from test_ui_export import fake_engine  # noqa: F401

ROLL_DATA = {"camera": "Canon AE-1 Program", "iso": 200, "date": "2026-10-12", "place": "Lecce",
             "exposure_time": "1/125", "f_number": 8.0}


def _open(app, window, tmp_path, name="A") -> tuple[int, RollPanel]:
    roll_id = _fake_roll(window, tmp_path)
    window.catalog.set_roll_metadata(roll_id, ROLL_DATA)
    window.open_in_develop(roll_id, name)
    _shown(app, window)
    return roll_id, window.develop.roll_panel


def _own(window, roll_id, name="A") -> dict:
    return window.catalog.frame_metadata(roll_id, name)


# --------------------------------------------------------------------------- senza Qt
@pytest.mark.parametrize("parts, expected", [
    ((None,) * 5, (None, "")),
    ((12, 10, 2026, None, None), ("2026-10-12", "")),
    ((12, 10, 2026, 9, 5), ("2026-10-12T09:05", "")),
    ((12, None, 2026, None, None), (None, "date_incomplete")),  # campi lasciati a metà
    ((None, None, None, 14, 30), (None, "time_without_date")),
    ((12, 10, 2026, 14, None), (None, "time_incomplete")),
    ((31, 2, 2026, None, None), (None, "date_impossible")),
    ((29, 2, 2023, None, None), (None, "date_impossible")),
    ((29, 2, 2024, None, None), ("2024-02-29", "")),
])
def test_compose_date(parts, expected):
    assert compose_date(*parts) == expected


def test_menus_have_the_shutter_times_and_thirds_of_stop(app):
    panel = RollPanel()
    assert [panel.shutter.itemText(i) for i in range(panel.shutter.count())] == [
        "––", "B", "2 s", "1 s", "1/2", "1/4", "1/8", "1/15", "1/30", "1/60", "1/125", "1/250", "1/500", "1/1000"]
    assert [panel.shutter.itemData(i) for i in range(1, panel.shutter.count())] == list(SHUTTER_SPEEDS)
    texts = [panel.aperture.itemText(i) for i in range(1, panel.aperture.count())]
    assert texts[0] == "f/1.4" and texts[-1] == "f/22" and len(APERTURES) == 25 and "f/5.6" in texts
    assert panel.year.itemData(1) > panel.year.itemData(2)  # le più recenti in alto
    panel.close()


def test_date_format_from_settings(app, tmp_path):
    prefs = QSettings(str(tmp_path / "p.ini"), QSettings.IniFormat)
    assert date_formats(prefs) == ("dmy", "24")
    prefs.setValue(DATE_ORDER_KEY, "nonsense")  # ERRORE VOLUTO: valore sconosciuto → di partenza
    assert date_formats(prefs) == ("dmy", "24")
    panel = RollPanel()
    panel.set_roll({"date": "2026-10-12T15:05"}, "kodak-gold-200")
    panel.show()
    app.processEvents()
    panel.set_formats("ymd", "12")
    app.processEvents()
    order = sorted((panel.day, panel.month, panel.year), key=lambda b: b.x())
    assert order == [panel.year, panel.month, panel.day]
    assert panel.hour.currentText() == "3 PM" and panel.minute.currentText() == "05"
    panel.set_formats("mdy", "24")
    app.processEvents()
    assert sorted((panel.day, panel.month, panel.year), key=lambda b: b.x()) == [panel.month, panel.day, panel.year]
    assert panel.hour.currentText() == "15"
    panel.close()


def test_settings_dialog_dates(window, errors):
    from camera_oscura.ui.dialogs.settings import SettingsDialog
    dialog = SettingsDialog(window)
    QTest.mouseClick(dialog.date_order.button(2), Qt.LeftButton)
    QTest.mouseClick(dialog.clock.button(1), Qt.LeftButton)
    assert date_formats(window.settings) == ("ymd", "12")
    dialog.close()


def test_value_not_in_the_menus_is_kept(app):
    """Un file del rullino scritto a mano con 1/320, f/1.2 o il 1875: il menu lo mostra, non lo perde."""
    panel = RollPanel()
    panel.set_roll({"exposure_time": "1/320", "f_number": 1.2, "date": "1875-05-01"}, "kodak-gold-200")
    assert panel.shutter.currentText() == "1/320" and panel.aperture.currentText() == "f/1.2"
    assert panel.year.currentText() == "1875"
    panel.close()


# --------------------------------------------------------------------------- sezione del fotogramma
def test_frame_shows_roll_values_greyed_with_roll_tag(app, window, tmp_path, errors):
    roll_id, panel = _open(app, window, tmp_path)
    assert panel.frame_title.title.text() == "Frame 1"
    assert panel.shutter.currentData() == "1/125" and panel.aperture.currentData() == 8.0
    assert (panel.day.currentData(), panel.month.currentData(), panel.year.currentData()) == (12, 10, 2026)
    assert panel.edits["place"].text() == "Lecce"
    for group in ("date", "exposure_time", "f_number", "place"):
        assert panel.tags[group].isVisible() and not panel.clears[group].isVisible(), group
    assert not panel.tags["coordinates"].isVisible()  # il rullino non ha coordinate: niente "ROLL"
    assert panel.shutter.property("inherited") is True
    assert panel.legend.isVisible()


def test_frame_value_then_x_back_to_the_roll(app, window, tmp_path, errors):
    roll_id, panel = _open(app, window, tmp_path)
    choose(panel.shutter, "1/500")
    assert _own(window, roll_id) == {"exposure_time": "1/500"}
    assert panel.clears["exposure_time"].isVisible() and not panel.tags["exposure_time"].isVisible()
    assert panel.shutter.property("inherited") is False
    # il fotogramma B non cambia, il rullino nemmeno
    assert _own(window, roll_id, "B") == {}
    assert window.catalog.roll_data(roll_id)["metadata"]["exposure_time"] == "1/125"
    QTest.mouseClick(panel.clears["exposure_time"], Qt.LeftButton)  # la ×
    assert _own(window, roll_id) == {}
    assert panel.shutter.currentData() == "1/125" and panel.tags["exposure_time"].isVisible()


def test_choosing_the_roll_value_does_not_detach_it(app, window, tmp_path, errors):
    roll_id, panel = _open(app, window, tmp_path)
    choose(panel.aperture, 8.0)  # la stessa voce mostrata
    panel.edits["place"].setFocus()
    panel.edits["place"].editingFinished.emit()  # uscire dal campo senza cambiarlo
    assert _own(window, roll_id) == {}


def test_bulb_and_place_and_coordinates_of_the_frame(app, window, tmp_path, errors):
    roll_id, panel = _open(app, window, tmp_path)
    choose(panel.shutter, "B")
    place = panel.edits["place"]
    place.setFocus()
    place.selectAll()
    QTest.keyClicks(place, "Ascoli Piceno")
    QTest.keyClick(place, Qt.Key_Return)
    coords = panel.edits["coordinates"]
    coords.setFocus()
    QTest.keyClicks(coords, "44.69, 10.63")
    QTest.keyClick(coords, Qt.Key_Return)
    assert _own(window, roll_id) == {"exposure_time": "B", "place": "Ascoli Piceno", "latitude": 44.69,
                                     "longitude": 10.63}
    spec = window.catalog.roll_spec(roll_id)
    a, b = (spec.metadata_for(f) for f in spec.frames)
    assert (a.place, b.place, a.exposure_time, b.exposure_time) == ("Ascoli Piceno", "Lecce", "B", "1/125")


@pytest.mark.parametrize("steps, message, kept", [
    # 31 ottobre (valido, salvato) poi febbraio: il 31 febbraio NON si salva, resta il 31 ottobre
    ([("day", 31), ("month", 2)], "does not exist", {"date": "2026-10-31"}),
    ([("day", None)], "day, the month and the year", {}),  # campi lasciati a metà
    ([("hour", 14)], "hours and the minutes", {}),
])
def test_bad_dates_are_not_saved(app, window, tmp_path, errors, steps, message, kept):
    """ERRORE VOLUTO: data impossibile o a metà → errore sotto la data, nulla di sbagliato salvato."""
    roll_id, panel = _open(app, window, tmp_path)
    for box, value in steps:
        choose(getattr(panel, box), value)
    assert panel.errors["date"].isVisible() and message in panel.errors["date"].text()
    assert _own(window, roll_id) == kept
    assert window.catalog.roll_data(roll_id)["metadata"]["date"] == "2026-10-12"


def test_time_without_date_on_a_roll_without_date(app, window, tmp_path, errors):
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    panel = window.develop.roll_panel
    choose(panel.hour, 9)
    choose(panel.minute, 30)
    assert "needs a date" in panel.errors["date"].text() and _own(window, roll_id) == {}


@pytest.mark.parametrize("text", ["95, 10", "44.8, 200", "44.8,", "Lecce", "44.8; 10; 3"])
def test_bad_coordinates_are_not_saved(app, window, tmp_path, errors, text):
    """ERRORE VOLUTO: coordinate fuori scala o scritte male."""
    roll_id, panel = _open(app, window, tmp_path)
    coords = panel.edits["coordinates"]
    coords.setFocus()
    QTest.keyClicks(coords, text)
    QTest.keyClick(coords, Qt.Key_Return)
    assert panel.errors["coordinates"].isVisible() and _own(window, roll_id) == {}


def test_whole_roll_scope_changes_the_roll(app, window, tmp_path, errors):
    roll_id, panel = _open(app, window, tmp_path)
    choose(panel.shutter, "1/60")  # A ha il suo tempo
    QTest.mouseClick(panel.scope.button(1), Qt.LeftButton)  # "Whole roll"
    assert panel.shutter.currentData() == "1/125" and not panel.legend.isVisible()
    assert panel.frame_title.title.text() == "Whole roll"  # mai "Frame 1" mentre si cambia il rullino
    choose(panel.aperture, 11.0)
    data = window.catalog.roll_data(roll_id)["metadata"]
    assert data["f_number"] == 11.0 and data["camera"] == "Canon AE-1 Program"  # la busta resta
    assert _own(window, roll_id) == {"exposure_time": "1/60"}
    QTest.mouseClick(panel.scope.button(0), Qt.LeftButton)
    assert panel.aperture.currentData() == 11.0 and panel.tags["f_number"].isVisible()


def test_frame_change_shows_that_frames_data(app, window, tmp_path, errors):
    roll_id, panel = _open(app, window, tmp_path)
    choose(panel.aperture, 2.8)
    window.develop.move(1)
    app.processEvents()
    assert window.develop.name == "B" and panel.frame_title.title.text() == "Frame 2"
    assert panel.aperture.currentData() == 8.0 and panel.tags["f_number"].isVisible()
    window.develop.move(-1)
    app.processEvents()
    assert panel.aperture.currentData() == 2.8 and panel.clears["f_number"].isVisible()


def test_undo_redo_frame_data(app, window, tmp_path, errors):
    """Ctrl+Z dopo aver cambiato un dato del fotogramma: torna com'era; Ctrl+Y lo rimette."""
    roll_id, panel = _open(app, window, tmp_path)
    develop = window.develop
    choose(panel.shutter, "1/250")
    develop._last_step = None  # due scelte separate (non nello stesso secondo)
    choose(panel.aperture, 5.6)
    assert _own(window, roll_id) == {"exposure_time": "1/250", "f_number": 5.6}
    develop.setFocus()
    develop.undo()
    assert _own(window, roll_id) == {"exposure_time": "1/250"}
    assert panel.aperture.currentData() == 8.0 and panel.tags["f_number"].isVisible()
    develop.undo()
    assert _own(window, roll_id) == {}
    develop.redo()
    develop.redo()
    assert _own(window, roll_id) == {"exposure_time": "1/250", "f_number": 5.6}
    assert panel.aperture.currentData() == 5.6


def test_shortcut_ctrl_z_undoes_frame_data(app, window, tmp_path, errors):
    roll_id, panel = _open(app, window, tmp_path)
    choose(panel.shutter, "1/30")
    window.develop.preview.setFocus()
    QTest.keyClick(window.develop.preview, Qt.Key_Z, Qt.ControlModifier)
    app.processEvents()
    assert _own(window, roll_id) == {}


def test_closing_right_after_a_change_saves_it(app, tmp_path, errors):
    """Chiusura dell'app subito dopo una modifica (campo ancora in scrittura): il dato c'è."""
    prefs = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    window = MainWindow(prefs)
    roll_id, panel = _open(app, window, tmp_path)
    choose(panel.aperture, 16.0)
    place = panel.edits["place"]
    place.setFocus()
    place.selectAll()
    QTest.keyClicks(place, "Modena")  # niente Invio: si chiude con il campo in modifica
    catalog_path = window.catalog.path
    window.close()
    window.deleteLater()
    QApplication.processEvents()
    with Catalog(catalog_path) as catalog:
        assert catalog.frame_metadata(roll_id, "A") == {"f_number": 16.0, "place": "Modena"}


def test_frame_without_scan_keeps_data_editable(app, window, tmp_path, errors):
    roll_id = _fake_roll(window, tmp_path)
    (tmp_path / "finte" / "A.CR3").unlink()  # scansione spostata
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    panel = window.develop.roll_panel
    assert panel.shutter.isEnabled()
    choose(panel.shutter, "1/1000")
    assert _own(window, roll_id) == {"exposure_time": "1/1000"}
    window.develop.undo()  # Ctrl+Z funziona anche senza la scansione
    assert _own(window, roll_id) == {}


def test_removed_roll_does_not_crash(app, window, tmp_path, errors):
    """ERRORE VOLUTO: il rullino tolto dal catalogo mentre il pannello lo mostra ancora."""
    roll_id, panel = _open(app, window, tmp_path)
    window.catalog.remove_roll(roll_id)
    panel.frameMetadataEdited.emit({"f_number": 4.0}, "f_number")  # nessuna eccezione
    window.develop.undo()


def test_old_version_roll_gets_a_backup_on_the_first_change(app, window, tmp_path, errors):
    folder = tmp_path / "vecchio"
    folder.mkdir()
    for name in ("A.CR3", "B.CR3"):
        (folder / name).write_bytes(b"x")
    old = {"schema_version": 1, "film_profile": "kodak-gold-200", "sessions": {"vecchio": {"folder": "."}},
           "frames": [{"session": "vecchio", "file": "A.CR3", "rotation": 2, "label": "1A"},
                      {"session": "vecchio", "file": "B.CR3"}],
           "metadata": {"camera": "Nikon FM2", "date": "2026-09-01", "place": "Bologna"}}
    window.library.auto_resume = False
    roll_id = window.catalog.add_roll(json.loads(json.dumps(old)), folder, "vecchio")
    window.library.reload_rolls(roll_id)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    panel = window.develop.roll_panel
    assert panel.frame_title.title.text() == "Frame 1A" and panel.edits["place"].text() == "Bologna"
    choose(panel.aperture, 4.0)
    backup = window.catalog.backups / f"roll_{roll_id}_v1.json"
    assert json.loads(backup.read_text(encoding="utf-8"))["spec"] == {
        **old, "sizes": {"vecchio": {"A.CR3": 1, "B.CR3": 1}}}  # il peso dei file, dall'importazione
    data = window.catalog.roll_data(roll_id)
    assert data["schema_version"] == 2 and data["metadata"] == old["metadata"]
    assert data["frames"][0]["rotation"] == 2 and data["frames"][0]["metadata"] == {"f_number": 4.0}


# --------------------------------------------------------------------------- export
def test_export_uses_each_frames_data(window, tmp_path, fake_engine, monkeypatch, errors):
    """Esportazione di fotogrammi con dati misti: A con i suoi, B con quelli del rullino."""
    from camera_oscura.core.export.frame_export import ExportOptions, FORMAT_DNG
    from camera_oscura.ui import export_job
    roll_id = _fake_roll(window, tmp_path)
    window.catalog.set_roll_metadata(roll_id, ROLL_DATA)
    window.catalog.set_frame_metadata(roll_id, "A", {"date": "2026-10-13T08:00", "f_number": 2.8})
    seen = {}
    real = export_job.export_frame  # quello finto di fake_engine

    def spy(scan, settings, options, folder, stem, metadata=None, step=None):
        seen[stem] = metadata
        return real(scan, settings, options, folder, stem, metadata, step)

    monkeypatch.setattr(export_job, "export_frame", spy)
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: None)
    out = tmp_path / "out"
    out.mkdir()
    window.start_export(roll_id, window.catalog.roll_spec(roll_id), {}, ["A", "B"], ExportOptions(FORMAT_DNG), out)
    assert (seen["A"].date, seen["A"].f_number, seen["A"].exposure_time) == ("2026-10-13T08:00:00", 2.8, "1/125")
    assert (seen["B"].date, seen["B"].f_number) == ("2026-10-12", 8.0)
    # senza metadati nella finestra Esporta: nessuno
    seen.clear()
    window.start_export(roll_id, window.catalog.roll_spec(roll_id), {}, ["A"],
                        ExportOptions(FORMAT_DNG, write_metadata=False), tmp_path)
    assert seen == {"A": None}


@needs_roll
@pytest.mark.slow
@pytest.mark.modal_limit(120)  # avanzamento aperto per tutta l'esportazione vera
def test_real_export_with_mixed_frame_data(app, window, tmp_path, monkeypatch, errors):
    """Con le scansioni vere (copie di scan_03 e scan_04, campo piatto scan_06): i JPEG
    esportati hanno nell'EXIF il tempo e il diaframma di ogni fotogramma (B: nessun tempo)."""
    from camera_oscura.core.export.frame_export import FORMAT_JPEG, ExportOptions
    roll_id = _import(app, window, _copy_scans(tmp_path / "scansioni"))
    window.catalog.set_roll_metadata(roll_id, {"exposure_time": "1/60", "f_number": 8})
    window.catalog.set_frame_metadata(roll_id, "scan_03", {"exposure_time": "B", "f_number": 2.8})
    monkeypatch.setattr(window, "show_export_summary", lambda text, problems: None)
    out = tmp_path / "out"
    out.mkdir()
    window.start_export(roll_id, window.catalog.roll_spec(roll_id), window.catalog.thumbnails.measures(roll_id),
                        ["scan_03", "scan_04"], ExportOptions(FORMAT_JPEG, long_side=1080), out)
    exif_a = Image.open(out / "scan_03.jpg").getexif().get_ifd(0x8769)
    exif_b = Image.open(out / "scan_04.jpg").getexif().get_ifd(0x8769)
    assert 33434 not in exif_a and float(exif_a[33437]) == pytest.approx(2.8)
    assert float(exif_b[33434]) == pytest.approx(1 / 60) and float(exif_b[33437]) == 8.0
    assert b'exif:ExposureTime="1/60"' in Image.open(out / "scan_04.jpg").info["xmp"]
