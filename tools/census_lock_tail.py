"""R9: tracked census of every `_HighLevelMixin._lock_tail_dead` decision branch,
plus a runtime-only A/B arm in which the D3b (no-surviving-mention) branch admits
instead of declining. Nothing on disk is edited except this tool's own file.

WHY THIS POPULATION IS COMPLETE
-------------------------------
`_lock_tail_dead` has exactly one caller: `_lock_try_fold` (highlevel.py:858),
which is reached only from `_lock_try_once` (highlevel.py:1002) -> `_lock_try_pass`
(1058) -> `_lock_sugar` (1076) -> `lift_method`. `_lock_try_once` refuses a region
unless its try body holds EXACTLY ONE line matching `_LOCK_ENTER_RX`, i.e. the
lifted text `System.Threading.Monitor.Enter(<expr>, ref <flag>);` (highlevel.py:
219-221, 948-951). That line is emitted for a native direct call/jmp whose target
resolves to a MethodDef of `System.Threading.Monitor.Enter`. Therefore every body
where the rule can possibly fire is a *caller of Monitor.Enter*, and the census
enumerates all of them from the BINARY (not from lifted text): it collects every
address whose `il.addr_candidates` contains a Monitor.Enter MethodDef, then scans
each addressed method's own native extent (`il.function_extent` + `il.bin.read`)
for `E8/E9 rel32` call/jmp to one of those addresses. It additionally tests the
8-byte little-endian pointer form for the same addresses (covers indirect call
through a literal pointer); in both shipped fixtures that adds zero methods. The
enumeration is a SUPERSET of the bodies that render an Enter line, so no body the
rule could decide is omitted. Methods without an address cannot contain the call.

BRANCH LABELS (one decision record per call of `_lock_tail_dead`)
----------------------------------------------------------------
D1  `_lock_pure_stmt` is None or the statement does not declare its token.
D2  the token is mentioned above the try or inside the protected body.
D3a the first surviving mention in the kept text is not a declaration.
D3b NO surviving mention at all -- the inner `for ... else` (=846-847 baseline).
OK  every tail statement passed, so the clause tail is admitted (fold may fire).

Instrumentation is by source rewrite of the original function (inspect.getsource
+ textwrap.dedent + four asserted-unique literal replacements), recompiled with
the module globals plus a `_record` sink, and installed with setattr on the mixin.
The A/B arm differs in exactly ONE hunk: the D3b `return False` becomes `pass`.
`il2cpp/dec/highlevel.py` is never written and its line numbers stay put.

Usage
-----
    PYTHONHASHSEED=0 python tools/census_lock_tail.py \
        --out $TEMP/r9_census_a.json
    PYTHONHASHSEED=0 python tools/census_lock_tail.py \
        --out $TEMP/r9_census_b.json

The JSON report has no timing fields, so two fixed-seed runs are byte-comparable.
Scratch JSON belongs in %TEMP%; no fixture output tree is read or written.
"""
import argparse
import collections
import hashlib
import inspect
import json
import os
import re
import struct
import sys
import tempfile
import textwrap
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, 'tools'))

from corpus_common import load                    # noqa: E402
from fixtures import resolve                      # noqa: E402
import il2cpp.dec.highlevel as HL                 # noqa: E402
from il2cpp import Decompiler, Lifter             # noqa: E402

FIXTURES = ('unitask', 'survivors-roguelike-kit')
BRANCHES = ('D1', 'D2', 'D3a', 'D3b', 'OK')
_RECORDS = []


def _record(label, tok=None, stmt=None):
    _RECORDS.append((label, tok, stmt))


# ---------------------------------------------------------------- instrumentation
# The four replacement sites are asserted unique, so a source drift fails loudly
# instead of silently producing a wrong census.
_D1_OLD = """        if t is None or not self._lock_declares(s, t):
            return False
"""
_D1_NEW = """        if t is None or not self._lock_declares(s, t):
            _record('D1', t, s)
            return False
"""
_D2_OLD = """        if any(rx.search(x) for x in above) \\
                or any(rx.search(x) for x in body):
            return False
"""
_D2_NEW = """        if any(rx.search(x) for x in above) \\
                or any(rx.search(x) for x in body):
            _record('D2', t, s)
            return False
"""
_D3A_OLD = """            if not self._lock_declares(x, t):
                return False            # a read/write before the redecl
"""
_D3A_NEW = """            if not self._lock_declares(x, t):
                _record('D3a', t, s)
                return False            # a read/write before the redecl
"""
_TAIL_OLD = """            break
        else:
            return False
    return True
"""
_TAIL_BASE = """            break
        else:
            _record('D3b', t, s)
            return False
    _record('OK')
    return True
"""
_TAIL_AB = """            break
        else:
            _record('D3b', t, s)
            pass  # R9 A/B: the no-surviving-mention arm admits
    _record('OK')
    return True
"""


