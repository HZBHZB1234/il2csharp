#!/usr/bin/env python3
"""Differential quality report: decompiled tree vs the original C# source.

A fixture with `source_url` also has its source checkout under
`fixtures/<id>/src` on this machine (local-only).  That is ground truth the
IL2CPP corpus does not otherwise have: for every source method that survives
compilation under the same name and arity, we can ask whether the lifted body
still *does the same thing* -- calls the same methods, touches the same
members, keeps the same statement shape.

The report is intentionally conservative.  It never claims equivalence; it
ranks the methods where the lifted body disagrees most with the source, so a
human can read a small list instead of 100k bodies.  Async/iterator methods,
lambdas/local functions and `[Conditional]` methods are excluded: the C#
compiler rewrites them into state machines/display classes, or removes the
body from the build, so the source body is not the body IL2CPP compiled.
Comments are stripped before sequences are counted, and an output body that
contains an inlined async/iterator state machine is excluded too (IL2CPP/MSVC
inlines small wrappers, so a sync source method can map to a rewritten body).

Usage:
    python tools/source_compare.py --fixture unitask --label src1
    python tools/source_compare.py --fixture survivors-roguelike-kit \
        --label src1 --show 20 --report /tmp/survivors-quality.json

`--source` may be repeated; the default is `fixtures/<id>/src`.  Directories
named Editor/Tests/Samples/Benchmarks and generated/object folders are
skipped.  The report is written next to the tree as
`quality_report.json` unless `--report` is given.
"""
import argparse
import collections
import difflib
import json
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, 'tools'))

TYPE_NODES = {
    'class_declaration', 'struct_declaration', 'interface_declaration',
    'record_declaration', 'enum_declaration',
}
SKIP_DIRS = {
    'editor', 'tests', 'test', 'samples', 'samples~', 'benchmarks',
    'benchmark', 'obj', 'library', 'temp', 'logs', 'packages', '.git',
}


def _is_test_dir(name):
    """Project test folders (`NetCoreTests`, `Foo.Tests`) are not built."""
    n = name.casefold()
    return n.endswith(('test', 'tests', '_test', '_tests')) \
        or n.startswith(('test_', 'tests_'))
CALL_KEYWORDS = {
    'if', 'for', 'foreach', 'while', 'switch', 'catch', 'using', 'lock',
    'fixed', 'typeof', 'nameof', 'sizeof', 'default', 'checked',
    'unchecked', 'base', 'this', 'return', 'new', 'delegate', 'stackalloc',
    'when', 'in', 'out', 'ref',
}
OPERATOR_NAMES = {
    '+': 'op_Addition', '-': 'op_Subtraction', '*': 'op_Multiply',
    '/': 'op_Division', '%': 'op_Modulus', '&': 'op_BitwiseAnd',
    '|': 'op_BitwiseOr', '^': 'op_ExclusiveOr', '<<': 'op_LeftShift',
    '>>': 'op_RightShift', '==': 'op_Equality', '!=': 'op_Inequality',
    '<': 'op_LessThan', '>': 'op_GreaterThan', '<=': 'op_LessThanOrEqual',
    '>=': 'op_GreaterThanOrEqual', '!': 'op_LogicalNot',
    '~': 'op_OnesComplement', '++': 'op_Increment', '--': 'op_Decrement',
    'true': 'op_True', 'false': 'op_False',
}
# decompiler tells; each is a count, not a verdict
TELL_PATTERNS = {
    'unknown': re.compile(r'\bunknown\b'),
    'sub_call': re.compile(r'\bsub_[0-9A-Fa-f]+\b'),
    'data_name': re.compile(r'\bdata_[0-9A-Fa-f]+\b'),
    'byte_ptr': re.compile(r'\(byte\*\)'),
    'obj_temp': re.compile(r'\bobj\d+\b'),
    'ret_temp': re.compile(r'\b__ret\b'),
    'shared_stub': re.compile(r'__SharedBodyStubs|shared body'),
    'typeof_index': re.compile(r'\(\(byte\*\)typeof\('),
    'sret_store': re.compile(r'\(\(byte\*\)&'),
    'qword': re.compile(r'\bqword_'),
}
# An async/iterator state machine in the OUTPUT whose source method was not
# async: IL2CPP/MSVC inlined the async callee into a sync wrapper, so the
# outer method and the source body are no longer the same method.  The
# state-machine class name is the reliable tell.
INLINED_STATE_MACHINE_RX = re.compile(
    r'(?:<[A-Za-z_]\w*>|_[A-Za-z_]\w*_)d__\d+'
    r'|\bAsync(?:UniTask|Task|Void|ValueTask)MethodBuilder\b')


def _ts():
    from tree_sitter import Language, Parser
    import tree_sitter_c_sharp
    return Parser(Language(tree_sitter_c_sharp.language()))


def _text(node):
    return node.text.decode('utf-8', 'replace') if node is not None else ''


def _child(node, field):
    return node.child_by_field_name(field)


def _code_text(node):
    """Node text with comment nodes removed.

    The report compares call/member *sequences*.  A comment mentioning
    `Foo()` is not a call, and a method whose whole source body is
    commented out compiles to an empty body.  Dropping comments here keeps
    the source side honest without changing the output side's spelling.
    """
    if node is None:
        return ''
    data = node.text
    cuts = []
    stack = [node]
    while stack:
        cur = stack.pop()
        if cur.type in ('comment', 'documentation_comment'):
            cuts.append((cur.start_byte - node.start_byte,
                         cur.end_byte - node.start_byte))
        else:
            stack.extend(cur.named_children)
    if not cuts:
        return data.decode('utf-8', 'replace')
    cuts.sort()
    parts, pos = [], 0
    for start, end in cuts:
        if start > pos:
            parts.append(data[pos:start])
        pos = max(pos, end)
    if pos < len(data):
        parts.append(data[pos:])
    return b''.join(parts).decode('utf-8', 'replace')


def _normalize_type(name):
    return re.sub(r'`\d+', '', name.replace('/', '.'))


def _join(ns, name):
    if not name:
        return ns
    return (ns + '.' if ns else '') + name


def _body_has_code(text):
    """False for `{}`, `{ /* gone */ }`, whitespace and stray semicolons."""
    return bool(re.sub(r'[{}\s;]', '', text))


def _strip_expr(text):
    text = text.strip()
    if text.startswith('=>'):
        text = text[2:]
    return text


