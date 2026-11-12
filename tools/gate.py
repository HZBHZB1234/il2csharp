"""One entry point for every validation gate, addressed by fixture.

Replaces the ad-hoc "run five scripts by hand and copy five numbers" ritual
the historical docs describe. Every subcommand resolves its inputs through
``tools/fixtures.py``, so no gate ever hard-codes a game or tree path::

    python tools/gate.py brace  --fixture limbus --label r11
    python tools/gate.py parse  --fixture limbus --label r11
    python tools/gate.py sweep  --fixture limbus --only Assembly-CSharp
    python tools/gate.py compile --fixture limbus --label r11 --only mscorlib
    python tools/gate.py decl   --fixture limbus --label r11 --only Unity.Burst.Unsafe
    python tools/gate.py all    --fixture limbus --label r11

Reports land in ``validation_reports/<fixture>/<label>.<gate>.json`` by
default; ``--report`` overrides. Exit status is 0 only when every requested
gate passes.
"""
import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(REPO))

from fixtures import FixtureError, out_tree, resolve, require_tree  # noqa: E402

REPORTS = REPO / 'validation_reports'


def _report_path(args, gate, suffix='.json'):
    if args.report:
        return args.report
    label = args.label or 'latest'
    return str(REPORTS / args.fixture / ('%s.%s%s' % (label, gate, suffix)))


def _tree_for(args):
    return str(require_tree(resolve(args.fixture), args.label))


def _fixture_of(tree):
    """Infer the fixture id from an `out/<id>/<label>` path (best effort)."""
    parts = os.path.normpath(tree).split(os.sep)
    if 'out' in parts:
        i = parts.index('out')
        if i + 1 < len(parts):
            return parts[i + 1]
    return None


# -- individual gates ----------------------------------------------------

def gate_brace(args):
    from gates.tree_brace_audit import audit_tree, write_report
    tree = Path(args.tree) if args.tree else require_tree(
        resolve(args.fixture), args.label)
    if not tree.is_dir():
        raise FixtureError('no such tree: %s' % tree)
    files, bad = audit_tree(tree)
    payload = {'kind': 'literal-aware brace audit',
               'tree': str(tree.resolve()), 'files': files,
               'unbalanced_files': len(bad), 'details': bad}
    write_report(_report_path(args, 'brace'), payload)
    print('brace : %d files, %d unbalanced -> %s' % (
        files, len(bad), _report_path(args, 'brace')))
    return 1 if bad else 0


def gate_parse(args):
    from validate_corpus import parse_tree
    tree = args.tree or _tree_for(args)
    class _A:
        pass
    a = _A()
    a.tree = tree
    a.report = _report_path(args, 'parse')
    rc = parse_tree(a)
    print('parse : %s -> %s (rc=%d)' % (tree, a.report, rc))
    return rc


def gate_quality(args):
    """Advisory dual metric: recompilability + source similarity (+ structure).

    Never vetoes on a single scalar unless --strict-quality is passed.
    """
    import subprocess
    tree = args.tree or _tree_for(args)
    fixture = args.fixture or _fixture_of(tree)
    cmd = [sys.executable, os.path.join(os.path.dirname(__file__),
                                        'quality_gate.py'),
           '--fixture', fixture, '--tree', tree]
    if getattr(args, 'strict_quality', False):
        cmd.append('--strict')
    return subprocess.call(cmd)


def gate_sweep(args):
    if os.environ.get('PYTHONHASHSEED') != '0':
        print('note: PYTHONHASHSEED is not 0; body hashes will not be '
              'comparable across runs')
    from validate_corpus import sweep
    fx = resolve(args.fixture)
    class _A:
        pass
    a = _A()
    a.source = str(REPO)
    a.metadata = str(fx.metadata)
    a.binary = str(fx.binary)
    a.only = args.only
    a.report = _report_path(args, 'sweep')
    rc = sweep(a)
    print('sweep : %s (rc=%d)' % (a.report, rc))
    return rc


