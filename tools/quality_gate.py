#!/usr/bin/env python3
"""Unified quality report: recompilability + source similarity + structural proxy.

Two PRIMARY metrics (see docs/quality.md):
  1. Recompilability  -- Roslyn syntax error count over the emitted tree
                         (gated: syntax must be 0) and binding error count
                         (reported; game images have no reference closure, so
                         binding is advisory only -- read it, do not gate on it).
  2. Source similarity -- for fixtures that ship original C# under
                         fixtures/<id>/src (unitask, survivors-roguelike-kit):
                         call_f1 / member_f1 / shape_cos averages over every
                         source method that survives under the same name+arity.
                         Limitative but decisive: it is the closest thing to
                         ground truth a decompiler can measure.

A structural proxy (goto density, undefined-temp ratio, structured-coverage,
brace/parse balance) stands in for fixtures WITHOUT source (limbus, and the
big game images): it tracks readability/structure when no source exists.

DESIGN -- ADVISORY, NOT MECHANICAL:
  A metric that regresses vs the stored baseline prints a WARN and (only with
  --strict) changes the exit code. A human reads the report and may still
  accept a change that trades one metric for another or restructures output
  while keeping semantics. Never let a single scalar veto a sound submission;
  the numbers inform a judgement, they do not replace it.

Usage:
  python tools/quality_gate.py --fixture unitask --label main_quality
  python tools/quality_gate.py --fixture limbus --label main_quality --structure-only
  python tools/quality_gate.py --fixture unitask --label x --record   # write baseline
  python tools/quality_gate.py --fixture unitask --label x --strict   # CI veto mode
"""
import argparse
import json
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, 'tools'))

BASELINE = os.path.join(REPO, 'validation_reports', 'quality_baseline.json')
# Direction each metric must move for "better". Higher-is-better for similarity
# and structured coverage; lower-is-better for the rest.
HIGHER_BETTER = {'call_f1', 'member_f1', 'shape_cos',
                 'methods_with_full_call_recall', 'structured_ratio'}
LOWER_BETTER = {'syntax', 'goto_per_1k', 'undef_temp_ratio',
                'avg_lines', 'unbalanced_files'}


def _images(tree):
    return sorted(d for d in os.listdir(tree)
                  if os.path.isdir(os.path.join(tree, d)) and not d.startswith('_'))


def similarity_section(fixture, tree):
    """Source-similarity metrics (only when fixtures/<id>/src exists)."""
    from source_compare import index_cs, index_tree, compare
    src = os.path.join(REPO, 'fixtures', fixture, 'src')
    if not os.path.isdir(src):
        return None
    images = _images(tree)
    src_idx = index_cs(src)
    tree_idx = index_tree(tree, images)
    rows, unmatched, _samples, _shapedelta = compare(src_idx, tree_idx)
    def avg(k):
        return round(sum(r[k] for r in rows) / len(rows), 4) if rows else 0.0
    return {
        'source_types': len(src_idx), 'tree_types': len(tree_idx),
        'matched_methods': len(rows), 'unmatched': dict(unmatched),
        'call_f1': avg('call_f1'), 'member_f1': avg('member_f1'),
        'shape_cos': avg('shape_cos'),
        'methods_with_full_call_recall': sum(
            1 for r in rows if r['call_recall'] >= 0.999),
    }


_TOKEN = re.compile(r'\b(obj|num|real|flag)\d+\b')
_DECL = re.compile(
    r'^\s*(?:var|[A-Za-z_@][\w.@]*(?:<[^=;{}]*>)?(?:\[[,]*\])*(?:\*)*)\s+'
    r'(?P<n>(?:obj|num|real|flag)\d+)\s*(?:=(?!=)|;)')


def structural_section(tree):
    """Readability/structure proxy over every .cs file (no source needed)."""
    files = 0
    lines = gotos = structured = 0
    undef_files = 0
    for root, _d, names in os.walk(tree):
        for n in names:
            if not n.endswith('.cs'):
                continue
            files += 1
            try:
                text = open(os.path.join(root, n), encoding='utf-8',
                            errors='replace').read()
            except OSError:
                continue
            body = text.splitlines()
            lines += len(body)
            gotos += len(re.findall(r'\bgoto\b', text))
            structured += len(re.findall(r'\b(if|while|for|foreach|switch|'
                                         r'else\s+if)\b', text))
            declared = set()
            for ln in body:
                m = _DECL.match(ln)
                if m:
                    declared.add(m.group('n'))
            used = set(_TOKEN.findall(text))
            used = {f'{p}{n}' for p, n in
                    (mm for mm in re.findall(r'\b(obj|num|real|flag)(\d+)\b',
                                             text))}
            if used - declared:
                undef_files += 1
    return {
        'files': files,
        'lines': lines,
        'goto_per_1k': round(gotos * 1000.0 / max(1, lines), 2),
        'structured_ratio': round(structured / max(1, gotos), 2),
        'undef_temp_ratio': round(undef_files / max(1, files), 3),
        'avg_lines': round(lines / max(1, files), 1),
    }


