"""Proof cache for `Decompiler._ensure_eh_helper_set`.

That pass scans every pad-bearing method in the binary to decide which native
addresses are the program's throw helpers (35-48 s on limbus v39), and a
`--workers N` build pays it once **per process**: four workers, four scans.
The proof does not depend on which method is being lifted, so it is computed
once -- in the parent -- and injected into every worker's `Lifter`.

Identity rules, and why they differ from the load cache P2a adds:

  * `metadata_sha256`, `binary_sha256` -- the evidence is about this binary.
  * `eh_scan_version` -- bump when the scanner's own logic changes in a way
    the source digest below would not catch (it always does; this is a belt).
  * `source_sha256` -- over every `il2cpp/**.py` plus the launcher. Unlike
    pointer resolution, this proof is a statement about *this code looking
    at this binary*: the scan runs real block detection and real
    `_eh_helper_ok` predicates, so a source edit may legitimately change the
    answer. Reusing it after one would publish a stale claim, which is the
    class of bug this repo refuses to ship.

The consequence is honest and worth stating: the cache helps repeated builds
of an unchanged source tree (gate re-runs, batch rebuilds), while the
*always-on* win is that N workers no longer run N scans.
"""
import hashlib
import json
import os

EH_SCAN_VERSION = 1
CACHE_NAME = 'eh-build.json'


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def source_sha256(root):
    """Digest of the decompiler source, or None when the tree is unavailable.

    Same shape as `tools/il2cs_warm.py`'s digest (every `.py` under `il2cpp/`
    plus the launcher), so a proof is keyed on "the code that proved it" in
    one place in the repo's vocabulary. The two caches live in different
    files on purpose -- see the module docstring.
    """
    h = hashlib.sha256()
    count = 0
    pkg = os.path.join(root, 'il2cpp')
    for dirpath, dirnames, filenames in os.walk(pkg):
        dirnames[:] = sorted(d for d in dirnames if d != '__pycache__')
        for name in sorted(filenames):
            if not name.endswith('.py'):
                continue
            path = os.path.join(dirpath, name)
            h.update(os.path.relpath(path, root).replace(os.sep, '/').encode())
            h.update(b'\0')
            with open(path, 'rb') as fh:
                h.update(hashlib.sha256(fh.read()).digest())
            count += 1
    launcher = os.path.join(root, 'il2csharp.py')
    if os.path.isfile(launcher):
        with open(launcher, 'rb') as fh:
            h.update(b'il2csharp.py\0')
            h.update(hashlib.sha256(fh.read()).digest())
        count += 1
    return h.hexdigest() if count else None


def identity(metadata_path, binary_path, root):
    ident = {
        'metadata_sha256': _sha256_file(metadata_path),
        'binary_sha256': _sha256_file(binary_path),
        'eh_scan_version': EH_SCAN_VERSION,
    }
    digest = source_sha256(root)
    if digest:
        ident['source_sha256'] = digest
    return ident


def cache_path(root):
    return os.path.join(root, '.warm', CACHE_NAME)


def load(path, ident):
    """The cached helper map, or None on any miss/mismatch/corruption."""
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get('helpers'), dict):
        return None
    for key, value in ident.items():
        if data.get(key) != value:
            return None
    out = {}
    for va, role in data['helpers'].items():
        try:
            out[int(va, 0) if isinstance(va, str) else int(va)] = role
        except (TypeError, ValueError):
            return None
    return out


def store(path, ident, helpers):
    """Write atomically; a cache failure must never fail a build."""
    payload = dict(ident)
    payload['helpers'] = {str(int(va)): role for va, role in helpers.items()}
    tmp = path + '.tmp%d' % os.getpid()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