def gate_compile(args):
    from compile_gate import (managed_refs, merge_refs, run_gate,
                              unity_refs, unity_framework_refs)
    tree = args.tree or _tree_for(args)
    only = args.only
    assembly = args.assembly
    if only and not args.tree:
        # scope to one image directory inside the tree
        base = Path(tree)
        cand = base / only
        if cand.is_dir():
            tree = str(cand)
        else:
            hits = [p for p in base.iterdir()
                    if p.is_dir() and only.casefold() in p.name.casefold()]
            if len(hits) == 1:
                tree = str(hits[0])
            else:
                raise FixtureError(
                    'image %r not found under %s (candidates: %s)'
                    % (only, base, ', '.join(p.name for p in hits[:8])))
        # The selected directory is an actual resolved image, not a filter
        # substring or a build label. Explicit trees require --assembly.
        if assembly is None:
            assembly = Path(tree).name
    refs = []
    for d in (args.refs_dir or []):
        if not Path(d).is_dir():
            raise FixtureError('no such refs dir: %s' % d)
        refs.extend(str(p) for p in sorted(Path(d).glob('*.dll')))
    engine = unity_refs(args.unity)
    if args.unity and not engine:
        raise FixtureError('no engine assemblies under %s' % args.unity)
    if args.no_framework and args.framework_profile:
        raise FixtureError('--framework-profile conflicts with --no-framework')
    try:
        if args.no_framework:
            framework = []
        elif args.framework_profile:
            framework = unity_framework_refs(args.unity, profile=args.framework_profile)
        else:
            framework = unity_framework_refs(args.unity)
    except ValueError as error:
        raise FixtureError(str(error)) from error
    if args.framework_profile and not framework:
        raise FixtureError('no Editor framework assemblies for explicit profile %s'
                           % args.framework_profile)
    original = []
    excludes = list(args.exclude or [])
    if args.managed_refs:
        fx = resolve(args.fixture)
        # the image under test is emitted by the tree; referencing its
        # original build would resolve exactly the names recovery missed
        # 'only' can be a substring filter, so use the resolved image.
        excludes.append(Path(tree).name + '.dll')
        got = managed_refs(str(fx.game_dir), excludes)
        if not got:
            raise FixtureError(
                'no */Managed backup folder under %s (an IL2CPP player '
                'build keeps one under <Player>_BackUpThisFolder_'
                'ButDontShipItWithYourGame; a shipped game usually has '
                'none)' % fx.game_dir)
        original = got
    refs = merge_refs(original, engine, framework, refs, exclude=excludes)
    rep = run_gate(tree, timeout=args.timeout, refs=refs, body_probe=args.body_probe,
                   assembly_name=assembly)
    payload = {'kind': 'roslyn compile gate', 'tree': str(Path(tree).resolve()),
               'assembly': assembly or only or Path(tree).name,
               'framework_profile': ('none' if args.no_framework else
                                     args.framework_profile or 'netstandard2.1'),
               'framework_refs': len(framework), **rep}
    path = Path(_report_path(args, 'compile'))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    print('compile: %s -> %s (files=%s syntax=%s binding=%s refs=%s)' % (
        tree, path, rep.get('files'), rep.get('syntax'), rep.get('binding'),
        len(refs)))
    if rep.get('tool_error'):
        print('  tool error:', rep['tool_error'])
        return 2
    if args.body_probe:
        print('  method-body probe:', rep.get('body_probe_observed'),
              '(not proof of full coverage)')
    for code, row in sorted((rep.get('samples') or {}).items()):
        if row:
            print('  %s: %s(%s): %s' % (code, Path(row[0]['file']).name,
                                        row[0]['line'],
                                        row[0]['message'][:150]))
    return 0 if rep['syntax'] == 0 else 1


def gate_decl(args):
    """Declaration gate: metadata dump vs the same image in the tree."""
    import subprocess
    import tempfile
    fx = resolve(args.fixture)
    tree = Path(args.tree) if args.tree else require_tree(
        resolve(args.fixture), args.label)
    only = args.only
    if not only:
        raise FixtureError('decl gate needs --only <image name>')
    env = dict(os.environ, PYTHONPATH=str(REPO) + os.pathsep + str(REPO / 'tools'))
    with tempfile.TemporaryDirectory() as tmp:
        dump, ext = Path(tmp) / 'dump.txt', Path(tmp) / 'ext.txt'
        steps = [
            ['dump_decls.py', '--metadata', str(fx.metadata), '--binary',
             str(fx.binary), '--only', only, '--out', str(dump)],
            ['extract_decls.py', '--tree', str(tree / only), '--assembly',
             only + '.dll', '--out', str(ext)],
            ['diff_decls.py', '--dump', str(dump), '--extracted', str(ext)],
        ]
        for step in steps:
            r = subprocess.run([sys.executable, str(REPO / 'tools' / step[0])] + step[1:],
                               cwd=str(REPO), capture_output=True, text=True, encoding='utf-8', errors='replace',
                               env=env, timeout=args.timeout)
            if r.returncode != 0:
                print('  %s failed (rc=%d)' % (step[0], r.returncode))
                print((r.stdout + r.stderr)[-2000:])
                return r.returncode
    path = _report_path(args, 'decl')
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(
        {'kind': 'declaration gate', 'fixture': fx.id, 'only': only,
         'passed': True}, indent=2) + '\n', encoding='utf-8')
    print('decl  : %s clean -> %s' % (only, path))
    return 0


