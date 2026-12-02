"""Metadati del rullino: fotocamera, obiettivo, pellicola, ISO, data, luogo,
tempo di posa, diaframma e focale, e i dati PER FOTOGRAMMA.

Arrivano dal blocco facoltativo "metadata" del file del rullino (core/roll_batch.py), uguale
per tutti i fotogrammi:

    "metadata": {"camera": "Olympus OM-1", "lens": "Zuiko 50mm f/1.8", "film": "Kodak Gold 200",
                 "iso": 200, "date": "2026-10-12" (o "2026-10-12T15:30"), "place": "Venezia",
                 "latitude": 44.8015, "longitude": 10.3279,
                 "exposure_time": "1/125" (o "2", o "B" = posa B: nessun tempo nei file),
                 "f_number": 8, "focal_length": 50 (mm; anche 24.5)}

Ogni fotogramma può avere i SUOI valori di `FRAME_FIELDS` (data, luogo, coordinate, tempo,
diaframma, focale) nel blocco "metadata" del fotogramma (`frame_metadata_from_dict`): valgono sopra
quelli del rullino (`with_frame`). Fotocamera, obiettivo, pellicola e ISO restano del rullino.

Regole del progetto:
- campi vuoti = non scritti (un testo di soli spazi conta come vuoto);
- MAI il modello di una fotocamera DIGITALE reale. La fotocamera a PELLICOLA dell'utente sì
  (Lightroom mostrava "fotocamera sconosciuta"):
  Model = il testo come l'ha scritto ("Canon AE-1 Program"), Make = la prima parola solo se è
  una marca di `FILM_CAMERA_MAKES` ("Canon"), altrimenti Make non si scrive. Nel DNG la
  fotocamera per i profili resta UniqueCameraModel = "Camera Oscura" e la correzione del
  profilo obiettivo è spenta (crs:LensProfileEnable="0" in resources/export_defaults.json).

Dove finiscono:
- nell'XMP di DNG, TIFF e JPEG: `exif:DateTimeOriginal`, `exif:ExposureTime`, `exif:FNumber`, `exif:FocalLength`, `exif:ISOSpeedRatings` e
  `exifEX:PhotographicSensitivity`, `exifEX:LensModel` e `aux:Lens` (quello che mostra
  Lightroom), `exif:GPSLatitude`/`exif:GPSLongitude`, `photoshop:City` (la "Città" di
  Lightroom), parole chiave `dc:subject` (pellicola e fotocamera), e nel nostro spazio
  `camoscura:` fotocamera, pellicola, profilo pellicola usato e versione dell'app;
- nel JPEG anche un EXIF vero (Esplora risorse e i telefoni leggono solo quello).
Il pacchetto XMP lo scrive core/export/xmp.py; qui ci sono solo i dati.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, fields, replace
from datetime import datetime
from fractions import Fraction
from importlib.metadata import version

from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from camera_oscura.core.errors import CodedError

ERR_INVALID_VALUE = "invalid_value"
ERR_UNKNOWN_FIELD = "unknown_field"

# Indirizzo dello spazio camoscura: solo un nome
# stabile, non una pagina da aprire. MAI cambiarlo: i file già esportati lo portano dentro.
CAMOSCURA_NAMESPACE = "https://github.com/Nebulus81/camera-oscura/ns/1.0/"
APP_PACKAGE = "camera-oscura"

# "AAAA-MM-GG" oppure "AAAA-MM-GGTHH:MM[:SS]" (ISO 8601, come nell'XMP)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?")
_TEXT_FIELDS = ("camera", "lens", "film", "place")
# I campi che un fotogramma può avere suoi; gli altri sono del rullino intero
FRAME_FIELDS = ("date", "place", "latitude", "longitude", "exposure_time", "f_number", "focal_length")
BULB = "B"  # posa B: il tempo non si conosce, non si scrive
# Tempo di posa in secondi: intero ("2") o frazione ("1/125"), sempre maggiore di zero
_EXPOSURE = re.compile(r"(\d{1,5})(?:/(\d{1,6}))?")
F_NUMBER_RANGE = (0.5, 128.0)  # dai grandangoli più luminosi al grande formato
# Focale in mm: dai fisheye ai teleobiettivi più
# lunghi; con uno zoom (Vivitar 24-85) ogni fotogramma può avere la sua
# 4 mm: i fisheye più corti per pellicola 35 mm sono da 6 mm (Sigma 4,5 mm per il formato DX);
# sotto è certo un errore di battitura
FOCAL_LENGTH_RANGE = (4.0, 2000.0)

# Tag EXIF (standard EXIF 2.32)
_EXIF_IFD = 0x8769
_GPS_IFD = 0x8825
_TAG_DATE_TIME_ORIGINAL = 36867
_TAG_ISO = 34855
_TAG_LENS_MODEL = 42036
_TAG_EXPOSURE_TIME = 33434
_TAG_F_NUMBER = 33437
_TAG_FOCAL_LENGTH = 37386
TAG_MAKE = 271
TAG_MODEL = 272

# Marche di fotocamere a pellicola: la prima parola del campo "camera" diventa Make solo se è
# una di queste (confronto senza maiuscole). Una marca mancante non è un errore: Make vuoto.
FILM_CAMERA_MAKES = (
    "Agfa", "Asahi", "Bronica", "Canon", "Chinon", "Contax", "Cosina", "Diana", "Exakta", "Fujica",
    "Fuji", "Fujifilm", "Hasselblad", "Holga", "Ilford", "Kiev", "Kodak", "Konica", "Leica", "Lomography",
    "Lubitel", "Mamiya", "Minolta", "Minox", "Miranda", "Nikon", "Olympus", "Pentax", "Petri",
    "Polaroid", "Praktica", "Ricoh", "Rollei", "Rolleiflex", "Topcon", "Vivitar", "Voigtländer",
    "Voigtlander", "Yashica", "Zeiss", "Zenit", "Zorki",
)


class MetadataError(CodedError):
    """Metadati del rullino non validi. `code` è uno dei codici ERR_*."""


@dataclass(frozen=True)
class RollMetadata:
    """I metadati di un rullino; None = campo vuoto (non scritto)."""

    camera: str | None = None  # fotocamera a pellicola (Model; Make se la marca è nota)
    lens: str | None = None
    film: str | None = None  # la pellicola, come testo libero (es. "Kodak Gold 200")
    iso: int | None = None
    date: str | None = None  # "AAAA-MM-GG" o "AAAA-MM-GGTHH:MM:SS"
    place: str | None = None
    latitude: float | None = None  # gradi, positiva = nord
    longitude: float | None = None  # gradi, positiva = est
    exposure_time: str | None = None  # "1/125", "2" (secondi) o "B" (posa B: non scritto)
    f_number: float | None = None  # 8.0 = f/8
    focal_length: float | None = None  # in mm (50.0, 24.5)
    film_profile: str = ""  # profilo pellicola usato (dal file del rullino, non dall'utente)


def metadata_from_dict(data: dict, film_profile: str) -> RollMetadata:
    """Controlla il blocco "metadata" del file del rullino (già letto dal JSON)."""
    if not isinstance(data, dict):
        raise MetadataError(ERR_INVALID_VALUE, "metadata")
    known = {f.name for f in fields(RollMetadata)} - {"film_profile"}
    unknown = sorted(set(data) - known)
    if unknown:
        raise MetadataError(ERR_UNKNOWN_FIELD, ", ".join(unknown))
    values: dict = {"film_profile": film_profile}
    for name in _TEXT_FIELDS:
        text = data.get(name)
        if text is not None and not isinstance(text, str):
            raise MetadataError(ERR_INVALID_VALUE, name)
        values[name] = (text.strip() or None) if text is not None else None

    iso = data.get("iso")
    if iso is not None and (not isinstance(iso, int) or isinstance(iso, bool) or not 1 <= iso <= 65535):
        raise MetadataError(ERR_INVALID_VALUE, "iso (intero da 1 a 65535)")
    values["iso"] = iso

    date = data.get("date")
    if date is not None:
        if not isinstance(date, str) or not _DATE.fullmatch(date):
            raise MetadataError(ERR_INVALID_VALUE, "date (AAAA-MM-GG o AAAA-MM-GGTHH:MM)")
        try:
            parsed = datetime.fromisoformat(date)
        except ValueError:
            raise MetadataError(ERR_INVALID_VALUE, f"date: {date}") from None
        date = date if "T" not in date else parsed.isoformat(timespec="seconds")
    values["date"] = date

    lat, lon = data.get("latitude"), data.get("longitude")
    if (lat is None) != (lon is None):
        raise MetadataError(ERR_INVALID_VALUE, "latitude e longitude vanno insieme")
    if lat is not None:
        for name, value, limit in (("latitude", lat, 90), ("longitude", lon, 180)):
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) \
                    or abs(value) > limit:
                raise MetadataError(ERR_INVALID_VALUE, f"{name} (da -{limit} a {limit})")
        lat, lon = float(lat), float(lon)
    values["latitude"], values["longitude"] = lat, lon

    exposure = data.get("exposure_time")
    if exposure is not None:
        if not isinstance(exposure, str):
            raise MetadataError(ERR_INVALID_VALUE, "exposure_time (B, 2, 1/125...)")
        text = exposure.strip()
        match = _EXPOSURE.fullmatch(text)
        if text.upper() == BULB:
            exposure = BULB
        elif not text:
            exposure = None  # di soli spazi = vuoto, come i testi
        elif match and int(match[1]) > 0 and (match[2] is None or int(match[2]) > 0):
            exposure = text
        else:
            raise MetadataError(ERR_INVALID_VALUE, "exposure_time (B, 2, 1/125...)")
    values["exposure_time"] = exposure

    f_number = data.get("f_number")
    low, high = F_NUMBER_RANGE
    if f_number is not None and (not isinstance(f_number, (int, float)) or isinstance(f_number, bool)
                                 or not math.isfinite(f_number) or not low <= f_number <= high):
        raise MetadataError(ERR_INVALID_VALUE, f"f_number (da {low:g} a {high:g})")
    values["f_number"] = None if f_number is None else float(f_number)

    focal = data.get("focal_length")
    low, high = FOCAL_LENGTH_RANGE
    if focal is not None and (not isinstance(focal, (int, float)) or isinstance(focal, bool)
                              or not math.isfinite(focal) or not low <= focal <= high):
        raise MetadataError(ERR_INVALID_VALUE, f"focal_length (da {low:g} a {high:g} mm)")
    # al massimo un decimale: un valore salvato prima con
    # più decimali si arrotonda alla lettura, il resto dei dati resta com'è
    values["focal_length"] = None if focal is None else round(float(focal), 1)
    return RollMetadata(**values)


def frame_metadata_from_dict(data: dict) -> dict:
    """Controlla il blocco "metadata" di un fotogramma: solo `FRAME_FIELDS`, con le regole del
    rullino. Restituisce i valori normalizzati (data riscritta, numeri in float), senza i vuoti."""
    if not isinstance(data, dict):
        raise MetadataError(ERR_INVALID_VALUE, "metadata")
    unknown = sorted(set(data) - set(FRAME_FIELDS))
    if unknown:
        raise MetadataError(ERR_UNKNOWN_FIELD, ", ".join(unknown))
    checked = metadata_from_dict(data, "")
    return {name: getattr(checked, name) for name in FRAME_FIELDS if getattr(checked, name) is not None}


def with_frame(metadata: RollMetadata, own: dict) -> RollMetadata:
    """I metadati di un fotogramma: i suoi valori (già controllati) sopra quelli del rullino.
    Le coordinate vanno sempre in coppia (lo garantisce il controllo)."""
    return replace(metadata, **{k: v for k, v in own.items() if k in FRAME_FIELDS})


def exposure_fraction(text: str) -> Fraction | None:
    """Il tempo di posa come frazione di secondo; None per la posa B."""
    return None if text == BULB else Fraction(text)


def _f_number_text(value: float) -> str:
    """Il diaframma come razionale XMP a un decimale ("28/10" = f/2.8, come le fotocamere)."""
    return f"{round(value * 10)}/10"


def _focal_text(value: float) -> str:
    """La focale come razionale XMP a un decimale ("50/1", "245/10" = 24,5 mm)."""
    tenths = round(value * 10)
    return f"{tenths // 10}/1" if tenths % 10 == 0 else f"{tenths}/10"


# ---------------------------------------------------------------------------
# XMP
# ---------------------------------------------------------------------------
def _xmp_gps(value: float, positive: str, negative: str) -> str:
    """Coordinate nel formato XMP "GGG,MM.mmmmmmR" (gradi, minuti con decimali, emisfero).
    Si arrotonda il totale dei minuti prima di dividere: mai "60.000000" minuti."""
    degrees, minutes = divmod(round(abs(value) * 60, 6), 60)
    return f"{int(degrees)},{minutes:.6f}{positive if value >= 0 else negative}"


def make_model(metadata: RollMetadata) -> tuple[str | None, str | None]:
    """(Make, Model) della fotocamera a pellicola; None = non scritto (vedi in cima al file)."""
    if metadata.camera is None:
        return None, None
    first = metadata.camera.split()[0]
    known = {m.casefold(): m for m in FILM_CAMERA_MAKES}
    return (first if first.casefold() in known else None), metadata.camera


def xmp_fields(metadata: RollMetadata) -> tuple[dict[str, str], dict[str, tuple[str, list[str]]]]:
    """I campi XMP dei metadati: (attributi {nome: testo}, liste {nome: (tipo, valori)})."""
    simple: dict[str, str] = {}
    lists: dict[str, tuple[str, list[str]]] = {}
    m = metadata
    make, model = make_model(m)
    if make is not None:
        simple["tiff:Make"] = make
    if model is not None:
        simple["tiff:Model"] = model
    if m.date is not None:
        simple["exif:DateTimeOriginal"] = m.date
    if m.exposure_time is not None and m.exposure_time != BULB:
        t = exposure_fraction(m.exposure_time)
        simple["exif:ExposureTime"] = f"{t.numerator}/{t.denominator}"
    if m.f_number is not None:
        simple["exif:FNumber"] = _f_number_text(m.f_number)
    if m.focal_length is not None:
        simple["exif:FocalLength"] = _focal_text(m.focal_length)
    if m.iso is not None:
        lists["exif:ISOSpeedRatings"] = ("Seq", [str(m.iso)])
        simple["exifEX:PhotographicSensitivity"] = str(m.iso)
    if m.lens is not None:
        simple["exifEX:LensModel"] = m.lens
        simple["aux:Lens"] = m.lens
    if m.latitude is not None:
        simple["exif:GPSVersionID"] = "2.2.0.0"
        simple["exif:GPSLatitude"] = _xmp_gps(m.latitude, "N", "S")
        simple["exif:GPSLongitude"] = _xmp_gps(m.longitude, "E", "W")
    if m.place is not None:
        simple["photoshop:City"] = m.place
    keywords = [k for k in (m.film, m.camera) if k is not None]
    if keywords:
        lists["dc:subject"] = ("Bag", keywords)
    if m.camera is not None:
        simple["camoscura:FilmCamera"] = m.camera
    if m.film is not None:
        simple["camoscura:Film"] = m.film
    if m.film_profile:
        simple["camoscura:FilmProfile"] = m.film_profile
    # shortcut: legge la versione dal pacchetto installato (pip); con PyInstaller deve
    # copiarne i metadati (copy_metadata("camera-oscura")), altrimenti ogni export fallisce.
    simple["camoscura:AppVersion"] = version(APP_PACKAGE)
    return simple, lists


# ---------------------------------------------------------------------------
# EXIF del JPEG
# ---------------------------------------------------------------------------
def _rational(value: float) -> IFDRational:
    f = Fraction(value).limit_denominator(1_000_000)
    return IFDRational(f.numerator, f.denominator)


def _exif_gps(value: float) -> tuple[IFDRational, IFDRational, IFDRational]:
    """Gradi, minuti, secondi (EXIF vuole tre frazioni); totale arrotondato prima di dividere."""
    degrees, rest = divmod(round(abs(value) * 3600, 4), 3600)
    minutes, seconds = divmod(rest, 60)
    return _rational(int(degrees)), _rational(int(minutes)), _rational(round(seconds, 4))


def jpeg_exif(metadata: RollMetadata) -> Image.Exif | None:
    """Il blocco EXIF del JPEG; None se non c'è nulla da scrivere."""
    m = metadata
    exif = Image.Exif()
    make, model = make_model(m)
    if make is not None:
        exif[TAG_MAKE] = make
    if model is not None:
        exif[TAG_MODEL] = model
    main = exif.get_ifd(_EXIF_IFD)
    if m.date is not None:
        moment = datetime.fromisoformat(m.date)  # con la sola data: mezzanotte (EXIF vuole l'ora)
        main[_TAG_DATE_TIME_ORIGINAL] = moment.strftime("%Y:%m:%d %H:%M:%S")
    if m.iso is not None:
        main[_TAG_ISO] = m.iso
    if m.exposure_time is not None and m.exposure_time != BULB:
        t = exposure_fraction(m.exposure_time)
        main[_TAG_EXPOSURE_TIME] = IFDRational(t.numerator, t.denominator)
    if m.f_number is not None:
        main[_TAG_F_NUMBER] = IFDRational(round(m.f_number * 10), 10)
    if m.focal_length is not None:
        numerator, denominator = (int(x) for x in _focal_text(m.focal_length).split("/"))
        main[_TAG_FOCAL_LENGTH] = IFDRational(numerator, denominator)
    if m.lens is not None:
        main[_TAG_LENS_MODEL] = m.lens
    if m.latitude is not None:
        gps = exif.get_ifd(_GPS_IFD)
        gps.update({0: b"\x02\x02\x00\x00", 1: "N" if m.latitude >= 0 else "S", 2: _exif_gps(m.latitude),
                    3: "E" if m.longitude >= 0 else "W", 4: _exif_gps(m.longitude)})
    if not main and not exif.get_ifd(_GPS_IFD) and model is None:
        return None
    return exif
