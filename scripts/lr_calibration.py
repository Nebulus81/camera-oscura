"""Calibrazione dei cursori di Base su Lightroom (SOLO misura, non fa parte dell'app).

Uso (dalla cartella del progetto):
    .venv\\Scripts\\python.exe scripts\\lr_calibration.py crea 1a       DNG, TIFF del motore, istruzioni
    .venv\\Scripts\\python.exe scripts\\lr_calibration.py analizza 1a   confronta con i TIFF di Lightroom

Metodo e tolleranze:
- Tavole sintetiche: i quadrati di scripts/lr_chart.py (rampa di grigi da -9 a +1,5 stop a
  1/3 di stop, 12 tinte x 3 saturazioni) su fondo medio, in tre CONTESTI: il resto
  dell'immagine medio, quasi nero (-6 stop) o quasi bianco (+2,3 stop). Stesso quadrato,
  effetto diverso da un contesto all'altro = Lightroom adatta il cursore alla foto.
- Fotogrammi veri a meta' risoluzione da un catalogo dell'app (SOLA LETTURA, come
  lr_saturation.py), scritti con la stessa funzione della finestra Esporta.
- Foto di VALIDAZIONE (VALIDATION): mai nei lotti di taratura, solo per il controllo finale.

"crea" scrive in output/lr_calibrazione/: <sorgente>-<variante>.dng (da importare),
motore/<...>.tif (il nostro motore), tavole.json, elenco_<lotto>.txt, ISTRUZIONI_<lotto>.txt.
Lightroom esporta in da_lightroom/<stesso nome>.tif. "analizza" scrive analisi_<lotto>.txt.
Si ferma con "ERRORE: ..." (nessun numero) se un TIFF non e' a 16 bit ProPhoto RGB, se mancano o
avanzano file, se le dimensioni non tornano, se un cursore e' fuori scala o nel TIFF di
Lightroom e' diverso da quello del DNG (toccato per sbaglio).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path

import numpy as np
import tifffile

from camera_oscura.core.adjustments.registry import REGISTRY, AdjustmentError
from camera_oscura.core.color import PROPHOTO_LUMINANCE, PROPHOTO_TO_XYZ_D50
from camera_oscura.core.export.dng import write_rendered_dng
from camera_oscura.core.export.files import write_tiff
from camera_oscura.core.export.frame_export import FORMAT_DNG, FORMAT_TIFF, ExportOptions, export_frame
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.geometry import GeometrySettings
from camera_oscura.core.render import DEST_DNG, DEST_TIFF, Settings, develop
from camera_oscura.core.settings_io import settings_from_dict

import lr_chart
from lr_saturation import TIFF_GAMMA, _catalog, _hsv, _small

ROOT = Path(__file__).parent.parent
OUT = ROOT / "output" / "lr_calibrazione"
LIGHTROOM = OUT / "da_lightroom"

# ----------------------------------------------------------------------------- cosa si misura
VARIANTS: dict[str, dict[str, float]] = {
    "zero": {},
    "bianchi_m100": {"whites": -100.0},
    "bianchi_m050": {"whites": -50.0},
    "bianchi_p040": {"whites": 40.0},
    "bianchi_p081": {"whites": 81.0},
    "bianchi_p100": {"whites": 100.0},
    "contrasto_m100": {"contrast": -100.0},
    "contrasto_m050": {"contrast": -50.0},
    "contrasto_p042": {"contrast": 42.0},
    "contrasto_p100": {"contrast": 100.0},
    "contrasto_p042_bianchi_p081": {"contrast": 42.0, "whites": 81.0},  # una coppia di valori d'uso
    # Lotto 3: ±100 e un valore intermedio dal lato più usato
    "luci_m100": {"highlights": -100.0},
    "luci_m050": {"highlights": -50.0},
    "luci_p050": {"highlights": 50.0},  # il lato non misurato, solo su scan_30
    "luci_p100": {"highlights": 100.0},
    "ombre_m100": {"shadows": -100.0},
    "ombre_p050": {"shadows": 50.0},
    "ombre_p100": {"shadows": 100.0},
    "neri_m100": {"blacks": -100.0},
    "neri_m050": {"blacks": -50.0},
    "neri_p100": {"blacks": 100.0},
    "vividezza_m100": {"vibrance": -100.0},
    "vividezza_p050": {"vibrance": 50.0},
    "vividezza_p100": {"vibrance": 100.0},
    "saturazione_m100": {"saturation": -100.0},
    "saturazione_p050": {"saturation": 50.0},
    "saturazione_p100": {"saturation": 100.0},
    "luci_m100_bianchi_m100": {"highlights": -100.0, "whites": -100.0},  # il tratto piatto con i due insieme
}
TONES_3 = ("luci_m100", "luci_m050", "luci_p100", "ombre_m100", "ombre_p050", "ombre_p100",
           "neri_m100", "neri_m050", "neri_p100")
COLORS_3 = ("vividezza_m100", "vividezza_p050", "vividezza_p100", "saturazione_m100", "saturazione_p050",
            "saturazione_p100")
MIDDLE_3 = ("luci_m050", "ombre_p050", "neri_m050", "vividezza_p050", "saturazione_p050")
EXTREMES = ("zero", "bianchi_m100", "bianchi_p100", "contrasto_m100", "contrasto_p100")
MIDDLE = ("bianchi_m050", "bianchi_p040", "bianchi_p081", "contrasto_m050", "contrasto_p042")
# Lotto 1b: solo foto vere, solo i valori d'uso
USED_1B = ("bianchi_p081", "bianchi_p040", "bianchi_m050", "contrasto_p042")
USED_1C = ("contrasto_m050", "contrasto_p042_bianchi_p081")
VALIDATION_VARIANTS = ("zero", "bianchi_p100", "contrasto_m100", "contrasto_p100", "bianchi_p081", "contrasto_p042")

# Tavole: i quadrati della tavola di prova al centro, il resto dell'immagine (il "contesto", circa l'84%
# dei pixel) a strisce verticali da sinistra: [(livello in stop rispetto al grigio 18%, frazione
# della larghezza)]. Lotto 1a: tre livelli uniformi. Lotto 1a-bis (quale grandezza usa
# Lightroom?): altri tre livelli uniformi; due misti con il chiaro al 60% e al 40% (la mediana
# salta da un livello all'altro, le medie cambiano poco); una striscia del 15% sopra il bianco o
# nerissima su fondo medio (cambiano solo i percentili estremi).
CONTEXTS: dict[str, list[tuple[float, float]]] = {
    "tavola_media": [(0.0, 1.0)],
    "tavola_scura": [(-6.0, 1.0)],
    "tavola_chiara": [(2.3, 1.0)],
    "tavola_u_m4": [(-4.0, 1.0)],
    "tavola_u_m2": [(-2.0, 1.0)],
    "tavola_u_p1": [(1.0, 1.0)],
    "tavola_mista_chiaro60": [(2.3, 0.6), (-6.0, 0.4)],
    "tavola_mista_chiaro40": [(2.3, 0.4), (-6.0, 0.6)],
    "tavola_luci15": [(3.5, 0.15), (0.0, 0.85)],
    "tavola_ombre15": [(-9.0, 0.15), (0.0, 0.85)],
}
CHARTS = tuple(CONTEXTS)
BIS_CONTEXTS = CHARTS[3:]
ADAPTIVE = ("zero", "bianchi_p100", "contrasto_m100", "contrasto_p100")  # i cursori che si adattano (lotto 1a)
# Taratura: scan_26 e scan_28 (gia' misurate), scan_29 scura (54% di ombre), scan_30 chiara
# (23% di zone chiare), scan_31 a basso contrasto (2,5 stop dal 2 al 98 percentile), scan_25
# quasi tutta arancione.
CALIBRATION = ("scan_26", "scan_28", "scan_29", "scan_30", "scan_31", "scan_25")
ROLL_5 = "Rullino 1:1"
# Validazione, MAI per tarare: scan_03 (altro rullino a 0,87x, le luci piu' forti), scan_27
# (molto contrastata). {fotogramma: rullino del catalogo}
VALIDATION = {"scan_03": "session_a", "scan_27": ROLL_5}

LOTS: dict[str, list[tuple[str, str]]] = {
    "1a": ([("tavola_media", v) for v in EXTREMES + MIDDLE]
           + [(c, v) for c in ("tavola_scura", "tavola_chiara") for v in EXTREMES]
           + [(f, v) for f in CALIBRATION for v in EXTREMES]),
    "1a-bis": [(c, v) for c in BIS_CONTEXTS for v in ADAPTIVE],
    "1b": [(f, v) for f in CALIBRATION for v in USED_1B],
    # + validazione (mai per tarare): i cursori del lotto 1a e i valori d'uso
    "1c": [(f, v) for f in CALIBRATION for v in USED_1C] + [(f, v) for f in VALIDATION for v in VALIDATION_VARIANTS],
    # Lotto 3: scan_26 normale, scan_29 scura, scan_30 chiara,
    # scan_28 satura; scan_03 e scan_27 solo validazione. Cartella a parte: OUT_3.
    "3a": ([(f, v) for f in ("scan_26", "scan_29", "scan_30") for v in TONES_3]
           + [("scan_30", "luci_p050"), ("scan_30", "luci_m100_bianchi_m100")]),
    "3b": ([(f, v) for f in ("scan_26", "scan_28") for v in COLORS_3]
           + [(f, v) for f in VALIDATION for v in MIDDLE_3]),
}
OUT_3 = ROOT / "output" / "lr_calibrazione_3"


def lot_folder(lot: str) -> Path:
    """Dove vanno i DNG del lotto (i TIFF di Lightroom nella sua sottocartella da_lightroom)."""
    return OUT_3 if lot.startswith("3") else OUT

# Tavole: i quadrati della tavola di prova (valori DOPO l'esposizione di base) al centro di un'immagine
# 2,5 volte piu' grande per lato
PATCH = 64
CANVAS = 2.5
EXPOSURE = lr_chart.EXPOSURE

# Tolleranze scritte PRIMA delle misure: stop, saturazione HSV, gradi
MID_TONES = (-4.0, 1.5)  # stop rispetto al grigio 18%
TOLERANCE_SINGLE_MID = (0.10, 0.02, 2.0)
TOLERANCE_SINGLE_EDGE = (0.20, 0.03, 3.0)
TOLERANCE_COMBINED = (0.15, 0.03, 3.0)
# Tolleranze per la formula fissa (fissate prima di misurare i lotti 1b/1c):
# combinazioni anche agli estremi 0,20 / 0,03 / 3; cursori a ±100 piu' larghi
TOLERANCE_COMBINED_EDGE = (0.20, 0.03, 3.0)
TOLERANCE_FULL_MID = (0.15, 0.03, 3.0)
TOLERANCE_FULL_EDGE = (0.25, 0.04, 4.0)
HUE_FROM_SAT = 0.1
# "Si adatta alla foto": stesso quadrato, effetto diverso tra i contesti oltre meta' tolleranza
ADAPTIVE_STOPS = 0.05
ADAPTIVE_SAT = 0.01
TONE_BINS = np.arange(-6.0, 2.5, 1.0)  # centri delle fasce di tono dei fotogrammi
MIN_BIN_SHARE = 0.003

LABELS = {"whites": "Bianchi", "contrast": "Contrasto", "exposure": "Esposizione", "highlights": "Luci",
          "shadows": "Ombre", "blacks": "Neri", "vibrance": "Vividezza", "saturation": "Saturazione"}


class CalibrationError(Exception):
    """Qualcosa non torna nei file: ci si ferma prima di dare numeri."""


def stem(source: str, variant: str) -> str:
    return f"{source}-{variant}"


def describe(variant: str) -> str:
    sliders = VARIANTS[variant]
    return ", ".join(f"{LABELS.get(k, k)} {v:+g}" for k, v in sliders.items()) or "tutti i cursori a zero"


# ----------------------------------------------------------------------------- controlli
def check_sliders(variants: Mapping[str, Mapping[str, float]]) -> None:
    for name, sliders in variants.items():
        try:
            REGISTRY.check(sliders)
        except (AdjustmentError, KeyError) as error:
            raise CalibrationError(f"variante {name!r}: cursore sconosciuto o fuori scala ({error})") from None


def check_names(expected: Iterable[str], folder: Path, known: set[str]) -> dict[str, Path]:
    """I TIFF del lotto in `folder`; errore se ne manca uno o se uno non ha il suo DNG."""
    if not folder.is_dir():
        raise CalibrationError(f"manca la cartella {folder} (export di Lightroom in da_lightroom)")
    found = {p.stem: p for p in folder.iterdir() if p.suffix.lower() in (".tif", ".tiff")}
    extra = sorted(set(found) - known)
    if extra:
        raise CalibrationError(f"TIFF senza un DNG con lo stesso nome in {folder}: {', '.join(extra)} "
                               "(in Lightroom esporta con Nome file = nome del DNG)")
    missing = [name for name in expected if name not in found]
    if missing:
        raise CalibrationError(f"in {folder} mancano {len(missing)} TIFF: {', '.join(missing)}")
    return {name: found[name] for name in expected}


def check_shapes(name: str, ours: tuple, theirs: tuple, exact: bool) -> None:
    """Tavole: dimensioni identiche. Fotogrammi: il ritaglio di Lightroom arrotonda in modo
    diverso di pochi pixel (1,496 contro 1,498), non di piu'."""
    (h1, w1), (h2, w2) = ours[:2], theirs[:2]
    if exact:
        ok = (h1, w1) == (h2, w2)
    else:
        ok = (abs(h1 / h2 - 1) < 0.02 and abs(w1 / w2 - 1) < 0.02
              and abs((w1 / h1) / (w2 / h2) - 1) < 0.01)
    if not ok:
        raise CalibrationError(f"{name}: dimensioni diverse, motore {w1}x{h1} contro Lightroom {w2}x{h2} "
                               "(ritaglio, rotazione o ridimensionamento toccati in Lightroom?)")


