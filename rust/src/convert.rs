//! Conversione dei pixel: gemelle di sei funzioni Python, identiche al byte.
//! - `flat_field_divide`: la scansione divisa per la forma del campo piatto
//!   (`core/flat_field.flat_field_divide`);
//! - `frame_maps`, `canvas_maps`: i punti da campionare per la geometria del fotogramma e della
//!   scansione intera (`core/geometry/transform.remap_maps`; il ricampionamento resta a OpenCV);
//! - `divide_base`: la divisione per la base (`core/film_base.divide_base`);
//! - `invert_pixels`: l'inversione (`core/inversion.invert_pixels`);
//! - `channel_balance_pixels`: il bilanciamento canali
//!   (`core/adjustments/channel_balance.channel_balance_pixels`).
//!
//! Stesse regole di develop.rs: ogni operazione nello stesso ordine e con la stessa precisione di
//! numpy, nessuna FMA, `log10f`, `powf`, `cos` e `sin` dalla libreria di Windows (ucrt) come numpy e
//! Python su questi processori (verificato: identici su 200 000 valori ciascuna), massimo e minimo con
//! le regole di numpy. Ogni pixel (o riga di mappe) è indipendente: si calcola in parallelo senza
//! cambiare il risultato. L'ingresso si legge soltanto (anche una vista non contigua); il risultato è
//! un array nuovo, contiguo.
use numpy::ndarray::{Array2, Array3, ArrayView3, Axis, CowArray, Ix3};
use numpy::{IntoPyArray, PyArray2, PyArray3, PyReadonlyArray1, PyReadonlyArray2, PyReadonlyArray3};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;

use crate::develop::{np_max, np_min};
use crate::resize::pool;

const CN: usize = 3;
/// Pixel per gruppo di lavoro in parallelo.
const CHUNK: usize = 16384;

extern "C" {
    #[link_name = "log10f"]
    fn crt_log10f(x: f32) -> f32;
    #[link_name = "powf"]
    fn crt_powf(x: f32, y: f32) -> f32;
    #[link_name = "cos"]
    fn crt_cos(x: f64) -> f64;
    #[link_name = "sin"]
    fn crt_sin(x: f64) -> f64;
}

#[inline]
pub(crate) fn log10f(x: f32) -> f32 {
    unsafe { crt_log10f(x) }
}
#[inline]
fn powf(x: f32, y: f32) -> f32 {
    unsafe { crt_powf(x, y) }
}

fn err<T>(text: &str) -> PyResult<T> {
    Err(PyValueError::new_err(text.to_string()))
}

/// L'immagine (altezza, larghezza, 3) in ordine standard: la stessa memoria se è già contigua,
/// altrimenti una copia (viste girate o riflesse, ritagli).
fn standard<'a>(view: ArrayView3<'a, f32>) -> PyResult<CowArray<'a, f32, Ix3>> {
    if view.shape()[2] != CN {
        return err(&format!("attesi {CN} canali, trovati {}", view.shape()[2]));
    }
    if view.is_standard_layout() {
        Ok(CowArray::from(view))
    } else {
        Ok(CowArray::from(view.as_standard_layout().into_owned()))
    }
}

/// Esegue `work` senza il GIL, nel gruppo di thread del modulo (uno per core fisico).
pub(crate) fn parallel<R: Send>(py: Python<'_>, work: impl FnOnce() -> R + Send) -> R {
    py.detach(|| match pool() {
        Some(threads) => threads.install(work),
        None => work(),
    })
}

/// `per_pixel(ingresso, uscita)` su ogni pixel, in parallelo; il risultato è un array nuovo.
fn map_pixels<'py, F>(py: Python<'py>, image: &PyReadonlyArray3<'py, f32>, per_pixel: F) -> PyResult<Bound<'py, PyArray3<f32>>>
where
    F: Fn(&[f32], &mut [f32]) + Sync,
{
    let view = image.as_array();
    if view.shape()[2] != CN {
        return err(&format!("attesi {CN} canali, trovati {}", view.shape()[2]));
    }
    let (h, w) = (view.shape()[0], view.shape()[1]);
    let mut out = vec![0.0f32; h * w * CN];
    if let Some(flat) = view.as_slice() {
        parallel(py, || {
            out.par_chunks_mut(CHUNK * CN).zip(flat.par_chunks(CHUNK * CN)).for_each(|(o, s)| {
                for (po, ps) in o.chunks_exact_mut(CN).zip(s.chunks_exact(CN)) {
                    per_pixel(ps, po);
                }
            })
        });
    } else if w > 0 {
        // vista non contigua (ritaglio semplice, fotogramma girato o riflesso): letta riga per riga
        // in parallelo, senza copia
        parallel(py, || {
            out.par_chunks_mut(w * CN).enumerate().for_each(|(y, o)| {
                let row = view.index_axis(Axis(0), y);
                let mut p = [0.0f32; CN];
                for (x, po) in o.chunks_exact_mut(CN).enumerate() {
                    for (c, v) in p.iter_mut().enumerate() {
                        *v = row[[x, c]];
                    }
                    per_pixel(&p, po);
                }
            })
        });
    }
    let array = Array3::from_shape_vec((h, w, CN), out).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(array.into_pyarray(py))
}

