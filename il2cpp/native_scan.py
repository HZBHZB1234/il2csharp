"""Vectorised scans for the loader, with an exact pure-Python fallback.

The five registration scans were written as per-element Python loops over the
whole binary (164 MB on limbus v39): 9.5 M `struct.unpack_from` calls, 4.4 M
`bytes.find` calls, and 20 M pointer comparisons. They cost 43 s of the 50 s
runtime load, per `--workers` process -- and the answer they compute is a
handful of addresses.

numpy is **optional**. Every helper returns None when it is absent, and each
call site then runs the loop it always ran, so a machine without numpy gets the
same bytes and the same (slow) timing. The equivalence is not argued, it is
measured: `tools/perf/load_profile.py --no-numpy` prints a digest of the entire
resolved loader state, and the two modes must agree exactly
(docs/plans/2026-11-16-pyo3-rust-feasibility.md, P2a-T1b).

Why numpy and not Rust/PyO3: these are bulk byte/predicate scans of a
contiguous buffer, which is exactly what numpy already ships. The Rust
question in the plan is about the *lift*, not the loader.
"""
import os
import sys
from array import array

from il2cpp.common import frozen_array

# OpenBLAS allocates a buffer pool sized by the core count when numpy is
# imported: measured +224 MB of private commit per process on an 8-thread
# machine (253 MB vs 29.5 MB), for a library this project uses only for
# `frombuffer`/`flatnonzero`/`searchsorted` -- never for BLAS. Setting these
# before the import is the whole fix; `setdefault` leaves an operator's
# deliberate choice alone. Without it the loader would "save" 43 s of scanning
# and pay 224 MB per worker for the privilege, which is not a trade this
# project makes.
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')

try:                                   # optional, like iced-x86 / capstone
    import numpy as _np
    HAVE_NUMPY = True
except Exception:                      # pragma: no cover - exercised by --no-numpy
    _np = None
    HAVE_NUMPY = False


def enabled():
    """True when the vectorised path may run (module flag, live-checked)."""
    return HAVE_NUMPY and _np is not None


def disable():
    """Force the pure-Python path (used by the equivalence check and tests)."""
    global HAVE_NUMPY
    HAVE_NUMPY = False


def qword_view_of(binary, va, count):
    """`binary.qword_view(...)`, or None when the object has no such method.

    Not every object that plays a Binary implements the vectorised accessors:
    the loader tests drive the scans with a hand-built `SimpleNamespace`. None
    there means "use the pure-Python loop", which is exactly the fallback the
    contract already requires.
    """
    fn = getattr(binary, 'qword_view', None)
    return fn(va, count) if fn is not None else None


def u32_array(data, offset, count):
    """`count` little-endian u32 values as a `FrozenArray`, or None.

    `struct.unpack_from('<%dI')` into a list boxes every value; the vtable is
    3.26 M slots, so that was both 4.5 s and 100+ MB. The frozen array is 4
    bytes per slot and is what the loader keeps anyway; it is immutable by
    construction, which is what lets the entry-recovery arena share it instead
    of copying 13 MB per attempt (`dec/entrycapture.py`).
    """
    if not enabled() or count <= 0:
        return None
    try:
        view = _np.frombuffer(data, dtype='<u4', count=count, offset=offset)
    except (ValueError, TypeError):
        return None
    return frozen_array('I', view)


def byte_view_of(binary, va, count):
    """`binary.byte_view(...)`, or None (see `qword_view_of`)."""
    fn = getattr(binary, 'byte_view', None)
    return fn(va, count) if fn is not None else None


def pdata_ranges(data, offset, count, image_base):
    """`.pdata` unwind records as (starts, ends), sorted by start.

    Returns uint64 arrays over the valid records (`s_rva != 0 and e_rva >
    s_rva`, in the order the loader's loop accepted them), or None when numpy
    is unavailable. 2.8 M records on limbus: a list of tuples is 67 MB of
    containers for 45 MB of data, and building it needs a 235 MB transient of
    unpacked ints.
    """
    if not enabled() or count <= 0:
        return None
    dtype = _np.dtype([('s', '<u4'), ('e', '<u4'), ('u', '<u2'), ('pad', '<u2')])
    try:
        rec = _np.frombuffer(data, dtype=dtype, count=count, offset=offset)
    except (ValueError, TypeError):
        return None
    starts = rec['s']
    ends = rec['e']
    keep = (starts != 0) & (ends > starts)
    starts = starts[keep].astype(_np.uint64) + _np.uint64(image_base)
    ends = ends[keep].astype(_np.uint64) + _np.uint64(image_base)
    order = _np.argsort(starts, kind='stable')
    return starts[order], ends[order]


def byte_view(data, offset, count):
    """Zero-copy uint8 view, or None. Works on bytes and on an mmap."""
    if not enabled() or count <= 0:
        return None
    try:
        return _np.frombuffer(data, dtype=_np.uint8, count=count, offset=offset)
    except (ValueError, TypeError, BufferError):
        return None


