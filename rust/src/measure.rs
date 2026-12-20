//! Misura del rullino: gemelle, identiche al byte, dei calcoli pesanti della base
//! automatica e del rilevamento del fotogramma, più la conversione della lettura RAW.
//!
//! - `block_average` = `film_base_auto._average_blocks`: media di blocchi f x f, come
//!   `blocks.mean(axis=(1, 3), dtype=float32)` di numpy su un array CONTIGUO: per ogni pixel e
//!   canale la somma in float32 parte da 0 e scorre il blocco riga per riga, poi diviso per f·f
//!   (la divisione di numpy passa dal double e torna a float32: stesso risultato della divisione
//!   in float32). Su una vista non contigua numpy può sommare in un altro ordine: lì resta Python.
//! - `tile_stats` = `film_base_auto._tile_stats`: mediana, 10° e 90° percentile di ogni
//!   quadratino e canale (`np.median` e `np.percentile(..., [10, 90])` sull'asse dei pixel).
//! - `run_stats` = `detection._run_stats`: per ogni colonna mediana del livello e percentili
//!   10/50/90 del dettaglio sui soli pixel di pellicola, senza NaN (`np.nanmedian`,
//!   `np.nanpercentile`), e quanti dettagli sono lontani dalla mediana più della soglia
//!   (tipo d'uscita come numpy: vedi la funzione).
//! - `unit_float` = `raw_io._unit_float`: dati a 16 bit di LibRaw → float32 0..1.
//!
//! Percentili: stessi numeri di numpy 2.5 (vedi levels.rs), ma in float64: con un ELENCO di
//! percentili numpy interpola con pesi float64 (b − a in float32, poi a + (b − a)·γ in double) e
//! restituisce float64; anche il confronto dei dettagli anomali avviene in double. Mediane: (0 + a [+ b]) / 2, la
//! somma di numpy parte da 0 (lo zero negativo diventa +0, come in numpy). Gli ingressi si
//! leggono soltanto.
use numpy::ndarray::{Array1, Array3, ArrayView2, ArrayView4, Axis};
use numpy::{IntoPyArray, PyArray1, PyArray3, PyReadonlyArray2, PyReadonlyArray3, PyReadonlyArray4};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;

use crate::convert::parallel;
use crate::levels::{neighbours, position, ranked};

const CN: usize = 3;

fn err<T>(text: &str) -> PyResult<T> {
    Err(PyValueError::new_err(text.to_string()))
}

/// Percentili lineari di numpy (`np.percentile` con un elenco di percentuali) dei valori
/// (riordinati in parte), in float64. Un NaN tra i valori dà NaN, come numpy.
fn percentiles(values: &mut [f32], percents: &[f64]) -> Vec<f64> {
    let n = values.len();
    let plan: Vec<(f64, i64, i64)> = percents.iter().map(|p| {
        let virtual_index = (n - 1) as f64 * (p / 100.0);
        let (previous, next) = neighbours(n, virtual_index);
        (virtual_index, previous, next)
    }).collect();
    let mut ranks: Vec<usize> = plan.iter().flat_map(|&(_, a, b)| [position(n, a), position(n, b)]).collect();
    ranks.sort_unstable();
    ranks.dedup();
    let (found, last) = ranked(values, &ranks);
    let at = |index: i64| found[ranks.binary_search(&position(n, index)).expect("posto scelto")];
    plan.iter().map(|&(virtual_index, previous, next)| {
        if last.is_nan() {
            return f64::NAN;
        }
        let (a, b) = (at(previous), at(next));
        let gamma = virtual_index - previous as f64; // previous = -1 sopra l'ultimo posto, come numpy
        let diff = (b - a) as f64;
        if gamma >= 0.5 { b as f64 - diff * (1.0 - gamma) } else { a as f64 + diff * gamma }
    }).collect()
}

/// Mediana di numpy (`np.median`, e `np.nanmedian` sui valori senza NaN): media dei valori
/// centrali partendo da 0. Un NaN tra i valori dà NaN.
fn median(values: &mut [f32]) -> f32 {
    let n = values.len();
    let ranks: Vec<usize> = if n % 2 == 0 { vec![n / 2 - 1, n / 2] } else { vec![(n - 1) / 2] };
    let (found, last) = ranked(values, &ranks);
    if last.is_nan() {
        return last;
    }
    let sum = found.iter().fold(0.0f32, |total, v| total + v);
    if n % 2 == 0 { sum / 2.0 } else { sum }
}

