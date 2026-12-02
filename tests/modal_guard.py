"""Guardia contro i test appesi a una finestra modale.

Una finestra aperta con `exec()` (dialogo, QMessageBox, menu) che il test non sa chiudere
lascia la prova ferma per sempre. La guardia guarda ogni poco la finestra modale o il menu
aperto; se resta aperto più di
`limit` secondi lo chiude a forza e se lo segna, e il conftest fa fallire il test con il nome
della finestra. Il timer gira anche dentro il ciclo di eventi di `exec()`.

La chiusura avviene FUORI dal timer: la finestra di avanzamento di Esporta,
chiusa, apre la domanda "Do you want to stop the export?" con un altro `exec()`; chiusa dentro
il timer, la domanda bloccava il timer stesso (Qt non lo rilancia finché il suo slot non
finisce) e la suite completa è rimasta ferma per ore. Una finestra già chiusa una volta che
resta aperta (la domanda ha risposto "continua") si chiude con `done()`, senza riprovare la sua
`reject()`. Se dopo `hard_limit` secondi dalla prima chiusura a forza c'è ancora una finestra
aperta, `on_stuck` riceve i nomi (nel conftest: messaggio e suite fermata, mai appesa).
"""

from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QWidget


class ModalGuard:
    def __init__(self, limit: float, hard_limit: float = 60.0,
                 on_stuck: Callable[[list[str]], None] | None = None) -> None:
        self.limit = limit
        self.hard_limit = hard_limit
        self.on_stuck = on_stuck
        self.closed: list[str] = []  # finestre chiuse a forza: "Classe 'titolo'"
        self._seen: tuple[int, float] | None = None  # (finestra, quando è stata vista la prima volta)
        self._forced: set[int] = set()  # finestre già chiuse una volta in questo episodio
        self._first_forced: float | None = None  # prima chiusura a forza dell'episodio
        self._stuck = False
        self._timer = QTimer()
        self._timer.setInterval(max(50, min(1000, int(limit * 1000 / 4))))
        self._timer.timeout.connect(self._check)
        self._timer.start()

    def _check(self) -> None:
        widget = QApplication.activeModalWidget() or QApplication.activePopupWidget()
        if widget is None:  # episodio finito: nessuna finestra aperta
            self._seen, self._first_forced = None, None
            self._forced.clear()
            return
        now = time.monotonic()
        if (self.on_stuck is not None and self._first_forced is not None
                and now - self._first_forced > self.hard_limit):  # senza on_stuck si riprova sempre
            if not self._stuck:
                self._stuck = True
                self.on_stuck(self.closed + [_name(widget)])
            return
        if self._seen is None or self._seen[0] != id(widget):
            self._seen = (id(widget), now)
            return
        if now - self._seen[1] < self.limit:
            return
        self.closed.append(_name(widget))
        self._seen = None
        if self._first_forced is None:
            self._first_forced = now
        again = id(widget) in self._forced
        self._forced.add(id(widget))
        # fuori dal timer: se la chiusura apre un'altra finestra, il timer resta libero di chiuderla
        QTimer.singleShot(0, widget, lambda: _close(widget, again))

    def stop(self) -> None:
        self._timer.stop()


def _name(widget: QWidget) -> str:
    return f"{type(widget).__name__} '{widget.windowTitle()}'"


def _close(widget: QWidget, again: bool) -> None:
    if not isinstance(widget, QDialog):
        widget.close()
    elif again:
        widget.done(QDialog.Rejected)  # la sua reject() non l'ha chiusa: niente domande stavolta
    else:
        widget.reject()