def _normalize_argv(argv):
    """Return argv with the shared options moved ahead of the subcommand.

    argparse cannot reliably accept the same option both before and after a
    subcommand (the subparser re-applies its own defaults), so we hoist the
    shared options to the front ourselves. Both orders the docs use --
    ``brace --fixture X`` and ``--fixture X brace`` -- then work.
    """
    shared_flags = {'--fixture', '--label', '--tree', '--only',
                    '--timeout', '--report', '--unity', '--refs-dir', '--exclude', '--assembly',
                    '--framework-profile'}
    switches = {'--managed-refs', '--body-probe', '--no-framework'}
    hoisted, rest = [], []
    i = 0
    while i < len(argv):
        tok = argv[i]
        key = tok.split('=', 1)[0]
        if key in switches:
            hoisted.append(tok)
        elif key in shared_flags:
            hoisted.append(tok)
            if '=' not in tok and i + 1 < len(argv):
                hoisted.append(argv[i + 1])
                i += 2
                continue
        else:
            rest.append(tok)
        i += 1
    return hoisted + rest


def main(argv=None):
    from compile_gate import FRAMEWORK_PROFILES
    argv = _normalize_argv(list(sys.argv[1:] if argv is None else argv))
    ap = argparse.ArgumentParser(
        prog='gate', description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--fixture', help='fixture id (default: registry default)')
    ap.add_argument('--label', help='output label under out/<fixture>/')
    ap.add_argument('--tree', help='explicit tree, bypassing the fixture')
    ap.add_argument('--only', help='assembly/image filter')
    ap.add_argument('--assembly', help='compile gate: exact output assembly name; '
                    'required for friend checks on an explicit tree')
    ap.add_argument('--timeout', type=int, default=900)
    ap.add_argument('--report', help='explicit report path')
    ap.add_argument('--unity', help='compile gate: installed Unity Editor root')
    ap.add_argument('--framework-profile', choices=FRAMEWORK_PROFILES,
                    help='compile gate: Editor BCL profile (default: netstandard2.1); '
                         'runtime profiles use their own Facades, not BCL shims')
    ap.add_argument('--no-framework', action='store_true',
                    help='compile gate: do not add Editor BCL shims')
    ap.add_argument('--body-probe', action='store_true',
                    help='compile gate: detect whether Roslyn binds method bodies')
    ap.add_argument('--managed-refs', action='store_true',
                    help='compile gate: reference the exact managed closure '
                         'of the fixture build (its BackUpThisFolder/Managed '
                         'folder), minus the image under test')
    ap.add_argument('--refs-dir', action='append',
                    help='compile gate: reference every .dll in this dir')
    ap.add_argument('--exclude', action='append',
                    help='compile gate: extra dll names to skip')
    ap.add_argument('--strict-quality', action='store_true',
                    help='quality gate: veto on a worse-vs-baseline metric '
                         '(default is advisory -- read the output instead)')
    sub = ap.add_subparsers(dest='command', required=True)
    for name, fn, help_text in (
            ('brace', gate_brace, 'literal-aware brace audit'),
            ('parse', gate_parse, 'tree-sitter C# syntax gate'),
            ('sweep', gate_sweep, 'lift every native method in memory'),
            ('compile', gate_compile, 'Roslyn syntax gate over an image'),
            ('quality', gate_quality,
             'advisory: recompilability + source similarity + structure'),
            ('decl', gate_decl, 'metadata declarations vs the tree')):
        p = sub.add_parser(name, help=help_text, description=help_text)
        p.set_defaults(run=fn)
    args = ap.parse_args(argv)

    if args.command != 'sweep' and not args.tree and not args.fixture:
        ap.error('pass --fixture or --tree')
    try:
        return args.run(args)
    except FixtureError as ex:
        print('error:', ex)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    sys.exit(main())