def _icc_tags(icc: bytes) -> dict[bytes, bytes]:
    count = int.from_bytes(icc[128:132], "big")
    tags = {}
    for i in range(count):
        entry = icc[132 + 12 * i:144 + 12 * i]
        offset, size = int.from_bytes(entry[4:8], "big"), int.from_bytes(entry[8:12], "big")
        tags[entry[:4]] = icc[offset:offset + size]
    return tags


def _icc_name(tags: dict[bytes, bytes]) -> str:
    desc = tags.get(b"desc", b"")
    if desc[:4] == b"desc":
        return desc[12:12 + int.from_bytes(desc[8:12], "big")].rstrip(b"\0").decode("latin-1")
    if desc[:4] == b"mluc":
        size, offset = int.from_bytes(desc[20:24], "big"), int.from_bytes(desc[24:28], "big")
        return desc[offset:offset + size].decode("utf-16-be", "replace")
    return "senza nome"


def _s15f16(data: bytes) -> float:
    return int.from_bytes(data, "big", signed=True) / 65536


def icc_problem(icc: bytes) -> str | None:
    """None se il profilo e' ProPhoto RGB con gamma 1,8 (quello di Lightroom e il nostro):
    si controllano i numeri (primari e curva), non il nome."""
    if len(icc) < 132 or icc[16:20] != b"RGB ":
        return "il profilo colore non e' RGB"
    tags = _icc_tags(icc)
    columns = []
    for sig in (b"rXYZ", b"gXYZ", b"bXYZ"):
        data = tags.get(sig, b"")
        if data[:4] != b"XYZ ":
            return f"profilo {_icc_name(tags)!r} senza primari"
        columns.append([_s15f16(data[8 + 4 * k:12 + 4 * k]) for k in range(3)])
    trc = tags.get(b"rTRC", b"")
    gamma = None
    if trc[:4] == b"curv" and int.from_bytes(trc[8:12], "big") == 1:
        gamma = int.from_bytes(trc[12:14], "big") / 256
    elif trc[:4] == b"para" and int.from_bytes(trc[8:10], "big") == 0:
        gamma = _s15f16(trc[12:16])
    if not np.allclose(np.array(columns).T, PROPHOTO_TO_XYZ_D50, atol=0.003) or gamma is None \
            or abs(gamma - TIFF_GAMMA) > 0.01:
        return f"profilo colore {_icc_name(tags)!r}, non ProPhoto RGB"
    return None


