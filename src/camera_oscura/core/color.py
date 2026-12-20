"""Matrici e conversioni di colore.

Un po' di vocabolario:
- XYZ: uno spazio colore "di riferimento" che descrive i colori come li vede
  l'occhio umano. Ogni altro spazio (fotocamera, sRGB, ProPhoto) si collega
  a XYZ con una matrice 3x3.
- Punto di bianco: quale luce viene considerata "bianca". D65 = luce diurna
  (~6500 K), D50 = luce un po' più calda (~5000 K). ProPhoto usa D50.
- ProPhoto RGB (lineare): uno spazio molto ampio che contiene quasi tutti i
  colori che una pellicola può produrre. È quello che useremo nel DNG positivo.
"""

from __future__ import annotations

import numpy as np

from camera_oscura.core import native

# Punti di bianco in XYZ (Y = 1).
WHITE_D65 = np.array([0.95047, 1.0, 1.08883])
WHITE_D50 = np.array([0.96422, 1.0, 0.82521])

# Da ProPhoto RGB lineare a XYZ (bianco D50). Valori standard ROMM RGB.
PROPHOTO_TO_XYZ_D50 = np.array([
    [0.7976749, 0.1351917, 0.0313534],
    [0.2880402, 0.7118741, 0.0000857],
    [0.0000000, 0.0000000, 0.8252100],
])
XYZ_D50_TO_PROPHOTO = np.linalg.inv(PROPHOTO_TO_XYZ_D50)

# Adattamento cromatico di Bradford da D65 a D50: "come apparirebbe" un colore
# visto sotto luce D65 se l'occhio si fosse abituato a una luce D50.
BRADFORD_D65_TO_D50 = np.array([
    [1.0478112, 0.0228866, -0.0501270],
    [0.0295424, 0.9904844, -0.0170491],
    [-0.0092345, 0.0150436, 0.7521316],
])


BRADFORD_D50_TO_D65 = np.linalg.inv(BRADFORD_D65_TO_D50)

# Da sRGB lineare a XYZ (bianco D65). Valori standard IEC 61966-2-1.
SRGB_TO_XYZ_D65 = np.array([
    [0.4124564, 0.3575761, 0.1804375],
    [0.2126729, 0.7151522, 0.0721750],
    [0.0193339, 0.1191920, 0.9503041],
])

# Da ProPhoto lineare a sRGB lineare: serve per anteprime e JPEG.
# I colori più saturi di sRGB escono dall'intervallo 0..1 (vanno poi limitati).
PROPHOTO_TO_SRGB = (
    np.linalg.inv(SRGB_TO_XYZ_D65) @ BRADFORD_D50_TO_D65 @ PROPHOTO_TO_XYZ_D50
)


def srgb_encode(linear: np.ndarray) -> np.ndarray:
    """Applica la curva standard di sRGB (quella che si aspettano gli schermi).

    Ingresso lineare 0..1 (i valori fuori vengono limitati), uscita 0..1.
    """
    if linear.dtype == np.float32 and linear.flags.c_contiguous:
        # la gemella Rust copre il float32 contiguo (quello dell'app): il resto resta a numpy
        return native.run("srgb_encode", _srgb_encode, linear)
    return _srgb_encode(linear)


def _srgb_encode(linear: np.ndarray) -> np.ndarray:
    """Gemella Python di `srgb_encode` in rust/src/encode.rs (identica al byte in float32)."""
    x = np.clip(linear, 0.0, 1.0)
    dark = x <= 0.0031308
    # Le stesse operazioni di np.where(dark, 12.92 x, 1.055 x^(1/2.4) - 0.055), ma sul posto
    # (meno copie a piena risoluzione, stesso risultato al byte)
    out = np.power(x, 1 / 2.4)
    out *= 1.055
    out -= 0.055
    np.multiply(x, 12.92, out=x)
    np.copyto(out, x, where=dark)
    return out


def camera_neutral(xyz_to_camera: np.ndarray) -> np.ndarray:
    """Come la fotocamera registra un oggetto grigio sotto luce D65.

    Restituisce tre valori (R, G, B) con il più grande uguale a 1.
    Dividere i dati per questi valori = bilanciamento del bianco su D65.
    """
    neutral = xyz_to_camera @ WHITE_D65
    return neutral / neutral.max()


