"""Temperatura e tinta "alla Lightroom": il modello pubblico del formato DNG.

Perché un modulo a parte
------------------------
Nel DNG temperatura e tinta NON toccano i pixel: Lightroom le legge (o le calcola dal
tag AsShotNeutral) e fa lui il bilanciamento. Nei JPEG, nei TIFF e nell'anteprima lo
facciamo noi. Perché anteprima e Lightroom coincidano dobbiamo fare
gli STESSI conti di Lightroom, cioè quelli descritti dalla specifica DNG di Adobe e
dal suo kit di riferimento (DNG SDK). Questo modulo li riscrive da zero, in tre pezzi:

1. Kelvin e tinta <-> colore della luce (coordinate xy).
   Metodo di Robertson (1968): una tabella di 31 "linee di uguale temperatura" che
   attraversano la curva del corpo nero. La temperatura dice su quale linea siamo
   (interpolando tra le due vicine), la tinta di quanto ci spostiamo lungo la linea,
   cioè fuori dalla curva verso il verde o il magenta.
   Scala della tinta come nel DNG SDK: 1 unità = 1/3000 nel diagramma uv del 1960.
   Il segno è quello di Lightroom: tinta positiva = luce più verde = la foto, una
   volta neutralizzata, diventa più magenta. Per questo la luce del giorno (che sta
   un po' sopra la curva, verso il verde) ha tinta circa +10 in Lightroom.

2. Kelvin e tinta <-> "neutro" della fotocamera (il valore di un oggetto grigio nel
   file, quello del tag AsShotNeutral). Si passa da XYZ con la ColorMatrix1.
   Nel nostro DNG positivo ColorMatrix1 = XYZ -> ProPhoto e AsShotNeutral = (1, 1, 1),
   quindi il "come scattato" è la luce D50: circa 5003 K, tinta +10.

3. La matrice di bilanciamento (ProPhoto -> ProPhoto) per una luce scelta, come la
   costruisce il DNG SDK quando il profilo ha solo ColorMatrix1 (nessuna ForwardMatrix):
       dalla fotocamera a XYZ = inversa di [ColorMatrix1 · Bradford(D50 -> luce)],
   scalata in modo che il canale più alto del neutro della luce valga 1.
   Conseguenza (voluta, come in Lightroom): cambiando la temperatura cambia anche un
   po' la luminosità. Un oggetto grigio sotto la luce scelta diventa bianco D50 e il
   canale che per primo arriverebbe al massimo resta al massimo.

Cosa NON è uguale al kit di Adobe, di proposito
-----------------------------------------------
- Il bianco di riferimento (PCS) è il D50 di ProPhoto (0,96422; 1; 0,82521), non lo
  xy arrotondato (0,3457; 0,3585) del kit: così "come scattato" = matrice identità
  esatta. La differenza è sotto lo 0,01%, invisibile.

Luci impossibili
----------------
Lightroom accetta qualunque combinazione nei suoi intervalli (2000–50000 K, tinta ±150),
ma con pochi kelvin e molta tinta verde (es. 2000 K, +150) il "colore della luce" esce
dal triangolo dei colori reali (x + y > 1): nessuna luce vera è così. Come nel kit DNG
ci sono tre protezioni, che dentro i colori reali non cambiano nulla:
- il colore xy viene riportato dentro il triangolo dei colori reali;
- i guadagni di Bradford restano tra 0,1 e 10;
- il neutro calcolato da kelvin e tinta resta tra 0,001 e 1 (un AsShotNeutral deve
  avere valori positivi).
"""

from __future__ import annotations

import numpy as np

from camera_oscura.core.color import WHITE_D50, XYZ_D50_TO_PROPHOTO, bradford_adaptation