def _xmp_number(xmp: str, field: str) -> float | None:
    match = re.search(rf'{field}="([^"]*)"', xmp) or re.search(rf"<{field}>([^<]*)<", xmp)
    return float(match.group(1)) if match else None


def _check_xmp(name: str, xmp: str, sliders: Mapping[str, float]) -> None:
    """I cursori scritti da Lightroom nel TIFF = quelli del DNG. Temperatura e tinta solo se la
    variante le muove (al "come scattato" Lightroom scrive 5000 per il nostro 5002)."""
    for parameter_id, value in REGISTRY.check(sliders).items():
        field = REGISTRY.parameter(parameter_id).xmp
        if not field or (parameter_id in ("temperature", "tint") and parameter_id not in sliders):
            continue
        theirs = _xmp_number(xmp, field)
        step = 50.0 if parameter_id == "temperature" else 0.006
        if theirs is not None and abs(theirs - value) > step:
            raise CalibrationError(f"{name}: in Lightroom {field} = {theirs:+g}, nel DNG {value:+g} "
                                   "(cursore toccato? Ripristina e riesporta)")


def read_tiff(path: Path, sliders: Mapping[str, float] | None = None) -> np.ndarray:
    """TIFF 16 bit ProPhoto RGB -> ProPhoto lineare (float64). Con `sliders`, se il TIFF porta
    l'XMP di Lightroom, controlla che i cursori siano quelli del DNG."""
    try:
        tif = tifffile.TiffFile(path)
    except FileNotFoundError:
        raise CalibrationError(f"{path.name}: file mancante ({path.parent})") from None
    except (tifffile.TiffFileError, ValueError) as error:
        raise CalibrationError(f"{path.name}: non è un TIFF leggibile ({error})") from None
    with tif:
        page = tif.pages[0]
        if page.dtype != np.uint16:
            raise CalibrationError(f"{path.name}: TIFF a {page.bitspersample} bit ({page.dtype}); "
                                   "in Lightroom esporta a 16 bit")
        if page.samplesperpixel != 3:
            raise CalibrationError(f"{path.name}: {page.samplesperpixel} canali, servono 3 (RGB)")
        icc = page.tags.get(34675)
        problem = icc_problem(bytes(icc.value)) if icc is not None else "nessun profilo colore incorporato"
        if problem:
            raise CalibrationError(f"{path.name}: {problem}; in Lightroom esporta con Spazio colore ProPhoto RGB")
        xmp = page.tags.get(700)
        if sliders is not None and xmp is not None:
            _check_xmp(path.name, bytes(xmp.value).decode("utf-8", "replace"), sliders)
        data = page.asarray()
    return (data.astype(np.float64) / 65535.0) ** TIFF_GAMMA


