"""Profili di resa "della casa": il Neutro oggi, Standard e Vivido in v0.2.

Cos'è un profilo di resa
------------------------
Il positivo della conversione è LINEARE: proporzionale alla luce della scena, come i dati
di un RAW. Visto così su uno schermo sembra piatto e spento. Ogni RAW in Lightroom passa
per un "profilo" (Adobe Color, Fotocamera Standard...) che, tra le altre cose, applica una
curva dei toni: ombre un po' più profonde, luci che arrivano al bianco con dolcezza.
Il nostro profilo fa lo stesso, ed è INCORPORATO nel DNG: Lightroom lo mostra nel menu
Profilo e lo applica; l'anteprima e i JPEG/TIFF lo applicano con gli stessi numeri e lo
stesso metodo, così l'anteprima coincide con Lightroom.

È un file di dati (resources/rendering_profiles/*.json), non codice. Esempio:

    {
      "schema_version": 1,
      "id": "neutro",
      "name": "Neutro (Camera Oscura)",
      "label": "Neutro",
      "default": true,
      "copyright": "Camera Oscura",
      "notes": "...",
      "tone_curve": {
        "unit": "stops",
        "points": [[-7.0, -7.5], [-0.5, 0.0], [1.5, 1.9]]
      }
    }

- name: il nome nel menu Profilo di Lightroom (tag ProfileName e campo crs:CameraProfile).
  NON deve iniziare con "Camera ": Lightroom traduce quella parola nei nomi dei profili
  ("Camera Oscura (prova)" diventava "Fotocamera Oscura (prova)" nel Lightroom italiano).
- label: il nome breve nell'app.
- default: il profilo scelto all'inizio (uno solo).
- tone_curve.points: la curva dei toni, a punti (ingresso, uscita), in STOP rispetto al
  grigio medio (18%): 0 = grigio medio, +1 = il doppio della luce, -1 = la metà.
  Il punto del bianco (ingresso 1,0 = +2,47 stop -> uscita 1,0) si aggiunge da solo: il
  formato DNG lo richiede. Tra i punti la curva è liscia e sale sempre (core/curves.py);
  sotto il primo punto prosegue dritta (in stop) fino al nero; sopra il bianco vale 1.

Il metodo (quello pubblico del formato DNG, "RGB tone")
------------------------------------------------------
Sul positivo ProPhoto lineare, per ogni pixel: ogni canale limitato a 0..1; la curva si
applica al canale più alto e a quello più basso; quello di mezzo si ricava in modo da
restare alla stessa "distanza relativa" tra i due. Così la tinta del colore non cambia
(con una curva per canale un cielo azzurro scivolerebbe verso il ciano).

Nel DNG la curva va nel tag ProfileToneCurve come coppie (ingresso, uscita) lineari 0..1.
Scriviamo la curva già campionata fitta (DNG_CURVE_SAMPLES punti, più fitti nelle ombre):
qualunque sia il modo in cui Lightroom unisce i punti, il risultato è la nostra curva.
L'anteprima usa ESATTAMENTE quei campioni (curve_samples), uniti con rette.

Standard e Vivido (v0.2): un altro file JSON in questa cartella, nessun codice nuovo
finché bastano curva e nome (per i colori serviranno campi nuovi: schema_version 2).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

import numpy as np

from camera_oscura.core import highlight_shoulder, native
from camera_oscura.core.color import channel_max, channel_min
from camera_oscura.core.curves import hermite, monotone_slopes
from camera_oscura.core.errors import CodedError

SCHEMA_VERSION = 1

MIDDLE_GREY = 0.18
# Il bianco (valore lineare 1,0) in stop sopra il grigio medio: circa +2,47
WHITE_STOPS = float(np.log2(1.0 / MIDDLE_GREY))

# Campioni della curva scritti nel DNG (e usati dall'anteprima). Spaziatura uniforme su
# x^(1/CURVE_SPACING_POWER): molto fitti nelle ombre, dove la curva cambia di più in stop.
# Con 257 campioni, unirli con rette invece che con la curva esatta sbaglia al massimo
# 0,001 stop (test): qualunque interpolazione usi Lightroom, il risultato è lo stesso.
DNG_CURVE_SAMPLES = 257
CURVE_SPACING_POWER = 3.0

# Valori fissi del profilo nel DNG
EMBED_POLICY_ALLOW_COPYING = 0  # ProfileEmbedPolicy: il profilo si può usare e copiare
DEFAULT_BLACK_RENDER_NONE = 1  # DefaultBlackRender: nessuna sottrazione automatica del nero

# Codici di errore (l'interfaccia li traduce)
ERR_INVALID_JSON = "invalid_json"
ERR_UNSUPPORTED_VERSION = "unsupported_version"
ERR_MISSING_FIELD = "missing_field"
ERR_INVALID_VALUE = "invalid_value"
ERR_DUPLICATE_ID = "duplicate_id"
ERR_NO_DEFAULT = "no_default_profile"

_FORBIDDEN_NAME_START = "Camera "  # Lightroom la traduce ("Fotocamera ...")


class RenderingProfileError(CodedError):
    """Un profilo di resa non valido. `code` è uno dei codici ERR_*."""


@dataclass(frozen=True, eq=False)
class RenderingProfile:
    """Un profilo di resa controllato e pronto all'uso."""

    id: str
    name: str  # nome nel DNG e nel menu Profilo di Lightroom
    label: str  # nome breve nell'app
    default: bool
    copyright: str
    notes: str
    points: np.ndarray  # punti di controllo in stop (N x 2), bianco compreso

    # ------------------------------------------------------------------ la curva
    def curve_stops(self, stops: np.ndarray) -> np.ndarray:
        """La curva "esatta" in stop rispetto al grigio medio (ingresso -> uscita)."""
        x, y = self.points[:, 0], self.points[:, 1]
        first = (y[1] - y[0]) / (x[1] - x[0])
        last = (y[-1] - y[-2]) / (x[-1] - x[-2])
        slopes = monotone_slopes(x, y, start_slope=first, end_slope=last)
        stops = np.asarray(stops, dtype=np.float64)
        out = hermite(x, y, slopes, np.clip(stops, x[0], x[-1]))
        below = stops < x[0]
        out = np.where(below, y[0] + first * (stops - x[0]), out)
        return np.where(stops > x[-1], y[-1], out)

    def curve(self, linear: np.ndarray) -> np.ndarray:
        """La curva "esatta" su valori lineari 0..1 (0 -> 0, 1 -> 1, oltre 1 -> 1)."""
        linear = np.asarray(linear, dtype=np.float64)
        with np.errstate(divide="ignore"):
            stops = np.log2(np.maximum(linear, 0.0) / MIDDLE_GREY)
        out = MIDDLE_GREY * np.exp2(self.curve_stops(stops))
        out = np.where(linear <= 0.0, 0.0, out)
        return np.where(linear >= 1.0, 1.0, out)

    def curve_samples(self) -> np.ndarray:
        """La curva come la scriviamo nel DNG (tag ProfileToneCurve): DNG_CURVE_SAMPLES
        coppie (ingresso, uscita) lineari, dalla (0, 0) alla (1, 1)."""
        return _samples(self)

    def inverse(self, output: float) -> float:
        """L'ingresso lineare che la curva porta a `output` (serve all'esposizione di base)."""
        samples = self.curve_samples()
        return float(np.interp(output, samples[:, 1], samples[:, 0]))

    # ------------------------------------------------------------------ l'immagine
    def apply(self, image: np.ndarray, highlights: Callable[[np.ndarray], np.ndarray] | None = None
              ) -> np.ndarray:
        """Applica il profilo al positivo ProPhoto lineare (altezza x larghezza x 3) con il
        metodo "RGB tone" del formato DNG. Restituisce un'immagine nuova, valori 0..1.

        highlights: None = metodo di riferimento DNG, ogni canale tagliato a 1 prima della
        curva. Oppure una "spalla" (core/highlight_shoulder.compress) che porta dolcemente
        dentro il bianco i valori sopra 1, come fa Lightroom: si applica al canale
        più alto e al più basso PRIMA della curva, la proporzione del canale di mezzo si
        calcola sui valori originali.

        senza spalla o con la spalla standard (highlight_shoulder.compress), su float32 a
        3 canali, il calcolo passa da `native.run` (gemella Rust in rust/src/develop.rs, identica
        al byte); con un'altra funzione delle luci o un altro tipo resta qui."""
        samples = self.curve_samples()
        xs, ys = samples[:, 0].astype(np.float32), samples[:, 1].astype(np.float32)
        if (highlights is None or highlights is highlight_shoulder.compress) and native.rgb_float32(image):
            shoulder = None if highlights is None else highlight_shoulder.SHOULDER
            return native.run("profile_rgb_tone", profile_rgb_tone, np.ascontiguousarray(image), xs, ys, shoulder)
        return _rgb_tone(image, xs, ys, highlights)



