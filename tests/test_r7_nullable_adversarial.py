"""Adversarial audit of the `Nullable<T>` -> `T?` spelling (review of t40).

One rule at one choke point: `Il2Cpp._generic_inst_name` calls
`_nullable_inst_name`, which returns `X?` only for `System.Nullable`1` with
exactly one CLOSED VALUE-TYPE argument, non-byref, whose rendered argument does
not already end in `?` / `*` / `]`.  Everything else keeps today's
`Nullable<X>` byte-identically.

Why this is worth attacking rather than believing:

  * `T?` means a nullable REFERENCE type under C# 8 when `T` is unconstrained,
    so spelling it for an open parameter would change MEANING, not just style;
  * `Nullable<Nullable<int>>` and a pointer to a nullable are illegal in C#, so
    a suffix-blind rule could emit uncompilable text;
  * the value of the fix rests entirely on the claim that a DECLARATION and a
    generic ARGUMENT cannot disagree, because both render through
    `Il2Cpp.type_name`.  That claim is what makes the spelling safe, so it is
    tested directly (same function, both positions) and its escape hatches are
    checked (no module hard-codes the spelling; `typeof(...)` cannot reach the
    rule's output as a bare name).

Fixture tests need a registered fixture; the portable ones drive the rule
through a stub that only answers the questions the rule asks.
"""
import os
import re
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

SZARRAY = 0x1D
GENERICINST = 0x15
VAR = 0x13
MVAR = 0x1E
CLASS = 0x12
OBJECT = 0x1C
STRING = 0x0E
BYREF = 1 << 29


def _load(fixture='unitask'):
    sys.path.insert(0, os.path.join(_ROOT, 'tools'))
    from corpus_common import load as _load_it
    from fixtures import resolve
    fx = resolve(fixture)
    return _load_it(_ROOT, str(fx.metadata), str(fx.binary))


class _Rig:
    def __init__(self, fixture='unitask'):
        self.il = il = _load(fixture)
        self.meta = il.meta
        self.te = il._type_enum
        self.nullable = next((i for i, td in enumerate(self.meta.typedefs)
                              if td.name == 'Nullable`1'
                              and td.namespace == 'System'), None)

    def inst_ptr(self, t):
        import struct
        o = self.il.bin.va2off(t[0])
        return struct.unpack('<Q', self.il.bin.d[o + 8:o + 16])[0]

    def args_of(self, t):
        return self.il._nullable_arg_tuples(self.inst_ptr(t))

    def nullable_rows(self):
        return [t for t in self.il.types
                if t is not None and self.te(t) == GENERICINST
                and self.il.td_of_ty(t) == self.nullable]

    def closed_rows(self):
        out = []
        for t in self.nullable_rows():
            a = self.args_of(t)
            if a and len(a) == 1 and self.il._is_value_type_ty(a[0]):
                out.append((t, a[0]))
        return out

    def open_rows(self):
        out = []
        for t in self.nullable_rows():
            a = self.args_of(t)
            if a and len(a) == 1 and self.te(a[0]) in (VAR, MVAR):
                out.append((t, a[0]))
        return out

    def rule(self, args):
        return self.il._nullable_inst_name(self.nullable, args, 0)


@pytest.fixture(scope='module')
def rig():
    try:
        return _Rig('unitask')
    except Exception as exc:
        pytest.skip('unitask fixture unavailable: %r' % (exc,))


# ------------------------------------------------- 1. the open-parameter case


@pytest.mark.game
def test_an_open_parameter_keeps_the_old_spelling(rig):
    rows = rig.open_rows()
    assert len(rows) == 3, [rig.il.type_name(t) for t, _a in rows]
    for t, a in rows:
        # the tree keeps `Nullable<T>` -- `T?` would say nullable REFERENCE
        assert rig.il.type_name(t) == 'System.Nullable<T>'
        assert rig.rule([a]) is None
        assert rig.te(a) in (VAR, MVAR)


@pytest.mark.game
def test_the_open_decline_survives_a_struct_constraint(rig):
    """`where T : struct` would make `T?` legal -- the rule declines anyway.

    That is a documented conservative MISS (correct but non-idiomatic text),
    not a wrong spelling, and it must not silently start emitting `T?` for an
    unconstrained parameter.
    """
    rows = rig.open_rows()
    assert rows
    constrained = 0
    for t, a in rows:
        gp = a[0]
        row = rig.meta.generic_parameters[gp] if 0 <= gp < len(rig.meta.generic_parameters) else None
        if row is None:
            continue
        # GenericParameterAttributes in the trailing word: 0x08 =
        # NotNullableValueTypeConstraint, 0x10 = DefaultConstructorConstraint
        attrs = row[5] if len(row) > 5 else 0
        if attrs & 0x08:
            constrained += 1
        assert rig.rule([a]) is None, ('declined even when constrained', attrs)
        assert rig.il.type_name(t) == 'System.Nullable<T>'
    assert constrained >= 1, 'the fixture was expected to constrain at least one of them'