# ---------------------------------------------------------------------------
# La tabella di Robertson
# ---------------------------------------------------------------------------
# Ogni riga: (mired, u, v, pendenza). Mired = 1 000 000 / kelvin. (u, v) è il punto
# della curva del corpo nero nel diagramma uv del 1960 e "pendenza" è la direzione
# della linea di uguale temperatura che lo attraversa (dv/du). Dati pubblicati da
# Robertson (1968) e riportati da Wyszecki & Stiles, "Color Science".
_ROBERTSON = np.array([
    (0, 0.18006, 0.26352, -0.24341),
    (10, 0.18066, 0.26589, -0.25479),
    (20, 0.18133, 0.26846, -0.26876),
    (30, 0.18208, 0.27119, -0.28539),
    (40, 0.18293, 0.27407, -0.30470),
    (50, 0.18388, 0.27709, -0.32675),
    (60, 0.18494, 0.28021, -0.35156),
    (70, 0.18611, 0.28342, -0.37915),
    (80, 0.18740, 0.28668, -0.40955),
    (90, 0.18880, 0.28997, -0.44278),
    (100, 0.19032, 0.29326, -0.47888),
    (125, 0.19462, 0.30141, -0.58204),
    (150, 0.19962, 0.30921, -0.70471),
    (175, 0.20525, 0.31647, -0.84901),
    (200, 0.21142, 0.32312, -1.0182),
    (225, 0.21807, 0.32909, -1.2168),
    (250, 0.22511, 0.33439, -1.4512),
    (275, 0.23247, 0.33904, -1.7298),
    (300, 0.24010, 0.34308, -2.0637),
    (325, 0.24792, 0.34655, -2.4681),
    (350, 0.25591, 0.34951, -2.9641),
    (375, 0.26400, 0.35200, -3.5814),
    (400, 0.27218, 0.35407, -4.3633),
    (425, 0.28039, 0.35577, -5.3762),
    (450, 0.28863, 0.35714, -6.7262),
    (475, 0.29685, 0.35823, -8.5955),
    (500, 0.30505, 0.35907, -11.324),
    (525, 0.31320, 0.35968, -15.628),
    (550, 0.32129, 0.36011, -23.325),
    (575, 0.32931, 0.36038, -40.770),
    (600, 0.33724, 0.36051, -116.45),
])
_MIRED, _U, _V, _SLOPE = _ROBERTSON.T
# Direzione di ogni linea come vettore lungo 1: (1, pendenza) normalizzato.
_DIRECTION = np.stack([np.ones_like(_SLOPE), _SLOPE], axis=1)
_DIRECTION /= np.linalg.norm(_DIRECTION, axis=1, keepdims=True)

# 1 unità di tinta = 1/3000 nel diagramma uv. Il segno meno fa sì che una luce più
# verde (sopra la curva) abbia tinta positiva, come in Lightroom.
TINT_SCALE = -3000.0

# Gli intervalli dei cursori di Lightroom per i file RAW.
MIN_KELVIN = 2000.0
MAX_KELVIN = 50000.0
MAX_TINT = 150.0

# Protezioni per le luci impossibili (vedi in alto), come nel kit DNG.
_XY_EPSILON = 1e-6
BRADFORD_GAIN_LIMITS = (0.1, 10.0)
MIN_NEUTRAL = 0.001


def light_xyz(x: float, y: float) -> np.ndarray:
    """Da xy a XYZ (luminanza 1), dopo aver riportato il punto dentro il triangolo dei
    colori reali (x, y > 0 e x + y < 1). Per i colori reali è il solito xy -> XYZ."""
    x = float(np.clip(x, _XY_EPSILON, 1.0 - _XY_EPSILON))
    y = float(np.clip(y, _XY_EPSILON, 1.0 - _XY_EPSILON))
    if x + y > 1.0 - _XY_EPSILON:
        scale = (1.0 - _XY_EPSILON) / (x + y)
        x, y = x * scale, y * scale
    return np.array([x / y, 1.0, (1.0 - x - y) / y])


def _xy_to_uv(x: float, y: float) -> tuple[float, float]:
    """Da xy al diagramma uv del 1960 (dove le distanze somigliano di più a quelle viste)."""
    d = 1.5 - x + 6.0 * y
    return 2.0 * x / d, 3.0 * y / d


def _uv_to_xy(u: float, v: float) -> tuple[float, float]:
    d = u - 4.0 * v + 2.0
    return 1.5 * u / d, v / d


# ---------------------------------------------------------------------------
# 1. Kelvin e tinta <-> colore della luce
# ---------------------------------------------------------------------------
def temperature_tint_to_xy(kelvin: float, tint: float) -> tuple[float, float]:
    """Il colore (x, y) della luce con questa temperatura e questa tinta."""
    mired = 1e6 / kelvin
    # Le due linee della tabella tra cui cade la temperatura (oltre i bordi della
    # tabella si prolunga l'ultimo tratto, come nel kit DNG).
    i = int(np.clip(np.searchsorted(_MIRED, mired, side="right") - 1, 0, len(_MIRED) - 2))
    f = (_MIRED[i + 1] - mired) / (_MIRED[i + 1] - _MIRED[i])  # peso della linea i
    u = _U[i] * f + _U[i + 1] * (1.0 - f)
    v = _V[i] * f + _V[i + 1] * (1.0 - f)
    # Direzione della linea di uguale temperatura in quel punto (media pesata).
    direction = _DIRECTION[i] * f + _DIRECTION[i + 1] * (1.0 - f)
    direction /= np.linalg.norm(direction)
    offset = tint / TINT_SCALE
    return _uv_to_xy(u + direction[0] * offset, v + direction[1] * offset)


