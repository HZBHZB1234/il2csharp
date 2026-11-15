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
                 'methods_with_full_call_recall', 'structured_ratio',
                 # round 7: the declaration-scored generic-stub population and
                 # its coverage.  Both are higher-is-better, and both are
                 # recorded so a later round can see the population the
                 # similarity averages were taken over.
                 'decl_f1', 'similarity_coverage'}
LOWER_BETTER = {'syntax', 'goto_per_1k', 'undef_temp_ratio',
                'avg_lines', 'unbalanced_files'}

# CS1xxx codes that describe the reference CLOSURE, not the parser: the type
# exists in an assembly this compile did not reference.  See
# `compile_section`.
_CLOSURE_ARTIFACT_CODES = frozenset(('CS1069',))

# Round 7 note, recorded verbatim in the baseline file.  `member_f1`'s floor
# was recorded before the round-5 tokenizer fix in `source_compare.py`
# (`member_sequence`'s identifier backtracked, turning `.RaiseEvent(` into
# `RaiseEven`), so the recorded 0.3262 and the real 0.4567+ measure different
# text and are NOT comparable across that change.
STALE_FLOOR_NOTE = (
    'The `member_f1` floor recorded before round 7 (unitask 0.3262, survivors '
    '0.3635) is STALE: it was measured with the round-5 `member_sequence` '
    'tokenizer bug (identifier backtracking truncated every call-shaped '
    'member: `.RaiseEvent(` -> `RaiseEven`). HEAD\'s tokenizer is fixed, so '
    'unitask measures ~0.4567 (up) and survivors ~0.30 (down) -- the two '
    'directions are the same correction, and NO pre-round-7 similarity number '
    'is comparable with a post-round-7 one. Numbers are also not comparable '
    'across round 7 itself: the population now includes declaration-scored '
    'generic-shared stub pairs (see `decl_f1` / `similarity_coverage`), while '
    '`call_f1` / `member_f1` / `shape_cos` are still computed over the '
    'BODY-scored pairs only, unchanged (proved bit-identical on the same '
    'tree: validation_reports/r7_metrics_*_ab.json).')

# Keys that a SCOPED (`--only`) tree can still measure honestly: the
# similarity population lives entirely inside the source-carrying images.
SIMILARITY_KEYS = frozenset((
    'call_f1', 'member_f1', 'shape_cos', 'methods_with_full_call_recall',
    'decl_f1', 'similarity_coverage', 'coverage_body_only',
    'decl_pairs_scored', 'pairs_available'))


def _images(tree):
    return sorted(d for d in os.listdir(tree)
                  if os.path.isdir(os.path.join(tree, d)) and not d.startswith('_'))


