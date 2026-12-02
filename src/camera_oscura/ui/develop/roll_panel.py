"""Il lato sinistro dello Sviluppo (il pannello "Dati"): dati del rullino, del fotogramma e
profilo pellicola.

- **Busta del rullino**: fotocamera, obiettivo, pellicola, ISO, del rullino intero.
- **Fotogramma** ("Fotogramma 13A · suo o del rullino"): data a tre menu,
  ora, tempo di posa, diaframma, focale, luogo,
  coordinate. Ogni valore è del fotogramma (scritto, con la
  × per tornare al rullino) o del rullino (grigio corsivo con "ROLL"). Con "Whole roll" gli
  stessi campi cambiano i valori del rullino. L'etichetta sta SOPRA i comandi
  (con "ROLL" o × accanto): la sezione entra anche nel pannello alla larghezza minima.
  L'ordine dei menu della data e l'orologio 12/24 ore vengono dalle Impostazioni. Passando da
  "This frame" a "Whole roll" le misure restano ferme: cambiano solo i valori, il loro aspetto
  e il titolo (posti di "ROLL" e ×, nota, legenda e suggerimento sempre riservati).
  Una data a metà (giorno senza anno, ore senza minuti) si segnala solo quando il gruppo della
  data perde il focus: mentre si sceglie il primo menu nessun errore. Passando da
  "This frame" a "Whole roll" le misure restano ferme: cambiano solo i valori, il loro aspetto
  e il titolo (posti di "ROLL" e ×, nota, legenda e suggerimento sempre riservati).
  Una data a metà (giorno senza anno, ore senza minuti) si segnala solo quando il gruppo della
  data perde il focus: mentre si sceglie il primo menu nessun errore.
Tutti scritti nei metadati dei file esportati; un campo vuoto non si scrive. Ogni
campo si controlla con la stessa regola del file del rullino (`metadata_from_dict`): un valore
non valido mostra l'errore SOTTO il suo campo e non si salva (errore
vicino al campo, etichetta sempre visibile).
- **Profilo pellicola**: solo quelli incorporati (Generic C-41 e Kodak Gold 200, nessun "+"
  in questa versione), "estimate" come etichetta a destra, l'avviso di usare il profilo della pellicola
  davvero usata nel pallino ⓘ. Vale per tutto il rullino: la pagina chiede
  conferma e lo cambia nel catalogo.

Il pannello non salva: segnala `metadataEdited(dict)` (il blocco intero del rullino, solo dati
validi), `frameMetadataEdited(dict, str)` (i dati propri del fotogramma e il gruppo cambiato) e
`profileChosen(id)`.
"""

from __future__ import annotations

import re

from datetime import date as Date

from PySide6.QtCore import QT_TRANSLATE_NOOP, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QSizePolicy, QStackedLayout, QStackedWidget, QStyledItemDelegate, QToolButton, QVBoxLayout, QWidget,
)

from camera_oscura.core.export.metadata import BULB, FOCAL_LENGTH_RANGE, MetadataError, metadata_from_dict
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.ui.dialogs.import_roll import info_button
from camera_oscura.ui.dialogs.settings import card_title
from camera_oscura.ui.themes.theme import FONT_MONO
from camera_oscura.ui.widgets.segments import segmented

PROFILE_WARNING = QT_TRANSLATE_NOOP(
    "RollPanel",
    "Choose the film you really used: the profile describes how that film responds. A different "
    "profile (for example Gold 200 on a Portra roll) gives wrong colours. If you want another "
    "look, change it later in Lightroom. Other films in the next versions.")
ROLE_TAG = Qt.UserRole + 1  # etichetta a destra della riga del profilo ("estimate")
LABEL_COLUMN = 86  # colonna delle etichette
EMPTY = "––"  # voce vuota dei menu

