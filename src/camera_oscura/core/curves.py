"""Curve lisce che non tornano mai indietro ("monotone"), scritte a mano (niente scipy).

Servono a due cose:
- la curva dei toni dei profili di resa, come il Neutro (core/rendering_profiles.py);
- la spalla delle luci dell'anteprima (core/highlight_shoulder.py).
(I cursori dei toni del pannello Base usano curve misurate in tabella:
core/adjustments/tone_tables.py.)

Il metodo: tra due punti di controllo una cubica (Hermite), con le pendenze nei punti
scelte col metodo di Fritsch e Butland (lo stesso di PCHIP). Così la curva passa per tutti
i punti, è liscia e, se i punti salgono, sale sempre: un tono più chiaro resta più chiaro.
"""

from __future__ import annotations

import numpy as np


def monotone_slopes(x: np.ndarray, y: np.ndarray, start_slope: float, end_slope: float) -> np.ndarray:
    """Pendenze nei punti per una curva liscia che non torna mai indietro
    (metodo di Fritsch e Butland). Agli estremi la pendenza voluta, entro il limite che
    garantisce di non tornare indietro (3 volte la pendenza del tratto)."""
    h = np.diff(x)
    delta = np.diff(y) / h
    slopes = np.empty_like(y)
    for i in range(1, len(y) - 1):
        if delta[i - 1] * delta[i] <= 0:
            slopes[i] = 0.0
        else:
            w1 = 2 * h[i] + h[i - 1]
            w2 = h[i] + 2 * h[i - 1]
            slopes[i] = (w1 + w2) / (w1 / delta[i - 1] + w2 / delta[i])
    slopes[0] = min(start_slope, 3 * delta[0])
    slopes[-1] = min(end_slope, 3 * delta[-1])
    return slopes


def hermite(x: np.ndarray, y: np.ndarray, slopes: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Valuta la curva cubica (Hermite) che passa per i punti con le pendenze date."""
    i = np.clip(np.searchsorted(x, at) - 1, 0, len(x) - 2)
    h = x[i + 1] - x[i]
    t = (at - x[i]) / h
    t2, t3 = t * t, t * t * t
    return (
        (2 * t3 - 3 * t2 + 1) * y[i]
        + (t3 - 2 * t2 + t) * h * slopes[i]
        + (-2 * t3 + 3 * t2) * y[i + 1]
        + (t3 - t2) * h * slopes[i + 1]
    )
