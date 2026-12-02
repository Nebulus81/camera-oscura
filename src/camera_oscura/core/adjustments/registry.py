"""Il registro delle regolazioni: l'elenco da cui l'interfaccia genera i cursori.

L'idea in parole semplici
-------------------------
Ogni regolazione è un MODULO: un pezzo di codice che riceve l'immagine e i
valori dei suoi cursori e restituisce l'immagine modificata. Un modulo può
avere uno o più cursori (PARAMETRI): per esempio il modulo "Bilanciamento del
bianco" ha due cursori, Temperatura e Tinta, perché lavorano insieme.

Ogni parametro dice tutto quello che serve per disegnare il suo cursore:
nome tecnico (id), etichetta, minimo, massimo, valore di partenza (default),
passo, unità di misura, una breve spiegazione (per i pallini ⓘ).

Ogni modulo dice in quale PANNELLO va (es. "basic" = pannello Base) e in che
ORDINE viene applicato: l'ordine conta, come in Lightroom (prima il
bilanciamento del bianco, poi l'esposizione, poi i toni, poi i colori).

Aggiungere una regolazione in futuro (es. chiarezza) = scrivere un nuovo
modulo e registrarlo: l'interfaccia lo mostrerà da sola.

Le impostazioni di una foto sono un semplice dizionario {id parametro: valore},
per esempio {"exposure": 0.5, "contrast": 20}. I parametri non indicati
restano al valore di partenza.

Le regole di scrittura
---------------------------------
Accanto alla funzione per i pixel, ogni modulo dichiara come DATO dove va a finire:

- la FASE (`stage`):
    "conversion"  = fa parte della conversione del negativo: sempre nei pixel,
                    anche nel DNG (es. il bilanciamento canali);
    "development" = sviluppo: nei pixel per JPEG, TIFF e anteprima, ma nel DNG
                    diventa un METADATO e i pixel restano quelli della conversione
                    (così in Lightroom il cursore resta modificabile come su un RAW).
- per ogni cursore di sviluppo, il CAMPO XMP in cui si scrive nel DNG
  (`xmp`, es. "crs:Exposure2012"), con lo stesso numero e la stessa direzione,
  e come si scrive quel numero (`xmp_format`: "+20",
  "+0.50", "6500"). Nomi e formati sono quelli dell'XMP salvato da Lightroom
  (verificati in Lightroom).

Quale fase va nei pixel e quale nei metadati, per ogni destinazione (DNG, JPEG...),
è una tabella in core/render.py. Il registro controlla che le regole siano
complete: un cursore di sviluppo senza campo XMP non si può registrare.

Le etichette e le spiegazioni sono in inglese: sono il testo di partenza che
l'interfaccia tradurrà (italiano e altre lingue) con i file di traduzione Qt.
Gli errori sono codici, come nei profili pellicola.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

import numpy as np

from camera_oscura.core.errors import CodedError

# Pannelli dell'interfaccia (lato destro dello Sviluppo), in ordine dall'alto, con il titolo
# (inglese, da tradurre): l'interfaccia li genera da qui
PANEL_CHANNEL_BALANCE = "channel_balance"
PANEL_BASIC = "basic"
PANEL_EFFECTS = "effects"  # SOLO la grana
PANEL_LABELS = {PANEL_CHANNEL_BALANCE: "Channel balance", PANEL_BASIC: "Basic", PANEL_EFFECTS: "Effects"}

# Fasi: dove finisce un modulo (vedi sopra e la tabella in core/render.py)
STAGE_CONVERSION = "conversion"  # sempre nei pixel
STAGE_DEVELOPMENT = "development"  # pixel per JPEG/TIFF/anteprima, metadati nel DNG
STAGES = (STAGE_CONVERSION, STAGE_DEVELOPMENT)  # in quest'ordine si applicano

# Codici di errore (tradotti dall'interfaccia)
ERR_UNKNOWN_PARAMETER = "unknown_parameter"  # un id che nessun modulo conosce
ERR_INVALID_VALUE = "invalid_value"  # non è un numero, o è fuori intervallo
ERR_DUPLICATE_ID = "duplicate_id"  # due moduli, due parametri o due campi XMP uguali
ERR_INVALID_RULE = "invalid_rule"  # fase sconosciuta, o campo XMP mancante / di troppo
ERR_STAGE_ORDER = "stage_order"  # un modulo di conversione dopo uno di sviluppo

# Come si scrive il numero di un cursore nel suo campo XMP: è un DATO del
# cursore, così core/export/xmp.py non deve conoscere i cursori uno per uno.
# Formati copiati da come li scrive Lightroom Classic:
XMP_INTEGER = "integer"  # intero senza segno, es. crs:Temperature="6500"
XMP_SIGNED_INTEGER = "signed_integer"  # intero con il segno se positivo: "+20", "-15", "0"
XMP_SIGNED_2_DECIMALS = "signed_2_decimals"  # due decimali con il segno: "+0.50", "-1.25", "0.00"
# Per i campi della geometria (core/geometry/framing.py), non per i cursori:
XMP_REAL = "real"  # numero con sei decimali, es. crs:CropTop="0.041667", crs:CropAngle="-1.250000"
XMP_BOOLEAN = "boolean"  # "True" / "False", es. crs:HasCrop
XMP_FORMATS = (XMP_INTEGER, XMP_SIGNED_INTEGER, XMP_SIGNED_2_DECIMALS, XMP_REAL, XMP_BOOLEAN)


class AdjustmentError(CodedError):
    """Impostazioni non valide. `code` è uno dei codici ERR_*, `detail` dice dove."""


@dataclass(frozen=True)
class Parameter:
    """Un cursore: tutto quello che serve all'interfaccia per disegnarlo."""

    id: str  # nome tecnico unico, usato nei file delle impostazioni
    label: str  # etichetta (inglese, da tradurre)
    minimum: float
    maximum: float
    default: float = 0.0
    step: float = 1.0  # di quanto si muove il cursore con le frecce
    unit: str = ""  # es. "EV" per l'esposizione; vuoto = nessuna unità
    help: str = ""  # spiegazione breve per il pallino ⓘ e il tooltip
    # Campo XMP del DNG per i cursori di sviluppo (es. "crs:Exposure2012");
    # vuoto per quelli di conversione, che restano nei pixel.
    xmp: str = ""
    # Come si scrive il numero nel campo XMP (uno degli XMP_*). Il più comune per i
    # cursori di Lightroom è l'intero con il segno (contrasto, luci, ombre...).
    xmp_format: str = XMP_SIGNED_INTEGER

    def __post_init__(self) -> None:
        if not self.minimum <= self.default <= self.maximum:
            raise ValueError(f"Default fuori intervallo nel parametro {self.id}")
        if self.step <= 0:
            raise ValueError(f"Il passo deve essere positivo nel parametro {self.id}")