# (campo di RollMetadata, etichetta, testo d'esempio): nell'ordine in cui si mostrano
ENVELOPE_FIELDS = (
    ("camera", QT_TRANSLATE_NOOP("RollPanel", "Camera"), QT_TRANSLATE_NOOP("RollPanel", "e.g. Canon AE-1 Program")),
    ("lens", QT_TRANSLATE_NOOP("RollPanel", "Lens"), QT_TRANSLATE_NOOP("RollPanel", "e.g. 50 mm f/1.8")),
    ("film", QT_TRANSLATE_NOOP("RollPanel", "Film"), QT_TRANSLATE_NOOP("RollPanel", "e.g. Kodak Gold 200")),
    ("iso", QT_TRANSLATE_NOOP("RollPanel", "ISO"), QT_TRANSLATE_NOOP("RollPanel", "e.g. 200")),
)
FOCAL_FIELD = ("focal_length", QT_TRANSLATE_NOOP("RollPanel", "Focal length"), QT_TRANSLATE_NOOP("RollPanel", "e.g. 50 mm"))
PLACE_FIELDS = (
    ("place", QT_TRANSLATE_NOOP("RollPanel", "Place"), QT_TRANSLATE_NOOP("RollPanel", "e.g. Venice")),
    ("coordinates", QT_TRANSLATE_NOOP("RollPanel", "Coordinates"), QT_TRANSLATE_NOOP("RollPanel", "lat, lon · optional")),
)
# I gruppi della sezione del fotogramma: ognuno è del fotogramma o del rullino, tutto intero
FRAME_GROUPS = ("date", "exposure_time", "f_number", "focal_length", "place", "coordinates")
GROUP_KEYS = {"date": ("date",), "exposure_time": ("exposure_time",), "f_number": ("f_number",),
              "focal_length": ("focal_length",), "place": ("place",), "coordinates": ("latitude", "longitude")}
# Errori della data che aspettano la fine della scelta (il gruppo perde il focus)
INCOMPLETE_DATE = ("date_incomplete", "time_incomplete", "time_without_date")
# Tempi di una reflex a pellicola (B, 2 s ... 1/1000) e diaframmi da f/1.4 a f/22 a terzi di stop
SHUTTER_SPEEDS = (BULB, "2", "1", "1/2", "1/4", "1/8", "1/15", "1/30", "1/60", "1/125", "1/250", "1/500", "1/1000")
APERTURES = (1.4, 1.6, 1.8, 2.0, 2.2, 2.5, 2.8, 3.2, 3.5, 4.0, 4.5, 5.0, 5.6, 6.3, 7.1, 8.0, 9.0, 10.0, 11.0,
             13.0, 14.0, 16.0, 18.0, 20.0, 22.0)
FIRST_YEAR = 1880  # la pellicola in rullo esiste dal 1888

# Impostazioni › General › Dates: ordine dei menu della data e orologio
DATE_ORDER_KEY = "general/date_order"
DATE_ORDERS = ("dmy", "mdy", "ymd")
CLOCK_KEY = "general/clock"
CLOCKS = ("24", "12")


def date_formats(prefs) -> tuple[str, str]:
    """(ordine della data, orologio) dalle preferenze; valori sconosciuti = quelli di partenza."""
    order, clock = prefs.value(DATE_ORDER_KEY), prefs.value(CLOCK_KEY)
    return (order if order in DATE_ORDERS else DATE_ORDERS[0]), (clock if clock in CLOCKS else CLOCKS[0])


def shutter_text(value: str) -> str:
    """"1/125", "2 s", "B"."""
    return "B" if value == BULB else (value if "/" in value else f"{value} s")


def compose_date(day, month, year, hour, minute) -> tuple[str | None, str]:
    """La data del file del rullino dai cinque menu (None = voce vuota): (data, "") oppure
    (None, codice): `date_incomplete` (giorno, mese o anno mancanti), `time_incomplete` (ore senza
    minuti o il contrario), `time_without_date`, `date_impossible` (31 febbraio). Tutto vuoto:
    (None, "")."""
    parts, clock = (day, month, year), (hour, minute)
    if all(p is None for p in parts + clock):
        return None, ""
    if any(p is None for p in parts):
        return None, "time_without_date" if all(p is None for p in parts) else "date_incomplete"
    if (hour is None) != (minute is None):
        return None, "time_incomplete"
    text = f"{year:04d}-{month:02d}-{day:02d}" + ("" if hour is None else f"T{hour:02d}:{minute:02d}")
    try:
        metadata_from_dict({"date": text}, "")
        return text, ""  # formato del file del rullino (es. "2024-06-15T14:30")
    except MetadataError:
        return None, "date_impossible"