class Method:
    __slots__ = ('type_full', 'name', 'arity', 'params', 'body', 'file',
                 'line', 'transformed', 'kind', 'owner_tparams', 'tparams',
                 'returns', 'param_types', 'param_mods', 'where', 'is_static',
                 'ret_mod')

    def __init__(self, type_full, name, params, body, file, line,
                 transformed=False, kind='method', owner_tparams=(),
                 tparams=(), returns='', param_types=(), param_mods=(),
                 where=None, is_static=False, ret_mod=''):
        self.type_full = type_full
        self.name = name
        self.arity = len(params)
        self.params = params
        self.body = body
        self.file = file
        self.line = line
        self.transformed = transformed
        self.kind = kind
        # declaration surface (round 7): what a stub still proves.  Emitted
        # for every method so the SAME extraction serves both sides of the
        # comparison -- a generic-stub pair is only scored when these agree
        # structurally, and the declaration axis is the only axis a bodyless
        # pair can contribute to.
        self.owner_tparams = tuple(owner_tparams)
        self.tparams = tuple(tparams)
        self.returns = returns
        self.param_types = tuple(param_types)
        self.param_mods = tuple(param_mods)
        self.where = dict(where or {})
        self.is_static = bool(is_static)
        # `ref` / `ref readonly` return: a declaration fact the SCORE sees,
        # never part of the type-identity key (see RET_MOD_RX).
        self.ret_mod = ret_mod or ''

    @property
    def is_generic(self):
        return bool(self.tparams or self.owner_tparams)

    @property
    def is_stub(self):
        return STUB_MARKER in self.body


STUB_MARKER = 'Method body was not recovered'
# Parameter modifiers that are *modifiers*, not part of the type.  `this` and
# `params` are exactly what round 6 recovered from custom attributes, so they
# are the ones a declaration score must be able to see.
PARAM_MODS = ('this', 'params', 'ref', 'out', 'in', 'scoped', 'readonly')
# Same type, two spellings: `Boolean`/`bool` etc.  The emitter prints whichever
# the metadata row says (`UniTask<Boolean>`), the source may write either, and
# a generic ARGUMENT is where this shows up.  Canonicalizing to the C# keyword
# is a spelling equivalence -- namespaces are already dropped by the shape, so
# `System.Boolean` and `bool` land on the same token.
_CLR_ALIAS = {
    'Boolean': 'bool', 'Byte': 'byte', 'SByte': 'sbyte', 'Char': 'char',
    'Decimal': 'decimal', 'Double': 'double', 'Single': 'float',
    'Int16': 'short', 'UInt16': 'ushort', 'Int32': 'int', 'UInt32': 'uint',
    'Int64': 'long', 'UInt64': 'ulong', 'Object': 'object',
    'String': 'string', 'Void': 'void',
}
# `ref`/`readonly` return modifiers are a DECLARATION fact (scored), not part
# of the type identity: the emitter prints `WaitUntilPromise<T>` where the
# source wrote `ref WaitUntilPromise<T>`, and a ref-return signature is a
# different signature -- so it is measured, not used to reject the pair.
RET_MOD_RX = re.compile(r'^((?:ref\s+readonly|readonly\s+ref|ref|scoped\s+ref)'
                        r'\s+)(?=\S)')



def _tparam_names(node):
    """Declared type-parameter names of a `type_parameter_list` node."""
    if node is None:
        return []
    names = []
    for ch in node.named_children:
        if ch.type == 'type_parameter':
            nm = _child(ch, 'name')
            names.append(_text(nm) or _text(ch).strip())
    if not names:
        names = [t.strip() for t in
                 re.split(r',', _text(node).strip().strip('<>')) if t.strip()]
    return names


def _where_constraints(text):
    """{type-param name: tuple(sorted constraint simple names)} per clause.

    Takes the declaration HEAD text (not a node): tree-sitter-c-sharp spells a
    constraint clause as a `where` keyword plus a constraint node, and a plain
    text scan over the head is both simpler and safer than walking children --
    it cannot pick up a nested local function's constraints.
    """
    out = {}
    for m in re.finditer(r'\bwhere\s+([A-Za-z_]\w*)\s*:\s*([^{;=]+)', text or ''):
        name = m.group(1)
        items = [x.strip() for x in m.group(2).split(',')]
        cons = []
        for it in items:
            if not it:
                continue
            if it in ('class', 'struct', 'notnull', 'unmanaged', 'default'):
                cons.append(it)
            elif it.startswith('new'):
                cons.append('new')
            else:
                cons.append(_simple_name(it))
        out.setdefault(name, tuple(sorted(cons)))
    return out


def _type_params_of(node):
    """(method type-parameter names, where map) of a member declaration.

    The `where` scan is restricted to the declaration HEAD (text before the
    body): a local function inside the body can carry its own `where` clause,
    and that is not this member's constraint set.
    """
    head = _text(node).split('{', 1)[0] if node is not None else ''
    return (_tparam_names(_child(node, 'type_parameters')) if node is not None
            else [], _where_constraints(head))


def _simple_name(text):
    """Last dotted identifier of a type reference, arity/namespace stripped."""
    t = re.sub(r'\s+', ' ', (text or '').strip())
    t = t.replace('global::', '')
    t = t.split('<', 1)[0]
    return t.rsplit('.', 1)[-1].strip()


def _last_segment(text):
    """(final type segment, qualifier prefix) split outside generic brackets.

    `Cysharp.Threading.Tasks.UniTask<T>.Awaiter` -> `Awaiter` with the whole
    qualified owner dropped: a nested type's identity inside one (type, name,
    arity) group is its own segment, and the source spells the same type bare
    (`Awaiter`) while the emitter spells the full path.
    """
    depth = 0
    cut = 0
    for i, ch in enumerate(text):
        if ch in '<([{':
            depth += 1
        elif ch in '>)]}':
            depth -= 1
        elif ch == '.' and depth == 0:
            cut = i + 1
    return text[cut:].strip(), text[:cut].rstrip('. ').strip()


def _type_shape(text, tmap):
    """Canonical nested shape of one type reference.

    `tmap` maps a declared type-parameter NAME to a marker (`@0` for the
    declaring type's parameters, `!0` for the method's own).  The shape keeps
    the outermost simple name, the generic arguments (recursively), and the
    array/pointer/nullable suffixes, and it deliberately drops namespaces --
    the source uses `using` shorthand while the emitter fully qualifies, and
    that spelling difference is not an identity question.  A NULLABLE marker
    distinguishes a struct's `T?` from a reference type's `T?` only by
    spelling, so it is kept verbatim.
    """
    s = re.sub(r'\s+', ' ', (text or '').strip())
    s = s.replace('global::', '')
    while s.startswith('(') and s.endswith(')') and _balanced(s[1:-1]):
        inner = s[1:-1].strip()
        if not inner:
            break
        # A C# tuple and `ValueTuple<...>` are the same type: the emitter
        # writes the `ValueTuple` spelling where the source used `(A, B)`, and
        # the element names (`(bool IsCanceled, T Result)`) are not part of
        # the type identity.  C# also flattens tuples of eight or more
        # elements into `ValueTuple<..., ValueTuple<rest>>`, so a LAST
        # `ValueTuple` argument is spliced back: `(T1..T8)` and
        # `ValueTuple<T1..T7, ValueTuple<T8>>` are the same type.  Both are
        # spelling equivalences, not guesses.
        parts = _split_args(inner)
        if len(parts) < 2:
            break
        shapes = [_tuple_elem_shape(p, tmap) for p in parts]
        return _flatten_rest_tuple(('ValueTuple', tuple(shapes), ()))
    if s.startswith('(') or '=>' in s or '*' in s and '<' not in s and '.' not in s:
        return ('raw', _tp_subst(s, tmap))
    seg, _qualifier = _last_segment(s)
    if seg:
        s = seg
    suffix = []
    while True:
        if s.endswith('?'):
            suffix.append('?'); s = s[:-1].rstrip()
        elif s.endswith('*'):
            suffix.append('*'); s = s[:-1].rstrip()
        elif s.endswith(']'):
            i = s.rfind('[')
            if i < 0:
                break
            suffix.append('[]' if s[i:] == '[]' else s[i:])
            s = s[:i].rstrip()
        else:
            break
    args = ()
    base = s
    if s.endswith('>'):
        depth = 0
        for i in range(len(s) - 1, -1, -1):
            if s[i] == '>':
                depth += 1
            elif s[i] == '<':
                depth -= 1
                if depth == 0:
                    base = s[:i].strip()
                    inner = s[i + 1:-1]
                    args = tuple(_type_shape(a, tmap)
                                 for a in _split_args(inner))
                    break
    name = _simple_name(base)
    name = _CLR_ALIAS.get(name, name)
    if base.strip() in tmap:
        name = tmap[base.strip()]
    elif re.fullmatch(r'[A-Za-z_]\w*', name or '') and name in tmap:
        name = tmap[name]
    else:
        name = re.sub(r'`\d+', '', name)
    return _flatten_rest_tuple((name, args, tuple(reversed(suffix))))


