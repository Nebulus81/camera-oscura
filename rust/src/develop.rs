//! Sviluppo dei pixel: gemelle di tre funzioni Python, identiche al byte.
//! - `profile_rgb_tone`: profilo di resa "RGB tone" con la spalla delle luci
//!   (`core/rendering_profiles.profile_rgb_tone`, `core/highlight_shoulder.compress_with`);
//! - `tone_pixels`: Contrasto, Luci, Ombre, Bianchi, Neri (`core/adjustments/basic.tone_pixels`);
//! - `presence_pixels`: Vividezza e Saturazione (`core/adjustments/basic.presence_pixels`).
//!
//! Come si resta identici a numpy:
//! - ogni operazione nello stesso ordine e con la stessa precisione (f32 dove numpy lavora in
//!   float32, f64 dove passa a float64, conversioni nello stesso punto); Rust non fonde mai
//!   moltiplicazione e somma (nessuna FMA) e il modulo non usa istruzioni di un processore preciso;
//! - `log2` ed `exp2` dalla libreria matematica di Windows (ucrt), la stessa che usa numpy su questi
//!   processori (verificato: stessi risultati su 200 000 valori, float32 e float64);
//! - massimo, minimo e `clip` con le regole di numpy: il NaN passa sempre; a valori uguali il massimo
//!   e il minimo danno il secondo (così `-0.0`/`0.0` escono come in numpy), `clip` tiene il valore;
//! - `interp` con l'algoritmo di `np.interp`.
//! Ogni pixel è indipendente dagli altri: si calcolano in parallelo senza cambiare il risultato.
//! L'ingresso si legge soltanto; il risultato è un array nuovo.
use numpy::{IntoPyArray, PyArray3, PyReadonlyArray1, PyReadonlyArray3, PyUntypedArrayMethods};
use pyo3::exceptions::{PyIndexError, PyValueError};
use pyo3::prelude::*;
use rayon::prelude::*;

use crate::resize::pool;

const CN: usize = 3;
/// Pixel per gruppo di lavoro in parallelo.
const CHUNK: usize = 16384;

extern "C" {
    #[link_name = "log2f"]
    fn crt_log2f(x: f32) -> f32;
    #[link_name = "exp2f"]
    fn crt_exp2f(x: f32) -> f32;
    #[link_name = "log2"]
    fn crt_log2(x: f64) -> f64;
    #[link_name = "exp2"]
    fn crt_exp2(x: f64) -> f64;
}

#[inline]
fn log2f(x: f32) -> f32 {
    unsafe { crt_log2f(x) }
}
#[inline]
fn exp2f(x: f32) -> f32 {
    unsafe { crt_exp2f(x) }
}
#[inline]
fn log2(x: f64) -> f64 {
    unsafe { crt_log2(x) }
}
#[inline]
fn exp2(x: f64) -> f64 {
    unsafe { crt_exp2(x) }
}

// --------------------------------------------------------------------- regole di numpy
/// `np.maximum`: NaN passa; a valori uguali il secondo.
#[inline]
pub(crate) fn np_max(a: f32, b: f32) -> f32 {
    if a.is_nan() {
        a
    } else if b.is_nan() || !(a > b) {
        b
    } else {
        a
    }
}
/// `np.minimum`: NaN passa; a valori uguali il secondo.
#[inline]
pub(crate) fn np_min(a: f32, b: f32) -> f32 {
    if a.is_nan() {
        a
    } else if b.is_nan() || !(a < b) {
        b
    } else {
        a
    }
}
#[inline]
fn np_min64(a: f64, b: f64) -> f64 {
    if a.is_nan() {
        a
    } else if b.is_nan() || !(a < b) {
        b
    } else {
        a
    }
}
/// `np.clip`: NaN passa; dentro l'intervallo il valore resta (anche `-0.0`).
#[inline]
fn np_clip(x: f32, lo: f32, hi: f32) -> f32 {
    if x.is_nan() {
        return x;
    }
    let y = if x < lo { lo } else { x };
    if y > hi {
        hi
    } else {
        y
    }
}
#[inline]
fn np_clip64(x: f64, lo: f64, hi: f64) -> f64 {
    if x.is_nan() {
        return x;
    }
    let y = if x < lo { lo } else { x };
    if y > hi {
        hi
    } else {
        y
    }
}
#[inline]
fn max3(p: &[f32]) -> f32 {
    np_max(np_max(p[0], p[1]), p[2])
}
#[inline]
fn min3(p: &[f32]) -> f32 {
    np_min(np_min(p[0], p[1]), p[2])
}

