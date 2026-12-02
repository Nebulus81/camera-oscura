"""Profili colore ICC scritti da noi: ProPhoto RGB per i TIFF 16 bit e
"Compatible with Adobe RGB (1998)" per i JPEG da stampa.

Perché scriverli a mano: Pillow (LittleCMS) sa creare solo il profilo sRGB, e non vogliamo
file di profili esterni. Un profilo per uno schermo/spazio RGB "a matrice" è piccolo: dice
quale colore XYZ (bianco D50) hanno i tre primari pieni (rXYZ, gXYZ, bXYZ) e quale curva
di codifica hanno i numeri (rTRC, gTRC, bTRC: qui una potenza pura). Formato ICC versione 2,
il più letto dai programmi.

- ProPhoto: primari di core/color.py, gamma 461/256 = 1,80078 (la stessa dei TIFF ProPhoto
  esportati da Lightroom).
- Adobe RGB (1998): primari pubblici (0,64/0,33; 0,21/0,71; 0,15/0,06), bianco D65
  adattato a D50 con Bradford come fanno tutti i profili, gamma 563/256 = 2,19922. Il nome
  "Compatible with Adobe RGB (1998)" è quello usato dai profili liberi equivalenti.

I profili hanno sempre gli stessi byte (nessuna data dell'orologio): file riproducibili.
"""

from __future__ import annotations

import struct
from functools import lru_cache

import numpy as np

from camera_oscura.core.color import BRADFORD_D50_TO_D65, BRADFORD_D65_TO_D50, PROPHOTO_TO_XYZ_D50

PROPHOTO_GAMMA = 461 / 256
ADOBE_RGB_GAMMA = 563 / 256

# Da Adobe RGB (1998) lineare a XYZ (bianco D65): valori standard dai primari pubblici
ADOBE_RGB_TO_XYZ_D65 = np.array([
    [0.5767309, 0.1855540, 0.1881852],
    [0.2973769, 0.6273491, 0.0752741],
    [0.0270343, 0.0706872, 0.9911085],
])
ADOBE_RGB_TO_XYZ_D50 = BRADFORD_D65_TO_D50 @ ADOBE_RGB_TO_XYZ_D65
# Da ProPhoto lineare ad Adobe RGB lineare (i colori fuori da Adobe RGB escono da 0..1)
PROPHOTO_TO_ADOBE_RGB = np.linalg.inv(ADOBE_RGB_TO_XYZ_D65) @ BRADFORD_D50_TO_D65 @ PROPHOTO_TO_XYZ_D50

# Bianco della "connessione" ICC (PCS): D50 come lo vuole lo standard
_ICC_D50 = (0.9642, 1.0, 0.8249)
_FIXED_DATE = (2000, 1, 1, 0, 0, 0)


def encode(linear: np.ndarray, gamma: float) -> np.ndarray:
    """Dai valori lineari ai numeri del file con una potenza pura (limitati a 0..1)."""
    return np.power(np.clip(linear, 0.0, 1.0), 1.0 / gamma)


def _s15f16(value: float) -> bytes:
    return struct.pack(">i", int(round(value * 65536)))


def _xyz_tag(xyz) -> bytes:
    return b"XYZ " + bytes(4) + b"".join(_s15f16(v) for v in xyz)


def _curve_tag(gamma: float) -> bytes:
    # u8Fixed8: 1,8 diventa 461/256
    return b"curv" + bytes(4) + struct.pack(">IH", 1, int(round(gamma * 256))) + bytes(2)


def _desc_tag(text: str) -> bytes:
    ascii_text = text.encode("ascii") + b"\0"
    # textDescriptionType (v2): ASCII, poi parti Unicode e ScriptCode vuote
    return (b"desc" + bytes(4) + struct.pack(">I", len(ascii_text)) + ascii_text
            + struct.pack(">II", 0, 0) + struct.pack(">HB", 0, 0) + bytes(67))


def _text_tag(text: str) -> bytes:
    return b"text" + bytes(4) + text.encode("ascii") + b"\0"


def _pad4(data: bytes) -> bytes:
    return data + bytes(-len(data) % 4)


def matrix_profile(description: str, rgb_to_xyz_d50: np.ndarray, gamma: float) -> bytes:
    """Un profilo ICC v2 RGB "a matrice" con la stessa potenza sui tre canali."""
    curve = _curve_tag(gamma)
    tags = [
        (b"desc", _desc_tag(description)),
        (b"cprt", _text_tag("No copyright, use freely")),
        (b"wtpt", _xyz_tag(_ICC_D50)),
        (b"rXYZ", _xyz_tag(rgb_to_xyz_d50[:, 0])),
        (b"gXYZ", _xyz_tag(rgb_to_xyz_d50[:, 1])),
        (b"bXYZ", _xyz_tag(rgb_to_xyz_d50[:, 2])),
        (b"rTRC", curve), (b"gTRC", curve), (b"bTRC", curve),
    ]
    offset = 128 + 4 + 12 * len(tags)
    table, body, seen = [], b"", {}
    for signature, data in tags:
        if data not in seen:  # le tre curve uguali condividono gli stessi byte
            seen[data] = offset + len(body)
            body += _pad4(data)
        table.append(struct.pack(">4sII", signature, seen[data], len(data)))
    size = offset + len(body)
    header = (struct.pack(">I", size) + bytes(4) + struct.pack(">I", 0x02100000)
              + b"mntr" + b"RGB " + b"XYZ " + struct.pack(">6H", *_FIXED_DATE) + b"acsp"
              + bytes(4 + 4 + 4 + 4 + 8) + struct.pack(">I", 0)
              + b"".join(_s15f16(v) for v in _ICC_D50) + bytes(4))
    header += bytes(128 - len(header))
    return header + struct.pack(">I", len(tags)) + b"".join(table) + body


@lru_cache(maxsize=1)
def prophoto_icc() -> bytes:
    return matrix_profile("ProPhoto RGB", PROPHOTO_TO_XYZ_D50, PROPHOTO_GAMMA)


@lru_cache(maxsize=1)
def adobe_rgb_icc() -> bytes:
    return matrix_profile("Compatible with Adobe RGB (1998)", ADOBE_RGB_TO_XYZ_D50, ADOBE_RGB_GAMMA)