def parse_fields(texts: dict[str, str]) -> tuple[dict, str, str]:
    """Dai testi dei campi al blocco "metadata" del file del rullino. Restituisce
    (dati, campo sbagliato, codice) — con un errore i dati sono vuoti."""
    data: dict = {}
    for key, text in texts.items():
        text = text.strip()
        if not text:
            continue
        if key == "iso":
            if not text.isdigit():
                return {}, "iso", "invalid_value"
            data["iso"] = int(text)
        elif key == "focal_length":
            number = text.lower().removesuffix("mm").strip()
            # cifre e al massimo un decimale, con il punto o la virgola: 24, 10,5, 85 mm, 4,0 mm
            if not re.fullmatch(r"\d{1,4}([.,]\d)?", number):
                return {}, "focal_length", "invalid_value"
            data["focal_length"] = float(number.replace(",", "."))
        elif key == "coordinates":
            parts = [p.strip() for p in text.replace(";", ",").split(",")]
            try:
                data["latitude"], data["longitude"] = (float(p) for p in parts)
            except ValueError:
                return {}, "coordinates", "invalid_value"
        else:
            data[key] = text
    try:
        metadata_from_dict(data, "")
    except MetadataError as error:
        field = error.detail.split(" ")[0].split(":")[0]
        field = "coordinates" if field in ("latitude", "longitude") else field
        return {}, field, error.code
    return data, "", ""


def _keep_place(widget: QWidget) -> None:
    """Nascosto, il widget tiene il suo spazio (nulla si sposta cambiando modalità)."""
    policy = widget.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    widget.setSizePolicy(policy)