// ------------------------------------------------------------------ media di blocchi
/// Media di blocchi `factor` x `factor`; la fascia finale che non riempie un blocco si ignora.
#[pyfunction]
pub fn block_average<'py>(py: Python<'py>, pixels: PyReadonlyArray3<'py, f32>, factor: usize) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let view = pixels.as_array();
    if view.shape()[2] != CN {
        return err(&format!("attesi {CN} canali, trovati {}", view.shape()[2]));
    }
    if factor == 0 {
        return err("fattore di riduzione nullo");
    }
    let Some(flat) = view.as_slice() else {
        return err("serve un array contiguo (l'ordine delle somme di numpy vale solo lì)");
    };
    let (height, width) = (view.shape()[0], view.shape()[1]);
    let (h, w) = (height / factor, width / factor);
    let count = (factor * factor) as f32;
    let mut out = vec![0.0f32; h * w * CN];
    if w > 0 {
        parallel(py, || {
            out.par_chunks_mut(w * CN).enumerate().for_each(|(y, row)| {
                for x in 0..w {
                    let mut acc = [0.0f32; CN];
                    for i in 0..factor {
                        let start = ((y * factor + i) * width + x * factor) * CN;
                        for p in flat[start..start + factor * CN].chunks_exact(CN) {
                            for c in 0..CN {
                                acc[c] += p[c];
                            }
                        }
                    }
                    for c in 0..CN {
                        row[x * CN + c] = acc[c] / count;
                    }
                }
            })
        });
    }
    Ok(Array3::from_shape_vec((h, w, CN), out).expect("misure giuste").into_pyarray(py))
}

// ------------------------------------------------------------------ quadratini
/// Mediana, 10° e 90° percentile di ogni quadratino: `tiles` è righe x colonne x pixel x canali.
#[allow(clippy::type_complexity)]
#[pyfunction]
pub fn tile_stats<'py>(py: Python<'py>, tiles: PyReadonlyArray4<'py, f32>)
    -> PyResult<(Bound<'py, PyArray3<f32>>, Bound<'py, PyArray3<f64>>, Bound<'py, PyArray3<f64>>)> {
    let view: ArrayView4<'_, f32> = tiles.as_array();
    let (rows, cols, n, channels) = (view.shape()[0], view.shape()[1], view.shape()[2], view.shape()[3]);
    if channels != CN {
        return err(&format!("attesi {CN} canali, trovati {channels}"));
    }
    if n == 0 && rows * cols > 0 {
        return err("quadratini senza pixel");
    }
    let size = rows * cols * CN;
    let (mut med, mut p10, mut p90) = (vec![0.0f32; size], vec![0.0f64; size], vec![0.0f64; size]);
    if size > 0 {
        parallel(py, || {
            med.par_chunks_mut(cols * CN).zip(p10.par_chunks_mut(cols * CN)).zip(p90.par_chunks_mut(cols * CN))
                .enumerate().for_each(|(r, ((m, lo), hi))| {
                    let mut buffer = vec![0.0f32; n];
                    for c in 0..cols {
                        let tile = view.index_axis(Axis(0), r);
                        let tile = tile.index_axis(Axis(0), c);
                        for ch in 0..CN {
                            for (k, value) in buffer.iter_mut().enumerate() {
                                *value = tile[[k, ch]];
                            }
                            m[c * CN + ch] = median(&mut buffer);
                            let q = percentiles(&mut buffer, &[10.0, 90.0]);
                            lo[c * CN + ch] = q[0];
                            hi[c * CN + ch] = q[1];
                        }
                    }
                });
        });
    }
    let shape = (rows, cols, CN);
    let med = Array3::from_shape_vec(shape, med).expect("misure giuste").into_pyarray(py);
    let make = |v: Vec<f64>| Array3::from_shape_vec(shape, v).expect("misure giuste").into_pyarray(py);
    Ok((med, make(p10), make(p90)))
}

