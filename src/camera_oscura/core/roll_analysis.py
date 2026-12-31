"""Analisi del rullino: livelli di nero e bianco comuni a tutti i fotogrammi.

Il problema in parole semplici
------------------------------
Con i livelli automatici di ogni fotogramma (inversion.auto_levels) ogni foto viene
"neutralizzata" per conto suo: il pixel più scuro diventa nero e il più chiaro bianco,
canale per canale. Così un fotogramma quasi tutto cielo azzurro vede il cielo spinto
verso il grigio, una striscia estranea nel ritaglio cambia tutti i colori, e lo stesso
negativo può uscire diverso in due scansioni.

Ma i fotogrammi di un rullino sono la STESSA pellicola, sviluppata insieme: un grigio
della scena dà le stesse densità in qualunque fotogramma. Quindi i livelli si possono
ricavare da tutto il rullino e usare uguali per tutti: i colori veri della scena restano
(cielo azzurro, luce calda del tramonto) e le differenze di esposizione tra i fotogrammi
restano anche loro, come in un RAW (
si correggono poi con l'esposizione, in Lightroom o nell'app).

Unità della base
----------------
Le densità si misurano sul negativo diviso per la base della SUA sessione (densità 0 =
pellicola non esposta). Così sessioni con luce, obiettivo e tempo diversi diventano
confrontabili: con due configurazioni di scansione (obiettivi diversi) la base
ha livello molto diverso (G 0,70 contro 0,46) ma, divise per la loro base, le coppie dello
stesso negativo differiscono di meno di 0,015 di densità (circa 0,04 stop sulla scena).
Per questo basta un solo insieme di livelli per tutto il rullino.

Come si calcolano i livelli
---------------------------
1. Per ogni fotogramma (ritagliato) nero e bianco per canale come in auto_levels.
2. La "retta dei grigi": in un negativo a colori un grigio della scena ha densità
   R, G, B legate da una retta (R = a + b·G, e lo stesso per B). Le ombre e le luci dei
   fotogrammi, in media, sono neutre: la retta si stima con tutti i neri e i bianchi del
   rullino (minimi quadrati ripetuti, scartando i punti troppo lontani). Il singolo
   fotogramma può avere ombre o luci colorate (foglie, cielo), il rullino intero no.
3. Nero e bianco comuni sulla retta, con la regola "nessun taglio": il nero è il punto
   della retta sotto tutti i neri dei fotogrammi, il bianco quello sopra tutti i bianchi
   (in ogni canale). Sulle scansioni di prova il nero cade sulla base (entro 0,04 di densità).
4. Restano fuori dal calcolo (ma si convertono con i livelli del rullino):
   - le scansioni sottoesposte: base più di 1,5 stop sotto la mediana del rullino
     (una scansione sottoesposta: −2,75 stop; una sessione più scura per l'obiettivo è a −0,6);
   - i fotogrammi con pixel più chiari della base (oltre 0,1 di densità): la pellicola non
     può essere più chiara della base, quindi nel ritaglio c'è altro (fori, luce diretta).
   I fotogrammi non trovati (pellicola vuota) non arrivano nemmeno qui.
   Se TUTTI i fotogrammi trovati di una sessione sono più chiari della sua base, è sbagliata la
   base: le densità di quella sessione non si confrontano con le altre, quindi i livelli del
   rullino non valgono per lei e ogni sua foto usa i propri (`sessions_with_wrong_base`).

Esposizione di base
------------------------------
L'analisi misura anche la densità MEDIANA di ogni fotogramma (per canale) e ne tiene la
mediana su tutto il rullino (`RollAnalysis.median`). Da lì il motore ricava un'esposizione
di base UGUALE per tutti i fotogrammi (core/render.py, tag BaselineExposure del DNG): la
mediana del rullino diventa il grigio medio dopo il profilo di resa. Le differenze di
esposizione tra i fotogrammi restano, come in un RAW.

Con un solo fotogramma il risultato coincide con i suoi livelli automatici.
La spunta "analisi del rullino" (use_roll_levels in choose_levels) torna ai livelli per
fotogramma di prima.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from camera_oscura.core import native
from camera_oscura.core.film_base import FilmBase, Region
from camera_oscura.core.inversion import Levels, auto_levels, density_median

# Versione del formato del dizionario/JSON (to_dict / from_dict)
# 2: in più la densità mediana del rullino ("median"); si leggono anche i file 1
SCHEMA_VERSION = 2

# Scansione sottoesposta: base più di 1,5 stop sotto la mediana del rullino
UNDEREXPOSED_STOPS = 1.5
# Più chiaro della base: densità sotto −0,1 (circa 1/3 di stop) in un canale.
# Sul rullino il minimo vero è −0,034 (rumore e piccole differenze di base).
BRIGHTER_THAN_BASE = -0.1
# Avviso se il bianco del rullino dipende da un solo fotogramma: il più alto supera il
# secondo di oltre 0,1 di densità (circa mezzo stop sulla scena). Sul rullino: 0,034.
SINGLE_WHITE_GAP = 0.1
# Retta dei grigi: punti scartati oltre 3 volte la dispersione (minimo 0,01 di densità)
FIT_ITERATIONS = 3
FIT_REJECT = 3.0
FIT_MIN_TOLERANCE = 0.01
# Pendenze plausibili della retta (sul rullino R 0,84, B 1,18): fuori, qualcosa non va
SLOPE_RANGE = (0.3, 3.0)

# Motivi di esclusione e avvisi (codici: l'interfaccia li traduce)
EXCLUDED_UNDEREXPOSED = "scan_underexposed"
EXCLUDED_BRIGHTER_THAN_BASE = "brighter_than_base"
WARN_NO_FRAMES = "roll_no_frames"  # nessun fotogramma utile: livelli per fotogramma
WARN_BAD_AXIS = "roll_bad_axis"  # retta dei grigi assurda: livelli per fotogramma
WARN_SINGLE_WHITE = "roll_white_single_frame"  # il bianco lo decide un solo fotogramma
WARN_OWN_LEVELS = "session_own_levels"  # base della sessione sbagliata: livelli per fotogramma

Triple = tuple[float, float, float]


@dataclass(frozen=True)
class FrameStats:
    """Le misure di un fotogramma che servono all'analisi del rullino."""

    black: Triple  # densità (unità della base) che sarebbe il nero del fotogramma, R G B
    white: Triple  # densità che sarebbe il bianco
    base_green: float  # livello della base nel RAW (canale verde), per le sottoesposte
    median: Triple | None = None  # densità mediana del fotogramma, R G B


