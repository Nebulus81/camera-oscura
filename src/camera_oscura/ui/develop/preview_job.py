"""L'anteprima dello Sviluppo calcolata in background: la finestra resta usabile.

Una richiesta = un fotogramma con le sue impostazioni. Il lavoro vero è nel motore
(catalog/previews.py, core/render.py); qui solo il thread. Regole:
- il thread non tocca il catalogo SQLite: riceve rullino, impostazioni e cartelle già letti;
- **vince sempre l'ultima richiesta**: chi chiede un fotogramma nuovo mentre uno è in calcolo
  lo mette in attesa; il risultato di una richiesta superata si butta (cambio rapido di
  fotogramma con le frecce: si vede solo l'ultimo chiesto);
- le misure salvate di un rullino si ricostruiscono una volta (campi piatti riletti dal file)
  e restano in memoria finché non cambiano;
- cursori: la CONVERSIONE delle ultime anteprime resta in memoria
  (MEMORY_CONVERSIONS, chiave `conversion_key`): muovere un cursore di sviluppo costa solo
  lo sviluppo, senza rileggere il RAW. Il RAW si legge solo se serve davvero (anteprima non
  in cache, o negativo del confronto). Negativo e "prima" si calcolano solo con il loro
  confronto acceso, una volta per conversione;
- le miniature del provino da rifare si fermano appena arriva una richiesta dell'utente
  (le rimaste partono con la richiesta dopo): dopo il cambio di profilo del rullino sono
  tante e non devono far aspettare l'anteprima.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field, replace

import numpy as np
from PySide6.QtCore import QObject, QThread, Signal

from camera_oscura.catalog.previews import (
    PREVIEW_SCAN_LONG_SIDE, PreviewCache, display_srgb, make_negative, make_preview, screen_and_histogram,
)
from camera_oscura.catalog.thumbnails import (
    ThumbnailStore, make_thumbnail, thumbnail_from_rendered,
)
from camera_oscura.core import adjustments
from camera_oscura.core.adjustments import STAGE_CONVERSION
from camera_oscura.core.export.files import resize_long_side
from camera_oscura.core.histogram import Histogram
from camera_oscura.core.render import DEST_PREVIEW, HighlightStats, Settings, develop
from camera_oscura.core.roll_batch import (
    ERR_SCAN_MISSING, FrameSpec, MeasuredRoll, RollSpec, measured_from_dict,
)
from camera_oscura.core.settings_io import before_settings, without_conversion_sliders

# Confronti dell'anteprima
COMPARE_NONE = "positive"  # solo il positivo (di partenza)
COMPARE_NEGATIVE = "negative"  # Negativo | Positivo
COMPARE_BEFORE = "before_after"  # Prima / Dopo sul positivo
MEMORY_CONVERSIONS = 3  # conversioni tenute in memoria (circa 20 MB l'una)
# Bozza durante il trascinamento. Misura su 42 anteprime di un catalogo vero
# (sviluppo + istogramma + schermo): 640 px 160 ms, 512 px 99 ms, 400 px 60 ms (mediane).
# Obiettivo: ogni movimento visibile entro circa 100-150 ms.
DRAFT_LONG_SIDE = 512
DRAFT_SCAN_LONG_SIDE = 1000  # bozza di una conversione nuova (angolo, margine): scansione ridotta così
STOPPABLE_ROWS = 64  # strisce dello sviluppo interrompibile (circa 0,05 s l'una)


class _Superseded(Exception):
    """Lo sviluppo in corso è superato da una richiesta dell'utente: si abbandona."""