def xy_to_temperature_tint(x: float, y: float) -> tuple[float, float]:
    """Temperatura (kelvin) e tinta di una luce di colore (x, y). L'inverso di
    `temperature_tint_to_xy` (a meno di frazioni di kelvin)."""
    u, v = _xy_to_uv(x, y)
    last_distance = 0.0
    for i in range(1, len(_MIRED)):
        # Distanza (con segno) del punto dalla linea i: positiva = dal lato delle
        # temperature più basse. Ci si ferma alla prima linea che il punto non supera.
        du, dv = _DIRECTION[i]
        distance = -(u - _U[i]) * dv + (v - _V[i]) * du
        if distance <= 0.0 or i == len(_MIRED) - 1:
            distance = -min(distance, 0.0)
            f = 0.0 if i == 1 else distance / (last_distance + distance)  # peso della linea i-1
            mired = _MIRED[i - 1] * f + _MIRED[i] * (1.0 - f)
            # La tinta: distanza lungo la linea interpolata dal punto della curva.
            uu = u - (_U[i - 1] * f + _U[i] * (1.0 - f))
            vv = v - (_V[i - 1] * f + _V[i] * (1.0 - f))
            direction = _DIRECTION[i] * (1.0 - f) + _DIRECTION[i - 1] * f
            direction /= np.linalg.norm(direction)
            tint = (uu * direction[0] + vv * direction[1]) * TINT_SCALE
            kelvin = 1e6 / mired if mired > 0 else float("inf")
            return float(kelvin), float(tint)
        last_distance = distance
    raise AssertionError("non raggiungibile")


# ---------------------------------------------------------------------------
# 2. Kelvin e tinta <-> neutro della fotocamera
# ---------------------------------------------------------------------------
def neutral_from_temperature_tint(kelvin: float, tint: float,
                                  color_matrix: np.ndarray = XYZ_D50_TO_PROPHOTO) -> np.ndarray:
    """Come il file registra un oggetto grigio sotto questa luce (stile AsShotNeutral):
    tre valori con il più alto uguale a 1. `color_matrix` = ColorMatrix1 (XYZ -> file).
    Per le luci fuori dalla gamma del file nessun valore scende sotto MIN_NEUTRAL."""
    neutral = color_matrix @ light_xyz(*temperature_tint_to_xy(kelvin, tint))
    return np.clip(neutral / neutral.max(), MIN_NEUTRAL, 1.0)


def temperature_tint_from_neutral(neutral, color_matrix: np.ndarray = XYZ_D50_TO_PROPHOTO
                                  ) -> tuple[float, float]:
    """Temperatura e tinta "come scattato" di un neutro (è ciò che Lightroom mostra
    per un file con quell'AsShotNeutral). Con una sola ColorMatrix basta un passaggio:
    dal neutro a XYZ con la matrice inversa, poi a xy."""
    xyz = np.linalg.solve(color_matrix, np.asarray(neutral, dtype=np.float64))
    total = xyz.sum()
    return xy_to_temperature_tint(xyz[0] / total, xyz[1] / total)


# Il "come scattato" del nostro DNG positivo: AsShotNeutral (1, 1, 1) con
# ColorMatrix1 = XYZ -> ProPhoto, cioè la luce D50. I valori esatti servono ai conti,
# quelli arrotondati (come li mostra e li scrive Lightroom) sono i default dei cursori.
AS_SHOT_KELVIN, AS_SHOT_TINT = temperature_tint_from_neutral(np.ones(3))
DEFAULT_KELVIN = float(round(AS_SHOT_KELVIN))
DEFAULT_TINT = float(round(AS_SHOT_TINT))


# ---------------------------------------------------------------------------
# 3. La matrice di bilanciamento
# ---------------------------------------------------------------------------
def camera_to_pcs(kelvin: float, tint: float,
                  color_matrix: np.ndarray = XYZ_D50_TO_PROPHOTO) -> np.ndarray:
    """La matrice "dai colori del file a XYZ D50" che il DNG SDK usa quando la luce
    della scena è (kelvin, tint) e il profilo ha solo ColorMatrix1.

    PCS -> file = ColorMatrix1 · Bradford(D50 -> luce), scalata perché il bianco D50
    diventi un neutro con il canale più alto = 1; poi si inverte.
    """
    light = light_xyz(*temperature_tint_to_xy(kelvin, tint))
    pcs_to_camera = color_matrix @ bradford_adaptation(WHITE_D50, light, BRADFORD_GAIN_LIMITS)
    pcs_to_camera = pcs_to_camera / (pcs_to_camera @ WHITE_D50).max()
    return np.linalg.inv(pcs_to_camera)


def white_balance_matrix(kelvin: float, tint: float) -> np.ndarray:
    """Matrice 3x3 (ProPhoto lineare -> ProPhoto lineare) per i cursori Temperatura e
    Tinta, sul nostro positivo (ColorMatrix1 = XYZ -> ProPhoto). Al "come scattato"
    (luce D50) è la matrice identità."""
    return XYZ_D50_TO_PROPHOTO @ camera_to_pcs(kelvin, tint)
