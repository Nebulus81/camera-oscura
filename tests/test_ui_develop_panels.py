"""Interfaccia: pannelli dello Sviluppo (destra e sinistra) e modi di confronto, con
gli errori voluti. Clic e tasti VERI (QTest) e la fixture `errors` che
intercetta le eccezioni negli slot. Piattaforma offscreen.

I test con fotogrammi veri COPIANO le scansioni in una cartella temporanea."""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtCore import QPointF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QStyle, QStyleOptionSlider

from camera_oscura.core import adjustments
from camera_oscura.core.controls import CONVERSION_TOGGLES, GEOMETRY_SLIDERS, GEOMETRY_TOGGLES
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.render import Settings
from camera_oscura.core.settings_io import before_settings
from camera_oscura.ui.develop.panels import (
    EDIT_ADJUSTMENT, EDIT_GEOMETRY, EDIT_SETTINGS, SliderRow, apply_edit, format_value, parse_value,
)
from camera_oscura.ui.develop.preview import to_qimage
from camera_oscura.ui.develop.preview_job import COMPARE_BEFORE, COMPARE_NEGATIVE, COMPARE_NONE
from camera_oscura.ui.develop.roll_panel import parse_fields
from camera_oscura.ui.main_window import DEVELOP
from test_ui_develop import (  # noqa: F401  (fixture e aiuti comuni)
    ROLL, _copy_scans, _fake_roll, _import, _preview_done, _shown, _wait, app, errors, needs_roll, shared_measures,
    window,
)

GOLD = builtin_profiles()["kodak-gold-200"]


# --------------------------------------------------------------------------- senza Qt
def test_apply_edit_and_before_settings():
    s = Settings(GOLD, adjustments={"balance_red": 10, "exposure": 0.5})
    assert apply_edit(s, EDIT_ADJUSTMENT, "contrast", 20).adjustments["contrast"] == 20
    assert apply_edit(s, EDIT_GEOMETRY, "flip", True).geometry.flip
    assert not apply_edit(s, EDIT_SETTINGS, "use_flat_field", False).use_flat_field
    assert s.adjustments == {"balance_red": 10, "exposure": 0.5}  # l'originale non cambia
    with pytest.raises(ValueError):  # angolo oltre il limite del motore
        apply_edit(s, EDIT_GEOMETRY, "angle", 90.0)
    # "Prima": la foto come importata, TUTTI i cursori al default (anche
    # il bilanciamento canali); geometria e spunte restano
    moved = replace(s, geometry=replace(s.geometry, flip=True), use_flat_field=False)
    before = before_settings(moved)
    assert adjustments.check(before.adjustments) == adjustments.defaults()
    assert before.geometry.flip and not before.use_flat_field and before.profile is s.profile


def test_old_draft_never_covers_an_image_shown_from_memory(app):
    """Riportando le impostazioni a valori già visti
    l'anteprima intera arriva dalla memoria; una bozza più vecchia ancora in calcolo che arriva
    dopo non la copre (resterebbe una bozza a 512 px): la pagina segna come mostrata la
    richiesta servita dalla memoria (`mark_shown`) e la bozza vecchia si scarta."""
    from types import SimpleNamespace
    from camera_oscura.ui.develop.preview_job import PreviewJob, PreviewResult
    job = PreviewJob(None)
    shown = []
    job.finished.connect(shown.append)
    draft_number = job.next_number()  # la bozza parte...
    memory_number = job.next_number()  # ...poi l'anteprima intera viene dalla memoria
    job.mark_shown(memory_number)
    worker = SimpleNamespace(delivered=False, adopted=None)
    job._ready(worker, PreviewResult(draft_number, "A", None, None, draft=True))
    assert shown == []  # la bozza vecchia non copre l'immagine dalla memoria
    newer = job.next_number()
    job._ready(worker, PreviewResult(newer, "A", None, None, draft=True))
    assert [r.number for r in shown] == [newer]  # una bozza più nuova sì


def test_format_value():
    p = adjustments.parameter
    assert format_value(p("temperature"), 5400) == "5400 K"
    assert format_value(p("exposure"), 0.3) == "+0.30 EV"
    assert format_value(p("exposure"), 0) == "0.00 EV"
    assert format_value(p("highlights"), -35) == "−35"
    assert format_value(GEOMETRY_SLIDERS[1].parameter, 1.0) == "1.0%"


def test_parse_roll_fields():
    data, field, _ = parse_fields({"camera": " AE-1 ", "iso": "200", "coordinates": "44.8, 10.33", "date": ""})
    assert field == "" and data == {"camera": "AE-1", "iso": 200, "latitude": 44.8, "longitude": 10.33}
    for texts, wrong in (({"iso": "duecento"}, "iso"), ({"iso": "0"}, "iso"), ({"date": "2026-13-40"}, "date"),
                         ({"coordinates": "44.8"}, "coordinates"), ({"coordinates": "95, 10"}, "coordinates")):
        assert parse_fields(texts)[:2] == ({}, wrong)


def test_preview_strips_with_grain_identical_to_whole():
    """L'anteprima intera si sviluppa a strisce (interrompibile) e ogni
    striscia passa alla grana la sua posizione; senza, la grana cambierebbe a ogni striscia."""
    from types import SimpleNamespace

    from camera_oscura.ui.develop.preview_job import STOPPABLE_ROWS, _Worker
    pixels = np.random.default_rng(3).random((3 * STOPPABLE_ROWS + 17, 90, 3), dtype=np.float32)
    settings = Settings(builtin_profiles()["generic-c41"],
                        adjustments={"grain_amount": 60, "grain_size": 50, "grain_roughness": 70})
    worker = SimpleNamespace(interrupted=False)  # _develop_pixels usa solo questo del thread
    strips = _Worker._develop_pixels(worker, pixels, settings, 1.0, stoppable=True)
    whole = _Worker._develop_pixels(worker, pixels, settings, 1.0, stoppable=False)
    assert np.array_equal(strips, whole)


# --------------------------------------------------------------------------- senza scansioni vere
def test_panels_generated_from_the_registry(window):
    """Ogni cursore del registro e ogni comando di core/controls.py ha il suo comando, con
    etichetta visibile e ⓘ; senza fotogramma i pannelli sono spenti."""
    panel = window.develop.panel
    ids = {p.id for m in adjustments.modules() for p in m.parameters}
    assert set(panel.sliders) == ids
    assert set(panel.geometry_rows) == {t.id for t in GEOMETRY_TOGGLES}
    assert set(panel.conversion_rows) == {t.id for t in CONVERSION_TOGGLES}
    assert set(panel.geometry_sliders) == {s.parameter.id for s in GEOMETRY_SLIDERS}
    assert not panel.slider_sections["basic"].body.isEnabled()
    profiles = window.develop.roll_panel.profiles
    assert profiles.count() == len(builtin_profiles()) == 2  # nessun "+"
    # Sezione "Effects" dopo Basic, con SOLO i tre cursori della grana, e spenta
    assert list(panel.slider_sections) == ["channel_balance", "basic", "effects"]
    effects = panel.slider_sections["effects"]
    rows = effects.body.findChildren(SliderRow)
    assert [r.parameter.id for r in rows] == ["grain_amount", "grain_size", "grain_roughness"]
    assert [r.value for r in rows] == [0, 25, 50]
    assert effects.reset_button is not None and not effects.body.isEnabled()


