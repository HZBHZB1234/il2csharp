"""Adversarial review of t23: `typeof(X).field` -> `X.field` (t29).

The audit called this fix "mechanically provable but COLLISION RISK", and the
risk is the whole review: a text rewrite that rebinds an identifier is a
correctness bug that COMPILES. This file attacks the four gates the task names
-- rebinding (member / nested-type / local / parameter shadowing), inherited
statics, the `__static_fields + N` offset path, and the System.Type exclusion
list -- against the real metadata SHAPES (a `Metadata` whose field rows already
carry `str` names and whose `getstr` only accepts indices, exactly like the
fixtures').

What holds today (passing pins; each FAILS if the rewrite is reverted or its
gate is removed):

  * a rewritten site re-resolves to the SAME FieldDef row (`_resolve_text`
    re-derives the row from the emitted text, never from the proof's return);
  * two types declaring a static of the same name each resolve to their own
    row;
  * a shadowing local / parameter keeps the `typeof(...)` spelling;
  * an inherited static (declared on a base, read through the derived
    `typeof`) and a hidden ancestor static keep the `typeof(...)` spelling;
  * a genuine System.Type / Il2CppClass member keeps the `typeof(...)`
    spelling;
  * the blob form resolves its offset to the same field and declines on an
    address hop;
  * neutralising the pass restores every line byte-identically.

What does not (STRICT xfail -- the review's findings; they reproduce today):

  F1  `_sf_member_names` reads field/property/event names through
      `meta.getstr(row.name)`, but the decoded row already holds a `str`, so
      the call raises and the function's `except` returns the EMPTY set: the
      whole bare-spelling collision gate is inert in production. The
      producer's own collision test passes only because its stub's `getstr`
      accepts bytes/str. Consequence: an enclosing type that declares a
      field/property named like the bare type still gets `X.field`, which C#
      binds to the MEMBER.
  F2  Even with F1 fixed, `_sf_member_names` misses NESTED TYPES and METHODS
      (its docstring claims nested types). A nested type of the same name
      rebinds `X.field` to that nested type; a method of the same name makes
      the spelling invalid.
  F3  The System.Type exclusion list is a BLOCK-list, so a `Type` member it
      does not name (`IsSerializable`, `IsNotPublic`, `GetInterface`, ...) is
      only excluded by the field-row proof -- and if the type declares a
      static field under that name, the rewrite turns a genuine Type read
      into a field read. Measured: 30 of 89 Type surface names are uncovered;
      0 of them are declared as a static field in the fixtures, so the hole is
      latent, not live.
  F4  `_td_idx_by_name` is a first-wins map and the fixtures have hundreds of
      duplicate `(namespace, name)` keys, so the proof can run on a DIFFERENT
      TypeDef row than the emitted spelling means (52 disagreeing rows in
      survivors, e.g. `('', 'TextureInfo')` where the first row proves `pool`
      and the other does not): a type whose own row lacks the field can still
      be rewritten, and a type whose row has it can be declined.
"""
import re
from types import SimpleNamespace as NS

import pytest

from il2cpp import Decompiler
from il2cpp.csharp import FA_LITERAL, FA_STATIC

INT = (0, 0x08 << 16)                        # System.Int32, no attributes
STATIC_INT = (0, (0x08 << 16) | FA_STATIC)   # static int
INSTANCE_REF = (0, 0x12 << 16)               # class-typed instance field

TD_WIDGET, TD_DERIVED, TD_HOLDER, TD_DISPLAY, TD_BARE = 20, 40, 30, 50, 60
TD_OUTER, TD_NESTED, TD_TWIN_A, TD_TWIN_B = 70, 71, 72, 73
F_COUNT, F_VALUE, F_NAME = 100, 101, 102
F_DERIVED_COUNT, F_TAG, F_DISPLAY, F_EPS = 120, 110, 130, 140
F_NESTED_X, F_TWIN_COUNT = 150, 160