@dataclass(frozen=True)
class PreviewRequest:
    number: int  # cresce a ogni richiesta: un risultato con un numero vecchio si butta
    roll_id: int
    spec: RollSpec
    frame: FrameSpec
    settings: Settings
    measures: dict | None  # roll_batch.measures_to_dict, come salvato accanto alle miniature
    measures_key: str  # cambia quando cambiano le misure (si ricostruisce il MeasuredRoll)
    # Miniature del provino da rifare (fotogrammi ruotati) con le loro impostazioni: ogni
    # richiesta porta TUTTE quelle in sospeso, così una richiesta saltata non ne perde nessuna
    thumbnails: dict[str, Settings] = field(default_factory=dict)
    store: ThumbnailStore | None = None
    key: str = ""  # chiave della cache in memoria della pagina (fotogramma + impostazioni + misure)
    prefetch: bool = False  # preparato in anticipo (vicino del corrente): non si mostra, si tiene
    compare: str = COMPARE_NONE  # quale immagine accanto al positivo (COMPARE_*)
    # Chiave della conversione in memoria (fotogramma + impostazioni della conversione + misure)
    conversion_key: str = ""
    # Bozza mentre un cursore si muove: sviluppo della conversione ridotta a DRAFT_LONG_SIDE
    # (circa 0,1 s contro 1,3 s dell'anteprima intera). L'intera segue
    # FINAL_DELAY_MS dopo l'ultimo movimento (ui/develop/page.py).
    draft: bool = False
    # Solo le miniature del provino, senza anteprima (quelle rimaste, THUMB_DELAY_MS dopo l'ultima modifica)
    thumbnails_only: bool = False
    thumbnail_keys: dict[str, str] = field(default_factory=dict)  # nome -> conversion_key in memoria
    # La miniatura di QUESTO fotogramma dall'anteprima intera appena sviluppata (impostazioni già
    # salvate): costa solo la riduzione e il JPEG, niente secondo sviluppo
    thumbnail_self: bool = False
    # "Optimized preview" (Impostazioni › Develop e pannellino): spenta = la scansione
    # intera a piena risoluzione (circa 3 s in più e 1,2 GB al picco)
    optimized: bool = True
    whole: bool = False  # la scansione intera, per ritagliare a mano (non è l'anteprima della foto)


@dataclass(frozen=True)
class PreviewResult:
    number: int
    name: str
    positive: np.ndarray | None  # sRGB 8 bit, altezza x larghezza x 3
    negative: np.ndarray | None  # stesse dimensioni del positivo (solo con COMPARE_NEGATIVE)
    error: str = ""  # codice d'errore del motore (l'interfaccia lo traduce)
    detail: str = ""
    thumbnails_done: tuple[str, ...] = ()
    key: str = ""
    prefetch: bool = False
    before: np.ndarray | None = None  # il "prima" (solo con COMPARE_BEFORE)
    histogram: Histogram | None = None  # del positivo sviluppato, come a schermo
    highlights: HighlightStats | None = None  # luci del solo fotogramma (Converted.highlights)
    compare: str = COMPARE_NONE
    draft: bool = False
    whole: bool = False

    @property
    def left(self) -> np.ndarray | None:
        """L'immagine a sinistra della tendina, per il confronto chiesto."""
        return self.negative if self.compare == COMPARE_NEGATIVE else (
            self.before if self.compare == COMPARE_BEFORE else None)