@pytest.mark.parametrize("stored, code", [
    ({"schema_version": 1, "film_profile": "kodak-gold-200", "adjustments": {"clarity": 10}}, "unknown_parameter"),
    ({"schema_version": 1, "film_profile": "kodak-gold-200", "adjustments": {"exposure": 9}}, "invalid_value"),
    ({"schema_version": 1, "film_profile": "portra-400"}, "unknown_profile"),
])
def test_unreadable_saved_settings(app, window, tmp_path, monkeypatch, errors, stored, code):
    """ERRORE VOLUTO: impostazioni salvate con un cursore che non esiste più, fuori
    intervallo o con un profilo cancellato: avviso breve SENZA il codice interno (il codice
    resta in `edit_error`), pannelli spenti, i cursori e
    la rotazione non riscrivono nulla; "Start again from defaults" (con conferma) le sostituisce."""
    roll_id = _fake_roll(window, tmp_path)
    text = json.dumps(stored)
    window.catalog._db.execute("UPDATE frames SET settings=? WHERE name='A'", (text,))
    window.show_module(DEVELOP)
    develop = window.develop
    _shown(app, window)
    assert develop.current() == (roll_id, "A")
    assert develop.banner.isVisible() and develop.edit_error.code == code
    assert code not in develop.banner_text.text() and "(" not in develop.banner_text.text()
    assert develop.banner_text.text().startswith("The saved settings of this frame cannot be read.")
    assert not develop.panel.slider_sections["basic"].body.isEnabled()
    slider = develop.panel.sliders["exposure"].slider
    develop._edited(EDIT_ADJUSTMENT, "exposure", 1.0)  # anche se arrivasse: ignorata
    develop.rotate(1)
    develop.flush_save()
    assert window.catalog._db.execute("SELECT settings FROM frames WHERE name='A'").fetchone()[0] == text
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    QTest.mouseClick(develop.banner_button, Qt.LeftButton)
    assert asked and not develop.banner.isVisible() and slider.isEnabled()
    assert window.catalog.frame_settings(roll_id, "A").adjustments == adjustments.defaults()  # di partenza
    develop.move(1)  # B: impostazioni buone, nessun avviso
    assert develop.name == "B" and not develop.banner.isVisible()


def test_roll_with_deleted_profile_in_develop(app, window, tmp_path, errors):
    """ERRORE VOLUTO: il file del rullino ha un profilo che non c'è più: messaggio al centro,
    avviso nel pannello, nessun crash."""
    roll_id = _fake_roll(window, tmp_path)
    spec = window.catalog.roll_data(roll_id)
    spec["film_profile"] = "portra-400"
    window.catalog._db.execute("UPDATE rolls SET spec=? WHERE id=?", (json.dumps(spec), roll_id))
    window.open_in_develop(roll_id, "A")
    develop = window.develop
    assert "cannot be read" in develop.preview.message
    assert develop.banner.isVisibleTo(window) and develop.edit_error.code == "unknown_profile"
    assert "unknown_profile" not in develop.banner_text.text()  # Nessun codice a schermo
    assert "unknown_profile" not in develop.preview.message


def test_slider_keys_double_click_wheel_and_save(app, window, tmp_path, errors):
    """Cursori con tasti veri: frecce (passo del registro), Backspace e doppio clic = valore di
    partenza, rotellina ignorata; si salva nel catalogo poco dopo, e subito cambiando fotogramma."""
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    develop = window.develop
    row = develop.panel.sliders["exposure"]
    row.slider.setFocus()
    QTest.keyClick(row.slider, Qt.Key_Right)
    QTest.keyClick(row.slider, Qt.Key_Right)
    assert develop.edit.adjustments["exposure"] == pytest.approx(0.02) and row.value_label.text() == "+0.02 EV"
    assert _wait(app, lambda: window.catalog.frame_settings(roll_id, "A").adjustments.get("exposure") == pytest.approx(0.02), 3)
    QTest.keyClick(row.slider, Qt.Key_Backspace)
    assert develop.edit.adjustments["exposure"] == 0
    temperature = develop.panel.sliders["temperature"]
    # Dalle 5002 K di partenza le frecce muovono davvero la temperatura,
    # un passo dopo l'altro, in tutti e due i versi (mai bloccata a 5000 K)
    seen = [develop.edit.adjustments["temperature"]]
    for _ in range(5):
        QTest.keyClick(temperature.slider, Qt.Key_Right)
        seen.append(develop.edit.adjustments["temperature"])
    assert seen == sorted(seen) and len(set(seen)) == len(seen) and seen[-1] > 5002
    QTest.keyClick(temperature.slider, Qt.Key_Left)
    assert develop.edit.adjustments["temperature"] == seen[-2]
    assert temperature.value_label.text() == f"{seen[-2]:.0f} K"
    QTest.keyClick(temperature.slider, Qt.Key_PageUp)
    assert develop.edit.adjustments["temperature"] > seen[-2]
    QTest.mouseDClick(temperature.slider, Qt.LeftButton, pos=temperature.slider.rect().center())
    assert develop.edit.adjustments["temperature"] == 5002  # come scattato (registro)
    before = row.slider.value()
    wheel = QWheelEvent(QPointF(5, 5), QPointF(row.slider.mapToGlobal(QPoint(5, 5))), QPoint(0, 0), QPoint(0, 120),
                        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(row.slider, wheel)
    assert row.slider.value() == before  # la rotellina non cambia il valore
    QTest.keyClick(row.slider, Qt.Key_Right)
    develop.move(1)  # cambio di fotogramma prima del salvataggio a tempo: si salva subito
    assert window.catalog.frame_settings(roll_id, "A").adjustments["exposure"] == pytest.approx(0.01)
    assert develop.edit.adjustments.get("exposure", 0) == 0  # B ha le sue impostazioni


def test_click_on_the_bar_jumps_there(app, window, tmp_path, errors):
    """Un clic sulla barra (non sulla maniglia) porta il
    cursore SUBITO in quel punto, per tutti i cursori dei pannelli (Qt di suo avanzava di una
    pagina); la modifica arriva alle impostazioni. Doppio clic resta "valore di partenza"."""
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    develop, panel = window.develop, window.develop.panel
    scroll = panel.parentWidget().parentWidget().parentWidget()
    rows = {**panel.sliders, **panel.geometry_sliders}
    for key, row in rows.items():
        slider = row.slider
        scroll.ensureWidgetVisible(slider)
        app.processEvents()
        option = QStyleOptionSlider()
        slider.initStyleOption(option)
        groove = slider.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderGroove, slider)
        handle = slider.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider)
        for fraction in (0.85, 0.15):  # (0,10 su "Inset" è proprio il valore di partenza, 1%)
            x = round(groove.left() + handle.width() / 2 + fraction * (groove.width() - handle.width()))
            if handle.left() <= x <= handle.right():
                continue  # sulla maniglia: è un trascinamento, non un salto
            QTest.mouseClick(slider, Qt.LeftButton, pos=QPoint(x, groove.center().y()))
            reached = (slider.value() - slider.minimum()) / (slider.maximum() - slider.minimum())
            assert abs(reached - fraction) < 0.03, (key, fraction, reached)
            slider.initStyleOption(option)  # la maniglia ora è dove si è cliccato
            handle = slider.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider)
        assert row.value != row.parameter.default, key
        QTest.mouseDClick(slider, Qt.LeftButton, pos=_handle(slider))
        assert row.value == row.parameter.default, key  # doppio clic: valore di partenza
    develop.flush_save()
    saved = window.catalog.frame_settings(roll_id, "A")
    assert saved.adjustments.get("exposure", 0) == 0 and saved.geometry.angle == 0