def qword_view(data, offset, count):
    """Zero-copy uint64 view (little-endian), or None."""
    if not enabled() or count <= 0:
        return None
    try:
        return _np.frombuffer(data, dtype='<u8', count=count, offset=offset)
    except (ValueError, TypeError):
        return None


CHUNK = 1 << 23          # 8 M elements per pass; keeps temporaries ~8-40 MB


def _chunked(fn, size, overlap=0):
    """Run `fn(start, count)` over `size` elements in CHUNK windows.

    The whole point is peak memory: a 100 MB code section compared against a
    byte pattern allocates one bool per element per operand, so a single-pass
    version retains ~300 MB of temporaries (measured: private commit rose
    863 -> 1100 MB while the loop got faster). Windows returns those pages to
    the OS lazily, so the peak becomes the process's floor.
    """
    out = []
    offset = 0
    while offset < size:
        count = min(CHUNK, size - offset)
        take = min(size - offset, count + overlap)
        idx = fn(offset, take, count)
        if idx is not None and len(idx):
            out.append(idx + offset)
        offset += count
    if not out:
        return _np.empty(0, dtype='<i8')
    return out[0] if len(out) == 1 else _np.concatenate(out)


def indices_of_byte(buf, value):
    """Ascending positions where `buf[i] == value` (uint8 view)."""
    if buf is None:
        return None
    return _np.flatnonzero(buf == value)


def indices_where_value_in(view, wanted):
    """Ascending indices `j` with `view[j]` in `wanted` (an iterable of ints).

    Sorted-array + searchsorted, not `np.isin`: the wanted set is small
    (thousands of VAs) and the view is tens of millions of qwords.
    """
    if view is None:
        return None
    if not isinstance(wanted, _np.ndarray):
        wanted = _np.fromiter(dict.fromkeys(wanted), dtype='<u8', count=-1)
    if wanted.size == 0:
        return _np.empty(0, dtype='<i8')
    wanted = _np.unique(wanted)

    def one(start, take, count):
        part = view[start:start + count]
        pos = _np.searchsorted(wanted, part)
        _np.clip(pos, 0, wanted.size - 1, out=pos)
        return _np.flatnonzero(wanted[pos] == part)

    return _chunked(one, view.size)


def indices_of_qword_pair(view, first, second, gap=1):
    """Ascending `j` where `view[j] == first` and `view[j + gap] == second`."""
    if view is None:
        return None
    if view.size <= gap:
        return _np.empty(0, dtype='<i8')

    def one(start, take, count):
        part = view[start:start + take]
        n = min(count, part.size - gap)
        if n <= 0:
            return None
        mask = part[:n] == first
        mask &= part[gap:gap + n] == second
        return _np.flatnonzero(mask)

    return _chunked(one, view.size, overlap=gap)


def rel32_at(buf, positions, first=1):
    """Signed 32-bit little-endian values starting at `positions + first`.

    `first` is 1 for an opcode-driven position (`call rel32`: the four
    displacement bytes start right after the 0xE8). Getting this off by one
    reads the opcode as the low byte, which produced plausible-looking
    garbage targets instead of failing loudly -- the loader equivalence check
    caught it, which is why that check exists.
    """
    if buf is None or positions is None or not len(positions):
        return None
    p = positions.astype(_np.int64) + int(first)
    lo = buf[p].astype(_np.int64)
    for k in (1, 2, 3):
        lo |= buf[p + k].astype(_np.int64) << (8 * k)
    sign = _np.int64(1) << _np.int64(31)
    return _np.where(lo >= sign, lo - (_np.int64(1) << _np.int64(32)), lo)


def call_targets(buf, base, delta, chunk=CHUNK):
    """Absolute targets of `call rel32` at every 0xE8 position in `buf`.

    `delta` is the offset from the opcode to the end of the instruction (5).
    Returns (positions, targets) with the same shape, restricted to positions
    that have all four displacement bytes inside the buffer.
    """
    if buf is None:
        return None, None

    def one(start, take, count):
        part = buf[start:start + take]
        hits = _np.flatnonzero(part[:count] == 0xE8)
        return hits[hits + 4 < part.size]

    hits = _chunked(one, buf.size)
    if hits.size == 0:
        return hits, _np.empty(0, dtype='<i8')
    out = _np.empty(hits.size, dtype='<i8')
    for start in range(0, hits.size, chunk):
        part = hits[start:start + chunk]
        rel = rel32_at(buf, part)
        out[start:start + chunk] = part + int(delta) + rel
    return hits, base + out


def pattern_positions(buf, pattern):
    """Ascending positions of a 1-4 byte literal pattern in a uint8 view."""
    if buf is None or not pattern:
        return None
    pat = bytes(pattern)
    last = len(pat) - 1

    def one(start, take, count):
        part = buf[start:start + take]
        n = min(count, part.size - last)
        if n <= 0:
            return None
        mask = part[:n] == pat[0]
        for k in range(1, len(pat)):
            mask &= part[k:k + n] == pat[k]
        return _np.flatnonzero(mask)

    return _chunked(one, buf.size, overlap=last)