class _Worker(QThread):
    # L'anteprima appena pronta, PRIMA delle miniature da rifare (dopo una rotazione la
    # miniatura del provino costava altri 1,5 s di attesa a schermo)
    ready = Signal(object, object)  # (lavoro, risultato): al metodo di PreviewJob, nel thread principale

    def __init__(self, request: PreviewRequest, cache: PreviewCache, measured: dict,
                 conversions: OrderedDict, scans: dict, parent=None) -> None:
        super().__init__(parent)
        self.request, self.cache, self.measured, self.conversions = request, cache, measured, conversions
        self.scans = scans  # percorso -> Scan a metà risoluzione (l'ultima letta)
        self.result: PreviewResult | None = None
        self.thumbnails_done: dict[str, Settings] = {}  # nome -> impostazioni con cui è stata fatta
        self.interrupted = False  # arrivata una richiesta dell'utente: basta miniature
        self._for_thumbnail = None  # (positivo sviluppato, luci) per la miniatura di questo fotogramma

    def run(self) -> None:
        r = self.request
        measured = None
        try:
            key = (r.roll_id, r.measures_key)
            measured: MeasuredRoll | None = self.measured.get(key)
            if measured is None:  # errore measures_outdated se mancano o sono vecchie
                measured = measured_from_dict(r.spec, r.measures)
                self.measured.clear()  # un rullino alla volta in memoria
                self.measured[key] = measured
            if r.thumbnails_only:
                self.result = None
            elif not r.frame.path.is_file():  # spostata o cancellata dopo l'import
                self.result = PreviewResult(r.number, r.frame.name, None, None, ERR_SCAN_MISSING,
                                            str(r.frame.path), key=r.key, prefetch=r.prefetch, compare=r.compare)
            else:
                self.result = self._develop(r, measured)
        except _Superseded:  # arrivata una richiesta dell'utente più nuova: questa non si mostra
            self.result = None
        except Exception as error:  # nel thread: un errore non chiude l'app, si mostra al centro
            code = getattr(error, "code", None) or type(error).__name__
            self.result = PreviewResult(r.number, r.frame.name, None, None, code, str(error),
                                        key=r.key, prefetch=r.prefetch, compare=r.compare)
        self.ready.emit(self, self.result)  # prima l'anteprima a schermo, poi le miniature
        done = {}
        if self._for_thumbnail is not None and not self.interrupted:  # dall'anteprima appena sviluppata
            # (con una richiesta dell'utente già in attesa no: riduzione e JPEG non si possono
            # interrompere e fermerebbero le bozze; la fa poco dopo il timer delle miniature)
            pixels, highlights = self._for_thumbnail
            self._for_thumbnail = None
            try:
                thumbnail_from_rendered(pixels, highlights, r.store, r.roll_id, r.frame.name)
                done[r.frame.name] = r.settings
            except OSError:
                pass  # resta da rifare: ci pensa il timer delle miniature
        self.thumbnails_done = done
        if measured is None or not r.thumbnails:
            return
        frames = {f.name: f for f in r.spec.frames}
        for name, settings in r.thumbnails.items():  # poi le miniature del provino (rotazioni, cursori)
            if self.interrupted:
                break  # le rimaste restano in sospeso e partono con la prossima richiesta
            entry = self.conversions.get(r.thumbnail_keys.get(name, ""))
            try:  # gli errori di conversione vanno nella FrameInfo; qui solo quelli del disco
                if entry is not None:  # conversione dell'anteprima già in memoria: solo lo sviluppo
                    preview = entry["preview"]  # (senza cursori di conversione: si applicano qui)
                    pixels = adjustments.apply(preview.pixels, settings.adjustments, stage=STAGE_CONVERSION)
                    developed = self._develop_pixels(pixels, settings, preview.baseline_exposure, stoppable=True)
                    thumbnail_from_rendered(developed, preview.highlights, r.store, r.roll_id, name)
                elif frames[name].path.is_file():
                    make_thumbnail(measured, frames[name], settings, r.store, r.roll_id)
                else:
                    continue  # scansione mancante: la miniatura di prima resta
            except _Superseded:
                break  # arrivata una richiesta dell'utente: le rimaste dopo
            except OSError:
                continue  # resta da rifare: si riprova alla prossima richiesta
            done[name] = settings

    def _develop_pixels(self, pixels: np.ndarray, settings: Settings, baseline: float, stoppable: bool) -> np.ndarray:
        """`render.develop` verso l'anteprima. `stoppable` (anteprima intera, "prima"): a strisce
        di STOPPABLE_ROWS righe, fermandosi appena arriva una richiesta dell'utente. Lo sviluppo
        è pixel per pixel (la grana riceve la posizione della striscia, `region`): a strisce il
        risultato è identico al byte e costa uguale (misurato).
        Prima un'anteprima intera partita mentre la mano si fermava un attimo (1,3-1,7 s sul
        catalogo vero) bloccava le bozze del trascinamento che riprendeva."""
        if not stoppable:
            return develop(pixels, settings, DEST_PREVIEW, baseline).pixels
        bands = []
        for row in range(0, pixels.shape[0], STOPPABLE_ROWS):
            if self.interrupted:
                raise _Superseded
            bands.append(develop(pixels[row:row + STOPPABLE_ROWS], settings, DEST_PREVIEW, baseline,
                                 region=(row, pixels.shape[0])).pixels)
        return np.concatenate(bands)

    def _checkpoint(self, r: PreviewRequest) -> None:
        """Punto fisso dove una richiesta superata si abbandona: prima
        e dopo la lettura del RAW, cioè prima della conversione. La lettura e la conversione non si
        possono interrompere a metà: un vicino in preparazione (fino a 2 s sulle scansioni grandi) fermava
        le bozze del primo cursore afferrato e il fotogramma chiesto aspettava. Le bozze no: si
        mostrano anche superate. Un vicino abbandonato si riprepara dopo (timer della pagina)."""
        if self.interrupted and not r.draft:
            raise _Superseded

    def _develop(self, r: PreviewRequest, measured: MeasuredRoll) -> PreviewResult:
        """Conversione (dalla memoria, dalla cache su disco o calcolata), poi lo sviluppo e
        l'immagine del confronto acceso.

        La conversione si fa SENZA i cursori di conversione (bilanciamento canali), applicati
        sopra a ogni richiesta (`without_conversion_sliders`): muoverli costa come un cursore di
        sviluppo. Bozza di una conversione nuova (angolo a mano, margine durante il
        trascinamento): conversione piccola (DRAFT_SCAN_LONG_SIDE) dalla scansione in memoria,
        né salvata né tenuta; l'intera arriva quando il cursore si ferma."""
        base = without_conversion_sliders(r.settings)

        def read_scan(half: bool = True):  # il RAW solo se serve (metà lettura basta per 2560 px), poi in memoria
            key = (str(r.frame.path), half)
            if key not in self.scans:
                self._checkpoint(r)
                scan = measured.scan_for(r.frame, half_size=half)
                self.scans.clear()  # una scansione alla volta (circa 70 MB)
                self.scans[key] = scan
            self._checkpoint(r)  # dopo la lettura del RAW, prima della conversione (resta in memoria)
            return self.scans[key]

        entry = self.conversions.get(r.conversion_key) if r.conversion_key else None
        if entry is None and r.draft:
            small = make_preview(read_scan(), base, long_side=DRAFT_SCAN_LONG_SIDE)
            entry = {"preview": small, "negative": None, "before": None, "draft": small.pixels,
                     "long_side": DRAFT_SCAN_LONG_SIDE}
        elif entry is None:
            if r.whole:  # per ritagliare: solo in memoria, su disco resta l'anteprima della foto
                preview = make_preview(read_scan(), base)
                long_side, keep = PREVIEW_SCAN_LONG_SIDE, MEMORY_CONVERSIONS
            elif r.optimized:
                preview = self.cache.preview(r.frame.path, base, lambda: make_preview(read_scan(), base),
                                             inputs={"measures": r.measures_key, "half_size": True})
                long_side, keep = PREVIEW_SCAN_LONG_SIDE, MEMORY_CONVERSIONS
            else:  # piena risoluzione: scansione intera, nessuna riduzione; una sola in memoria (~300 MB)
                preview = self.cache.preview(r.frame.path, base,
                                             lambda: make_preview(read_scan(False), base, long_side=None),
                                             inputs={"measures": r.measures_key, "half_size": False})
                long_side, keep = None, 1
            entry = {"preview": preview, "negative": None, "before": None, "draft": None, "long_side": long_side}
            if r.conversion_key:
                self.conversions[r.conversion_key] = entry
                while len(self.conversions) > keep:
                    self.conversions.popitem(last=False)
        elif r.conversion_key in self.conversions:
            self.conversions.move_to_end(r.conversion_key)
        preview = entry["preview"]
        pixels = preview.pixels
        if r.draft:  # bozza: la conversione ridotta una volta sola (media, ~80 ms), poi riusata
            if entry["draft"] is None:
                entry["draft"] = resize_long_side(preview.pixels, DRAFT_LONG_SIDE)
            pixels = entry["draft"]
        pixels = adjustments.apply(pixels, r.settings.adjustments, stage=STAGE_CONVERSION)
        developed = self._develop_pixels(pixels, r.settings, preview.baseline_exposure, stoppable=not r.draft)
        if not r.draft and self.interrupted:  # superata proprio ora: niente schermo né istogramma (~0,15 s)
            raise _Superseded
        positive, histogram = screen_and_histogram(developed)
        if r.thumbnail_self and not r.draft and entry["long_side"] == PREVIEW_SCAN_LONG_SIDE:
            self._for_thumbnail = (developed, preview.highlights)  # scritta dopo la consegna
        del developed
        negative = before = None
        if r.compare == COMPARE_NEGATIVE:
            if entry["negative"] is None:
                entry["negative"] = display_srgb(make_negative(read_scan(entry["long_side"] is not None), base,
                                                               long_side=entry["long_side"]))
            negative = entry["negative"]
            if negative.shape != preview.pixels.shape:  # non dovrebbe succedere: stessa geometria
                negative = None
        elif r.compare == COMPARE_BEFORE:
            # Il "prima" = tutti i cursori al valore di partenza: dipende solo dalla conversione
            # (senza cursori di conversione, come la tiene la voce), quindi una volta per voce,
            # a piena misura anche durante le bozze (mai ricalcolato muovendo un cursore)
            if entry["before"] is None:
                entry["before"] = display_srgb(self._develop_pixels(
                    preview.pixels, before_settings(r.settings), preview.baseline_exposure, stoppable=True))
            before = entry["before"]
        return PreviewResult(r.number, r.frame.name, positive, negative, key=r.key, prefetch=r.prefetch,
                             before=before, histogram=histogram, highlights=preview.highlights,
                             compare=r.compare, draft=r.draft, whole=r.whole)


