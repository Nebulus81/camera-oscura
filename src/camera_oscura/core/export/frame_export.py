"""L'export di un fotogramma: la sequenza unica usata dalla finestra Esporta e dal
comando del rullino (cli.py). Nessuna logica di conversione qui: tutto passa da core/render.py
e dai file (write_rendered_dng, write_tiff, write_jpeg).

Formati: un formato principale (DNG, TIFF o JPEG) più, a scelta, un JPEG in aggiunta ("Also a
JPEG"). La spunta "solo fotogramma" vale per tutti i formati (
nel DNG il ritaglio resta un metadato annullabile). La cornice pellicola solo nei JPEG.

Un file scritto a metà (errore, disco pieno) si cancella: nella cartella resta solo ciò che è
completo. Chi chiama decide il nome (`stem`) e cosa fare se il file c'è già (`target_paths`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from camera_oscura.core.export.dng import write_rendered_dng
from camera_oscura.core.export.files import ExportError, SPACE_SRGB, write_jpeg, write_tiff
from camera_oscura.core.export.film_frame import FilmFrame
from camera_oscura.core.export.metadata import RollMetadata
from camera_oscura.core.render import (
    DEST_DNG, DEST_JPEG, DEST_TIFF, ROUTES, HighlightStats, Scan, Settings, convert, develop,
)

FORMAT_DNG, FORMAT_TIFF, FORMAT_JPEG = "dng", "tiff", "jpeg"
MAIN_FORMATS = (FORMAT_DNG, FORMAT_TIFF, FORMAT_JPEG)
SUFFIXES = {FORMAT_DNG: ".dng", FORMAT_TIFF: ".tif", FORMAT_JPEG: ".jpg"}
_DESTINATIONS = {FORMAT_DNG: DEST_DNG, FORMAT_TIFF: DEST_TIFF, FORMAT_JPEG: DEST_JPEG}

LONG_SIDES = (None, 2160, 1080)  # originale / 2160 / 1080

ERR_BAD_FORMAT = "bad_format"
ERR_BAD_FILE_NAME = "bad_file_name"
ERR_UNKNOWN_PLACEHOLDER = "unknown_placeholder"
ERR_FILE_NAME_TOO_LONG = "file_name_too_long"

# Passi di un fotogramma (frame_steps): l'interfaccia li traduce
STEP_CONVERT_DNG = "convert_dng"
STEP_CONVERT = "convert"
STEP_WRITE = {FORMAT_DNG: "write_dng", FORMAT_TIFF: "write_tiff", FORMAT_JPEG: "write_jpeg"}

PLACEHOLDERS = ("{name}", "{roll}", "{n}")
_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
MAX_STEM = 150  # caratteri: con cartella ed estensione resta sotto i 260 di Windows nei casi comuni
DEFAULT_TEMPLATE = ""  # vuoto = ogni file tiene il nome della scansione

# Nomi che Windows non accetta: caratteri vietati, nomi riservati, punto o spazio in fondo
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


@dataclass(frozen=True)
class ExportOptions:
    main_format: str = FORMAT_DNG
    also_jpeg: bool = True
    frame_only: bool = True
    long_side: int | None = None       # None = originale; vale per tutti i formati tranne il DNG
    jpeg_quality: int = 92
    color_space: str = SPACE_SRGB
    compress_dng: bool = False         # spenta di partenza (LibRaw non legge il Deflate)
    write_metadata: bool = True
    film_frame: FilmFrame | None = None  # solo nei JPEG
    frame_text: str = ""
    frame_font: str | None = None  # id di film_frame.json; None = quello di partenza

    def formats(self) -> tuple[str, ...]:
        """I formati da scrivere, in ordine; ExportError `bad_format` se non validi."""
        if self.main_format not in MAIN_FORMATS:
            raise ExportError(ERR_BAD_FORMAT, str(self.main_format))
        if self.also_jpeg and self.main_format != FORMAT_JPEG:
            return self.main_format, FORMAT_JPEG
        return (self.main_format,)


@dataclass(frozen=True)
class FrameExport:
    paths: tuple[Path, ...]
    baseline_exposure: float
    highlights: HighlightStats | None


def check_stem(stem: str) -> str:
    """Il nome del file senza estensione, se Windows lo accetta; altrimenti `bad_file_name`."""
    if (not stem or _FORBIDDEN.search(stem) or stem != stem.rstrip(" .")
            or stem.split(".")[0].upper() in _RESERVED):
        raise ExportError(ERR_BAD_FILE_NAME, repr(stem))
    return stem


def target_paths(folder: Path, stem: str, options: ExportOptions) -> list[Path]:
    """I file che l'export di questo fotogramma scriverà."""
    check_stem(stem)
    return [folder / f"{stem}{SUFFIXES[f]}" for f in options.formats()]


def free_stem(folder: Path, stem: str, options: ExportOptions) -> str:
    """Il primo nome libero: "nome", "nome (2)", "nome (3)"… (nessun file sovrascritto)."""
    candidate, n = stem, 1
    while any(p.exists() for p in target_paths(folder, candidate, options)):
        n += 1
        candidate = f"{stem} ({n})"
    return candidate


def frame_steps(options: ExportOptions) -> list[str]:
    """I passi dell'export di un fotogramma, in ordine (per l'avanzamento e per Annulla, che si
    ferma solo tra un passo e l'altro): conversione e scrittura di ogni formato; TIFF e JPEG
    condividono una conversione."""
    steps, converted = [], False
    for fmt in options.formats():
        if fmt == FORMAT_DNG:
            steps += [STEP_CONVERT_DNG, STEP_WRITE[fmt]]
        else:
            if not converted:
                steps.append(STEP_CONVERT)
                converted = True
            steps.append(STEP_WRITE[fmt])
    return steps


