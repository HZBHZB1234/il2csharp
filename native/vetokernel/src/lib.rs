//! The textual half of `dec/highlevel.py::_hetero_vetoed`, in Rust.
//!
//! That Python closure is the single hottest stable region of a lift (21% of
//! a 100-method cProfile): for every local it compiles 9-11 regexes with the
//! token baked in and scans every shadow line. The kernel below is a literal
//! character scan with the same decision table and the same short-circuit
//! order, so no regex is built per token.
//!
//! It returns a TRI-STATE, deliberately:
//!   `1`  definite veto (the Python function would return True);
//!   `0`  definite clean (the Python function would return False);
//!   `-1` defer -- an `&token` occurrence was found, and only Python can
//!        prove the binder's type (`_decl_type_of` / `_untyped_helper_arg`).
//! On -1 the untouched Python implementation runs, so the kernel can never
//! change a decision it cannot prove. Built or not, output is identical.
//!
//! Optional: see native/README.md. `IL2CSHARP_NO_NATIVE=1` forces Python.
use pyo3::prelude::*;

fn is_word(c: char) -> bool {
    c == '_' || c.is_alphanumeric()
}
fn nw_before(cs: &[char], i: usize) -> bool {
    i == 0 || !is_word(cs[i - 1])
}
fn nwd_before(cs: &[char], i: usize) -> bool {
    i == 0 || !(is_word(cs[i - 1]) || cs[i - 1] == '.')
}
fn nwdat_before(cs: &[char], i: usize) -> bool {
    i == 0 || !(is_word(cs[i - 1]) || cs[i - 1] == '.' || cs[i - 1] == '@')
}
fn nw_after(cs: &[char], i: usize) -> bool {
    i >= cs.len() || !is_word(cs[i])
}
fn spaces(cs: &[char], mut i: usize) -> usize {
    while i < cs.len() && cs[i].is_whitespace() {
        i += 1;
    }
    i
}
fn spaces1(cs: &[char], i: usize) -> Option<usize> {
    let j = spaces(cs, i);
    if j > i {
        Some(j)
    } else {
        None
    }
}
fn lit(cs: &[char], pat: &[char], i: usize) -> bool {
    i + pat.len() <= cs.len() && &cs[i..i + pat.len()] == pat
}

const RETURN: [char; 6] = ['r', 'e', 't', 'u', 'r', 'n'];
const OBJECT: [char; 6] = ['o', 'b', 'j', 'e', 'c', 't'];

/// `\b(?:ref|out|in)\s+TOKEN(?!\w)` at i -> end index.
fn ref_at(cs: &[char], tok: &[char], i: usize) -> Option<usize> {
    if !nw_before(cs, i) {
        return None;
    }
    let words: [&[char]; 3] = [&['r', 'e', 'f'], &['o', 'u', 't'], &['i', 'n']];
    for w in words.iter() {
        if lit(cs, w, i) {
            if let Some(k) = spaces1(cs, i + w.len()) {
                if lit(cs, tok, k) && nw_after(cs, k + tok.len()) {
                    return Some(k + tok.len());
                }
            }
        }
    }
    None
}

/// `&\s*TOKEN(?!\w)` at i -> end index.
fn amp_at(cs: &[char], tok: &[char], i: usize) -> Option<usize> {
    if cs.get(i) != Some(&'&') {
        return None;
    }
    let k = spaces(cs, i + 1);
    if lit(cs, tok, k) && nw_after(cs, k + tok.len()) {
        Some(k + tok.len())
    } else {
        None
    }
}