class PreviewJob(QObject):
    """Una richiesta alla volta; quella più recente in attesa (le intermedie si saltano).
    Le richieste "in anticipo" (prefetch) non contano come ultime, non accendono lo stato
    "in calcolo" e cedono sempre il posto in attesa a una richiesta dell'utente."""

    finished = Signal(object)  # PreviewResult dell'ultima richiesta
    prefetched = Signal(object)  # PreviewResult di un fotogramma preparato in anticipo
    thumbnailsMade = Signal(int, object)  # rullino, {miniatura rifatta: impostazioni usate} (anche da richieste superate)
    busy = Signal(bool)

    def __init__(self, cache: PreviewCache, parent=None) -> None:
        super().__init__(parent)
        self.cache = cache
        self.latest = 0
        self._shown = 0  # numero dell'ultimo risultato consegnato
        self._stopped = False  # finestra chiusa (stop)
        self.last_interrupted = False  # l'ultimo lavoro finito è stato fermato da una richiesta dell'utente
        self._worker: _Worker | None = None
        self._pending: PreviewRequest | None = None
        self._measured: dict = {}  # (rullino, chiave delle misure) -> MeasuredRoll
        self._conversions: OrderedDict = OrderedDict()  # conversion_key -> conversione e confronti
        self._scans: dict = {}  # l'ultima scansione letta (bozze di angolo e margine senza rileggere il RAW)

    def next_number(self) -> int:
        self.latest += 1
        return self.latest

    def mark_shown(self, number: int) -> None:
        """La pagina ha mostrato la richiesta `number` senza calcolo (dalla memoria): le bozze
        più vecchie ancora in calcolo non devono coprirla quando arrivano (si vedeva una bozza
        a 512 px al posto dell'anteprima intera, trovato dalla suite completa)."""
        self._shown = max(self._shown, number)

    def submit(self, request: PreviewRequest) -> None:
        if self._stopped:
            return
        if request.prefetch and self._pending is not None and not self._pending.prefetch:
            return  # una richiesta dell'utente in attesa non si scavalca mai
        if request.prefetch and not request.thumbnails_only and self._pending is not None \
                and self._pending.thumbnails_only:
            return  # nemmeno le miniature in attesa: un vicino si prepara dopo
        running = self._worker.request if self._worker is not None else None
        if (not request.prefetch and running is not None and running.prefetch and not running.thumbnails_only
                and running.key == request.key and not request.thumbnails and not self._worker.delivered):
            # il fotogramma chiesto si sta già preparando in anticipo: si adotta quel lavoro
            self._worker.adopted = request.number
            self._pending = None
            self.busy.emit(True)
            return
        if self._worker is not None:
            self._pending = request  # parte appena finisce quella in corso
            if not request.prefetch:
                self._worker.interrupted = True  # le miniature in corso non la fanno aspettare
                self.busy.emit(True)
            return
        self._start(request)

    def _start(self, request: PreviewRequest) -> None:
        worker = self._worker = _Worker(request, self.cache, self._measured, self._conversions, self._scans, self)
        worker.delivered = False  # anteprima già consegnata (prima delle miniature)
        worker.adopted = None  # numero della richiesta dell'utente che ha adottato questo anticipo
        worker.ready.connect(self._ready)  # metodo di un oggetto del thread principale: in coda
        worker.finished.connect(lambda: self._done(worker))
        if not request.prefetch:
            self.busy.emit(True)
        worker.start()

    def _ready(self, worker: _Worker, result: PreviewResult) -> None:
        """L'anteprima è pronta (le miniature magari no): si consegna subito."""
        worker.delivered = True
        if result is None or self._stopped:
            return
        if result.prefetch:
            self.prefetched.emit(result)
            if worker.adopted is None:
                return
            result = replace(result, number=worker.adopted, prefetch=False)
        last = result.number == self.latest and (self._pending is None or self._pending.prefetch)
        if last:
            self.busy.emit(False)
        # Una bozza si mostra anche se nel frattempo è arrivata una richiesta nuova: durante il
        # trascinamento c'è SEMPRE una richiesta più nuova, e buttarle tutte farebbe vedere
        # l'anteprima solo al rilascio. Mai una più vecchia di quella già mostrata.
        if (last or result.draft) and result.number > self._shown:
            self._shown = result.number
            self.finished.emit(result)

    def _done(self, worker: _Worker) -> None:
        worker.wait()
        self._worker = None
        self.last_interrupted = worker.interrupted  # fermato da una richiesta dell'utente
        worker.deleteLater()
        if self._stopped:  # finestra chiusa: nessun segnale verso una pagina con il catalogo chiuso
            return
        if worker.thumbnails_done:
            self.thumbnailsMade.emit(worker.request.roll_id, worker.thumbnails_done)
        if self._pending is not None:
            request, self._pending = self._pending, None
            self._start(request)
            return
        self.busy.emit(False)

    @property
    def busy_with_user_request(self) -> bool:
        """In calcolo (o in attesa) c'è un fotogramma chiesto dall'utente."""
        worker = self._worker
        running = worker is not None and not worker.delivered and (
            not worker.request.prefetch or worker.adopted is not None)
        return running or (self._pending is not None and not self._pending.prefetch)

    def forget(self) -> None:
        """Misure cambiate (rimisura): il MeasuredRoll e le conversioni in memoria non valgono più."""
        self._measured.clear()
        self._conversions.clear()
        self._scans.clear()

    def stop(self) -> None:
        """Alla chiusura: nessuna richiesta nuova, le miniature in corso si fermano alla fine di
        quella che si sta facendo (le altre restano da rifare, salvate su disco), si aspetta il
        thread. I segnali ancora in coda dopo questo momento non arrivano più alla pagina: il
        catalogo si chiude subito dopo ("Cannot operate on a closed database")."""
        self._stopped = True
        self._pending = None
        self.latest += 1  # il risultato in corso non si mostra
        if self._worker is not None:
            self._worker.interrupted = True
            self._worker.wait()
            self._worker = None  # finito: il segnale in coda (_done) non riparte con nulla

    @property
    def running(self) -> bool:
        return self._worker is not None
