"""Velocità delle schermate, con gli errori voluti (cache superata
dopo un cursore, rullino rinominato o tolto, cambi di scheda velocissimi, finestra chiusa durante
un calcolo). Piattaforma offscreen."""

from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QObject, QSettings, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QWidget

from camera_oscura.core.roll_batch import ImportSession, import_roll_data
from camera_oscura.ui import motion
from camera_oscura.ui.library import page as library_page
from camera_oscura.ui.library.contact_sheet import ROLE_NAME
from camera_oscura.ui.main_window import DEVELOP, LIBRARY, MainWindow

from test_ui_develop import _fake_roll, app, errors, window  # noqa: F401


@pytest.fixture
def animations(monkeypatch):
    monkeypatch.setattr(motion, "ENABLED", True)
    monkeypatch.setattr(motion, "reduced_motion", lambda: False)
    monkeypatch.setattr(motion, "busy", None)


def _pump(app, seconds: float) -> None:
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.005)


# --------------------------------------------------------------------------- C. dissolvenza
def test_fade_in_twice_in_a_hurry(app, animations, errors):
    """Una seconda dissolvenza sullo stesso widget sostituisce (e cancella) l'effetto della
    prima, la cui animazione continuava a scrivere sull'effetto cancellato: RuntimeError."""
    widget = QWidget()
    widget.show()
    motion.fade_in(widget, 120)
    _pump(app, 0.03)
    motion.fade_in(widget, 120)
    _pump(app, 0.3)
    assert widget.graphicsEffect() is None  # alla fine nessun effetto resta


def test_very_fast_tab_switches(app, window, tmp_path, animations, errors):
    _fake_roll(window, tmp_path)
    for k in range(12):
        window.switch_module(DEVELOP if k % 2 == 0 else LIBRARY)
        _pump(app, 0.02)
    _pump(app, 0.4)
    assert window.pages.currentIndex() == LIBRARY  # ultimo giro: k = 11
    assert window.pages.currentWidget().graphicsEffect() is None


