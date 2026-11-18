#!/usr/bin/env python3
"""Per-phase baseline of the runtime load: time, RSS, Python heap, object census.

Every number this prints is measured, never estimated. It exists because the
build's cost is two different bills -- a per-process load and a per-body lift --
and they need separate evidence (see docs/plans/2026-11-16-pyo3-rust-feasibility.md).

Usage:
    python tools/perf/load_profile.py [--fixture limbus]
    python tools/perf/load_profile.py --tracing --json out/_perf/load.json

`--tracing` enables tracemalloc, which slows allocation-heavy code 2-3x, so the
timings from a tracing run are NOT the timings to quote: use it only for the
heap attribution.
"""
import argparse
import gc
import os
import sys
import time
import tracemalloc

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

from il2cpp.binary import ELF, load_binary            # noqa: E402
from il2cpp.metadata import Metadata                  # noqa: E402
from il2cpp.runtime.core import Il2Cpp                # noqa: E402


def rss_mb():
    """`(working_set_mb, private_mb)`; either may be None.

    Both, because a mapped input counts in the working set of every process
    that maps it while the physical pages are shared: the honest question for
    a `--workers` build is what each process *privately* owns. Private is
    read from the same dependency-free probe the CLI telemetry uses.
    """
    ws = None
    try:
        import psutil
        ws = round(psutil.Process().memory_info().rss / 2 ** 20, 1)
    except Exception:
        try:
            with open('/proc/self/statm') as fh:
                ws = round(int(fh.read().split()[1]) * os.sysconf('SC_PAGE_SIZE') / 2 ** 20, 1)
        except Exception:
            ws = None
    try:
        from il2cpp.cli import _proc_mem
        private = _proc_mem().get('private_mb')
    except Exception:
        private = None
    return ws, private


class Marks:
    def __init__(self):
        self.rows = []
        self.t0 = None

    def start(self):
        self.t0 = time.perf_counter()

    def mark(self, label):
        gc.collect()
        sec = time.perf_counter() - self.t0
        self.t0 = time.perf_counter()
        cur = tracemalloc.get_traced_memory()[0] if tracemalloc.is_tracing() else None
        ws, private = rss_mb()
        row = {'phase': label, 'sec': round(sec, 2), 'ws_mb': ws,
               'private_mb': private,
               'py_heap_mb': round(cur / 2 ** 20, 1) if cur else None}
        self.rows.append(row)
        print('%-34s %7.2fs  ws=%8s  private=%8s  pyheap=%s' % (
            label, row['sec'],
            row['ws_mb'] if row['ws_mb'] is not None else '?',
            row['private_mb'] if row['private_mb'] is not None else '?',
            ('%6.1fMB' % row['py_heap_mb']) if row['py_heap_mb'] else '  n/a'),
            flush=True)
        return row


def census():
    gc.collect()
    counts = {}
    for obj in gc.get_objects():
        name = type(obj).__name__
        counts[name] = counts.get(name, 0) + 1
    interesting = ('MethodDef', 'TypeDef', 'FieldDef', 'ParamDef', 'ImageDef',
                   'dict', 'tuple', 'list', 'str', 'int', 'set')
    return {'total_objects': sum(counts.values()),
            'top': sorted(counts.items(), key=lambda kv: -kv[1])[:20],
            'by_type': {k: counts[k] for k in interesting if k in counts}}