def _flatten_rest_tuple(shape):
    """Splice C#'s 8+-element tuple encoding: `ValueTuple<..., ValueTuple<R>>`.

    A tuple literal of eight or more elements compiles to a `ValueTuple` whose
    last argument is the rest tuple, so `(T1..T8)` and
    `ValueTuple<T1..T7, ValueTuple<T8>>` are the SAME type.  Only a LAST
    `ValueTuple` argument is spliced, which is exactly where the compiler puts
    the rest; an element that is itself a tuple anywhere else is left alone.
    """
    if not isinstance(shape, tuple) or len(shape) != 3 or shape[0] != 'ValueTuple' \
            or shape[2] or not shape[1]:
        return shape
    last = shape[1][-1]
    if (isinstance(last, tuple) and len(last) == 3
            and last[0] == 'ValueTuple' and not last[2]):
        return ('ValueTuple', shape[1][:-1] + last[1], ())
    return shape


def _tuple_elem_shape(part, tmap):
    """Shape of one tuple element, dropping its optional element name."""
    t = part.strip()
    m = re.match(r'^(.*?)\s+([A-Za-z_]\w*)$', t)
    if m and ('<' in m.group(1) or m.group(1) in tmap
              or re.fullmatch(r'[\w.\[\]<>?,* ]+', m.group(1))):
        t = m.group(1).strip()
    return _type_shape(t, tmap)