@dataclass(frozen=True)
class GrayAxis:
    """La retta dei grigi: per una densità del verde g, R = a_r + b_r·g e B = a_b + b_b·g."""

    offset: tuple[float, float]  # (a_r, a_b)
    slope: tuple[float, float]  # (b_r, b_b)

    def at(self, green: float) -> Triple:
        """Le tre densità di un grigio con densità del verde `green`."""
        return (
            self.offset[0] + self.slope[0] * green,
            green,
            self.offset[1] + self.slope[1] * green,
        )

    def to_green(self, density: Sequence[float]) -> tuple[float, float, float]:
        """Per ogni canale, la densità del verde del grigio che ha quella densità."""
        return (
            (density[0] - self.offset[0]) / self.slope[0],
            density[1],
            (density[2] - self.offset[1]) / self.slope[1],
        )


@dataclass(frozen=True)
class RollAnalysis:
    """Risultato dell'analisi. levels è None se non si è potuto calcolare nulla
    (allora si usano i livelli di ogni fotogramma, e warnings dice perché)."""

    levels: Levels | None
    axis: GrayAxis | None
    used: tuple[str, ...]  # fotogrammi usati per il calcolo
    excluded: dict[str, str] = field(default_factory=dict)  # fotogramma -> motivo
    warnings: tuple[str, ...] = ()
    black_from: str | None = None  # il fotogramma che decide il nero
    white_from: str | None = None  # il fotogramma che decide il bianco
    # Densità mediana del rullino (mediana delle mediane dei fotogrammi usati), R G B:
    # serve all'esposizione di base. None nei file della versione 1.
    median: Triple | None = None

    def to_dict(self) -> dict:
        """Dizionario semplice (per il JSON delle impostazioni del rullino)."""
        return {
            "schema_version": SCHEMA_VERSION,
            "levels": None if self.levels is None else {
                "black": list(self.levels.black), "white": list(self.levels.white)},
            "axis": None if self.axis is None else {
                "offset": list(self.axis.offset), "slope": list(self.axis.slope)},
            "used": list(self.used),
            "excluded": dict(self.excluded),
            "warnings": list(self.warnings),
            "black_from": self.black_from,
            "white_from": self.white_from,
            "median": None if self.median is None else list(self.median),
        }

    @classmethod
    def from_dict(cls, data: dict) -> RollAnalysis:
        version = data.get("schema_version")
        if not isinstance(version, int) or not 1 <= version <= SCHEMA_VERSION:
            raise ValueError(f"unsupported_version: {version}")
        levels = data.get("levels")
        axis = data.get("axis")
        median = data.get("median")
        return cls(
            levels=None if levels is None else Levels(
                black=tuple(float(v) for v in levels["black"]),
                white=tuple(float(v) for v in levels["white"])),
            axis=None if axis is None else GrayAxis(
                offset=tuple(float(v) for v in axis["offset"]),
                slope=tuple(float(v) for v in axis["slope"])),
            used=tuple(data.get("used", ())),
            excluded=dict(data.get("excluded", {})),
            warnings=tuple(data.get("warnings", ())),
            black_from=data.get("black_from"),
            white_from=data.get("white_from"),
            median=None if median is None else tuple(float(v) for v in median),
        )