def profile_rgb_tone(image: np.ndarray, xs: np.ndarray, ys: np.ndarray, shoulder: tuple | None) -> np.ndarray:
    """Gemella Python di `profile_rgb_tone` in rust/src/develop.rs: il profilo (campioni `xs`, `ys`)
    con la spalla come dati (highlight_shoulder.SHOULDER) o senza (None)."""
    highlights = None if shoulder is None else (lambda values: highlight_shoulder.compress_with(values, *shoulder))
    return _rgb_tone(image, xs, ys, highlights)


def _rgb_tone(image: np.ndarray, xs: np.ndarray, ys: np.ndarray,
              highlights: Callable[[np.ndarray], np.ndarray] | None) -> np.ndarray:
    top = 1.0 if highlights is None else 16.0  # 16 = il tetto delle luci dell'inversione
    out = np.clip(image, 0.0, top).astype(np.float32, copy=False)  # senza spalla: ogni canale entro 0..1
    high = channel_max(out)
    low = channel_min(out)
    if highlights is None:
        high_t = np.interp(high, xs, ys).astype(np.float32)
        low_t = np.interp(low, xs, ys).astype(np.float32)
    else:
        high_t = np.interp(highlights(high), xs, ys).astype(np.float32)
        low_t = np.interp(highlights(low), xs, ys).astype(np.float32)
    span = high - low
    grey = ~(span > 0)[..., None]
    # Ogni canale resta alla stessa distanza relativa tra il più basso e il più alto:
    # il più alto diventa high_t, il più basso low_t, quello di mezzo in proporzione.
    # Sul posto: solo operazioni esatte (- / * +), stesso risultato al byte.
    out -= low[..., None]
    with np.errstate(divide="ignore", invalid="ignore"):
        out /= span[..., None]  # nei pixel grigi viene 0/0: si sostituiscono qui sotto
    out *= (high_t - low_t)[..., None]
    out += low_t[..., None]
    # Pixel grigi (tre canali uguali): semplicemente la curva
    np.copyto(out, high_t[..., None], where=grey)
    return out