# La funzione di un modulo: (immagine, valori dei suoi parametri) -> immagine.
# L'immagine è ProPhoto RGB lineare, float32, altezza x larghezza x 3.
# La funzione può modificare l'immagine ricevuta (la catena ne fa già una copia).
ApplyFunction = Callable[[np.ndarray, Mapping[str, float]], np.ndarray]

# Dove sta l'immagine ricevuta dentro quella intera: (prima riga, righe totali). Serve ai
# moduli che non lavorano pixel per pixel (la grana) quando l'anteprima si sviluppa a strisce
# (ui/develop/preview_job.py). None = l'immagine è intera.
Region = tuple[int, int]


@dataclass(frozen=True)
class Module:
    """Una regolazione: uno o più cursori che lavorano insieme."""

    id: str
    label: str  # titolo della sezione nel pannello (inglese, da tradurre)
    panel: str  # uno dei PANEL_*
    stage: str  # STAGE_CONVERSION o STAGE_DEVELOPMENT
    order: int  # ordine di applicazione: numeri più bassi prima
    parameters: tuple[Parameter, ...]
    apply: ApplyFunction = field(compare=False)
    # Vero se il risultato di un pixel dipende dalla sua posizione nell'immagine intera: la
    # funzione riceve allora anche `region` (terzo argomento, Region o None).
    uses_region: bool = False

    def defaults(self) -> dict[str, float]:
        return {p.id: p.default for p in self.parameters}

    def is_neutral(self, values: Mapping[str, float]) -> bool:
        """Vero se tutti i cursori sono al valore di partenza: il modulo non
        cambierebbe nulla e si può saltare (più veloce)."""
        return all(values[p.id] == p.default for p in self.parameters)


