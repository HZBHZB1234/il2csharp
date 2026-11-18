#!/usr/bin/env python3
"""Where one lift's milliseconds go: decode / symbolic / statement passes.

The point of this tool is the split, not a single number. A total of "250 ms per
method" cannot decide whether to port anything to a faster language; the split
can (`_decode` 0.3%, `_analyze` 15%, `_structure` 78% on limbus v39), and it is
what P3's pass order is chosen by.

Sampling is stratified by native extent by default, because the corpus is
dominated by small methods and a uniform mean would understate the tail that
sets the build's wall clock. `--mode uniform` gives the corpus-wide mean instead.

Usage:
    python tools/perf/lift_profile.py --fixture limbus --sample 400
    python tools/perf/lift_profile.py --sample 200 --profile 100 --json out/_perf/lift.json

The EH helper proof is reused from `.warm/<fixture>/eh-cache.json` when it is
present (35-48s otherwise); `--no-eh-cache` forces the fresh scan.
"""
import argparse
import cProfile
import io
import json
import os
import pstats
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
    """Inject the cached throw-helper proof when the daemon already proved it."""
    path = os.path.join(ROOT, '.warm', fixture or '', 'eh-cache.json')
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
        helpers = data.get('helpers') or {}
        lifter.eh_helper_set = {int(k, 0) if isinstance(k, str) else int(k): v
                                for k, v in helpers.items()}
        return len(lifter.eh_helper_set)
    except (OSError, ValueError, TypeError):
        return 0


class Timer:
    """Wall-clock attribution for the four top-level siblings of one lift."""

    NAMES = ('_decode', '_analyze', '_structure', '_final_text')

    def __init__(self, cls):
        self.cls, self.t, self.own = cls, {}, {}

    def __enter__(self):
        for name in self.NAMES:
            fn = getattr(self.cls, name)
            self.own[name] = name in self.cls.__dict__
            self._patch(name, fn)
        return self

    def _patch(self, name, fn):
        t = self.t

        def g(self, *a, **k):
            t0 = time.perf_counter()
            try:
                return fn(self, *a, **k)
            finally:
                t[name] = t.get(name, 0.0) + (time.perf_counter() - t0)
        g.__name__ = getattr(fn, '__name__', name)
        setattr(self.cls, name, g)

    def __exit__(self, *exc):
        for name in self.NAMES:
            patched = getattr(self.cls, name)
            if self.own.get(name):
                setattr(self.cls, name, patched.__closure__[0].cell_contents)
            else:
                delattr(self.cls, name)
        return False


def main(argv):
    ap = argparse.ArgumentParser(prog='lift_profile')
    ap.add_argument('--fixture', default=None)
    ap.add_argument('--metadata', default=None)
    ap.add_argument('--binary', default=None)
    ap.add_argument('--sample', type=int, default=400)
    ap.add_argument('--mode', choices=('extent', 'uniform'), default='extent')
    ap.add_argument('--profile', type=int, default=0,
                    help='cProfile this many methods of the sample (0 = off)')
    ap.add_argument('--no-eh-cache', action='store_true')
    ap.add_argument('--json', default=None)
    args = ap.parse_args(argv[1:])

    gmd, bp = args.metadata, args.binary
    fixture = args.fixture
    if gmd is None or bp is None:
        import fixtures
        fx = fixtures.resolve(fixture)
        fixture = fixture or fx.id
        gmd, bp = str(fx.metadata), str(fx.binary)

    t0 = time.perf_counter()
    meta, il = load_runtime(gmd, bp)
    load_sec = time.perf_counter() - t0
    lifter = Lifter(il)
    dec = Decompiler(lifter)
    injected = 0 if args.no_eh_cache else warm_eh(lifter, fixture)
    print('load %.1fs | eh cache %s | methods with code %d'
          % (load_sec, ('%d helpers' % injected) if injected else 'cold',
             sum(1 for m in meta.methods if m.addr)), flush=True)

    pool = [m for m in meta.methods if m.addr]
    extent = {}
    for m in pool:
        s, e = il.function_extent(m.addr)
        extent[m.index] = max(1, e - s)
    ordered = sorted(pool, key=lambda m: extent[m.index])
    sizes = [extent[m.index] for m in ordered]
    print('extent median=%d p90=%d max=%d total=%.1f MB'
          % (sizes[len(sizes) // 2], sizes[int(len(sizes) * 0.9)], sizes[-1],
             sum(sizes) / 2 ** 20), flush=True)

    report = {'load_sec': round(load_sec, 2), 'eh_injected': injected,
              'code_methods': len(pool), 'extent': {
                  'median': sizes[len(sizes) // 2], 'p90': sizes[int(len(sizes) * 0.9)],
                  'max': sizes[-1], 'total_bytes': sum(sizes)}}

    if args.mode == 'uniform':
        random.seed(7)
        sample = random.sample(pool, min(args.sample, len(pool)))
    else:
        step = max(1, len(pool) // max(1, args.sample))
        sample = ordered[::step]
    print('sample=%d (%s)' % (len(sample), args.mode), flush=True)

    # 1. raw throughput (no profiler)
    per = []
    t0 = time.perf_counter()
    with Timer(Decompiler) as timer:
        for m in sample:
            a = time.perf_counter()
            dec.lift_method(m, meta.typedefs[m.declaring])
            per.append((time.perf_counter() - a) * 1000.0)
    wall = time.perf_counter() - t0
    per.sort()
    print('lift wall=%.2fs  mean=%.2fms  median=%.2fms  p90=%.2fms  max=%.1fms'
          % (wall, wall * 1000 / len(sample), per[len(per) // 2],
             per[int(len(per) * 0.9)], per[-1]), flush=True)
    share = {k: round(v, 2) for k, v in timer.t.items()}
    for k in Timer.NAMES:
        if k in share:
            print('  %-12s %7.2fs  %5.1f%%' % (k, share[k], 100 * share[k] / wall),
                  flush=True)
    report['sample'] = len(sample)
    report['wall_sec'] = round(wall, 2)
    report['per_method_ms'] = {'mean': round(wall * 1000 / len(sample), 2),
                               'median': round(per[len(per) // 2], 2),
                               'p90': round(per[int(len(per) * 0.9)], 2),
                               'max': round(per[-1], 1)}
    report['phase_sec'] = share
    sample_extent = sum(extent[m.index] for m in sample)
    report['extrapolated_full_corpus_cpu_sec'] = round(
        wall * sum(sizes) / float(sample_extent), 1) if sample_extent else None

    # 2. optional profiler
    if args.profile:
        sub = sample[::max(1, len(sample) // args.profile)][:args.profile]
        pr = cProfile.Profile()
        pr.enable()
        for m in sub:
            dec.lift_method(m, meta.typedefs[m.declaring])
        pr.disable()
        sio = io.StringIO()
        stats = pstats.Stats(pr, stream=sio)
        stats.sort_stats('tottime').print_stats(40)
        text = sio.getvalue()
        print('--- cProfile %d methods (tottime) ---' % len(sub), flush=True)
        print(text[:12000], flush=True)
        report['cprofile'] = text[:20000]

    if args.json:
        parent = os.path.dirname(os.path.abspath(args.json))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(args.json, 'w', encoding='utf-8') as fh:
            json.dump(report, fh, indent=1)
        print('wrote', args.json)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
