"""Count every known decompiler-artifact class in a built output tree.

The gates in ``tools/gate.py`` measure *structure* (braces, parse, gotos,
undefined temps).  They cannot see the artifact classes that make a body
readable-but-wrong: an `out` argument whose value was dropped, a 16-bit
boolean spill rendered as `>> 8`, a class-init flag left as `data_NNN`.
This tool counts those directly, so a fix's real effect on a whole tree is
a number instead of an anecdote.

Every pattern is a *rendering* the emitter is known to produce, not a
guess: each one names the native shape it comes from in the comment above
it.  Counts are per-file and tree-wide, and the report is a plain JSON
object so two runs diff with ``tools/validate_corpus.py compare`` or a
five-line script.

    python tools/artifact_census.py --tree out/limbus-live/live20261112
    python tools/artifact_census.py --fixture limbus --label main_head_quality
    python tools/artifact_census.py --tree X --out validation_reports/census.json

Use ``--only`` to restrict to one image directory (e.g. ``Assembly-CSharp``).

Design rules, deliberately conservative:
  * a class is counted by REGEX over source text, so it must match the
    exact spelling the emitter produces -- a broader pattern that also
    catches legitimate code would make the number meaningless;
  * the report carries the distinct-symbol breakdown for the placeholder
    families (`data_`, `sub_`), because "50,979 placeholders" and "1,883
    distinct addresses" are different problems;
  * no tree is ever written to.  This is read-only.
"""
import argparse
import collections
import json
import os
import re
import sys
from pathlib import Path

# name -> (regex, one-line meaning).  Keep the meaning short: it is the
# report's legend and the thing a reviewer reads before trusting a delta.
CLASSES = {
    # --- dropped / mis-rendered call semantics -------------------------
    'out_arg_amp': (
        r'TryGetValue\([^;\n]*?,\s*&',
        'Dictionary.TryGetValue out-argument still spelled with a raw `&`'),
    'out_arg_dropped_return': (
        r'^\s*return\s+(?:0|null|default)\s*;$',
        'a `return 0/null/default;` that follows a TryGetValue (&) within 4 lines'),

    # --- narrow-width / packed aggregate extraction --------------------
    'ret_shift_bool': (
        r'return\s+[^;\n]*>>\s*(?:8|31)\b',
        '`return <expr> >> 8/31` -- 16-bit bool spill read back as a shift'),
    'ret_shift_32': (
        r'return\s+[^;\n]*>>\s*32\b',
        '`return <expr> >> 32` -- second field of a packed 8-byte value type'),
    'float2_nan': (
        r'\(float2\)\(float\.NaN, float\.NaN\)',
        'unresolved 0x7FFFFFFF packed mask rendered as a NaN pair'),

    # --- unresolved placeholders ---------------------------------------
    'data_placeholder': (
        r'\bdata_[0-9A-Fa-f]{6,}\b',
        'unresolved static/data address placeholder'),
    'sub_plain': (
        r'\bsub_[0-9a-f]{6,}\b',
        'unresolved call target (single-owner)'),
    'sub_shared': (
        r'\bsub_[0-9a-f]{6,}/\*shared body',
        'unresolved shared body (N candidates)'),
    'unknown_marker': (
        r'/\*unknown\*/',
        '`/*unknown*/` value placeholder'),
    'vtable_slot': (
        r'/\*vtable slot',
        'honest vtable-slot marker (unresolved virtual dispatch)'),

    # --- ABI / Unity plumbing (faithful, verbose) ----------------------
    'm_cachedptr': (
        r'm_CachedPtr',
        'Unity native-object handle check'),
    'throw_nre': (
        r'ThrowNullReferenceException',
        'Bindings.ThrowHelper null-reference throw'),
    'injected_call': (
        r'_Injected\(',
        'direct `*_Injected` internal Unity entry point'),
    'init_guard': (
        r'\.initialized == 0\)',
        'class-init `typeof(X).initialized == 0` guard'),
    'tail_marker': (
        r'/\* tail \*/',
        'tail-call marker'),

    # --- raw memory arithmetic -----------------------------------------
    'byteptr_offset_read': (
        r'\(\(byte\*\)[^)]*\+ 0x[0-9a-f]+\)\[0\]',
        'byte-pointer field read'),
    'raw_byte_ptr_field': (
        r'\(\(int\*\)\(\(byte\*\)',
        'typed pointer into a byte-pointer base'),

    # --- control flow ---------------------------------------------------
    'goto': (
        r'\bgoto L_',
        'emitted goto'),
    'while_true': (
        r'while \(true\)',
        '`while (true)` loop shell'),

    # --- unrecovered bodies ---------------------------------------------
    'body_not_recovered': (
        r'Method body was not recovered',
        'generic-method stub (no native code)'),
    'class_init_spin': (
        r'while \(data_[0-9A-Fa-f]{6,} (?:== 0|== null)\);',
        'class-init flag spun in a busy-wait loop'),
}