def build_variants():
    """Return (base_fn, ab_fn, original_src, instrumented_src_hashes)."""
    original_fn = HL._HighLevelMixin._lock_tail_dead
    src = textwrap.dedent(inspect.getsource(original_fn))
    out = {}
    hashes = {}
    for mode, tail in (('base', _TAIL_BASE), ('ab', _TAIL_AB)):
        cur = src
        for old, new in ((_D1_OLD, _D1_NEW), (_D2_OLD, _D2_NEW),
                         (_D3A_OLD, _D3A_NEW), (_TAIL_OLD, tail)):
            n = cur.count(old)
            if n != 1:
                raise SystemExit('instrumentation drift: %r found %d times '
                                 '(expected 1) in mode %s' %
                                 (old[:48], n, mode))
            cur = cur.replace(old, new)
        ns = dict(original_fn.__globals__)
        ns['_record'] = _record
        exec(compile(cur, '<census:%s>' % mode, 'exec'), ns)
        out[mode] = ns['_lock_tail_dead']
        hashes[mode] = hashlib.sha256(cur.encode('utf-8')).hexdigest()
    return original_fn, out, src, hashes


# ---------------------------------------------------------------- population
def enter_callers(il):
    """(sorted mi list, target-address list, scan-error count)."""
    enter_idx = {m.index for m in il.meta.methods
                 if m.name == 'Enter'
                 and il.meta.typedefs[m.declaring].name == 'Monitor'}
    if not enter_idx:
        raise SystemExit('no System.Threading.Monitor.Enter MethodDef found')
    targets = {a for a, cands in il.addr_candidates.items()
               if any(c == ('method', i) for c in cands for i in enter_idx)}
    targets |= {m.addr for m in il.meta.methods
                if m.index in enter_idx and m.addr}
    target_set = set(targets)
    ptrs = [struct.pack('<Q', a) for a in sorted(targets)]
    found, errs = set(), 0
    for mi, m in enumerate(il.meta.methods):
        if not m.addr:
            continue
        try:
            start, end = il.function_extent(m.addr)
        except Exception:
            errs += 1
            continue
        if end <= start or end - start > 500000:
            continue
        try:
            data = il.bin.read(start, end - start)
        except Exception:
            errs += 1
            continue
        hit = False
        for i in range(len(data) - 5):
            if data[i] in (0xE8, 0xE9):             # call rel32 / jmp rel32
                rel = struct.unpack_from('<i', data, i + 1)[0]
                if start + i + 5 + rel in target_set:
                    hit = True
                    break
        if not hit and any(p in data for p in ptrs):
            hit = True
        if hit:
            found.add(mi)
    return sorted(found), sorted(targets), errs


# ---------------------------------------------------------------- arms
def run_arm(il, mis, fn):
    """Install `fn`, lift every mi, return (texts, crashes, decisions, folds)."""
    HL._HighLevelMixin._lock_tail_dead = fn
    dec = Decompiler(Lifter(il))                   # fresh state for each arm
    texts, crashes, decisions = {}, {}, []
    for mi in mis:
        m = il.meta.methods[mi]
        td = il.meta.typedefs[m.declaring]
        before = len(_RECORDS)
        try:
            lines = dec.lift_method(m, td)
            texts[mi] = '\n'.join(lines)
        except Exception as ex:                    # noqa: BLE001 - census counts it
            crashes[mi] = '%s: %s' % (type(ex).__name__, str(ex)[:160])
        decisions.append((mi, _RECORDS[before:]))
    folds = {mi for mi, txt in texts.items()
             if any(s.strip().startswith('lock (') for s in txt.splitlines())}
    return texts, crashes, decisions, folds