@lru_cache(maxsize=16)
def _samples_cached(points_key: tuple) -> np.ndarray:
    points = np.array(points_key, dtype=np.float64).reshape(-1, 2)
    profile = RenderingProfile("tmp", "tmp", "tmp", False, "", "", points)
    t = np.linspace(0.0, 1.0, DNG_CURVE_SAMPLES)
    x = t**CURVE_SPACING_POWER
    y = profile.curve(x)
    y[0], y[-1] = 0.0, 1.0
    samples = np.stack([x, y], axis=1)
    samples.setflags(write=False)
    return samples


def _samples(profile: RenderingProfile) -> np.ndarray:
    return _samples_cached(tuple(profile.points.flatten().tolist()))


# ---------------------------------------------------------------------------
# Lettura e controllo dei file
# ---------------------------------------------------------------------------
def profile_from_dict(data: dict) -> RenderingProfile:
    """Controlla un profilo (già letto dal JSON) e lo trasforma in RenderingProfile."""
    if not isinstance(data, dict):
        raise RenderingProfileError(ERR_INVALID_VALUE, "il profilo deve essere un oggetto JSON")
    version = _field(data, "schema_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise RenderingProfileError(ERR_INVALID_VALUE, "schema_version")
    if version > SCHEMA_VERSION:
        raise RenderingProfileError(ERR_UNSUPPORTED_VERSION, f"{version} > {SCHEMA_VERSION}")

    profile_id = _field(data, "id")
    if not isinstance(profile_id, str) or not profile_id.replace("-", "").isalnum() \
            or profile_id != profile_id.lower():
        raise RenderingProfileError(ERR_INVALID_VALUE, "id (solo minuscole, numeri e trattini)")

    name = _field(data, "name")
    if not isinstance(name, str) or not name.strip() or not name.isascii():
        raise RenderingProfileError(ERR_INVALID_VALUE, "name (testo ASCII non vuoto)")
    if name.startswith(_FORBIDDEN_NAME_START):
        raise RenderingProfileError(ERR_INVALID_VALUE, "name (non può iniziare con 'Camera ')")

    label = data.get("label", name)
    default = data.get("default", False)
    if not isinstance(label, str) or not label.strip() or not isinstance(default, bool):
        raise RenderingProfileError(ERR_INVALID_VALUE, "label / default")
    copyright_text = str(data.get("copyright", ""))
    if not copyright_text.isascii():
        raise RenderingProfileError(ERR_INVALID_VALUE, "copyright (testo ASCII)")

    curve = _field(data, "tone_curve")
    if _field(curve, "unit", "tone_curve.") != "stops":
        raise RenderingProfileError(ERR_INVALID_VALUE, "tone_curve.unit (solo 'stops')")
    points = _read_points(_field(curve, "points", "tone_curve."))

    return RenderingProfile(
        id=profile_id,
        name=name.strip(),
        label=label.strip(),
        default=default,
        copyright=copyright_text,
        notes=str(data.get("notes", "")),
        points=points,
    )


@lru_cache(maxsize=1)
def builtin_rendering_profiles() -> dict[str, RenderingProfile]:
    """I profili di resa inclusi nell'app (resources/rendering_profiles), per id."""
    folder = resources.files("camera_oscura") / "resources" / "rendering_profiles"
    profiles: dict[str, RenderingProfile] = {}
    for entry in sorted(folder.iterdir(), key=lambda e: e.name):
        if not entry.name.endswith(".json"):
            continue
        try:
            profile = profile_from_dict(json.loads(entry.read_text(encoding="utf-8")))
        except json.JSONDecodeError as error:
            raise RenderingProfileError(ERR_INVALID_JSON, entry.name) from error
        if profile.id in profiles:
            raise RenderingProfileError(ERR_DUPLICATE_ID, profile.id)
        profiles[profile.id] = profile
    if sum(p.default for p in profiles.values()) != 1:
        raise RenderingProfileError(ERR_NO_DEFAULT, "serve esattamente un profilo 'default'")
    return profiles


def default_rendering_profile() -> RenderingProfile:
    """Il profilo di partenza (oggi il Neutro)."""
    return next(p for p in builtin_rendering_profiles().values() if p.default)


def _field(data, key: str, prefix: str = ""):
    if not isinstance(data, dict) or key not in data:
        raise RenderingProfileError(ERR_MISSING_FIELD, prefix + key)
    return data[key]


def _read_points(value) -> np.ndarray:
    """Punti (ingresso, uscita) in stop: almeno uno, ingressi crescenti sotto il bianco,
    uscite crescenti; si aggiunge il punto del bianco e la curva deve poterlo raggiungere."""
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(p, list) or len(p) != 2 for p in value)
        or any(not isinstance(v, (int, float)) or isinstance(v, bool) for p in value for v in p)
    ):
        raise RenderingProfileError(ERR_INVALID_VALUE, "tone_curve.points (coppie di numeri)")
    points = np.array(value + [[WHITE_STOPS, WHITE_STOPS]], dtype=np.float64)
    if not np.all(np.isfinite(points)) or np.any(np.diff(points[:, 0]) <= 0) \
            or np.any(np.diff(points[:, 1]) <= 0):
        raise RenderingProfileError(
            ERR_INVALID_VALUE, "tone_curve.points (ingressi e uscite crescenti, sotto il bianco)")
    return points
