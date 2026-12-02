"""Script di prova: la catena di conversione vera, dall'inizio alla fine, su un file.

Uso (dalla cartella del progetto):
    .venv\\Scripts\\python.exe scripts\\convert_test.py test_data\\sample_negative.RAF --rotate 3
    .venv\\Scripts\\python.exe scripts\\convert_test.py test_data\\roll\\session_b\\scan_07.CR3 kodak-gold-200 ^
        --flat test_data\\roll\\session_b\\scan_09.CR3 ^
        --roll output\\roll_levels\\livelli_rullino.json

Argomenti:
- il file RAW (negativo);
- il profilo pellicola (facoltativo, senza: "generic-c41");
- --flat CAMPO: il campo piatto della sessione;
- --roll FILE: l'analisi del rullino salvata in JSON. Si usano i suoi
  livelli e la base della sessione del file (la cartella che lo contiene), se c'è;
- --no-roll-levels: la spunta tolta, livelli del solo fotogramma;
- --rotate N (quarti di giro in senso orario) e --flip (Rifletti);
- --set ID=VALORE (ripetibile): un cursore del registro, es. --set exposure=0.5.

Passaggi: lettura RAW lineare -> fotogramma (cercato sulla scansione NON corretta)
-> base (della sessione, o automatica sulla scansione corretta) -> poi la
catena del motore, core/render.py: campo piatto -> ritaglio, prospettiva,
curvatura -> divisione per la base -> livelli (rullino o fotogramma) -> inversione ->
profilo pellicola -> ProPhoto lineare -> bilanciamento canali; lo sviluppo (esposizione di
base, cursori del pannello Base, profilo di resa Neutro) nel DNG diventa metadati
(BaselineExposure, XMP con tutti i cursori e crs:CameraProfile, profilo incorporato),
nell'anteprima va nei pixel. Il DNG ha la scansione intera corretta da
prospettiva e curvatura (bordi veri) e ritaglio, raddrizzamento, rotazione e Rifletti
come metadati (crs:Crop*, tag Orientation); l'anteprima resta il fotogramma ritagliato.

Crea nella cartella output/:
- <nome>_C_positivo.dng   il positivo da aprire in Lightroom (bordi veri, ritaglio
                          attivo e annullabile)
- <nome>_C_anteprima.jpg  anteprima sRGB con esposizione di base e profilo Neutro, come
                          Lightroom
Non fa parte dell'app.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

from camera_oscura.core.color import PROPHOTO_TO_SRGB, apply_matrix, srgb_encode
from camera_oscura.core.export.dng import write_rendered_dng
from camera_oscura.core.film_base import FilmBase
from camera_oscura.core.film_base_auto import find_base_auto
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.flat_field import apply_flat_field, load_flat_field
from camera_oscura.core.geometry import GeometrySettings, detect_frame
from camera_oscura.core.raw_io import load_linear
from camera_oscura.core.render import DEST_DNG, DEST_PREVIEW, Scan, Settings, convert, develop
from camera_oscura.core.roll_analysis import RollAnalysis
from camera_oscura.core.export.jpeg import save_srgb_jpeg

OUTPUT_DIR = Path(__file__).parent.parent / "output"


def _slider(text: str) -> tuple[str, float]:
    """"exposure=0.5" -> ("exposure", 0.5)"""
    key, _, value = text.partition("=")
    try:
        return key.strip(), float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"serve ID=VALORE, non {text!r}") from None


def load_profile(name: str):
    """Il profilo pellicola incorporato con questo id (esce con un messaggio se non c'è)."""
    profiles = builtin_profiles()
    if name not in profiles:
        print(f"Profilo sconosciuto. Disponibili: {', '.join(profiles)}")
        sys.exit(1)
    return profiles[name]


def load_scan(raw_path: Path, flat_path: Path | None, roll_path: Path | None) -> Scan:
    """Legge il RAW e misura ciò che serve alla conversione: fotogramma, campo piatto,
    rullino e base."""
    image = load_linear(raw_path)
    scan, info = image.pixels, image.info
    del image

    # Il fotogramma si cerca sulla scansione NON corretta, con la misura "larga" della
    # base su cui il rilevamento è tarato
    detection = detect_frame(scan, info.xyz_to_camera, find_base_auto(scan, info.xyz_to_camera, wide=True).base)
    print(f"Fotogramma: {'trovato' if detection.found else 'NON trovato'}, avvisi: {detection.warnings() or 'nessuno'}")

    flat = load_flat_field(flat_path) if flat_path else None

    roll = None
    base = None
    if roll_path:
        data = json.loads(Path(roll_path).read_text(encoding="utf-8"))
        roll = RollAnalysis.from_dict(data)
        session = raw_path.parent.name
        if session in data.get("session_bases", {}):
            rgb = tuple(float(v) for v in data["session_bases"][session])
            base = FilmBase(rgb=rgb, variation=0.0, clipped_fraction=0.0, pixel_count=0)
            print(f"Base della sessione {session}: {tuple(round(v, 4) for v in rgb)}")
    if base is None:
        # La base si misura sulla scansione come verrà convertita (corretta, se c'è il campo piatto)
        corrected = apply_flat_field(scan, flat) if flat is not None else scan
        auto = find_base_auto(corrected, info.xyz_to_camera, uniform_light=flat is not None)
        del corrected
        if auto.base is None:
            print("Base non trovata: serve il campione a mano")
            sys.exit(1)
        base = auto.base
        print(f"Base automatica ({auto.method}): {tuple(round(v, 4) for v in base.rgb)}, "
              f"avvisi: {auto.warnings() or 'nessuno'}")
    return Scan(scan, info.xyz_to_camera, detection, base, flat=flat, roll=roll)


def save_preview(prophoto: np.ndarray, path: Path) -> None:
    """Anteprima JPEG sRGB (lato lungo circa 2000 px) di un positivo ProPhoto lineare."""
    step = max(1, max(prophoto.shape[:2]) // 2000)
    small = apply_matrix(np.ascontiguousarray(prophoto[::step, ::step]), PROPHOTO_TO_SRGB)
    preview = np.round(srgb_encode(small) * 255).astype(np.uint8)
    save_srgb_jpeg(Image.fromarray(preview, "RGB"), path, quality=90)
    print(f"Salvato {path}")


def main(args: argparse.Namespace) -> None:
    profile = load_profile(args.profile)
    OUTPUT_DIR.mkdir(exist_ok=True)
    start = time.perf_counter()

    scan = load_scan(args.raw, args.flat, args.roll)
    roll = scan.roll

    # Da qui la catena del motore (core/render.py): una ricetta, più uscite
    settings = Settings(
        profile=profile,
        adjustments=dict(args.set),
        geometry=GeometrySettings(rotation=args.rotate, flip=args.flip),
        use_roll_levels=not args.no_roll_levels,
    )
    print(f"Profilo: {profile.name} (contrasto pellicola {profile.film_gamma}"
          f"{', non calibrato' if not profile.calibrated else ''})")
    converted = convert(scan, settings)  # per l'anteprima: il solo fotogramma
    levels = converted.levels
    source = "rullino" if roll is not None and roll.levels == levels else "fotogramma"
    print(f"Livelli ({source}, densità)  nero:", tuple(round(v, 3) for v in levels.black),
          " bianco:", tuple(round(v, 3) for v in levels.white))

    exposure = converted.baseline_exposure
    print(f"Esposizione di base: {exposure:+.3f} stop (profilo {settings.rendering_profile.name})")
    # Il DNG ha la sua conversione (scansione intera con i bordi veri; ritaglio,
    # raddrizzamento, rotazione e Rifletti come metadati)
    converted_dng = convert(scan, settings, DEST_DNG)
    dng = develop(converted_dng.pixels, settings, DEST_DNG, converted_dng.baseline_exposure,
                  converted_dng.framing)
    del converted_dng, scan
    over = float((dng.pixels > 1.0).mean() * 100)
    dng_path = OUTPUT_DIR / f"{args.raw.stem}_C_positivo.dng"
    write_rendered_dng(dng_path, dng)
    print(f"Salvato {dng_path}  (valori oltre il massimo del file, bordi compresi: {over:.3f}%)")
    lights = converted.highlights  # solo il fotogramma
    print(f"Luci del fotogramma: {lights.recoverable_percent:.2f}% sopra il bianco (recuperabili), "
          f"{lights.lost_percent:.3f}% perse; margine del DNG {lights.headroom_stops} stop "
          f"(BaselineExposure {dng.baseline_exposure:+.3f})")
    f = dng.framing
    print(f"Geometria come metadati: Orientation {f.orientation}, ritaglio "
          f"{'sì' if f.has_crop else 'no'} (alto {f.top:.4f}, sinistra {f.left:.4f}, "
          f"basso {f.bottom:.4f}, destra {f.right:.4f}, angolo {f.angle:+.2f}°)")
    changed = {k: v for k, v in dng.xmp.items() if v != 0}
    print(f"Cursori mossi (nell'XMP ci sono tutti): {changed or 'tutto a zero'}")

    preview = develop(converted.pixels, settings, DEST_PREVIEW, exposure).pixels
    del converted, dng
    save_preview(preview, OUTPUT_DIR / f"{args.raw.stem}_C_anteprima.jpg")
    print(f"Tempo totale: {time.perf_counter() - start:.1f} s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("raw", type=Path)
    parser.add_argument("profile", nargs="?", default="generic-c41")
    parser.add_argument("--flat", type=Path, help="campo piatto della sessione")
    parser.add_argument("--roll", type=Path, help="livelli_rullino.json con l'analisi del rullino")
    parser.add_argument("--no-roll-levels", action="store_true", help="livelli del solo fotogramma")
    parser.add_argument("--rotate", type=int, default=0, choices=[0, 1, 2, 3])
    parser.add_argument("--flip", action="store_true")
    parser.add_argument("--set", type=_slider, action="append", default=[], metavar="ID=VALORE",
                        help="un cursore del registro, es. exposure=0.5 (ripetibile)")
    main(parser.parse_args())
