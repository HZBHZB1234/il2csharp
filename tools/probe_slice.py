"""Bounded in-memory regression probe: lift a deterministic sample, diff vs a pin.

The full sweep (`tools/gate.py sweep`) lifts every method with native code —
299,371 on the live Limbus build, ~3 h single-process. That is the right
final gate and the wrong iteration gate. This tool lifts a *deterministic,
reproducible* slice and writes one hash per method, so a change can be
checked in a few minutes and the same slice re-checked later.

    # pin the current source
    python tools/probe_slice.py --fixture limbus-live --out pin.json
    # after a change, see exactly which methods moved
    python tools/probe_slice.py --fixture limbus-live --diff pin.json

The sample is the first N methods (by MethodDef index) that have native
code, capped per image so one huge image cannot starve the others. It is a
REGRESSION detector, not a correctness proof: a method outside the slice
can still be wrong. Use it to answer "did my change move anything I did
not intend", then run the real gate.

Exit status: 0 when nothing changed or only intended changes, 1 when the
diff is non-empty (so it can gate a commit), 2 on a lift crash (never
acceptable — crashes are 0 corpus-wide since batch 53).
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))


def _load(fixture):
    from corpus_common import load
    from fixtures import resolve
    fx = resolve(fixture)
    return load(str(ROOT), str(fx.metadata), str(fx.binary))


def sample(il, limit, per_image):
    """Deterministic MethodDef-index-ordered sample, capped per image."""
    from collections import Counter
    # TypeDef rows do not carry their image; build the index -> image map
    # from each image's own type range instead.
    td_image = {}
    for ii, img in enumerate(il.meta.images):
        for ti in range(img.type_start, min(img.type_start + img.type_count,
                                            len(il.meta.typedefs))):
            td_image[ti] = ii
    picked = []
    seen = Counter()
    for m in il.meta.methods:
        if not m.addr or m.index is None:
            continue
        img = td_image.get(m.declaring, -1)
        if per_image and seen[img] >= per_image:
            continue
        seen[img] += 1
        picked.append(m)
        if limit and len(picked) >= limit:
            break
    return picked


def run(il, methods, report):
    from il2cpp import Lifter, Decompiler
    dec = Decompiler(Lifter(il))
    out = {}
    crashes = []
    for m in methods:
        td = il.meta.typedefs[m.declaring]
        try:
            body = dec.lift_method(m, td)
        except Exception as e:  # a crash is never acceptable
            crashes.append({'mi': m.index, 'name': m.name,
                            'owner': td.name, 'error': '%s: %s' % (type(e).__name__, e)})
            continue
        text = '\n'.join(body)
        out[str(m.index)] = {
            'name': m.name, 'owner': td.name,
            'sha': hashlib.sha256(text.encode('utf-8')).hexdigest()[:16],
            'lines': len(body),
        }
    report['methods'] = out
    report['crashes'] = crashes
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--fixture', default='limbus-live')
    ap.add_argument('--limit', type=int, default=6000,
                    help='max methods total (0 = all)')
    ap.add_argument('--per-image', type=int, default=1500,
                    help='max methods per image (0 = no cap)')
    ap.add_argument('--out', help='write the pin here')
    ap.add_argument('--diff', help='compare against this saved pin')
    args = ap.parse_args(argv)

    il = _load(args.fixture)
    methods = sample(il, args.limit, args.per_image)
    report = {'kind': 'bounded regression slice',
              'fixture': args.fixture,
              'limit': args.limit, 'per_image': args.per_image,
              'sampled': len(methods),
              'source_sha256': None}
    try:
        from corpus_common import source_fingerprints
        fp = source_fingerprints(str(ROOT))
        report['source_sha256'] = hashlib.sha256(
            json.dumps(fp, sort_keys=True).encode()).hexdigest()[:16]
    except Exception:
        pass
    run(il, methods, report)

    if report['crashes']:
        print('CRASHES: %d (never acceptable)' % len(report['crashes']))
        for c in report['crashes'][:10]:
            print('  mi=%s %s.%s %s' % (c['mi'], c['owner'], c['name'], c['error']))
        if args.out:
            Path(args.out).write_text(json.dumps(report, indent=1), encoding='utf-8')
        return 2

    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1, sort_keys=True),
                                  encoding='utf-8')
        print('pinned %d methods -> %s' % (len(report['methods']), args.out))
        return 0

    if args.diff:
        base = json.loads(Path(args.diff).read_text(encoding='utf-8'))
        note = fingerprint_note(base, report)
        if note:
            print(note)
        b, a = base['methods'], report['methods']
        added = sorted(set(a) - set(b), key=int)
        removed = sorted(set(b) - set(a), key=int)
        changed = sorted((k for k in set(a) & set(b) if a[k]['sha'] != b[k]['sha']),
                         key=int)
        print('slice: %d -> %d methods' % (len(b), len(a)))
        print('same=%d changed=%d added=%d removed=%d' % (
            len(set(a) & set(b)) - len(changed), len(changed), len(added), len(removed)))
        for k in changed[:40]:
            print('  CHANGED mi=%s %s.%s  %d -> %d lines' % (
                k, a[k]['owner'], a[k]['name'], b[k]['lines'], a[k]['lines']))
        for k in added[:10]:
            print('  ADDED mi=%s %s.%s' % (k, a[k]['owner'], a[k]['name']))
        for k in removed[:10]:
            print('  REMOVED mi=%s %s.%s' % (k, b[k]['owner'], b[k]['name']))
        return 1 if (changed or added or removed) else 0

    print('sampled %d methods, 0 crashes' % len(report['methods']))
    return 0


def fingerprint_note(base, report):
    """Warn when a pin was taken from a DIFFERENT source tree.

    A pin is only an attribution instrument when the source that produced it
    is the same source being diffed. With several people (or agents) editing
    one working tree, a stale pin reports every teammate's edit as a change
    in YOUR change-set: measured in round 6, a pin taken at the start of the
    round read 266 phantom changes at the start of a session and 395 by the
    end, none of them attributable to the task that ran the diff.

    Returns a warning string, or None when the fingerprints agree (or when
    either side predates the field). Exit codes are deliberately unchanged:
    a stale pin is a caution, not a failure.
    """
    want = (base or {}).get('source_sha256')
    have = (report or {}).get('source_sha256')
    if not want or not have or want == have:
        return None
    return ('WARNING: this pin came from a DIFFERENT source tree '
            '(pin %s, now %s). Every diff below may include edits made by '
            'someone else since the pin was taken, so the change-set is NOT '
            'attributable to one change. Re-pin from the tree under test, or '
            'attribute with an in-process A/B (neutralise the pass, lift '
            'twice) instead.' % (want, have))


if __name__ == '__main__':
    sys.exit(main())