// ------------------------------------------------------------------ colonne del rilevamento
/// Per ogni colonna (righe x colonne, anche viste trasposte): mediana del livello e percentili
/// 10/50/90 del dettaglio sui pixel di pellicola senza NaN (NaN se non ce ne sono), e quanti
/// pixel di pellicola hanno |dettaglio − mediana del dettaglio| > soglia.
///
/// Tipo dei percentili come `np.nanpercentile(..., axis=0)`, che passa da `apply_along_axis`:
/// l'uscita prende il tipo del risultato della PRIMA colonna. Se la prima colonna non ha valori
/// quel risultato è un NaN float32 e tutte le colonne si arrotondano a float32; il confronto dei
/// dettagli anomali allora avviene in float32 (soglia di Python arrotondata a float32). Altrimenti
/// tutto float64.
#[allow(clippy::type_complexity)]
#[pyfunction]
pub fn run_stats<'py>(py: Python<'py>, level: PyReadonlyArray2<'py, f32>, detail: PyReadonlyArray2<'py, f32>,
                      film: PyReadonlyArray2<'py, bool>, threshold: f64)
    -> PyResult<(Bound<'py, PyArray1<f32>>, Bound<'py, PyAny>, Bound<'py, PyAny>, Bound<'py, PyAny>,
                 Bound<'py, PyArray1<i64>>)> {
    let (level, detail, film): (ArrayView2<'_, f32>, ArrayView2<'_, f32>, ArrayView2<'_, bool>) =
        (level.as_array(), detail.as_array(), film.as_array());
    if level.shape() != detail.shape() || level.shape() != film.shape() {
        return err("livello, dettaglio e pellicola con misure diverse");
    }
    let (rows, cols) = (level.shape()[0], level.shape()[1]);
    if cols == 0 {
        return err("nessuna colonna (numpy rifiuta apply_along_axis su un asse vuoto)");
    }
    let results: Vec<(f32, Option<[f64; 3]>)> = parallel(py, || {
        (0..cols).into_par_iter().map(|c| {
            let mut levels = Vec::with_capacity(rows);
            let mut details = Vec::with_capacity(rows);
            for r in 0..rows {
                if film[[r, c]] {
                    let (l, d) = (level[[r, c]], detail[[r, c]]);
                    if !l.is_nan() {
                        levels.push(l);
                    }
                    if !d.is_nan() {
                        details.push(d);
                    }
                }
            }
            let p50 = if levels.is_empty() { f32::NAN } else { median(&mut levels) };
            let q = (!details.is_empty()).then(|| {
                let q = percentiles(&mut details, &[10.0, 50.0, 90.0]);
                [q[0], q[1], q[2]]
            });
            (p50, q)
        }).collect()
    });
    let single = results[0].1.is_none();
    let quantile = |c: usize, k: usize| results[c].1.map_or(f64::NAN, |q| q[k]);
    let anomalous: Vec<i64> = parallel(py, || {
        (0..cols).into_par_iter().map(|c| {
            let middle = quantile(c, 1);
            let far = |d: f32| if single {
                (d - middle as f32).abs() > threshold as f32
            } else {
                (d as f64 - middle).abs() > threshold
            };
            (0..rows).filter(|&r| film[[r, c]] && far(detail[[r, c]])).count() as i64
        }).collect()
    });
    let p50 = Array1::from_iter(results.iter().map(|v| v.0)).into_pyarray(py);
    let column = |k: usize| -> Bound<'py, PyAny> {
        if single {
            Array1::from_iter((0..cols).map(|c| quantile(c, k) as f32)).into_pyarray(py).into_any()
        } else {
            Array1::from_iter((0..cols).map(|c| quantile(c, k))).into_pyarray(py).into_any()
        }
    };
    Ok((p50, column(0), column(1), column(2), Array1::from(anomalous).into_pyarray(py)))
}

// ------------------------------------------------------------------ lettura RAW
/// Dati a 16 bit → float32 diviso per 65535 (come `astype(float32)` e poi `/= float32(65535)`).
#[pyfunction]
pub fn unit_float<'py>(py: Python<'py>, rgb16: PyReadonlyArray3<'py, u16>) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let view = rgb16.as_array();
    let shape = (view.shape()[0], view.shape()[1], view.shape()[2]);
    let Some(flat) = view.as_slice() else {
        return err("serve un array contiguo");
    };
    let mut out = vec![0.0f32; flat.len()];
    parallel(py, || {
        out.par_chunks_mut(1 << 16).zip(flat.par_chunks(1 << 16)).for_each(|(o, s)| {
            for (o, s) in o.iter_mut().zip(s) {
                *o = *s as f32 / 65535.0;
            }
        })
    });
    Ok(Array3::from_shape_vec(shape, out).expect("misure giuste").into_pyarray(py))
}
