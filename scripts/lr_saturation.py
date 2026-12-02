"""Lightroom più saturo dell'anteprima? (SOLO misura, motore invariato)

Uso (dalla cartella del progetto):
    .venv\\Scripts\\python.exe scripts\\lr_saturation.py            crea DNG, TIFF del motore, istruzioni
    .venv\\Scripts\\python.exe scripts\\lr_saturation.py analizza   confronta con i TIFF di Lightroom

Il rullino, le misure e la geometria vengono da un catalogo dell'app (letto in SOLA LETTURA:
le stesse misure usate dall'export della finestra). I DNG si
scrivono con la stessa funzione della finestra Esporta e del comando del rullino
(core/export/frame_export.export_frame); i TIFF ProPhoto 16 bit del motore con la stessa
funzione (= ciò che mostra l'anteprima, a piena risoluzione).

Varianti: (a) cursori a zero, (b) Vividezza +31, (c) Saturazione +31, (d) Contrasto +42,
(e) un caso combinato, (f) come (e) senza Vividezza. Grana sempre 0, profilo Neutro.
Fotogrammi: scan_26 (cielo e facciata) e scan_28 (colori saturi gialli e verdi, i colori
più saturi del rullino secondo le miniature).

"crea" scrive in output/lr_saturazione/: <nome>.dng, motore/<nome>.tif, motore/<nome>.jpg,
controllo_file.txt (XMP, profilo, esposizione di base) e ISTRUZIONI_Lightroom.txt.
"analizza" legge da_lightroom/<nome>.tif e scrive confronto.txt. Non fa parte dell'app.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import zlib
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import tifffile

from camera_oscura.core.color import PROPHOTO_LUMINANCE
from camera_oscura.core.export.frame_export import FORMAT_DNG, FORMAT_TIFF, ExportOptions, export_frame
from camera_oscura.core.export.xmp import development_xmp
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.geometry import GeometrySettings
from camera_oscura.core.render import DEST_DNG, Settings, convert, develop
from camera_oscura.core.roll_batch import measured_from_dict, roll_spec_from_dict
from camera_oscura.core.settings_io import settings_from_dict

ROOT = Path(__file__).parent.parent
OUT = ROOT / "output" / "lr_saturazione"
APPDATA = Path(os.path.expandvars(r"%APPDATA%\CameraOscura"))
ROLL_NAME = "Rullino 1:1"
FRAMES = ("scan_26", "scan_28")
ZERO_GRAIN = {"grain_amount": 0.0, "grain_size": 25.0, "grain_roughness": 50.0}
COMBINED = {"temperature": 5400.0, "tint": 10.0, "exposure": -0.31, "contrast": 42.0, "highlights": -24.0,
         "shadows": 0.0, "whites": 81.0, "blacks": -15.0, "vibrance": 31.0, "saturation": 0.0}
VARIANTS = {
    "a_zero": {},
    "b_vividezza31": {"vibrance": 31.0},
    "c_saturazione31": {"saturation": 31.0},
    "d_contrasto42": {"contrast": 42.0},
    "e_combined": COMBINED,
    "f_combined_senza_vividezza": {**COMBINED, "vibrance": 0.0},
    # Secondo set: un cursore alla volta per la luminosita' del caso (e)
    "g_bianchi81": {"whites": 81.0},
    "h_esposizione_meno031": {"exposure": -0.31},
    "i_luci_meno24": {"highlights": -24.0},
    "j_neri_meno15": {"blacks": -15.0},
    "k_temperatura5400": {"temperature": 5400.0, "tint": 10.0},
}
SMALL = 800
TIFF_GAMMA = 461 / 256  # ProPhoto dei nostri TIFF; Lightroom esporta con gamma pura 1,80078 = 461/256


def _catalog(roll_name: str = ROLL_NAME):
    """Rullino, misure e impostazioni da un catalogo dell'app, in sola lettura."""
    db = sqlite3.connect(f"file:{APPDATA / 'catalog.sqlite'}?mode=ro", uri=True)
    roll_id, root, spec = db.execute("SELECT id, root, spec FROM rolls WHERE name = ?", (roll_name,)).fetchone()
    stored = {n: json.loads(s) for n, s in db.execute(
        "SELECT name, settings FROM frames WHERE roll_id = ?", (roll_id,)) if s}
    db.close()
    spec = roll_spec_from_dict(json.loads(spec), Path(root), missing_frames_ok=True)
    measures = json.loads((APPDATA / "catalog_previews" / "thumbnails" / str(roll_id) / "measures.json")
                          .read_text(encoding="utf-8"))
    return spec, measured_from_dict(spec, measures), stored