/// `np.interp(x, xp, fp)` (xp crescente in senso stretto, almeno due punti).
#[inline]
fn interp(x: f64, xp: &[f64], fp: &[f64]) -> f64 {
    if x.is_nan() {
        return x;
    }
    let n = xp.len();
    if x < xp[0] {
        return fp[0];
    }
    if x >= xp[n - 1] {
        return fp[n - 1];
    }
    let j = xp.partition_point(|&v| v <= x) - 1;
    if xp[j] == x {
        return fp[j];
    }
    let slope = (fp[j + 1] - fp[j]) / (xp[j + 1] - xp[j]);
    let mut r = slope * (x - xp[j]) + fp[j];
    if r.is_nan() {
        r = slope * (x - xp[j + 1]) + fp[j + 1];
        if r.is_nan() && fp[j] == fp[j + 1] {
            r = fp[j];
        }
    }
    r
}

fn increasing(name: &str, xp: &[f64]) -> PyResult<()> {
    if xp.len() < 2 || xp.windows(2).any(|w| !(w[0] < w[1])) {
        return Err(PyValueError::new_err(format!("{name}: servono almeno due punti crescenti")));
    }
    Ok(())
}

fn vec64(a: &PyReadonlyArray1<'_, f64>) -> Vec<f64> {
    a.as_array().iter().copied().collect()
}

/// L'immagine (altezza, larghezza, 3) float32 contigua, come slice.
fn pixels<'a>(image: &'a PyReadonlyArray3<'_, f32>) -> PyResult<&'a [f32]> {
    if image.shape()[2] != CN {
        return Err(PyValueError::new_err(format!("attesi {CN} canali, trovati {}", image.shape()[2])));
    }
    image.as_slice().map_err(|_| PyValueError::new_err("ingresso non contiguo"))
}

/// Il calcolo `per_pixel(ingresso, uscita)` su ogni pixel, in parallelo e senza il GIL; un errore
/// di un pixel (NaN dove Python va in IndexError) ferma tutto.
fn run<'py, F>(py: Python<'py>, image: &PyReadonlyArray3<'py, f32>, per_pixel: F) -> PyResult<Bound<'py, PyArray3<f32>>>
where
    F: Fn(&[f32], &mut [f32]) -> Result<(), ()> + Sync,
{
    let src = pixels(image)?;
    let shape = image.shape();
    let (h, w) = (shape[0], shape[1]);
    let mut out = vec![0.0f32; src.len()];
    let work = |out: &mut [f32]| {
        out.par_chunks_mut(CHUNK * CN).zip(src.par_chunks(CHUNK * CN)).try_for_each(|(o, s)| {
            for (po, ps) in o.chunks_exact_mut(CN).zip(s.chunks_exact(CN)) {
                per_pixel(ps, po)?;
            }
            Ok(())
        })
    };
    let done: Result<(), ()> = py.detach(|| match pool() {
        Some(threads) => threads.install(|| work(&mut out)),
        None => work(&mut out),
    });
    if done.is_err() {
        // stesso esito di Python: un tono NaN non ha posto nella tabella
        return Err(PyIndexError::new_err("tono non valido (NaN): posizione fuori dalla tabella"));
    }
    let array = numpy::ndarray::Array3::from_shape_vec((h, w, CN), out).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(array.into_pyarray(py))
}

// --------------------------------------------------------------------- profilo di resa
struct Shoulder {
    x: Vec<f64>,
    y: Vec<f64>,
    slopes: Vec<f64>,
    knee: f32,
}

/// `curves.hermite` in un punto (stesso ordine delle operazioni).
#[inline]
fn hermite(sh: &Shoulder, at: f64) -> f64 {
    let (x, y, s) = (&sh.x, &sh.y, &sh.slopes);
    let n = x.len();
    let found = x.partition_point(|&v| v < at) as i64; // np.searchsorted, lato sinistro
    let i = (found - 1).clamp(0, n as i64 - 2) as usize;
    let h = x[i + 1] - x[i];
    let t = (at - x[i]) / h;
    let t2 = t * t;
    let t3 = t * t * t;
    (2.0 * t3 - 3.0 * t2 + 1.0) * y[i] + (t3 - 2.0 * t2 + t) * h * s[i] + (-2.0 * t3 + 3.0 * t2) * y[i + 1]
        + (t3 - t2) * h * s[i + 1]
}

/// `highlight_shoulder.compress_with` su un valore.
#[inline]
fn compress(v: f32, sh: &Shoulder) -> f32 {
    if !(v > sh.knee) {
        return np_clip(v, 0.0, 1.0);
    }
    let stops = log2(v as f64);
    let last = sh.x[sh.x.len() - 1];
    let curve = exp2(hermite(sh, np_min64(stops, last)));
    (if stops >= last { 1.0 } else { curve }) as f32
}

