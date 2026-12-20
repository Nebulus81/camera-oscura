//! Livelli del fotogramma: gemelle di `core/inversion.density_percentiles` e
//! `core/inversion.density_median`, identiche al byte.
//!
//! Densità del campione (un pixel ogni `step` per lato, come `to_density(divided[::step, ::step])`)
//! e poi, canale per canale, gli stessi numeri di `np.percentile(..., axis=0)` (metodo "linear",
//! percentile come float di Python) e di `np.median(..., axis=0)` di numpy 2.5:
//! - il valore di posto k si trova per selezione (come `np.partition`): il NaN è il più grande;
//! - percentile: indice virtuale (n − 1) · p / 100 in double, interpolazione `_lerp` di numpy in
//!   float32 (peso convertito a float32; da 0,5 in su si parte dal valore più alto);
//! - mediana: media di numpy dei valori centrali, cioè (0 + a [+ b]) / conteggio in float32;
//! - un canale con un NaN dà il NaN dell'ultimo posto (come numpy).
//! L'ingresso si legge soltanto (anche una vista non contigua).
use std::cmp::Ordering;

use numpy::ndarray::{s, Array1, Array2, ArrayView3, Axis};
use numpy::{IntoPyArray, PyArray1, PyArray2, PyReadonlyArray3};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;

use crate::convert::{log10f, parallel};
use crate::develop::np_max;

const CN: usize = 3;
const MIN_TRANSMISSION: f64 = 1e-6; // inversion._MIN_TRANSMISSION

/// Ordine di `np.sort`/`np.partition` sui float: il NaN dopo tutto il resto.
#[inline]
pub(crate) fn order(a: &f32, b: &f32) -> Ordering {
    match (a.is_nan(), b.is_nan()) {
        (false, false) => a.partial_cmp(b).expect("niente NaN"),
        (true, true) => Ordering::Equal,
        (true, false) => Ordering::Greater,
        (false, true) => Ordering::Less,
    }
}

/// Le tre colonne della densità del campione: -log10(max(x, 1e-6)), in parallelo sulle righe.
fn density_columns(view: ArrayView3<'_, f32>, step: usize) -> PyResult<[Vec<f32>; CN]> {
    if view.shape()[2] != CN {
        return Err(PyValueError::new_err(format!("attesi {CN} canali, trovati {}", view.shape()[2])));
    }
    if step == 0 {
        return Err(PyValueError::new_err("passo del campione nullo"));
    }
    let sample = view.slice(s![..;step, ..;step, ..]);
    let (h, w) = (sample.shape()[0], sample.shape()[1]);
    if h * w == 0 {
        return Err(PyValueError::new_err("campione vuoto"));
    }
    let floor = MIN_TRANSMISSION as f32;
    let mut columns: [Vec<f32>; CN] = [vec![0.0; h * w], vec![0.0; h * w], vec![0.0; h * w]];
    let [r, g, b] = &mut columns;
    r.par_chunks_mut(w).zip(g.par_chunks_mut(w)).zip(b.par_chunks_mut(w)).enumerate().for_each(|(y, ((r, g), b))| {
        let row = sample.index_axis(Axis(0), y);
        for x in 0..w {
            r[x] = -log10f(np_max(row[[x, 0]], floor));
            g[x] = -log10f(np_max(row[[x, 1]], floor));
            b[x] = -log10f(np_max(row[[x, 2]], floor));
        }
    });
    Ok(columns)
}

/// I valori ai posti `ranks` (crescenti, senza doppi) della colonna, più l'ultimo (dove numpy
/// trova il NaN). La colonna si riordina in parte.
pub(crate) fn ranked(column: &mut [f32], ranks: &[usize]) -> (Vec<f32>, f32) {
    let mut values = Vec::with_capacity(ranks.len());
    let mut from = 0;
    for &rank in ranks {
        let (_, value, _) = column[from..].select_nth_unstable_by(rank - from, order);
        values.push(*value);
        from = rank + 1;
    }
    let last = if from < column.len() {
        *column[from..].iter().max_by(|a, b| order(a, b)).expect("non vuota")
    } else {
        *values.last().expect("almeno un posto")
    };
    (values, last)
}