def _xmp_lines(path: Path) -> list[str]:
    with tifffile.TiffFile(path) as tif:
        xmp = bytes(tif.pages[0].tags[700].value).decode("utf-8")
    return [line.strip() for line in xmp.splitlines() if ":" in line and "=" in line]


def _dng_facts(path: Path) -> str:
    with tifffile.TiffFile(path) as tif:
        tags = tif.pages[0].tags
        num, den = tags[50730].value  # BaselineExposure
        name = tags[50936].value if 50936 in tags else "-"  # ProfileName
        curve = np.asarray(tags[50940].value) if 50940 in tags else None  # ProfileToneCurve
        neutral = tags[50728].value  # AsShotNeutral
    curve_txt = f"{len(curve) // 2} punti, crc32 {zlib.crc32(curve.tobytes()):08x}" if curve is not None else "-"
    return (f"BaselineExposure {num / den:+.3f}, ProfileName {name!r}, ProfileToneCurve {curve_txt}, "
            f"AsShotNeutral {neutral}")


def make() -> None:
    spec, measured, stored = _catalog()
    frames = {f.name: f for f in spec.frames}
    (OUT / "motore").mkdir(parents=True, exist_ok=True)
    checks = []
    for name in FRAMES:
        # impostazioni salvate nel catalogo, o quelle di partenza (Catalog.frame_settings)
        base = (settings_from_dict(stored[name]) if name in stored else
                Settings(builtin_profiles()[spec.film_profile], geometry=GeometrySettings(rotation=frames[name].rotation)))
        scan = measured.scan_for(frames[name])
        for variant, sliders in VARIANTS.items():
            settings = replace(base, adjustments={**sliders, **ZERO_GRAIN})
            stem = f"{name}_{variant}"
            # gia' fatto (primo set): non si riscrive cio' che e' gia' stato importato
            if not ((OUT / f"{stem}.dng").exists() and (OUT / "motore" / f"{stem}.tif").exists()):
                export_frame(scan, settings, ExportOptions(FORMAT_DNG, also_jpeg=False), OUT, stem, spec.metadata)
                export_frame(scan, settings, ExportOptions(FORMAT_TIFF, also_jpeg=True), OUT / "motore", stem,
                             spec.metadata)
                print(f"Salvati {stem}.dng e motore/{stem}.tif")
            checks.append(f"{stem}.dng: {_dng_facts(OUT / f'{stem}.dng')}")
        # XMP della finestra contro quello senza metadati (development_xmp): stesse
        # impostazioni di (e); dice quali campi sono stati aggiunti dai metadati
        settings = replace(base, adjustments={**COMBINED, **ZERO_GRAIN})
        converted = convert(scan, settings, DEST_DNG)
        rendered = develop(converted.pixels, settings, DEST_DNG, converted.baseline_exposure, converted.framing)
        plain = {line.split("=")[0]: line for line in development_xmp(
            rendered.xmp, rendered.rendering_profile.name).decode("utf-8").splitlines()
            if ":" in line and "=" in line}
        ours = {line.split("=")[0]: line for line in _xmp_lines(OUT / f"{name}_e_combined.dng")}
        same = [k for k in plain if k.strip() in {o.strip() for o in ours} and plain[k].strip() == ours.get(k.strip(), "")]
        diff_lines = [f"    solo senza metadati: {v.strip()}" for k, v in plain.items() if v.strip() not in ours.values()]
        diff_lines += [f"    solo finestra: {v}" for k, v in ours.items() if v not in {s.strip() for s in plain.values()}]
        checks.append(f"{name}: XMP finestra (e) contro development_xmp senza metadati: "
                      f"{len(same)} campi uguali\n" + "\n".join(diff_lines))
        del scan, converted, rendered
    (OUT / "controllo_file.txt").write_text("\n".join(checks) + "\n", encoding="utf-8")
    (OUT / "ISTRUZIONI_Lightroom.txt").write_text(GUIDE, encoding="utf-8")
    print("\n".join(checks))


