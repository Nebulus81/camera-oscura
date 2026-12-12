"""Comando da riga di comando: converte un rullino intero, anche prima
dell'interfaccia (rete di sicurezza).

Uso:
    python -m camera_oscura.cli convert --roll rullino.json --out <cartella>
    python -m camera_oscura.cli convert <cartella delle scansioni> --film kodak-gold-200 \\
        [--flat <campo piatto>] [--base-file <scatto di pellicola vuota>] --out <cartella>

Il file del rullino è descritto in core/roll_batch.py (sessioni con campo piatto e base,
fotogrammi con la scansione scelta e la rotazione, metadati del rullino). Per ogni fotogramma
scrive un DNG (sviluppo e ritaglio come metadati) e un JPEG (sviluppo nei pixel, sRGB,
nitidezza leggera), entrambi con i metadati del rullino, poi:
- provino.jpg: le miniature numerate, con gli avvisi;
- riepilogo.txt (e riepilogo.json): avvisi del rullino, delle basi e di ogni fotogramma;
- livelli_rullino.json: l'analisi del rullino usata.
Con --only NOME (ripetibile) riconverte solo quei fotogrammi: le misure del rullino si
rifanno (stessi livelli), provino e riepilogo restano del rullino intero.

Il comando non ha logica sua: misure in core/roll_batch.py, conversione in core/render.py,
file in core/export/.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from camera_oscura.core.export.contact_sheet import Cell, contact_sheet
from camera_oscura.core.export.defaults import QUALITY_CHOICES, builtin_export_defaults
from camera_oscura.core.export.files import SPACE_ADOBE_RGB, SPACE_SRGB
from camera_oscura.core.export.frame_export import FORMAT_DNG, ExportOptions, export_frame
from camera_oscura.core import native
from camera_oscura.core.film_profiles import builtin_profiles
from camera_oscura.core.geometry import GeometrySettings
from camera_oscura.core.render import Settings
from camera_oscura.core.roll_batch import (
    FrameSpec,
    MeasuredRoll,
    RollSpecError,
    folder_roll_spec,
    load_roll_spec,
    measure_roll,
)

WARN_NOT_CALIBRATED = "film_profile_not_calibrated"  # profilo pellicola non misurato
SUMMARY_JSON = "riepilogo.json"


def _quality(text: str) -> int:
    choices = builtin_export_defaults().jpeg_quality
    if text in choices:
        return choices[text]
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"qualità: {', '.join(QUALITY_CHOICES)} o un numero 1-100") from None
    if not 1 <= value <= 100:
        raise argparse.ArgumentTypeError("qualità: un numero 1-100")
    return value


def _convert_frame(measured: MeasuredRoll, frame: FrameSpec, out: Path, quality: int,
                   color_space: str, long_side: int | None) -> dict:
    """DNG e JPEG di un fotogramma; restituisce la riga del riepilogo."""
    start = time.perf_counter()
    profile = builtin_profiles()[measured.spec.film_profile]
    settings = Settings(profile, geometry=GeometrySettings(rotation=frame.rotation))
    options = ExportOptions(FORMAT_DNG, also_jpeg=True, long_side=long_side, jpeg_quality=quality,
                            color_space=color_space)
    # stessa sequenza della finestra Esporta; metadati del rullino in tutti
    done = export_frame(measured.scan_for(frame), settings, options, out, frame.name,
                        measured.spec.metadata_for(frame))  # i dati del fotogramma sopra quelli del rullino
    lights = done.highlights
    return {
        "baseline_exposure": round(done.baseline_exposure, 3),
        "recoverable_percent": round(lights.recoverable_percent, 3),
        "lost_percent": round(lights.lost_percent, 4),
        "headroom_stops": lights.headroom_stops,
        "seconds": round(time.perf_counter() - start, 1),
    }


def _frame_warnings(measured: MeasuredRoll, name: str) -> list[str]:
    warnings = list(measured.frames[name].warnings)
    if name in measured.roll.excluded:
        warnings.append(f"roll_excluded:{measured.roll.excluded[name]}")
    return warnings


def _write_summary(measured: MeasuredRoll, records: dict, out: Path) -> None:
    spec = measured.spec
    profile = builtin_profiles()[spec.film_profile]
    roll = measured.roll
    lines = [f"Profilo pellicola: {profile.name} ({spec.film_profile})"
             + ("" if profile.calibrated else f"  [{WARN_NOT_CALIBRATED}]"),
             f"Analisi del rullino: {len(roll.used)} fotogrammi usati, avvisi: {', '.join(roll.warnings) or '-'}; "
             f"nero da {roll.black_from}, bianco da {roll.white_from}"]
    if roll.excluded:
        lines.append("Esclusi dall'analisi: " + ", ".join(f"{k} ({v})" for k, v in roll.excluded.items()))
    for name, warnings in measured.flat_warnings.items():
        if warnings:
            used = "usato" if name in measured.flats else "NON usato"
            lines.append(f"Campo piatto {name} ({used}): avvisi {', '.join(warnings)}")
    for name, base in measured.session_bases.items():
        rgb = ", ".join(f"{v:.4f}" for v in base.rgb)
        source = "scatto di base" if spec.sessions[name].base_file else "mediana dei fotogrammi"
        lines.append(f"Base {name} ({source}): {rgb}; avvisi: {', '.join(measured.base_warnings.get(name, [])) or '-'}")
    lines.append("")
    cells = []
    for number, frame in enumerate(spec.frames, start=1):
        record = records.get(frame.name, {})
        warnings = _frame_warnings(measured, frame.name)
        title = f"{number} · {frame.name}" + (f" · {frame.label}" if frame.label else "")
        if record.get("error"):
            lines.append(f"{title}: ERRORE {record['error']}")
            warnings = ["ERRORE"] + warnings
        elif record:
            lines.append(f"{title}: avvisi {', '.join(warnings) or '-'}; luci {record['recoverable_percent']}% "
                         f"recuperabili, {record['lost_percent']}% perse, margine {record['headroom_stops']} stop; "
                         f"esposizione di base {record['baseline_exposure']:+.3f}; {record['seconds']} s")
        else:
            lines.append(f"{title}: non convertito")
        cells.append(Cell(out / f"{frame.name}.jpg" if record and not record.get("error") else None, title, warnings))
    (out / "riepilogo.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    contact_sheet(cells, out / "provino.jpg")


def convert_command(args: argparse.Namespace) -> int:
    try:
        if args.roll is not None:
            spec = load_roll_spec(args.roll)
        else:
            if args.folder is None or args.film is None:
                print("Serve --roll oppure una cartella con --film")
                return 2
            spec = folder_roll_spec(args.folder, args.film, args.flat, args.base_file)
    except RollSpecError as error:
        print(f"File del rullino non valido: {error}")
        return 2
    names = {f.name for f in spec.frames}
    unknown = sorted(set(args.only) - names)
    if unknown:
        print(f"Fotogrammi non nel rullino: {', '.join(unknown)}")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    start = time.perf_counter()
    print(f"Misura del rullino ({len(spec.frames)} fotogrammi)...")
    measured = measure_roll(spec)
    levels = measured.roll.to_dict()
    levels["session_bases"] = {s: list(b.rgb) for s, b in measured.session_bases.items()}
    (out / "livelli_rullino.json").write_text(json.dumps(levels, indent=1), encoding="utf-8")

    summary_path = out / SUMMARY_JSON
    records = {}
    if args.only and summary_path.exists():
        records = json.loads(summary_path.read_text(encoding="utf-8"))
    chosen = [f for f in spec.frames if not args.only or f.name in args.only]
    for i, frame in enumerate(chosen, start=1):
        try:
            records[frame.name] = _convert_frame(measured, frame, out, args.quality, args.color_space, args.long_side)
            print(f"[{i}/{len(chosen)}] {frame.name}: {records[frame.name]['seconds']} s")
        except Exception as error:  # un file rotto non ferma il rullino: va nel riepilogo
            records[frame.name] = {"error": f"{type(error).__name__}: {error}"}
            print(f"[{i}/{len(chosen)}] {frame.name}: ERRORE {records[frame.name]['error']}")
        summary_path.write_text(json.dumps(records, indent=1), encoding="utf-8")
    _write_summary(measured, records, out)
    failed = [n for n, r in records.items() if r.get("error")]
    print(f"Fatto in {time.perf_counter() - start:.0f} s; errori: {', '.join(failed) or 'nessuno'}. "
          f"Riepilogo in {out / 'riepilogo.txt'}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m camera_oscura.cli", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    c = commands.add_parser("convert", help="converte un rullino: DNG + JPEG + provino")
    c.add_argument("folder", nargs="?", type=Path, help="cartella delle scansioni (una sessione)")
    c.add_argument("--roll", type=Path, help="file del rullino (JSON, vedi core/roll_batch.py)")
    c.add_argument("--film", help="profilo pellicola (es. kodak-gold-200), con una cartella")
    c.add_argument("--flat", type=Path, help="campo piatto della sessione, con una cartella")
    c.add_argument("--base-file", type=Path, help="scatto di pellicola vuota, con una cartella")
    c.add_argument("--out", type=Path, required=True, help="cartella di destinazione")
    c.add_argument("--only", action="append", default=[], metavar="NOME",
                   help="riconverte solo questo fotogramma (nome del file senza estensione; ripetibile)")
    c.add_argument("--quality", type=_quality, default=None,
                   help=f"qualità JPEG: {', '.join(QUALITY_CHOICES)} o 1-100 (di partenza dai dati)")
    c.add_argument("--color-space", choices=[SPACE_SRGB, SPACE_ADOBE_RGB], default=SPACE_SRGB)
    c.add_argument("--long-side", type=int, default=None, help="lato lungo del JPEG in pixel (es. 2160)")
    args = parser.parse_args(argv)
    # Motore di calcolo dalla sola variabile CAMERA_OSCURA_ENGINE (niente preferenze dell'app qui):
    # i problemi (modulo Rust mancante, valore sbagliato) si scrivono sullo schermo, si usa Python
    native.configure(report=lambda text: print(text, file=sys.stderr))
    if args.quality is None:
        d = builtin_export_defaults()
        args.quality = d.jpeg_quality[d.jpeg_default_quality]
    return convert_command(args)


if __name__ == "__main__":
    sys.exit(main())
