"""Le curve FISSE di Contrasto e Bianchi tarate sulle foto vere (non fa parte dell'app).

Uso (dalla cartella del progetto):
    .venv\\Scripts\\python.exe scripts\\lr_formula.py tabelle     curve dai TIFF di Lightroom ->
                                                                  src/camera_oscura/resources/tone_sliders.json
    .venv\\Scripts\\python.exe scripts\\lr_formula.py dati_test   misure ridotte per tests/test_tone_tables.py
    .venv\\Scripts\\python.exe scripts\\lr_formula.py prova       motore contro Lightroom, foto di taratura
    .venv\\Scripts\\python.exe scripts\\lr_formula.py valida      lo stesso, foto di VALIDAZIONE

Metodo: per ogni cursore e
ogni valore misurato in Lightroom (Contrasto -100, -50, +42, +100; Bianchi -100, -50, +40, +81,
+100) si ricava dai pixel quasi neutri delle foto "normali" la curva che Lightroom applica,
riportata nel dominio lineare del motore invertendo la spalla delle luci e il profilo Neutro: di
quanti stop si sposta ogni tono (mediana sulle foto). Foto escluse dalle curve (limiti noti,
dichiarati prima delle misure): scan_29 per il Contrasto, scan_28 per i Bianchi positivi. Le
foto di validazione non entrano mai. Il file si scrive gia' monotono.
"""

from __future__ import annotations

import argparse
import json
import sys
from importlib import resources

import cv2
import numpy as np

import lr_calibration as lc
from lr_saturation import SMALL
from camera_oscura.core import highlight_shoulder
from camera_oscura.core.adjustments.tone_tables import (METHOD_BRIGHTEST, METHOD_MEAN, METHOD_RGB_TONE,
                                                        SCHEMA_VERSION, UNIT)
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.render import DEST_TIFF, Settings, develop
from camera_oscura.core.rendering_profiles import default_rendering_profile

RESOURCE = resources.files("camera_oscura") / "resources" / "tone_sliders.json"
TEST_DATA = lc.ROOT / "tests" / "data" / "lr_tone_measures.npz"
TEST_BLOCKS = 6000  # blocchi per foto nel test: bastano per le fasce di tono, file piccolo
GRID = np.arange(-7.0, 4.01, 0.25)  # toni di ingresso, stop rispetto al grigio 18%
WINDOW = 0.25
MIN_PIXELS = 300
PHOTOS_3 = ("scan_26", "scan_29", "scan_30")  # lotto 3: normale, scura, chiara
# cursore: (parola nei nomi, valori misurati, metodo dei negativi, dei positivi, foto)
SLIDERS = {"contrast": ("contrasto", (-100, -50, 42, 100), METHOD_RGB_TONE, METHOD_RGB_TONE, lc.CALIBRATION),
           # metodi del lotto 3 scelti con il controllo (prova_T1..T3.txt):
           # la media dei canali batte il canale piu' alto; Neri negativi "rgb_tone" (saturazione)
           "highlights": ("luci", (-100, -50, 100), METHOD_MEAN, METHOD_MEAN, PHOTOS_3),
           "shadows": ("ombre", (-100, 50, 100), METHOD_MEAN, METHOD_MEAN, PHOTOS_3),
           "whites": ("bianchi", (-100, -50, 40, 81, 100), METHOD_BRIGHTEST, METHOD_RGB_TONE, lc.CALIBRATION),
           "blacks": ("neri", (-100, -50, 100), METHOD_RGB_TONE, METHOD_MEAN, PHOTOS_3)}
# Limiti noti, dichiarati PRIMA delle formule
KNOWN_LIMITS = {("contrast", -1): {"scan_29"}, ("contrast", 1): {"scan_29"}, ("whites", 1): {"scan_28"},
      ("highlights", -1): {"scan_29"}, ("highlights", 1): {"scan_29"}}
