//! Codifica dei file: gemelle, identiche al byte, della codifica sRGB, della codifica
//! gamma del TIFF e della preparazione dei 16 bit del DNG.
//!
//! - `srgb_encode` = `color._srgb_encode`: curva sRGB su un float32 di qualsiasi forma;
//! - `tiff_data` = `files._tiff_data`: `round(clip(x)^(1/gamma) · 65535)` in uint16;
//! - `dng_data` = `dng._dng_data`: percentuale dei valori oltre 1 e `round(clip(x) · 65535)` in uint16.
//!
//! Regole di numpy copiate: `np.power` float32 passa dal `powf` della libreria di
//! Windows (`opt_func_info`: baseline, nessun codice SIMD per la potenza), quindi si chiama lo
//! stesso `powf`; le costanti Python diventano float32 (NEP 50: anche nel confronto
//! `x <= 0.0031308`); ogni operazione è separata (nessuna FMA); `np.round` = metà al pari;
//! `np.clip` lascia passare NaN. La media dei booleani di numpy somma 0 e 1 in double (esatta)
//! e divide in double. Gli ingressi si leggono soltanto.
use numpy::ndarray::{Array3, ArrayD};
use numpy::{IntoPyArray, PyArray3, PyArrayDyn, PyReadonlyArray3, PyReadonlyArrayDyn};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;

use crate::convert::parallel;

const CHUNK: usize = 1 << 16;

extern "C" {
    #[link_name = "powf"]
    fn crt_powf(x: f32, y: f32) -> f32;
}

#[inline]
fn powf(x: f32, y: f32) -> f32 {
    unsafe { crt_powf(x, y) }
}

/// `np.clip(x, 0, 1)`: NaN passa, `-0.0` resta.
#[inline]
fn clip01(x: f32) -> f32 {
    if x.is_nan() {
        return x;
    }
    let y = if x < 0.0 { 0.0 } else { x };
    if y > 1.0 { 1.0 } else { y }
}

/// `np.round(v).astype(np.uint16)` per valori già in 0..65535 (NaN → 0, come il cast di numpy qui).
#[inline]
fn to_u16(v: f32) -> u16 {
    v.round_ties_even() as u16
}

fn contiguous<'a, T>(slice: Option<&'a [T]>) -> PyResult<&'a [T]> {
    slice.ok_or_else(|| PyValueError::new_err("serve un array contiguo"))
}

/// Curva sRGB: `x <= 0.0031308` → `12.92 x`, altrimenti `1.055 x^(1/2.4) − 0.055`, su `clip(x, 0, 1)`.
#[pyfunction]
pub fn srgb_encode<'py>(py: Python<'py>, linear: PyReadonlyArrayDyn<'py, f32>) -> PyResult<Bound<'py, PyArrayDyn<f32>>> {
    let view = linear.as_array();
    let shape = view.shape().to_vec();
    let flat = contiguous(view.as_slice())?;
    let (threshold, exponent) = (0.0031308f64 as f32, (1.0f64 / 2.4) as f32);
    let (gain, offset, slope) = (1.055f64 as f32, 0.055f64 as f32, 12.92f64 as f32);
    let mut out = vec![0.0f32; flat.len()];
    parallel(py, || {
        out.par_chunks_mut(CHUNK).zip(flat.par_chunks(CHUNK)).for_each(|(o, s)| {
            for (o, &v) in o.iter_mut().zip(s) {
                let x = clip01(v);
                *o = if x <= threshold {
                    x * slope
                } else {
                    let p = powf(x, exponent) * gain;
                    p - offset
                };
            }
        })
    });
    Ok(ArrayD::from_shape_vec(shape, out).expect("misure giuste").into_pyarray(py))
}

/// 16 bit del TIFF: `round(clip(x)^(1/gamma) · 65535)`; `gamma` come in Python (double).
#[pyfunction]
pub fn tiff_data<'py>(py: Python<'py>, linear: PyReadonlyArray3<'py, f32>, gamma: f64) -> PyResult<Bound<'py, PyArray3<u16>>> {
    let view = linear.as_array();
    let shape = (view.shape()[0], view.shape()[1], view.shape()[2]);
    let flat = contiguous(view.as_slice())?;
    let exponent = (1.0 / gamma) as f32;
    let mut out = vec![0u16; flat.len()];
    parallel(py, || {
        out.par_chunks_mut(CHUNK).zip(flat.par_chunks(CHUNK)).for_each(|(o, s)| {
            for (o, &v) in o.iter_mut().zip(s) {
                *o = to_u16(powf(clip01(v), exponent) * 65535.0);
            }
        })
    });
    Ok(Array3::from_shape_vec(shape, out).expect("misure giuste").into_pyarray(py))
}

/// Percentuale dei valori oltre 1 e 16 bit del DNG `round(clip(x) · 65535)`.
#[pyfunction]
pub fn dng_data<'py>(py: Python<'py>, linear: PyReadonlyArray3<'py, f32>) -> PyResult<(f64, Bound<'py, PyArray3<u16>>)> {
    let view = linear.as_array();
    let shape = (view.shape()[0], view.shape()[1], view.shape()[2]);
    let flat = contiguous(view.as_slice())?;
    let mut out = vec![0u16; flat.len()];
    let over: usize = parallel(py, || {
        out.par_chunks_mut(CHUNK).zip(flat.par_chunks(CHUNK)).map(|(o, s)| {
            let mut count = 0usize;
            for (o, &v) in o.iter_mut().zip(s) {
                count += (v > 1.0) as usize;
                *o = to_u16(clip01(v) * 65535.0);
            }
            count
        }).sum()
    });
    let percent = over as f64 / flat.len() as f64 * 100.0;
    Ok((percent, Array3::from_shape_vec(shape, out).expect("misure giuste").into_pyarray(py)))
}