# Per-class flags.
#   symbol  -> also emit a distinct-symbol histogram (the address families)
#   context -> count only when it directly follows another class's site
SYMBOLIC = {'data_placeholder', 'sub_plain', 'sub_shared'}

_SYMBOL_RX = re.compile(r'\b(?:data|sub)_([0-9A-Fa-f]{6,})\b')


def _compile():
    return {k: re.compile(v[0], re.MULTILINE) for k, v in CLASSES.items()}


def _walk(root, only=None):
    for dirpath, _dirnames, names in os.walk(root):
        if only:
            # match the image directory itself, not a nested path segment
            rel = os.path.relpath(dirpath, root)
            top = rel.split(os.sep)[0]
            if top not in only:
                continue
        for n in names:
            if n.endswith('.cs'):
                yield os.path.join(dirpath, n)


def census(root, only=None):
    """Count every class under ``root``; returns the report dict."""
    root = Path(root)
    if not root.is_dir():
        raise SystemExit('no such tree: %s' % root)
    rx = _compile()
    totals = collections.Counter()
    files_with = collections.defaultdict(int)
    symbols = collections.defaultdict(collections.Counter)
    nfiles = 0
    nlines = 0

    for path in _walk(str(root), only):
        try:
            text = Path(path).read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        nfiles += 1
        nlines += text.count('\n')
        lines = text.split('\n')
        hit_any = set()
        for name, pattern in rx.items():
            if name == 'out_arg_dropped_return':
                # windowed below; a bare `return 0;` is ordinary code
                continue
            n = len(pattern.findall(text))
            if not n:
                continue
            totals[name] += n
            hit_any.add(name)
            if name in SYMBOLIC:
                for sym in _SYMBOL_RX.findall(text):
                    symbols[name][sym] += 1
        # The dropped-return family only counts when the `&` call really
        # precedes it; a bare `return 0;` is ordinary code.  Recompute it
        # per file with the 4-line window the census script used.
        amp = rx['out_arg_amp']
        ret = re.compile(r'^\s*return\s+(?:0|null|default)\s*;$')
        for i, ln in enumerate(lines):
            if not amp.search(ln):
                continue
            for j in range(i + 1, min(i + 5, len(lines))):
                s = lines[j].strip()
                if ret.match(lines[j]):
                    totals['out_arg_dropped_return'] += 1
                    hit_any.add('out_arg_dropped_return')
                    break
                if s.startswith('return') or s == '}':
                    break
        for name in hit_any:
            files_with[name] += 1

    # The regex count above is a lower bound for the dropped-return family
    # (it matches every bare `return 0;`); replace it with the windowed
    # count so the number means what its legend says.
    legend = {}
    for name, (_pattern, meaning) in CLASSES.items():
        entry = {'count': totals.get(name, 0),
                 'files': files_with.get(name, 0),
                 'meaning': meaning}
        if name in SYMBOLIC:
            top = symbols[name].most_common(20)
            entry['distinct_symbols'] = len(symbols[name])
            entry['top_symbols'] = [{'symbol': s, 'count': c} for s, c in top]
        legend[name] = entry

    return {
        'kind': 'decompiler artifact census',
        'tree': str(root.resolve()),
        'only': list(only) if only else None,
        'files': nfiles,
        'lines': nlines,
        'classes': legend,
    }


