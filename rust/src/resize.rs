//! Riduzione "per area" (gemella di `cv2.resize(..., interpolation=cv2.INTER_AREA)` di OpenCV
//! 5.0 su float32 a 3 canali, usata da `core/export/files.resize_long_side`).
//!
//! Identica al byte: stesse tabelle dei pesi (calcolate in f64 e poi arrotondate a f32), stesse
//! somme in f32 nello stesso ordine (Rust non fonde mai moltiplicazione e somma in un'unica
//! istruzione). Due strade, come OpenCV:
//! - scala intera su tutti e due i lati: media dei blocchi, sommata a gruppi di quattro;
//! - altrimenti: per ogni riga d'arrivo, righe di partenza pesate (`beta`) sommate in ordine,
//!   ognuna con le colonne pesate (`alpha`).
//! Le righe d'arrivo sono indipendenti: si calcolano in parallelo senza cambiare il risultato.
//! Solo 3 canali: con 1 o 4 canali e scala 2 OpenCV usa istruzioni vettoriali sue (somme in
//! un altro ordine), e l'app non ne ha bisogno.
use numpy::{IntoPyArray, PyArray3, PyReadonlyArray3, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;
use std::sync::OnceLock;

const CN: usize = 3;
/// Righe d'arrivo per gruppo di lavoro in parallelo.
const BAND: usize = 8;

/// I thread della riduzione: uno per core FISICO. Il lavoro è limitato dalla memoria e i due
/// thread logici dello stesso core si rubano la cache: misurato su un processore a 8 core e 16
/// thread, con 8 thread ogni riduzione è più veloce che con 16 (6022 -> 2160: 12,9 contro 14,5
/// ms). Un gruppo nostro, non quello globale di rayon: il numero non dipende da altri moduli.
/// Se non si crea, si usa quello globale (il risultato non cambia, solo il tempo).
pub(crate) fn pool() -> Option<&'static rayon::ThreadPool> {
    static POOL: OnceLock<Option<rayon::ThreadPool>> = OnceLock::new();
    POOL.get_or_init(|| rayon::ThreadPoolBuilder::new().num_threads(num_cpus::get_physical().max(1)).build().ok())
        .as_ref()
}

/// Un peso: colonna (o riga) d'arrivo `di`, di partenza `si`, peso `alpha`.
struct Tap {
    di: usize,
    si: usize,
    alpha: f32,
}

/// Come `computeResizeAreaTab` di OpenCV: i pesi di ogni pixel di partenza dentro la cella
/// d'arrivo (le celle di bordo prendono solo la parte coperta).
fn area_table(ssize: usize, dsize: usize, cn: usize, scale: f64) -> Vec<Tap> {
    let mut tab = Vec::with_capacity(ssize * 2);
    let last = ssize as i64 - 1;
    for dx in 0..dsize {
        let fsx1 = dx as f64 * scale;
        let fsx2 = fsx1 + scale;
        let cell = scale.min(ssize as f64 - fsx1);
        let sx2 = (fsx2.floor() as i64).min(last);
        let sx1 = (fsx1.ceil() as i64).min(sx2);
        if sx1 as f64 - fsx1 > 1e-3 {
            tab.push(Tap { di: dx * cn, si: (sx1 - 1) as usize * cn, alpha: ((sx1 as f64 - fsx1) / cell) as f32 });
        }
        for sx in sx1..sx2 {
            tab.push(Tap { di: dx * cn, si: sx as usize * cn, alpha: (1.0 / cell) as f32 });
        }
        let tail = fsx2 - sx2 as f64;
        if tail > 1e-3 {
            tab.push(Tap { di: dx * cn, si: sx2 as usize * cn, alpha: (tail.min(1.0).min(cell) / cell) as f32 });
        }
    }
    tab
}

/// Scala intera `ix` × `iy` (OpenCV `resizeAreaFast_`): somma del blocco riga per riga,
/// quattro valori alla volta, poi per 1/area. I tre canali di un pixel insieme: ognuno con le
/// sue somme nello stesso ordine di OpenCV.
fn area_fast(src: &[f32], width: usize, out: &mut [f32], dw: usize, ix: usize, iy: usize) {
    let area = ix * iy;
    let scale = 1.0f32 / area as f32;
    let row = width * CN;
    let offsets: Vec<usize> = (0..iy).flat_map(|y| (0..ix).map(move |x| y * row + x * CN)).collect();
    if ix == 2 && iy == 2 {
        // il caso più comune (lati pari, metà esatta): due righe lette insieme, stesso ordine
        // di somma di sotto (in alto a sinistra, in alto a destra, in basso a sinistra, a destra)
        out.par_chunks_mut(dw * CN * BAND).enumerate().for_each(|(band, lines)| {
            for (r, line) in lines.chunks_exact_mut(dw * CN).enumerate() {
                let dy = band * BAND + r;
                let top = &src[2 * dy * row..(2 * dy + 1) * row];
                let bottom = &src[(2 * dy + 1) * row..(2 * dy + 2) * row];
                for ((pixel, a), b) in line.chunks_exact_mut(CN).zip(top.chunks_exact(2 * CN)).zip(bottom.chunks_exact(2 * CN)) {
                    for ch in 0..CN {
                        let mut sum = 0.0f32;
                        sum += ((a[ch] + a[ch + CN]) + b[ch]) + b[ch + CN];
                        pixel[ch] = sum * scale;
                    }
                }
            }
        });
        return;
    }
    out.par_chunks_mut(dw * CN).enumerate().for_each(|(dy, line)| {
        let top = dy * iy * row;
        for (dx, pixel) in line.chunks_exact_mut(CN).enumerate() {
            let start = top + dx * ix * CN;
            let v = |k: usize| &src[start + offsets[k]..start + offsets[k] + CN];
            let mut sum = [0.0f32; CN];
            let mut k = 0;
            while k + 4 <= area {
                let (a, b, c, d) = (v(k), v(k + 1), v(k + 2), v(k + 3));
                for ch in 0..CN {
                    sum[ch] += ((a[ch] + b[ch]) + c[ch]) + d[ch];
                }
                k += 4;
            }
            while k < area {
                let a = v(k);
                for ch in 0..CN {
                    sum[ch] += a[ch];
                }
                k += 1;
            }
            for ch in 0..CN {
                pixel[ch] = sum[ch] * scale;
            }
        }
    });
}