fn three(a: &PyReadonlyArray1<'_, f32>, name: &str) -> PyResult<[f32; 3]> {
    let v: Vec<f32> = a.as_array().iter().copied().collect();
    if v.len() != CN {
        return err(&format!("{name}: servono tre valori"));
    }
    Ok([v[0], v[1], v[2]])
}

// --------------------------------------------------------------------- base e inversione
/// `pixels / divisor`, canale per canale.
#[pyfunction]
pub fn divide_base<'py>(py: Python<'py>, pixels: PyReadonlyArray3<'py, f32>, divisor: PyReadonlyArray1<'py, f32>) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let d = three(&divisor, "divisore")?;
    map_pixels(py, &pixels, |p, o| {
        for c in 0..CN {
            o[c] = p[c] / d[c];
        }
    })
}

/// Dalla trasmissione al positivo lineare: densità (−log10 della trasmissione, mai sotto
/// `min_transmission`), normalizzata tra nero e bianco, limitata al tetto, poi 10^(estensione ×
/// densità) − 1 diviso per `span`. Gli scalari arrivano in float64 e diventano float32 come in numpy.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn invert_pixels<'py>(
    py: Python<'py>,
    divided: PyReadonlyArray3<'py, f32>,
    black: PyReadonlyArray1<'py, f32>,
    white: PyReadonlyArray1<'py, f32>,
    ceiling: f64,
    scene_range: f64,
    span: f64,
    min_transmission: f64,
) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let black = three(&black, "nero")?;
    let white = three(&white, "bianco")?;
    let width = [white[0] - black[0], white[1] - black[1], white[2] - black[2]];
    let (ceiling, range, span, floor) = (ceiling as f32, scene_range as f32, span as f32, min_transmission as f32);
    map_pixels(py, &divided, |p, o| {
        for c in 0..CN {
            let mut d = -log10f(np_max(p[c], floor));
            d -= black[c];
            d /= width[c];
            d = np_min(d, ceiling);
            d *= range;
            let mut v = powf(10.0, d);
            v -= 1.0;
            o[c] = v / span;
        }
    })
}

// --------------------------------------------------------------------- bilanciamento canali
/// `np.sign`: 1, −1, 0 (anche per −0.0), il NaN passa.
#[inline]
fn np_sign(x: f32) -> f32 {
    if x > 0.0 {
        1.0
    } else if x < 0.0 {
        -1.0
    } else if x == 0.0 {
        0.0
    } else {
        x
    }
}

/// La curva a potenza di ogni canale (None = invariato): segno × |valore| ^ esponente.
#[pyfunction]
pub fn channel_balance_pixels<'py>(py: Python<'py>, image: PyReadonlyArray3<'py, f32>, gammas: Vec<Option<f64>>) -> PyResult<Bound<'py, PyArray3<f32>>> {
    if gammas.len() != CN {
        return err("servono tre esponenti");
    }
    let g: Vec<Option<f32>> = gammas.iter().map(|x| x.map(|v| v as f32)).collect();
    map_pixels(py, &image, |p, o| {
        for c in 0..CN {
            o[c] = match g[c] {
                Some(e) => np_sign(p[c]) * powf(p[c].abs(), e),
                None => p[c],
            };
        }
    })
}