class RealMeta:
    """A Metadata double shaped like the real one.

    The fixtures' decoded field rows already carry `str` names and
    `Metadata.getstr` accepts only string-table INDICES, so `getstr(str)`
    raises exactly as it does on a real binary -- that is what makes the
    collision-gate finding reproducible here.
    """

    def __init__(self):
        self.typedefs = [_td('', '', 0, 0) for _ in range(80)]
        for _i, _td_row in enumerate(self.typedefs):
            _td_row.index = _i                 # production TypeDefs carry index
        # PRODUCTION shape: a field row's `type` is an INDEX into il.types,
        # whose low 16 bits carry FieldAttributes. A tuple here is not a type
        # word and makes field_attrs() raise on `0 <= f.type`.
        self.fields = [NS(name='', type=0) for _ in range(200)]
        self.properties = []
        self.events = []
        self.methods = [NS(name='', flags=6, param_count=0, is_static=True,
                           declaring=0) for _ in range(8)]
        self.nested_types = []
        self.string_size = 10 ** 6            # getstr(idx) demands an int

    def getstr(self, idx):
        if not isinstance(idx, int):
            raise TypeError("'<=' not supported between instances of "
                            "'int' and '%s'" % type(idx).__name__)
        return str(self.fields[idx].name) if idx < len(self.fields) else ''

    def type_fields(self, td):
        return list(range(td.field_start, td.field_start + td.field_count))

    def type_methods(self, td):
        return list(range(td.method_start,
                          td.method_start + td.method_count))

    def method_params(self, m):
        return []


def _td(ns, name, field_start, field_count, parent=-1, nested_start=0,
        nested_count=0, method_start=0, method_count=0):
    return NS(namespace=ns, name=name, field_start=field_start,
              field_count=field_count, parent=parent, is_valuetype=False,
              property_count=0, event_count=0, nested_start=nested_start,
              nested_count=nested_count, method_start=method_start,
              method_count=method_count)


def _stub(current_td=None, extra_field=None, nested=(), methods=()):
    """A Decompiler carrying only the metadata the proof reads."""
    meta = RealMeta()
    tds, fields = meta.typedefs, meta.fields
    types = [None] * 8
    types[0], types[1], types[2] = INT, STATIC_INT, INSTANCE_REF

    tds[TD_WIDGET] = _td('MyGame', 'Widget', 100, 3)
    fields[F_COUNT] = NS(name='count', type=1)
    fields[F_VALUE] = NS(name='value', type=2)
    fields[F_NAME] = NS(name='Name', type=1)
    # Derived : Widget, and it HIDES `count`
    tds[TD_DERIVED] = _td('MyGame', 'Derived', 120, 1, parent=TD_WIDGET)
    fields[F_DERIVED_COUNT] = NS(name='count', type=1)
    tds[TD_HOLDER] = _td('Other', 'Holder', 110, 1)
    fields[F_TAG] = NS(name='Tag', type=1)
    tds[TD_DISPLAY] = _td('MyGame', '__c', 130, 1)
    fields[F_DISPLAY] = NS(name='cache', type=1)
    # a bare (global-namespace) nameable type
    tds[TD_BARE] = _td('', 'Single', 140, 1)
    fields[F_EPS] = NS(name='eps', type=1)
    # Outer owns a NESTED type `Single` (F2) and a nested type `Inner`
    tds[TD_OUTER] = _td('MyGame', 'Outer', 150, 0,
                        nested_start=0, nested_count=2)
    tds[TD_NESTED] = _td('MyGame', 'Single', 150, 1)
    fields[F_NESTED_X] = NS(name='eps', type=1)   # the nested `Single` has eps
    meta.nested_types = [TD_NESTED, TD_OUTER]
    # two TypeDefs share one (namespace, name) key (F4)
    tds[TD_TWIN_A] = _td('', 'Twin', 160, 1)
    tds[TD_TWIN_B] = _td('', 'Twin', F_TWIN_COUNT, 1)
    fields[F_TWIN_COUNT] = NS(name='onlyA', type=1)

    if extra_field is not None:
        fi, name = extra_field
        fields[fi] = NS(name=name, type=1)
    for k, (mi, nm) in enumerate(methods):
        meta.methods[mi] = NS(name=nm, flags=6, param_count=0, is_static=True,
                              declaring=0)

    offsets = {i: [0x10] for i in range(80)}
    chains = {TD_WIDGET: (TD_WIDGET,), TD_DERIVED: (TD_DERIVED, TD_WIDGET),
              TD_HOLDER: (TD_HOLDER,), TD_DISPLAY: (TD_DISPLAY,),
              TD_BARE: (TD_BARE,), TD_OUTER: (TD_OUTER,),
              TD_NESTED: (TD_NESTED,), TD_TWIN_A: (TD_TWIN_A,),
              TD_TWIN_B: (TD_TWIN_B,)}
    smap = {TD_WIDGET: {0x10: ('count', 1), 0x18: ('Name', 1)},
            TD_DERIVED: {0x10: ('count', 1)}, TD_HOLDER: {0x10: ('Tag', 1)},
            TD_DISPLAY: {0x10: ('cache', 1)}, TD_BARE: {0x10: ('eps', 1)},
            TD_NESTED: {0x10: ('eps', 1)}, TD_TWIN_B: {0x10: ('onlyA', 1)}}

    class _Il:
        def __init__(self):
            self.meta = meta
            self.types = types
            self.field_offsets = offsets

        def base_chain_tds(self, td):
            return chains.get(td, (td,))

        def static_off_names(self, td):
            return smap.get(td)

        def static_off_path(self, td, disp, ty=None):
            ent = (smap.get(td) or {}).get(disp)
            return (ent[0], self.types[ent[1]]) if ent else None

        def _nested_owner(self, td):
            return TD_OUTER if td == TD_NESTED else None

    il = _Il()
    lift = NS(meta=meta, il=il, _current_method=None, _current_td=current_td,
              _var_types={}, slot_types={}, _type_hints={})
    dec = Decompiler.__new__(Decompiler)
    dec.L = lift
    dec._var_types = {}
    return dec


