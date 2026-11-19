//! `il2cpp.text.mask_spans`, in Rust: blank string/char literals and comments
//! with NULs, same character length, one character in one character out.
//!
//! This is P3's first kernel (docs/plans/2026-11-16-pyo3-rust-feasibility.md).
//! The Python original scans a rendered line with one precompiled regex
//! (`_MASK_RE`) and is called ~800 times per lifted method; the profile put it
//! at 2.0 s of a 40 s profiled lift. The kernel is a straight character scan
//! with no regex, so it is the same decision table the regex alternation
//! encodes, in the same left-to-right order:
//!
//! ```text
//! // ... end of line
//! /* ... */            (no "*/" -> mask to end, report the open block)
//! @"..."               ("" is an escaped quote)
//! "..."                (\x is an escape)
//! '...'                (\x is an escape)
//! ```
//!
//! The output is a `String` of NULs per *character* (not per byte): the Python
//! side guarantees "same length, token spans stay aligned", and a multi-byte
//! UTF-8 literal would otherwise shift every later span.
//!
//! The build is optional and never a repository artifact: see README.md.
use pyo3::prelude::*;

fn find_pair(chars: &[char], from: usize, a: char, b: char) -> Option<usize> {
    let mut j = from;
    while j + 1 < chars.len() {
        if chars[j] == a && chars[j + 1] == b {
            return Some(j + 2);
        }
        j += 1;
    }
    None
}

/// Mask one span starting at `k`; `None` means "not a span start".
fn span_end(chars: &[char], k: usize) -> Option<(usize, bool)> {
    let n = chars.len();
    let c = chars[k];
    let next = if k + 1 < n { Some(chars[k + 1]) } else { None };
    match (c, next) {
        ('/', Some('/')) => Some((n, false)),
        ('/', Some('*')) => match find_pair(chars, k + 2, '*', '/') {
            Some(end) => Some((end, false)),
            None => Some((n, true)), // unterminated: an open block
        },
        ('@', Some('"')) => {
            let mut j = k + 2;
            while j < n {
                if chars[j] == '"' {
                    if j + 1 < n && chars[j + 1] == '"' {
                        j += 2; // "" inside a verbatim string
                        continue;
                    }
                    return Some((j + 1, false));
                }
                j += 1;
            }
            Some((n, false))
        }
        ('"', _) | ('\'', _) => {
            let quote = c;
            let mut j = k + 1;
            while j < n {
                if chars[j] == '\\' {
                    // `\\.` is the Python escape: `.` does not match a
                    // newline, so a backslash followed by one is NOT an escape
                    // -- the alternative fails and the unterminated form masks
                    // to end of line. Getting this wrong closes the literal at
                    // the next quote instead (found by the random-line parity
                    // test, not by any rendered line, which never has '\n').
                    if j + 1 < n && chars[j + 1] != '\n' {
                        j += 2;
                        continue;
                    }
                    return Some((n, false));
                }
                if chars[j] == quote {
                    return Some((j + 1, false));
                }
                j += 1;
            }
            Some((n, false))
        }
        _ => None,
    }
}

fn scan(chars: &[char], start: usize) -> (String, bool) {
    let n = chars.len();
    let mut out = String::with_capacity(n);
    let mut last = start;
    let mut in_block = false;
    let mut k = start;
    while k < n {
        match span_end(chars, k) {
            None => k += 1,
            Some((end, opened)) => {
                if k > last {
                    out.extend(&chars[last..k]);
                }
                for _ in k..end {
                    out.push('\0');
                }
                last = end;
                if opened {
                    in_block = true;
                }
                k = end;
            }
        }
    }
    if last < n {
        out.extend(&chars[last..n]);
    }
    (out, in_block)
}

/// `mask_spans(line, in_block_comment) -> (masked, in_block_comment)`
#[pyfunction]
fn mask_spans(line: &str, in_block_comment: bool) -> (String, bool) {
    let chars: Vec<char> = line.chars().collect();
    let n = chars.len();
    if in_block_comment {
        // the caller's open block comment runs to its own "*/" or the line end
        match find_pair(&chars, 0, '*', '/') {
            None => return ("\0".repeat(n), true),
            Some(pre) => {
                let (rest, in_block) = scan(&chars, pre);
                let mut out = "\0".repeat(pre);
                out.push_str(&rest);
                return (out, in_block);
            }
        }
    }
    scan(&chars, 0)
}

#[pymodule]
fn maskkernel(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(mask_spans, m)?)?;
    Ok(())
}