// --------------------------------------------------------------------- campo piatto
/// La scansione divisa per la forma `small` (sh × sw × 3) ingrandita con l'interpolazione lineare:
/// per ogni colonna i campioni `x0`, `x1` e il peso `tx`, per ogni riga `i0`, `i1`, `ty`.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn flat_field_divide<'py>(
    py: Python<'py>,
    pixels: PyReadonlyArray3<'py, f32>,
    small: PyReadonlyArray3<'py, f32>,
    x0: PyReadonlyArray1<'py, i64>,
    x1: PyReadonlyArray1<'py, i64>,
    tx: PyReadonlyArray1<'py, f32>,
    i0: PyReadonlyArray1<'py, i64>,
    i1: PyReadonlyArray1<'py, i64>,
    ty: PyReadonlyArray1<'py, f32>,
) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let src = standard(pixels.as_array())?;
    let shape = standard(small.as_array())?;
    let (h, w) = (src.shape()[0], src.shape()[1]);
    let (sh, sw) = (shape.shape()[0], shape.shape()[1]);
    let index = |a: &PyReadonlyArray1<'py, i64>, len: usize, limit: usize, name: &str| -> PyResult<Vec<usize>> {
        let v: Vec<i64> = a.as_array().iter().copied().collect();
        if v.len() != len || v.iter().any(|&i| i < 0 || i as usize >= limit) {
            return err(&format!("indici del campo piatto non validi ({name})"));
        }
        Ok(v.into_iter().map(|i| i as usize).collect())
    };
    let (x0, x1) = (index(&x0, w, sw, "x0")?, index(&x1, w, sw, "x1")?);
    let (i0, i1) = (index(&i0, h, sh, "i0")?, index(&i1, h, sh, "i1")?);
    let tx: Vec<f32> = tx.as_array().iter().copied().collect();
    let ty: Vec<f32> = ty.as_array().iter().copied().collect();
    if tx.len() != w || ty.len() != h {
        return err("pesi del campo piatto di lunghezza sbagliata");
    }
    let ux: Vec<f32> = tx.iter().map(|t| 1.0 - t).collect(); // `1 - tx` in float32, come numpy
    let src = src.as_slice().expect("ordine standard");
    let small = shape.as_slice().expect("ordine standard");
    let mut out = vec![0.0f32; src.len()];
    parallel(py, || {
        out.par_chunks_mut(w * CN).enumerate().for_each(|(y, o)| {
            let (t, u) = (ty[y], 1.0 - ty[y]);
            let (a, b) = (&small[i0[y] * sw * CN..(i0[y] + 1) * sw * CN], &small[i1[y] * sw * CN..(i1[y] + 1) * sw * CN]);
            // la riga della forma per questa y: small[i0] * (1 - ty) + small[i1] * ty
            let row: Vec<f32> = a.iter().zip(b).map(|(p, q)| p * u + q * t).collect();
            let s = &src[y * w * CN..(y + 1) * w * CN];
            for x in 0..w {
                let (l, r) = (x0[x] * CN, x1[x] * CN);
                for c in 0..CN {
                    let gain = row[l + c] * ux[x] + row[r + c] * tx[x];
                    o[x * CN + c] = s[x * CN + c] / gain;
                }
            }
        })
    });
    let array = Array3::from_shape_vec((h, w, CN), out).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(array.into_pyarray(py))
}

// --------------------------------------------------------------------- geometria
/// Il piano letto dall'oggetto Python (GeometryPlan o CanvasPlan).
struct Homography([[f64; 3]; 3]);

impl Homography {
    fn read(plan: &Bound<'_, PyAny>) -> PyResult<Option<Self>> {
        let h = plan.getattr("homography")?;
        if h.is_none() {
            return Ok(None);
        }
        let h: PyReadonlyArray2<'_, f64> = h.extract()?;
        let a = h.as_array();
        if a.shape() != [3, 3] {
            return err("omografia non 3x3");
        }
        let mut m = [[0.0; 3]; 3];
        for (i, row) in m.iter_mut().enumerate() {
            for (j, v) in row.iter_mut().enumerate() {
                *v = a[[i, j]];
            }
        }
        Ok(Some(Homography(m)))
    }

    /// Dal quadrato unitario alla scansione, nel sistema di OpenCV (− 0,5).
    #[inline]
    fn apply(&self, u: f64, v: f64) -> (f32, f32) {
        let h = &self.0;
        let w = h[2][0] * u + h[2][1] * v + h[2][2];
        let sx = (h[0][0] * u + h[0][1] * v + h[0][2]) / w;
        let sy = (h[1][0] * u + h[1][1] * v + h[1][2]) / w;
        ((sx - 0.5) as f32, (sy - 0.5) as f32)
    }
}

fn bows(plan: &Bound<'_, PyAny>) -> PyResult<[f64; 4]> {
    let b: (f64, f64, f64, f64) = plan.getattr("bows")?.extract()?;
    Ok([b.0, b.1, b.2, b.3])
}

/// Le mappe (x, y) delle righe start..stop, larghezza `width`: `point(x, y)` per ogni centro di pixel.
fn maps<'py>(
    py: Python<'py>,
    width: usize,
    start: usize,
    stop: usize,
    point: impl Fn(f64, f64) -> (f32, f32) + Sync,
) -> PyResult<(Bound<'py, PyArray2<f32>>, Bound<'py, PyArray2<f32>>)> {
    if stop < start {
        return err("righe delle mappe al contrario");
    }
    let rows = stop - start;
    let mut mx = vec![0.0f32; rows * width];
    let mut my = vec![0.0f32; rows * width];
    if width > 0 {
        parallel(py, || {
            mx.par_chunks_mut(width).zip(my.par_chunks_mut(width)).enumerate().for_each(|(r, (ox, oy))| {
                let y = (start + r) as f64 + 0.5;
                for x in 0..width {
                    let (a, b) = point(x as f64 + 0.5, y);
                    ox[x] = a;
                    oy[x] = b;
                }
            })
        });
    }
    let shape = (rows, width);
    let mx = Array2::from_shape_vec(shape, mx).map_err(|e| PyValueError::new_err(e.to_string()))?;
    let my = Array2::from_shape_vec(shape, my).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok((mx.into_pyarray(py), my.into_pyarray(py)))
}