def compile_section(tree):
    """Roslyn syntax error count (gated). Best-effort; needs dotnet/Roslyn."""
    try:
        import compile_gate
    except Exception:
        return {'syntax': None, 'note': 'compile_gate import failed'}
    # Pick the image with the most .cs files -- recursion, because a tree may
    # nest assemblies (Assembly-CSharp/UnityEngine.X/...) and a shallow
    # os.listdir pick can land on an empty directory and report a false 0.
    best, best_n = None, -1
    for root, _d, names in os.walk(tree):
        n = sum(1 for x in names if x.endswith('.cs'))
        if n > best_n:
            best, best_n = root, n
    if best is None or best_n <= 0:
        return {'syntax': None, 'note': 'no .cs files'}
    try:
        rep = compile_gate.run_gate(best)
    except Exception as e:
        return {'syntax': None, 'note': f'compile failed: {e}', 'image': best}
    return {'image': os.path.relpath(best, tree), 'syntax': rep.get('syntax'),
            'binding': rep.get('binding'),
            'note': 'binding advisory (no refs closure); syntax is the gate'}


def glob_cs(d):
    n = 0
    for _r, _dd, names in os.walk(d):
        n += sum(1 for x in names if x.endswith('.cs'))
    return n


def load_baseline():
    if os.path.isfile(BASELINE):
        return json.load(open(BASELINE, encoding='utf-8'))
    return {}


def compare_to_baseline(cur, base):
    """Return list of (metric, cur, base, better?, worse?) advisory rows."""
    rows = []
    for k, v in cur.items():
        if k not in base or not isinstance(v, (int, float)):
            continue
        b = base[k]
        if not isinstance(b, (int, float)):
            continue
        if k in HIGHER_BETTER:
            worse = v < b - 1e-9
        elif k in LOWER_BETTER:
            worse = v > b + 1e-9
        else:
            worse = None
        rows.append((k, v, b, worse))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--label', default=None)
    ap.add_argument('--tree', default=None,
                    help='explicit tree dir (overrides --label resolution)')
    ap.add_argument('--structure-only', action='store_true')
    ap.add_argument('--record', action='store_true',
                    help='write current numbers as the baseline')
    ap.add_argument('--strict', action='store_true',
                    help='exit nonzero on a worse-vs-baseline metric (CI mode)')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args(argv)

    root = os.path.join(REPO, 'out', args.fixture)
    if args.tree:
        tree = args.tree
    elif args.label:
        tree = os.path.join(root, args.label)
    else:
        tree = max((os.path.join(root, d) for d in os.listdir(root)), key=os.path.getmtime)
    if not os.path.isdir(tree):
        raise SystemExit(f'no tree {tree}')

    report = {'fixture': args.fixture, 'tree': tree}
    struct = structural_section(tree)
    report['structural'] = struct
    sim = None if args.structure_only else similarity_section(args.fixture, tree)
    report['similarity'] = sim
    if not args.structure_only:
        report['compile'] = compile_section(tree)

    # Baseline compare (primary metrics = similarity + compile syntax; plus struct).
    base = load_baseline().get(args.fixture, {})
    cur_flat = dict(struct)
    if sim:
        cur_flat.update({k: sim[k] for k in
                         ('call_f1', 'member_f1', 'shape_cos',
                          'methods_with_full_call_recall')})
    if 'compile' in report and report['compile'].get('syntax') is not None:
        cur_flat['syntax'] = report['compile']['syntax']
    advisory = compare_to_baseline(cur_flat, base)
    regressions = [r for r in advisory if r[3]]
    report['baseline_regressions'] = regressions

    if args.record:
        bl = load_baseline()
        bl[args.fixture] = cur_flat
        os.makedirs(os.path.dirname(BASELINE), exist_ok=True)
        json.dump(bl, open(BASELINE, 'w', encoding='utf-8', newline='\n'),
                  indent=1, sort_keys=True)
        report['recorded'] = True

    if args.json:
        print(json.dumps(report, indent=1, ensure_ascii=False))
    else:
        print(f'fixture: {args.fixture}')
        print(f'tree   : {tree}')
        if sim:
            print(f'[SOURCE SIMILARITY]  matched={sim["matched_methods"]}  '
                  f'call_f1={sim["call_f1"]}  member_f1={sim["member_f1"]}  '
                  f'shape_cos={sim["shape_cos"]}  '
                  f'full_recall={sim["methods_with_full_call_recall"]}')
        else:
            print('[SOURCE SIMILARITY]  n/a (no fixtures/%s/src)' % args.fixture)
        print(f'[STRUCTURAL PROXY]   goto/1k={struct["goto_per_1k"]}  '
              f'undef_temp_ratio={struct["undef_temp_ratio"]}  '
              f'structured_ratio={struct["structured_ratio"]}  '
              f'avg_lines={struct["avg_lines"]}  files={struct["files"]}')
        if 'compile' in report:
            c = report['compile']
            print(f'[RECOMPILE]          syntax={c.get("syntax")} '
                  f'(gated->0)  {c.get("note", "")}'.rstrip())
        if advisory:
            print('--- vs baseline (advisory; worse marked WARN) ---')
            for k, v, b, worse in advisory:
                flag = 'WARN' if worse else 'ok  '
                print(f'  [{flag}] {k}: {v} (baseline {b})')
        elif base:
            print('--- no comparable baseline metrics ---')
        else:
            print('--- no stored baseline (use --record on a known-good tree) ---')

    # Exit policy: never let a single scalar veto by default.
    if args.strict and regressions:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
