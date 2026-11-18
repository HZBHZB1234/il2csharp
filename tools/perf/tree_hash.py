#!/usr/bin/env python3
"""Per-file sha256 of a built tree, minus the files that differ by design.

The parallel-build contract ("only the schedule changes") and every P1/P2a/P3
change in docs/plans/2026-11-16-pyo3-rust-feasibility.md are proven the same
way: two trees, one hash map, zero differences. `MANIFEST.json` records the
flags (including `--workers`) and the elapsed time, so it is excluded by
default -- exactly like `tests/test_game_parallel_build.py` does.

Usage:
    python tools/perf/tree_hash.py out/_perf/base1 > out/_perf/base1.json
    python tools/perf/tree_hash.py A B          # compare two trees, exit 1 on diff
"""
import hashlib
import json
import os
import sys

SKIP = {'MANIFEST.json'}


def tree_hash(root):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            if name in SKIP:
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            h = hashlib.sha256()
            with open(path, 'rb') as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b''):
                    h.update(chunk)
            out[rel] = h.hexdigest()
    return out


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    if len(argv) == 2:
        json.dump(tree_hash(argv[1]), sys.stdout, indent=0, sort_keys=True)
        print()
        return 0
    a, b = tree_hash(argv[1]), tree_hash(argv[2])
    only_a = sorted(set(a) - set(b))
    only_b = sorted(set(b) - set(a))
    differ = sorted(k for k in set(a) & set(b) if a[k] != b[k])
    print('files: %d vs %d | only-left %d | only-right %d | differing %d'
          % (len(a), len(b), len(only_a), len(only_b), len(differ)))
    for label, items in (('only in left', only_a), ('only in right', only_b),
                         ('differs', differ)):
        for name in items[:20]:
            print('  %s: %s' % (label, name))
    if only_a or only_b or differ:
        print('TREES DIFFER')
        return 1
    print('TREES IDENTICAL')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