def similarity_section(fixture, tree):
    """Source-similarity metrics (only when fixtures/<id>/src exists).

    `call_f1` / `member_f1` / `shape_cos` / `methods_with_full_call_recall`
    are computed from the BODY-scored rows only -- a generic-shared stub has
    no body, so crediting it on a body axis would either flatter (1.0) or
    punish (0.0) for a body that does not exist.  The stub pairs that PROVE
    their identity are scored on the declaration axis instead (`decl_f1`) and
    counted in `similarity_coverage`.
    """
    from source_compare import (index_cs, index_tree, compare,
                               population_summary)
    src = os.path.join(REPO, 'fixtures', fixture, 'src')
    if not os.path.isdir(src):
        return None
    images = _images(tree)
    src_idx = index_cs(src)
    tree_idx = index_tree(tree, images)
    rows, unmatched, _samples, shapedelta = compare(src_idx, tree_idx)
    decl_rows = shapedelta.get('decl_rows') or []
    def avg(k, src_rows=None):
        src_rows = rows if src_rows is None else src_rows
        return (round(sum(r[k] for r in src_rows) / len(src_rows), 4)
                if src_rows else 0.0)
    pop = population_summary(rows, decl_rows, unmatched)
    return {
        'source_types': len(src_idx), 'tree_types': len(tree_idx),
        'matched_methods': len(rows), 'unmatched': dict(unmatched),
        'call_f1': avg('call_f1'), 'member_f1': avg('member_f1'),
        'shape_cos': avg('shape_cos'),
        'methods_with_full_call_recall': sum(
            1 for r in rows if r['call_recall'] >= 0.999),
        # round 7 population extension (declaration axis, bodyless pairs)
        'decl_f1': avg('decl_f1', decl_rows),
        'decl_pairs_scored': len(decl_rows),
        'stub_pairs_scored': len(decl_rows),
        'similarity_coverage': pop['coverage_with_declarations'],
        'coverage_body_only': pop['coverage_body_only'],
        'pairs_available': pop['pairs_available'],
        'unscored_declined_stub_reasons':
            pop['unscored_declined_stub_reasons'],
        'population_convention': pop and (
            'pair = one source method in an emitted type that reaches the '
            '(type, name, arity) pairing step (docs/round6-backlog.md §1, '
            'source-accounted)'),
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


def compile_section(tree, fixture=None):
    """Roslyn syntax count for the tree's largest image (gated->0).

    Round 7: the count is only recorded when the compile ran against the
    fixture's TRUE managed closure, with the image under test excluded.  An
    unreferenced compile reports every external name as a binding error and its
    CS1xxx band is documented as untrustworthy (`compile_gate.classify`); on
    the round-7 unitask tree a no-closure run of the UIElements image produced
    49 "syntax" errors, ALL CS1110, and the same image WITH the closure
    produced 0 syntax / 253 binding.  Recording 49 would have replaced a real
    floor with an artefact, so the number is recorded as None when there is no
    closure to measure against.
    """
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
    rel = os.path.relpath(best, tree)
    image_dir = rel.split(os.sep)[0]
    refs = None
    if fixture:
        try:
            from fixtures import resolve
            build = resolve(fixture).game_dir
            exclude = [image_dir + '.dll']
            refs = compile_gate.merge_refs(
                compile_gate.managed_refs(build, exclude),
                compile_gate.unity_refs(None),
                compile_gate.unity_framework_refs(None), [], exclude=exclude)
        except Exception:
            refs = None
    if not refs:
        return {'image': rel, 'syntax': None,
                'note': ('no managed reference closure for this fixture/tree: '
                         'an unreferenced compile\'s CS1xxx band is not a '
                         'syntax gate, so no syntax number is recorded')}
    try:
        rep = compile_gate.run_gate(
            best, refs=refs,
            assembly_name=compile_gate.assembly_simple_name(image_dir))
    except Exception as e:
        return {'syntax': None, 'note': f'compile failed: {e}', 'image': rel}
    note = ('syntax gate WITH the fixture managed closure (%d refs); '
            'binding advisory' % len(refs))
    syntax = rep.get('syntax')
    if syntax:
        # `CS1069` ("type name could not be found in the specified assembly,
        # consider adding a reference") is a CLOSURE fact -- the named
        # assembly is not referenced -- but it sits in the CS1xxx band that
        # `compile_gate.classify` counts as syntax.  On the round-7 unitask
        # tree it was the WHOLE in-band count (14 of 14); tree-sitter reports
        # 0 parse errors on the same image.  Subtracting it keeps the
        # recorded syntax floor a parse number.
        top = rep.get('top') or []
        artifact = sum(n for c, n in top
                       if c in _CLOSURE_ARTIFACT_CODES)
        if artifact:
            syntax = max(0, syntax - artifact)
            note += ('; %d CS1069 (type in an unreferenced assembly) '
                     'excluded as a closure artifact' % artifact)
    return {'image': rel, 'syntax': syntax,
            'binding': rep.get('binding'), 'refs': len(refs), 'note': note}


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


def record_meta(bl, fixture, tree, sim, scoped=False):
    """Provenance for the recorded baseline (never silently rewritten).

    The `_meta` block is what makes the file self-documenting: which commit
    and tree each fixture's numbers came from, which fixtures were carried
    over instead of re-measured, which trees were SCOPED builds (similarity
    re-measured, structural proxy carried over), and the stale-floor note.
    """
    import datetime
    meta = dict(bl.get('_meta') or {})
    trees = dict(meta.get('trees') or {})
    trees[fixture] = _rel(tree)
    scoped_trees = dict(meta.get('scoped_trees') or {})
    if scoped:
        scoped_trees[fixture] = (
            'scoped `--only` build: similarity + declaration numbers '
            're-measured from HEAD, structural proxy (files/lines/goto/'
            'structured/undef) carried over from the previous baseline because '
            'a full rebuild of this fixture is out of scope this round')
    carried = {f: 'carried over from the previous baseline (not re-measured '
                  'in this recording; a Limbus rebuild is out of scope this '
                  'round and it carries no similarity numbers)'
               for f in bl
               if not f.startswith('_') and f not in trees}
    meta.update({
        'note': STALE_FLOOR_NOTE,
        'recorded_utc': datetime.datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'),
        'trees': trees,
        'scoped_trees': scoped_trees,
        'carried_over': carried,
        'population': ('similarity numbers are source-accounted pairs '
                       '(docs/round6-backlog.md §1); call_f1/member_f1/'
                       'shape_cos cover BODY-scored pairs only, decl_f1 covers '
                       'declaration-scored generic-shared stub pairs'),
    })
    return meta


def _rel(path):
    """Repo-relative path when inside the repo, else absolute (evidence trees
    may live in a private worktree)."""
    try:
        rel = os.path.relpath(path, REPO)
    except ValueError:
        return path
    return path if rel.startswith('..') else rel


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
    ap.add_argument('--similarity-only', action='store_true',
                    help='with --record on a SCOPED (`--only`) tree: record '
                         'only the similarity/declaration keys and keep the '
                         'fixture\'s existing structural numbers (a scoped '
                         'build cannot measure the structural proxy)')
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
        report['compile'] = compile_section(tree, args.fixture)

    # Baseline compare (primary metrics = similarity + compile syntax; plus struct).
    base = load_baseline().get(args.fixture, {})
    cur_flat = dict(struct)
    if sim:
        cur_flat.update({k: sim[k] for k in
                         ('call_f1', 'member_f1', 'shape_cos',
                          'methods_with_full_call_recall')})
        # round 7: the declaration-scored population is recorded beside the
        # body metrics, never inside them.
        cur_flat.update({k: sim[k] for k in
                         ('decl_f1', 'similarity_coverage',
                          'coverage_body_only', 'decl_pairs_scored',
                          'pairs_available')})
    if 'compile' in report and report['compile'].get('syntax') is not None:
        cur_flat['syntax'] = report['compile']['syntax']
    advisory = compare_to_baseline(cur_flat, base)
    regressions = [r for r in advisory if r[3]]
    report['baseline_regressions'] = regressions

    if args.record:
        bl = load_baseline()
        prev = dict(bl.get(args.fixture) or {})
        if args.similarity_only:
            entry = prev
            entry.update({k: v for k, v in cur_flat.items()
                          if k in SIMILARITY_KEYS})
        else:
            entry = dict(cur_flat)
        bl[args.fixture] = entry
        bl['_meta'] = record_meta(bl, args.fixture, tree, sim,
                                  scoped=bool(args.similarity_only))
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
            print(f'[DECLARATION AXIS]   decl_pairs={sim["decl_pairs_scored"]}  '
                  f'decl_f1={sim["decl_f1"]}  '
                  f'coverage={sim["coverage_body_only"]}->'
                  f'{sim["similarity_coverage"]} of {sim["pairs_available"]} '
                  f'pairs (body-only population in the averages above)')
            if sim.get('unscored_declined_stub_reasons'):
                print(f'  still unscored (generic stubs): '
                      f'{sim["unscored_declined_stub_reasons"]}')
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
