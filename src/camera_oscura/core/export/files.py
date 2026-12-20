"""TIFF 16 bit e JPEG: le uscite con lo sviluppo già nei pixel.

Ricevono il positivo ProPhoto lineare di `render(..., DEST_TIFF / DEST_JPEG).pixels`
(profilo di resa già applicato, valori 0..1) e lo scrivono:
- TIFF: 16 bit, ProPhoto RGB con il suo profilo incorporato (gamma 1,8 come i TIFF di
  Lightroom). NESSUNA nitidezza nostra: si fa in Lightroom o Photoshop.
- JPEG: 8 bit, sRGB (di partenza) o Adobe RGB per la stampa, profilo sempre incorporato,
  qualità 1-100 (Bassa/Media/Alta in resources/export_defaults.json) e una nitidezza
  leggera NOSTRA dopo il ridimensionamento (il JPEG è un file finito).
Lato lungo: None = originale, altrimenti i pixel del lato lungo (es. 2160, 1080); non si
ingrandisce mai. Il ridimensionamento fa la media dei pixel sui dati lineari (la luce resta
la stessa).
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import tifffile
from PIL import Image

from camera_oscura.core import native
from camera_oscura.core.color import PROPHOTO_TO_SRGB, apply_matrix, srgb_encode
from camera_oscura.core.errors import CodedError
from camera_oscura.core.export import icc
from camera_oscura.core.export.defaults import Sharpening, builtin_export_defaults
from camera_oscura.core.export.dng import APP_CAMERA_NAME, camera_tags
from camera_oscura.core.export.film_frame import FilmFrame, apply_film_frame, photo_long_side
from camera_oscura.core.export.jpeg import srgb_icc
from camera_oscura.core.export.metadata import RollMetadata, jpeg_exif, make_model
from camera_oscura.core.export.xmp import metadata_xmp

_TAG_XMP = 700
SPACE_SRGB = "srgb"
SPACE_ADOBE_RGB = "adobe_rgb"

ERR_BAD_LONG_SIDE = "bad_long_side"
ERR_BAD_COLOR_SPACE = "bad_color_space"
ERR_BAD_QUALITY = "bad_quality"


class ExportError(CodedError):
    """Opzioni di export non valide. `code` è uno dei codici ERR_*."""


def resize_long_side(pixels: np.ndarray, long_side: int | None) -> np.ndarray:
    """Riduce l'immagine perché il lato lungo sia `long_side` pixel (None = invariata)."""
    if long_side is None:
        return pixels
    if not isinstance(long_side, int) or isinstance(long_side, bool) or long_side < 1:
        raise ExportError(ERR_BAD_LONG_SIDE, str(long_side))
    height, width = pixels.shape[:2]
    if max(height, width) <= long_side:
        return pixels
    scale = long_side / max(height, width)
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    pixels = np.ascontiguousarray(pixels, dtype=np.float32)
    if pixels.ndim == 3 and pixels.shape[2] == 3 and pixels.size:
        # la gemella Rust copre solo questo caso (quello dell'app): il resto resta a OpenCV
        return native.run("area_resize", area_resize, pixels, *size)
    return area_resize(pixels, *size)


def area_resize(pixels: np.ndarray, width: int, height: int) -> np.ndarray:
    """Riduzione per area (media dei pixel) di un float32 contiguo a `width` × `height`.
    Gemella Python di `area_resize` in rust/src/resize.rs (identica al byte a 3 canali)."""
    return cv2.resize(pixels, (width, height), interpolation=cv2.INTER_AREA)


def tiff_data(pixels: np.ndarray) -> np.ndarray:
    """16 bit del TIFF ProPhoto: valori limitati a 0..1, gamma del profilo, arrotondati."""
    if pixels.dtype == np.float32 and pixels.ndim == 3 and pixels.flags.c_contiguous:
        # la gemella Rust copre il float32 contiguo (quello dell'app): il resto resta a numpy
        return native.run("tiff_data", _tiff_data, pixels, icc.PROPHOTO_GAMMA)
    return _tiff_data(pixels, icc.PROPHOTO_GAMMA)


