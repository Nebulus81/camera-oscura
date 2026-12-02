"""Misura: una tavola di prova DNG per capire cosa fa Lightroom ai toni e ai colori.

Uso (dalla cartella del progetto):
    .venv\\Scripts\\python.exe scripts\\lr_chart.py            crea la tavola
    .venv\\Scripts\\python.exe scripts\\lr_chart.py analizza    confronta con l'export di Lightroom

Perché: in una prova il DNG in Lightroom è sembrato meno saturo dell'anteprima e con molte
meno luci tagliate. La matrice colore del DNG è esatta (verificato) e i modi noti di
applicare la curva non spiegano la saturazione: serve misurare l'uscita vera di Lightroom.
La tavola ha quadrati uniformi con valori noti, nello stesso file "come scattato" con il
profilo Neutro e la stessa esposizione di base del rullino (+1,543):
- riga dei grigi da 9 stop sotto il bianco a 1,5 stop sopra (passi di 1/3 di stop);
- 12 tinte × 3 saturazioni × 5 luminosità (anche sopra il bianco);
- i colori mediani della facciata e del cielo di scan_07.
Quadrati grandi (96 px): si misura solo il centro, così nitidezza e riduzione rumore non
contano. Non fa parte dell'app.

Crea in output/lr_chart/:
- tavola_A_come_scattato.dng, tavola_anteprima.jpg (il nostro motore), tavola_quadrati.json
Con "analizza" legge output/lr_chart/da_lightroom/tavola_A_come_scattato.tif (TIFF 16 bit
ProPhoto esportato da Lightroom) e scrive output/lr_chart/confronto_lightroom.txt.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import tifffile

from camera_oscura.core.color import PROPHOTO_LUMINANCE, PROPHOTO_TO_XYZ_D50, WHITE_D50, XYZ_D50_TO_PROPHOTO
from camera_oscura.core.export.dng import ILLUMINANT_D50, DngColor, write_linear_dng
from camera_oscura.core.export.xmp import development_xmp
from camera_oscura.core.rendering_profiles import default_rendering_profile

from convert_test import save_preview

ROOT = Path(__file__).parent.parent
OUT = ROOT / "output" / "lr_chart"
EXPOSURE = 1.543  # un'esposizione di base tipica con il Neutro
PATCH, COLUMNS = 96, 16
# Colori mediani (dopo l'esposizione di base, ProPhoto lineare) di scan_07
FACADE_AND_SKY = {"facciata": (0.5232, 0.4859, 0.2048), "cielo": (0.1171, 0.1329, 0.1812)}


def patches() -> list[dict]:
    """I quadrati: valori DOPO l'esposizione di base (1,0 = il bianco della curva)."""
    out = []
    for stops in np.arange(-9.0, 1.5 + 1e-9, 1 / 3):
        v = float(2.0**stops)
        out.append({"kind": "grigio", "stops": round(float(stops), 3), "rgb": [v, v, v]})
    for hue in range(0, 360, 30):
        for sat in (0.25, 0.5, 0.8):
            for y in (0.03, 0.09, 0.25, 0.6, 1.4):
                rgb = _hsv(hue / 360, sat)
                rgb = rgb * (y / float(rgb @ PROPHOTO_LUMINANCE))
                if rgb.max() / 2**EXPOSURE > 1.0:  # non entra nei 16 bit del file
                    continue
                out.append({"kind": "colore", "hue": hue, "sat": sat, "y": y, "rgb": rgb.tolist()})
    for name, rgb in FACADE_AND_SKY.items():
        out.append({"kind": name, "rgb": list(rgb)})
    return out


def _hsv(h: float, s: float) -> np.ndarray:
    """Un colore di tinta h e saturazione s (HSV) con il canale più alto = 1."""
    k = (np.array([5.0, 3.0, 1.0]) + h * 6) % 6
    return 1 - s * np.clip(np.minimum(k, 4 - k), 0, 1)


def make() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    items = patches()
    rows = (len(items) + COLUMNS - 1) // COLUMNS
    image = np.full((rows * PATCH, COLUMNS * PATCH, 3), 0.18 / 2**EXPOSURE, dtype=np.float32)
    for i, item in enumerate(items):
        r, c = divmod(i, COLUMNS)
        item["box"] = [r * PATCH, c * PATCH]
        image[r * PATCH:(r + 1) * PATCH, c * PATCH:(c + 1) * PATCH] = np.array(item["rgb"]) / 2**EXPOSURE
    profile = default_rendering_profile()
    color = DngColor(XYZ_D50_TO_PROPHOTO, ILLUMINANT_D50, (1.0, 1.0, 1.0), baseline_exposure=EXPOSURE)
    xmp = development_xmp({"crs:Temperature": 5002.0, "crs:Tint": 10.0}, profile.name)
    write_linear_dng(OUT / "tavola_A_come_scattato.dng", image, color, xmp=xmp, rendering_profile=profile)
    save_preview(profile.apply(image * np.float32(2**EXPOSURE)), OUT / "tavola_anteprima.jpg")
    (OUT / "tavola_quadrati.json").write_text(json.dumps({"exposure": EXPOSURE, "patch": PATCH,
                                                          "items": items}, indent=1), encoding="utf-8")
    print(f"Salvati tavola_A_come_scattato.dng, tavola_anteprima.jpg, tavola_quadrati.json ({len(items)} quadrati)")


def _prophoto_from_tiff(path: Path) -> np.ndarray:
    """Il TIFF ProPhoto di Lightroom -> ProPhoto lineare. Il profilo ICC che Lightroom
    incorpora ("ProPhoto RGB") ha una gamma pura 1,80078 (461/256), senza tratto lineare."""
    data = tifffile.imread(path).astype(np.float64)[..., :3] / 65535.0
    return data ** (461 / 256)


def _lab(pro: np.ndarray) -> tuple[float, float, float]:
    xyz = PROPHOTO_TO_XYZ_D50 @ np.maximum(pro, 0) / WHITE_D50
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    L, a, b = 116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])
    return float(L), float(np.hypot(a, b)), float(np.degrees(np.arctan2(b, a)) % 360)


def analyze() -> None:
    info = json.loads((OUT / "tavola_quadrati.json").read_text(encoding="utf-8"))
    lr = _prophoto_from_tiff(OUT / "da_lightroom" / "tavola_A_come_scattato.tif")
    profile = default_rendering_profile()
    m = info["patch"] // 4
    lines = ["Tavola: nostro motore contro Lightroom (centro di ogni quadrato, ProPhoto lineare)",
             "tipo | ingresso | nostro L C h | Lightroom L C h | dL dC"]
    for item in info["items"]:
        r, c = item["box"]
        theirs = lr[r + m:r + 3 * m, c + m:c + 3 * m].reshape(-1, 3).mean(axis=0)
        ours = profile.apply(np.array(item["rgb"], dtype=np.float32).reshape(1, 1, 3))[0, 0]
        a, b = _lab(ours), _lab(theirs)
        label = {k: item[k] for k in ("stops", "hue", "sat", "y") if k in item}
        lines.append(f"{item['kind']} {label} | {a[0]:5.1f} {a[1]:5.1f} {a[2]:5.1f} | "
                     f"{b[0]:5.1f} {b[1]:5.1f} {b[2]:5.1f} | {b[0] - a[0]:+5.1f} {b[1] - a[1]:+5.1f}")
    (OUT / "confronto_lightroom.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="crea", choices=["crea", "analizza"])
    args = parser.parse_args()
    make() if args.command == "crea" else analyze()