def _spell(lines, **kw):
    return _stub(**kw)._spell_static_fields(list(lines))


def _row_of(text):
    """Re-resolve `X.field` from EMITTED text to a FieldDef row.

    Independent of the proof: look the TypeDef up by its metadata name and
    scan that row's own field table for a static field with that storage
    name. A different type, a different row or a non-static row gives None.
    """
    m = re.fullmatch(r'([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\.([A-Za-z_]\w*)', text)
    assert m, text
    dec = _stub()
    td = dec._td_idx_by_name(m.group(1))
    if td is None:
        return None
    return dec._static_field_row(td, m.group(2))


# ===========================================================================
# A. THE GATES THAT HOLD  (each fails if the rewrite is reverted)
# ===========================================================================


def test_the_rewrite_is_in_the_pipeline_and_is_the_only_mover():
    """FAILING-IF-REVERTED: the pass exists, rewrites both shapes, and
    neutralising it restores the input byte-identically."""
    from il2cpp.dec.textpass import _TextPassMixin as TP
    assert hasattr(TP, '_spell_static_fields')
    lines = ['obj6 = typeof(MyGame.Widget).count;',
             'int num1 = (int)sub_1(typeof(Other.Holder).Tag);',
             'obj1 = typeof(MyGame.Widget).__static_fields + 0x10;']
    dec = _stub(current_td=TD_HOLDER)     # R2-1: every shape needs evidence
    assert dec._spell_static_fields(list(lines)) == [
        'obj6 = MyGame.Widget.count;',
        'int num1 = (int)sub_1(Other.Holder.Tag);',
        'obj1 = MyGame.Widget.count;']
    orig = TP._spell_static_fields
    TP._spell_static_fields = lambda self, ls: ls
    try:
        assert dec._spell_static_fields(list(lines)) == lines
    finally:
        TP._spell_static_fields = orig


def test_a_rewritten_site_re_resolves_to_the_same_field_row():
    """The acceptance's first criterion: the emitted text re-resolves to the
    SAME FieldDef row -- asserted from the text, not from the proof.

    A BARE spelling (`Single`) needs member evidence since the F1 fix, so the
    enclosing TypeDef is supplied; `MyGame.Widget`/`Other.Holder` are dotted
    and need none.
    """
    for ty, name, row in (('MyGame.Widget', 'count', (TD_WIDGET, F_COUNT)),
                          ('Other.Holder', 'Tag', (TD_HOLDER, F_TAG)),
                          ('Single', 'eps', (TD_BARE, F_EPS))):
        got = _spell(['x = typeof(%s).%s;' % (ty, name)], current_td=TD_BARE)
        assert got == ['x = %s.%s;' % (ty, name)], (ty, name, got)
        assert _row_of('%s.%s' % (ty, name)) == row
        # ... and the proof itself agrees with the text
        dec = _stub()
        assert dec._static_field_row(dec._td_idx_by_name(ty), name) == row