def export_frame(scan: Scan, settings: Settings, options: ExportOptions, folder: Path, stem: str,
                 metadata: RollMetadata | None = None,
                 step: Callable[[str], None] | None = None) -> FrameExport:
    """Scrive i file del fotogramma (vedi in cima al file). Sovrascrive: chi chiama decide prima.

    `step(passo)` si chiama PRIMA di ogni passo di `frame_steps` (avanzamento); se solleva
    un'eccezione (Annulla) l'export si ferma lì: nessun file a metà, quelli finiti restano e chi
    chiama decide se toglierli."""
    settings = replace(settings, frame_only=options.frame_only)
    metadata = metadata if options.write_metadata else None
    notify = step or (lambda _name: None)
    written: list[Path] = []
    developed: dict = {}  # stessa riga di ROUTES = stessi pixel (TIFF e JPEG): una conversione sola
    baseline, lights = 0.0, None
    for fmt, path in zip(options.formats(), target_paths(folder, stem, options)):
        destination = _DESTINATIONS[fmt]
        route = tuple(sorted(ROUTES[destination].items()))
        if fmt == FORMAT_DNG:
            notify(STEP_CONVERT_DNG)
            converted = convert(scan, settings, DEST_DNG)  # scansione intera, bordi veri
            rendered = develop(converted.pixels, settings, DEST_DNG, converted.baseline_exposure,
                               converted.framing)
            baseline, lights = converted.baseline_exposure, converted.highlights
            del converted
            notify(STEP_WRITE[fmt])
            _write(path, lambda: write_rendered_dng(path, rendered, compress=options.compress_dng,
                                                    metadata=metadata))
            del rendered
        else:
            if route not in developed:
                notify(STEP_CONVERT)
                developed.clear()
                converted = convert(scan, settings, destination)
                pixels = develop(converted.pixels, settings, destination, converted.baseline_exposure).pixels
                developed[route] = (pixels, converted.baseline_exposure, converted.highlights)
                del converted
            pixels, baseline, lights = developed[route]
            notify(STEP_WRITE[fmt])
            if fmt == FORMAT_TIFF:
                _write(path, lambda: write_tiff(path, pixels, options.long_side, metadata=metadata))
            else:
                _write(path, lambda: write_jpeg(path, pixels, options.jpeg_quality, options.color_space,
                                                options.long_side, metadata=metadata,
                                                film_frame=options.film_frame, frame_text=options.frame_text,
                                                frame_font=options.frame_font))
        written.append(path)
    return FrameExport(tuple(written), baseline, lights)


def _write(path: Path, write: Callable[[], None]) -> None:
    try:
        write()
    except BaseException:
        path.unlink(missing_ok=True)  # mai un file a metà nella cartella (quelli finiti restano)
        raise


# ---------------------------------------------------------------------------
# Nome dei file da un modello
# ---------------------------------------------------------------------------
def file_stems(template: str, frames: list[tuple[str, int]], roll_name: str, roll_size: int) -> dict[str, str]:
    """{nome del fotogramma: nome del file senza estensione} dal modello (regole:
    vedi sotto).

    - Vuoto (o solo spazi): ogni file tiene il nome della scansione.
    - Con segnaposto: vale quello che è scritto, senza aggiungere nulla. {name} = nome della
      scansione senza estensione, {roll} = nome del rullino (i caratteri vietati da Windows
      diventano "-"), {n} = numero del fotogramma nel rullino con gli zeri davanti (almeno due
      cifre, in base ai fotogrammi del rullino).
    - Nome semplice: un fotogramma = quel nome esatto; più fotogrammi = nome + "_" + numero
      progressivo 1, 2, 3… nell'ordine dato, con gli zeri in base a quanti sono (almeno due cifre).
    Due nomi uguali per altri motivi (es. solo {roll}): numero del rullino in coda, mai un file
    sopra l'altro. `frames` = [(nome, numero nel rullino 1..)].
    Errori (ExportError): segnaposto sconosciuto, nome vietato da Windows o più lungo di
    MAX_STEM caratteri."""
    template = template.strip() or "{name}"
    unknown = [p for p in _PLACEHOLDER.findall(template) if p not in PLACEHOLDERS]
    if unknown:
        raise ExportError(ERR_UNKNOWN_PLACEHOLDER, ", ".join(unknown))
    width = max(2, len(str(roll_size)))
    roll = _FORBIDDEN.sub("-", roll_name).strip(" .") or "roll"
    numbered = len(frames) > 1 and not any(p in template for p in PLACEHOLDERS)
    count_width = max(2, len(str(len(frames))))
    stems = {}
    for index, (name, number) in enumerate(frames, start=1):
        stem = template.replace("{name}", name).replace("{roll}", roll).replace("{n}", str(number).zfill(width))
        stems[name] = f"{stem}_{str(index).zfill(count_width)}" if numbered else stem
    counts = Counter(stems.values())
    numbers = dict(frames)
    for name, stem in stems.items():
        if counts[stem] > 1:  # due fotogrammi, stesso nome: mai uno sopra l'altro
            stems[name] = f"{stem}_{str(numbers[name]).zfill(width)}"
    for stem in stems.values():
        check_stem(stem)
        if len(stem) > MAX_STEM:
            raise ExportError(ERR_FILE_NAME_TOO_LONG, f"{len(stem)} > {MAX_STEM}")
    return stems
