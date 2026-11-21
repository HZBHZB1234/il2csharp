//! The image-name scan at the top of `Il2Cpp.find_registrations`, in Rust.
//!
//! Python loops over the 162 image names and calls `mmap.find(name + b'\0',
//! pos)` for each, advancing by one byte so overlapping hits are kept: 326
//! whole-file searches over a 156 MB binary, ~9 s of the load's cProfile.
//! This kernel keeps a byte -> candidate-names bucket and walks the binary
//! once, comparing only the names whose first byte matches. It returns every
//! `(offset, name_index)`; Python still owns `_off2va` and the `name_vas`
//! set, so the registration result is the same set of addresses.
//!
//! Optional: see native/README.md. `IL2CSHARP_NO_NATIVE=1` forces Python.
use pyo3::buffer::PyBuffer;
use pyo3::prelude::*;

/// `scan_all(data, names) -> [(offset, name_index), ...]`
///
/// Same semantics as the Python loop: all occurrences of each byte string,
/// including overlapping ones, in name order (the caller folds into a set).
#[pyfunction]
fn scan_all(data: &Bound<'_, PyAny>, names: Vec<Vec<u8>>)
    -> PyResult<Vec<(usize, usize)>> {
    // The caller passes a `mmap`, not `bytes`: take the buffer protocol
    // directly so the scan stays zero-copy over the 156 MB mapping.
    let buf = PyBuffer::<u8>::get(data)?;
    if !buf.is_c_contiguous() {
        return Err(pyo3::exceptions::PyBufferError::new_err(
            "namescan needs a contiguous byte buffer"));
    }
    let data = unsafe {
        std::slice::from_raw_parts(buf.buf_ptr() as *const u8, buf.len_bytes())
    };
    let mut first: Vec<Vec<usize>> = vec![Vec::new(); 256];
    let mut empty: Vec<usize> = Vec::new();
    for (k, name) in names.iter().enumerate() {
        if let Some(&b) = name.first() {
            first[b as usize].push(k);
        } else {
            empty.push(k);          // bytes.find(b'') also matches at len(data)
        }
    }
    let mut out = Vec::new();
    for i in 0..data.len() {
        let bucket = &first[data[i] as usize];
        for &k in bucket.iter() {
            let name = &names[k];
            if i + name.len() <= data.len() && &data[i..i + name.len()] == &name[..] {
                out.push((i, k));
            }
        }
        for &k in empty.iter() {
            out.push((i, k));
        }
    }
    for &k in empty.iter() {
        out.push((data.len(), k));
    }
    Ok(out)
}

#[pymodule]
fn namescan(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(scan_all, m)?)?;
    Ok(())
}
