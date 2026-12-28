//! The last step of `kernvix.evaluation.schema._normalize`: drop format characters (category Cf),
//! then collapse and trim whitespace as Python's `" ".join(text.split())` does.
//!
//! NFKC and case folding stay in Python, where they are already C and follow the interpreter's
//! Unicode version. The two tables below are checked against every code point by the parity tests.

use pyo3::prelude::*;
use std::sync::atomic::{AtomicU64, Ordering};

static CALLS: AtomicU64 = AtomicU64::new(0);

/// Python's `str.isspace()`: the same set in Unicode 15.0, 15.1 and 16.0.
fn is_space(c: char) -> bool {
    matches!(c,
        '\t'..='\r' | '\u{1c}'..=' ' | '\u{85}' | '\u{a0}' | '\u{1680}' | '\u{2000}'..='\u{200a}'
        | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}')
}

/// General category Cf: the same set in Unicode 15.0, 15.1 and 16.0.
fn is_format(c: char) -> bool {
    matches!(c,
        '\u{ad}' | '\u{600}'..='\u{605}' | '\u{61c}' | '\u{6dd}' | '\u{70f}'
        | '\u{890}'..='\u{891}' | '\u{8e2}' | '\u{180e}' | '\u{200b}'..='\u{200f}'
        | '\u{202a}'..='\u{202e}' | '\u{2060}'..='\u{2064}' | '\u{2066}'..='\u{206f}'
        | '\u{feff}' | '\u{fff9}'..='\u{fffb}' | '\u{110bd}' | '\u{110cd}'
        | '\u{13430}'..='\u{1343f}' | '\u{1bca0}'..='\u{1bca3}' | '\u{1d173}'..='\u{1d17a}'
        | '\u{e0001}' | '\u{e0020}'..='\u{e007f}')
}

/// A lone surrogate cannot become `&str`: PyO3 raises `UnicodeEncodeError` before this runs.
#[pyfunction]
fn collapse(text: &str) -> String {
    CALLS.fetch_add(1, Ordering::Relaxed);
    let mut out = String::with_capacity(text.len());
    let mut gap = false;
    for c in text.chars() {
        if is_format(c) {
            continue;
        }
        if is_space(c) {
            gap = true;
            continue;
        }
        if gap && !out.is_empty() {
            out.push(' ');
        }
        gap = false;
        out.push(c);
    }
    out
}

/// How often `collapse` ran in this process: proof that a native measurement was native.
#[pyfunction]
fn calls() -> u64 {
    CALLS.load(Ordering::Relaxed)
}

#[pymodule]
fn kernvix_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("BOUNDARY", 1)?;
    module.add_function(wrap_pyfunction!(collapse, module)?)?;
    module.add_function(wrap_pyfunction!(calls, module)?)
}