def balanced_camera_to_prophoto(xyz_to_camera: np.ndarray) -> np.ndarray:
    """Matrice 3x3 che porta i colori della fotocamera, già bilanciati
    (grigio = 1, 1, 1), nello spazio ProPhoto RGB lineare.

    Passaggi: fotocamera bilanciata -> fotocamera -> XYZ (D65)
    -> XYZ (D50) -> ProPhoto. Alla fine ogni riga è normalizzata in modo
    che il grigio resti esattamente grigio.
    """
    neutral = camera_neutral(xyz_to_camera)
    camera_to_xyz = np.linalg.inv(xyz_to_camera)
    matrix = XYZ_D50_TO_PROPHOTO @ BRADFORD_D65_TO_D50 @ camera_to_xyz @ np.diag(neutral)
    return matrix / matrix.sum(axis=1, keepdims=True)


def channel_max(image: np.ndarray) -> np.ndarray:
    """Il canale più alto di ogni pixel: uguale a `image.max(axis=2)` ma circa 5 volte più
    veloce (numpy riduce lentamente un ultimo asse di soli 3 valori)."""
    return np.maximum(np.maximum(image[..., 0], image[..., 1]), image[..., 2])


def channel_min(image: np.ndarray) -> np.ndarray:
    """Il canale più basso di ogni pixel: uguale a `image.min(axis=2)`, più veloce."""
    return np.minimum(np.minimum(image[..., 0], image[..., 1]), image[..., 2])


def apply_matrix(pixels: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """Applica una matrice colore 3x3 a un'immagine altezza x larghezza x 3."""
    return np.einsum("ij,hwj->hwi", matrix.astype(np.float32), pixels, optimize=True)


# Luminanza (Y) di un colore ProPhoto lineare: la riga centrale di PROPHOTO_TO_XYZ.
PROPHOTO_LUMINANCE = PROPHOTO_TO_XYZ_D50[1]

# Matrice di Bradford: porta XYZ in uno spazio simile ai tre tipi di coni
# dell'occhio, dove l'adattamento a una luce diversa è una semplice
# moltiplicazione canale per canale.
_BRADFORD = np.array([
    [0.8951, 0.2664, -0.1614],
    [-0.7502, 1.7135, 0.0367],
    [0.0389, -0.0685, 1.0296],
])


def xy_to_xyz(x: float, y: float) -> np.ndarray:
    """Da coordinate di cromaticità (x, y) a XYZ con luminanza Y = 1."""
    return np.array([x / y, 1.0, (1.0 - x - y) / y])


def planckian_xy(kelvin: float) -> tuple[float, float]:
    """Colore (x, y) della luce di un "corpo nero" alla temperatura data.

    È la curva delle luci "naturali": candela ~1900 K, lampadina ~2800 K,
    sole a mezzogiorno ~5000 K, cielo coperto ~6500 K e oltre. Formula
    approssimata di Kim et al. (2002), valida tra 1667 e 25000 K.

    Temperatura e tinta dei cursori usano invece il metodo del formato DNG
    (core/white_balance.py): questa formula indipendente serve ai test come controllo.
    """
    t = float(np.clip(kelvin, 1667.0, 25000.0))
    if t <= 4000.0:
        x = -0.2661239e9 / t**3 - 0.2343589e6 / t**2 + 0.8776956e3 / t + 0.179910
    else:
        x = -3.0258469e9 / t**3 + 2.1070379e6 / t**2 + 0.2226347e3 / t + 0.240390
    if t <= 2222.0:
        y = -1.1063814 * x**3 - 1.34811020 * x**2 + 2.18555832 * x - 0.20219683
    elif t <= 4000.0:
        y = -0.9549476 * x**3 - 1.37418593 * x**2 + 2.09137015 * x - 0.16748867
    else:
        y = 3.0817580 * x**3 - 5.87338670 * x**2 + 3.75112997 * x - 0.37001483
    return x, y


def bradford_adaptation(source_white: np.ndarray, target_white: np.ndarray,
                        gain_limits: tuple[float, float] | None = None) -> np.ndarray:
    """Matrice XYZ -> XYZ che fa apparire `target_white` ciò che era `source_white`.

    In parole semplici: "togli la luce di partenza e metti quella d'arrivo",
    come fa l'occhio che si abitua a una luce più calda o più fredda.
    `gain_limits` (minimo, massimo) limita i guadagni dei tre "coni": serve con le
    luci estreme, impossibili in natura (lo usa core/white_balance.py).
    """
    gains = (_BRADFORD @ target_white) / (_BRADFORD @ source_white)
    if gain_limits is not None:
        gains = np.clip(gains, *gain_limits)
    return np.linalg.inv(_BRADFORD) @ np.diag(gains) @ _BRADFORD