/// Il profilo di resa con il metodo "RGB tone": `xs`, `ys` i campioni della curva (float32),
/// `shoulder` la spalla delle luci (x, y, pendenze, ginocchio) o None.
#[pyfunction]
pub fn profile_rgb_tone<'py>(
    py: Python<'py>,
    image: PyReadonlyArray3<'py, f32>,
    xs: PyReadonlyArray1<'py, f32>,
    ys: PyReadonlyArray1<'py, f32>,
    shoulder: Option<(PyReadonlyArray1<'py, f64>, PyReadonlyArray1<'py, f64>, PyReadonlyArray1<'py, f64>, f32)>,
) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let xs: Vec<f64> = xs.as_array().iter().map(|&v| v as f64).collect();
    let ys: Vec<f64> = ys.as_array().iter().map(|&v| v as f64).collect();
    increasing("campioni del profilo", &xs)?;
    if ys.len() != xs.len() {
        return Err(PyValueError::new_err("campioni del profilo di lunghezze diverse"));
    }
    let shoulder = match shoulder {
        None => None,
        Some((x, y, slopes, knee)) => {
            let sh = Shoulder { x: vec64(&x), y: vec64(&y), slopes: vec64(&slopes), knee };
            increasing("spalla delle luci", &sh.x)?;
            if sh.y.len() != sh.x.len() || sh.slopes.len() != sh.x.len() {
                return Err(PyValueError::new_err("spalla delle luci di lunghezze diverse"));
            }
            Some(sh)
        }
    };
    let top = if shoulder.is_some() { 16.0f32 } else { 1.0f32 };
    run(py, &image, |p, o| {
        let c = [np_clip(p[0], 0.0, top), np_clip(p[1], 0.0, top), np_clip(p[2], 0.0, top)];
        let (high, low) = (max3(&c), min3(&c));
        let (high_in, low_in) = match &shoulder {
            Some(sh) => (compress(high, sh), compress(low, sh)),
            None => (high, low),
        };
        let high_t = interp(high_in as f64, &xs, &ys) as f32;
        let low_t = interp(low_in as f64, &xs, &ys) as f32;
        let span = high - low;
        if !(span > 0.0) {
            o.fill(high_t); // pixel grigio: la curva
        } else {
            let range = high_t - low_t;
            for ch in 0..CN {
                o[ch] = (c[ch] - low) / span * range + low_t;
            }
        }
        Ok(())
    })
}

// --------------------------------------------------------------------- toni
/// Costanti come in Python: il double arrotondato a float32 (`np.float32(1e-6)`), non il letterale.
#[inline]
fn min_level() -> f32 {
    1e-6f64 as f32
}
#[inline]
fn grey() -> f32 {
    0.18f64 as f32
}

struct Table {
    shift: Vec<f64>,
    diff: Vec<f64>,
}

impl Table {
    fn new(a: &PyReadonlyArray1<'_, f64>) -> PyResult<Self> {
        let shift = vec64(a);
        if shift.len() < 2 {
            return Err(PyValueError::new_err("tabella dei toni troppo corta"));
        }
        let diff = shift.windows(2).map(|w| w[1] - w[0]).collect(); // np.diff
        Ok(Table { shift, diff })
    }

    /// `basic._lookup` su un tono (in stop); Err se il tono è NaN (Python: IndexError).
    #[inline]
    fn lookup(&self, stops: f32, start: f64, scale: f64) -> Result<f32, ()> {
        let points = self.shift.len();
        let position = np_clip64((stops as f64 - start) * scale, 0.0, (points - 1) as f64);
        if position.is_nan() {
            return Err(());
        }
        let index = (position as i32).min(points as i32 - 2) as usize;
        let frac = position - index as f64;
        Ok((self.shift[index] + self.diff[index] * frac) as f32)
    }

    /// Il fattore di un tono: 2 ** spostamento, dal livello lineare `level`.
    #[inline]
    fn factor(&self, level: f32, start: f64, scale: f64) -> Result<f32, ()> {
        let stops = log2f(np_max(level, min_level()) / grey());
        Ok(exp2f(self.lookup(stops, start, scale)?))
    }
}