/// Scala qualsiasi (OpenCV `resizeArea_`). OpenCV riempie un buffer di riga (`buf`, da zero,
/// più `pixel × alpha` per ogni peso, in ordine) e poi lo somma alla riga d'arrivo con `beta`;
/// qui `buf` si riempie pixel per pixel con tre variabili (le stesse somme, nello stesso ordine).
fn area_general(src: &[f32], width: usize, height: usize, out: &mut [f32], dw: usize, dh: usize, sx: f64, sy: f64) {
    let xtab = area_table(width, dw, CN, sx);
    let ytab = area_table(height, dh, 1, sy);
    let row = width * CN;
    // prima voce di ogni colonna e di ogni riga d'arrivo (le tabelle sono in ordine d'arrivo)
    let first = |tab: &[Tap], n: usize, step: usize| {
        let mut starts = vec![tab.len(); n + 1];
        for (k, tap) in tab.iter().enumerate().rev() {
            starts[tap.di / step] = k;
        }
        starts
    };
    let xs = first(&xtab, dw, CN);
    let ys = first(&ytab, dh, 1);
    // a bande di righe d'arrivo: la riga di partenza a cavallo di due righe d'arrivo (stesso
    // `buf`, gli stessi numeri) si calcola una volta per banda invece di due
    let line_len = dw * CN;
    out.par_chunks_mut(line_len * BAND).enumerate().for_each(|(band, rows)| {
        let mut buf = vec![0.0f32; line_len];
        let mut buf_row = usize::MAX;
        for (r, sum) in rows.chunks_exact_mut(line_len).enumerate() {
            let dy = band * BAND + r;
            for (j, tap) in ytab[ys[dy]..ys[dy + 1]].iter().enumerate() {
                if tap.si != buf_row {
                    let line = &src[tap.si * row..(tap.si + 1) * row];
                    for (dx, value) in buf.chunks_exact_mut(CN).enumerate() {
                        let mut acc = [0.0f32; CN];
                        for x in &xtab[xs[dx]..xs[dx + 1]] {
                            let p = &line[x.si..x.si + CN];
                            for ch in 0..CN {
                                acc[ch] = acc[ch] + p[ch] * x.alpha;
                            }
                        }
                        value.copy_from_slice(&acc);
                    }
                    buf_row = tap.si;
                }
                let beta = tap.alpha;
                if j == 0 {
                    for (s, b) in sum.iter_mut().zip(&buf) {
                        *s = beta * *b;
                    }
                } else {
                    for (s, b) in sum.iter_mut().zip(&buf) {
                        *s = *s + beta * *b;
                    }
                }
            }
        }
    });
}

/// `pixels` (altezza, larghezza, 3) float32 contiguo, ridotto a `width` × `height`.
/// L'ingresso si legge soltanto; il risultato è un array nuovo.
#[pyfunction]
pub fn area_resize<'py>(
    py: Python<'py>,
    pixels: PyReadonlyArray3<'py, f32>,
    width: usize,
    height: usize,
) -> PyResult<Bound<'py, PyArray3<f32>>> {
    let shape = pixels.shape();
    let (sh, sw) = (shape[0], shape[1]);
    if shape[2] != CN {
        return Err(PyValueError::new_err(format!("attesi {CN} canali, trovati {}", shape[2])));
    }
    if sh == 0 || sw == 0 || width == 0 || height == 0 || width > sw || height > sh {
        return Err(PyValueError::new_err(format!("riduzione non valida: {sw}x{sh} -> {width}x{height}")));
    }
    let src = pixels.as_slice().map_err(|_| PyValueError::new_err("ingresso non contiguo"))?;
    // come OpenCV: scala = 1 / (arrivo / partenza), non partenza / arrivo (l'ultima cifra conta)
    let sx = 1.0 / (width as f64 / sw as f64);
    let sy = 1.0 / (height as f64 / sh as f64);
    let (ix, iy) = (sx.round_ties_even(), sy.round_ties_even());
    let mut out = vec![0.0f32; height * width * CN];
    let mut work = || {
        if width == sw && height == sh {
            out.copy_from_slice(src); // come OpenCV: copia (la somma cambierebbe -0.0 in +0.0)
        } else if (sx - ix).abs() < f64::EPSILON && (sy - iy).abs() < f64::EPSILON {
            area_fast(src, sw, &mut out, width, ix as usize, iy as usize);
        } else {
            area_general(src, sw, sh, &mut out, width, height, sx, sy);
        }
    };
    py.detach(|| match pool() {
        Some(threads) => threads.install(work),
        None => work(),
    });
    let array = numpy::ndarray::Array3::from_shape_vec((height, width, CN), out)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(array.into_pyarray(py))
}