# I valori d'uso (lotti 1b e 1c): il test del motore contro Lightroom
TEST_VARIANTS = lc.USED_1B + lc.USED_1C
VALIDATION_TEST_VARIANTS = ("bianchi_p081", "bianchi_p100", "contrasto_p042", "contrasto_m100", "contrasto_p100")
LOT_3_VARIANTS = tuple(dict.fromkeys(lc.TONES_3 + ("luci_p050", "luci_m100_bianchi_m100") + lc.COLORS_3 + lc.MIDDLE_3))


def _name(slider: str, value: int) -> str:
    return f"{SLIDERS[slider][0]}_{'p' if value > 0 else 'm'}{abs(value):03d}"


def _normal(slider: str, value: float) -> list[str]:
    return [f for f in SLIDERS[slider][4] if f not in KNOWN_LIMITS.get((slider, int(np.sign(value))), set())]


class _Grey:
    """La strada dei grigi del motore (spalla + Neutro) e la sua inversa."""

    def __init__(self) -> None:
        self.x = 0.18 * 2.0 ** np.linspace(-12, 5, 6000)
        grey = np.repeat(self.x[:, None, None], 3, axis=2).astype(np.float32)
        self.y = default_rendering_profile().apply(grey, highlights=highlight_shoulder.compress)[:, 0, 0]

    def stops(self, output: np.ndarray) -> np.ndarray:
        return np.log2(np.interp(output, self.y, self.x) / 0.18)


LR_FOLDERS = (lc.OUT_3 / "da_lightroom", lc.LIGHTROOM)  # lotto 3, poi lotti 1a-1c (zeri compresi)


def lr_path(name: str) -> "lc.Path":
    """Il TIFF di Lightroom di `name`: in UNA sola delle cartelle dei lotti (in due = errore: quale vale?)."""
    found = [folder / f"{name}.tif" for folder in LR_FOLDERS if (folder / f"{name}.tif").exists()]
    if len(found) != 1:
        where = ", ".join(str(f) for f in LR_FOLDERS)
        raise lc.CalibrationError(f"{name}.tif: {'manca' if not found else 'presente in due cartelle'} ({where})")
    return found[0]


def _lr_small(name: str, cache: dict, size=None) -> np.ndarray:
    key = (name, size)
    if key not in cache:
        cache[key] = lc._small(lc.read_tiff(lr_path(name), lc.VARIANTS[name.split("-", 1)[1]]), size)
    return cache[key]


