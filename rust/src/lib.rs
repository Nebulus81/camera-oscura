//! Il motore in Rust di Camera Oscura. Funzioni: `area_resize` (resize.rs); `profile_rgb_tone`,
//! `tone_pixels`, `presence_pixels` (develop.rs); `flat_field_divide`, `frame_maps`,
//! `canvas_maps`, `divide_base`, `invert_pixels`, `channel_balance_pixels` (convert.rs);
//! `density_percentiles`, `density_median` (levels.rs); `grain_normalize`, `grain_combine`,
//! `grain_pixels` (grain.rs); `block_average`, `tile_stats`, `run_stats`, `unit_float`
//! (measure.rs); `srgb_encode`, `tiff_data`, `dng_data` (encode.rs).
//!
//! Regole:
//! - ogni funzione ha la sua gemella in Python, con la stessa firma e lo stesso risultato al
//!   byte; Python la usa solo se è nell'elenco `RUST_FUNCTIONS` di `core/native.py`;
//! - `INTERFACE_VERSION` sale ogni volta che cambia una firma o il significato di un risultato,
//!   insieme a `core/native.INTERFACE_VERSION`: un modulo di un'altra versione viene rifiutato.
use pyo3::prelude::*;

mod convert;
mod encode;
mod grain;
mod levels;
mod measure;
mod develop;
mod resize;

/// Versione dell'interfaccia tra Python e Rust (vedi `core/native.INTERFACE_VERSION`).
const INTERFACE_VERSION: u32 = 7;

#[pymodule]
fn camera_oscura_rs(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("INTERFACE_VERSION", INTERFACE_VERSION)?;
    m.add_function(wrap_pyfunction!(resize::area_resize, m)?)?;
    m.add_function(wrap_pyfunction!(develop::profile_rgb_tone, m)?)?;
    m.add_function(wrap_pyfunction!(develop::tone_pixels, m)?)?;
    m.add_function(wrap_pyfunction!(develop::presence_pixels, m)?)?;
    m.add_function(wrap_pyfunction!(develop::debug_panic, m)?)?;
    m.add_function(wrap_pyfunction!(convert::flat_field_divide, m)?)?;
    m.add_function(wrap_pyfunction!(convert::frame_maps, m)?)?;
    m.add_function(wrap_pyfunction!(convert::canvas_maps, m)?)?;
    m.add_function(wrap_pyfunction!(convert::divide_base, m)?)?;
    m.add_function(wrap_pyfunction!(convert::invert_pixels, m)?)?;
    m.add_function(wrap_pyfunction!(convert::channel_balance_pixels, m)?)?;
    m.add_function(wrap_pyfunction!(levels::density_percentiles, m)?)?;
    m.add_function(wrap_pyfunction!(levels::density_median, m)?)?;
    m.add_function(wrap_pyfunction!(grain::grain_normalize, m)?)?;
    m.add_function(wrap_pyfunction!(grain::grain_combine, m)?)?;
    m.add_function(wrap_pyfunction!(grain::grain_pixels, m)?)?;
    m.add_function(wrap_pyfunction!(grain::debug_numpy_std, m)?)?;
    m.add_function(wrap_pyfunction!(measure::block_average, m)?)?;
    m.add_function(wrap_pyfunction!(measure::tile_stats, m)?)?;
    m.add_function(wrap_pyfunction!(measure::run_stats, m)?)?;
    m.add_function(wrap_pyfunction!(measure::unit_float, m)?)?;
    m.add_function(wrap_pyfunction!(encode::srgb_encode, m)?)?;
    m.add_function(wrap_pyfunction!(encode::tiff_data, m)?)?;
    m.add_function(wrap_pyfunction!(encode::dng_data, m)?)?;
    Ok(())
}