def owner_name(il, mi):
    m = il.meta.methods[mi]
    td = il.meta.typedefs[m.declaring]
    return '%s.%s' % (td.name, m.name)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--fixtures', nargs='*', default=list(FIXTURES))
    ap.add_argument('--out', default=os.path.join(tempfile.gettempdir(),
                                                  'r9_lock_tail_census.json'))
    ap.add_argument('--limit', type=int, default=0,
                    help='lift at most N candidates per fixture (smoke only)')
    ap.add_argument('--no-ab', action='store_true',
                    help='census only; skip the patched arm')
    args = ap.parse_args(argv)

    original_fn, variants, src, src_hashes = build_variants()
    highlevel_sha = hashlib.sha256(
        open(os.path.join(REPO, 'il2cpp', 'dec', 'highlevel.py'), 'rb').read()
    ).hexdigest()
    call_rx = re.compile(r'\w\s*\(')
    report = {'source': {'highlevel.py.sha256': highlevel_sha,
                         'instrumented.sha256': src_hashes,
                         'original_def_line':
                             original_fn.__code__.co_firstlineno},
              'fixtures': {}}

    try:
        for fid in args.fixtures:
            t0 = time.time()
            fx = resolve(fid)
            il = load(REPO, str(fx.metadata), str(fx.binary))
            mis, targets, scan_errs = enter_callers(il)
            if args.limit:
                mis = mis[:args.limit]
            t1 = time.time()

            base_texts, base_crash, base_dec, base_folds = run_arm(
                il, mis, variants['base'])
            counts = collections.Counter()
            d3b_detail = []
            for mi, recs in base_dec:
                for label, tok, stmt in recs:
                    counts[label] += 1
                    if label == 'D3b':
                        d3b_detail.append({'mi': mi,
                                           'owner.name': owner_name(il, mi),
                                           'token': tok,
                                           'statement': stmt})

            entry = {
                'population': {
                    'methods_total': len(il.meta.methods),
                    'methods_with_addr': sum(1 for m in il.meta.methods
                                             if m.addr),
                    'enter_candidate_methods': len(mis),
                    'enter_target_vas': [hex(a) for a in targets],
                    'scan_errors': scan_errs,
                    'rationale': ('all callers of Monitor.Enter by direct '
                                  'call/jmp (or literal pointer) from the '
                                  'binary; only such bodies can render the '
                                  'Enter line `_lock_try_once` requires'),
                },
                'census': {'total': sum(counts[b] for b in BRANCHES),
                           **{b: counts[b] for b in BRANCHES}},
                'd3b_candidates': d3b_detail,
                'census_crashes': len(base_crash),
            }

            if not args.no_ab:
                ab_texts, ab_crash, ab_dec, ab_folds = run_arm(
                    il, mis, variants['ab'])
                common = sorted(set(base_texts) & set(ab_texts))
                changed = [mi for mi in common
                           if base_texts[mi] != ab_texts[mi]]
                gained = sorted(ab_folds - base_folds)
                lost = sorted(base_folds - ab_folds)
                gained_detail = []
                for mi in gained:
                    locks = [s.strip() for s in ab_texts[mi].splitlines()
                             if s.strip().startswith('lock (')]
                    gained_detail.append({
                        'mi': mi, 'owner.name': owner_name(il, mi),
                        'lock_lines': locks,
                        'call_shaped_lock': any(call_rx.search(k) for k in locks),
                    })
                entry['ab'] = {
                    'folds_before': len(base_folds),
                    'folds_after': len(ab_folds),
                    'changed_bodies': len(changed),
                    'changed_mis': changed,
                    'gained': len(gained),
                    'gained_detail': gained_detail,
                    'lost': len(lost),
                    'lost_mis': lost,
                    'crashes_base': len(base_crash),
                    'crashes_ab': len(ab_crash),
                    'crash_detail': {str(k): v for k, v in
                                     sorted({**base_crash, **ab_crash}.items())},
                }
            report['fixtures'][fid] = entry
            sys.stderr.write('%s: load+enum %.1fs, arms %.1fs, census=%s\n' %
                             (fid, t1 - t0, time.time() - t1,
                              dict(entry['census'])))
            sys.stderr.flush()
            del il
    finally:
        HL._HighLevelMixin._lock_tail_dead = original_fn

    with open(args.out, 'w', encoding='utf-8') as fh:
        json.dump(report, fh, indent=2, sort_keys=True, ensure_ascii=False)
        fh.write('\n')
    print('wrote %s' % args.out)
    for fid, e in report['fixtures'].items():
        print('%s census total=%s %s' % (fid, e['census']['total'],
              {b: e['census'][b] for b in BRANCHES}))
        if 'ab' in e:
            a = e['ab']
            print('%s A/B folds %d->%d changed=%d gained=%d lost=%d '
                  'crash(base/ab)=%d/%d' %
                  (fid, a['folds_before'], a['folds_after'],
                   a['changed_bodies'], a['gained'], a['lost'],
                   a['crashes_base'], a['crashes_ab']))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