class ProfileDelegate(QStyledItemDelegate):
    """La riga del profilo: il nome a sinistra (fondo, bordo e
    selezione dal foglio di stile), l'etichetta "estimate" a destra nel colore degli avvisi,
    con il bordo sottile."""

    warn = "#d8a23a"  # lo cambia RollPanel.set_colors con il colore del tema

    def paint(self, p: QPainter, option, index) -> None:
        super().paint(p, option, index)
        tag = index.data(ROLE_TAG)
        if not tag:
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        font = QFont(FONT_MONO)
        font.setPixelSize(10)
        font.setWeight(QFont.Medium)
        p.setFont(font)
        metrics = p.fontMetrics()
        width, height = metrics.horizontalAdvance(tag) + 8, metrics.height() + 2
        box = QRect(option.rect.right() - 12 - width, option.rect.center().y() - height // 2, width, height)
        p.setPen(QPen(QColor(self.warn), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(box, 3, 3)
        p.drawText(box, Qt.AlignCenter, tag)
        p.restore()


class RollPanel(QWidget):
    metadataEdited = Signal(dict)
    frameMetadataEdited = Signal(dict, str)  # dati propri del fotogramma, gruppo cambiato
    profileChosen = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("rollPanel")
        col = QVBoxLayout(self)
        col.setContentsMargins(16, 4, 16, 14)
        col.setSpacing(6)
        self._saved: dict = {}  # il blocco "metadata" del rullino com'è salvato
        self._own: dict = {}  # i dati propri del fotogramma mostrato
        self._label: str | None = None  # etichetta del fotogramma (None = nessun fotogramma)
        self._editable = True
        self._order, self._clock = DATE_ORDERS[0], CLOCKS[0]
        self.edits: dict[str, QLineEdit] = {}
        self.errors: dict[str, QLabel] = {}
        self.tags: dict[str, QLabel] = {}
        self.clears: dict[str, QToolButton] = {}
        self.slots: dict[str, QStackedWidget] = {}

        # "Busta del rullino": i campi come righe da compilare, etichetta a sinistra
        col.addWidget(card_title(self.tr("Roll envelope"), info_button(self.tr(
            "The same for the whole roll. Written in the metadata of the exported files (EXIF and "
            "XMP), never as the make or model of a digital camera."))))
        col.addLayout(self._form(ENVELOPE_FIELDS))
        self._frame_section(col)
        col.addSpacing(8)

        col.addWidget(card_title(self.tr("Film profile"), info_button(self.tr(PROFILE_WARNING))))
        self.profiles = QListWidget()
        self.profiles.setObjectName("profileList")
        self.profiles.setAccessibleName(self.tr("Film profile"))
        self.profile_delegate = ProfileDelegate(self.profiles)
        self.profiles.setItemDelegate(self.profile_delegate)
        estimate = self.tr("estimate")
        for profile in builtin_profiles().values():
            item = QListWidgetItem(profile.name)
            item.setData(Qt.UserRole, profile.id)
            if not profile.calibrated:
                item.setData(ROLE_TAG, estimate)
                item.setData(Qt.AccessibleTextRole, f"{profile.name}, {estimate}")
            item.setToolTip(self.tr("{0} ({1})").format(profile.name, profile.process) + (
                "" if profile.calibrated else "\n" + self.tr("An estimate: not yet calibrated on a grey card.")))
            self.profiles.addItem(item)
        self.profiles.setFixedHeight(42 * self.profiles.count() + 6)  # tutte le righe, senza barra
        self.profiles.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Clic o frecce: la riga evidenziata è sempre il profilo in uso (con la conferma della
        # pagina; con Annulla torna indietro), anche quando si cambia con le frecce.
        self.profiles.currentItemChanged.connect(self._profile_clicked)
        col.addWidget(self.profiles)
        col.addStretch(1)
        self._show_frame_data()

    def _form(self, fields) -> QGridLayout:
        """Righe da compilare: etichetta a sinistra in basso, riga
        sottolineata, errore sotto il suo campo."""
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        grid.setColumnMinimumWidth(0, LABEL_COLUMN)
        grid.setColumnStretch(1, 1)
        for row, (key, label, example) in enumerate(fields):
            title = QLabel(self.tr(label))
            title.setObjectName("fieldLabel")
            edit = QLineEdit()
            edit.setObjectName("lineField")
            edit.setPlaceholderText(self.tr(example))
            edit.setAccessibleName(self.tr(label))
            error = QLabel()
            error.setObjectName("fieldError")
            error.setWordWrap(True)
            error.hide()
            self.edits[key], self.errors[key] = edit, error
            grid.addWidget(title, 2 * row, 0, Qt.AlignBottom)
            edit.editingFinished.connect(self._finished)
            grid.addWidget(edit, 2 * row, 1)
            grid.addWidget(error, 2 * row + 1, 0, 1, 2)
        return grid

    # ------------------------------------------------------------------ sezione del fotogramma
    def _frame_section(self, col: QVBoxLayout) -> None:
        self.frame_title = card_title(self.tr("Frame"))
        self.frame_note = QLabel(self.tr("its own or the roll's"))  # piccolo, accanto al titolo
        self.frame_note.setObjectName("hint")
        _keep_place(self.frame_note)
        self.frame_title.layout().insertWidget(1, self.frame_note, 0, Qt.AlignVCenter)
        col.addWidget(self.frame_title)
        scope, self.scope = segmented([self.tr("This frame"), self.tr("Whole roll")], self)
        self.scope.button(0).setToolTip(self.tr("The values below are of this frame; empty ones come from the roll."))
        self.scope.button(1).setToolTip(self.tr(
            "The values below are of the whole roll: every frame without its own value uses them."))
        self.scope.idClicked.connect(lambda _i: self._show_frame_data())
        col.addWidget(scope, 0, Qt.AlignLeft)

        def combo(name: str, group: str, width: int, letters: int) -> QComboBox:
            box = QComboBox()
            box.setObjectName("dateField")
            box.setAccessibleName(name)
            box.setMinimumWidth(width)
            # larghezza da un numero di caratteri, non dalla voce scritta: in corsivo (valore del
            # rullino) i menu cambiavano misura passando da "This frame" a "Whole roll"
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(letters)
            box.activated.connect(lambda _i: self._group_changed(group))
            return box

        self.day = combo(self.tr("Day"), "date", 50, 2)
        self.month = combo(self.tr("Month"), "date", 50, 2)
        self.year = combo(self.tr("Year"), "date", 68, 4)
        self.hour = combo(self.tr("Hours"), "date", 64, 5)
        self.minute = combo(self.tr("Minutes"), "date", 54, 2)
        self.shutter = combo(self.tr("Shutter speed"), "exposure_time", 96, 6)
        self.aperture = combo(self.tr("Aperture"), "f_number", 84, 5)
        for box, values in ((self.day, range(1, 32)), (self.month, range(1, 13)), (self.minute, range(60))):
            box.addItem(EMPTY, None)
            for value in values:
                box.addItem(f"{value:02d}" if box is self.minute else str(value), value)
        self.year.addItem(EMPTY, None)
        for value in range(Date.today().year + 1, FIRST_YEAR - 1, -1):  # le più recenti in alto
            self.year.addItem(str(value), value)
        self.shutter.addItem(EMPTY, None)
        for value in SHUTTER_SPEEDS:
            self.shutter.addItem(shutter_text(value), value)
        self.shutter.setItemData(1, self.tr("Bulb: the time is not written to the files"), Qt.ToolTipRole)
        self.aperture.addItem(EMPTY, None)
        for value in APERTURES:
            self.aperture.addItem(f"f/{value:g}", value)
        self._fill_hours()

        self.date_row = QHBoxLayout()
        self.date_row.setSpacing(4)
        self._order_date()
        time_row = QHBoxLayout()
        time_row.setSpacing(4)
        time_row.addWidget(self.hour)
        colon = QLabel(":")
        colon.setObjectName("fieldLabel")
        time_row.addWidget(colon)
        time_row.addWidget(self.minute)
        time_row.addStretch(1)

        # Etichetta sopra i comandi, così la sezione entra anche
        # nel pannello alla larghezza minima (260 px); "ROLL" o × accanto all'etichetta
        date_box = QVBoxLayout()
        date_box.setSpacing(3)
        date_box.addLayout(self.date_row)
        time_caption = QLabel(self.tr("Time"))
        time_caption.setObjectName("fieldLabel")
        date_box.addWidget(time_caption)
        date_box.addLayout(time_row)
        col.addLayout(self._group("date", self.tr("Date"), date_box))
        col.addLayout(self._group("exposure_time", self.tr("Shutter speed"), self.shutter))
        col.addLayout(self._group("f_number", self.tr("Aperture"), self.aperture))
        for key, label, example in (FOCAL_FIELD, *PLACE_FIELDS):
            edit = QLineEdit()
            edit.setObjectName("lineField")
            edit.setPlaceholderText(self.tr(example))
            edit.setAccessibleName(self.tr(label))
            edit.editingFinished.connect(lambda k=key: self._group_changed(k))
            self.edits[key] = edit
            col.addLayout(self._group(key, self.tr(label), edit))

        legend = QHBoxLayout()
        legend.setContentsMargins(0, 4, 0, 0)
        legend.setSpacing(8)  # entra anche a 260 px
        for mark_text, name, text in ((self.tr("ROLL"), "rollTag", self.tr("from the roll")),
                                      ("×", "ownMark", self.tr("of this frame"))):
            mark = QLabel(mark_text)
            mark.setObjectName(name)
            words = QLabel(text)
            words.setObjectName("hint")
            legend.addWidget(mark)
            legend.addWidget(words)
        legend.addStretch(1)
        self.legend = QWidget()
        self.legend.setLayout(legend)
        _keep_place(self.legend)
        col.addWidget(self.legend)
        # Due suggerimenti (fotogramma / rullino) uno sopra l'altro: l'altezza è quella del più
        # lungo, così cambiando modalità nulla si sposta sotto
        self.frame_hint = QLabel(self.tr(
            "Choose or write a value to make it this frame's; × goes back to the roll's. Empty fields "
            "are not written to the files."))
        self.roll_hint = QLabel(self.tr(
            "The values of the whole roll, for every frame without its own. Empty fields are not "
            "written to the files."))
        hints = QWidget()
        self.hints = QStackedLayout(hints)
        for hint in (self.frame_hint, self.roll_hint):
            hint.setObjectName("hint")
            hint.setWordWrap(True)
            self.hints.addWidget(hint)
        col.addWidget(hints)
        self._date_pending = False  # data a metà: l'errore aspetta l'uscita dal gruppo
        QApplication.instance().focusChanged.connect(self._focus_moved)

    def _group(self, group: str, caption: str, content) -> QVBoxLayout:
        """Un gruppo della sezione: etichetta con "ROLL" (valore del rullino) o × (torna al
        rullino), i comandi sotto, l'errore sotto i comandi."""
        box = QVBoxLayout()
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(6)
        title = QLabel(caption)
        title.setObjectName("fieldLabel")
        head.addWidget(title)
        tag = QLabel(self.tr("ROLL"))
        tag.setObjectName("rollTag")
        tag.setToolTip(self.tr("From the roll: choose or write a value to give this frame its own."))
        button = QToolButton()
        button.setObjectName("removeButton")
        button.setText("×")
        button.setToolTip(self.tr("Back to the roll's value"))
        button.setAccessibleName(self.tr("Back to the roll's value"))
        button.clicked.connect(lambda: self._clear_group(group))
        self.tags[group], self.clears[group] = tag, button
        # "ROLL", × o niente nello STESSO posto, alto e largo quanto il più grande: cambiando
        # modalità le righe non si alzano né si abbassano
        slot = QStackedWidget()
        slot.addWidget(QWidget())
        slot.addWidget(tag)
        slot.addWidget(button)
        slot.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.slots[group] = slot
        head.addWidget(slot)
        head.addStretch(1)
        box.addLayout(head)
        if isinstance(content, QVBoxLayout):
            box.addLayout(content)
        else:
            box.addWidget(content, 0, Qt.AlignLeft if isinstance(content, QComboBox) else Qt.Alignment())
        error = QLabel()
        error.setObjectName("fieldError")
        error.setWordWrap(True)
        error.hide()
        self.errors[group] = error
        box.addWidget(error)
        return box

    def _fill_hours(self) -> None:
        current = self.hour.currentData()
        self.hour.clear()
        self.hour.addItem(EMPTY, None)
        for value in range(24):
            self.hour.addItem(f"{value % 12 or 12} {'AM' if value < 12 else 'PM'}" if self._clock == "12"
                              else f"{value:02d}", value)
        self.hour.setCurrentIndex(max(self.hour.findData(current), 0))

    def _order_date(self) -> None:
        while self.date_row.count():
            self.date_row.takeAt(0)
        boxes = {"d": self.day, "m": self.month, "y": self.year}
        for letter in self._order:
            self.date_row.addWidget(boxes[letter])
        self.date_row.addStretch(1)

    def set_formats(self, order: str, clock: str) -> None:
        """Ordine dei menu della data e orologio (Impostazioni › General › Dates)."""
        if (order, clock) == (self._order, self._clock):
            return
        self._order, self._clock = order, clock
        self._order_date()
        self._fill_hours()

    def _select(self, box: QComboBox, value) -> None:
        """Mostra il valore; uno che il menu non ha (1/320, f/1.2 o un anno prima del 1880 da un
        file del rullino) si aggiunge in fondo."""
        index = box.findData(value)
        if index < 0 and value is not None:
            text = shutter_text(value) if box is self.shutter else f"f/{value:g}" if box is self.aperture else str(value)
            box.addItem(text, value)
            index = box.count() - 1
        box.setCurrentIndex(max(index, 0))

    @property
    def roll_scope(self) -> bool:
        """True: la sezione mostra e cambia i valori del rullino ("Whole roll", o nessun fotogramma)."""
        return self._label is None or self.scope.checkedId() == 1

    def _show_frame_data(self) -> None:
        """Ridisegna la sezione: valori, grigio corsivo con "ROLL" o ×, titolo, suggerimento."""
        roll_scope = self.roll_scope
        self.frame_title.title.setText(self.tr("Whole roll") if roll_scope
                                       else self.tr("Frame {0}").format(self._label))
        self.frame_note.setVisible(not roll_scope)
        self.scope.button(0).setEnabled(self._label is not None)
        self.legend.setVisible(not roll_scope)
        self.hints.setCurrentWidget(self.roll_hint if roll_scope else self.frame_hint)
        values = dict(self._saved) if roll_scope else {**self._saved, **self._own}
        stamp = values.get("date")
        day = month = year = hour = minute = None
        if stamp:
            year, month, day = int(stamp[:4]), int(stamp[5:7]), int(stamp[8:10])
            if "T" in stamp:
                hour, minute = int(stamp[11:13]), int(stamp[14:16])
        for box, value in ((self.day, day), (self.month, month), (self.year, year), (self.hour, hour),
                           (self.minute, minute), (self.shutter, values.get("exposure_time")),
                           (self.aperture, values.get("f_number"))):
            self._select(box, value)
            box.setEnabled(self._editable)
        focal = values.get("focal_length")
        self.edits["focal_length"].setText("" if focal is None else f"{round(focal, 1):g} mm")
        lat, lon = values.get("latitude"), values.get("longitude")
        self.edits["place"].setText(values.get("place") or "")
        self.edits["coordinates"].setText(f"{lat}, {lon}" if lat is not None and lon is not None else "")
        for group in FRAME_GROUPS:
            keys = GROUP_KEYS[group]
            inherited = not roll_scope and not any(k in self._own for k in keys)
            show_tag = inherited and any(values.get(k) is not None for k in keys)
            show_clear = not roll_scope and not inherited and self._editable
            self.slots[group].setCurrentIndex(1 if show_tag else 2 if show_clear else 0)
            for widget in self._group_widgets(group):
                if widget.property("inherited") != inherited:  # grigio corsivo dal foglio di stile
                    widget.setProperty("inherited", inherited)
                    widget.style().unpolish(widget)
                    widget.style().polish(widget)
            self.errors[group].hide()
        self._date_pending = False
        for key in ("focal_length", "place", "coordinates"):
            self.edits[key].setEnabled(self._editable)
            self.edits[key].setModified(False)

    def _group_widgets(self, group: str) -> list[QWidget]:
        return {"date": [self.day, self.month, self.year, self.hour, self.minute],
                "exposure_time": [self.shutter], "f_number": [self.aperture],
                "focal_length": [self.edits["focal_length"]], "place": [self.edits["place"]], "coordinates": [self.edits["coordinates"]]}[group]

    def _group_value(self, group: str) -> tuple[dict | None, str]:
        """Il valore del gruppo dai suoi comandi: ({campo: valore}, "") — {} se vuoto — oppure
        (None, codice d'errore)."""
        if group == "date":
            date, code = compose_date(*(b.currentData() for b in (self.day, self.month, self.year,
                                                                   self.hour, self.minute)))
            return (None, code) if code else ({"date": date} if date else {}, "")
        if group in ("exposure_time", "f_number"):
            value = (self.shutter if group == "exposure_time" else self.aperture).currentData()
            return ({} if value is None else {group: value}), ""
        data, field, code = parse_fields({group: self.edits[group].text()})
        return (None, code) if field else (data, "")

    def _group_changed(self, group: str) -> None:
        values, code = self._group_value(group)
        error = self.errors[group]
        if values is None and group == "date" and code in INCOMPLETE_DATE and self._choosing_date():
            self._date_pending = True  # si sta ancora scegliendo: l'errore all'uscita dal gruppo
            error.hide()
            return
        self._date_pending = False
        if values is not None:
            error.hide()  # valore valido (anche se uguale a quello salvato): via l'errore di prima
        if values is None:
            messages = {
                "date_incomplete": self.tr("Choose the day, the month and the year (or none of them)."),
                "time_incomplete": self.tr("Choose the hours and the minutes (or neither)."),
                "time_without_date": self.tr("A time needs a date: choose the day, the month and the year."),
                "date_impossible": self.tr("This day does not exist in that month."),
            }
            text = (self.tr("Two numbers, latitude and longitude: e.g. 44.80, 10.33.") if group == "coordinates"
                    else self.tr("Millimetres from {0:g} to {1:g}, at most one decimal, e.g. 50 or 24.5.").format(*FOCAL_LENGTH_RANGE)
                    if group == "focal_length"
                    else messages.get(code, self.tr("Not valid ({0}).").format(code)))
            error.setText(text)
            error.show()
            return
        keys = GROUP_KEYS[group]
        if self.roll_scope:
            roll = {k: v for k, v in self._saved.items() if k not in keys}
            roll.update(values)
            if roll == self._saved:
                return  # nulla cambiato: nessun ridisegno (una data a metà in un altro gruppo resta)
            self._saved = roll
            self.metadataEdited.emit(dict(roll))
        else:
            own = {k: v for k, v in self._own.items() if k not in keys}
            # Uscire da un campo del rullino senza cambiarlo non lo fa diventare del fotogramma
            same_as_roll = values == {k: self._saved[k] for k in keys if self._saved.get(k) is not None}
            inherited = not any(k in self._own for k in keys)
            if not (inherited and same_as_roll):
                own.update(values)
            if own == self._own:
                return  # nulla cambiato (es. uscendo da "Place" senza scrivere): nessun ridisegno
            self._own = own
            self.frameMetadataEdited.emit(dict(own), group)
        self._show_frame_data()

    def _choosing_date(self) -> bool:
        """Il focus è ancora su un menu della data (o sul suo elenco aperto)?"""
        focus = QApplication.focusWidget()
        boxes = self._group_widgets("date")
        return any(box.view().isVisible() for box in boxes) or (
            focus is not None and any(box is focus or box.isAncestorOf(focus) for box in boxes))

    def _focus_moved(self, _old, _new) -> None:
        """Uscita dal gruppo della data con una data a metà: ora l'errore."""
        if self._date_pending and not self._choosing_date():
            self._group_changed("date")

    def _clear_group(self, group: str) -> None:
        """La ×: il gruppo torna al valore del rullino."""
        own = {k: v for k, v in self._own.items() if k not in GROUP_KEYS[group]}
        if own != self._own:
            self._own = own
            self.frameMetadataEdited.emit(dict(own), group)
        self._show_frame_data()

    # ------------------------------------------------------------------ dati
    def set_colors(self, colors: dict[str, str]) -> None:
        self.profile_delegate.warn = colors["warn"]
        self.profiles.viewport().update()

    def set_roll(self, metadata: dict, film_profile: str, editable: bool = True,
                 frame_label: str | None = None, own: dict | None = None) -> None:
        """Mostra i dati di un rullino (blocco "metadata" del file del rullino) e, se c'è, quelli
        propri del fotogramma `frame_label` (None = nessun fotogramma: la sezione è del rullino).
        La scelta "This frame | Whole roll" resta quella dell'utente cambiando fotogramma."""
        self._saved = dict(metadata)
        self._own = dict(own or {})
        self._label = frame_label
        self._editable = editable
        for key, _label, _example in ENVELOPE_FIELDS:
            value = metadata.get(key)
            self.edits[key].setText("" if value is None else str(value))
            self.edits[key].setEnabled(editable)
            self.errors[key].hide()
        self._show_frame_data()
        self.select_profile(film_profile)
        self.profiles.setEnabled(editable)

    def select_profile(self, film_profile: str) -> None:
        for row in range(self.profiles.count()):
            item = self.profiles.item(row)
            if item.data(Qt.UserRole) == film_profile:
                self.profiles.blockSignals(True)
                self.profiles.setCurrentItem(item)
                self.profiles.blockSignals(False)

    def commit(self) -> None:
        """Salva un campo ancora in modifica (alla chiusura della finestra)."""
        for key, edit in self.edits.items():
            if edit.hasFocus() or edit.isModified():
                if key in GROUP_KEYS:
                    self._group_changed(key)
                else:
                    self._finished()

    def _finished(self) -> None:
        """Un campo della busta (del rullino) finito di scrivere."""
        keys = [key for key, _label, _example in ENVELOPE_FIELDS]
        data, field, code = parse_fields({k: self.edits[k].text() for k in keys})
        for key in keys:
            self.errors[key].setVisible(key == field)
        if field:
            messages = {"iso": self.tr("A whole number from 1 to 65535.")}
            self.errors[field].setText(messages.get(field, self.tr("Not valid ({0}).").format(code)))
            return
        roll = {k: v for k, v in self._saved.items() if k not in keys}
        roll.update(data)
        if roll != self._saved:
            self._saved = roll
            self.metadataEdited.emit(dict(roll))

    def _profile_clicked(self, item: QListWidgetItem | None, _previous=None) -> None:
        """Con il mouse Qt cambia la riga corrente durante la pressione e la SELEZIONA dopo: se
        la conferma (con Annulla) rimetteva il profilo in uso subito, la selezione del clic
        arrivava dopo e restava evidenziata la riga cliccata).
        Il segnale parte quando il clic è finito."""
        if item is not None:
            profile = item.data(Qt.UserRole)
            QTimer.singleShot(0, self, lambda: self.profileChosen.emit(profile))  # legato al pannello