def explore_3() -> None:
    """Lotto 3, solo Lightroom (motore non usato): per ogni variante e foto lo spostamento dei pixel
    quasi neutri (come `tabelle`) a ogni stop e il cambio di saturazione dei pixel colorati, per
    fascia di tono. Dice se l'effetto e' uguale tra le foto (curva fissa) e se cambia la saturazione."""
    grey, cache = _Grey(), {}
    tones = GRID[::4]
    lines = ["LOTTO 3, SOLO LIGHTROOM: spostamento dei grigi (stop) e cambio di saturazione dei colori",
             "per tono di partenza (stop dal grigio 18%, dominio del motore); '-' = pochi pixel", ""]
    for variant in lc.TONES_3 + ("luci_p050", "luci_m100_bianchi_m100") + lc.COLORS_3:
        photos = [f for f in lc.CALIBRATION
                  if any((folder / f"{f}-{variant}.tif").exists() for folder in LR_FOLDERS)]
        lines.append(f"{lc.describe(variant)}   (tono: " + " ".join(f"{t:+5.0f}" for t in tones) + ")")
        table = []
        for f in photos:
            zero, var = _lr_small(f"{f}-zero", cache), _lr_small(f"{f}-{variant}", cache)
            hsv0, hsv1 = lc._hsv(zero), lc._hsv(var)
            s0 = grey.stops(lc._luminance(zero))
            s1 = grey.stops(lc._luminance(var))
            neutral, coloured = hsv0[..., 1] < lc.NEUTRAL_SAT, hsv0[..., 1] > 0.2
            shift, dsat = [], []
            for g in tones:
                m = neutral & (np.abs(s0 - g) < 0.5)
                shift.append(float(np.median(s1[m] - s0[m])) if m.sum() >= MIN_PIXELS else np.nan)
                c = coloured & (np.abs(s0 - g) < 0.5)
                dsat.append(float((hsv1[..., 1][c] - hsv0[..., 1][c]).mean()) if c.sum() >= MIN_PIXELS else np.nan)
            table.append(shift)
            lines.append(f"  {f[4:]} grigi " + " ".join(f"{x:+5.2f}" if np.isfinite(x) else "    -" for x in shift))
            lines.append(f"       sat   " + " ".join(f"{x:+5.2f}" if np.isfinite(x) else "    -" for x in dsat))
        rows = np.array(table)
        spread = [np.nanmax(c) - np.nanmin(c) if np.isfinite(c).sum() > 1 else np.nan for c in rows.T]
        lines.append(f"  scarto     " + " ".join(f"{x:5.2f}" if np.isfinite(x) else "    -" for x in spread))
        lines.append("")
    (lc.OUT_3 / "esplora_3.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def _fill(row: np.ndarray) -> np.ndarray:
    """Buchi interni interpolati; oltre i toni misurati la pendenza dell'ultimo stop, al massimo 1.
    shortcut: estrapolazione lineare ai bordi (pochi pixel la' in tutte le foto), da rivedere se un
    test mostra toni estremi sbagliati."""
    ok = np.isfinite(row)
    idx = np.flatnonzero(ok)
    filled = np.interp(GRID, GRID[ok], row[ok])
    lo, hi = idx[0], idx[-1]
    step = 4  # uno stop sulla griglia da 0,25
    for edge, inner, side in ((lo, min(lo + step, hi), GRID < GRID[lo]), (hi, max(hi - step, lo), GRID > GRID[hi])):
        slope = np.clip((filled[edge] - filled[inner]) / (GRID[edge] - GRID[inner] or 1), -1, 1)
        filled[side] = filled[edge] + slope * (GRID[side] - GRID[edge])
    return filled


def derive_tables() -> dict:
    grey, cache = _Grey(), {}
    out = {"schema_version": SCHEMA_VERSION,
           "source": "Lightroom Classic 15.6, pixel quasi neutri di sei foto di un rullino Kodak Gold 200; "
                     "scripts/lr_formula.py tabelle",
           "unit": UNIT, "grid": GRID.tolist(), "sliders": {}}
    lines = ["Curve di Lightroom nel dominio del motore (mediana sulle foto normali), stop di spostamento"]
    for slider, (_word, values, negative, positive, _photos) in SLIDERS.items():
        rows = []
        for value in values:
            per_photo = []
            for f in _normal(slider, value):
                zero, var = _lr_small(f"{f}-zero", cache), _lr_small(f"{f}-{_name(slider, value)}", cache)
                neutral = lc._hsv(zero)[..., 1] < lc.NEUTRAL_SAT
                s0 = grey.stops(lc._luminance(zero[neutral]))
                s1 = grey.stops(lc._luminance(var[neutral]))
                per_photo.append([float(np.median(s1[m] - s0[m])) if (m := np.abs(s0 - g) < WINDOW).sum() >= MIN_PIXELS
                                  else np.nan for g in GRID])
            shift = _fill(np.nanmedian(np.array(per_photo), axis=0))
            # monotona gia' nel file: un tono piu' chiaro resta piu' chiaro (il motore non corregge)
            shift = np.maximum.accumulate(GRID + shift) - GRID
            rows.append(np.round(shift, 4).tolist())
            lines.append(f"  {slider} {value:+4d}: " + " ".join(f"{d:+.2f}" for d in rows[-1][::4]))
        out["sliders"][slider] = {"negative": negative, "positive": positive, "values": list(values), "shifts": rows}
    # Contrasto e Bianchi sono già nel file: rifatti dagli stessi TIFF devono uscire
    # identici, altrimenti qualcosa e' cambiato nei dati o nel metodo
    with resources.as_file(RESOURCE) as path:
        before = json.loads(path.read_text(encoding="utf-8"))["sliders"]
    for slider in ("contrast", "whites"):
        if out["sliders"][slider] != before[slider]:
            raise lc.CalibrationError(f"le curve di {slider} rifatte non sono quelle del file")
    with resources.as_file(RESOURCE) as path:
        previous = json.loads(path.read_text(encoding="utf-8"))
    if "vibrance" in previous:  # la tabella della Vividezza la scrive `vividezza`, qui si conserva
        out["vibrance"] = previous["vibrance"]
    text = json.dumps(out, indent=1) + "\n"
    with resources.as_file(RESOURCE) as path:
        path.write_text(text, encoding="utf-8")
    lines.append(f"  (toni {GRID[::4].tolist()}) -> {RESOURCE}")
    print("\n".join(lines))
    return out


def test_data() -> None:
    """Per il test del motore contro Lightroom (tests/test_tone_tables.py): la stessa misura del
    controllo (`check`: sviluppo a piena risoluzione, POI media fino a circa 800 px), in forma
    campionata per tenere il file piccolo. Per ogni foto TEST_BLOCKS blocchi quadrati presi a caso,
    grandi quanto un pixel a 800 px: del motore i pixel lineari del blocco (il test li sviluppa uno
    per uno e poi fa la media), di Lightroom la media del blocco (TIFF portato alla misura del
    motore: i ritagli differiscono di pochi pixel, nella media non contano). Rimpicciolire PRIMA
    dello sviluppo mescolerebbe toni chiari e scuri (a 128 px scan_29 a +42 dava 0,46 stop
    invece di 0,22; con i pixel singoli il confronto con Lightroom soffre dei ritagli)."""
    cache, arrays = {}, {}
    photos = [(f, lc.ROLL_5, TEST_VARIANTS + tuple(v for v in LOT_3_VARIANTS if _exists(f"{f}-{v}")))
              for f in lc.CALIBRATION]
    photos += [(f, roll, VALIDATION_TEST_VARIANTS + lc.MIDDLE_3) for f, roll in lc.VALIDATION.items()]
    for photo, roll, variants in photos:
        linear = lc._frame_linear(photo, roll, cache)
        h, w = linear.shape[:2]
        side = max(1, round(max(h, w) / SMALL))
        rng = np.random.default_rng(int(photo[4:]))
        rows, cols = rng.integers(0, h - side, TEST_BLOCKS), rng.integers(0, w - side, TEST_BLOCKS)
        offsets = np.arange(side)
        ys = (rows[:, None, None] + offsets[None, :, None]).repeat(side, axis=2).reshape(TEST_BLOCKS, -1)
        xs = (cols[:, None, None] + offsets[None, None, :]).repeat(side, axis=1).reshape(TEST_BLOCKS, -1)
        arrays[f"lin/{photo}"] = linear[ys, xs].astype(np.float16)  # blocchi x pixel del blocco x 3
        for variant in variants:
            lr = lc.read_tiff(lr_path(f"{photo}-{variant}"), lc.VARIANTS[variant])
            lr = cv2.resize(np.ascontiguousarray(lr, dtype=np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
            arrays[f"lr/{photo}-{variant}"] = lr[ys, xs].mean(axis=1, keepdims=True).astype(np.float16)
        del linear
    np.savez_compressed(TEST_DATA, **arrays)
    print(f"Salvato {TEST_DATA} ({TEST_DATA.stat().st_size / 1e6:.2f} MB, {len(arrays)} serie)")


def _is_known_limit(photo: str, variant: str) -> bool:
    return any(photo in KNOWN_LIMITS.get((s, int(np.sign(v))), set()) for s, v in lc.VARIANTS[variant].items())


VIBRANCE_PHOTOS = ("scan_26", "scan_28")  # lotto 3b: normale e satura
VIBRANCE_VALUES = (-100, 50, 100)
VIBRANCE_GRID = np.round(np.arange(0.0, 1.0001, 0.05), 2)
FIT_BLOCKS = 20000
FIT_ROUNDS = 8
MIN_BLOCKS = 40


def _blocks(photo: str, cache: dict):
    """Blocchi grandi come un pixel a 800 px presi a caso (come `dati_test`): pixel lineari del
    motore e posizioni, per la media dei TIFF di Lightroom nello stesso blocco."""
    linear = lc._frame_linear(photo, lc.ROLL_5, cache)
    h, w = linear.shape[:2]
    side = max(1, round(max(h, w) / SMALL))
    rng = np.random.default_rng(int(photo[4:]))
    rows, cols = rng.integers(0, h - side, FIT_BLOCKS), rng.integers(0, w - side, FIT_BLOCKS)
    offsets = np.arange(side)
    ys = (rows[:, None, None] + offsets[None, :, None]).repeat(side, axis=2).reshape(FIT_BLOCKS, -1)
    xs = (cols[:, None, None] + offsets[None, None, :]).repeat(side, axis=1).reshape(FIT_BLOCKS, -1)
    return linear[ys, xs].astype(np.float32), ys, xs, (w, h)


def _lr_blocks(name: str, ys, xs, size) -> np.ndarray:
    lr = lc.read_tiff(lr_path(name), lc.VARIANTS[name.split("-", 1)[1]])
    lr = cv2.resize(np.ascontiguousarray(lr, dtype=np.float32), size, interpolation=cv2.INTER_LINEAR)
    return lr[ys, xs].mean(axis=1, keepdims=True)


def fit_vibrance() -> dict:
    """La tabella della Vividezza dai pixel veri (foto VIBRANCE_PHOTOS, mai la validazione): per
    ogni fascia della saturazione di partenza, correzioni ripetute del guadagno (rapporto delle
    saturazioni HSV, Lightroom su motore) e dello spostamento (differenza di luminanza in stop),
    finche' il motore non coincide con Lightroom in mediana. Scrive la tabella nel file."""
    from camera_oscura.core.adjustments import basic, tone_tables
    film = next(iter(builtin_profiles().values()))
    cache, data = {}, []
    for photo in VIBRANCE_PHOTOS:
        pixels, ys, xs, size = _blocks(photo, cache)
        high, low = pixels.max(axis=2), pixels.min(axis=2)
        s_block = np.clip((high - low) / np.maximum(high, 1e-6), 0, 1).mean(axis=1)
        theirs = {v: _lr_blocks(f"{photo}-{_name_vibrance(v)}", ys, xs, size) for v in VIBRANCE_VALUES}
        data.append((pixels, s_block, theirs))
    gain = np.array([1.0 + v / 100.0 * (1.0 - VIBRANCE_GRID) for v in VIBRANCE_VALUES])  # partenza: formula lineare semplice
    shift = np.zeros_like(gain)
    measured = np.zeros(gain.shape, dtype=bool)
    with resources.as_file(RESOURCE) as path:
        raw = json.loads(path.read_text(encoding="utf-8"))

    def tables() -> tone_tables.ToneTables:
        raw["schema_version"] = tone_tables.SCHEMA_VERSION
        raw["vibrance"] = {"saturation": VIBRANCE_GRID.tolist(), "values": list(VIBRANCE_VALUES),
                           "gain": gain.tolist(), "shift": np.round(shift, 4).tolist()}
        return tone_tables.tables_from_dict(raw)

    original = basic.builtin_tone_tables
    lines = ["VIVIDEZZA: correzioni ripetute (mediana su tutti i blocchi, Lightroom meno motore)"]
    try:
        for round_ in range(FIT_ROUNDS):
            current = tables()
            basic.builtin_tone_tables = lambda: current  # noqa: E731
            worst = []
            for k, value in enumerate(VIBRANCE_VALUES):
                d_lum, ratio, s_all = [], [], []
                for pixels, s_block, theirs in data:
                    ours = develop(pixels, Settings(film, adjustments={"vibrance": float(value)}), DEST_TIFF).pixels
                    ours = ours.mean(axis=1, keepdims=True)
                    so, st = lc._hsv(ours)[:, 0, 1], lc._hsv(theirs[value])[:, 0, 1]
                    yo, yt = lc._luminance(ours)[:, 0], lc._luminance(theirs[value])[:, 0]
                    ok = (yo > 1e-4) & (yt > 1e-4)
                    d_lum.append(np.where(ok, np.log2(np.maximum(yt, 1e-9) / np.maximum(yo, 1e-9)), np.nan))
                    ratio.append(np.where(so > 0.03, st / np.maximum(so, 1e-6), np.nan))
                    s_all.append(s_block)
                d_lum, ratio, s_all = (np.concatenate(x) for x in (d_lum, ratio, s_all))
                for j, s in enumerate(VIBRANCE_GRID):
                    m = np.abs(s_all - s) <= 0.05
                    lum_ok, rat_ok = m & np.isfinite(d_lum), m & np.isfinite(ratio)
                    if lum_ok.sum() >= MIN_BLOCKS:
                        shift[k, j] += np.median(d_lum[lum_ok])
                    if rat_ok.sum() >= MIN_BLOCKS and j > 0:
                        gain[k, j] *= np.median(ratio[rat_ok])
                        measured[k, j] = True
                worst.append(f"{value:+d}: luminanza {np.nanmedian(np.abs(d_lum)):.3f}, "
                             f"saturazione {np.nanmedian(np.abs(ratio - 1)):.3f}")
            # righe lisce (media su tre fasce) e un colore piu' saturo resta piu' saturo
            # (saturazione x guadagno mai in discesa): senza, a +100 il cielo sfumato salterebbe
            for row in (gain, shift):
                row[:, 1:-1] = (row[:, :-2] + row[:, 1:-1] + row[:, 2:]) / 3.0
            gain[:] = np.clip(gain, 0.0, tone_tables.MAX_GAIN)
            gain[:, 0], shift[:, 0] = 1.0, 0.0  # un grigio vero resta com'e' (la Vividezza agisce sui colori)
            out = np.maximum.accumulate(VIBRANCE_GRID[1:] * gain[:, 1:], axis=1)
            gain[:, 1:] = out / VIBRANCE_GRID[1:]  # niente arrotondamento: romperebbe l'ordine
            # fasce senza abbastanza blocchi (saturazioni molto alte): il valore della piu' vicina misurata
            for k in range(len(VIBRANCE_VALUES)):
                idx = np.flatnonzero(measured[k])
                for j in np.flatnonzero(~measured[k])[1:] if idx.size else ():  # j = 0: grigio, nessun guadagno
                    gain[k, j] = gain[k, idx[np.argmin(np.abs(idx - j))]]
            lines.append(f"  giro {round_ + 1}: " + " | ".join(worst))
    finally:
        basic.builtin_tone_tables = original
    raw["vibrance"]["gain"], raw["vibrance"]["shift"] = gain.tolist(), np.round(shift, 4).tolist()
    tone_tables.tables_from_dict(raw)  # il file che si scrive passa i controlli dell'app
    with resources.as_file(RESOURCE) as path:
        path.write_text(json.dumps(raw, indent=1) + "\n", encoding="utf-8")
    for k, value in enumerate(VIBRANCE_VALUES):
        lines.append(f"  {value:+4d} guadagno " + " ".join(f"{g:.2f}" for g in gain[k][::2]))
        lines.append(f"       spostam. " + " ".join(f"{d:+.2f}" for d in shift[k][::2]))
    lines.append(f"  (saturazione di partenza {VIBRANCE_GRID[::2].tolist()}) -> {RESOURCE}")
    (lc.OUT_3 / "vividezza.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return raw


def _name_vibrance(value: int) -> str:
    return f"vividezza_{'p' if value > 0 else 'm'}{abs(value):03d}"


def as_tiff16(linear: np.ndarray) -> np.ndarray:
    """Il motore alla precisione di un TIFF ProPhoto 16 bit (gamma 1,8), come l'export di
    Lightroom con cui si confronta: sotto il primo gradino e' zero per tutti e due (Neri -100,
    lotto 3: Lightroom scrive 0, il motore 10^-9, e il rapporto dava -12 stop)."""
    encoded = np.round(np.clip(linear, 0.0, 1.0) ** (1.0 / lc.TIFF_GAMMA) * 65535.0) / 65535.0
    return (encoded ** lc.TIFF_GAMMA).astype(np.float32)


def _exists(name: str) -> bool:
    return any((folder / f"{name}.tif").exists() for folder in LR_FOLDERS)


def check(photos, rolls: dict[str, str], variants=None) -> list[str]:
    """Il motore (core/adjustments/basic.apply_tone, curve dal file) contro Lightroom. `variants`:
    solo queste (di partenza tutte quelle esportate)."""
    film = next(iter(builtin_profiles().values()))
    lines = ["Motore contro Lightroom. Per ogni foto e variante: fasce fuori tolleranza, peggiore",
             "luminanza (stop) e saturazione sui toni medi; 'prima' = motore prima delle curve nuove",
             "(TIFF in motore/ del lotto). LN = limite noto (nessuna tolleranza).", ""]
    cache, totals = {}, {"prima": 0, "adesso": 0, "fasce": 0}
    for photo in photos:
        linear = lc._frame_linear(photo, rolls.get(photo, lc.ROLL_5), cache)
        zero = lc._small(develop(linear, Settings(film, adjustments={}), DEST_TIFF).pixels)
        tone, size = lc._tone(zero), (zero.shape[1], zero.shape[0])
        for variant in [v for v in (variants or lc.VARIANTS) if v != "zero" and _exists(f"{photo}-{v}")]:
            name = f"{photo}-{variant}"
            path = lr_path(name)
            theirs = lc._small(lc.read_tiff(path, lc.VARIANTS[variant]), size)
            before = lc._small(lc.read_tiff(path.parent.parent / "motore" / f"{name}.tif"), size)
            now = lc._small(as_tiff16(develop(linear, Settings(film, adjustments=dict(lc.VARIANTS[variant])),
                                              DEST_TIFF).pixels))
            rows = {k: lc.frame_rows(tone, x, theirs) for k, x in (("prima", before), ("adesso", now))}
            known = _is_known_limit(photo, variant)
            cells = []
            for k, r in rows.items():
                mid = [x for x in r if lc.MID_TONES[0] <= x[0] <= lc.MID_TONES[1]]
                bad = len(lc.outside(r, variant))
                if not known:
                    totals[k] += bad
                cells.append(f"{k} {bad}/{len(r)} {max(abs(x[1]) for x in mid):.3f} {max(abs(x[2]) for x in mid):.3f}")
            if not known:
                totals["fasce"] += len(rows["adesso"])
            lines.append(f"  {name:40s} {'LN ' if known else '   '}" + " | ".join(cells))
            if not known:
                for t, dl, ds, dh in lc.outside(rows["adesso"], variant):
                    lines.append(f"      fuori: tono {t:+.0f}, luminanza {dl:+.3f}, saturazione {ds:+.3f}"
                                 + (f", tinta {dh:+.1f}" if dh is not None else ""))

    lines += ["", f"Foto normali: fasce fuori tolleranza prima {totals['prima']}, adesso {totals['adesso']} "
              f"su {totals['fasce']}"]
    return lines


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["tabelle", "dati_test", "prova", "valida", "esplora3", "prova3", "valida3", "vividezza"])
    args = parser.parse_args()
    try:
        if args.command == "vividezza":
            fit_vibrance()
        elif args.command == "esplora3":
            explore_3()
        elif args.command == "tabelle":
            derive_tables()
        elif args.command == "dati_test":
            test_data()
        elif args.command in ("prova3", "valida3"):
            photos = PHOTOS_3 + ("scan_28",) if args.command == "prova3" else tuple(lc.VALIDATION)
            report = check(photos, lc.VALIDATION, LOT_3_VARIANTS)
            (lc.OUT_3 / f"{args.command}_motore.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
            print("\n".join(report))
        else:
            photos = lc.CALIBRATION if args.command == "prova" else tuple(lc.VALIDATION)
            report = check(photos, lc.VALIDATION)
            (lc.OUT / f"{args.command}_motore.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
            print("\n".join(report))
    except lc.CalibrationError as error:
        print(f"ERRORE: {error}", file=sys.stderr)
        sys.exit(2)