def _balanced(s):
    depth = 0
    for ch in s:
        if ch in '(<[':
            depth += 1
        elif ch in ')>]':
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _split_args(inner):
    out, depth, cur = [], 0, []
    for ch in inner:
        if ch in '<([{':
            depth += 1
        elif ch in '>)]}':
            depth -= 1
        if ch == ',' and depth == 0:
            out.append(''.join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        out.append(''.join(cur))
    return [x.strip() for x in out if x.strip()]


def _tp_subst(text, tmap):
    for name, marker in tmap.items():
        text = re.sub(r'\b%s\b' % re.escape(name), marker, text)
    return text


def declaration_key(m):
    """The identity proof of a declaration, or None when unprovable.

    `(owner generic arity, method generic arity, staticness, return shape,
    parameter shapes)`.  Type parameters are positional markers, so this
    proves the DECLARATION agrees structurally -- the same generic
    parameters in the same argument positions -- while tolerating the
    namespace/`using` spelling differences between source and output.
    Return/parameter shapes include their array/pointer/nullable suffixes.
    """
    if m.kind in ('ctor', 'dtor') and not m.returns:
        ret = None
    else:
        ret = m.returns
    tmap = {}
    for i, name in enumerate(m.owner_tparams):
        tmap[name] = '@%d' % i
    for i, name in enumerate(m.tparams):
        tmap[name] = '!%d' % i
    try:
        shapes = tuple(_type_shape(t, tmap) for t in m.param_types)
        rshape = _type_shape(ret, tmap) if ret else None
    except Exception:
        return None
    return (len(m.owner_tparams), len(m.tparams), bool(m.is_static),
            rshape, shapes)


def declaration_sequence(m):
    """Declaration-surface token sequence: what a stub can still be scored on.

    Tokens are the declaration's own facts, spelled the way the reader sees
    them: generic arity, the declared type parameters' positions, each
    parameter's modifier (`this`/`params`/`ref`/`out`/`in`) and its type
    (simple name + arguments + suffix, namespaces dropped), the `where`
    constraints, and the return type.  This is the axis the round-6
    declaration work (`this`, `params`, open-generic `typeof`, instantiated
    declarations) moves, so a proven generic-stub pair contributes here and
    to NOTHING else -- it has no body to contribute to call/member/shape.
    """
    tmap = {}
    for i, name in enumerate(m.owner_tparams):
        tmap[name] = '@%d' % i
    for i, name in enumerate(m.tparams):
        tmap[name] = '!%d' % i
    seq = ['#tp%d' % len(m.tparams), '#owner_tp%d' % len(m.owner_tparams),
           '#static' if m.is_static else '#instance']
    if m.returns or m.ret_mod:
        seq.append('#ret')
        if m.ret_mod:
            seq.append('#' + m.ret_mod.replace(' ', '_'))
        if m.returns:
            seq.extend(_shape_tokens(_type_shape(m.returns, tmap)))
    for i, t in enumerate(m.param_types):
        seq.append('#p%d' % i)
        mod = m.param_mods[i] if i < len(m.param_mods) else ''
        seq.append('#' + (mod or 'plain'))
        seq.extend(_shape_tokens(_type_shape(t, tmap)))
    for name in sorted(m.where):
        cons = m.where[name]
        marker = tmap.get(name, name)
        seq.append('#where' + marker)
        for c in cons:
            seq.append('#cons:' + c)
    return seq


def _shape_tokens(shape):
    if shape is None:
        return []
    out = []
    stack = [shape]
    while stack:
        cur = stack.pop()
        if isinstance(cur, tuple) and len(cur) == 3 and isinstance(cur[0], str) \
                and isinstance(cur[2], tuple):
            name, args, suffix = cur
            out.append(name)
            out.extend(suffix)
            for a in reversed(args):
                stack.append(a)
        elif isinstance(cur, tuple) and len(cur) == 2 and cur[0] == 'raw':
            out.append(cur[1])
        else:
            out.append(str(cur))
    return out


def _param_detail(node):
    """Per-parameter (type text, modifier) plus names, for one declaration.

    Handles BOTH shapes tree-sitter-c-sharp produces: a `parameter` node
    (modifier/type/name) and the bare `array_type` + `identifier` pair that
    `params T[] xs` parses into.  This is the DECLARATION surface only; the
    pairing arity keeps using `_param_info` unchanged, because arity is the
    pairing key and perturbing it would move the already-scored subset.
    """
    names, types, mods = [], [], []
    params = _child(node, 'parameters') if node.type != 'parameter_list' else node
    if params is None:
        for ch in node.children:
            if ch.type == 'parameter_list':
                params = ch
                break
    if params is None:
        return names, types, mods
    for p in params.named_children:
        if p.type == 'parameter' or p.type == 'this_parameter':
            n = _child(p, 'name')
            t = _child(p, 'type')
            names.append(_text(n))
            types.append(re.sub(r'\s+', ' ', _text(t)).strip())
            mod = 'this' if p.type == 'this_parameter' else ''
            for ch in p.children:
                if ch.type in ('modifier', 'parameter_modifier'):
                    word = _text(ch).strip()
                    if word in PARAM_MODS:
                        mod = word
            if re.search(r'=[^=]', _text(p)):
                mod = (mod + '+default') if mod else 'default'
            mods.append(mod)
        elif p.type in ('array_type', 'identifier'):
            # `params T[] xs` -> array_type(type) + identifier(name)
            names.append(_text(p) if p.type == 'identifier' else '')
            types.append(re.sub(r'\s+', ' ', _text(p)).strip()
                         if p.type == 'array_type' else '')
            mods.append('params' if p.type == 'array_type' else '')
    # merge the params pair: name comes from the identifier that follows
    merged_n, merged_t, merged_m = [], [], []
    for nm, ty, md in zip(names, types, mods):
        if ty == '' and nm and merged_n and merged_m[-1] == 'params':
            merged_n[-1] = nm
            continue
        merged_n.append(nm)
        merged_t.append(ty)
        merged_m.append(md)
    return merged_n, merged_t, merged_m


def _param_info(node):
    """(names, type texts) of a parameter list node.

    UNCHANGED on purpose: `len(names)` is the pairing arity, i.e. part of the
    metric's keys, so this stays exactly as the recorded baseline measured it.
    """
    names, types = [], []
    params = _child(node, 'parameters') if node.type != 'parameter_list' else node
    if params is None:
        for ch in node.children:
            if ch.type == 'parameter_list':
                params = ch
                break
    if params is None:
        return names, types
    for p in params.named_children:
        if p.type not in ('parameter', 'this_parameter'):
            continue
        n = _child(p, 'name')
        t = _child(p, 'type')
        names.append(_text(n))
        types.append(re.sub(r'\s+', ' ', _text(t)).strip())
    return names, types



def _is_async(node):
    stack = [node]
    while stack:
        cur = stack.pop()
        if cur.type == 'modifier' and _text(cur).strip() == 'async':
            return True
        stack.extend(cur.named_children)
    return False


def _is_iterator(node):
    stack = [node]
    while stack:
        cur = stack.pop()
        if cur.type == 'yield_statement':
            return True
        stack.extend(cur.named_children)
    return False


def _has_attribute(decl, simple_name):
    """True when the declaration carries `[Conditional(...)]` (or `X.Y`)."""
    for ch in decl.named_children:
        if ch.type != 'attribute_list':
            continue
        stack = [ch]
        while stack:
            cur = stack.pop()
            if cur.type == 'attribute':
                name = _text(_child(cur, 'name'))
                if name.split('.')[-1] == simple_name:
                    return True
            stack.extend(cur.named_children)
    return False


def _has_lambda_or_local_function(node):
    """Compiler-rewritten bodies: closure classes / local functions.

    A lambda body becomes a method on a display class and a local function
    becomes its own MethodDef, so the outer source body and the lifted body
    are not the same method.  Excluding these is the same conservative rule
    already used for async/iterator methods.
    """
    stack = [node]
    while stack:
        cur = stack.pop()
        if cur.type in ('lambda_expression', 'anonymous_method_expression',
                        'local_function_statement'):
            return True
        stack.extend(cur.named_children)
    return False


def _decl_surface(decl, kind, owner_tparams):
    """The declaration facts both sides expose (see `declaration_key`).

    The return shape is the strongest proof material a bodyless pair has, so
    it is taken from wherever the grammar puts it: `returns` on methods, the
    declared `type` on a property/indexer/event accessor (its accessor node
    carries no return type of its own) and on a conversion operator.
    """
    tparams, where = _type_params_of(decl) if decl is not None else ([], {})
    _names, ptypes, pmods = _param_detail(decl) if decl is not None else ([], [], [])
    ret = ''
    ret_mod = ''
    if decl is not None and kind not in ('ctor', 'dtor'):
        ret = re.sub(r'\s+', ' ', _text(_child(decl, 'returns'))).strip()
        if not ret and kind in ('get', 'set', 'add', 'remove', 'operator'):
            ret = re.sub(r'\s+', ' ', _text(_child(decl, 'type'))).strip()
    m = RET_MOD_RX.match(ret)
    if m:
        ret_mod = 'ref' if 'readonly' not in m.group(1) else 'ref readonly'
        ret = ret[m.end():].strip()
    head = _text(decl).split('{', 1)[0] if decl is not None else ''
    stat = bool(re.search(r'\bstatic\b', head))
    return dict(owner_tparams=owner_tparams, tparams=tparams, returns=ret,
                param_types=ptypes, param_mods=pmods, where=where,
                is_static=stat, ret_mod=ret_mod)


def _add_method(idx, type_full, name, decl, node, file, kind='method',
                owner_tparams=()):
    body = _child(node, 'body')
    if body is None:
        return
    params, _types = _param_info(decl)
    body_text = _code_text(body)
    if node.type in ('property_declaration', 'indexer_declaration',
                     'event_declaration'):
        body_text = _strip_expr(body_text)
    transformed = (_is_async(node) or _is_iterator(node)
                   or _has_attribute(decl, 'Conditional')
                   or _has_lambda_or_local_function(body))
    idx.setdefault(type_full, {}).setdefault(
        (name, len(params)), []).append(
        Method(type_full, name, params, body_text, file,
               node.start_point[0] + 1, transformed, kind,
               **_decl_surface(decl, kind, owner_tparams)))


def _collect_accessors(idx, type_full, node, file, owner_tparams=()):
    """Property/indexer/event accessors, named the metadata way."""
    name = _text(_child(node, 'name'))
    if node.type == 'indexer_declaration':
        name = 'Item'
    if not name:
        return
    params, _types = _param_info(node)
    acc = _child(node, 'accessors')
    if acc is None:
        acc = next((ch for ch in node.children
                    if ch.type == 'accessor_list'), None)
    if acc is not None:
        for a in acc.named_children:
            if a.type != 'accessor_declaration':
                continue
            head = _text(a).lstrip()
            hit = re.match(r'(get|set|add|remove)\b', head)
            if hit is None:
                continue
            prefix = hit.group(1) + '_'
            body = _child(a, 'body')
            if body is None:
                continue
            idx.setdefault(type_full, {}).setdefault(
                (prefix + name, len(params)), []).append(
                Method(type_full, prefix + name, params, _code_text(body), file,
                       a.start_point[0] + 1,
                       _has_lambda_or_local_function(body), hit.group(1),
                       **_decl_surface(node, hit.group(1), owner_tparams)))
        return
    # expression-bodied property: the arrow is the getter
    body = _child(node, 'value')
    if body is not None and node.type == 'property_declaration':
        idx.setdefault(type_full, {}).setdefault(
            ('get_' + name, len(params)), []).append(
            Method(type_full, 'get_' + name, params,
                   _strip_expr(_code_text(body)), file,
                   node.start_point[0] + 1,
                   _has_lambda_or_local_function(body), 'get',
                   **_decl_surface(node, 'get', owner_tparams)))


def _type_decl_tparams(node):
    """Declared type parameters of a type declaration node.

    tree-sitter-c-sharp exposes `type_parameters` as a FIELD on method
    declarations but as a plain `type_parameter_list` child on
    class/struct/interface/record declarations, so both spellings are read.
    """
    tps = _child(node, 'type_parameters')
    if tps is None:
        for ch in node.named_children:
            if ch.type == 'type_parameter_list':
                tps = ch
                break
    return tuple(_tparam_names(tps))


def _walk_members(idx, type_full, node, file, owner_tparams=()):
    for ch in node.named_children:
        t = ch.type
        if t == 'method_declaration':
            _add_method(idx, type_full, _text(_child(ch, 'name')), ch, ch, file,
                        owner_tparams=owner_tparams)
        elif t == 'constructor_declaration':
            _add_method(idx, type_full, '.ctor', ch, ch, file, 'ctor',
                        owner_tparams)
        elif t == 'destructor_declaration':
            _add_method(idx, type_full, 'Finalize', ch, ch, file, 'dtor',
                        owner_tparams)
        elif t in ('property_declaration', 'indexer_declaration',
                   'event_declaration'):
            _collect_accessors(idx, type_full, ch, file, owner_tparams)
        elif t == 'operator_declaration':
            head = _text(ch).split('{', 1)[0]
            m = re.search(r'\boperator\s*(\S+)', head)
            if m:
                name = OPERATOR_NAMES.get(m.group(1))
                if name:
                    _add_method(idx, type_full, name, ch, ch, file, 'operator',
                                owner_tparams)
        elif t == 'conversion_operator_declaration':
            head = _text(ch).split('{', 1)[0]
            name = 'op_Implicit' if 'implicit' in head else 'op_Explicit'
            _add_method(idx, type_full, name, ch, ch, file, 'operator',
                        owner_tparams)
        elif t in ('preproc_if', 'preproc_else', 'preproc_elif'):
            _walk_members(idx, type_full, ch, file)


def _walk_types(idx, node, ns, outer, file, inherited_tp=()):
    for ch in node.named_children:
        t = ch.type
        if t == 'namespace_declaration':
            ns2 = _join(ns, _text(_child(ch, 'name')))
            body = _child(ch, 'body')
            _walk_types(idx, body if body is not None else ch, ns2, '', file)
        elif t == 'file_scoped_namespace_declaration':
            ns2 = _join(ns, _text(_child(ch, 'name')))
            _walk_types(idx, ch, ns2, outer, file)
        elif t in TYPE_NODES:
            name = _text(_child(ch, 'name'))
            rel = _join(outer, name)
            full = _join(ns, rel)
            body = _child(ch, 'body')
            # A member of a generic type is a generic-shared MethodDef too
            # (IL2CPP compiles instantiations, never the open definition), so
            # the owner's own type parameters are part of the declaration
            # proof and of the declaration score.
            own_tp = _type_decl_tparams(ch)
            # A nested type INHERITS the enclosing type's parameters: the CLR
            # makes it generic over them, so every one of its members is
            # generic-shared too (IL2CPP compiles instantiations, never the
            # open definition) and its MethodDefs are ddr == 0 stubs.  A
            # nested DECLARATION may already spell the mirrored prefix (the
            # metadata/C# form does); strip the mirror so both sides count the
            # same parameters, then inherit.
            if inherited_tp and own_tp[:len(inherited_tp)] == inherited_tp:
                effective_tp = own_tp
            else:
                effective_tp = tuple(inherited_tp) + own_tp
            if body is not None:
                _walk_members(idx, full, body, file, effective_tp)
                _walk_types(idx, body, ns, rel, file, effective_tp)
        elif t in ('preproc_if', 'preproc_else', 'preproc_elif'):
            _walk_types(idx, ch, ns, outer, file)


def index_cs(root, files=None, skip_dirs=None):
    """full type name -> {(method, arity): [Method, ...]}"""
    skip = {s.casefold() for s in (skip_dirs or SKIP_DIRS)}
    parser = _ts()
    idx = {}
    if files is None:
        files = []
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns
                      if d.casefold() not in skip and not _is_test_dir(d)]
            for fn in fns:
                if fn.endswith('.cs'):
                    files.append(os.path.join(dp, fn))
    for path in files:
        try:
            with open(path, 'rb') as f:
                data = f.read()
            if data.startswith(b'\xef\xbb\xbf'):
                data = data[3:]
            tree = parser.parse(data)
            _walk_types(idx, tree.root_node, '', '', path)
        except Exception as ex:  # keep the report running over one bad file
            print('warning: %s: %s' % (path, ex), file=sys.stderr)
    return idx