def state_digest(meta, il):
    """One hash over the entire resolved loader state.

    This is the equivalence proof for `--no-numpy` (and for any future change
    to the loader scans): the same binary must resolve to the same addresses,
    the same module table, the same function bounds, the same icall/pinvoke
    cell maps, and the same per-method address map. A digest that only sampled
    would hide exactly the kind of silent misread the loader can produce.
    """
    import hashlib
    h = hashlib.sha256()

    def add(value):
        h.update(repr(value).encode('utf-8', 'replace'))
        h.update(b'\x1f')

    for name in ('code_reg_va', 'meta_reg_va', 'meta_reg_anchor',
                 'code_gen_modules_field', 'unresolved_static_call_ptrs',
                 'unresolved_instance_call_ptrs', 'unresolved_virtual_call_count',
                 'unresolved_virtual_call_ptrs', 'invoker_pointers_count',
                 'invoker_pointers', 'generic_adjustor_thunks',
                 'generic_method_pointers_count', 'generic_method_pointers',
                 'reverse_p_invoke_count', 'reverse_p_invoke_wrappers',
                 'rt_icall_resolve', 'rt_pinvoke_resolve',
                 'generic_classes_count', 'generic_insts_count',
                 'generic_method_table_count', 'types_count',
                 'method_specs_count', 'field_offsets_count', 'type_sizes_count'):
        add((name, getattr(il, name, None)))
    add(sorted(getattr(il, 'modules', {}) or {}))
    for name, value in sorted((getattr(il, 'modules', {}) or {}).items()):
        add((name, getattr(value, '__dict__', repr(value))))
    add(('func_ranges_len', len(getattr(il, 'func_ranges', ()) or ())))
    for lo, hi in (getattr(il, 'func_ranges', ()) or ()):
        h.update(b'%d,%d;' % (lo, hi))
    for name in ('bss_usage_map', 'icall_cells', 'pinvoke_map', 'pinvoke_cells',
                 'pinvoke_stubs'):
        table = getattr(il, name, None)
        if not isinstance(table, dict):
            add((name, table))
            continue
        add((name, len(table)))
        for key in sorted(table, key=repr):
            add((key, table[key]))
    add(('types_len', len(getattr(il, 'types', ()) or ())))
    for entry in (getattr(il, 'types', ()) or ()):
        h.update(repr(entry).encode('utf-8', 'replace'))
        h.update(b';')
    for name in ('method_specs', 'field_offsets', 'type_sizes', 'type_ptrs',
                 'generic_classes', 'generic_insts', 'generic_method_table'):
        table = getattr(il, name, None)
        try:
            size = len(table) if table is not None else None
        except TypeError:                 # a bare pointer/count, not a table
            add((name, repr(table)))
            continue
        add((name, size))
        if table:
            for entry in table:
                h.update(repr(entry).encode('utf-8', 'replace'))
                h.update(b';')
    for m in meta.methods:
        h.update(b'%d,%d,%d;' % (m.index, m.addr, m.image))
    add(('typedefs', len(meta.typedefs), len(meta.fields), len(meta.params)))
    return h.hexdigest()


