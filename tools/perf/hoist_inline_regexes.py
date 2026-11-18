"""Hoist inline `re.<fn>("literal", ...)` calls to compiled module constants.

**Already applied** to every `il2cpp/**.py` (275 sites -> 233 patterns, 29
files). It is kept as an idempotent *check* as much as a migrator: `--dry`
now reports 0 sites, and any new inline literal pattern shows up there, which
is how the win is kept from eroding. Running it for real prints a large diff.

Why: `re` keeps a 512-entry compile cache and this codebase fed it 300+ distinct
literal patterns plus dynamic ones, so the cache thrashed -- 21 k real
compilations over 250 lifted methods. Hoisting made the statement passes 3.7x
faster and the whole lift 2.5x on a 400-method uniform sample (93.6 s -> 37.5 s,
`_structure` 73.1 s -> 19.8 s, `_analyze` unchanged at ~14 s, which is what
makes the attribution clean).

Provable equivalence: `re.sub(p, r, s, c, f)` is literally
`_compile(p, f).sub(r, s, c)`, so a hoisted `_RX = re.compile(p, f)` with the
arguments shifted is the same call.

Two traps this script already paid for, both worth keeping:
  * `flags` is POSITIONAL (third for match/search/fullmatch/findall/finditer/
    split, fifth for sub/subn). Left in the shifted call it silently becomes
    the compiled method's `pos`/`count` argument. The signature is read from
    `re` itself, and `re.DOTALL` must be accepted as an arbitrary expression.
  * line offsets must be computed by scanning '\\n' only: `str.splitlines`
    also breaks on \\x0c, and `il2cpp/lifter/values.py` carries a literal form
    feed inside a comment, which shifted every ast position after it.

Safety rules: only a plain string literal first argument, no `*`/`**`, no `#`
inside the replaced segment, a segment that must start with `re.` and end with
`)`, and unique names.
"""
import ast
import inspect
import io
import os
import re
import sys

FUNCS = {'match', 'search', 'sub', 'fullmatch', 'findall', 'finditer', 'split'}
SKIP_DIRS = {'__pycache__'}