def test_reset_panel_and_toggles(app, window, tmp_path, errors):
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    develop, panel = window.develop, window.develop.panel
    for key in ("contrast", "shadows"):
        QTest.keyClick(panel.sliders[key].slider, Qt.Key_PageUp)
    QTest.mouseClick(panel.slider_sections["basic"].reset_button, Qt.LeftButton)
    assert all(develop.edit.adjustments.get(k, 0) == 0 for k in ("contrast", "shadows"))
    box = panel.geometry_rows["perspective"].box
    QTest.mouseClick(box, Qt.LeftButton, pos=QPoint(6, box.height() // 2))
    assert develop.edit.geometry.perspective is False
    QTest.mouseClick(panel.flip, Qt.LeftButton)
    assert develop.edit.geometry.flip is True
    develop.flush_save()
    saved = window.catalog.frame_settings(roll_id, "A")
    assert saved.geometry.flip and not saved.geometry.perspective
    # Sezione chiusa con un clic (anche da tastiera) e ricordata
    header = panel.slider_sections["basic"].header
    QTest.mouseClick(header, Qt.LeftButton)
    assert not panel.slider_sections["basic"].body.isVisible()
    assert window.settings.value("develop/sections/basic") in (False, "false")


def _summary(panel, section_id) -> str:
    return panel.slider_sections[section_id].summary.text()


def test_section_summaries_follow_the_sliders_live(app, window, tmp_path, errors):
    """I valori accanto al titolo di Effects e Channel
    balance restavano quelli del fotogramma aperto. Ora cambiano a ogni movimento, con tasti,
    trascinamento vero (prima del rilascio), valore scritto e Reset."""
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    panel = window.develop.panel
    scroll = panel.parentWidget().parentWidget().parentWidget()
    assert _summary(panel, "effects") == "0 / 25 / 50" and _summary(panel, "channel_balance") == "0 / 0 / 0"
    amount = panel.sliders["grain_amount"]
    QTest.keyClick(amount.slider, Qt.Key_PageUp)
    assert _summary(panel, "effects") == f"{amount.value:.0f} / 25 / 50" != "0 / 25 / 50"  # niente "+"
    size = panel.sliders["grain_size"].slider
    scroll.ensureWidgetVisible(size)
    app.processEvents()
    start = _handle(size)
    QTest.mousePress(size, Qt.LeftButton, pos=start)
    QTest.mouseMove(size, QPoint(start.x() + 40, start.y()))
    assert size.isSliderDown() and _summary(panel, "effects").split(" / ")[1] != "25"  # durante il trascinamento
    QTest.mouseRelease(size, Qt.LeftButton, pos=QPoint(start.x() + 40, start.y()))
    red = panel.sliders["balance_red"]
    QTest.keyClick(red.slider, Qt.Key_Right)
    assert _summary(panel, "channel_balance") == "+1 / 0 / 0"
    QTest.mouseClick(panel.slider_sections["effects"].reset_button, Qt.LeftButton)
    assert _summary(panel, "effects") == "0 / 25 / 50"
    assert all(window.develop.edit.adjustments[k] == v for k, v in
               {"grain_amount": 0, "grain_size": 25, "grain_roughness": 50}.items())
    assert _summary(panel, "basic") == ""  # Base: nessun riepilogo (troppi cursori)


def _type_value(app, row, text, key=Qt.Key_Return) -> None:
    """Clic vero sul numero a destra del cursore, testo scritto, Invio (o Esc)."""
    field = row.value_label
    field.window().activateWindow()
    QTest.mouseClick(field, Qt.LeftButton, pos=field.rect().center())
    app.processEvents()  # il testo si seleziona dopo il clic: si scrive sopra
    QTest.keyClicks(field, text)
    QTest.keyClick(field, key)
    app.processEvents()


@pytest.mark.parametrize("parameter_id, text, expected", [
    ("exposure", "+0.30 EV", 0.3), ("exposure", "−0,5", -0.5), ("exposure", " 2 ", 2.0),
    ("exposure", "12", 5.0), ("exposure", "-12", -5.0),  # fuori scala: al limite
    ("temperature", "5400 K", 5400.0), ("temperature", "100", 2000.0),
    ("grain_amount", "150", 100.0), ("grain_size", "−10", 0.0),
    ("exposure", "", None), ("exposure", "molto", None), ("exposure", "1,2,3", None),
    ("exposure", "3 K", None), ("exposure", "1e3", None), ("exposure", "--1", None),
])
def test_parse_typed_value(parameter_id, text, expected):
    """ERRORI VOLUTI compresi: vuoto, lettere, unità sbagliata, notazione scientifica."""
    assert parse_value(adjustments.parameter(parameter_id), text) == expected


def test_parse_typed_angle_and_inset():
    angle, inset = (s.parameter for s in GEOMETRY_SLIDERS)
    assert parse_value(angle, "−1,5°") == -1.5 and parse_value(inset, "2.5%") == 2.5


def test_typed_values(app, window, tmp_path, errors):
    """Il numero a destra di ogni cursore si scrive a mano.
    ERRORI VOLUTI: fuori scala (portato al limite), testo che non è un numero (torna com'era),
    Esc (annulla); P e le frecce scritte nel campo non sono scorciatoie della finestra."""
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    develop, panel = window.develop, window.develop.panel
    exposure = panel.sliders["exposure"]
    _type_value(app, exposure, "0,5")  # virgola all'italiana
    assert develop.edit.adjustments["exposure"] == 0.5 and exposure.value_label.text() == "+0.50 EV"
    assert exposure.slider.value() == exposure._position(0.5)  # il cursore si è spostato
    # Dopo Invio niente selezione né focus (barretta), come Lightroom;
    # un nuovo clic sul numero lo seleziona di nuovo
    field = exposure.value_label
    assert not field.hasFocus() and not field.hasSelectedText()
    QTest.mouseClick(field, Qt.LeftButton, pos=field.rect().center())
    app.processEvents()
    assert field.hasFocus() and field.selectedText() == field.text()
    # Clic altrove (sul cursore di un'altra riga): il valore si applica, selezione e focus vanno via
    QTest.keyClicks(field, "1")
    other = panel.sliders["contrast"].slider
    QTest.mouseClick(other, Qt.LeftButton, pos=other.rect().center())
    app.processEvents()
    assert develop.edit.adjustments["exposure"] == 1 and exposure.value_label.text() == "+1.00 EV"
    assert not field.hasFocus() and not field.hasSelectedText()
    # (QTest.keyClicks fa cadere il processo con "−" e "°": niente tasto per quei caratteri;
    # il meno tipografico e i gradi sono provati su parse_value in test_parse_typed_value)
    _type_value(app, exposure, "-1.234 EV")  # unità, al passo del cursore
    assert develop.edit.adjustments["exposure"] == pytest.approx(-1.23)
    _type_value(app, exposure, "9")  # fuori scala: al limite, come Lightroom
    assert develop.edit.adjustments["exposure"] == 5 and exposure.value_label.text() == "+5.00 EV"
    _type_value(app, exposure, "molto")  # non è un numero: torna com'era, nessuna modifica
    assert develop.edit.adjustments["exposure"] == 5 and exposure.value_label.text() == "+5.00 EV"
    _type_value(app, exposure, "2", key=Qt.Key_Escape)  # Esc: annullato
    assert develop.edit.adjustments["exposure"] == 5 and exposure.value_label.text() == "+5.00 EV"
    assert not exposure.value_label.hasFocus()
    temperature = panel.sliders["temperature"]
    _type_value(app, temperature, "5400 K")
    assert develop.edit.adjustments["temperature"] == 5400 and temperature.value_label.text() == "5400 K"
    amount = panel.sliders["grain_amount"]
    for text, expected in (("150", 100), ("-3", 0), ("33", 33)):
        _type_value(app, amount, text)
        assert develop.edit.adjustments["grain_amount"] == expected and amount.value_label.text() == str(expected)
    assert _summary(panel, "effects") == "33 / 25 / 50"
    angle = panel.geometry_sliders["angle"]
    _type_value(app, angle, "-1,5")
    assert develop.edit.geometry.angle == pytest.approx(-1.5) and angle.value_label.text() == "−1.5°"
    # Lettere e frecce nel campo restano nel campo
    field = amount.value_label
    QTest.mouseClick(field, Qt.LeftButton, pos=field.rect().center())
    app.processEvents()
    QTest.keyClicks(field, "px")
    QTest.keyClick(field, Qt.Key_Left)
    assert field.text() == "px" and [f.pick for f in window.catalog.frames(roll_id)] == ["", ""]
    assert develop.current() == (roll_id, "A")
    QTest.keyClick(field, Qt.Key_Escape)
    assert field.text() == "33"
    develop.flush_save()
    saved = window.catalog.frame_settings(roll_id, "A")
    assert saved.adjustments["grain_amount"] == 33 and saved.adjustments["temperature"] == 5400


def test_reset_at_the_bottom_and_grain_title(app, window, tmp_path, errors):
    """"Reset" in fondo a destra di ogni sezione con cursori,
    visibile solo a sezione aperta, fuori dalla riga del titolo; in Geometry riporta solo Angle
    e Margin (spunte, rotazione e Rifletti restano). Sottotitolo "GRAIN" in Effects."""
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    develop, panel = window.develop, window.develop.panel
    sections = {**panel.slider_sections, "geometry": panel.geometry}
    assert panel.conversion.reset_button is None  # nessun cursore: nessun Reset
    for section_id, section in sections.items():
        button = section.reset_button
        assert button is not None and section.body.isAncestorOf(button), section_id
        bottom = max(r.mapTo(section.body, QPoint(0, r.height())).y() for r in section.body.findChildren(SliderRow))
        assert button.mapTo(section.body, QPoint(0, 0)).y() >= bottom, section_id  # sotto tutti i cursori
        right = button.mapTo(section.body, QPoint(button.width(), 0)).x()
        assert right > section.body.width() * 0.8, section_id  # a destra
    title = [w for w in panel.slider_sections["effects"].body.findChildren(QLabel) if w.text() == "GRAIN"]
    assert len(title) == 1 and title[0].objectName() == "sectionTitle"
    assert not [w for w in panel.slider_sections["basic"].body.findChildren(QLabel) if w.objectName() == "sectionTitle"]
    # Geometry: Reset solo dei cursori
    QTest.keyClick(panel.geometry_sliders["angle"].slider, Qt.Key_Right)
    QTest.keyClick(panel.geometry_sliders["inset"].slider, Qt.Key_PageUp)
    QTest.mouseClick(panel.flip, Qt.LeftButton)
    box = panel.geometry_rows["perspective"].box
    QTest.mouseClick(box, Qt.LeftButton, pos=QPoint(6, box.height() // 2))
    QTest.mouseClick(panel.geometry.reset_button, Qt.LeftButton)
    geometry = develop.edit.geometry
    assert geometry.angle == 0 and geometry.inset == pytest.approx(type(geometry)().inset)  # margine di partenza
    assert geometry.flip is True and geometry.perspective is False
    # Sezione chiusa: il Reset non si vede
    QTest.mouseClick(panel.geometry.header, Qt.LeftButton)
    assert not panel.geometry.reset_button.isVisible()
    QTest.mouseClick(panel.geometry.header, Qt.LeftButton)
    assert panel.geometry.reset_button.isVisible()


def test_roll_data_inline_error_and_typing_is_not_a_shortcut(app, window, tmp_path, errors):
    """ERRORE VOLUTO: ISO non valido → errore sotto il campo, niente salvato. Scrivere "p" o
    "x" in un campo NON sceglie né scarta il fotogramma."""
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    panel = window.develop.roll_panel
    iso = panel.edits["iso"]
    iso.setFocus()
    QTest.keyClicks(iso, "duecento")
    QTest.keyClick(iso, Qt.Key_Return)
    assert panel.errors["iso"].isVisible() and "65535" in panel.errors["iso"].text()
    assert "iso" not in window.catalog.roll_data(roll_id).get("metadata", {})
    iso.clear()
    QTest.keyClicks(iso, "400")
    QTest.keyClick(iso, Qt.Key_Return)
    assert not panel.errors["iso"].isVisible() and window.catalog.roll_data(roll_id)["metadata"]["iso"] == 400
    # data del rullino (tre menu al posto del testo, stessi errori)
    from test_ui_hover_and_compare import choose
    QTest.mouseClick(panel.scope.button(1), Qt.LeftButton)  # "Whole roll"
    for box, value in ((panel.day, 31), (panel.month, 2), (panel.year, 2026)):
        choose(box, value)
    assert panel.errors["date"].isVisible() and "date" not in window.catalog.roll_data(roll_id)["metadata"]
    for box, value in ((panel.day, 12), (panel.month, 10), (panel.hour, 14), (panel.minute, 30)):
        choose(box, value)
    assert not panel.errors["date"].isVisible()
    assert window.catalog.roll_data(roll_id)["metadata"]["date"] == "2026-10-12T14:30"
    camera = panel.edits["camera"]
    camera.setFocus()
    QTest.keyClicks(camera, "px")
    assert camera.text() == "px" and [f.pick for f in window.catalog.frames(roll_id)] == ["", ""]


def test_film_profile_for_the_whole_roll(app, window, tmp_path, monkeypatch, errors):
    """Clic su un profilo → conferma → file del rullino e impostazioni di tutti i
    fotogrammi; con Annulla nulla cambia. Tutte le miniature restano da rifare."""
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    _shown(app, window)
    profiles = window.develop.roll_panel.profiles
    generic = next(profiles.item(r) for r in range(profiles.count()) if profiles.item(r).data(Qt.UserRole) == "generic-c41")
    answer = [QMessageBox.Cancel]
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or answer[0])

    def highlighted() -> list[str]:  # quello che si VEDE evidenziato: riga corrente e selezione
        QTest.qWait(30)  # la conferma parte dopo il clic (evento in coda)
        return [profiles.currentItem().data(Qt.UserRole)] + [i.data(Qt.UserRole) for i in profiles.selectedItems()]

    # Clic vero + Annulla → resta evidenziato il profilo in uso
    QTest.mouseClick(profiles.viewport(), Qt.LeftButton, pos=profiles.visualItemRect(generic).center())
    assert highlighted() == ["kodak-gold-200", "kodak-gold-200"] and len(asked) == 1
    assert window.catalog.roll_data(roll_id)["film_profile"] == "kodak-gold-200"
    answer[0] = QMessageBox.Yes
    QTest.mouseClick(profiles.viewport(), Qt.LeftButton, pos=profiles.visualItemRect(generic).center())
    assert highlighted() == ["generic-c41", "generic-c41"]
    assert window.catalog.roll_data(roll_id)["film_profile"] == "generic-c41"
    assert window.develop.edit.profile.id == "generic-c41"
    assert window.develop.stale_thumbnails == {"A", "B"}
    # Con le frecce la riga evidenziata è sempre il profilo in uso (conferma;
    # con Annulla torna indietro)
    profiles.setFocus()
    answer[0] = QMessageBox.Cancel
    gold_row = next(r for r in range(profiles.count()) if profiles.item(r).data(Qt.UserRole) == "kodak-gold-200")
    key = Qt.Key_Down if gold_row > profiles.currentRow() else Qt.Key_Up
    QTest.keyClick(profiles, key)
    assert highlighted() == ["generic-c41", "generic-c41"] and len(asked) == 3
    assert window.catalog.roll_data(roll_id)["film_profile"] == "generic-c41"
    answer[0] = QMessageBox.Yes
    QTest.keyClick(profiles, key)
    assert highlighted() == ["kodak-gold-200", "kodak-gold-200"]
    assert window.catalog.roll_data(roll_id)["film_profile"] == "kodak-gold-200"


def test_compare_key_without_frame_keeps_the_message(app, window, errors):
    """`\\` (due volte) senza fotogrammi non cancella il messaggio al centro."""
    window.show_module(DEVELOP)
    _shown(app, window)
    develop = window.develop
    for _ in range(2):
        window.actions["before_after"].trigger()
    assert develop.compare == COMPARE_NONE
    assert "No frame to develop" in develop.preview.message


def test_measuring_roll_disables_panels(app, window, tmp_path, errors):
    """ERRORE VOLUTO: rullino in misura: pannelli e dati del rullino spenti, una modifica
    arrivata comunque non si salva; finita la misura si riaccendono."""
    roll_id = _fake_roll(window, tmp_path)
    window.open_in_develop(roll_id, "A")
    develop = window.develop
    develop.set_measuring(roll_id, "Re-measuring · 0 / 2")
    assert not develop.panel.slider_sections["basic"].body.isEnabled()
    assert not develop.roll_panel.edits["camera"].isEnabled()
    develop._edited(EDIT_ADJUSTMENT, "exposure", 1.0)
    develop.flush_save()
    assert window.catalog.frame_settings(roll_id, "A").adjustments.get("exposure", 0) == 0
    develop.roll_measured(roll_id)
    assert develop.panel.slider_sections["basic"].body.isEnabled()


def test_reopen_where_closed(app, tmp_path, errors):
    """L'app si riapre sulla stessa pagina, rullino e
    fotogramma; con il rullino tolto nel frattempo ripiega sul più recente, senza errori."""
    from PySide6.QtCore import QSettings
    from camera_oscura.catalog.thumbnails import FrameInfo, RollInfo
    from camera_oscura.core.roll_batch import ImportSession, import_roll_data
    from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow

    def window_for(prefs_dir):
        w = MainWindow(QSettings(str(prefs_dir / "prefs.ini"), QSettings.IniFormat))
        w.library.auto_resume = False
        return w

    window = window_for(tmp_path)
    ids = []
    for folder_name in ("primo", "secondo"):
        folder = tmp_path / folder_name
        folder.mkdir()
        for name in ("A.CR3", "B.CR3"):
            (folder / name).write_bytes(b"x")
        roll_id = window.catalog.add_roll(import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200"),
                                          folder, folder_name)
        store = window.catalog.thumbnails  # import già finito: nessuna ripresa all'avvio
        store.write_roll(roll_id, RollInfo(2, 0, ()))
        for name in ("A", "B"):
            store.write_frame(roll_id, name, FrameInfo(True, False, ()))
        ids.append(roll_id)
    first, second = ids
    window.library.reload_rolls(first)
    window.open_in_develop(first, "B")  # Sviluppo, primo rullino, fotogramma B
    window.close()
    window.deleteLater()

    window = window_for(tmp_path)
    assert window.pages.currentIndex() == DEVELOP and window.develop.current() == (first, "B")
    window.show_module(LIBRARY)
    window.library.select_frame(second, "A")  # Libreria, secondo rullino, fotogramma A
    window.close()
    window.deleteLater()

    window = window_for(tmp_path)
    assert window.pages.currentIndex() == LIBRARY
    assert (window.library.roll_id, window.library.current_name()) == (second, "A")
    window.open_in_develop(second, "B")
    window.catalog.remove_roll(second)  # tolto prima di riaprire: si ripiega sul più recente
    window.close()
    window.deleteLater()

    window = window_for(tmp_path)
    assert window.library.roll_id == first and window.pages.currentIndex() == DEVELOP
    assert window.develop.current()[0] == first
    window.close()
    window.deleteLater()


# --------------------------------------------------------------------------- con scansioni vere
def _thumb_pixels(window, roll_id, name):
    from PIL import Image
    with Image.open(window.catalog.thumbnails.image_path(roll_id, name)) as image:
        return np.asarray(image.convert("RGB"), dtype=np.float32)


def _bits(image) -> np.ndarray:
    """I pixel di una QImage RGB888 (righe senza il riempimento finale), per confronti esatti."""
    raw = np.frombuffer(image.constBits(), np.uint8, image.sizeInBytes()).reshape(image.height(), image.bytesPerLine())
    return raw[:, :3 * image.width()].copy()


def _handle(slider) -> QPoint:
    """Il centro della maniglia del cursore (premere fuori dalla maniglia fa saltare il cursore)."""
    option = QStyleOptionSlider()
    slider.initStyleOption(option)
    return slider.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider).center()


def _settled(app, develop, seconds: float = 30) -> bool:
    return _wait(app, lambda: not develop.final_timer.isActive() and not develop.job.running
                 and not develop.preview.busy, seconds)


def _expected_before(window, develop) -> np.ndarray:
    """Il "prima" calcolato a parte: la conversione in cache del fotogramma (mai ricalcolata:
    `make` fallisce) sviluppata con TUTTI i cursori al valore di partenza."""
    return _expected_preview(window, develop, before_settings(develop.edit))


def _expected_preview(window, develop, settings) -> np.ndarray:
    """L'anteprima calcolata a parte: la conversione in cache del fotogramma (mai ricalcolata)
    sviluppata con `settings`."""
    from camera_oscura.catalog.previews import display_srgb
    from camera_oscura.core.render import DEST_PREVIEW, develop as develop_pixels
    from camera_oscura.core.settings_io import without_conversion_sliders

    def must_be_cached():
        raise AssertionError("la conversione dovrebbe essere già in cache")
    _, _, measures_key = develop._roll_inputs()
    preview = window.catalog.previews.preview(
        develop.frames[develop.name].path, without_conversion_sliders(settings), must_be_cached,
        inputs={"measures": measures_key, "half_size": True})
    image = display_srgb(develop_pixels(preview.pixels, settings, DEST_PREVIEW, preview.baseline_exposure).pixels)
    return image.reshape(image.shape[0], -1)  # come _bits: righe di R, G, B


@needs_roll
@pytest.mark.parametrize("compare", [COMPARE_NONE, COMPARE_BEFORE])
@pytest.mark.slow
def test_preview_changes_while_dragging_every_slider(app, window, tmp_path, errors, compare):
    """Trascinamento rapido (QTest) di OGNI cursore, con Prima/Dopo
    spento e acceso: l'anteprima cambia PRIMA del rilascio; con Prima/Dopo acceso il "prima" non
    cambia mai durante il trascinamento (i cursori della geometria lo spostano insieme al "dopo",
    perché le due metà si sovrappongono). Stampa i tempi tra il movimento e l'immagine nuova."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans", frames=("scan_03.CR3",)))
    window.open_in_develop(roll_id, "scan_03")
    _shown(app, window)
    develop, panel = window.develop, window.develop.panel
    develop.set_compare(compare)
    assert _settled(app, develop)
    rows = {**panel.sliders, **panel.geometry_sliders}
    assert len(rows) == len(list(adjustments.REGISTRY.defaults())) + len(GEOMETRY_SLIDERS)
    scroll = panel.parentWidget().parentWidget().parentWidget()
    times = {}
    for key, row in rows.items():
        slider = row.slider
        scroll.ensureWidgetVisible(slider)
        app.processEvents()
        before = _bits(develop.preview.left) if compare == COMPARE_BEFORE else None
        start = _handle(slider)
        QTest.mousePress(slider, Qt.LeftButton, pos=start)
        latencies = []
        for step in range(1, 4):
            shown = develop.preview.positive
            moved = time.perf_counter()
            QTest.mouseMove(slider, QPoint(start.x() + 10 * step, start.y()))
            assert _wait(app, lambda: develop.preview.positive is not shown, 5), f"{key}: nessuna bozza"
            latencies.append(time.perf_counter() - moved)
            if before is not None and key not in ("angle", "inset"):
                assert np.array_equal(_bits(develop.preview.left), before), f"{key}: il prima è cambiato"
        assert slider.isSliderDown()  # ancora premuto: l'anteprima è cambiata durante il trascinamento
        QTest.mouseRelease(slider, Qt.LeftButton, pos=QPoint(start.x() + 30, start.y()))
        times[key] = latencies
        assert _settled(app, develop), key
        if before is not None and key not in ("angle", "inset"):
            assert np.array_equal(_bits(develop.preview.left), before), f"{key}: il prima è cambiato"
        QTest.keyClick(slider, Qt.Key_Backspace)  # di nuovo al valore di partenza
        assert _settled(app, develop), key
    print(f"\nbozze ({compare}, s):", {k: round(max(v), 3) for k, v in times.items()})
    for key, latencies in times.items():
        if key not in ("angle", "inset"):  # cursori senza nuova conversione: veloci
            assert min(latencies) < 0.5, (key, latencies)


DRAG_SECONDS = 15
# Scansioni circa 1:1: anteprima di 2434 px, sviluppo intero ~1,7 s come su un
# catalogo vero (su scan_03, 0,65 s, un blocco non si vedrebbe: resta sotto 0,6 s).
ROLL_1TO1 = ROLL.parent / "session_e"


def _import_1to1(app, window, folder):
    from camera_oscura.core.roll_batch import ImportSession, import_roll_data
    folder.mkdir(parents=True)
    for name in ("scan_25.CR3", "scan_26.CR3"):
        shutil.copy2(ROLL_1TO1 / name, folder / name)
    data = import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200")
    with shared_measures():
        roll_id = window.add_imported_roll(data, folder, "1a1", confirm=False)
        assert _wait(app, lambda: window.library.job is None, 300)
    return roll_id


@needs_roll
@pytest.mark.skipif(not (ROLL_1TO1 / "scan_25.CR3").exists(), reason="scansioni 1:1 non presenti")
@pytest.mark.parametrize("compare", [COMPARE_NONE, COMPARE_BEFORE])
@pytest.mark.slow
def test_long_continuous_drag_keeps_updating(app, window, tmp_path, errors, compare):
    """Trascinamento continuo per molti secondi (avanti e
    indietro, senza mai rilasciare) su tre cursori, con la mano che ogni 3 s si ferma 0,6 s
    tenendo premuto (lì partivano l'anteprima intera e la preparazione del fotogramma vicino,
    che non si potevano interrompere e bloccavano le bozze alla ripresa). L'anteprima deve
    aggiornarsi per TUTTA la durata e riprendere subito dopo ogni pausa."""
    roll_id = _import_1to1(app, window, tmp_path / "scans")
    window.open_in_develop(roll_id, "scan_25")
    _shown(app, window)
    develop, panel = window.develop, window.develop.panel
    develop.set_compare(compare)
    assert _settled(app, develop)
    scroll = panel.parentWidget().parentWidget().parentWidget()
    report = {}
    for key in ("exposure", "temperature", "balance_red"):
        slider = panel.sliders[key].slider
        scroll.ensureWidgetVisible(slider)
        app.processEvents()
        start = _handle(slider)
        QTest.mousePress(slider, Qt.LeftButton, pos=start)
        changes, last_image, offset, step = [], develop.preview.positive, 0, 2
        resumes, next_pause, pauses = [], 3.0, [0.6, 1.0, 0.6, 1.0]
        begin = time.perf_counter()
        while time.perf_counter() - begin < DRAG_SECONDS:
            now = time.perf_counter() - begin
            if now >= next_pause and pauses:  # la mano si ferma, sempre premuta
                # 0,6 s: alla ripresa l'anteprima intera è a metà; 1,0 s: è finita e (col codice
                # vecchio) partiva la preparazione del fotogramma vicino
                end = time.perf_counter() + pauses.pop(0)
                while time.perf_counter() < end:
                    app.processEvents()
                    time.sleep(0.01)
                next_pause += 3.0
                last_image = develop.preview.positive  # l'anteprima intera arrivata nella pausa non conta
                resumes.append(time.perf_counter() - begin)
            offset += step
            if abs(offset) >= 60:  # avanti e indietro: il valore cambia sempre
                step = -step
            QTest.mouseMove(slider, QPoint(start.x() + offset, start.y()))
            app.processEvents()
            time.sleep(0.015)  # circa 60 movimenti al secondo, come una mano
            if develop.preview.positive is not last_image:
                last_image = develop.preview.positive
                changes.append(time.perf_counter() - begin)
        assert slider.isSliderDown()
        QTest.mouseRelease(slider, Qt.LeftButton, pos=QPoint(start.x() + offset, start.y()))
        assert _settled(app, develop)
        # Dopo ogni ripresa: la prima immagine nuova, e mai fermo per un secondo durante il movimento
        after_resume = [min((c for c in changes if c > r), default=DRAG_SECONDS + 9) - r for r in resumes]
        moving = [c for c in changes]
        gaps = [b - a for a, b in zip(moving, moving[1:]) if not any(a < r < b for r in resumes)]
        report[key] = (len(changes), round(max(gaps), 2), [round(t, 2) for t in after_resume])
        assert changes and changes[-1] > DRAG_SECONDS - 1.0, (key, changes[-5:])  # fino alla fine
        assert max(gaps) < 1.0, (key, max(gaps))
        # Riparte subito dopo la pausa: di solito 0,15-0,25 s; il margine fino a 0,6 s regge il
        # carico della suite completa (anteprima intera e vicini non interrompibili lo
        # supererebbero: su un catalogo vero l'anteprima intera dura 1,3-1,7 s)
        assert max(after_resume) < 0.6, (key, after_resume)
        QTest.keyClick(slider, Qt.Key_Backspace)
        assert _settled(app, develop)
    print(f"\ntrascinamento continuo {DRAG_SECONDS} s ({compare}): immagini nuove, pausa massima in "
          f"movimento, ripresa dopo ogni sosta (s):", report)


@needs_roll
def test_before_is_the_photo_as_imported(app, window, tmp_path, errors):
    """Il "prima" è ESATTAMENTE la foto come importata (tutti
    i cursori, bilanciamento canali compreso, al valore di partenza), pixel per pixel, qualunque
    cursore si muova; geometria come nel "dopo" (Rifletti lo specchia anche lui); con tutti i
    cursori di nuovo a zero "prima" e "dopo" sono identici; il "prima" si calcola una volta."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans", frames=("scan_03.CR3",)))
    window.open_in_develop(roll_id, "scan_03")
    _shown(app, window)
    develop, panel = window.develop, window.develop.panel
    QTest.mouseClick(develop.compare_buttons[COMPARE_BEFORE], Qt.LeftButton)
    assert _settled(app, develop) and develop.preview.compare == COMPARE_BEFORE
    reference = _expected_before(window, develop)
    assert np.array_equal(_bits(develop.preview.left), reference)
    assert np.array_equal(_bits(develop.preview.positive), reference)  # nulla mosso: identici
    for key in ("temperature", "tint", "exposure", "contrast", "highlights", "shadows", "whites", "blacks",
                "vibrance", "saturation", "balance_red", "balance_green", "balance_blue"):
        QTest.keyClick(panel.sliders[key].slider, Qt.Key_PageUp)
    assert _settled(app, develop)
    assert np.array_equal(_bits(develop.preview.left), reference)  # il prima non è cambiato
    assert not np.array_equal(_bits(develop.preview.positive), reference)
    entry = next(iter(develop.job._conversions.values()))
    computed = entry["before"]
    QTest.keyClick(panel.sliders["balance_red"].slider, Qt.Key_PageUp)
    assert _settled(app, develop) and entry["before"] is computed  # mai ricalcolato
    QTest.mouseClick(panel.flip, Qt.LeftButton)  # geometria: il prima la segue
    assert _settled(app, develop)
    flipped = _expected_before(window, develop)
    assert np.array_equal(_bits(develop.preview.left), flipped)
    h = reference.shape[0]
    assert np.array_equal(flipped.reshape(h, -1, 3), reference.reshape(h, -1, 3)[:, ::-1])  # lo specchio esatto
    QTest.mouseClick(panel.flip, Qt.LeftButton)
    QTest.mouseClick(panel.slider_sections["basic"].reset_button, Qt.LeftButton)
    for key in ("balance_red", "balance_green", "balance_blue"):
        QTest.keyClick(panel.sliders[key].slider, Qt.Key_Backspace)
    assert _settled(app, develop)
    assert np.array_equal(_bits(develop.preview.left), reference)
    assert np.array_equal(_bits(develop.preview.positive), _bits(develop.preview.left))  # di nuovo identici


