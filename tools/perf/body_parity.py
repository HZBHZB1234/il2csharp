#!/usr/bin/env python3
"""Per-body byte parity for a lifting change.

The repo's tree gates compare a *built tree*, which needs a multi-minute build
and 4 GB of workers. A pass or kernel migration needs the same proof on a
sample in seconds: lift N methods, hash each body, and compare two runs by
method id. `--baseline` writes/reads the hash file, so an A/B is

    python tools/perf/body_parity.py --sample 3000 --write base.json
    <change>
    python tools/perf/body_parity.py --sample 3000 --baseline base.json

Exit is 1 on any difference, and the first few differing methods are printed
with a line-level diff so the failure names itself instead of just counting.

Sampling defaults to stratified-by-extent because the corpus is dominated by
tiny methods: a uniform sample of 3000 barely touches the big bodies where a
text kernel's edge cases live (`--mode uniform` and `--mode all` are also
available; `all` is ~300 k methods and takes hours).
"""
import argparse
import difflib
import hashlib
import json
import os
import random
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

from il2cpp import Decompiler, Lifter                    # noqa: E402
from il2cpp.binary import ELF, load_binary               # noqa: E402
from il2cpp.metadata import Metadata                     # noqa: E402
from il2cpp.runtime.core import Il2Cpp                   # noqa: E402


def load_runtime(gmd, bp):
    meta = Metadata(gmd)
    bin_ = load_binary(bp)
    if bin_ is None:
        raise ValueError('unsupported binary format')
    il = Il2Cpp(meta, bin_)
    il.assign_images()
    try:
        il.find_registrations()
    except RuntimeError:
        if not isinstance(bin_, ELF):
            raise
        il.find_registrations_android()
    il.load_function_bounds()
    il.resolve_method_addrs()
    il._mod_ptr_cache.clear()
    return meta, il


def warm_eh(lifter, fixture):
    """Reuse the daemon's cached throw-helper proof when it is present."""
    for name in ('eh-cache.json', 'eh-build.json'):
        path = os.path.join(ROOT, '.warm', fixture or '', name)
        try:
            with open(path, encoding='utf-8') as fh:
                data = json.load(fh)
            helpers = data.get('helpers') or {}
            lifter.eh_helper_set = {int(k, 0) if isinstance(k, str) else int(k): v
                                    for k, v in helpers.items()}
            return len(lifter.eh_helper_set)
        except (OSError, ValueError, TypeError):
            continue
    return 0


def pick(meta, il, mode, count, seed=1234):
    pool = [m for m in meta.methods if m.addr]
    if mode == 'uniform':
        random.seed(seed)
        return random.sample(pool, min(count, len(pool)))
    if mode == 'all':
        return pool
    extent = {}
    for m in pool:
        s, e = il.function_extent(m.addr)
        extent[m.index] = max(1, e - s)
    ordered = sorted(pool, key=lambda m: extent[m.index])
    step = max(1, len(ordered) // max(1, count))
    return ordered[::step]


def bodies(meta, dec, sample):
    out = {}
    lines_seen = 0
    for m in sample:
        body = dec.lift_method(m, meta.typedefs[m.declaring])
        lines_seen += len(body)
        out[str(m.index)] = hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()
    return out, lines_seen


def lift_one(meta, dec, mi):
    m = meta.methods[mi]
    return dec.lift_method(m, meta.typedefs[m.declaring])


def main(argv):
    ap = argparse.ArgumentParser(prog='body_parity')
    ap.add_argument('--fixture', default='limbus')
    ap.add_argument('--metadata', default=None)
    ap.add_argument('--binary', default=None)
    ap.add_argument('--sample', type=int, default=2000)
    ap.add_argument('--mode', choices=('extent', 'uniform', 'all'), default='extent')
    ap.add_argument('--write', default=None, metavar='FILE',
                    help='write the hash map to FILE')
    ap.add_argument('--baseline', default=None, metavar='FILE',
                    help='compare against FILE (exit 1 on any difference)')
    ap.add_argument('--diff', type=int, default=3,
                    help='how many differing methods to print a line diff for')
    ap.add_argument('--store-text', action='store_true',
                    help='also store the body lines in --write (needed to print a diff)')
    ap.add_argument('--no-eh-cache', action='store_true')
    args = ap.parse_args(argv[1:])

    gmd, bp = args.metadata, args.binary
    if gmd is None or bp is None:
        import fixtures
        fx = fixtures.resolve(args.fixture)
        gmd, bp = str(fx.metadata), str(fx.binary)

    t0 = time.perf_counter()
    meta, il = load_runtime(gmd, bp)
    lifter = Lifter(il)
    dec = Decompiler(lifter)
    injected = 0 if args.no_eh_cache else warm_eh(lifter, args.fixture)
    sample = pick(meta, il, args.mode, args.sample)
    print('load %.1fs | eh %s | sample %d (%s) of %d code methods'
          % (time.perf_counter() - t0, ('%d helpers' % injected) if injected else 'cold',
             len(sample), args.mode, sum(1 for m in meta.methods if m.addr)), flush=True)

    t0 = time.perf_counter()
    table, lines = bodies(meta, dec, sample)
    wall = time.perf_counter() - t0
    print('lifted %d bodies (%d lines) in %.1fs (%.1f ms/method)'
          % (len(table), lines, wall, wall * 1000 / max(1, len(sample))), flush=True)

    payload = {'fixture': args.fixture, 'mode': args.mode, 'sample': len(sample),
               'bodies': table}
    if args.store_text:
        payload['text'] = {str(m.index): lift_one(meta, dec, m.index) for m in sample}
    if args.write:
        os.makedirs(os.path.dirname(os.path.abspath(args.write)) or '.', exist_ok=True)
        with open(args.write, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, sort_keys=True)
        print('wrote', args.write)

    if not args.baseline:
        return 0
    try:
        with open(args.baseline, encoding='utf-8') as fh:
            base = json.load(fh)
    except (OSError, ValueError) as ex:
        print('error: could not read baseline: %s' % ex)
        return 2
    old = base.get('bodies') or {}
    missing = sorted(set(old) - set(table), key=int)
    added = sorted(set(table) - set(old), key=int)
    changed = sorted((k for k in set(old) & set(table) if old[k] != table[k]), key=int)
    print('baseline %s (%d bodies) | missing %d | added %d | changed %d'
          % (args.baseline, len(old), len(missing), len(added), len(changed)))
    for label, items in (('missing', missing), ('added', added)):
        for key in items[:10]:
            print('  %s: mi %s' % (label, key))
    for key in changed[:args.diff]:
        mi = int(key)
        print('  --- mi %d differs ---' % mi)
        try:
            new_body = lift_one(meta, dec, mi)
        except Exception as ex:                      # pragma: no cover - diagnostics
            print('      (could not re-lift: %s)' % ex)
            continue
        old_body = base.get('text', {}).get(key)
        if old_body is None:
            print('      (baseline stored no text: only the hash is known)')
            continue
        for line in difflib.unified_diff(old_body, new_body, 'baseline', 'current',
                                         lineterm='', n=2):
            print('      ' + line)
    if missing or added or changed:
        print('BODIES DIFFER')
        return 1
    print('BODIES IDENTICAL')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