# --------------------------------------------------------------------------- analisi
def _read_tiff(path: Path) -> np.ndarray:
    data = tifffile.imread(path).astype(np.float64)[..., :3] / 65535.0
    return data ** TIFF_GAMMA  # ProPhoto lineare


def _small(image: np.ndarray, size=None) -> np.ndarray:
    h, w = image.shape[:2]
    if size is None:
        scale = SMALL / max(h, w)
        size = (max(1, round(w * scale)), max(1, round(h * scale)))
    return cv2.resize(np.ascontiguousarray(image, dtype=np.float32), size, interpolation=cv2.INTER_AREA)


def _hsv(linear: np.ndarray) -> np.ndarray:
    """HSV dei valori ProPhoto codificati (gamma 1,8, come nei TIFF): H in gradi, S e V 0..1."""
    encoded = np.clip(linear, 0, 1) ** (1 / TIFF_GAMMA)
    return cv2.cvtColor(encoded.astype(np.float32), cv2.COLOR_RGB2HSV)


def _stats(linear: np.ndarray, mask: np.ndarray) -> dict:
    pixels = linear[mask]
    hsv = _hsv(linear)[mask]
    angle = np.deg2rad(hsv[:, 0])
    weight = hsv[:, 1]  # tinta media pesata sulla saturazione (i grigi non hanno tinta)
    hue = np.rad2deg(np.arctan2((np.sin(angle) * weight).sum(), (np.cos(angle) * weight).sum())) % 360
    return {"rgb": pixels.mean(axis=0), "sat": float(hsv[:, 1].mean()), "hue": float(hue),
            "y": float(np.median(pixels @ PROPHOTO_LUMINANCE))}


def _fmt(s: dict) -> str:
    r, g, b = s["rgb"]
    return f"RGB lin {r:.3f} {g:.3f} {b:.3f} | Y med {s['y']:.3f} | sat {s['sat']:.3f} | tinta {s['hue']:5.1f}°"


def _regions(reference: np.ndarray) -> dict[str, np.ndarray]:
    """Zone fisse per fotogramma, dalla variante (a) del motore: "freddo" (cielo: blu più alto
    del rosso) e "caldo" (facciata, foglie: rosso più alto del blu), escluse ombre e luci piene."""
    y = reference @ PROPHOTO_LUMINANCE
    usable = (y > 0.02) & (reference.max(axis=2) < 0.98)
    r, b = reference[..., 0], reference[..., 2]
    return {"tutto": usable, "freddo": usable & (b > r * 1.05), "caldo": usable & (r > b * 1.15)}


def analyze() -> None:
    lines = ["Lightroom (export TIFF ProPhoto 16 bit) contro motore (TIFF ProPhoto 16 bit), solo fotogramma.",
             "Zone dalla variante (a) del motore: freddo = toni freddi, caldo = toni caldi.",
             "sat = saturazione HSV media sui valori codificati gamma 1,8; tinta = angolo HSV medio",
             "pesato sulla saturazione; Y med = luminanza mediana lineare.", ""]
    for name in FRAMES:
        ours_a = OUT / "motore" / f"{name}_a_zero.tif"
        if not ours_a.exists():
            lines.append(f"{name}: manca {ours_a}")
            continue
        reference = _small(_read_tiff(ours_a))
        regions = _regions(reference)
        size = reference.shape[1::-1]
        deltas = {}
        for variant in VARIANTS:
            stem = f"{name}_{variant}"
            lr_path = OUT / "da_lightroom" / f"{stem}.tif"
            if not lr_path.exists():
                lines.append(f"{stem}: manca da_lightroom/{lr_path.name}")
                continue
            ours = _small(_read_tiff(OUT / "motore" / f"{stem}.tif"))
            theirs_full = _read_tiff(lr_path)
            aspect = (theirs_full.shape[1] / theirs_full.shape[0], ours.shape[1] / ours.shape[0])
            theirs = _small(theirs_full, size)
            lines.append(f"{stem}  (proporzioni Lightroom {aspect[0]:.3f}, motore {aspect[1]:.3f})")
            for region, mask in regions.items():
                a, b = _stats(ours, mask), _stats(theirs, mask)
                dy = np.log2(b["y"] / a["y"]) if a["y"] > 0 else float("nan")
                dh = (b["hue"] - a["hue"] + 180) % 360 - 180
                deltas[(variant, region)] = (b["sat"] - a["sat"], dh, dy)
                lines.append(f"  {region:6} ({100 * mask.mean():4.1f}%) motore    {_fmt(a)}")
                lines.append(f"  {'':6}          Lightroom {_fmt(b)}")
                lines.append(f"  {'':6}          differenza LR-motore: sat {b['sat'] - a['sat']:+.3f}, tinta "
                             f"{dh:+.1f}°, luminanza {dy:+.2f} stop")
            lines.append("")
        if ("a_zero", "tutto") in deltas:
            lines.append(f"{name}: DOVE NASCE LA DIFFERENZA (sat, tinta, stop di LR-motore, per zona)")
            for variant in VARIANTS:
                row = [f"{r}: {deltas[(variant, r)][0]:+.3f} {deltas[(variant, r)][1]:+.1f}° "
                       f"{deltas[(variant, r)][2]:+.2f}" for r in regions if (variant, r) in deltas]
                lines.append(f"  {variant:24} " + " | ".join(row))
            sat_a = deltas[("a_zero", "tutto")][0]
            lines.append(f"  (a) a cursori fermi: sat {sat_a:+.3f} -> "
                         + ("differenza GIA' a zero: possibile errore, da indagare" if abs(sat_a) > 0.02
                            else "a zero coincidono: la differenza nasce dai cursori"))
            lines.append("")
    text = "\n".join(lines) + "\n"
    (OUT / "confronto.txt").write_text(text, encoding="utf-8")
    print(text)


