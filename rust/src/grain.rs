//! La grana in Rust, gemelle di `core/adjustments/grain.py`:
//! - `grain_normalize`: uno strato di rumore diviso per il suo scarto (`normalize_layer`);
//! - `grain_combine`: i due strati mescolati e la varianza del campo (`combine_field`);
//! - `grain_pixels`: il positivo moltiplicato per la grana (`grain_pixels`).
//!
//! Il generatore casuale (numpy) e l'ingrandimento cubico (OpenCV) restano in Python.
//!
//! Identici al byte a numpy 2.5 su questo processore:
//! - le somme in double seguono l'ordine di numpy: somma a coppie (`pairwise_sum`, foglie di 128
//!   con 8 accumulatori) sull'array intero quando è già double; a blocchi di 8192 valori (la misura
//!   del buffer di numpy, `np.getbufsize()`) sommati uno dopo l'altro partendo da 0 quando numpy deve
//!   convertire da float32. L'albero delle somme è fisso: calcolarne i rami in parallelo non cambia
//!   il risultato;
//! - `exp` in float32 è l'algoritmo di numpy per i processori AVX2 + FMA3
//!   (`simd_exp_FLOAT` in `loops_exponent_log.dispatch.c.src`: riduzione di Cody-Waite, rapporto di
//!   due polinomi, esponente sommato ai bit; il compilatore di numpy fonde anche la moltiplicazione
//!   e la prima somma del quadrante in una FMA). Qui le FMA servono: numpy le usa. Verificato su
//!   tutti i 2^32 valori float32.
//!   **Limite noto**: numpy usa questo codice solo dove `opt_func_info` dice X86_V3 per `exp`
//!   float32. Su un processore senza AVX2/FMA3 (o con AVX-512) numpy usa un altro codice: nessun
//!   crash (senza FMA `mul_add` chiama `fmaf`, più lento ma esatto), però la grana di Rust e quella di
//!   Python possono differire nell'ultima cifra e `native.run` non se ne accorge (nessun errore). I
//!   test di confronto lì si saltano dicendo il motivo (`tests/test_rust_grain.py`);
//! - le altre operazioni in float32 una alla volta, nello stesso ordine di numpy (nessuna FMA).
use numpy::ndarray::{Array2, Array3, Axis};
use numpy::{IntoPyArray, PyArray2, PyArray3, PyReadonlyArray2, PyReadonlyArray3, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;

use crate::convert::parallel;

const CN: usize = 3;
/// Foglia della somma a coppie di numpy (`PW_BLOCKSIZE`).
const PW_BLOCK: usize = 128;
/// Valori per blocco quando numpy converte da float32 a double prima di sommare.
const NUMPY_BUFSIZE: usize = 8192;
/// Sotto questa misura un ramo della somma a coppie non si divide tra i thread.
const PARALLEL_MIN: usize = 1 << 16;
/// Valori per gruppo di lavoro in parallelo nelle operazioni elemento per elemento.
const CHUNK: usize = 1 << 16;

fn err<T>(text: &str) -> PyResult<T> {
    Err(PyValueError::new_err(text.to_string()))
}

// --------------------------------------------------------------------- somme come numpy
/// `pairwise_sum` di numpy sui valori `f(i)`, `i` in `start..start + n`.
fn pairwise<F: Fn(usize) -> f64 + Sync>(f: &F, start: usize, n: usize) -> f64 {
    if n < 8 {
        let mut res = 0.0f64;
        for i in start..start + n {
            res += f(i);
        }
        res
    } else if n <= PW_BLOCK {
        let mut r = [0.0f64; 8];
        for (j, v) in r.iter_mut().enumerate() {
            *v = f(start + j);
        }
        let whole = n - n % 8;
        let mut i = 8;
        while i < whole {
            for (j, v) in r.iter_mut().enumerate() {
                *v += f(start + i + j);
            }
            i += 8;
        }
        let mut res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        for k in whole..n {
            res += f(start + k);
        }
        res
    } else {
        let mut n2 = n / 2;
        n2 -= n2 % 8;
        if n >= PARALLEL_MIN {
            let (a, b) = rayon::join(|| pairwise(f, start, n2), || pairwise(f, start + n2, n - n2));
            a + b
        } else {
            pairwise(f, start, n2) + pairwise(f, start + n2, n - n2)
        }
    }
}

/// `np.add.reduce(float32, dtype=float64)` su un array contiguo: blocchi del buffer, ognuno a coppie.
fn cast_sum(values: &[f32]) -> f64 {
    let parts: Vec<f64> = values
        .par_chunks(NUMPY_BUFSIZE)
        .map(|block| pairwise(&|i| block[i] as f64, 0, block.len()))
        .collect();
    parts.iter().fold(0.0f64, |total, p| total + p)
}

/// `layer.std(dtype=np.float64)` di numpy (`_var`: media, scarti al quadrato, media, radice).
fn numpy_std(values: &[f32]) -> f64 {
    let n = values.len();
    let mean = cast_sum(values) / n as f64;
    let squares = pairwise(
        &|i| {
            let d = values[i] as f64 - mean;
            d * d
        },
        0,
        n,
    );
    (squares / n as f64).sqrt()
}

fn contiguous<'a>(array: &'a PyReadonlyArray2<'_, f32>, name: &str) -> PyResult<&'a [f32]> {
    match array.as_slice() {
        Ok(s) => Ok(s),
        // l'ordine delle somme di numpy cambia con gli array non contigui: qui solo i contigui
        Err(_) => err(&format!("{name}: serve un array contiguo")),
    }
}

fn to_array2(py: Python<'_>, h: usize, w: usize, data: Vec<f32>) -> PyResult<Bound<'_, PyArray2<f32>>> {
    let array = Array2::from_shape_vec((h, w), data).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(array.into_pyarray(py))
}

/// Lo strato diviso per il suo scarto (in float32); con scarto 0 una copia uguale.
#[pyfunction]
pub fn grain_normalize<'py>(py: Python<'py>, layer: PyReadonlyArray2<'py, f32>) -> PyResult<Bound<'py, PyArray2<f32>>> {
    let (h, w) = (layer.shape()[0], layer.shape()[1]);
    let values = contiguous(&layer, "layer")?;
    let mut out = vec![0.0f32; values.len()];
    if !values.is_empty() {
        parallel(py, || {
            let std = numpy_std(values);
            let s = std as f32;
            out.par_chunks_mut(CHUNK).zip(values.par_chunks(CHUNK)).for_each(|(o, v)| {
                for (a, b) in o.iter_mut().zip(v) {
                    *a = if std > 0.0 { *b / s } else { *b };
                }
            });
        });
    }
    to_array2(py, h, w, out)
}

/// `(fine_weight · fine + coarse_weight · coarse) / norm` in float32 (senza `coarse` solo il primo
/// termine) e la media dei quadrati in double (`np.mean(np.square(campo, dtype=np.float64))`).
#[pyfunction]
#[pyo3(signature = (fine, coarse, fine_weight, coarse_weight, norm))]
pub fn grain_combine<'py>(
    py: Python<'py>,
    fine: PyReadonlyArray2<'py, f32>,
    coarse: Option<PyReadonlyArray2<'py, f32>>,
    fine_weight: f64,
    coarse_weight: f64,
    norm: f64,
) -> PyResult<(Bound<'py, PyArray2<f32>>, f64)> {
    let (h, w) = (fine.shape()[0], fine.shape()[1]);
    let a = contiguous(&fine, "fine")?;
    let b = match &coarse {
        Some(c) => {
            if c.shape() != fine.shape() {
                return err("fine e coarse devono avere la stessa misura");
            }
            Some(contiguous(c, "coarse")?)
        }
        None => None,
    };
    let (fw, cw, nm) = (fine_weight as f32, coarse_weight as f32, norm as f32);
    let mut out = vec![0.0f32; a.len()];
    let variance = parallel(py, || {
        out.par_chunks_mut(CHUNK).enumerate().for_each(|(k, o)| {
            let base = k * CHUNK;
            for (j, v) in o.iter_mut().enumerate() {
                let i = base + j;
                let mut x = fw * a[i];
                if let Some(c) = b {
                    x += cw * c[i];
                }
                *v = x / nm;
            }
        });
        if out.is_empty() {
            return f64::NAN; // media di zero valori, come numpy
        }
        let field = &out;
        let sum = pairwise(
            &|i| {
                let x = field[i] as f64;
                x * x
            },
            0,
            field.len(),
        );
        sum / field.len() as f64
    });
    Ok((to_array2(py, h, w, out)?, variance))
}

/// Solo per i test (non è in `RUST_FUNCTIONS`): la somma con la conversione da float32 e lo scarto
/// in double di `numpy_std`, da confrontare al bit con `np.add.reduce(layer, dtype=np.float64)` e
/// `layer.std(dtype=np.float64)`. Dentro `grain_normalize` un ordine sbagliato della somma quasi mai
/// si vedrebbe: lo scarto non cambia al primo ordine spostando la media, e poi passa a float32.
#[pyfunction]
pub fn debug_numpy_std(py: Python<'_>, layer: PyReadonlyArray2<'_, f32>) -> PyResult<(f64, f64)> {
    let values = contiguous(&layer, "layer")?;
    if values.is_empty() {
        return err("array vuoto");
    }
    Ok(parallel(py, || (cast_sum(values), numpy_std(values))))
}

// --------------------------------------------------------------------- exp di numpy
const XMAX: f32 = 88.722_839_355_468_75;
const XMIN: f32 = -103.972_084_045_410_156_25;
const LOG2E: f32 = 1.442_695_040_888_963_4;
const CVT_MAGIC: f32 = 12_582_912.0; // 0x1.8p+23
const LN2_HIGH: f32 = -6.931_457_52e-1;
const LN2_LOW: f32 = -1.428_606_77e-6;
const P0: f32 = 9.999_999_999_980_870_924_916e-1;
const P1: f32 = 7.257_664_613_233_124_478_488e-1;
const P2: f32 = 2.473_615_434_895_520_810_817e-1;
const P3: f32 = 5.114_512_081_637_298_353_406e-2;
const P4: f32 = 6.757_896_990_527_504_603_057e-3;
const P5: f32 = 5.082_762_527_590_693_718_096e-4;
const Q0: f32 = 1.0;
const Q1: f32 = -2.742_335_390_411_667_452_936e-1;
const Q2: f32 = 2.159_509_375_685_829_852_307e-2;

/// `poly · 2^quadrant` sommando l'esponente ai bit (`fma_scalef_ps` di numpy, anche i subnormali).
#[inline(always)]
fn scalef(poly: f32, quadrant: f32) -> f32 {
    let add_exponent = |p: f32, q: f32| f32::from_bits((p.to_bits() as i32).wrapping_add((q as i32) << 23) as u32);
    const MIN_QUADRANT: f32 = -125.0;
    if quadrant <= MIN_QUADRANT {
        let diff = 0.0f32 - (quadrant - MIN_QUADRANT);
        let shift = diff as i32;
        let two_power_diff: i32 = if (0..32).contains(&shift) { 1i32 << shift } else { 0 }; // _mm256_sllv_epi32
        let p = add_exponent(poly, quadrant.max(MIN_QUADRANT));
        p / two_power_diff as f32
    } else {
        add_exponent(poly, quadrant)
    }
}

/// `np.exp` in float32 come `simd_exp_FLOAT` di numpy (AVX2 + FMA3).
#[inline(always)]
fn numpy_exp(x: f32) -> f32 {
    if x.is_nan() {
        return f32::NAN;
    }
    if x >= XMAX {
        return f32::INFINITY;
    }
    if x <= XMIN {
        return 0.0;
    }
    // arrotondamento all'intero più vicino: il compilatore di numpy fonde la moltiplicazione e la
    // prima somma in una FMA (verificato su tutti i 2^32 valori: con due passi 84 diversi)
    let mut quadrant = x.mul_add(LOG2E, CVT_MAGIC);
    quadrant -= CVT_MAGIC;
    let mut r = quadrant.mul_add(LN2_HIGH, x);
    r = quadrant.mul_add(LN2_LOW, r);
    r = quadrant.mul_add(0.0, r); // terzo passo di numpy con c3 = 0: lasciato com'è
    let mut num = P5.mul_add(r, P4);
    num = num.mul_add(r, P3);
    num = num.mul_add(r, P2);
    num = num.mul_add(r, P1);
    num = num.mul_add(r, P0);
    let mut den = Q2.mul_add(r, Q1);
    den = den.mul_add(r, Q0);
    scalef(num / den, quadrant)
}

/// Una riga: `out = pixel · exp(sigma · campo − offset)` per i tre canali.
#[inline(always)]
fn grain_row(row: &[f32], field: &[f32], sigma: f32, offset: f32, out: &mut [f32]) {
    for ((o, p), f) in out.chunks_exact_mut(CN).zip(row.chunks_exact(CN)).zip(field) {
        let gain = numpy_exp(sigma * *f - offset);
        for c in 0..CN {
            o[c] = p[c] * gain;
        }
    }
}

/// La stessa riga con le istruzioni FMA della macchina (`mul_add` altrimenti chiama `fmaf`, lento).
#[cfg(target_arch = "x86_64")]
#[target_feature(enable = "avx2,fma")]
unsafe fn grain_row_fma(row: &[f32], field: &[f32], sigma: f32, offset: f32, out: &mut [f32]) {
    grain_row(row, field, sigma, offset, out)
}

fn row_kernel() -> fn(&[f32], &[f32], f32, f32, &mut [f32]) {
    #[cfg(target_arch = "x86_64")]
    {
        if is_x86_feature_detected!("avx2") && is_x86_feature_detected!("fma") {
            return |r, f, s, o, out| unsafe { grain_row_fma(r, f, s, o, out) };
        }
    }
    grain_row
}

/// Il positivo (altezza × larghezza × 3) moltiplicato per `exp(sigma · campo − offset)`; `field` ha
/// le stesse righe e colonne dell'immagine (la parte del campo intero che le corrisponde).
#[pyfunction]
pub fn grain_pixels<'py>(
    py: Python<'py>,
    image: PyReadonlyArray3<'py, f32>,
    field: PyReadonlyArray2<'py, f32>,
    sigma: f64,
    offset: f64,
) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let view = image.as_array();
    let fview = field.as_array();
    if view.shape()[2] != CN {
        return err(&format!("attesi {CN} canali, trovati {}", view.shape()[2]));
    }
    let (h, w) = (view.shape()[0], view.shape()[1]);
    if fview.shape() != [h, w] {
        return err(&format!("campo {:?} per un'immagine {h}x{w}", fview.shape()));
    }
    let (s, o) = (sigma as f32, offset as f32);
    let kernel = row_kernel();
    let mut out = vec![0.0f32; h * w * CN];
    if w > 0 {
        parallel(py, || {
            out.par_chunks_mut(w * CN).enumerate().for_each(|(y, out_row)| {
                let frow = fview.index_axis(Axis(0), y);
                let frow_owned;
                let f: &[f32] = match frow.as_slice() {
                    Some(sl) => sl,
                    None => {
                        frow_owned = frow.to_vec();
                        &frow_owned
                    }
                };
                let irow = view.index_axis(Axis(0), y);
                let irow_owned;
                let p: &[f32] = match irow.as_slice() {
                    Some(sl) => sl,
                    None => {
                        irow_owned = irow.iter().copied().collect::<Vec<f32>>();
                        &irow_owned
                    }
                };
                kernel(p, f, s, o, out_row);
            })
        });
    }
    let array = Array3::from_shape_vec((h, w, CN), out).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(array.into_pyarray(py))
}