def compare(before_path, after_path):
    """Diff two saved census reports, per class, with a per-file ratio.

    The ratio matters more than the raw delta: a fix that removes 400
    sites from a tree that also grew 2% has done less than the raw
    number suggests. Report both, plus a percentage of the *before*
    count so a regression is as visible as a win.
    """
    before = json.loads(Path(before_path).read_text(encoding='utf-8'))
    after = json.loads(Path(after_path).read_text(encoding='utf-8'))
    fb, fa = before['files'], after['files']
    rows = []
    names = sorted(set(before['classes']) | set(after['classes']))
    for name in names:
        b = before['classes'].get(name, {}).get('count', 0)
        a = after['classes'].get(name, {}).get('count', 0)
        if b == 0 and a == 0:
            continue
        delta = a - b
        pct = (100.0 * delta / b) if b else float('inf')
        # normalise for tree-size drift so a growing tree is not read as
        # a regression on its own
        rb = (1000.0 * b / fb) if fb else 0.0
        ra = (1000.0 * a / fa) if fa else 0.0
        rows.append({
            'class': name,
            'before': b, 'after': a, 'delta': delta,
            'pct': round(pct, 1) if pct != float('inf') else None,
            'per_1k_files_before': round(rb, 1),
            'per_1k_files_after': round(ra, 1),
            'per_1k_delta': round(ra - rb, 1),
        })
    rows.sort(key=lambda r: r['per_1k_delta'])
    print('%-24s %9s %9s %9s %8s %10s %10s' %
          ('class', 'before', 'after', 'delta', 'pct', 'per1k_b', 'per1k_a'))
    print('-' * 84)
    for r in rows:
        pct = '-' if r['pct'] is None else ('%+.1f%%' % r['pct'])
        print('%-24s %9d %9d %+9d %8s %10.1f %10.1f' %
              (r['class'], r['before'], r['after'], r['delta'], pct,
               r['per_1k_files_before'], r['per_1k_files_after']))
    print('-' * 84)
    print('files %d -> %d   lines %d -> %d' %
          (fb, fa, before['lines'], after['lines']))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tree', help='built output tree to census')
    ap.add_argument('--fixture', help='fixture id (resolves through tools/fixtures.py)')
    ap.add_argument('--label', help='output label under out/<fixture>/')
    ap.add_argument('--only', help='comma-separated image directories to include')
    ap.add_argument('--out', help='write the report here (default: stdout)')
    ap.add_argument('--quiet', action='store_true',
                    help='print only the one-line summary')
    ap.add_argument('--compare', nargs=2, metavar=('BEFORE', 'AFTER'),
                    help='diff two saved census reports instead of censusing')
    args = ap.parse_args(argv)

    if args.compare:
        compare(*args.compare)
        return 0

    tree = args.tree
    if not tree:
        if not args.fixture:
            ap.error('need --tree or --fixture/--label')
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from fixtures import resolve as _resolve_fixture  # noqa: WPS433
        tree = str(_resolve_fixture(args.fixture).tree(args.label))

    only = None
    if args.only:
        only = {p.strip() for p in args.only.split(',') if p.strip()}

    report = census(tree, only)
    text = json.dumps(report, indent=1, sort_keys=True)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + '\n', encoding='utf-8')
    if not args.quiet:
        if not args.out:
            print(text)
    summary = ', '.join('%s=%d' % (k, v['count'])
                        for k, v in sorted(report['classes'].items(),
                                           key=lambda kv: -kv[1]['count'])
                        if v['count'])
    print('census: %d files, %d lines | %s' % (report['files'], report['lines'], summary))
    if args.out:
        print('-> %s' % args.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
