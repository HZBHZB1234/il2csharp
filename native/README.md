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

## Adding another kernel

Keep the boundary a whole call, not a whole pass, until a pass has been ported
end to end; keep the Python implementation reachable (never delete it); and gate
the change on `body_parity --baseline` plus the scoped tree build. A kernel that
cannot be proven byte-identical is not worth its build dependency.