@needs_roll
def test_frame_and_compare_changes_mid_drag(app, window, tmp_path, errors):
    """Cambio di fotogramma a metà trascinamento e cambio di confronto a metà calcolo: si vede
    il fotogramma nuovo con le SUE impostazioni (mai una bozza del vecchio dopo il cambio), il
    vecchio ha salvato il valore trascinato, il confronto mostrato è l'ultimo chiesto."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans"))
    window.open_in_develop(roll_id, "scan_03")
    _shown(app, window)
    develop, panel = window.develop, window.develop.panel
    assert _settled(app, develop)
    results = []
    develop.job.finished.connect(lambda result: results.append(result))
    slider = panel.sliders["exposure"].slider
    start = _handle(slider)
    QTest.mousePress(slider, Qt.LeftButton, pos=start)
    for step in range(1, 4):
        QTest.mouseMove(slider, QPoint(start.x() + 10 * step, start.y()))
        app.processEvents()
    dragged = develop.edit.adjustments["exposure"]
    window.actions["next"].trigger()  # a metà trascinamento
    QTest.mouseMove(slider, QPoint(start.x() + 50, start.y()))  # il cursore ora è del fotogramma nuovo
    QTest.mouseRelease(slider, Qt.LeftButton, pos=QPoint(start.x() + 50, start.y()))
    assert develop.name == "scan_04"
    assert window.catalog.frame_settings(roll_id, "scan_03").adjustments["exposure"] == dragged
    QTest.mouseClick(develop.compare_buttons[COMPARE_NEGATIVE], Qt.LeftButton)  # a metà calcolo
    QTest.mouseClick(develop.compare_buttons[COMPARE_BEFORE], Qt.LeftButton)
    assert _settled(app, develop, 60)
    shown = [r for r in results if r.name == "scan_04" and not r.error]
    assert shown and develop.preview.compare == COMPARE_BEFORE and develop.preview.left is not None
    assert np.array_equal(_bits(develop.preview.positive), _bits(to_qimage(shown[-1].positive)))
    assert np.array_equal(_bits(develop.preview.left), _expected_before(window, develop))


@needs_roll
def test_engine_switched_mid_drag(app, window, tmp_path, errors):
    """Trascinamento con il motore cambiato a ogni movimento (Python e Rust alternati,
    mentre il thread dell'anteprima calcola) e cambio di fotogramma a metà: nessun errore, e
    l'anteprima finale è identica a quella calcolata a parte con Python."""
    from camera_oscura.core import native
    if not native.probe().available:
        pytest.skip("modulo Rust compilato non disponibile")
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans"))
    window.open_in_develop(roll_id, "scan_03")
    _shown(app, window)
    develop, panel = window.develop, window.develop.panel
    assert _settled(app, develop)
    slider = panel.sliders["contrast"].slider
    start = _handle(slider)
    QTest.mousePress(slider, Qt.LeftButton, pos=start)
    try:
        for step in range(1, 9):
            native.configure(native.ENGINES[step % 2], env={})
            QTest.mouseMove(slider, QPoint(start.x() + 8 * step, start.y()))
            app.processEvents()
            if step == 4:
                window.actions["next"].trigger()  # a metà trascinamento
        QTest.mouseRelease(slider, Qt.LeftButton, pos=QPoint(start.x() + 64, start.y()))
        assert develop.name == "scan_04"
        assert _settled(app, develop, 60)
        assert develop.edit.adjustments["contrast"] != 0
    finally:
        native.configure(native.ENGINE_PYTHON, env={})
    assert np.array_equal(_bits(develop.preview.positive), _expected_preview(window, develop, develop.edit))


@needs_roll
@pytest.mark.parametrize("case", ["pending_save", "thumbnails_running", "preview_running", "roll_field"])
@pytest.mark.slow
def test_close_window_while_working(app, tmp_path, errors, case):
    """"Cannot operate on a closed database" alla chiusura:
    si chiude la finestra con un salvataggio in sospeso, con le miniature in calcolo, con
    un'anteprima in calcolo o con un campo dei dati del rullino ancora in modifica; poi si
    lasciano arrivare i segnali in coda. Nessuna eccezione, le modifiche salvate e la
    miniatura ancora da rifare ricordata per il prossimo avvio."""
    from PySide6.QtCore import QSettings
    from camera_oscura.ui.main_window import MainWindow
    prefs = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    window = MainWindow(prefs)
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans"))
    window.open_in_develop(roll_id, "scan_03")
    _shown(app, window)
    develop = window.develop
    assert _settled(app, develop)
    if case == "thumbnails_running":
        develop.thumb_timer.setInterval(60_000)  # le miniature partono quando lo decide il test
    slider = develop.panel.sliders["exposure"].slider
    slider.setFocus()
    QTest.keyClick(slider, Qt.Key_PageUp)
    value = develop.edit.adjustments["exposure"]
    if case == "thumbnails_running":
        # La miniatura del fotogramma mostrato si fa con l'anteprima intera; per avere un lavoro
        # di sole miniature in corso alla chiusura, un ALTRO fotogramma resta da rifare (dal RAW)
        assert _settled(app, develop)
        develop._set_stale(roll_id, add=["scan_04"])
        develop._refresh_thumbnails()
        assert develop.job.running and develop.job._worker.request.thumbnails_only
    elif case == "preview_running":
        window.actions["next"].trigger()
        assert develop.job.running
    elif case == "roll_field":
        camera = develop.roll_panel.edits["camera"]
        camera.setFocus()
        QTest.keyClicks(camera, "Canon AE-1")  # senza Invio: il campo ha ancora il focus
    window.close()
    end = time.perf_counter() + 3
    while time.perf_counter() < end:  # i segnali ancora in coda arrivano qui
        app.processEvents()
        time.sleep(0.02)
    window.deleteLater()
    from camera_oscura.catalog.catalog import Catalog
    with Catalog(tmp_path / "catalog.sqlite") as catalog:
        assert catalog.frame_settings(roll_id, "scan_03").adjustments["exposure"] == value
        stale = catalog.thumbnails.stale(roll_id)
        metadata = catalog.roll_data(roll_id).get("metadata", {})
    assert case == "thumbnails_running" or "scan_03" in stale  # da rifare al prossimo avvio
    assert case != "roll_field" or metadata.get("camera") == "Canon AE-1"


@needs_roll
@pytest.mark.slow
def test_thumbnails_follow_the_last_settings(app, window, tmp_path, errors):
    """Dopo 1 s fermi la miniatura si rifà in pochi secondi con le
    ULTIME impostazioni; riportata al valore di partenza torna come l'originale; più modifiche
    di fila su fotogrammi diversi."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans"))
    original = {n: _thumb_pixels(window, roll_id, n) for n in ("scan_03", "scan_04")}
    window.open_in_develop(roll_id, "scan_03")
    _shown(app, window)
    develop = window.develop
    assert _preview_done(app, develop)

    def settled(seconds=20.0):
        start = time.perf_counter()
        ok = _wait(app, lambda: not develop.stale_thumbnails and not develop.thumb_timer.isActive()
                   and not develop.job.running, seconds)
        return ok, time.perf_counter() - start

    def difference(name, side=160):
        # La miniatura dall'anteprima viene da una scansione ridotta in modo diverso da quella
        # dell'import (una riga in più o in meno, dettagli spostati di un pixel): si confrontano
        # tono e colore su copie piccole, non i singoli pixel
        from PIL import Image
        size = (side, round(side * original[name].shape[0] / original[name].shape[1]))  # la STESSA per tutte e due

        def small(pixels):
            return np.asarray(Image.fromarray(pixels.astype(np.uint8)).resize(size, Image.BOX), dtype=np.float32)
        return float(np.abs(small(_thumb_pixels(window, roll_id, name)) - small(original[name])).mean())

    temperature = develop.panel.sliders["temperature"].slider
    temperature.setFocus()
    QTest.keyClick(temperature, Qt.Key_End)  # temperatura al massimo
    ok, seconds = settled()
    assert ok and seconds < 10, seconds
    assert difference("scan_03") > 20  # miniatura cambiata
    QTest.keyClick(temperature, Qt.Key_Backspace)  # di nuovo come scattato
    ok, seconds = settled()
    print(f"\nminiatura riportata al default in {seconds:.1f} s, scarto medio {difference('scan_03'):.2f} "
          f"livelli (a 160 px), {difference('scan_03', 1280):.2f} a piena miniatura")
    assert ok and difference("scan_03") < 2  # come l'originale (strada diversa: non identica al byte)

    # Più modifiche di fila su fotogrammi diversi, senza aspettare
    QTest.keyClick(temperature, Qt.Key_End)
    window.actions["next"].trigger()
    exposure = develop.panel.sliders["exposure"].slider
    exposure.setFocus()
    QTest.keyClick(exposure, Qt.Key_PageUp)
    window.actions["previous"].trigger()
    QTest.keyClick(develop.panel.sliders["temperature"].slider, Qt.Key_Backspace)
    ok, _ = settled(30)
    assert ok and difference("scan_03") < 2 and difference("scan_04") > 5
    window.actions["next"].trigger()
    QTest.keyClick(develop.panel.sliders["exposure"].slider, Qt.Key_Backspace)
    ok, _ = settled(30)
    assert ok and difference("scan_04") < 2
    # Anche un cursore di conversione (bilanciamento canali): cambia e torna come l'originale
    red = develop.panel.sliders["balance_red"].slider
    red.setFocus()
    QTest.keyClick(red, Qt.Key_End)
    ok, _ = settled(30)
    assert ok and difference("scan_04") > 5
    QTest.keyClick(red, Qt.Key_Backspace)
    ok, _ = settled(30)
    assert ok and difference("scan_04") < 2
    # La striscia mostra il file nuovo (letto senza la cache delle immagini di Qt)
    item = next(develop.filmstrip.item(r) for r in range(develop.filmstrip.count())
                if develop.filmstrip.item(r).data(0x0100) == "scan_04")
    assert item.data(Qt.DecorationRole) is not None
@needs_roll
def test_compare_modes_histogram_and_highlights(app, window, tmp_path, errors):
    """Di partenza solo il positivo (nessun negativo calcolato); Prima/Dopo = conversione con i
    cursori di sviluppo a zero; istogramma e luci del solo fotogramma nel pannello."""
    roll_id = _import(app, window, _copy_scans(tmp_path / "scans", frames=("scan_03.CR3",)))
    window.open_in_develop(roll_id, "scan_03")
    _shown(app, window)
    develop = window.develop
    assert _preview_done(app, develop)
    assert develop.compare == COMPARE_NONE and develop.preview.left is None
    entry = next(iter(develop.job._conversions.values()))
    assert entry["negative"] is None and entry["before"] is None  # mai calcolati senza confronto
    assert develop.panel.histogram.histogram is not None
    lights = entry["preview"].highlights
    assert develop.panel.recoverable.text() == f"{lights.recoverable_percent:.1f}%"
    info = window.catalog.thumbnails.frame_info(roll_id, "scan_03")
    assert lights.recoverable_percent == pytest.approx(info.recoverable_percent, abs=0.5)  # stessa misura del provino

    for _ in range(30):  # esposizione +0,30
        QTest.keyClick(develop.panel.sliders["exposure"].slider, Qt.Key_Right)
    assert _preview_done(app, develop) and _wait(app, lambda: not develop.final_timer.isActive() and not develop.job.running, 10)
    QTest.mouseClick(develop.compare_buttons[COMPARE_BEFORE], Qt.LeftButton)
    assert _preview_done(app, develop) and develop.preview.compare == COMPARE_BEFORE

    def mean(image):
        bits = np.frombuffer(image.constBits(), np.uint8, image.sizeInBytes())
        return bits.mean()
    assert mean(develop.preview.positive) > mean(develop.preview.left) + 5  # il "dopo" è più chiaro
    QTest.mouseClick(develop.compare_buttons[COMPARE_BEFORE], Qt.LeftButton)  # di nuovo: solo positivo
    assert develop.compare == COMPARE_NONE and develop.preview.left is None


@needs_roll
@pytest.mark.slow
def test_fast_drag_and_changes_while_computing(app, window, tmp_path, errors):
    """ERRORE VOLUTO: trascinamento molto rapido di un cursore mentre l'anteprima si calcola,
    poi cambio di confronto, di fotogramma e di rullino a metà calcolo: alla fine si vede
    l'ultimo fotogramma chiesto con le sue impostazioni; quelle del primo sono salvate."""
    first = _import(app, window, _copy_scans(tmp_path / "scans", frames=("scan_03.CR3", "scan_04.CR3")))
    second = _import(app, window, _copy_scans(tmp_path / "altre", frames=("scan_05.CR3",)))
    window.open_in_develop(first, "scan_03")
    _shown(app, window)
    develop = window.develop
    assert _preview_done(app, develop)
    slider = develop.panel.sliders["contrast"].slider
    start = slider.rect().center()
    QTest.mousePress(slider, Qt.LeftButton, pos=start)
    for dx in range(0, 120, 4):  # trascinamento veloce: tante richieste, vince l'ultima
        QTest.mouseMove(slider, QPoint(start.x() + dx, start.y()))
        app.processEvents()
    QTest.mouseRelease(slider, Qt.LeftButton, pos=QPoint(start.x() + 116, start.y()))
    contrast = develop.edit.adjustments["contrast"]
    assert contrast > 0
    QTest.mouseClick(develop.compare_buttons[COMPARE_NEGATIVE], Qt.LeftButton)  # a metà calcolo
    window.actions["next"].trigger()
    assert window.catalog.frame_settings(first, "scan_03").adjustments["contrast"] == contrast
    develop.roll_combo.setCurrentIndex(develop.roll_combo.findData(second))
    develop.roll_combo.activated.emit(develop.roll_combo.currentIndex())
    assert develop.current() == (second, "scan_05")
    assert _preview_done(app, develop, 90) and _wait(app, lambda: not develop.job.running, 30)
    assert develop.preview.positive is not None and develop.preview.compare == COMPARE_NEGATIVE
    assert develop.preview.left is not None  # negativo dell'ultimo fotogramma
    # La miniatura del primo rullino resta da rifare: torna quando si torna su quel rullino
    assert "scan_03" in develop._stale.get(first, set())
    window.open_in_develop(first, "scan_03")
    assert develop.edit.adjustments["contrast"] == contrast
    assert _wait(app, lambda: not develop._stale.get(first) and not develop.job.running, 60)


@needs_roll
def test_raw_moved_while_moving_sliders(app, window, tmp_path, errors):
    """ERRORE VOLUTO: il RAW sparisce mentre si muovono i cursori: dalla memoria lo sviluppo
    continua oppure compare il messaggio della scansione mancante, mai un crash; le impostazioni
    si salvano. Con il confronto Negativo acceso sul fotogramma mancante: messaggio, nessun crash."""
    folder = _copy_scans(tmp_path / "scans")
    roll_id = _import(app, window, folder)
    window.open_in_develop(roll_id, "scan_03")
    _shown(app, window)
    develop = window.develop
    assert _preview_done(app, develop)
    (folder / "scan_03.CR3").rename(tmp_path / "scan_03.CR3")
    for _ in range(5):
        QTest.keyClick(develop.panel.sliders["shadows"].slider, Qt.Key_PageUp)
        app.processEvents()
    assert _preview_done(app, develop) and _wait(app, lambda: not develop.final_timer.isActive() and not develop.job.running, 10)
    assert "no longer" in develop.preview.message or "could not be made" in develop.preview.message
    develop.flush_save()
    assert window.catalog.frame_settings(roll_id, "scan_03").adjustments["shadows"] > 0
    develop.open_frame(roll_id, "scan_03")  # riaperto: il catalogo sa che manca
    QTest.mouseClick(develop.compare_buttons[COMPARE_NEGATIVE], Qt.LeftButton)
    assert "no longer where it was" in develop.preview.message
    assert not develop.panel.slider_sections["basic"].body.isEnabled()
    window.actions["next"].trigger()
    assert _preview_done(app, develop) and develop.preview.left is not None  # scan_04: negativo c'è


# --------------------------------------------------------------------------- base di una sessione sbagliata
def test_roll_levels_are_shown_as_off_where_they_do_not_apply(window, tmp_path, errors):
    """Il fotogramma di una sessione con la base sbagliata usa i propri livelli: la spunta "Livelli del
    rullino" si vede spenta e non si tocca; la scelta salvata resta. Sugli altri la spunta funziona."""
    roll_id = _fake_roll(window, tmp_path)
    (session,) = window.catalog.roll_data(roll_id)["sessions"]
    data = {"measures_version": 2, "roll": {"levels": {}, "used": ["A"]}}
    window.show_module(DEVELOP)
    develop, row = window.develop, window.develop.panel.conversion_rows["use_roll_levels"]
    for own_levels, on in (([session], False), (["altra"], True), (None, True)):  # None = misure senza la voce
        extra = {} if own_levels is None else {"own_levels": own_levels}
        window.catalog.thumbnails.write_measures(roll_id, {**data, **extra})
        develop.panel.set_settings(develop.edit, develop._frame_info())
        assert (row.box.isChecked(), row.box.isEnabled()) == (on, on)
        assert row.value_label.text() == ("1 of 2 frames" if on else "none")
        assert develop.edit.use_roll_levels