GUIDE = """\
Lightroom piu' saturo dell'anteprima? - Prova di misura
===========================================================================

Cosa si misura: per due fotogrammi (scan_26 e scan_28) sei DNG ciascuno,
scritti dalla stessa funzione della finestra Esporta, con questi cursori (grana 0, Neutro):
  a_zero                    tutti i cursori a zero (temperatura e tinta "come scattato")
  b_vividezza31             solo Vividezza +31
  c_saturazione31           solo Saturazione +31
  d_contrasto42             solo Contrasto +42
  e_combined                   Temp 5400, Esposizione -0,31, Contrasto +42, Luci -24, Ombre 0,
                            Bianchi +81, Neri -15, Vividezza +31, Saturazione 0
  f_combined_senza_vividezza   come e_combined ma Vividezza 0
Secondo set (un cursore alla volta, per la luminosita' del caso e_combined):
  g_bianchi81               solo Bianchi +81
  h_esposizione_meno031     solo Esposizione -0,31
  i_luci_meno24             solo Luci -24
  j_neri_meno15             solo Neri -15
  k_temperatura5400         solo Temperatura 5400 (Tinta +10, come scattato)
  Per il secondo set: importa e esporta SOLO i 10 DNG nuovi (g...k), stesse impostazioni.
Nella cartella "motore" ci sono i TIFF (e i JPEG, da guardare) del nostro motore con gli
stessi valori: sono la nostra anteprima a piena risoluzione.

FASE 0 - Preferenze di Lightroom
  - Preferenze > Predefinite: "Applica regolazioni tonali automatiche" SPENTO.
  - Importa con "Aggiungi", Impostazioni sviluppo = Nessuna, nessun predefinito.
  - Importa SOLO i 12 DNG della cartella output\\lr_saturazione (non la sottocartella "motore").

FASE 1 - Non toccare nessun cursore
  Apri un paio di DNG nello Sviluppo e annota solo se un numero del pannello Base e' diverso
  da quelli sopra (es. Vividezza +31 in b). Non muovere nulla: se tocchi per sbaglio, Ctrl+Z.

FASE 2 - Export per la misura (tutti i 12 DNG)
  Seleziona i 12 DNG, File > Esporta:
    Posizione: cartella output\\lr_saturazione, sottocartella "da_lightroom" (spunta "Metti
      nella sottocartella");
    Nome file: "Nome file" (lo stesso del DNG);
    Formato: TIFF, Compressione: Nessuna, Spazio colore: ProPhoto RGB, Profondita': 16 bit;
    Ridimensiona: NO; Nitidezza in output: NO; Metadati: tutti; Filigrana: no.
  Dimmi quando hai finito: lancio "lr_saturation.py analizza" e guardiamo i numeri insieme.

Nota: il confronto vale solo sui numeri dei TIFF, non sugli screenshot (schermo e gestione
del colore di Lightroom e di Qt sono diversi).
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="crea", choices=["crea", "analizza"])
    make() if parser.parse_args().command == "crea" else analyze()