def test_window_closed_during_tab_fade_and_preview(app, tmp_path, animations, errors):
    """Errore voluto: finestra chiusa a metà della dissolvenza, con l'anteprima chiesta."""
    w = MainWindow(QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    w.show()
    roll_id = _fake_roll(w, tmp_path)
    w.switch_module(DEVELOP)
    w.develop.open_frame(roll_id, "A")
    _pump(app, 0.02)
    w.switch_module(LIBRARY)
    w.close()
    w.deleteLater()
    _pump(app, 0.4)


# --------------------------------------------------------------------------- A. miniature in memoria
def _thumb(path, color: str, size=(640, 427)) -> None:
    """Una miniatura di un colore solo. In BMP (Qt la riconosce dal contenuto anche con il nome
    .jpg): colori esatti e stessa dimensione del file per ogni colore."""
    image = QImage(*size, QImage.Format_RGB32)
    image.fill(QColor(color))
    path.parent.mkdir(parents=True, exist_ok=True)
    assert image.save(str(path), "BMP")


def _color(pixmap) -> str:
    return pixmap.toImage().pixelColor(5, 5).name()


def _cell_color(view, name) -> str:
    item = next(view.item(r) for r in range(view.count()) if view.item(r).data(ROLE_NAME) == name)
    return _color(item.data(Qt.DecorationRole))


def test_tab_switch_does_not_reread_thumbnails(app, window, tmp_path, errors, monkeypatch):
    roll_id = _fake_roll(window, tmp_path)
    for name in ("A", "B"):
        _thumb(window.catalog.thumbnails.image_path(roll_id, name), "#c08040")
    window.library.refresh_frames()
    reads = []
    real = library_page.load_pixmap
    monkeypatch.setattr(library_page, "load_pixmap", lambda path: reads.append(path) or real(path))
    for module in (DEVELOP, LIBRARY, DEVELOP, LIBRARY):
        window.switch_module(module)
        app.processEvents()
    assert reads == []  # stesse miniature: nessuna rilettura dal disco


def test_thumbnail_rewritten_in_the_same_second_is_reread(app, window, tmp_path, errors):
    """Errore voluto: miniatura riscritta subito dopo un cursore (stessa dimensione) e perfino
    con la stessa data al nanosecondo: si vede quella nuova, nel provino e nella striscia."""
    roll_id = _fake_roll(window, tmp_path)
    path = window.catalog.thumbnails.image_path(roll_id, "A")
    _thumb(path, "#c08040")
    window.library.refresh_frames()
    assert _cell_color(window.library.sheet, "A") == "#c08040"
    old = path.stat()
    temporary = path.with_suffix(".tmp.jpg")  # come thumbnails._write_image: file nuovo e sostituzione
    _thumb(temporary, "#2040c0")
    os.replace(temporary, path)
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert path.stat().st_mtime_ns == old.st_mtime_ns and path.stat().st_size == old.st_size
    window.library.refresh_frames()
    assert _cell_color(window.library.sheet, "A") == "#2040c0"
    window.switch_module(DEVELOP)
    window.develop.open_frame(roll_id, "A")
    app.processEvents()
    assert _cell_color(window.develop.filmstrip, "A") == "#2040c0"


def test_renamed_removed_roll_and_reused_path(app, window, tmp_path, errors):
    """Errore voluto: rullino rinominato e poi tolto mentre le sue miniature sono in memoria,
    poi un'immagine diversa allo stesso percorso (numero di rullino riusato)."""
    roll_id = _fake_roll(window, tmp_path)
    path = window.catalog.thumbnails.image_path(roll_id, "A")
    _thumb(path, "#c08040")
    window.library.refresh_frames()
    window.catalog.rename_roll(roll_id, "rinominato")
    window.library.reload_rolls(roll_id)
    assert _cell_color(window.library.sheet, "A") == "#c08040"
    assert window.library.remove_roll(roll_id, confirm=False)
    assert library_page.sheet_pixmap(path) is None  # miniature tolte: nessuna immagine vecchia
    _thumb(path, "#20a040")
    assert _color(library_page.sheet_pixmap(path)) == "#20a040"


def test_sheet_pixmap_is_the_old_reduction(app, tmp_path):
    """Pixel identici a prima: stessa lettura e stessa riduzione a 480 px, anche dalla memoria."""
    path = tmp_path / "m.jpg"
    _thumb(path, "#a06030", size=(1280, 853))
    side = library_page.SHEET_PIXMAP_SIDE
    expected = library_page.load_pixmap(path).scaled(side, side, Qt.KeepAspectRatio,
                                                     Qt.SmoothTransformation).toImage()
    assert library_page.sheet_pixmap(path).toImage() == expected
    assert library_page.sheet_pixmap(path).toImage() == expected


# --------------------------------------------------------------------------- B. cornice dell'utente
def test_user_border_checked_once_until_the_file_changes(tmp_path):
    import numpy as np
    from PIL import Image
    from camera_oscura.core.export import film_frame as ff
    from test_export import _strip
    path = tmp_path / "cornice.png"
    Image.fromarray(_strip()).save(path)
    first = ff.load_film_frame(path)
    assert ff.load_film_frame(path) is first  # seconda apertura di Esporta: nessun nuovo controllo
    # errore voluto: cornice cambiata tra due aperture (più larga)
    Image.fromarray(np.ascontiguousarray(np.pad(_strip(), ((0, 0), (40, 0), (0, 0)), mode="edge"))).save(path)
    second = ff.load_film_frame(path)
    assert second is not first and second.pixels.shape != first.pixels.shape
    # errore voluto: cornice cancellata tra due aperture
    path.unlink()
    with pytest.raises(ff.FilmFrameError) as error:
        ff.load_film_frame(path)
    assert error.value.code == ff.ERR_UNREADABLE


# --------------------------------------------------------------------------- G. anteprima ferma
def test_preview_not_repainted_when_busy_does_not_change(app, errors):
    from camera_oscura.ui.develop import preview as preview_module
    view = preview_module.PreviewView()
    view.resize(400, 300)
    view.show()
    paints = []

    class Count(QObject):
        def eventFilter(self, obj, event):
            if obj is view and event.type() == QEvent.Paint:
                paints.append(1)
            return False

    counter = Count()
    view.installEventFilter(counter)
    view.set_busy(True)
    _pump(app, 0.05)
    paints.clear()
    for _ in range(20):  # come il trascinamento di un cursore: "occupato" a ogni movimento
        view.set_busy(True)
        _pump(app, 0.005)
    assert paints == []
    # la scritta "Computing…" compare comunque dopo BUSY_DELAY_MS da fermi
    _pump(app, preview_module.BUSY_DELAY_MS / 1000 + 0.15)
    assert view._busy_label_shown() and paints
    paints.clear()
    view.set_busy(True)  # di nuovo un movimento: la scritta sparisce (come prima)
    _pump(app, 0.05)
    assert not view._busy_label_shown() and paints
    paints.clear()
    view.set_busy(False)
    _pump(app, 0.05)
    assert paints


# --------------------------------------------------------------------------- F. avvio
def _second_roll(window, tmp_path) -> int:
    folder = tmp_path / "recente"
    folder.mkdir()
    (folder / "C.CR3").write_bytes(b"x")
    data = import_roll_data(folder, [ImportSession(folder)], "kodak-gold-200")
    return window.catalog.add_roll(data, folder, "recente")


def test_startup_shows_only_the_session_roll(app, tmp_path, errors, monkeypatch):
    prefs = tmp_path / "prefs.ini"
    first = MainWindow(QSettings(str(prefs), QSettings.IniFormat))
    older = _fake_roll(first, tmp_path)
    newer = _second_roll(first, tmp_path)
    first.library.reload_rolls(older)
    first.close()
    shown = []
    real = library_page.LibraryPage.show_roll
    monkeypatch.setattr(library_page.LibraryPage, "show_roll",
                        lambda self, roll_id: shown.append(roll_id) or real(self, roll_id))
    second = MainWindow(QSettings(str(prefs), QSettings.IniFormat))
    assert second.library.roll_id == older and shown == [older]  # prima: [newer, older]
    # errore voluto: il rullino della sessione si toglie → al prossimo avvio il più recente, una volta
    second.library.remove_roll(older, confirm=False)
    second.close()
    shown.clear()
    third = MainWindow(QSettings(str(prefs), QSettings.IniFormat))
    assert third.library.roll_id == newer and shown == [newer]
    third.close()


# --------------------------------------------------------------------------- H1. bordo dei pannelli
def test_no_background_work_while_dragging_a_panel_edge(app, window, tmp_path, errors, monkeypatch):
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    roll_id = _fake_roll(window, tmp_path)
    window.show()
    window.switch_module(DEVELOP)
    dev = window.develop
    dev.open_frame(roll_id, "A")
    app.processEvents()
    calls = []
    monkeypatch.setattr(dev, "_make_request", lambda *a, **k: calls.append(a) or None)
    handle = dev.splitter.handle(1)
    centre = handle.rect().center()
    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, centre)
    QTest.mouseMove(handle, centre + QPoint(20, 0))
    assert dev.splitter.dragging()
    dev.prefetch_timer.stop()
    dev._prefetch()
    assert calls == [] and dev.prefetch_timer.isActive()  # si riprova dopo il trascinamento
    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, centre + QPoint(20, 0))
    assert not dev.splitter.dragging()
    dev.prefetch_timer.stop()
    dev._prefetch()
    assert calls  # rilasciato: i vicini si preparano di nuovo


def test_lost_release_does_not_block_background_work(app, window, errors):
    """Errore voluto: il rilascio del mouse non arriva alla maniglia (Alt+Tab a metà
    trascinamento); senza tasto giù il bordo non conta più come trascinato."""
    handle = window.develop.splitter.handle(1)
    handle.pressed = True  # premuto, rilascio perso
    assert not window.develop.splitter.dragging()