# ------------------------------------------------ 2. the unification claim


@pytest.mark.game
def test_a_closed_row_spells_the_same_in_both_positions(rig):
    rows = rig.closed_rows()
    assert len(rows) >= 4, len(rows)
    for t, a in rows:
        top = rig.il.type_name(t)
        arg = rig.il.type_name(a)          # the exact call the ARGUMENT path makes
        assert top.endswith('?'), top
        assert top == arg + '?', (top, arg)
        # and the argument itself is never already nullable/suffixed
        assert not arg.endswith(('?', '*', ']')), arg


def test_no_module_hard_codes_the_nullable_spelling():
    """If any renderer spelled `Nullable` itself, the two forms could drift.

    Only a STRING LITERAL can reach output; docstrings and metadata row-name
    comparisons (`== 'Nullable`1'`) cannot, so they are excluded by walking the
    AST and skipping docstrings.
    """
    import ast
    offenders = []
    for dirpath, _dirs, files in os.walk(os.path.join(_ROOT, 'il2cpp')):
        for fn in files:
            if not fn.endswith('.py'):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, _ROOT).replace(os.sep, '/')
            if rel.endswith('runtime/types.py'):
                continue                  # the rule lives here
            try:
                tree = ast.parse(open(path, encoding='utf-8',
                                      errors='replace').read())
            except SyntaxError:
                continue
            docstrings = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                     ast.AsyncFunctionDef)):
                    body = getattr(node, 'body', None) or []
                    if body and isinstance(body[0], ast.Expr) \
                            and isinstance(body[0].value, ast.Constant) \
                            and isinstance(body[0].value.value, str):
                        docstrings.add(id(body[0].value))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                    continue
                if id(node) in docstrings:
                    continue
                v = node.value
                if 'Nullable<' in v or 'Nullable`' in v:
                    offenders.append('%s:%d %r' % (rel, node.lineno, v[:80]))
    assert offenders == [], offenders


@pytest.mark.game
def test_the_typeof_table_cannot_rewrite_a_nullable(rig):
    # `typeof(int?)` is legal C#; the bare-name rewriter must not claim
    # `Nullable` as an open generic it can spell as `typeof(Nullable<>)`.
    table = rig.il._typeof_open_names() if hasattr(rig.il, '_typeof_open_names') else {}
    assert not any('Nullable' in k for k in table), [k for k in table if 'Nullable' in k]


# --------------------------------------------------- 3. validity per position


@pytest.mark.game
def test_every_illegal_argument_shape_declines(rig):
    int_ty = (0, 0x08 << 16)
    cases = {
        'class': [(0, CLASS << 16)],
        'object': [(0, OBJECT << 16)],
        'string': [(0, STRING << 16)],
        'array': [(0, (SZARRAY << 16) | BYREF)],
        'byref': [(0, (0x08 << 16) | BYREF)],
        'two args': [int_ty, int_ty],
        'empty': [],
        'unreadable': None,
        'nan/void': [(0, 0x01 << 16)],
    }
    for label, args in cases.items():
        assert rig.rule(args) is None, label
    # a foreign generic definition is not Nullable, whatever its argument
    foreign = next((i for i, td in enumerate(rig.meta.typedefs)
                    if td.name == 'List`1'), None)
    if foreign is not None:
        assert rig.il._nullable_inst_name(foreign, [int_ty], 0) is None


@pytest.mark.game
def test_a_closed_value_type_argument_is_the_only_positive(rig):
    rows = rig.closed_rows()
    spellings = sorted({rig.il.type_name(t) for t, _a in rows})
    assert spellings, 'no closed Nullable rows'
    for s in spellings:
        assert s.endswith('?'), s
        # never a doubled nullable, never a pointer, never an array
        assert '??' not in s and '*' not in s and '[' not in s, s
    for label in ('bool?', 'int?', 'double?', 'System.Decimal?'):
        assert label in spellings, (label, spellings)


@pytest.mark.game
def test_the_metadata_has_no_illegal_nullable_shape_to_begin_with(rig):
    # Nullable<Nullable<X>>, a pointer to a nullable, and a Nullable used as a
    # type-parameter constraint are all illegal C#; the fixture must not even
    # be able to produce them.
    for t in rig.nullable_rows():
        args = rig.args_of(t) or []
        for a in args:
            assert rig.te(a) != GENERICINST or rig.il.td_of_ty(a) != rig.nullable, 'nested Nullable'
    for t in rig.il.types:
        if t is None:
            continue
        if rig.te(t) == 0x0F:                      # pointer
            el = rig.il.type_from_ptr(t[0]) if t[0] else None
            if el is not None:
                assert not (rig.te(el) == GENERICINST
                            and rig.il.td_of_ty(el) == rig.nullable), 'pointer to Nullable'
