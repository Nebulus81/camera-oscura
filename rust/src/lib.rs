//! Il motore in Rust di Camera Oscura. Funzioni: `area_resize` (resize.rs).
//!
//! Regole:
//! - ogni funzione ha la sua gemella in Python, con la stessa firma e lo stesso risultato al
//!   byte; Python la usa solo se è nell'elenco `RUST_FUNCTIONS` di `core/native.py`;
//! - `INTERFACE_VERSION` sale ogni volta che cambia una firma o il significato di un risultato,
//!   insieme a `core/native.INTERFACE_VERSION`: un modulo di un'altra versione viene rifiutato.
use pyo3::prelude::*;

mod resize;

/// Versione dell'interfaccia tra Python e Rust (vedi `core/native.INTERFACE_VERSION`).
const INTERFACE_VERSION: u32 = 2;

#[pymodule]
fn camera_oscura_rs(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("INTERFACE_VERSION", INTERFACE_VERSION)?;
    m.add_function(wrap_pyfunction!(resize::area_resize, m)?)?;
    Ok(())
}