/// `GeometryPlan.source_points` per le righe start..stop del fotogramma d'arrivo.
#[pyfunction]
pub fn frame_maps<'py>(py: Python<'py>, plan: Bound<'py, PyAny>, width: usize, start: usize, stop: usize)
    -> PyResult<(Bound<'py, PyArray2<f32>>, Bound<'py, PyArray2<f32>>)> {
    let (pw, ph): (usize, usize) = (plan.getattr("width")?.extract()?, plan.getattr("height")?.extract()?);
    let (sample_w, sample_h): (f64, f64) = plan.getattr("sample_size")?.extract()?;
    let (frame_w, frame_h): (f64, f64) = plan.getattr("frame_size")?.extract()?;
    let delta: f64 = plan.getattr("delta")?.extract()?;
    let [top, right, bottom, left] = bows(&plan)?;
    let curved = [top, right, bottom, left].iter().any(|b| *b != 0.0);
    let h = Homography::read(&plan)?.ok_or_else(|| PyValueError::new_err("piano del fotogramma senza omografia"))?;
    let (pw, ph) = (pw as f64, ph as f64);
    let (cos, sin) = unsafe { (crt_cos(delta), crt_sin(delta)) };
    maps(py, width, start, stop, |x, y| {
        let dx = (x - pw / 2.0) * (sample_w / pw);
        let dy = (y - ph / 2.0) * (sample_h / ph);
        let px = frame_w / 2.0 + cos * dx - sin * dy;
        let py_ = frame_h / 2.0 + sin * dx + cos * dy;
        let (mut u, mut v) = (px / frame_w, py_ / frame_h);
        if curved {
            let arch_u = 4.0 * u * (1.0 - u);
            let arch_v = 4.0 * v * (1.0 - v);
            let nu = u + (1.0 - u) * (-left * arch_v) + u * (right * arch_v);
            let nv = v + (1.0 - v) * (-top * arch_u) + v * (bottom * arch_u);
            u = nu;
            v = nv;
        }
        h.apply(u, v)
    })
}

/// `CanvasPlan.source_points` per le righe start..stop della scansione intera corretta.
#[pyfunction]
pub fn canvas_maps<'py>(py: Python<'py>, plan: Bound<'py, PyAny>, width: usize, start: usize, stop: usize)
    -> PyResult<(Bound<'py, PyArray2<f32>>, Bound<'py, PyArray2<f32>>)> {
    let Some(h) = Homography::read(&plan)? else {
        // identità: i punti sono i centri dei pixel stessi
        return maps(py, width, start, stop, |x, y| ((x - 0.5) as f32, (y - 0.5) as f32));
    };
    let (cx, cy): (f64, f64) = plan.getattr("center")?.extract()?;
    let angle: f64 = plan.getattr("angle")?.extract()?;
    let (frame_w, frame_h): (f64, f64) = plan.getattr("frame_size")?.extract()?;
    let [top, right, bottom, left] = bows(&plan)?;
    let curved = [top, right, bottom, left].iter().any(|b| *b != 0.0);
    let (cos, sin) = unsafe { (crt_cos(angle), crt_sin(angle)) };
    maps(py, width, start, stop, |x, y| {
        let (dx, dy) = (x - cx, y - cy);
        let mut u = 0.5 + (cos * dx + sin * dy) / frame_w;
        let mut v = 0.5 + (-sin * dx + cos * dy) / frame_h;
        if curved {
            let uc = clip01(u);
            let vc = clip01(v);
            let arch_u = 4.0 * uc * (1.0 - uc);
            let arch_v = 4.0 * vc * (1.0 - vc);
            let nu = u + (1.0 - uc) * (-left * arch_v) + uc * (right * arch_v);
            let nv = v + (1.0 - vc) * (-top * arch_u) + vc * (bottom * arch_u);
            u = nu;
            v = nv;
        }
        h.apply(u, v)
    })
}

/// `np.clip(x, 0.0, 1.0)` su un float64: il NaN passa.
#[inline]
fn clip01(x: f64) -> f64 {
    if x.is_nan() {
        return x;
    }
    let y = if x < 0.0 { 0.0 } else { x };
    if y > 1.0 {
        1.0
    } else {
        y
    }
}