/// `(?<![\w.])TOKEN\s*\.\s*([A-Za-z_]\w*)` at i -> (member start, end).
fn mem_at(cs: &[char], tok: &[char], i: usize) -> Option<(usize, usize)> {
    if !nwd_before(cs, i) || !lit(cs, tok, i) {
        return None;
    }
    let mut j = spaces(cs, i + tok.len());
    if cs.get(j) != Some(&'.') {
        return None;
    }
    j = spaces(cs, j + 1);
    if j >= cs.len() || !(cs[j].is_ascii_alphabetic() || cs[j] == '_') {
        return None;
    }
    let start = j;
    j += 1;
    while j < cs.len() && is_word(cs[j]) {
        j += 1;
    }
    Some((start, j))
}

/// `(?<![\w.])TOKEN\s*\[` at i.
fn idx_at(cs: &[char], tok: &[char], i: usize) -> bool {
    nwd_before(cs, i)
        && lit(cs, tok, i)
        && cs.get(spaces(cs, i + tok.len())) == Some(&'[')
}

/// `^\s*return\s+TOKEN\s*;` -> end index.
fn ret_at(cs: &[char], tok: &[char]) -> Option<usize> {
    let i = spaces(cs, 0);
    if !lit(cs, &RETURN, i) {
        return None;
    }
    let k = spaces1(cs, i + RETURN.len())?;
    if !lit(cs, tok, k) {
        return None;
    }
    let j = spaces(cs, k + tok.len());
    if cs.get(j) == Some(&';') {
        Some(j + 1)
    } else {
        None
    }
}

/// `^\s*return\s+\(\s*object\s*\)` (the boxed-return exemption).
fn ret_box_at(cs: &[char]) -> bool {
    let i = spaces(cs, 0);
    if !lit(cs, &RETURN, i) {
        return false;
    }
    let k = match spaces1(cs, i + RETURN.len()) {
        Some(k) => k,
        None => return false,
    };
    if cs.get(k) != Some(&'(') {
        return false;
    }
    let j = spaces(cs, k + 1);
    if !lit(cs, &OBJECT, j) {
        return false;
    }
    cs.get(spaces(cs, j + OBJECT.len())) == Some(&')')
}

/// `TOKEN\s*=(?![=>])` at k -> end index.
fn def_end(cs: &[char], tok: &[char], k: usize) -> Option<usize> {
    if !lit(cs, tok, k) {
        return None;
    }
    let j = spaces(cs, k + tok.len());
    if cs.get(j) != Some(&'=') {
        return None;
    }
    if matches!(cs.get(j + 1), Some('=') | Some('>')) {
        return None;
    }
    Some(j + 1)
}

/// `^\s*(?:[A-Za-z_@][^=;(){}]*?\s+)?TOKEN\s*=(?![=>])` -> end index.
/// The optional type prefix is non-greedy in Python, so try each possible
/// whitespace run from left to right before giving it up.
fn def_at(cs: &[char], tok: &[char]) -> Option<usize> {
    let i = spaces(cs, 0);
    if i < cs.len() && (cs[i].is_ascii_alphabetic() || cs[i] == '_' || cs[i] == '@') {
        let mut j = i + 1;
        while j < cs.len() {
            let c = cs[j];
            if c == '=' || c == ';' || c == '(' || c == ')' || c == '{' || c == '}' {
                break;
            }
            if c.is_whitespace() {
                if let Some(e) = def_end(cs, tok, spaces(cs, j)) {
                    return Some(e);
                }
            }
            j += 1;
        }
    }
    def_end(cs, tok, i)
}

/// `\(\s*object\s*\)\s*(?:\(\s*TOKEN\s*\)|TOKEN(?!\w))` at i -> end index.
fn box_at(cs: &[char], tok: &[char], i: usize) -> Option<usize> {
    if cs.get(i) != Some(&'(') {
        return None;
    }
    let j = spaces(cs, i + 1);
    if !lit(cs, &OBJECT, j) {
        return None;
    }
    let k = spaces(cs, j + OBJECT.len());
    if cs.get(k) != Some(&')') {
        return None;
    }
    let q = spaces(cs, k + 1);
    if cs.get(q) == Some(&'(') {
        let r = spaces(cs, q + 1);
        if lit(cs, tok, r) {
            let s = spaces(cs, r + tok.len());
            if cs.get(s) == Some(&')') {
                return Some(s + 1);
            }
        }
    }
    if lit(cs, tok, q) && nw_after(cs, q + tok.len()) {
        return Some(q + tok.len());
    }
    None
}

