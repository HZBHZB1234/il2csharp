"""Read a large input file zero-copy, or read it normally when it is small.

`Metadata` and `load_binary` both started with `open(path, 'rb').read()`, which
copies the whole input into the Python heap: 49 MB of metadata plus a 164 MB
GameAssembly.dll per process, ~156 MB of it resident (measured, tracemalloc
line 320 of binary.py) and re-copied by every `--workers` process.

A read-only `mmap` keeps the bytes out of the heap: `d[a:b]`, `len(d)`,
`d.find(bytes)`, `struct.unpack_from(d, off)` and `bytes(d[a:b])` all work on
the mapping, so no caller changes. Three properties matter and are deliberate:

  * **Threshold.** Tiny inputs -- every test fixture -- keep the plain `read()`
    path. That is not just an optimisation: on Windows a mapped file cannot be
    deleted or renamed while the mapping lives, and a `tmp_path` fixture that
    gets mapped would then fail at teardown. Real inputs are never deleted
    during a build.
  * **Read-only.** `ACCESS_READ` makes it impossible for a bug to write through
    the mapping into the user's game files.
  * **No fd leak.** The `mmap` keeps the file handle it was created from, so
    the fd is closed immediately; the mapping stays valid on its own.

`MB` is the mapping floor. It is a judgement call, not a measurement: at 16 MB
a mapping saves at least 16 MB of heap and the map/unmap syscalls are lost in
the noise of parsing 51 k type rows.
"""
import mmap
import os
import weakref

MAP_THRESHOLD = 16 * 1024 * 1024

# Every mapping this module hands out, so `is_read_only` can answer from the
# object's provenance instead of guessing: `mmap` exposes no `access`
# attribute, and a caller could in principle have opened its own writable
# mapping of the same file.
_MAPPED = weakref.WeakSet()


def read_input(path):
    """The file's bytes, mapped when large, read when small."""
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    if size < MAP_THRESHOLD:
        with open(path, 'rb') as fh:
            return fh.read()
    return map_readonly(path)


def map_readonly(path):
    """Map the whole file read-only, registering it for `is_read_only`."""
    fh = open(path, 'rb')
    try:
        data = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        _MAPPED.add(data)
        return data
    finally:
        fh.close()


def is_read_only(data):
    """Is this immutable byte backing, i.e. `bytes` or a read-only mapping?

    Several proofs cache an image snapshot and compare identity later
    (`lifter/entryorigin.py`, `lifter/unwindproof.py`,
    `dec/entrycapture.py`'s name table): a `bytearray` -- or a mapping someone
    opened writable -- could be rewritten in place and leave that proof stale,
    so those sites reject it. Mapping through `read_input` is `ACCESS_READ`,
    which is exactly as immutable as a bytes object, so it must pass; treating
    the type name instead silently switched those proofs off for every real
    input above `MAP_THRESHOLD` (found by the 1,203-method parity check: mi
    115514 lost its entry-int32 capture).
    """
    ty = type(data)
    return ty is bytes or (ty is mmap.mmap and data in _MAPPED)