def index_tree(tree_dir, image_dirs):
    files = []
    for image in image_dirs:
        base = os.path.join(tree_dir, image)
        if not os.path.isdir(base):
            continue
        for dp, _dns, fns in os.walk(base):
            for fn in fns:
                if fn.endswith('.cs') and fn not in (
                        '__SharedBodyStubs.cs', '__Addr.cs'):
                    files.append(os.path.join(dp, fn))
    return index_cs(tree_dir, files, skip_dirs=set())


def call_sequence(body):
    seq = []
    for m in re.finditer(
            r'([A-Za-z_][\w]*)\s*(?:<[^<>{};]*>)?\s*\(', body):
        name = m.group(1)
        if name in CALL_KEYWORDS:
            continue
        seq.append(name)
    return seq


def member_sequence(body):
    seq = []
    # The trailing `(?![A-Za-z0-9_])` is load-bearing. Without it the
    # `(?!\s*\()` call filter BACKTRACKS instead of rejecting: `\w*` gives
    # back one character and the lookahead then inspects that character
    # instead of the paren. `.RaiseEvent(` therefore matched as
    # `.RaiseEven`, so every call-shaped member lost its last letter and
    # `member_f1` was being measured against truncated names (unitask
    # 0.3262 with the bug vs 0.4605 without). Forcing the identifier to be
    # maximal first makes the call filter behave as written.
    for m in re.finditer(r'[?.]\s*([A-Za-z_]\w*)(?![A-Za-z0-9_])(?!\s*\()', body):
        name = m.group(1)
        if name in CALL_KEYWORDS or name.isdigit():
            continue
        seq.append(name)
    return seq


def _f1(src, out):
    if not src and not out:
        return 1.0, 1.0, 1.0
    if not src or not out:
        return 0.0, 0.0, 0.0
    a, b = collections.Counter(src), collections.Counter(out)
    inter = sum((a & b).values())
    prec = inter / len(out)
    rec = inter / len(src)
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return prec, rec, f1