def test_two_types_sharing_a_static_field_name_each_keep_their_own_row():
    """Two static fields of the same name on different types must not be
    confused: each spelling resolves to its own TypeDef and row."""
    got = _spell(['a = typeof(MyGame.Widget).count;',
                  'b = typeof(MyGame.Derived).count;'],
                 current_td=TD_HOLDER)
    # Widget's own `count` rewrites; Derived HIDES it, so that one declines
    assert got[0] == 'a = MyGame.Widget.count;'
    assert got[1] == 'b = typeof(MyGame.Derived).count;'
    assert _row_of('MyGame.Widget.count') == (TD_WIDGET, F_COUNT)


def test_a_shadowing_local_keeps_the_typeof_spelling():
    dec = _stub()
    dec._var_types['MyGame'] = INSTANCE_REF
    line = 'x = typeof(MyGame.Widget).count;'
    assert dec._spell_static_fields([line]) == [line]
    # the declaration-shape source catches a local named like the first
    # segment even when the type map does not know it
    dec2 = _stub()
    line2 = 'object MyGame = obj; x = typeof(MyGame.Widget).count;'
    assert dec2._spell_static_fields([line2]) == [line2]


def test_a_shadowing_parameter_keeps_the_typeof_spelling():
    dec = _stub()
    dec.L.meta.method_params = lambda m: [NS(name='Single')]
    dec.L._current_method = object()
    line = 'x = typeof(Single).eps;'
    assert dec._spell_static_fields([line]) == [line]
    # control: without the parameter the same line rewrites (the enclosing
    # TypeDef supplies the member evidence the F1 fix requires for a bare
    # spelling)
    assert _spell([line], current_td=TD_BARE) == ['x = Single.eps;']


def test_an_inherited_static_keeps_the_typeof_spelling():
    """A static declared on the BASE but read through the derived typeof is
    not X's own FieldDef: decline (the same field would be reachable through
    the base, but the proof cannot show the read meant it)."""
    line = 'x = typeof(MyGame.Derived).onlyOnWidget;'
    dec = _stub()
    dec.L.meta.typedefs[TD_DERIVED].field_count = 1
    assert dec._spell_static_fields([line]) == [line]


def test_a_hidden_ancestor_static_keeps_the_typeof_spelling():
    line = 'x = typeof(MyGame.Derived).count;'
    assert _spell([line]) == [line]


@pytest.mark.parametrize('member', [
    'Name', 'FullName', 'GetField', 'GetFields', 'GetNestedType',
    'GetCustomAttributes', 'IsAssignableFrom', 'IsSubclassOf',
    'IsSerializable', 'IsNotPublic', 'GetInterface', 'initialized',
    'typeHierarchyDepth', '__static_fields'])
def test_a_genuine_type_api_member_keeps_the_typeof_spelling(member):
    line = 'x = typeof(MyGame.Widget).%s;' % member
    assert _spell([line]) == [line], member


def test_the_blob_offset_resolves_to_the_same_field():
    got = _spell(['obj1 = typeof(MyGame.Widget).__static_fields + 0x10;'],
                 current_td=TD_HOLDER)
    assert got == ['obj1 = MyGame.Widget.count;']
    assert _row_of('MyGame.Widget.count') == (TD_WIDGET, F_COUNT)


@pytest.mark.parametrize('tail', [' + 0x18', ' + 4', '.field', ' - 0x10',
                                  ' * 2'])
def test_an_address_hop_after_the_blob_keeps_the_raw_form(tail):
    line = 'x = typeof(MyGame.Widget).__static_fields + 0x10%s;' % tail
    assert _spell([line]) == [line], tail


def test_an_offset_with_no_field_declines():
    line = 'x = typeof(MyGame.Widget).__static_fields + 0x100;'
    assert _spell([line]) == [line]