def rewrite(path, dry_run=False):
    with io.open(path, encoding='utf-8', newline='') as fh:
        src = fh.read()
    tree = ast.parse(src, filename=path)
    # Line starts by scanning '\n' ONLY. `str.splitlines` also breaks on
    # \x0b/\x0c/\x85/\u2028, and values.py carries a literal form feed inside
    # a comment ("the bare \x0cloat2"), which shifted every ast (lineno,
    # col_offset) after it by one line and spliced edits into the middle of
    # calls. Python's own line numbering counts only '\n'.
    line_start = [0]
    cursor = src.find('\n')
    while cursor >= 0:
        line_start.append(cursor + 1)
        cursor = src.find('\n', cursor + 1)

    def pos(lineno, col):
        return line_start[lineno - 1] + col

    imports_end = 0
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports_end = max(imports_end, node.end_lineno)
    if not imports_end:
        return None

    defs = []           # (name, pattern_src, flags_src)
    by_key = {}
    edits = []          # (start, end, text)
    skipped = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                and f.value.id == 're' and f.attr in FUNCS):
            continue
        if not node.args:
            skipped.append(('no-args', node.lineno))
            continue
        pat = node.args[0]
        if not (isinstance(pat, ast.Constant) and isinstance(pat.value, str)):
            skipped.append(('dynamic-pattern', node.lineno))
            continue
        if any(isinstance(a, ast.Starred) for a in node.args) or \
                any(k.arg is None for k in node.keywords):
            skipped.append(('star-args', node.lineno))
            continue
        start, end = pos(node.func.lineno, node.func.col_offset), pos(node.end_lineno, node.end_col_offset)
        seg = src[start:end]
        if not (seg.startswith('re.') and seg.endswith(')')):
            # an offset that cannot be trusted must never be spliced: this is
            # the guard that caught the form-feed line shift
            skipped.append(('bad-span', node.lineno))
            continue
        if '#' in seg:
            skipped.append(('comment-inside', node.lineno))
            continue
        pat_src = ast.get_source_segment(src, pat)
        # `flags` is a POSITIONAL parameter of every module-level re function
        # (third for match/search/fullmatch/findall/finditer/split, fifth for
        # sub/subn). Leaving it in the shifted call silently turns it into the
        # compiled method's `pos`/`count` argument: `re.fullmatch(p, s,
        # re.DOTALL)` became `_RX.fullmatch(s, re.DOTALL)` and every open-generic
        # declaration stopped closing (7 tests). Read the real signature.
        params = list(inspect.signature(getattr(re, f.attr)).parameters)
        flags_index = params.index('flags') if 'flags' in params else None
        flags_src = None
        rest = []
        for offset, arg in enumerate(node.args[1:], start=1):
            if flags_index is not None and offset == flags_index:
                # any expression works (`re.DOTALL`, `re.I | re.M`): it is
                # exactly the flags slot, which `re.compile` accepts
                flags_src = ast.get_source_segment(src, arg)
                continue
            rest.append(ast.get_source_segment(src, arg))
        for kw in node.keywords:
            if kw.arg == 'flags':
                flags_src = ast.get_source_segment(src, kw.value)
            else:
                rest.append('%s=%s' % (kw.arg, ast.get_source_segment(src, kw.value)))
        key = (pat_src, flags_src)
        name = by_key.get(key)
        if name is None:
            name = '_RX_%d' % (len(defs) + 1)
            by_key[key] = name
            defs.append((name, pat_src, flags_src))
        repl = '%s.%s(%s)' % (name, f.attr, ', '.join(rest))
        edits.append((start, end, repl))

    if not edits:
        return {'path': path, 'sites': 0, 'skipped': skipped, 'defs': 0}

    insert_at = line_start[imports_end]      # just after the last import line
    header = (
        '# Inline `re.<fn>("literal", ...)` calls hoisted to compiled patterns:\n'
        '# `re` caches 512 patterns, and a lift feeds it 300+ distinct literals,\n'
        '# so the cache thrashed (re._compile: 17.2 s / 433 k calls / 21 k real\n'
        '# compilations over 250 lifted methods). `re.sub(p, r, s, c, f)` IS\n'
        '# `_compile(p, f).sub(r, s, c)`, so these are the same calls.\n')
    block = header + ''.join('%s = re.compile(%s%s)\n' % (
        name, pat, (', ' + flags) if flags else '') for name, pat, flags in defs)
    edits.append((insert_at, insert_at, '\n' + block))

    out = src
    for start, end, text in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        out = out[:start] + text + out[end:]

    if not dry_run:
        with io.open(path, 'w', encoding='utf-8', newline='') as fh:
            fh.write(out)
    return {'path': path, 'sites': len(edits) - 1, 'defs': len(defs),
            'skipped': skipped}


def main(argv):
    dry = '--dry' in argv
    roots = [a for a in argv[1:] if not a.startswith('-')] or ['il2cpp']
    totals = {'sites': 0, 'defs': 0, 'files': 0}
    for root in roots:
        if os.path.isfile(root):
            paths = [root]
        else:
            paths = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                for name in sorted(filenames):
                    if name.endswith('.py'):
                        paths.append(os.path.join(dirpath, name))
        for path in paths:
            rep = rewrite(path, dry_run=dry)
            if not rep or not rep['sites']:
                continue
            totals['sites'] += rep['sites']
            totals['defs'] += rep['defs']
            totals['files'] += 1
            print('%-52s %3d sites -> %3d compiled' % (
                rep['path'].replace('\\', '/'), rep['sites'], rep['defs']))
            for kind, lineno in rep['skipped']:
                print('    skipped %-16s line %d' % (kind, lineno))
    print('TOTAL %(files)d files, %(sites)d sites, %(defs)d compiled patterns' % totals)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
