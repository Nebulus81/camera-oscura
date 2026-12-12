"""Un solo filtro d'eventi sull'applicazione per tutti i filtri dell'app.

Ogni filtro scritto in Python e messo sull'applicazione costa qualche microsecondo a OGNI
evento di ogni widget, anche quando non fa nulla (il passaggio da Qt a Python): costruendo le
Impostazioni passano circa 11 000 eventi, e cinque filtri separati costerebbero circa 280 ms su 455.
Qui Qt chiama Python una volta sola per evento; poi si chiamano soltanto i filtri che hanno
chiesto quel tipo di evento, nello stesso ordine di Qt (l'ultimo aggiunto per primo) e con la
stessa regola: il primo che risponde True ferma l'evento.
"""

from __future__ import annotations

from contextlib import contextmanager

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication


class EventRouter(QObject):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._routes: dict[QEvent.Type, list[QObject]] = {}

    def add(self, handler: QObject, kinds) -> None:
        for kind in kinds:
            self._routes.setdefault(kind, []).insert(0, handler)  # come installEventFilter: l'ultimo per primo

    def eventFilter(self, obj, event) -> bool:
        handlers = self._routes.get(event.type())
        if handlers:
            for handler in handlers:
                if handler.eventFilter(obj, event):
                    return True
        return False


def route_events(handler: QObject, kinds) -> None:
    """Al posto di `app.installEventFilter(handler)`: `handler.eventFilter` riceve solo `kinds`."""
    app = QApplication.instance()
    router = getattr(app, "event_router", None)
    if router is None:
        app.event_router = router = EventRouter(app)
        app.installEventFilter(router)
    router.add(handler, kinds)


# Cambio di tema: `QApplication.setStyleSheet` manda in blocco circa 20 000 eventi di
# questi tipi (uno per widget e per tipo); nessun filtro li chiede, ma ognuno passava da Python.
STYLE_STORM = (QEvent.PaletteChange, QEvent.StyleChange, QEvent.FontChange, QEvent.ApplicationPaletteChange)


@contextmanager
def paused_for(kinds):
    """Toglie il filtro unico mentre Qt manda SOLO eventi di `kinds` (in modo sincrono, dentro il
    blocco). Se un filtro ha chiesto uno di quei tipi non si toglie nulla: stesso comportamento."""
    app = QApplication.instance()
    router = getattr(app, "event_router", None)
    if router is None or any(kind in router._routes for kind in kinds):
        yield
        return
    app.removeEventFilter(router)
    try:
        yield
    finally:
        app.installEventFilter(router)