def _tiff_data(pixels: np.ndarray, gamma: float) -> np.ndarray:
    """Gemella Python di `tiff_data` in rust/src/encode.rs (identica al byte in float32)."""
    return np.round(icc.encode(pixels, gamma) * 65535).astype(np.uint16)


def write_tiff(path: str | Path, prophoto: np.ndarray, long_side: int | None = None,
               metadata: RollMetadata | None = None) -> None:
    """TIFF 16 bit ProPhoto RGB con profilo incorporato, senza nitidezza; i metadati del
    rullino nell'XMP (tag 700)."""
    pixels = resize_long_side(prophoto, long_side)
    encoded = tiff_data(pixels)
    tags = []
    if metadata is not None:
        tags += camera_tags(*make_model(metadata))  # fotocamera a pellicola
        xmp = metadata_xmp(metadata)
        tags.append((_TAG_XMP, "B", len(xmp), xmp, True))
    tifffile.imwrite(path, encoded, photometric="rgb", compression="zlib",
                     iccprofile=icc.prophoto_icc(), metadata=None, extratags=tags, software=APP_CAMERA_NAME)


def sharpen(encoded: np.ndarray, sharpening: Sharpening) -> np.ndarray:
    """Maschera di contrasto sui valori codificati 0..1 (come la nitidezza in uscita dei
    programmi di fotoritocco): immagine + intensità × (immagine − immagine sfocata)."""
    if sharpening.amount == 0:
        return encoded
    image = encoded.astype(np.float32)
    blurred = cv2.GaussianBlur(image, (0, 0), sharpening.radius_px)
    return np.clip(image + sharpening.amount * (image - blurred), 0.0, 1.0)


def write_jpeg(path: str | Path, prophoto: np.ndarray, quality: int,
               color_space: str = SPACE_SRGB, long_side: int | None = None,
               sharpening: Sharpening | None = None, metadata: RollMetadata | None = None,
               film_frame: FilmFrame | None = None, frame_text: str = "", frame_font: str | None = None) -> None:
    """JPEG 8 bit con profilo incorporato e nitidezza leggera (di partenza dai dati); i
    metadati del rullino nell'XMP e nell'EXIF.

    Con `film_frame` la foto, già ridotta e con la sua nitidezza, si incolla nella
    cornice; `long_side` vale per il file finale, cornice compresa."""
    if not isinstance(quality, int) or isinstance(quality, bool) or not 1 <= quality <= 100:
        raise ExportError(ERR_BAD_QUALITY, str(quality))
    if color_space == SPACE_SRGB:
        matrix, profile = PROPHOTO_TO_SRGB, srgb_icc()
    elif color_space == SPACE_ADOBE_RGB:
        matrix, profile = icc.PROPHOTO_TO_ADOBE_RGB, icc.adobe_rgb_icc()
    else:
        raise ExportError(ERR_BAD_COLOR_SPACE, str(color_space))
    if sharpening is None:
        sharpening = builtin_export_defaults().jpeg_sharpening
    if film_frame is not None:
        long_side = photo_long_side(film_frame, *prophoto.shape[:2], long_side, frame_text, frame_font)
    pixels = apply_matrix(np.ascontiguousarray(resize_long_side(prophoto, long_side), dtype=np.float32), matrix)
    if color_space == SPACE_SRGB:
        encoded = srgb_encode(pixels)
    else:
        encoded = icc.encode(pixels, icc.ADOBE_RGB_GAMMA)
    out = np.round(sharpen(encoded, sharpening) * 255).astype(np.uint8)
    if film_frame is not None:
        # shortcut: la cornice (sRGB) si scrive com'è anche nei JPEG Adobe RGB, dove il suo
        # arancione esce un filo più saturo; convertirla se si nota
        out = apply_film_frame(out, film_frame, frame_text, frame_font)
    extra = {}
    if metadata is not None:
        extra["xmp"] = metadata_xmp(metadata)
        exif = jpeg_exif(metadata)
        if exif is not None:
            extra["exif"] = exif
    Image.fromarray(out, "RGB").save(path, quality=quality, icc_profile=profile, **extra)