# ----------------------------------------------------------------------------- crea
def _chart(context: str) -> tuple[np.ndarray, list[dict]]:
    """Pixel del DNG (valori / 2^esposizione di base) e quadrati con la loro posizione."""
    items = lr_chart.patches()
    rows = -(-len(items) // lr_chart.COLUMNS)
    grid_h, grid_w = rows * PATCH, lr_chart.COLUMNS * PATCH
    height, width = round(grid_h * CANVAS), round(grid_w * CANVAS)
    top, left = (height - grid_h) // 2, (width - grid_w) // 2
    image = np.empty((height, width, 3), dtype=np.float32)
    start = 0
    for k, (level, fraction) in enumerate(CONTEXTS[context]):
        end = width if k == len(CONTEXTS[context]) - 1 else start + round(fraction * width)
        image[:, start:end] = 0.18 * 2.0**level
        start = end
    image[top:top + grid_h, left:left + grid_w] = 0.18
    for i, item in enumerate(items):
        r, c = divmod(i, lr_chart.COLUMNS)
        y, x = top + r * PATCH, left + c * PATCH
        image[y:y + PATCH, x:x + PATCH] = item["rgb"]
        item["box"] = [y, x]
    return image / np.float32(2.0**EXPOSURE), items


def _settings_for(spec, stored, frame) -> Settings:
    """Le impostazioni salvate nel catalogo, o quelle di partenza (come lr_saturation.py)."""
    if frame.name in stored:
        return settings_from_dict(stored[frame.name])
    return Settings(builtin_profiles()[spec.film_profile], geometry=GeometrySettings(rotation=frame.rotation))


def make(lot: str) -> None:
    check_sliders(VARIANTS)
    out = lot_folder(lot)
    (out / "motore").mkdir(parents=True, exist_ok=True)
    items = LOTS[lot]
    lines = [f"Lotto {lot}: {len(items)} DNG da importare ed esportare"]
    lines += [f"{n:3d}. {stem(s, v)}.dng  -  {describe(v)}" for n, (s, v) in enumerate(items, 1)]
    (out / f"elenco_{lot}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    film = next(iter(builtin_profiles().values()))  # non conta: lo sviluppo non dipende dalla pellicola
    catalogs, scans = {}, {}
    for source, variant in items:
        name = stem(source, variant)
        dng, ours = out / f"{name}.dng", out / "motore" / f"{name}.tif"
        if dng.exists() and ours.exists():  # mai riscrivere cio' che e' gia' stato importato
            continue
        sliders = dict(VARIANTS[variant])
        if source in CHARTS:
            pixels, patches = _chart(source)
            (OUT / "tavole.json").write_text(json.dumps({"exposure": EXPOSURE, "patch": PATCH, "items": patches},
                                                        indent=1), encoding="utf-8")
            settings = Settings(film, adjustments=sliders)
            write_rendered_dng(dng, develop(pixels, settings, DEST_DNG, EXPOSURE))
            write_tiff(ours, develop(pixels, settings, DEST_TIFF, EXPOSURE).pixels)
        else:
            roll = VALIDATION.get(source, ROLL_5)
            if roll not in catalogs:
                catalogs[roll] = _catalog(roll)
            spec, measured, stored = catalogs[roll]
            frame = next(f for f in spec.frames if f.name == source)
            if source not in scans:
                scans.clear()  # una scansione alla volta in memoria
                scans[source] = measured.scan_for(frame, half_size=True)
            settings = replace(_settings_for(spec, stored, frame), adjustments=sliders)
            export_frame(scans[source], settings, ExportOptions(FORMAT_DNG, also_jpeg=False), out, name,
                         spec.metadata)
            export_frame(scans[source], settings, ExportOptions(FORMAT_TIFF, also_jpeg=False), out / "motore",
                         name, spec.metadata)
        print(f"Salvati {name}.dng e motore/{name}.tif")
    expected = "\n".join(f"  {n:3d}. {stem(s, v)}.tif" for n, (s, v) in enumerate(items, 1))
    folder = out.relative_to(ROOT)
    (out / f"ISTRUZIONI_{lot}.txt").write_text(
        GUIDE.format(lot=lot, count=len(items), folder=folder, expected=expected), encoding="utf-8")
    print("\n".join(lines))


# ----------------------------------------------------------------------------- analizza
def _luminance(rgb: np.ndarray) -> np.ndarray:
    return rgb @ PROPHOTO_LUMINANCE


def _mean_hue(hsv: np.ndarray) -> float:
    """Tinta media pesata sulla saturazione (i grigi non hanno tinta), in gradi."""
    angle, weight = np.deg2rad(hsv[..., 0]), hsv[..., 1]
    return float(np.rad2deg(np.arctan2((np.sin(angle) * weight).sum(), (np.cos(angle) * weight).sum())) % 360)


def _limits(variant: str, tone: float) -> tuple[float, float, float]:
    mid = MID_TONES[0] <= tone <= MID_TONES[1]
    if len(VARIANTS[variant]) > 1:
        return TOLERANCE_COMBINED if mid else TOLERANCE_COMBINED_EDGE
    if any(abs(v) >= 100 for v in VARIANTS[variant].values()):
        return TOLERANCE_FULL_MID if mid else TOLERANCE_FULL_EDGE
    return TOLERANCE_SINGLE_MID if mid else TOLERANCE_SINGLE_EDGE


class _Data:
    """I TIFF letti una volta sola, con i controlli."""

    def __init__(self, folder: Path = OUT) -> None:
        self._cache: dict[tuple[str, str], np.ndarray] = {}
        self._folder = folder

    def get(self, which: str, name: str) -> np.ndarray:
        key = (which, name)
        if key not in self._cache:
            variant = name.split("-", 1)[1]
            sub = "da_lightroom" if which == "lr" else "motore"
            path = self._folder / sub / f"{name}.tif"
            if variant == "zero" and not path.exists():  # lotto 3: zeri dei lotti 1a e 1c, solo letti
                path = OUT / sub / f"{name}.tif"
            self._cache[key] = read_tiff(path, VARIANTS[variant] if which == "lr" else None)
        return self._cache[key]


def _patches(image: np.ndarray, items: list[dict], patch: int) -> np.ndarray:
    q = patch // 4
    return np.array([image[y + q:y + 3 * q, x + q:x + 3 * q].reshape(-1, 3).mean(axis=0)
                     for y, x in (item["box"] for item in items)])


def _chart_section(lot_items, data: _Data, verdict: list[str]) -> list[str]:
    info = json.loads((OUT / "tavole.json").read_text(encoding="utf-8"))
    items, patch = info["items"], info["patch"]
    grey = [i for i, it in enumerate(items) if it["kind"] == "grigio"]
    colour = [i for i, it in enumerate(items) if it["kind"] == "colore"]
    stops = np.array([items[i]["stops"] for i in grey])
    contexts = [c for c in CHARTS if (c, "zero") in lot_items or c == "tavola_media"]
    lines = ["PROVA DEI CONTESTI - TAVOLE (decisiva: stessi quadrati, cambia solo il resto dell'immagine)",
             "Effetto = variante meno zero, in stop di luminanza (grigi) e saturazione HSV (colori).", ""]
    for variant in EXTREMES[1:]:
        if not all((c, variant) in lot_items for c in contexts):
            continue
        effect, sat = {}, {}
        for c in contexts:
            for which in ("lr", "motore"):
                zero = _patches(data.get(which, stem(c, "zero")), items, patch)
                var = _patches(data.get(which, stem(c, variant)), items, patch)
                effect[c, which] = np.log2(_luminance(var[grey]) / _luminance(zero[grey]))
                hsv_var, hsv_zero = (_hsv(v[colour][:, None, :])[:, 0] for v in (var, zero))
                sat[c, which] = hsv_var[:, 1] - hsv_zero[:, 1]
        lines.append(f"{describe(variant)}: effetto sui grigi (stop)")
        lines.append("  tono   " + "".join(f"{c.split('_')[1]:>9s}" for c in contexts) + "   motore")
        for k, s in enumerate(stops):
            lines.append(f"  {s:+5.2f}" + "".join(f"{effect[c, 'lr'][k]:+9.3f}" for c in contexts)
                         + f"{effect['tavola_media', 'motore'][k]:+9.3f}")
        mid = (stops >= -6) & (stops <= 1)
        spread = max(float(np.abs(effect[c, "lr"][mid] - effect["tavola_media", "lr"][mid]).max()) for c in contexts)
        sat_spread = max(float(np.abs(sat[c, "lr"].mean() - sat["tavola_media", "lr"].mean())) for c in contexts)
        lines.append("  saturazione media dei colori: " + ", ".join(
            f"{c.split('_')[1]} {sat[c, 'lr'].mean():+.3f}" for c in contexts)
            + f", motore {sat['tavola_media', 'motore'].mean():+.3f}")
        adaptive = spread > ADAPTIVE_STOPS or sat_spread > ADAPTIVE_SAT
        line = (f"{describe(variant)}: differenza massima tra contesti {spread:.3f} stop (grigi da -6 a +1), "
                f"{sat_spread:.3f} di saturazione -> {'SI ADATTA' if adaptive else 'non si adatta'}")
        lines += [f"  {line}", ""]
        verdict.append(line)
    return lines


def candidate_statistics(linear: np.ndarray) -> dict[str, float]:
    """Grandezze candidate dell'immagine (luminanza, stop rispetto al grigio 18%). SOLO per
    l'analisi: la funzione vera del motore si scrive dopo la scelta."""
    y = np.maximum(linear[::4, ::4] @ PROPHOTO_LUMINANCE, 2.0**-14).ravel()
    tone = np.log2(y / 0.18)
    out = {"media lineare": float(np.log2(y.mean() / 0.18)),
           "media lineare fino al bianco": float(np.log2(np.minimum(y, 1.0).mean() / 0.18)),
           "media logaritmica": float(tone.mean())}
    for p in (1, 10, 25, 50, 75, 90, 99):
        out[f"percentile {p}"] = float(np.percentile(tone, p))
    return out


def _statistic_section(data: _Data, verdict: list[str]) -> list[str]:
    """Lotto 1a-bis: quale grandezza dell'immagine spiega l'effetto di Lightroom nei 10 contesti?
    Per ogni grigio dei toni medi, effetto (stop) = retta (o parabola) della grandezza; si
    riporta il residuo massimo, da confrontare con la tolleranza 0,10."""
    info = json.loads((OUT / "tavole.json").read_text(encoding="utf-8"))
    items, patch = info["items"], info["patch"]
    grey = [i for i, it in enumerate(items) if it["kind"] == "grigio"]
    tone = np.array([items[i]["stops"] for i in grey]) - np.log2(0.18)  # stop rispetto al grigio 18%
    mid = (tone >= MID_TONES[0]) & (tone <= MID_TONES[1])
    stats = {c: candidate_statistics(_chart(c)[0] * np.float32(2.0**EXPOSURE)) for c in CHARTS}
    names = list(stats[CHARTS[0]])
    effects = {}
    for variant in ADAPTIVE[1:]:
        for c in CHARTS:
            zero = _patches(data.get("lr", stem(c, "zero")), items, patch)[grey]
            var = _patches(data.get("lr", stem(c, variant)), items, patch)[grey]
            effects[c, variant] = np.log2(_luminance(var) / _luminance(zero))
    lines = ["QUALE GRANDEZZA DELL'IMMAGINE USA LIGHTROOM (10 contesti, grigi dei toni medi)",
             "Grandezze in stop rispetto al grigio 18%, misurate sull'immagine intera (dopo l'esposizione di base).",
             "", "  contesto                 " + "".join(f"{n[:12]:>13s}" for n in names)]
    for c in CHARTS:
        lines.append(f"  {c:24s} " + "".join(f"{stats[c][n]:+13.2f}" for n in names))
    lines += ["", "Effetto di Lightroom sul grigio 18% (stop) per contesto: "
              + ", ".join(f"{describe(v)}" for v in ADAPTIVE[1:])]
    k18 = int(np.argmin(np.abs(tone)))
    for c in CHARTS:
        lines.append(f"  {c:24s} " + "".join(f"{effects[c, v][k18]:+9.3f}" for v in ADAPTIVE[1:]))
    lines += ["", "Residuo massimo (stop) sui grigi dei toni medi: retta | parabola della grandezza",
              "  grandezza                       " + "".join(f"{describe(v):>22s}" for v in ADAPTIVE[1:])
              + "       peggiore"]
    best = []
    for n in names + ["(nessuna: effetto costante)"]:
        x = np.array([stats[c][n] for c in CHARTS]) if n in stats[CHARTS[0]] else np.zeros(len(CHARTS))
        cells, worst = [], 0.0
        for v in ADAPTIVE[1:]:
            y = np.array([effects[c, v][mid] for c in CHARTS])  # contesti x grigi
            res = []
            for degree in (1, 2):
                if np.ptp(x) == 0:
                    fitted = np.broadcast_to(y.mean(axis=0), y.shape)
                else:
                    fitted = np.stack([np.polyval(np.polyfit(x, y[:, k], degree), x) for k in range(y.shape[1])], axis=1)
                res.append(float(np.abs(y - fitted).max()))
            cells.append(f"{res[0]:9.3f} |{res[1]:7.3f}   ")
            worst = max(worst, min(res))
        best.append((worst, n))
        lines.append(f"  {n:30s}" + "".join(cells) + f"{worst:9.3f}")
    worst, name = min(best)
    explained = worst <= TOLERANCE_SINGLE_MID[0]
    line = (f"Grandezza migliore per tutti e tre i cursori: {name} (residuo {worst:.3f} stop) -> "
            + ("spiega le misure entro 0,10" if explained else "NESSUNA grandezza semplice entro 0,10: fermarsi"))
    lines += ["", line]
    verdict.append(line)
    return lines


# ----------------------------------------------------------------------------- grandezze allargate
# Seconda e ultima tornata: al massimo DUE numeri per immagine, condivisi
# dai tre cursori. Famiglie: (0) un numero solo; (1) media logaritmica con pavimento + percentile
# alto; (2) percentile basso + percentile alto. Contrasto = parabola del primo numero (famiglie 0 e
# 1) o retta dei due (famiglia 2); Bianchi +100 = parabola (famiglia 0) o retta dei due numeri.
# Contro l'adattamento alle sole tavole: errore "lascia uno fuori" (ogni contesto previsto dagli
# altri nove), ed e' quello che decide la classifica.
FLOORS = (-3.0, -4.0, -5.0, -6.0, -7.0)
HIGH_PERCENTILES = (90.0, 92.0, 94.0, 95.0, 96.0, 97.0, 98.0, 99.0, 99.5)
LOW_PERCENTILES = (1.0, 5.0, 10.0, 25.0)
NEUTRAL_SAT = 0.15  # sui fotogrammi si confrontano i soli pixel quasi neutri, come i grigi delle tavole


def _tones(linear: np.ndarray) -> np.ndarray:
    """Toni dell'immagine (stop rispetto al grigio 18%) su un pixel ogni 4 per lato."""
    return np.log2(np.maximum(linear[::4, ::4] @ PROPHOTO_LUMINANCE, 2.0**-14) / 0.18).ravel()


def _numbers(tones: np.ndarray) -> dict[str, float]:
    out = {"media log": float(tones.mean())}
    out |= {f"media log pav {f:+.0f}": float(np.maximum(tones, f).mean()) for f in FLOORS}
    out |= {f"p{p:g}": float(np.percentile(tones, p)) for p in LOW_PERCENTILES + HIGH_PERCENTILES}
    return out


def _candidates() -> list[tuple[str, str | None, str]]:
    """(primo numero, secondo numero o None, famiglia)."""
    singles = ["media log"] + [f"media log pav {f:+.0f}" for f in FLOORS] + [f"p{p:g}" for p in HIGH_PERCENTILES]
    out = [(a, None, "0") for a in singles]
    out += [(f"media log pav {f:+.0f}", f"p{p:g}", "1") for f in FLOORS for p in HIGH_PERCENTILES]
    out += [(f"p{lo:g}", f"p{hi:g}", "2") for lo in LOW_PERCENTILES for hi in HIGH_PERCENTILES]
    return out


def _design(numbers: list[dict[str, float]], a: str, b: str | None, slider: str) -> np.ndarray:
    x = np.array([n[a] for n in numbers])
    if b is None or (slider.startswith("contrasto") and not a.startswith("p")):
        return np.stack([np.ones_like(x), x, x * x], axis=1)  # parabola del primo numero
    return np.stack([np.ones_like(x), x, np.array([n[b] for n in numbers])], axis=1)


def _fit_errors(design: np.ndarray, effects: np.ndarray) -> tuple[float, float, np.ndarray]:
    """Errore massimo sui dati usati e "lascia uno fuori" (per contesto), stop."""
    coef = np.linalg.lstsq(design, effects, rcond=None)[0]
    inside = float(np.abs(design @ coef - effects).max())
    loo = np.empty(len(design))
    for i in range(len(design)):
        keep = np.arange(len(design)) != i
        c = np.linalg.lstsq(design[keep], effects[keep], rcond=None)[0]
        loo[i] = np.abs(design[i] @ c - effects[i]).max()
    return inside, float(loo.max()), loo


def _frame_linear(name: str, roll: str, cache: dict, destination: str = DEST_TIFF) -> np.ndarray:
    """Il positivo lineare dopo l'esposizione di base, cursori a zero, a meta' risoluzione: con
    DEST_TIFF il SOLO fotogramma (condizione 1), con DEST_DNG la scansione intera con i
    bordi, come la vede Lightroom prima del ritaglio (per capire dove misura Lightroom)."""
    from camera_oscura.core.render import convert
    if roll not in cache:
        cache[roll] = _catalog(roll)
    spec, measured, stored = cache[roll]
    frame = next(f for f in spec.frames if f.name == name)
    settings = replace(_settings_for(spec, stored, frame), adjustments={})
    converted = convert(measured.scan_for(frame, half_size=True), settings, destination)
    return converted.pixels * np.float32(2.0**converted.baseline_exposure)


def explore() -> None:
    info = json.loads((OUT / "tavole.json").read_text(encoding="utf-8"))
    items, patch = info["items"], info["patch"]
    grey = [i for i, it in enumerate(items) if it["kind"] == "grigio"]
    tone_in = np.array([items[i]["stops"] for i in grey]) - np.log2(0.18)
    mid = (tone_in >= MID_TONES[0]) & (tone_in <= MID_TONES[1])
    data = _Data()
    numbers = [_numbers(_tones(_chart(c)[0] * np.float32(2.0**EXPOSURE))) for c in CHARTS]
    sliders = ADAPTIVE[1:]
    effects = {}
    for v in sliders:
        rows = []
        for c in CHARTS:
            zero = _patches(data.get("lr", stem(c, "zero")), items, patch)[grey]
            var = _patches(data.get("lr", stem(c, v)), items, patch)[grey]
            rows.append(np.log2(_luminance(var) / _luminance(zero)))
        effects[v] = np.array(rows)  # contesti x grigi
    results = []
    for a, b, family in _candidates():
        per = {}
        for v in sliders:
            per[v] = _fit_errors(_design(numbers, a, b, v), effects[v][:, mid])
        results.append((max(p[1] for p in per.values()), a, b, family, per))
    results.sort(key=lambda r: r[0])
    lines = ["GRANDEZZE ALLARGATE (seconda e ultima tornata): al massimo due numeri per immagine",
             "Errore massimo in stop sui grigi dei toni medi: sui dati | lascia-uno-fuori (decide la classifica).",
             "Tolleranza 0,10 (un cursore, toni medi).", "",
             f"  {'numeri':38s} fam " + "".join(f"{describe(v):>22s}" for v in sliders) + "   peggiore (fuori)"]
    shown = results[:12] + [r for r in results if r[2] is None and r[1] == "media log"]
    for worst, a, b, family, per in shown:
        label = a if b is None else f"{a} + {b}"
        lines.append(f"  {label:38s}  {family} " + "".join(f"{per[v][0]:9.3f} |{per[v][1]:7.3f}   " for v in sliders)
                     + f"{worst:9.3f}")
    worst, a, b, family, per = results[0]
    lines += ["", f"Migliore: {a}{' + ' + b if b else ''} (famiglia {family}), errore lascia-uno-fuori {worst:.3f} stop.",
              "Dove resta l'errore (lascia-uno-fuori, per contesto):"]
    for v in sliders:
        loo = per[v][2]
        lines.append(f"  {describe(v):16s} " + ", ".join(f"{c.replace('tavola_', '')} {e:.2f}"
                                                         for c, e in sorted(zip(CHARTS, loo), key=lambda t: -t[1])[:4]))
    lines += _frames_check(results[:3], numbers, effects, items, patch, grey, data)
    (OUT / "analisi_grandezze.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def _frames_check(best, numbers, effects, items, patch, grey, data) -> list[str]:
    """Il vero giudice: sui fotogrammi, effetto previsto dalle tavole con i numeri DEL fotogramma
    contro l'effetto misurato in Lightroom, sui pixel quasi neutri, per fascia di tono."""
    zero_media = _patches(data.get("lr", stem("tavola_media", "zero")), items, patch)[grey]
    tone_out = np.log2(_luminance(zero_media) / 0.18)  # tono dei grigi a cursori fermi (uguale ovunque)
    order = np.argsort(tone_out)
    smalls: dict[str, np.ndarray] = {}

    def small(name: str) -> np.ndarray:  # ridotti subito: i TIFF interi non stanno tutti in memoria
        if name not in smalls:
            smalls[name] = _small(read_tiff(LIGHTROOM / f"{name}.tif", VARIANTS[name.split("-", 1)[1]]))
        return smalls[name]

    cache: dict = {}
    lines = []
    for where, destination in (("SOLO FOTOGRAMMA", DEST_TIFF), ("SCANSIONE INTERA CON I BORDI (DNG)", DEST_DNG)):
        frames = {f: _numbers(_tones(_frame_linear(f, ROLL_5, cache, destination))) for f in CALIBRATION}
        frames |= {f: _numbers(_tones(_frame_linear(f, roll, cache, destination))) for f, roll in VALIDATION.items()}
        lines += _frames_table(where, best, frames, numbers, effects, tone_out, order, small)
    return lines


def _frames_table(where, best, frames, numbers, effects, tone_out, order, small) -> list[str]:
    models = [("nessun adattamento (fondo medio)", None, None)] + [(f"{a}{' + ' + b if b else ''}", a, b)
                                                                   for _w, a, b, _f, _p in best]
    lines = ["", f"FOTOGRAMMI VERI (il giudice), numeri misurati su: {where}",
             "Lightroom misurato meno previsto, stop, pixel quasi neutri, fascia di tono peggiore tra -4 e",
             "+1,5 stop (tolleranza 0,10); '-' = nessun pixel quasi neutro. Foto di VALIDAZIONE: nessun",
             "export di Lightroom con questi cursori, solo i numeri.", ""]
    for v in ADAPTIVE[1:]:
        lines.append(f"{describe(v)}")
        lines.append("  foto      " + "".join(f"{m[0][:26]:>28s}" for m in models))
        for f in CALIBRATION:
            zero, var = (small(stem(f, x)) for x in ("zero", v))
            hsv = _hsv(zero)
            t = _tone(zero)
            neutral = hsv[..., 1] < NEUTRAL_SAT
            cells = []
            for _label, a, b in models:
                if a is None:
                    predicted = effects[v][CHARTS.index("tavola_media")]
                else:
                    design = _design(numbers, a, b, v)
                    coef = np.linalg.lstsq(design, effects[v], rcond=None)[0]
                    predicted = (_design([frames[f]], a, b, v) @ coef)[0]
                gain = 2.0 ** np.interp(t, tone_out[order], predicted[order])
                worst = None
                for centre in TONE_BINS:
                    if not MID_TONES[0] <= centre <= MID_TONES[1]:
                        continue
                    mask = neutral & (t >= centre - 0.5) & (t < centre + 0.5)
                    if mask.mean() < 0.002:
                        continue
                    y0, y1 = _luminance(zero[mask]), _luminance(var[mask])
                    worst = max(worst or 0.0, abs(float(np.log2(y1.mean() / (y0 * gain[mask]).mean()))))
                cells.append(f"{worst:28.3f}" if worst is not None else f"{'-':>28s}")
            lines.append(f"  {f:9s}" + "".join(cells))
        lines.append("")
    lines.append("Numeri delle foto (stop rispetto al grigio 18%) per le migliori candidate:")
    keys = sorted({k for _l, a, b in models[1:] for k in (a, b) if k})
    lines.append("  foto      " + "".join(f"{k:>20s}" for k in keys))
    for f, n in frames.items():
        lines.append(f"  {f:9s}" + "".join(f"{n[k]:+20.2f}" for k in keys)
                     + ("   (validazione)" if f in VALIDATION else ""))
    lines.append("  tavole: da " + ", ".join(f"{k} {min(n[k] for n in numbers):+.2f}..{max(n[k] for n in numbers):+.2f}"
                                          for k in keys))
    return lines


def channel_check() -> None:
    """Ipotesi: i Bianchi seguono il canale piu' alto, non la luminosita'
    (spiegherebbe scan_28, colori saturi). Due prove sui dati del lotto 1a (Bianchi +100, controllo
    Bianchi -100), tutti i pixel:
    (1) per pixel: effetto per fascia di tono misurato sul canale piu' alto, invece che sulla
        luminanza; se l'ipotesi e' giusta le sei foto, scan_28 compresa, si allineano;
    (2) per foto: un percentile alto del canale piu' alto (o della luminanza) del fotogramma
        spiega quanto schiariscono i Bianchi? Retta su sei foto, errore "lascia una fuori"."""
    lines = ["IPOTESI DEL CANALE PIU' ALTO (Bianchi), dati del lotto 1a, effetto di Lightroom in stop", ""]
    centres = (-1.0, 0.0, 1.0)
    per_pixel = {}
    for variant in ("bianchi_p100", "bianchi_m100"):
        for f in CALIBRATION:
            zero = _small(read_tiff(LIGHTROOM / f"{stem(f, 'zero')}.tif", {}))
            var = _small(read_tiff(LIGHTROOM / f"{stem(f, variant)}.tif", VARIANTS[variant]))
            for kind, measure in (("luminanza", _luminance), ("canale piu' alto", lambda x: x.max(axis=-1))):
                m0, m1 = measure(zero), measure(var)
                t = np.log2(np.maximum(m0, 1e-6) / 0.18)
                row = []
                for c in centres:
                    mask = np.abs(t - c) < 0.25
                    row.append(float(np.log2(m1[mask].mean() / m0[mask].mean())) if mask.mean() > 0.002 else None)
                per_pixel[variant, kind, f] = row
    for variant in ("bianchi_p100", "bianchi_m100"):
        lines.append(f"(1) {describe(variant)}: effetto per fascia di tono {centres} (- = pochi pixel)")
        for kind in ("luminanza", "canale piu' alto"):
            lines.append(f"  misurato sulla {kind}:")
            for f in CALIBRATION:
                row = per_pixel[variant, kind, f]
                lines.append(f"    {f}  " + "  ".join(f"{v:+.3f}" if v is not None else "   -  " for v in row))
            for k, c in enumerate(centres):
                values = [per_pixel[variant, kind, f][k] for f in CALIBRATION if per_pixel[variant, kind, f][k] is not None]
                others = [per_pixel[variant, kind, f][k] for f in CALIBRATION
                          if f != "scan_28" and per_pixel[variant, kind, f][k] is not None]
                lines.append(f"    tono {c:+.0f}: scarto tra le foto {max(values) - min(values):.3f} "
                             f"(senza scan_28 {max(others) - min(others):.3f})")
        lines.append("")
    cache: dict = {}
    stats = {}
    for f in CALIBRATION:
        linear = _frame_linear(f, ROLL_5, cache)[::4, ::4]
        lum = np.log2(np.maximum(linear @ PROPHOTO_LUMINANCE, 2.0**-14) / 0.18).ravel()
        top = np.log2(np.maximum(linear.max(axis=-1), 2.0**-14) / 0.18).ravel()
        stats[f] = {f"{name} p{p:g}": float(np.percentile(v, p)) for name, v in (("lum", lum), ("max", top))
                    for p in (90, 95, 99, 99.5)}
    lines.append("(2) Per foto: effetto dei Bianchi +100 sul grigio (luminanza, tono 0) spiegato da un percentile")
    amount = np.array([per_pixel["bianchi_p100", "luminanza", f][1] for f in CALIBRATION])
    lines.append("  foto      effetto " + "".join(f"{k:>13s}" for k in stats[CALIBRATION[0]]))
    for f, a in zip(CALIBRATION, amount):
        lines.append(f"  {f}  {a:+.3f} " + "".join(f"{stats[f][k]:+13.2f}" for k in stats[f]))
    lines.append("  errore della retta su sei foto: sui dati | lascia-una-fuori (stop)")
    for k in stats[CALIBRATION[0]]:
        x = np.array([stats[f][k] for f in CALIBRATION])
        design = np.stack([np.ones_like(x), x], axis=1)
        inside, loo, _ = _fit_errors(design, amount[:, None])
        lines.append(f"    {k:14s} {inside:.3f} | {loo:.3f}")
    (OUT / "analisi_canale.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def _bins(tone: np.ndarray, rgb: np.ndarray) -> list[tuple[float, float, float] | None]:
    """Per fascia di tono: luminanza media, saturazione media, tinta media (None se pochi pixel)."""
    hsv = _hsv(rgb)
    out = []
    for centre in TONE_BINS:
        mask = (tone >= centre - 0.5) & (tone < centre + 0.5)
        if mask.mean() < MIN_BIN_SHARE:
            out.append(None)
            continue
        out.append((float(_luminance(rgb[mask]).mean()), float(hsv[mask][:, 1].mean()), _mean_hue(hsv[mask])))
    return out


def _tone(rgb: np.ndarray) -> np.ndarray:
    return np.log2(np.maximum(_luminance(rgb), 1e-6) / 0.18)


def _frame_section(lot_items, data: _Data, verdict: list[str]) -> list[str]:
    frames = [f for f in CALIBRATION if (f, "zero") in lot_items]
    if not frames:  # lotto senza gli zeri (1b, 1c): niente prova dei contesti
        return []
    lines = ["PROVA DEI CONTESTI - FOTOGRAMMI (a conferma)",
             "Per fascia di tono: effetto di Lightroom MENO effetto del motore, in stop di luminanza.",
             "Il motore non si adatta alla foto: se nemmeno Lightroom si adatta, la colonna resta uguale",
             "su tutti i fotogrammi (lo scarto tra fotogrammi del solo effetto non basta: a parita' di",
             "tono conta anche il colore, il motore stesso da' fino a 0,09 stop).", ""]

    def effect(which: str, f: str, variant: str) -> list[float | None]:
        zero, var = data.get(which, stem(f, "zero")), data.get(which, stem(f, variant))
        check_shapes(stem(f, variant), zero.shape, var.shape, exact=True)
        zero, var = _small(zero), _small(var)
        return [None if a is None or b is None else float(np.log2(b[0] / a[0]))
                for a, b in zip(_bins(_tone(zero), zero), _bins(_tone(zero), var))]

    for variant in EXTREMES[1:]:
        if not all((f, variant) in lot_items for f in frames):
            continue
        table = {}
        for f in frames:
            table[f] = [None if a is None or b is None else a - b
                        for a, b in zip(effect("lr", f, variant), effect("motore", f, variant))]
        lines.append(f"{describe(variant)}")
        lines.append("  tono " + "".join(f"{f[4:]:>8s}" for f in frames) + "  scarto")
        worst = 0.0
        for k, centre in enumerate(TONE_BINS):
            values = [table[f][k] for f in frames]
            known = [v for v in values if v is not None]
            spread = max(known) - min(known) if len(known) > 1 else 0.0
            if MID_TONES[0] <= centre <= MID_TONES[1]:
                worst = max(worst, spread)
            lines.append(f"  {centre:+4.0f}" + "".join(f"{v:+8.3f}" if v is not None else "       -" for v in values)
                         + f"{spread:8.3f}")
        line = f"{describe(variant)}: scarto massimo tra fotogrammi {worst:.3f} stop (toni medi, Lightroom meno motore)"
        lines += [f"  {line}", ""]
        verdict.append(line)
    return lines


def frame_rows(tone: np.ndarray, ours: np.ndarray, theirs: np.ndarray) -> list[tuple]:
    """Per fascia di tono (del motore a cursori fermi): (tono, Lightroom meno noi in stop di
    luminanza, in saturazione, in tinta o None). Stesse dimensioni per i tre."""
    rows = []
    for centre, a, b in zip(TONE_BINS, _bins(tone, ours), _bins(tone, theirs)):
        if a is None or b is None:
            continue
        hue = (b[2] - a[2] + 180) % 360 - 180 if min(a[1], b[1]) > HUE_FROM_SAT else None
        rows.append((float(centre), float(np.log2(b[0] / a[0])), b[1] - a[1], hue))
    return rows


def outside(rows: list[tuple], variant: str) -> list[tuple]:
    """Le fasce fuori dalle tolleranze."""
    return [r for r in rows if abs(r[1]) > _limits(variant, r[0])[0] or abs(r[2]) > _limits(variant, r[0])[1]
            or (r[3] is not None and abs(r[3]) > _limits(variant, r[0])[2])]


def _tolerance_section(lot_items, data: _Data) -> list[str]:
    lines = ["LIGHTROOM MENO MOTORE, con le tolleranze scritte prima (stop / saturazione / tinta)",
             "Toni medi da -4 a +1,5 stop: un cursore 0,10 / 0,02 / 2 gradi; fuori 0,20 / 0,03 / 3;",
             "combinazioni 0,15 / 0,03 / 3. Tinta solo dove la saturazione supera 0,1.", ""]
    if any(source in CHARTS for source, _v in lot_items):
        info = json.loads((OUT / "tavole.json").read_text(encoding="utf-8"))
    for source, variant in lot_items:
        # la validazione si giudica solo con le formule fissate (controllo a parte), mai qui
        if variant == "zero" or source in VALIDATION or (source in CHARTS and source != "tavola_media"):
            continue
        name = stem(source, variant)
        ours, theirs = data.get("motore", name), data.get("lr", name)
        check_shapes(name, ours.shape, theirs.shape, exact=source in CHARTS)
        rows = []  # (tono, differenza stop, differenza saturazione, differenza tinta o None)
        if source in CHARTS:
            o, t = (_patches(x, info["items"], info["patch"]) for x in (ours, theirs))
            zero = _patches(data.get("motore", stem(source, "zero")), info["items"], info["patch"])
            ho, ht = (_hsv(x[:, None, :])[:, 0] for x in (o, t))
            for k in range(len(o)):
                hue = None
                if min(ho[k, 1], ht[k, 1]) > HUE_FROM_SAT:
                    hue = (ht[k, 0] - ho[k, 0] + 180) % 360 - 180
                rows.append((float(_tone(zero[k])), float(np.log2(_luminance(t[k]) / _luminance(o[k]))),
                             float(ht[k, 1] - ho[k, 1]), hue))
        else:
            o = _small(ours)
            t = _small(theirs, (o.shape[1], o.shape[0]))
            tone = _tone(_small(data.get("motore", stem(source, "zero")), (o.shape[1], o.shape[0])))
            rows = frame_rows(tone, o, t)
        out = outside(rows, variant)
        worst = max(rows, key=lambda r: abs(r[1]))
        lines.append(f"  {name:42s} {'OK   ' if not out else 'FUORI'} {len(out):3d}/{len(rows):3d}  "
                     f"peggiore {worst[1]:+.3f} stop a {worst[0]:+.1f}; saturazione fino a "
                     f"{max(abs(r[2]) for r in rows):.3f}")
    return lines


def analyze(lot: str) -> None:
    check_sliders(VARIANTS)
    items, out = LOTS[lot], lot_folder(lot)
    known = {p.stem for p in out.glob("*.dng")}
    if not known:
        raise CalibrationError(f"nessun DNG in {out}: prima 'crea {lot}'")
    check_names([stem(s, v) for s, v in items], out / "da_lightroom", known)
    data, verdict = _Data(out), []
    lot_items = set(items)
    lines = [f"Lotto {lot}: Lightroom (TIFF ProPhoto 16 bit) contro motore, solo fotogramma.", ""]
    if lot == "1a-bis":  # servono anche le tavole del lotto 1a: se mancano, read_tiff si ferma
        lines += _statistic_section(data, verdict)
    elif out == OUT:
        lines += _chart_section(lot_items, data, verdict)
        lines += _frame_section(lot_items, data, verdict)
        lines += _tolerance_section(items, data)
    else:  # lotto 3: solo fotogrammi, motore di oggi ("prima" delle formule nuove)
        lines += _tolerance_section(items, data)
    lines += ["", "SINTESI"] + [f"  {v}" for v in verdict]
    (out / f"analisi_{lot}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


GUIDE = """\
Lotto {lot}: {count} DNG da importare ed esportare (elenco in elenco_{lot}.txt)
===================================================================================

FASE 0 - Preferenze di Lightroom
  - Preferenze > Predefinite: "Applica regolazioni tonali automatiche" SPENTO.
  - Importa con "Aggiungi", Impostazioni sviluppo = Nessuna, nessun predefinito.
  - Importa la cartella {folder} (NON le sottocartelle "motore" e
    "da_lightroom"). I DNG gia' importati con un lotto precedente Lightroom li salta.

FASE 1 - Non toccare nessun cursore
  I valori sono gia' nei DNG. Se tocchi qualcosa per sbaglio: Ctrl+Z. (Lo script controlla
  i cursori scritti da Lightroom nei TIFF e si ferma se uno e' diverso.)

FASE 2 - Export (solo i {count} DNG del lotto {lot})
  Seleziona i DNG del lotto, File > Esporta:
    Posizione: cartella {folder}, sottocartella "da_lightroom";
    Nome file: "Nome file" (lo stesso del DNG; niente "-Modifica");
    Formato: TIFF, Compressione: Nessuna, Spazio colore: ProPhoto RGB, Profondita': 16 bit;
    Ridimensiona: NO; Nitidezza in output: NO; Metadati: tutti; Filigrana: no.
  Poi: "lr_calibration.py analizza {lot}".

TIFF attesi in {folder}\\da_lightroom ({count}, nessuno in piu' o in meno;
niente "(1)" o "-Modifica" nel nome):
{expected}
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["crea", "analizza", "grandezze", "canale"])
    parser.add_argument("lot", nargs="?", choices=sorted(LOTS))
    args = parser.parse_args()
    if args.command in ("crea", "analizza") and args.lot is None:
        parser.error("serve il lotto (es. 1a)")
    try:
        if args.command == "grandezze":
            explore()
        elif args.command == "canale":
            channel_check()
        else:
            make(args.lot) if args.command == "crea" else analyze(args.lot)
    except CalibrationError as error:
        print(f"ERRORE: {error}", file=sys.stderr)
        sys.exit(2)