def _shape(body):
    return {
        'if': len(re.findall(r'\bif\s*\(', body)),
        'for': len(re.findall(r'\bfor\s*\(', body)),
        'while': len(re.findall(r'\bwhile\s*\(', body)),
        'switch': len(re.findall(r'\bswitch\s*\(', body)),
        'try': len(re.findall(r'\btry\b', body)),
        'return': len(re.findall(r'\breturn\b', body)),
        'goto': len(re.findall(r'\bgoto\b', body)),
        'new': len(re.findall(r'\bnew\s+', body)),
    }


def _shape_cos(a, b):
    keys = sorted(set(a) | set(b))
    dot = sum(a[k] * b[k] for k in keys)
    na = sum(v * v for v in a.values()) ** 0.5
    nb = sum(v * v for v in b.values()) ** 0.5
    return dot / (na * nb) if na and nb else (1.0 if not na and not nb else 0.0)


def _pair_overloads(slist, olist):
    """Greedy pair by parameter-type similarity (exact text wins)."""
    if len(slist) == 1 and len(olist) == 1:
        return [(slist[0], olist[0])]
    scores = []
    for i, s in enumerate(slist):
        for j, o in enumerate(olist):
            a = '|'.join(s.params)
            b = '|'.join(o.params)
            scores.append((difflib.SequenceMatcher(None, a, b).ratio(), i, j))
    scores.sort(reverse=True)
    used_s, used_o, pairs = set(), set(), []
    for _score, i, j in scores:
        if i in used_s or j in used_o:
            continue
        used_s.add(i)
        used_o.add(j)
        pairs.append((slist[i], olist[j]))
    return pairs


def decl_similarity(s, o):
    """Declaration-axis (precision, recall, f1) for one proven stub pair."""
    return _f1(declaration_sequence(s), declaration_sequence(o))


def _prove_stub_pairs(src_list, out_list, note=None):
    """Prove (source generic method, decompiled stub) pairs; never guess.

    A stub is a generic-shared `MethodDef` with no native body (`addr == 0`),
    so its lifted side is a declaration and nothing else.  It may be paired
    only when the DECLARATION proves the identity on both sides:

      * the method is generic on at least one side of the scope (its own type
        parameters, or its declaring type's) -- a bodyless NON-generic method
        is a lift defect, never a population extension;
      * `declaration_key` agrees exactly: owner generic arity, method generic
        arity, staticness, the return type shape and every parameter type
        shape, with type parameters as POSITIONAL markers.  That is what
        "the instantiation is consistent with the source declaration" means
        textually: `Foo<U>(T)` cannot pair with `Foo<T>(U)`;
      * the pairing is the unique one for that key inside its (type, name,
        arity) group.  Two source methods that both fit, or two fitting
        stubs, decline -- name/arity similarity alone is never a proof.

    Returns ([(source, stub)], {reason: count}).  Counts are SOURCE-side: a
    pair is the population unit, so a stub with no candidate never inflates
    the arithmetic.
    """
    declined = collections.Counter()
    if not src_list or not out_list:
        return [], declined
    src_by_key, out_by_key = {}, {}
    for s in src_list:
        if not s.is_generic:
            declined['not_generic_stub'] += 1
            continue
        k = declaration_key(s)
        if k is None:
            declined['unprovable_declaration'] += 1
            continue
        src_by_key.setdefault(k, []).append(s)
    if not src_by_key:
        return [], declined
    for o in out_list:
        if not o.is_generic:
            continue
        k = declaration_key(o)
        if k is None:
            continue
        out_by_key.setdefault(k, []).append(o)
    pairs = []
    for k, sl in src_by_key.items():
        ol = out_by_key.get(k) or []
        if not ol:
            declined['declaration_mismatch'] += len(sl)
            if note is not None:
                note('declaration_mismatch', (sl[0], None, k))
            continue
        if len(sl) != 1 or len(ol) != 1:
            # structurally identical candidates: the proof cannot name which
            # is which, so BOTH sides stay unscored
            declined['ambiguous_identity'] += len(sl)
            if note is not None:
                note('ambiguous_identity', (sl[0], ol[0] if ol else None, k))
            continue
        pairs.append((sl[0], ol[0]))
    return pairs, declined


def _decl_row(s, o):
    cp, cr, cf1 = decl_similarity(s, o)
    return {
        'type': s.type_full,
        'method': s.name,
        'arity': s.arity,
        'file': s.file,
        'line': s.line,
        # the axes this pair can be scored on.  A bodyless pair has no
        # call/member/shape axis: it is NOT credited on those, and no
        # aggregate mixes it in.
        'scored_axes': ['declaration'],
        'body': 'stub',
        'src_generic': True,
        'owner_tparams': len(o.owner_tparams),
        'tparams': len(o.tparams),
        'decl_precision': round(cp, 4),
        'decl_recall': round(cr, 4),
        'decl_f1': round(cf1, 4),
        'src_decl': _decl_text(s),
        'out_decl': _decl_text(o),
    }


def _decline_sample(cat, item, type_full, name, arity):
    """A hand-checkable record of ONE declined stub pair: both declarations."""
    s, o, key = item
    return {
        'type': type_full, 'method': name, 'arity': arity, 'reason': cat,
        'src_decl': _decl_text(s),
        'out_decl': _decl_text(o) if o is not None else None,
        'src_key': repr(key)[:400],
        'out_key': repr(declaration_key(o))[:400] if o is not None else None,
        'src_generic': [list(s.owner_tparams), list(s.tparams)],
        'out_generic': ([list(o.owner_tparams), list(o.tparams)]
                        if o is not None else None),
    }


def _decl_text(m):
    """Compact human-checkable declaration text (what the proof compared)."""
    mods = ' '.join(m.param_mods)
    return '%s%s %s%s(%s) where %s' % (
        (m.ret_mod + ' ') if m.ret_mod else '', m.returns or 'void', m.name,
        '<%s>' % ','.join(m.tparams) if m.tparams else '',
        ', '.join('%s %s' % (t, '')
                  for t in m.param_types) if m.param_types else '',
        dict((k, list(v)) for k, v in m.where.items()) or '{}')


