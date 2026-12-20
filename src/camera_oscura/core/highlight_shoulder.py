"""La "spalla" delle luci di Lightroom, per l'anteprima, i JPEG e i TIFF.

Il problema
-----------
Nel DNG le luci sopra il bianco della curva restano (sono dati veri, come in un RAW). Il
metodo di riferimento del formato DNG le taglia: ogni canale si ferma a 1 prima della curva.
Lightroom invece no: misurato con una tavola di prova (scripts/lr_chart.py),
applica la STESSA curva del profilo con lo stesso metodo "RGB tone", ma prima comprime
dolcemente le luci con una "spalla": parte circa 2,3 stop sotto il bianco e porta il massimo
del file (con un'esposizione di base di +1,54 stop sopra il bianco) proprio
al bianco. Così su una foto con luci forti Lightroom mostra lo 0,5% di pixel con un canale al massimo
invece del 5,3% della vecchia anteprima.

La tabella qui sotto è quella misurata sui grigi della tavola: ingresso e uscita in stop
rispetto al bianco della curva (0 = valore 1,0 dopo l'esposizione di base). Sotto il primo
punto la spalla non fa nulla; oltre l'ultimo vale il bianco. Tra i punti, curva monotona
(core/curves.py).

Limiti noti (spalla fissa; la regola adattiva è per una versione futura)
--------------------------------------------------------------------------------------
- In Lightroom la spalla si ADATTA alla foto: con luci forti fino al massimo del file
  (tavola, foto con luci forti) è esattamente questa; con luci più deboli Lightroom comprime
  meno, e l'anteprima viene un po' più scura e meno satura nelle luci di Lightroom.
- È misurata con un'esposizione di base di +1,54 e il cursore Esposizione a 0. Con un
  rullino che avesse un'esposizione di base molto diversa, o muovendo l'Esposizione,
  Lightroom cambia la spalla e l'anteprima ne è solo un'approssimazione.
- Con il cursore Esposizione mosso (tests/test_highlights.py): nei
  pixel il cursore agisce PRIMA della spalla, esattamente come spostare l'esposizione di
  base; il risultato resta in 0..1, senza buchi e con i toni in ordine da -5 a +5. Ma la
  spalla resta ferma rispetto al bianco della curva, quindi (Gold 200, base +1,54):
  con Esposizione -1 il massimo del file non arriva più al bianco (resta 0,25 stop sotto,
  prima della curva: luci un po' spente); con +1 tutto l'ultimo stop sotto il massimo del
  file diventa bianco puro (con +2 gli ultimi due). Lightroom invece, con l'Esposizione
  mossa, ricalcola la spalla (e in PV2012 il cursore ha una sua compressione delle luci):
  comprime di più e brucia di meno. Misurato (con Esposizione +1 il 2,21% dei
  pixel a bianco pieno contro lo 0% di Lightroom): limite noto,
  regola adattiva in v0.2.
Il DNG e il profilo Neutro NON cambiano: questa è solo la resa dell'anteprima.
"""

from __future__ import annotations

import numpy as np

from camera_oscura.core.curves import hermite, monotone_slopes

# (ingresso, uscita) in stop rispetto al bianco della curva, misurati sui grigi della tavola
# di prova (Lightroom Classic 15.6, esposizione di base della tavola +1,543 stop). Primo
# punto: dove la spalla comincia (sotto, ingresso = uscita); ultimo: il massimo del file, che
# va al bianco.
SHOULDER_STOPS = np.array([
    [-2.333, -2.333],
    [-2.000, -2.006],
    [-1.667, -1.697],
    [-1.333, -1.411],
    [-1.000, -1.148],
    [-0.667, -0.908],
    [-0.333, -0.692],
    [0.000, -0.502],
    [0.333, -0.340],
    [0.667, -0.206],
    [1.000, -0.103],
    [1.333, -0.030],
    [1.543, 0.000],
])
_X, _Y = SHOULDER_STOPS[:, 0], SHOULDER_STOPS[:, 1]
_SLOPES = monotone_slopes(_X, _Y, start_slope=1.0, end_slope=0.0)


# La spalla come dati (punti, pendenze, ginocchio in float32): la usa anche la gemella Rust del
# profilo di resa (rust/src/develop.rs), che non può chiamare una funzione Python.
SHOULDER = (_X, _Y, _SLOPES, np.float32(2.0 ** _X[0]))


def compress(values: np.ndarray) -> np.ndarray:
    """La spalla su valori lineari (1,0 = il bianco della curva): sotto la spalla uguali,
    sopra compressi, oltre il massimo misurato 1,0. Il risultato sta sempre in 0..1."""
    return compress_with(values, *SHOULDER)


def compress_with(values: np.ndarray, x: np.ndarray, y: np.ndarray, slopes: np.ndarray,
                  knee: np.float32) -> np.ndarray:
    """`compress` con la spalla passata come dati (SHOULDER)."""
    values = np.asarray(values, dtype=np.float32)
    out = np.clip(values, 0.0, 1.0)  # dove la spalla non agisce, o in fondo: com'era
    above = values > knee
    if np.any(above):
        stops = np.log2(values[above].astype(np.float64))
        out[above] = np.where(stops >= x[-1], 1.0, np.exp2(hermite(x, y, slopes, np.minimum(stops, x[-1]))))
    return out