/// Posti più bassi e più alti dell'interpolazione di numpy (`_get_indexes`), con -1 = ultimo.
pub(crate) fn neighbours(n: usize, virtual_index: f64) -> (i64, i64) {
    let (mut previous, mut next) = (virtual_index.floor() as i64, virtual_index.floor() as i64 + 1);
    if virtual_index >= (n - 1) as f64 {
        (previous, next) = (-1, -1);
    }
    if virtual_index < 0.0 {
        (previous, next) = (0, 0);
    }
    (previous, next)
}

pub(crate) fn position(n: usize, index: i64) -> usize {
    if index < 0 { n - 1 } else { index as usize }
}

/// I percentili `percentiles` (0…100) della densità del campione: righe = percentili, colonne = canali.
#[pyfunction]
pub fn density_percentiles<'py>(py: Python<'py>, divided: PyReadonlyArray3<'py, f32>, step: usize, percentiles: Vec<f64>)
    -> PyResult<Bound<'py, PyArray2<f32>>> {
    if percentiles.iter().any(|p| !(0.0..=100.0).contains(p)) {
        return Err(PyValueError::new_err("percentili fuori da 0…100"));
    }
    let view = divided.as_array();
    let out = parallel(py, || -> PyResult<Array2<f32>> {
        let mut columns = density_columns(view, step)?;
        let n = columns[0].len();
        let plan: Vec<(f64, i64, i64)> = percentiles.iter().map(|p| {
            let virtual_index = (n - 1) as f64 * (p / 100.0);
            let (previous, next) = neighbours(n, virtual_index);
            (virtual_index, previous, next)
        }).collect();
        let mut ranks: Vec<usize> = plan.iter().flat_map(|&(_, a, b)| [position(n, a), position(n, b)]).collect();
        ranks.sort_unstable();
        ranks.dedup();
        let found: Vec<(Vec<f32>, f32)> = columns.par_iter_mut().map(|c| ranked(c, &ranks)).collect();
        let mut out = Array2::<f32>::zeros((percentiles.len(), CN));
        for (c, (values, last)) in found.iter().enumerate() {
            let at = |index: i64| values[ranks.binary_search(&position(n, index)).expect("posto scelto")];
            for (row, &(virtual_index, previous, next)) in plan.iter().enumerate() {
                out[[row, c]] = if last.is_nan() {
                    *last
                } else {
                    let (a, b) = (at(previous), at(next));
                    let gamma = virtual_index - previous as f64; // previous = -1 sopra l'ultimo posto, come numpy
                    let diff = b - a;
                    if gamma >= 0.5 { b - diff * ((1.0 - gamma) as f32) } else { a + diff * (gamma as f32) }
                };
            }
        }
        Ok(out)
    })?;
    Ok(out.into_pyarray(py))
}

/// La mediana della densità del campione, canale per canale.
#[pyfunction]
pub fn density_median<'py>(py: Python<'py>, divided: PyReadonlyArray3<'py, f32>, step: usize) -> PyResult<Bound<'py, PyArray1<f32>>> {
    let view = divided.as_array();
    let out = parallel(py, || -> PyResult<Array1<f32>> {
        let mut columns = density_columns(view, step)?;
        let n = columns[0].len();
        let ranks: Vec<usize> = if n % 2 == 0 { vec![n / 2 - 1, n / 2] } else { vec![(n - 1) / 2] };
        let found: Vec<(Vec<f32>, f32)> = columns.par_iter_mut().map(|c| ranked(c, &ranks)).collect();
        Ok(Array1::from_iter(found.iter().map(|(values, last)| {
            if last.is_nan() {
                return *last;
            }
            let sum = values.iter().fold(0.0f32, |total, v| total + v); // somma di numpy: parte da 0
            sum / values.len() as f32
        })))
    })?;
    Ok(out.into_pyarray(py))
}