def compare(source_idx, tree_idx, min_calls=1, stub_declarations=True):
    rows = []
    decl_rows = []
    unmatched = collections.Counter()
    stub_declined = collections.Counter()
    samples = {}          # category -> a few (type, name, arity, file, line)
    stub_samples = collections.defaultdict(list)

    def _note(cat, item):
        bucket = samples.setdefault(cat, [])
        if len(bucket) < 400:
            bucket.append(item)

    def _note_stub(cat, item):
        bucket = stub_samples[cat]
        if len(bucket) < 60:
            bucket.append(item)
    for type_full, smeths in source_idx.items():
        omeths = tree_idx.get(_normalize_type(type_full))
        if not omeths:
            unmatched['type'] += sum(len(v) for v in smeths.values())
            continue
        for (name, arity), slist in smeths.items():
            olist = omeths.get((name, arity))
            if not olist:
                # accessor/property spellings can differ by '.'/'_'; try the
                # exact name with the other arity as a last resort
                unmatched['method'] += len(slist)
                for s in slist[:2]:
                    _note('method', [type_full, name, arity, s.file, s.line])
                continue
            stub_src = []
            for s, o in _pair_overloads(slist, olist):
                if s.transformed:
                    unmatched['transformed'] += 1
                    continue
                if not _body_has_code(s.body) or not _body_has_code(o.body):
                    unmatched['empty'] += 1
                    which = ('src' if not _body_has_code(s.body) else '') + \
                            ('out' if not _body_has_code(o.body) else '')
                    # split the side: mpty_out (the source has a body and
                    # ours does not) is the only DEFECT of the three; both
                    # empty is pairing noise and src-only is a stripped or
                    # [Conditional] body in the player build
                    unmatched['empty_' + (which or 'both')] += 1
                    _note('empty', [type_full, name, arity, s.file, s.line,
                                    which])
                    continue
                if STUB_MARKER in o.body:
                    if not stub_declarations:
                        unmatched['stub'] += 1
                        _note('stub', [type_full, name, arity, s.file, s.line])
                        continue
                    # candidate for the declaration-proved population; the
                    # proof runs over the WHOLE stub list of this group below,
                    # so the greedy pairing order cannot decide it
                    stub_src.append(s)
                    continue
                if INLINED_STATE_MACHINE_RX.search(o.body):
                    # IL2CPP inlined the async implementation into this
                    # sync wrapper; the outer body is a compiler rewrite.
                    unmatched['inlined'] += 1
                    continue
                sc, oc = call_sequence(s.body), call_sequence(o.body)
                sm, om = member_sequence(s.body), member_sequence(o.body)
                cp, cr, cf1 = _f1(sc, oc)
                mp, mr, mf1 = _f1(sm, om)
                ss, os_ = _shape(s.body), _shape(o.body)
                rows.append({
                    'type': type_full,
                    'method': name,
                    'arity': arity,
                    'file': s.file,
                    'line': s.line,
                    # is the SOURCE method generic-shared?  Reported so the
                    # non-generic subset can be quoted on its own (the
                    # population extension must not move it).
                    'src_generic': s.is_generic,
                    'src_calls': len(sc),
                    'out_calls': len(oc),
                    'call_precision': round(cp, 4),
                    'call_recall': round(cr, 4),
                    'call_f1': round(cf1, 4),
                    'member_f1': round(mf1, 4),
                    'shape_cos': round(_shape_cos(ss, os_), 4),
                    'src_shape': ss,
                    'out_shape': os_,
                    'missing_calls': sorted(
                        (collections.Counter(sc) - collections.Counter(oc)).elements())[:30],
                    'extra_calls': sorted(
                        (collections.Counter(oc) - collections.Counter(sc)).elements())[:30],
                    'tells': {k: len(rx.findall(o.body))
                              for k, rx in TELL_PATTERNS.items()
                              if rx.search(o.body)},
                })
            if stub_declarations and stub_src:
                proved, declined = _prove_stub_pairs(
                    stub_src, [o for o in olist if STUB_MARKER in o.body],
                    note=lambda cat, item: _note_stub(cat, _decline_sample(
                        cat, item, type_full, name, arity)))
                for s, o in proved:
                    decl_rows.append(_decl_row(s, o))
                for reason, n in declined.items():
                    unmatched['stub_' + reason] += n
                    stub_declined[reason] += n
    # per-construct deltas over the whole matched population: shape_cos alone
    # says HOW different, this says WHAT runs long (an `if` spray and a `goto`
    # cascade are different defects with the same cosine).
    deltas = collections.Counter()
    worst_delta = []
    for r in rows:
        ss, os_ = r['src_shape'], r['out_shape']
        for k in ss:
            d = os_.get(k, 0) - ss[k]
            if d:
                deltas['%s%+d' % (k, d)] += 1
        mag = sum(abs(os_.get(k, 0) - ss[k]) for k in ss)
        if mag:
            worst_delta.append((mag, r['type'], r['method'], r['arity'],
                                r['src_shape'], r['out_shape']))
    worst_delta.sort(key=lambda x: x[0], reverse=True)
    summary = {
        'deltas': dict(deltas.most_common(40)),
        'worst': [{'magnitude': m, 'type': t, 'method': n, 'arity': a,
                   'src_shape': s, 'out_shape': o}
                  for m, t, n, a, s, o in worst_delta[:25]],
        # round 7: the declaration-scored generic-stub population.  `rows`
        # above is the body-scored population and its aggregates are computed
        # from it alone, so extending the population here cannot move them.
        'decl_rows': decl_rows,
        'decl_unmatched': dict(stub_declined),
        'decl_samples': {k: v for k, v in stub_samples.items()},
    }
    return rows, unmatched, samples, summary


def population_summary(rows, decl_rows, unmatched):
    """Coverage arithmetic in one place, in the metric's own conventions.

    Convention (quoted with every number): a PAIR is one source method in an
    emitted type that reaches the (type, name, arity) pairing step -- the
    unitask/`source_compare` convention of docs/round6-backlog.md §1, i.e.
    source-accounted pairs, NOT decompiled rows and NOT metadata rows.

    `unmatched`'s `empty_*` keys are a SUB-SPLIT of `empty` (which side was
    empty), so they are not counted again; adding them inflated the
    denominator by 64 on unitask (4,471 vs the audit's 4,407).
    """
    body = len(rows)
    decl = len(decl_rows)
    total = body + decl + sum(
        v for k, v in unmatched.items() if not k.startswith('empty_'))
    return {
        'pairs_available': total,
        'pairs_scored_body': body,
        'pairs_scored_declaration': decl,
        'pairs_scored_total': body + decl,
        'coverage_body_only': round(body / total, 4) if total else 0.0,
        'coverage_with_declarations': round((body + decl) / total, 4)
        if total else 0.0,
        'unscored': dict(unmatched),
        'unscored_declined_stub_reasons': {
            k[5:]: v for k, v in unmatched.items() if k.startswith('stub_')},
    }


def census(tree_dir, image_dirs):
    total = collections.Counter()
    files = 0
    for image in image_dirs:
        base = os.path.join(tree_dir, image)
        if not os.path.isdir(base):
            continue
        for dp, _dns, fns in os.walk(base):
            for fn in fns:
                if not fn.endswith('.cs'):
                    continue
                files += 1
                with open(os.path.join(dp, fn), encoding='utf-8',
                          errors='replace') as f:
                    data = f.read()
                for k, rx in TELL_PATTERNS.items():
                    n = len(rx.findall(data))
                    if n:
                        total[k] += n
    return files, dict(total)