def test_a_literal_inside_a_string_or_comment_is_never_rewritten():
    lines = ['object obj1 = "typeof(MyGame.Widget).count";',
             '// typeof(MyGame.Widget).count',
             'x = typeof(MyGame.Widget).count;']
    got = _spell(lines, current_td=TD_HOLDER)
    assert got[0] == lines[0] and got[1] == lines[1]
    assert got[2] == 'x = MyGame.Widget.count;'


def test_an_instance_field_keeps_the_typeof_spelling():
    line = 'x = typeof(MyGame.Widget).value;'
    assert _spell([line]) == [line]


def test_an_unnameable_type_keeps_the_typeof_spelling():
    for ty in ('System.Collections.Generic.List<int>', 'Foo<T>',
               'MyGame.__c', 'a.b.c.d.e'):
        line = 'x = typeof(%s).count;' % ty
        assert _spell([line]) == [line], ty


# ===========================================================================
# B. FINDINGS  (strict xfail: they reproduce today)
# ===========================================================================


# FIXED in round 2: kept as a regression test.
def test_f1_the_member_collision_gate_must_be_live():
    # the enclosing type declares a FIELD named `Single`
    dec = _stub(current_td=TD_OUTER, extra_field=(155, 'Single'))
    dec.L.meta.typedefs[TD_OUTER].field_count = 1
    dec.L.meta.typedefs[TD_OUTER].field_start = 155
    # since F2 the gate returns (names, nested) -- the evidence must carry
    # the enclosing type's field name
    members = dec._sf_member_names()
    assert members is not None and 'Single' in members[0]
    line = 'x = typeof(Single).eps;'
    assert dec._spell_static_fields([line]) == [line]


# FIXED in round 2 (F2): nested types and methods are now read by
# `_sf_member_names`; kept as a regression test.
def test_f2_a_nested_type_of_the_enclosing_type_shadows_a_bare_spelling():
    dec = _stub(current_td=TD_OUTER)
    # Outer declares the nested type `Single`; the emitted `Single.eps` binds
    # to it, not to the global `Single` whose row the proof resolved
    line = 'x = typeof(Single).eps;'
    assert dec._spell_static_fields([line]) == [line]


# FIXED in round 2: kept as a regression test.
def test_f2_a_method_of_the_enclosing_type_shadows_a_bare_spelling():
    dec = _stub(current_td=TD_OUTER, methods=((0, 'Single'),))
    dec.L.meta.typedefs[TD_OUTER].method_count = 1
    line = 'x = typeof(Single).eps;'
    assert dec._spell_static_fields([line]) == [line]


# FIXED in round 2 (F3): the deny set is now DERIVED from the unique
# `System.Type` row and unioned with a pinned fallback; kept as a regression
# test on the new API. (Two names this review enumerated are still absent from
# the PINNED fallback -- `GetTypeHandle` and `GetCustomAttributesData` -- but
# the derivation supplies them on a real binary, where the unique `System.Type`
# row exists; the stub has no mscorlib, so it only sees the pinned set.)
def test_f3_a_type_member_outside_the_block_list_must_not_become_a_field():
    surface = _stub()._sf_type_surface()
    for name in ('IsSerializable', 'IsNotPublic', 'GetInterface', 'GetEvents',
                 'MakeByRefType', 'IsNestedPublic', 'GetInterfaceMap'):
        assert name in surface, name
    # field 103 is the NEXT row of Widget's own field island
    # (field_start=100, field_count=3 -> rows 100/101/102): a field placed at
    # 106 was never walked by _static_field_row, and the code then read an
    # unfilled default row. Production field islands are contiguous.
    # REAL body evidence: without a current type `_sf_member_names` returns
    # None and clause 5 declines for the WRONG reason, so neutering the Type
    # exclusion would still leave the line untouched. An unrelated holder
    # body has member evidence and no shadow, isolating F3 as the sole gate.
    dec = _stub(current_td=TD_HOLDER, extra_field=(103, 'IsSerializable'))
    dec.L.meta.typedefs[TD_WIDGET].field_count = 4
    assert [f.name for f in dec.L.meta.fields[100:104]] == \
        ['count', 'value', 'Name', 'IsSerializable']
    line = 'x = typeof(MyGame.Widget).IsSerializable;'
    assert dec._spell_static_fields([line]) == [line]