class Registry:
    """L'elenco dei moduli registrati."""

    def __init__(self) -> None:
        self._modules: dict[str, Module] = {}
        self._parameters: dict[str, Parameter] = {}

    def register(self, module: Module) -> Module:
        """Aggiunge un modulo, dopo aver controllato che le sue regole siano complete."""
        if module.id in self._modules:
            raise AdjustmentError(ERR_DUPLICATE_ID, module.id)
        for parameter in module.parameters:
            if parameter.id in self._parameters:
                raise AdjustmentError(ERR_DUPLICATE_ID, parameter.id)
        self._check_rules(module)
        self._modules[module.id] = module
        for parameter in module.parameters:
            self._parameters[parameter.id] = parameter
        return module

    def _check_rules(self, module: Module) -> None:
        """Le regole di scrittura: fase nota, campi XMP solo (e sempre) per lo
        sviluppo, nessun campo XMP doppio, la conversione prima dello sviluppo."""
        if module.stage not in STAGES:
            raise AdjustmentError(ERR_INVALID_RULE, f"{module.id}: stage {module.stage!r}")
        development = module.stage == STAGE_DEVELOPMENT
        used = {p.xmp for p in self._parameters.values() if p.xmp}
        for parameter in module.parameters:
            if development and not parameter.xmp:
                raise AdjustmentError(ERR_INVALID_RULE, f"{parameter.id}: manca il campo XMP")
            if not development and parameter.xmp:
                raise AdjustmentError(
                    ERR_INVALID_RULE, f"{parameter.id}: la conversione non va nei metadati")
            if parameter.xmp and parameter.xmp_format not in XMP_FORMATS:
                raise AdjustmentError(
                    ERR_INVALID_RULE, f"{parameter.id}: formato XMP {parameter.xmp_format!r}")
            if parameter.xmp and parameter.xmp in used:
                raise AdjustmentError(ERR_DUPLICATE_ID, parameter.xmp)
            used.add(parameter.xmp)
        # Nel DNG la conversione è nei pixel e lo sviluppo viene dopo (in Lightroom):
        # per avere lo stesso risultato nel JPEG, anche qui la conversione va prima.
        for other in self._modules.values():
            first, second = (other, module) if development else (module, other)
            if (first.stage, second.stage) == (STAGE_CONVERSION, STAGE_DEVELOPMENT) \
                    and first.order >= second.order:
                raise AdjustmentError(ERR_STAGE_ORDER, f"{first.id} / {second.id}")

    def modules(self, panel: str | None = None, stage: str | None = None) -> list[Module]:
        """I moduli in ordine di applicazione (anche l'ordine dei cursori a
        schermo); con `panel` e/o `stage`, solo quelli di quel pannello o fase."""
        found = sorted(self._modules.values(), key=lambda m: m.order)
        return [
            m for m in found
            if (panel is None or m.panel == panel) and (stage is None or m.stage == stage)
        ]

    def parameter(self, parameter_id: str) -> Parameter:
        if parameter_id not in self._parameters:
            raise AdjustmentError(ERR_UNKNOWN_PARAMETER, parameter_id)
        return self._parameters[parameter_id]

    def defaults(self) -> dict[str, float]:
        """Le impostazioni di partenza: tutti i cursori al default."""
        values: dict[str, float] = {}
        for module in self.modules():
            values.update(module.defaults())
        return values

    def check(self, settings: Mapping[str, float]) -> dict[str, float]:
        """Controlla le impostazioni e le completa con i default.

        Errore se c'è un id sconosciuto, un valore che non è un numero o un
        valore fuori intervallo (l'interfaccia non li produce mai: arrivano
        solo da file modificati a mano o rovinati).
        """
        values = self.defaults()
        for key, value in settings.items():
            parameter = self.parameter(key)
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not math.isfinite(value)
            ):
                raise AdjustmentError(ERR_INVALID_VALUE, key)
            if not parameter.minimum <= value <= parameter.maximum:
                raise AdjustmentError(
                    ERR_INVALID_VALUE, f"{key} ({parameter.minimum}..{parameter.maximum})"
                )
            values[key] = float(value)
        return values

    def apply(
        self, image: np.ndarray, settings: Mapping[str, float], stage: str | None = None,
        region: Region | None = None,
    ) -> np.ndarray:
        """Applica le regolazioni, in ordine, a una COPIA dell'immagine.

        Senza `stage` le applica tutte (conversione e sviluppo); con `stage` solo
        quelle di quella fase (lo usa core/render.py). L'immagine di ingresso non
        viene mai modificata (modifiche non distruttive). I moduli con i cursori a
        zero vengono saltati: con le impostazioni di partenza l'uscita è identica
        all'ingresso. `region`: l'immagine è una striscia di una più grande (Region).
        """
        values = self.check(settings)
        result = np.array(image, dtype=np.float32, copy=True)
        for module in self.modules(stage=stage):
            own = {p.id: values[p.id] for p in module.parameters}
            if not module.is_neutral(own):
                if module.uses_region:
                    result = module.apply(result, own, region)
                else:
                    result = module.apply(result, own)
        return result

    def xmp_values(self, settings: Mapping[str, float]) -> dict[str, float]:
        """I cursori di sviluppo come campi XMP per il DNG: {campo: valore}.

        Ci sono tutti, anche quelli al valore di partenza: così Lightroom non
        applica valori suoi. Il valore è lo stesso numero del cursore."""
        values = self.check(settings)
        return {
            p.xmp: values[p.id]
            for module in self.modules(stage=STAGE_DEVELOPMENT)
            for p in module.parameters
        }

    def xmp_format(self, xmp_field: str) -> str:
        """Il formato (uno degli XMP_*) del campo XMP di un cursore di sviluppo,
        es. "crs:Exposure2012" -> XMP_SIGNED_2_DECIMALS. Errore se nessun cursore lo usa."""
        for p in self._parameters.values():
            if p.xmp and p.xmp == xmp_field:
                return p.xmp_format
        raise AdjustmentError(ERR_UNKNOWN_PARAMETER, xmp_field)


# Il registro dell'app: i moduli inclusi si registrano qui quando il pacchetto
# camera_oscura.core.adjustments viene importato.
REGISTRY = Registry()