/// Contrasto, Luci, Ombre, Bianchi, Neri: gli spostamenti (stop) dei gruppi "brightest", "mean",
/// "rgb_tone" sulla tabella a passo regolare che parte da `start` (None = gruppo assente).
#[pyfunction]
pub fn tone_pixels<'py>(
    py: Python<'py>,
    image: PyReadonlyArray3<'py, f32>,
    start: f64,
    scale: f64,
    brightest: Option<PyReadonlyArray1<'py, f64>>,
    mean: Option<PyReadonlyArray1<'py, f64>>,
    rgb: Option<PyReadonlyArray1<'py, f64>>,
) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let brightest = brightest.as_ref().map(Table::new).transpose()?;
    let mean = mean.as_ref().map(Table::new).transpose()?;
    let rgb = rgb.as_ref().map(Table::new).transpose()?;
    let third = (1.0f64 / 3.0) as f32;
    run(py, &image, |p, o| {
        o.copy_from_slice(p);
        if let Some(t) = &brightest {
            let f = t.factor(max3(o), start, scale)?;
            for v in o.iter_mut() {
                *v *= f;
            }
        }
        if let Some(t) = &mean {
            let f = t.factor((o[0] + o[1] + o[2]) * third, start, scale)?;
            for v in o.iter_mut() {
                *v *= f;
            }
        }
        if let Some(t) = &rgb {
            let (high, low) = (max3(o), min3(o));
            let high_t = high * t.factor(high, start, scale)?;
            let low_t = low * t.factor(low, start, scale)?;
            let span = high - low;
            let k = if span > 0.0 { (high_t - low_t) / span } else { 0.0 };
            for v in o.iter_mut() {
                *v = (*v - low) * k + low_t;
            }
        }
        Ok(())
    })
}

// --------------------------------------------------------------------- presenza
/// `basic._scale_chroma` su un pixel: ogni canale si allontana (amount > 1) o si avvicina dal
/// grigio `centre`, senza mai scendere sotto lo zero.
#[inline]
fn scale_chroma(o: &mut [f32], amount: f32, centre: f32) {
    for v in o.iter_mut() {
        *v -= centre;
    }
    let mut a = amount;
    if a > 1.0 {
        let negative = np_min(min3(o), 0.0);
        let limit = if negative < 0.0 { centre / -negative } else { f32::INFINITY };
        a = np_min(a, np_max(limit, 1.0));
    }
    for v in o.iter_mut() {
        *v = *v * a + centre;
    }
}

/// Vividezza (griglia, guadagno, spostamento in stop; o None) e Saturazione (il fattore o None);
/// `weights` la luminanza ProPhoto in float32.
#[pyfunction]
pub fn presence_pixels<'py>(
    py: Python<'py>,
    image: PyReadonlyArray3<'py, f32>,
    vibrance: Option<(PyReadonlyArray1<'py, f64>, PyReadonlyArray1<'py, f64>, PyReadonlyArray1<'py, f64>)>,
    saturation: Option<f32>,
    weights: PyReadonlyArray1<'py, f32>,
) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let vibrance = match vibrance {
        None => None,
        Some((grid, gain, shift)) => {
            let (grid, gain, shift) = (vec64(&grid), vec64(&gain), vec64(&shift));
            increasing("griglia della Vividezza", &grid)?;
            if gain.len() != grid.len() || shift.len() != grid.len() {
                return Err(PyValueError::new_err("tabella della Vividezza di lunghezze diverse"));
            }
            Some((grid, gain, shift))
        }
    };
    let w: Vec<f32> = weights.as_array().iter().copied().collect();
    if w.len() != CN {
        return Err(PyValueError::new_err("servono tre pesi della luminanza"));
    }
    let third = (1.0f64 / 3.0) as f32;
    run(py, &image, |p, o| {
        o.copy_from_slice(p);
        if let Some((grid, gain, shift)) = &vibrance {
            let (b, d) = (max3(o), min3(o));
            let now = np_clip((b - d) / np_max(b, min_level()), 0.0, 1.0) as f64;
            let g = interp(now, grid, gain) as f32;
            let s = interp(now, grid, shift) as f32;
            let centre = (o[0] + o[1] + o[2]) * third;
            scale_chroma(o, g, centre);
            let e = exp2f(s);
            for v in o.iter_mut() {
                *v *= e;
            }
        }
        if let Some(a) = saturation {
            let luminance = o[0] * w[0] + o[1] * w[1] + o[2] * w[2];
            scale_chroma(o, a, luminance);
        }
        Ok(())
    })
}

// --------------------------------------------------------------------- solo per i test
/// Un panic dentro un thread del gruppo di calcolo, senza il GIL, come un errore vero a metà
/// lavoro (tests/test_rust_develop.py). Non è in `RUST_FUNCTIONS`: l'app non la chiama mai.
#[pyfunction]
pub fn debug_panic<'py>(py: Python<'py>, image: PyReadonlyArray3<'py, f32>) -> PyResult<Bound<'py, PyArray3<f32>>> {
    run(py, &image, |_p, _o| panic!("panic di prova a metà lavoro"))
}
