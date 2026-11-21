# Native kernels (optional)

Small PyO3 crates that `il2cpp/` uses **when they are built**, and ignores
otherwise. Nothing here is required: a fresh clone runs the pure-Python
implementations, and every kernel is byte-identical to the Python it replaces
(`tests/test_native_mask.py` is the parity gate, `tools/perf/body_parity.py` is
the corpus-level one).

They exist because P3's measured bottleneck is the statement-pass pipeline
(78% of a lift's wall clock), and the mask scanner alone is called ~800 times
per lifted method. See `docs/plans/2026-11-16-pyo3-rust-feasibility.md` for why
the loader and the lifter were *not* ported.

## Build

```
cd native/maskkernel
cargo build --release
```

`il2cpp/native_ext.py` then finds `native/maskkernel/target/release/maskkernel.dll`
(or `.so` / `.dylib`) automatically. Other locations it checks: an installed
`il2cpp.maskkernel` extension, or `$IL2CSHARP_NATIVE/maskkernel.<ext>`.

Requirements: a Rust toolchain (any recent stable) and, on Windows, the MSVC
linker that rustup's default host toolchain already needs. `pyo3` is pinned
with `abi3-py38`, so one build serves every Python ≥ 3.8 without linking
`pythonXY.dll`.

## Force the Python path

```
IL2CSHARP_NO_NATIVE=1 python il2csharp.py ...
```

That is also how the A/B in `tools/perf/body_parity.py` compares a kernel
against the implementation it replaces.

## maskkernel

`mask_spans(line, in_block_comment) -> (masked, in_block_comment)`, replacing
`il2cpp.text.mask_spans`: blanks string/char literals and comments with NULs
while preserving the line's character length. Measured on limbus v39, uniform
400-method sample: lift 82.4 -> 66.5 ms/method (19%), 400/400 bodies
byte-identical.

## vetokernel

`hetero_vetoed(shadow, token, ret_ok) -> 1 | 0 | -1`, replacing the textual
half of `dec/highlevel.py::_hetero_vetoed`: for every local, Python used to
compile 9-11 regexes with the token baked in and rescan every shadow line.
The Rust version is a literal character scan with the same short-circuit
order. It is deliberately tri-state: `-1` hands the one callback-dependent
branch (an `&token` whose binder type Python must prove) back to the untouched
Python implementation. `tests/test_native_veto.py` pins the decision table and
compares 120 real bodies with the kernel on and off; `body_parity` is the
corpus gate. Measured on limbus v39: this region was 21% of a 100-method
cProfile and touched by only 3 commits.

## namescan

`scan_all(data, names) -> [(offset, name_index), ...]`, replacing the
image-name search at the top of `Il2Cpp.find_registrations`: 326 whole-file
`mmap.find` calls over a 156 MB binary became one byte-bucketed pass. The
kernel only returns byte offsets; Python still owns `_off2va`, the `name_vas`
set and the rest of registration, so the Python loop remains the fallback and
the oracle (`IL2CSHARP_NO_NATIVE=1`). `tests/test_native_namescan.py` pins
overlapping hits, empty/absent patterns and the real fixture's candidate VAs.

## Adding another kernel

Keep the boundary a whole call, not a whole pass, until a pass has been ported
end to end; keep the Python implementation reachable (never delete it); and gate
the change on `body_parity --baseline` plus the scoped tree build. A kernel that
cannot be proven byte-identical is not worth its build dependency.