def _fmt_row(r):
    return ('%-46s %-34s n=%-2d calls=%d/%d rec=%.2f f1=%.2f '
            'mem=%.2f shape=%.2f' % (
                (r['type'] + '.' + r['method'])[:46], r['method'], r['arity'],
                r['src_calls'], r['out_calls'], r['call_recall'],
                r['call_f1'], r['member_f1'], r['shape_cos']))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--label', default=None,
                    help='tree label under out/<fixture>/; default newest')
    ap.add_argument('--tree', default=None,
                    help='explicit tree dir (overrides --label); needed when '
                         'the tree was built in a private worktree')
    ap.add_argument('--source', action='append', default=None,
                    help='source root (repeatable); default fixtures/<id>/src')
    ap.add_argument('--images', default=None,
                    help='comma-separated image dirs; default all dirs in tree')
    ap.add_argument('--report', default=None)
    ap.add_argument('--show', type=int, default=15)
    ap.add_argument('--min-calls', type=int, default=2,
                    help='ignore methods with fewer source calls in ranking')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--no-stub-declarations', action='store_true',
                    help='round-6 population only: leave generic-shared stubs '
                         'unscored (reproduces the recorded baseline)')
    args = ap.parse_args(argv)

    from fixtures import resolve
    fx = resolve(args.fixture)
    out_root = os.path.join(REPO, 'out', args.fixture)
    if args.tree:
        tree = args.tree
    elif args.label:
        tree = os.path.join(out_root, args.label)
    else:
        cands = [os.path.join(out_root, d) for d in os.listdir(out_root)] \
            if os.path.isdir(out_root) else []
        cands = [c for c in cands if os.path.isdir(c)]
        if not cands:
            raise SystemExit('no tree under %s' % out_root)
        tree = max(cands, key=os.path.getmtime)

    sources = args.source or [os.path.join(REPO, 'fixtures', args.fixture,
                                           'src')]
    sources = [s for s in sources if os.path.isdir(s)]
    if not sources:
        raise SystemExit('no source checkout (use --source)')

    if args.images:
        images = [x.strip() for x in args.images.split(',') if x.strip()]
    else:
        images = sorted(d for d in os.listdir(tree)
                        if os.path.isdir(os.path.join(tree, d))
                        and not d.startswith('_'))

    print('tree   : %s' % tree)
    print('source : %s' % ', '.join(sources))
    print('images : %s' % ', '.join(images))

    src_idx = {}
    for root in sources:
        part = index_cs(root)
        for k, v in part.items():
            dst = src_idx.setdefault(k, {})
            for key, methods in v.items():
                dst.setdefault(key, []).extend(methods)
    tree_idx = index_tree(tree, images)

    rows, unmatched, samples, shapedelta = compare(
        src_idx, tree_idx,
        stub_declarations=not args.no_stub_declarations)
    decl_rows = shapedelta.pop('decl_rows', [])
    decl_unmatched = shapedelta.pop('decl_unmatched', {})
    decl_samples = shapedelta.pop('decl_samples', {})
    files, tells = census(tree, images)

    def _avg(key, src=None):
        src = rows if src is None else src
        return round(sum(r[key] for r in src) / len(src), 4) if src else 0.0

    ranked = sorted(
        (r for r in rows if r['src_calls'] >= args.min_calls),
        key=lambda r: (r['call_recall'], r['call_f1'], r['member_f1'],
                       r['shape_cos']))
    population = population_summary(rows, decl_rows, unmatched)
    report = {
        'fixture': args.fixture,
        'tree': tree,
        'sources': sources,
        'images': images,
        'source_types': len(src_idx),
        'tree_types': len(tree_idx),
        'matched_methods': len(rows),
        'unmatched': dict(unmatched),
        'unmatched_samples': samples,
        'shape_deltas': shapedelta,
        'averages': {k: _avg(k) for k in (
            'call_precision', 'call_recall', 'call_f1', 'member_f1',
            'shape_cos')},
        'methods_with_full_call_recall': sum(
            1 for r in rows if r['call_recall'] >= 0.999),
        'methods_with_zero_call_recall': sum(
            1 for r in rows if r['call_recall'] <= 0.001),
        # --- round 7: the declaration-scored generic-stub population ------
        # Its rows are NOT in `averages`/`matched_methods` above and never
        # enter them: a bodyless pair has no call/member/shape axis, so
        # crediting one there would either flatter (1.0) or punish (0.0) the
        # decompiler for a body that does not exist.  The declaration axis is
        # what it can prove, and it is reported on its own.
        'declaration_population': {
            **population,
            'declaration_averages': {
                'decl_precision': _avg('decl_precision', decl_rows),
                'decl_recall': _avg('decl_recall', decl_rows),
                'decl_f1': _avg('decl_f1', decl_rows),
            },
            'declaration_full_matches': sum(
                1 for r in decl_rows if r['decl_f1'] >= 0.999),
            'declined': decl_unmatched,
            'declined_samples': decl_samples,
            'pairing_proof': (
                'declaration_key equality (owner generic arity, method generic '
                'arity, staticness, return shape, every parameter type shape, '
                'type parameters positional) + unique 1:1 candidate in the '
                '(type, name, arity) group; no name/arity similarity is used'),
            'convention': (
                'pair = one source method in an emitted type that reaches the '
                '(type, name, arity) pairing step (docs/round6-backlog.md §1, '
                'source-accounted)'),
        },
        'declaration_rows': decl_rows[:600],
        'files': files,
        'tells': tells,
        'worst': ranked[:200],
    }
    if args.report:
        path = args.report
    else:
        path = os.path.join(tree, 'quality_report.json')
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(report, f, indent=1, ensure_ascii=False)

    if args.json:
        print(json.dumps({k: v for k, v in report.items() if k != 'worst'},
                         indent=1))
    else:
        print('types  : source=%d tree=%d' %
              (len(src_idx), len(tree_idx)))
        print('methods: matched=%d  unmatched=%s' %
              (len(rows), dict(unmatched)))
        print('averages: ' + '  '.join(
            '%s=%.3f' % (k, v) for k, v in report['averages'].items()))
        dp = report['declaration_population']
        print('population: scored=%d/%d (%.1f%%)  body=%d  declaration=%d  '
              'declared_stub_declines=%s' % (
                  dp['pairs_scored_total'], dp['pairs_available'],
                  100.0 * dp['coverage_with_declarations'],
                  dp['pairs_scored_body'], dp['pairs_scored_declaration'],
                  dp['unscored_declined_stub_reasons']))
        if decl_rows:
            print('declaration axis: decl_f1=%.3f  full=%d/%d  '
                  '(bodyless pairs; NOT in the averages above)' % (
                      dp['declaration_averages']['decl_f1'],
                      dp['declaration_full_matches'], len(decl_rows)))
        print('full call recall: %d/%d (%.1f%%)  zero: %d' % (
            report['methods_with_full_call_recall'], len(rows),
            100.0 * report['methods_with_full_call_recall'] / max(1, len(rows)),
            report['methods_with_zero_call_recall']))
        print('census : %d files  %s' % (files, tells))
        print('\nworst (source calls >= %d):' % args.min_calls)
        for r in ranked[:args.show]:
            print('  ' + _fmt_row(r))
            if r['missing_calls']:
                print('      missing: %s' % ', '.join(r['missing_calls']))
            if r['tells']:
                print('      tells  : %s' % r['tells'])
        print('\nreport: %s' % path)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
