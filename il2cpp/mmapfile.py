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

MAP_THRESHOLD = 16 * 1024 * 1024


def read_input(path):
    """The file's bytes, mapped when large, read when small."""
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    if size < MAP_THRESHOLD:
        with open(path, 'rb') as fh:
            return fh.read()
    fh = open(path, 'rb')
    try:
        return mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
    finally:
        fh.close()