def main(argv):
    ap = argparse.ArgumentParser(prog='load_profile')
    ap.add_argument('--fixture', default=None, help='fixture id from fixtures/registry.json')
    ap.add_argument('--metadata', default=None)
    ap.add_argument('--binary', default=None)
    ap.add_argument('--json', default=None, help='write the full report here')
    ap.add_argument('--profile', type=int, default=0,
                    help='cProfile the load and print the top N by tottime')
    ap.add_argument('--tracing', action='store_true',
                    help='enable tracemalloc attribution (slows allocs 2-3x)')
    ap.add_argument('--no-mmap', action='store_true',
                    help='read the inputs instead of mapping them (A/B for the mmap change)')
    ap.add_argument('--no-numpy', action='store_true',
                    help='force the pure-Python loader scans (equivalence check, see state digest)')
    args = ap.parse_args(argv[1:])

    if args.no_mmap:
        import il2cpp.mmapfile as _mmapfile
        _mmapfile.MAP_THRESHOLD = 1 << 62
        print('mmap disabled: inputs are copied into the heap')
    if args.no_numpy:
        import il2cpp.native_scan as _native_scan
        _native_scan.disable()
        print('vectorised scans disabled: pure-Python loader path')

    gmd, bp = args.metadata, args.binary
    fixture = args.fixture
    if gmd is None or bp is None:
        import fixtures
        fx = fixtures.resolve(fixture)
        fixture = fixture or fx.id
        gmd, bp = str(fx.metadata), str(fx.binary)
    print('fixture %s | metadata %.1f MB | binary %.1f MB'
          % (fixture, os.path.getsize(gmd) / 2 ** 20, os.path.getsize(bp) / 2 ** 20))

    if args.tracing:
        tracemalloc.start(25)
    if args.profile:
        import cProfile
        import pstats
        prof = cProfile.Profile()
        prof.enable()
    else:
        prof = None
    marks, report = Marks(), {}
    marks.start()

    meta = Metadata(gmd)
    marks.mark('Metadata()')
    report['census_after_metadata'] = census()

    bin_ = load_binary(bp)
    marks.mark('load_binary()')
    if bin_ is None:
        print('error: unsupported binary format')
        return 1

    il = Il2Cpp(meta, bin_)
    marks.mark('Il2Cpp() ctor')
    il.assign_images()
    marks.mark('assign_images()')
    try:
        il.find_registrations()
    except RuntimeError:
        if not isinstance(bin_, ELF):
            raise
        il.find_registrations_android()
    marks.mark('find_registrations()')
    il.load_function_bounds()
    marks.mark('load_function_bounds()')
    il.resolve_method_addrs()
    marks.mark('resolve_method_addrs()')

    total = sum(r['sec'] for r in marks.rows)
    report['marks'] = marks.rows
    report['total_sec'] = round(total, 2)
    # the footprint is read BEFORE the census/digest below: both walk every
    # object and every table, so measuring after them would report their
    # temporaries as if they were the load's
    ws, private = rss_mb()
    report['total_ws_mb'] = ws
    report['total_private_mb'] = private
    print('TOTAL %.2fs  ws=%sMB  private=%sMB  live objects=%d'
          % (total, ws, private, len(gc.get_objects())), flush=True)

    report['census_after_load'] = census()
    report['state_digest'] = state_digest(meta, il)
    if prof is not None:
        prof.disable()
        import pstats
        import io as _io
        sio = _io.StringIO()
        stats = pstats.Stats(prof, stream=sio)
        stats.sort_stats('tottime').print_stats(args.profile)
        text = sio.getvalue()
        print('--- cProfile of the load (tottime) ---', flush=True)
        print(text[:10000], flush=True)
        report['cprofile'] = text[:20000]
    report['counts'] = {
        'methods': len(meta.methods), 'typedefs': len(meta.typedefs),
        'images': len(meta.images), 'fields': len(meta.fields),
        'params': len(meta.params), 'string_literals': len(meta.string_literals),
        'methods_with_addr': sum(1 for m in meta.methods if m.addr),
    }
    m0, td0 = meta.methods[0], meta.typedefs[0]
    report['row_sample'] = {
        'method_instance_bytes': sys.getsizeof(m0),
        'method_has_dict': hasattr(m0, '__dict__'),
        'method_dict_bytes': sys.getsizeof(m0.__dict__) if hasattr(m0, '__dict__') else None,
        'method_dict_keys': len(m0.__dict__) if hasattr(m0, '__dict__') else None,
        'typedef_instance_bytes': sys.getsizeof(td0),
        'typedef_dict_bytes': sys.getsizeof(td0.__dict__) if hasattr(td0, '__dict__') else None,
        'typedef_dict_keys': len(td0.__dict__) if hasattr(td0, '__dict__') else None,
    }
    if tracemalloc.is_tracing():
        report['tracemalloc_top'] = [
            {'file': str(s.traceback[0].filename).replace(ROOT, '').replace('\\', '/'),
             'line': s.traceback[0].lineno,
             'mb': round(s.size / 2 ** 20, 1)}
            for s in tracemalloc.take_snapshot().statistics('lineno')[:15]]

    total = sum(r['sec'] for r in marks.rows)
    report['marks'] = marks.rows
    report['total_sec'] = round(total, 2)
    print('TOTAL %.2fs  live objects=%d'
          % (total, report['census_after_load']['total_objects']))

    if args.json:
        import json
        parent = os.path.dirname(os.path.abspath(args.json))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(args.json, 'w', encoding='utf-8') as fh:
            json.dump(report, fh, indent=1)
        print('wrote', args.json)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