/// `(?<![\w.@])TOKEN(?!\w)` anywhere in the line.
fn occ_hit(cs: &[char], tok: &[char]) -> bool {
    (0..cs.len()).any(|i| {
        nwdat_before(cs, i) && lit(cs, tok, i) && nw_after(cs, i + tok.len())
    })
}

fn sub_all<F>(cs: &[char], mut f: F) -> Vec<char>
where
    F: FnMut(&[char], usize) -> Option<usize>,
{
    let mut out = Vec::with_capacity(cs.len());
    let mut i = 0;
    while i < cs.len() {
        if let Some(e) = f(cs, i) {
            out.push(' ');
            i = e;
        } else {
            out.push(cs[i]);
            i += 1;
        }
    }
    out
}

fn sub_first<F>(cs: &[char], f: F) -> Vec<char>
where
    F: FnOnce(&[char]) -> Option<usize>,
{
    if let Some(e) = f(cs) {
        let mut out = vec![' '];
        out.extend_from_slice(&cs[e..]);
        out
    } else {
        cs.to_vec()
    }
}

fn known_member(m: &[char]) -> bool {
    for name in ["ToString", "GetHashCode", "GetType", "Equals"].iter() {
        let n: Vec<char> = name.chars().collect();
        if m == &n[..] {
            return true;
        }
    }
    false
}

/// `hetero_vetoed(shadow, token, ret_ok) -> 1 | 0 | -1` (see module doc).
#[pyfunction]
fn hetero_vetoed(shadow: Vec<String>, token: String, ret_ok: bool) -> i32 {
    if shadow.len() > 4000 {
        return 1; // same body-size guard as the Python function
    }
    let tok: Vec<char> = token.chars().collect();
    // Tokens are `vN`/`tN`/`s_xx` or their renamed `objN` spellings. Anything
    // else would be escaped by `re.escape` on the Python side; defer instead
    // of guessing at regex metacharacters.
    if tok.is_empty() || !tok.iter().all(|c| c.is_ascii_alphanumeric() || *c == '_') {
        return -1;
    }
    for line in &shadow {
        let cs: Vec<char> = line.chars().collect();

        if (0..cs.len()).any(|i| ref_at(&cs, &tok, i).is_some()) {
            return 1;
        }
        if (0..cs.len()).any(|i| amp_at(&cs, &tok, i).is_some()) {
            return -1; // needs `_untyped_helper_arg` / `_decl_type_of`
        }
        // `search`, not `finditer`: only the first member match is inspected.
        for i in 0..cs.len() {
            if let Some((ms, me)) = mem_at(&cs, &tok, i) {
                if !known_member(&cs[ms..me]) {
                    return 1;
                }
                break;
            }
        }
        if (0..cs.len()).any(|i| idx_at(&cs, &tok, i)) {
            return 1;
        }
        if ret_at(&cs, &tok).is_some() && !ret_box_at(&cs) && !ret_ok {
            return 1;
        }

        let rest = sub_first(&cs, |c| def_at(c, &tok));
        let rest = sub_all(&rest, |c, i| box_at(c, &tok, i));
        let rest = sub_all(&rest, |c, i| amp_at(c, &tok, i));
        let rest = sub_all(&rest, |c, i| mem_at(c, &tok, i).map(|(_, e)| e));
        let rest = sub_first(&rest, |c| ret_at(c, &tok));
        if occ_hit(&rest, &tok) {
            return 1;
        }
    }
    0
}

#[pymodule]
fn vetokernel(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(hetero_vetoed, m)?)?;
    Ok(())
}
