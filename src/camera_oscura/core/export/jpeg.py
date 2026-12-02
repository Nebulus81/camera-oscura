"""JPEG con il profilo colore sRGB incorporato.

Perché: un JPEG senza profilo colore non dice in che spazio sono i suoi numeri. In una prova
le nostre anteprime senza profilo apparivano in Lightroom più sature del DNG (cielo più
blu, giallo più acceso) anche se i numeri erano gli stessi; con il profilo sRGB incorporato
anteprima e DNG coincidono (verificato in Lightroom). OGNI JPEG che scriviamo
(anteprime, provini, export in sRGB) porta il profilo sRGB.

Il profilo è quello sRGB di LittleCMS, incluso in Pillow (nessun file esterno).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageCms


@lru_cache(maxsize=1)
def srgb_icc() -> bytes:
    """Il profilo ICC sRGB, come byte da incorporare nel file."""
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def save_srgb_jpeg(image: Image.Image, path: str | Path, quality: int = 90) -> None:
    """Salva un'immagine RGB (valori già codificati sRGB, 8 bit) come JPEG con il profilo
    sRGB incorporato."""
    if image.mode != "RGB":
        image = image.convert("RGB")
    image.save(path, quality=quality, icc_profile=srgb_icc())