def session_base(bases: Sequence[FilmBase]) -> FilmBase:
    """Una base per tutta la sessione: la mediana, canale per canale, delle basi dei
    suoi fotogrammi. Stessa pellicola e stessa luce: le differenze tra i fotogrammi
    (sul rullino ±0,05 stop) sono errori di misura, non base diversa."""
    if not bases:
        raise ValueError("Serve almeno una base")
    rgb = np.median(np.array([b.rgb for b in bases], dtype=np.float64), axis=0)
    return FilmBase(
        rgb=(float(rgb[0]), float(rgb[1]), float(rgb[2])),
        variation=float(np.median([b.variation for b in bases])),
        clipped_fraction=float(max(b.clipped_fraction for b in bases)),
        pixel_count=int(sum(b.pixel_count for b in bases)),
    )


def measure_frame(divided: np.ndarray, base: FilmBase) -> FrameStats:
    """Misure di un fotogramma: `divided` è il negativo RITAGLIATO già diviso per la
    base della sessione (`base`, la stessa usata per la divisione)."""
    levels = auto_levels(divided, Region(0.0, 0.0, 1.0, 1.0))
    return FrameStats(black=levels.black, white=levels.white, base_green=float(base.rgb[1]),
                      median=median_density(divided))


def median_density(divided: np.ndarray) -> Triple:
    """Densità mediana per canale di un negativo diviso per la base (circa un milione di
    pixel, come auto_levels)."""
    step = max(1, min(divided.shape[:2]) // 1000)
    if native.rgb_float32(divided):  # in Rust
        median = native.run("density_median", density_median, divided, step)
    else:
        median = density_median(divided, step)
    return (float(median[0]), float(median[1]), float(median[2]))


def brighter_than_base(stats: FrameStats) -> bool:
    return min(stats.black) < BRIGHTER_THAN_BASE


def sessions_with_wrong_base(frames: Mapping[str, FrameStats], sessions: Mapping[str, str],
                             cropped_by_hand: Collection[str] = ()) -> frozenset[str]:
    """Le sessioni in cui tutti i fotogrammi misurati sono più chiari della base (`sessions`:
    fotogramma -> sessione). Un fotogramma ritagliato a mano non fa da giudice se ce ne sono di
    trovati dall'app: un ritaglio stretto su una zona densa sembra valido con qualunque base."""
    wrong = set()
    for session in {sessions[n] for n in frames}:
        members = [n for n in frames if sessions[n] == session]
        judges = [n for n in members if n not in cropped_by_hand] or members
        if all(brighter_than_base(frames[n]) for n in judges):
            wrong.add(session)
    return frozenset(wrong)


def analyze_roll(frames: Mapping[str, FrameStats], wrong_base: Collection[str] = ()) -> RollAnalysis:
    """Livelli comuni del rullino dalle misure dei suoi fotogrammi (nome -> misure).
    `wrong_base`: i fotogrammi delle sessioni con la base sbagliata, da non usare."""
    excluded: dict[str, str] = {}
    if frames:
        median_base = float(np.median([s.base_green for s in frames.values()]))
    for name, stats in frames.items():
        if np.log2(max(stats.base_green, 1e-9) / median_base) < -UNDEREXPOSED_STOPS:
            excluded[name] = EXCLUDED_UNDEREXPOSED
        elif name in wrong_base or brighter_than_base(stats):
            excluded[name] = EXCLUDED_BRIGHTER_THAN_BASE
    used = [n for n in frames if n not in excluded]
    if not used:
        return RollAnalysis(None, None, (), excluded, (WARN_NO_FRAMES,))

    blacks = np.array([frames[n].black for n in used], dtype=np.float64)
    whites = np.array([frames[n].white for n in used], dtype=np.float64)
    points = np.vstack([blacks, whites])
    a_r, b_r = _robust_line(points[:, 1], points[:, 0])
    a_b, b_b = _robust_line(points[:, 1], points[:, 2])
    if not all(SLOPE_RANGE[0] < b < SLOPE_RANGE[1] for b in (b_r, b_b)):
        return RollAnalysis(None, None, tuple(used), excluded, (WARN_BAD_AXIS,))
    axis = GrayAxis(offset=(float(a_r), float(a_b)), slope=(float(b_r), float(b_b)))

    # "Nessun taglio": il nero sotto tutti i neri, il bianco sopra tutti i bianchi,
    # in ogni canale (riportati sulla retta come densità del verde)
    low = np.array([min(axis.to_green(frames[n].black)) for n in used])
    high = np.array([max(axis.to_green(frames[n].white)) for n in used])
    black_g, white_g = float(low.min()), float(high.max())

    medians = [frames[n].median for n in used if frames[n].median is not None]
    median = None
    if medians:
        m = np.median(np.array(medians, dtype=np.float64), axis=0)
        median = (float(m[0]), float(m[1]), float(m[2]))

    warnings = []
    if len(high) > 1 and np.sort(high)[-1] - np.sort(high)[-2] > SINGLE_WHITE_GAP:
        warnings.append(WARN_SINGLE_WHITE)
    return RollAnalysis(
        levels=Levels(black=axis.at(black_g), white=axis.at(white_g)),
        axis=axis,
        used=tuple(used),
        excluded=excluded,
        warnings=tuple(warnings),
        black_from=used[int(low.argmin())],
        white_from=used[int(high.argmax())],
        median=median,
    )


def choose_levels(
    divided: np.ndarray, roll: RollAnalysis | None, use_roll_levels: bool = True
) -> Levels:
    """I livelli da usare per un fotogramma (`divided`: ritagliato e diviso per la base
    della sessione). Spunta use_roll_levels: se è tolta, o se l'analisi del rullino
    non c'è o non ha dato livelli, si torna ai livelli del fotogramma (come prima)."""
    if use_roll_levels and roll is not None and roll.levels is not None:
        return roll.levels
    return auto_levels(divided, Region(0.0, 0.0, 1.0, 1.0))


def _robust_line(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Retta y = a + b·x con i minimi quadrati, ripetuti scartando i punti lontani
    (oltre FIT_REJECT volte la dispersione robusta, almeno FIT_MIN_TOLERANCE)."""
    keep = np.ones(len(x), dtype=bool)
    a = b = 0.0
    for _ in range(FIT_ITERATIONS):
        design = np.stack([np.ones(int(keep.sum())), x[keep]], axis=1)
        (a, b), *_ = np.linalg.lstsq(design, y[keep], rcond=None)
        residual = np.abs(y - (a + b * x))
        spread = 1.4826 * float(np.median(residual[keep]))
        new_keep = residual < max(FIT_REJECT * spread, FIT_MIN_TOLERANCE)
        if new_keep.sum() < 2 or np.ptp(x[new_keep]) == 0 or (new_keep == keep).all():
            break
        keep = new_keep
    return float(a), float(b)