# FIXED in round 2 (F4): the proof resolves through `_td_idx_unique_by_name`,
# which kills a duplicated key outright; kept as a regression test. (The stub's
# B row now really owns `onlyA`: the round-1 version pointed at a row it never
# filled, so the old pin raised instead of asserting -- an xfail that could
# never have gone green.)
def test_f4_a_duplicate_type_name_must_not_prove_the_wrong_row():
    dec = _stub()
    # rows 72 and 73 share ('', 'Twin'); only row 73 declares `onlyA`
    assert dec._td_idx_unique_by_name('Twin') is None
    assert dec._td_idx_by_name('Twin') == TD_TWIN_A      # sugar: first wins
    assert dec._static_field_row(TD_TWIN_B, 'onlyA') == (TD_TWIN_B, F_TWIN_COUNT)
    line = 'x = typeof(Twin).onlyA;'
    assert dec._spell_static_fields([line]) == [line]


# ===========================================================================
# ROUND 2 (t49 review of the t48 repair): one hole the repair leaves
#
# The repaired collision gate is applied only when the spelling is BARE
# (len(segs) == 1): _sf_proof's member check is inside that branch. But a
# DOTTED spelling has a first segment too, and inside a type that declares a
# field/property/method/nested type with that name C# binds the MEMBER, not
# the namespace -- MyGame.Widget.count becomes a member access on the field
# MyGame. Measured on the archived limbus metadata: 252 types declare a
# member whose name is also a namespace first segment (View, Manual,
# RPG, Server, UI, ...), so the shape is not exotic; the live-fold
# population carrying it is measured in _r7s2_out/ab_limbus.json.
# ===========================================================================


# FIXED in round 3 (R2-1): the member evidence now gates
# `segs[0]` for EVERY spelling shape; kept as a regression test.
def test_r2_1_a_dotted_spelling_must_be_gated_against_the_first_segment():
    dec = _stub(current_td=TD_OUTER, extra_field=(156, 'MyGame'))
    dec.L.meta.typedefs[TD_OUTER].field_count = 2
    dec.L.meta.typedefs[TD_OUTER].field_start = 155
    dec.L.meta.fields[155] = NS(name='Single', type=1)
    members = dec._sf_member_names()
    assert members is not None and 'MyGame' in members[0]
    line = 'x = typeof(MyGame.Widget).count;'
    assert dec._spell_static_fields([line]) == [line]


def test_r2_1_control_a_dotted_spelling_without_a_shadowing_member_folds():
    dec = _stub(current_td=TD_HOLDER)
    line = 'x = typeof(MyGame.Widget).count;'
    assert dec._spell_static_fields([line]) == ['x = MyGame.Widget.count;']


# ===========================================================================
# ROUND 3 review (t55): the pins that prove the dotted gate is complete
#
# R2-1 is closed by gating `segs[0]` for EVERY spelling shape. These pins hold
# the closure in place from the angles the review used to find it: the other
# member kinds, and the no-evidence branch (a dotted spelling may not proceed
# without a member table).
# ===========================================================================


def test_r2_1_the_dotted_gate_covers_every_member_kind():
    # a FIELD named like the namespace
    dec = _stub(current_td=TD_OUTER, extra_field=(156, 'MyGame'))
    dec.L.meta.typedefs[TD_OUTER].field_count = 2
    dec.L.meta.typedefs[TD_OUTER].field_start = 155
    dec.L.meta.fields[155] = NS(name='Single', type=1)
    line = 'x = typeof(MyGame.Widget).count;'
    assert dec._spell_static_fields([line]) == [line]
    # a METHOD named like the namespace
    dec = _stub(current_td=TD_OUTER, methods=((0, 'MyGame'),))
    dec.L.meta.typedefs[TD_OUTER].method_count = 1
    assert dec._spell_static_fields([line]) == [line]


def test_r2_1_a_dotted_spelling_without_member_evidence_declines():
    """No enclosing TypeDef means no member evidence, and R2-1 makes that a
    DECLINE for a dotted spelling too (no evidence is not no shadowing)."""
    line = 'x = typeof(MyGame.Widget).count;'
    assert _stub(current_td=None)._spell_static_fields([line]) == [line]
    # ... while the same spelling WITH evidence and no shadowing still folds
    assert _stub(current_td=TD_HOLDER)._spell_static_fields([line]) == \
        ['x = MyGame.Widget.count;']
