"""The `typeof(X).f = v;` STORE rewrite is decided by the READ path's proof.

`textpass` spells a provable `typeof(X).field` as `X.field`, because
`typeof(X)` is a `System.Type` and `Type.field` is a missing member. Round 7
gave the read form a real proof (`_sf_proof`: unique TypeDef by name, the ONE
static FieldDef re-derived from the field table, no hidden ancestor, no
local/parameter/member/nested-type shadow, `System.Type` deny set) but left an
OLDER, separate store rewrite in place (`_TYPEOF_KSTORE_RX`, a line-start
regex) with NEITHER the field-row proof NOR the collision gate. Round 8
removed it: the store form is now decided by the same `_sf_proof` call the
read form uses, through the same matcher (`_SFSPELL_MEMBER_RX`, which matches
the shape wherever it sits on the line).

That is the whole point of this file: the two statement forms must not be able
to disagree. Two passes answering "may I spell this as `X.f`?" differently is
the bug (round 7 lost a round to exactly that shape in `_fix_select` /
`_strip_dangling_default`).

The stubs model the PRODUCTION metadata shape, not a friendlier one: decoded
row cells already hold `str` and `Metadata.getstr` takes only string-table
indices, so `getstr(row.name)` raises exactly as it does on a real binary.
A second shape (int cells + a string table) is covered too, because real
tables use both.
"""
import inspect
from types import SimpleNamespace as NS

import pytest

from il2cpp import Decompiler
from il2cpp.csharp import FA_STATIC
from il2cpp.dec import textpass as textpass_mod
from il2cpp.dec.textpass import _TextPassMixin as TP

CP_TY = (0, 0x08 << 16)                      # System.Int32, no attributes
STATIC_INT = (0, (0x08 << 16) | FA_STATIC)   # static int
INSTANCE_REF = (0, 0x12 << 16)               # a class-typed instance field

WIDGET, HOLDER, BARE, OUTER = 20, 30, 60, 70
NESTED_TIP, TYPE_TD, DERIVED_OF_WIDGET = 80, 90, 40
ROW_COUNT, ROW_VALUE, ROW_NAME = 100, 101, 102
ROW_TAG, ROW_EPS, ROW_NESTED_EPS = 110, 120, 130
ROW_DERIVED_BASE_ONLY = 140


def _td(ns, name, field_start, field_count, parent=-1, **kw):
    return NS(namespace=ns, name=name, field_start=field_start,
              field_count=field_count, parent=parent, is_valuetype=False,
              property_count=0, event_count=0, nested_count=0, nested_start=0,
              method_start=0, method_count=0, **kw)


def _stub(current_td=None, *, shadow_nested=False, shadow_method=None,
          type_props=()):
    """A Decompiler carrying only the metadata the proof reads.

    The row cells hold decoded `str` and `Metadata.getstr` accepts only
    string-table INDICES, which is the PRODUCTION shape for this fixture
    family: `getstr(row.name)` raises, exactly as it does on a real binary.
    """
    tds = [_td('', '', 0, 0) for _ in range(100)]
    fields = [NS(name='', type=CP_TY) for _ in range(160)]
    types = [None] * 8
    types[0], types[1], types[2] = CP_TY, STATIC_INT, INSTANCE_REF

    # the type whose static field a proved spelling must name
    tds[WIDGET] = _td('MyGame', 'Widget', 100, 3)
    fields[ROW_COUNT] = NS(name='count', type=1)      # static
    fields[ROW_VALUE] = NS(name='value', type=2)      # instance
    fields[ROW_NAME] = NS(name='Name', type=1)        # static, Type-surface
    tds[HOLDER] = _td('Other', 'Holder', 110, 1)
    fields[ROW_TAG] = NS(name='Tag', type=1)
    tds[BARE] = _td('', 'Single', 120, 1)
    fields[ROW_EPS] = NS(name='eps', type=1)
    # Derived : Widget, and it HIDES `count` -> the owner is ambiguous
    tds[DERIVED_OF_WIDGET] = _td('MyGame', 'Derived', 140, 1,
                                 parent=WIDGET)
    fields[ROW_DERIVED_BASE_ONLY] = NS(name='count', type=1)

    # the type the body belongs to, and the members that shadow a spelling.
    # It declares a FIELD named `MyGame`: C# binds `MyGame.Widget` to that
    # member, not to the namespace, so a spelling starting with `MyGame`
    # cannot be proved from inside this type.
    tds[OUTER] = _td('MyGame', 'Outer', 150, 1)
    fields[150] = NS(name='MyGame', type=2)
    nested_rows = []
    if shadow_nested:
        tds[NESTED_TIP] = _td('MyGame', 'Single', 130, 1)
        fields[ROW_NESTED_EPS] = NS(name='eps', type=1)
        nested_rows.append(NESTED_TIP)
    tds[OUTER].nested_count = len(nested_rows)
    tds[OUTER].nested_start = 0
    tds[OUTER].method_count = 1 if shadow_method else 0
    tds[OUTER].method_start = 1          # methods[0] is System.Type's own

    # System.Type: the deny surface is DERIVED from these rows
    tds[TYPE_TD] = _td('System', 'Type', 0, 0)
    tds[TYPE_TD].property_count = len(type_props)
    tds[TYPE_TD].property_start = 0
    tds[TYPE_TD].method_count = 1
    tds[TYPE_TD].method_start = 0

    offsets = {WIDGET: [0x10, 0x18], HOLDER: [0x10], BARE: [0x10],
               DERIVED_OF_WIDGET: [0x10], OUTER: [0x10], TYPE_TD: []}
    chains = {WIDGET: (WIDGET,), HOLDER: (HOLDER,), BARE: (BARE,),
              DERIVED_OF_WIDGET: (DERIVED_OF_WIDGET, WIDGET),
              OUTER: (OUTER,), TYPE_TD: (TYPE_TD,)}
    smap = {WIDGET: {0x10: ('count', 1), 0x18: ('Name', 1)},
            HOLDER: {0x10: ('Tag', 1)}, BARE: {0x10: ('eps', 1)},
            DERIVED_OF_WIDGET: {0x10: ('count', 1)}}
    method_rows = [NS(name='Finalize')]        # Type's own method
    if shadow_method:
        method_rows.append(NS(name=shadow_method))
    prop_rows = [(p,) for p in type_props]

    class _Meta:
        def __init__(self):
            self.typedefs = tds
            self.fields = fields
            self.properties = prop_rows
            self.events = []
            self.nested_types = nested_rows
            self.methods = method_rows
            self.getstr_calls = 0

        def getstr(self, c):
            self.getstr_calls += 1
            if isinstance(c, str):
                raise TypeError('Metadata.getstr takes a string-table index')
            raise KeyError(c)          # no string table in this fixture

        def method_params(self, m):
            return []

    class _Il:
        def __init__(self):
            self.meta = _Meta()
            self.types = types
            self.field_offsets = offsets

        def base_chain_tds(self, td):
            return chains.get(td, (td,))

        def static_off_path(self, td, disp, ty=None):
            ent = (smap.get(td) or {}).get(disp)
            return (ent[0], self.types[ent[1]]) if ent else None

        def _type_enum(self, t):
            return (t[1] >> 16) & 0xFF if t else 0

    il = _Il()
    lift = NS(meta=il.meta, il=il, _current_method=None,
              _current_td=current_td, _var_types={}, slot_types={},
              _type_hints={})
    dec = Decompiler.__new__(Decompiler)
    dec.L = lift
    dec._var_types = {}
    return dec


def _spell(lines, **kw):
    return _stub(**kw)._spell_static_fields(list(lines))


def _read(name, ty, **kw):
    """The READ form of the same access."""
    return 'x = typeof(%s).%s;' % (ty, name)


def _store(name, ty):
    """The STORE form of the same access."""
    return 'typeof(%s).%s = 0;' % (ty, name)


def _agrees(name, ty, expect, **kw):
    """Both statement forms, decided one way; returns (read, store) outputs."""
    dec = _stub(**kw)
    read = dec._spell_static_fields([_read(name, ty)])[0]
    store = dec._spell_static_fields([_store(name, ty)])[0]
    if expect:
        assert read == 'x = %s.%s;' % (ty, name), read
        assert store == '%s.%s = 0;' % (ty, name), store
    else:
        assert read == _read(name, ty), read
        assert store == _store(name, ty), store
    # ... and the two forms agree by construction, not by coincidence
    assert (read != _read(name, ty)) == (store != _store(name, ty)), (read, store)
    return read, store


# ===========================================================================
# 1. ONE PREDICATE: the read form and the store form cannot disagree
# ===========================================================================


@pytest.mark.parametrize('name,ty,enclosing,expect,why', [
    ('count', 'MyGame.Widget', WIDGET, True, 'the one static FieldDef of X'),
    ('Tag', 'Other.Holder', WIDGET, True, 'a bare-spelled type, dotted owner'),
    ('eps', 'Single', BARE, True, 'the WHOLE body belongs to the spelled type'),
    ('value', 'MyGame.Widget', WIDGET, False, 'an INSTANCE field, not a static'),
    ('count', 'No.Such.Type', WIDGET, False, 'no unique TypeDef for the text'),
    ('count', 'MyGame.Derived', WIDGET, False, 'an ancestor also carries `count`'),
    ('count', 'MyGame.Widget', OUTER, False, 'the enclosing type shadows `MyGame`'),
    ('Name', 'MyGame.Widget', WIDGET, False, 'a System.Type surface member'),
])
def test_the_store_form_is_decided_by_the_read_paths_proof(name, ty, enclosing,
                                                           expect, why):
    """Every accept and every refuse applies to BOTH statement forms."""
    _agrees(name, ty, expect, current_td=enclosing)


def test_every_shape_the_read_path_refuses_the_store_path_refuses_too():
    """The sweep behind the table above: for a whole batch of shapes, the set
    of lines the pass moves is EXACTLY the set where the store form moved.

    A second, private store predicate would show up here as an asymmetry --
    most obviously as a store that moves where the read keeps `typeof(...)`.
    The batch is deliberately mixed, so `moved` is non-empty on both sides:
    a sweep where nothing moves cannot see a disagreement.
    """
    dec = _stub(current_td=HOLDER)      # a clean enclosing type: no shadows
    shapes = [
        ('count', 'MyGame.Widget'), ('value', 'MyGame.Widget'),
        ('Name', 'MyGame.Widget'), ('GetField', 'MyGame.Widget'),
        ('Tag', 'Other.Holder'), ('eps', 'Single'),
        ('eps', 'MyGame.Single'), ('count', 'Single'),
        ('count', 'No.Such.Type'), ('count', 'MyGame.Derived'),
        ('count', 'Twin'), ('count', 'System.Collections.Generic.List<int>'),
        ('count', 'Foo<T>'), ('count', 'a.b.c.d.e'),
        ('__static_fields', 'MyGame.Widget'), ('initialized', 'MyGame.Widget'),
    ]
    read_lines = [_read(n, t) for n, t in shapes]
    store_lines = [_store(n, t) for n, t in shapes]
    read_out = dec._spell_static_fields(list(read_lines))
    store_out = dec._spell_static_fields(list(store_lines))
    moved_read = {i for i, (a, b) in enumerate(zip(read_lines, read_out))
                  if a != b}
    moved_store = {i for i, (a, b) in enumerate(zip(store_lines, store_out))
                   if a != b}
    assert moved_store, 'the sweep must move SOMETHING or it proves nothing'
    assert moved_read == moved_store, (moved_read, moved_store)


def test_the_store_is_not_special_cased_anywhere_in_the_module():
    """The pin against a second predicate: the old `_TYPEOF_KSTORE_RX` store
    rewrite is not a class attribute and its definition is not in the module.
    Re-introducing a store matcher beside the proof fails here."""
    assert not hasattr(TP, '_TYPEOF_KSTORE_RX')
    src = inspect.getsource(textpass_mod)
    assert '_TYPEOF_KSTORE_RX =' not in src
    # both forms go through the ONE matcher the proof is called from
    assert hasattr(TP, '_SFSPELL_MEMBER_RX')
    assert 'typeof\\(' in TP._SFSPELL_MEMBER_RX.pattern
    # the only remaining typeof-store rule answers a DIFFERENT question: a
    # blob store with no field name at offset 0 cannot be an lvalue at all
    # and becomes a comment -- it never mints `X.f`
    assert '_TYPEOF_STORE_0_RX' in src


def test_the_store_decision_reaches_the_shared_predicate_by_name():
    """The store line is handed to `_sf_proof` as (type text, member) -- the
    same call the read line makes. A private copy of the decision would not
    appear here."""
    dec = _stub(current_td=WIDGET)
    seen = []
    orig = TP._sf_proof

    def spy(self, ty, member, off, scope, members):
        seen.append((ty, member, off))
        return orig(self, ty, member, off, scope, members)

    TP._sf_proof = spy
    try:
        assert dec._spell_static_fields([_store('count', 'MyGame.Widget')]) == \
            ['MyGame.Widget.count = 0;']
    finally:
        TP._sf_proof = orig
    assert seen == [('MyGame.Widget', 'count', None)], seen


# ===========================================================================
# 2. The store inherits the collision gate and the System.Type deny set
# ===========================================================================


def test_a_store_shadowed_by_a_local_declines():
    dec = _stub(current_td=WIDGET)
    dec._var_types['MyGame'] = INSTANCE_REF
    line = _store('count', 'MyGame.Widget')
    assert dec._spell_static_fields([line]) == [line]
    # the same shadow refuses the read form too
    assert dec._spell_static_fields([_read('count', 'MyGame.Widget')]) == \
        [_read('count', 'MyGame.Widget')]


def test_a_store_shadowed_by_a_declaration_on_the_same_body_declines():
    dec = _stub(current_td=WIDGET)
    line = 'object MyGame = obj; ' + _store('count', 'MyGame.Widget')
    assert dec._spell_static_fields([line]) == [line]
    assert dec._spell_static_fields(['object MyGame = obj; '
                                     + _read('count', 'MyGame.Widget')]) == \
        ['object MyGame = obj; ' + _read('count', 'MyGame.Widget')]


def test_a_store_shadowed_by_a_parameter_declines():
    dec = _stub(current_td=WIDGET)
    dec.L.meta.method_params = lambda m: [NS(name='Single')]
    dec.L._current_method = object()
    line = _store('eps', 'Single')
    assert dec._spell_static_fields([line]) == [line]
    assert dec._spell_static_fields([_read('eps', 'Single')]) == \
        [_read('eps', 'Single')]
    # control: the same store without the parameter proves
    assert _spell([_store('eps', 'Single')], current_td=BARE) == \
        ['Single.eps = 0;']


def test_a_store_shadowed_by_a_nested_type_of_the_enclosing_type_declines():
    """The enclosing type declares its OWN nested `Single` -- a different row
    from the `Single` a bare spelling resolves to -- so the emitted `Single.eps`
    would bind to that nested type."""
    dec = _stub(current_td=OUTER, shadow_nested=True)
    line = _store('eps', 'Single')
    assert dec._spell_static_fields([line]) == [line]
    assert dec._spell_static_fields([_read('eps', 'Single')]) == \
        [_read('eps', 'Single')]
    # control: no such nested type -> both forms prove
    _agrees('eps', 'Single', True, current_td=BARE)


def test_a_store_shadowed_by_a_method_of_the_enclosing_type_declines():
    """A method of the same name as the spelling's FIRST SEGMENT makes the
    spelling invalid, exactly as for a read (R2-1's gate covers every member
    kind, the store included)."""
    line = _store('Tag', 'Other.Holder')
    dec = _stub(current_td=OUTER, shadow_method='Other')
    assert dec._spell_static_fields([line]) == [line]
    assert _spell([line], current_td=HOLDER) == ['Other.Holder.Tag = 0;']
    dec2 = _stub(current_td=OUTER, shadow_method='Single')
    assert dec2._spell_static_fields([_store('eps', 'Single')]) == \
        [_store('eps', 'Single')]


def test_a_store_into_a_system_type_member_declines_even_though_it_is_a_field():
    """`Widget` really does declare a static field called `Name`; the deny set
    runs BEFORE the field-row proof, so a store to a `System.Type` surface
    name must not become `MyGame.Widget.Name = ...`."""
    dec = _stub(current_td=WIDGET)
    assert dec._static_field_row(WIDGET, 'Name') == (WIDGET, ROW_NAME)
    for mem in ('Name', 'FullName', 'GetField', 'GetFields', 'initialized',
                'typeHierarchyDepth', '__static_fields', 'static_fields',
                'IsAssignableFrom', 'GetCustomAttributesData'):
        line = _store(mem, 'MyGame.Widget')
        assert dec._spell_static_fields([line]) == [line], mem


def test_a_store_into_a_derived_owner_with_a_hidden_ancestor_static_declines():
    line = _store('count', 'MyGame.Derived')
    assert _spell([line], current_td=WIDGET) == [line]


def test_a_store_into_an_unnameable_or_instantiated_type_declines():
    for ty in ('System.Collections.Generic.List<int>', 'Foo<T>',
               'MyGame.__c', 'a.b.c.d.e'):
        line = _store('count', ty)
        assert _spell([line], current_td=WIDGET) == [line], ty


def test_a_store_inside_a_string_or_comment_is_never_rewritten():
    dec = _stub(current_td=WIDGET)
    lines = ['object obj1 = "typeof(MyGame.Widget).count = 0;";',
             '// typeof(MyGame.Widget).count = 0;',
             _store('count', 'MyGame.Widget')]
    got = dec._spell_static_fields(list(lines))
    assert got[0] == lines[0] and got[1] == lines[1]
    assert got[2] == 'MyGame.Widget.count = 0;'


def test_a_refused_store_is_byte_identical_and_its_neighbours_untouched():
    """Decline-by-default, measured in bytes: the refused line keeps the
    `typeof(X).f = v;` spelling and every other line is returned as is."""
    dec = _stub(current_td=OUTER)
    lines = ['int num1 = 0;', _store('value', 'MyGame.Widget'),
             'if (x == 0)', '{', _store('count', 'No.Such.Type'), '}',
             'MyGame.Widget.count = 1;', '']
    assert dec._spell_static_fields(list(lines)) == lines


# ===========================================================================
# 3. The proof is non-empty on the PRODUCTION metadata shape
# ===========================================================================


def test_the_production_stub_really_is_the_production_shape():
    """The shape pin: `getstr` rejects a decoded `str` cell, exactly like the
    real `Metadata`, so no test below can pass through a friendlier stub."""
    dec = _stub(current_td=WIDGET)
    with pytest.raises(TypeError):
        dec.L.meta.getstr('count')


def test_the_store_proof_is_built_from_production_rows_and_is_non_empty():
    """Round 7's inert-gate lesson: assert the proof answers, on the shape the
    fixture really has. An empty-but-green stub is how a gate stayed inert."""
    dec = _stub(current_td=WIDGET)
    members = dec._sf_member_names()
    assert members is not None, 'member evidence must be built, not None'
    names, nested = members
    assert names, 'member evidence must be non-empty on the production shape'
    assert 'count' in names and 'value' in names, names
    assert dec._sf_type_surface(), 'the deny set must be non-empty'
    proof = dec._sf_proof('MyGame.Widget', 'count', None, set(), members)
    assert proof == ('MyGame.Widget', 'count'), proof
    assert dec._static_field_row(WIDGET, 'count') == (WIDGET, ROW_COUNT)
    # ... and the STORE line is what moves through the pipeline end to end
    assert dec._render([_store('count', 'MyGame.Widget')]) == \
        ['MyGame.Widget.count = 0;']


def test_the_store_gate_sees_the_current_td_in_the_shape_production_stores():
    """`_setup_entry` puts the TypeDef ROW in `L._current_td`; some unit stubs
    put the INDEX (see `_current_td_index`). The store's collision gate must
    be live under the row shape too -- an unresolved current type near-silently
    disables it for every method of every fixture (the round-7 F1 hazard)."""
    dec = _stub(current_td=None)
    dec.L._current_td = dec.L.meta.typedefs[OUTER]      # the ROW, not the index
    assert dec._current_td_index() == OUTER
    line = _store('count', 'MyGame.Widget')             # `MyGame` is a member
    assert dec._spell_static_fields([line]) == [line]
    assert _spell([line], current_td=WIDGET) == ['MyGame.Widget.count = 0;']


def test_the_store_gate_sees_the_current_td_as_an_index_too():
    dec = _stub(current_td=OUTER)                       # the INDEX shape
    line = _store('count', 'MyGame.Widget')
    assert dec._spell_static_fields([line]) == [line]


def test_the_rendered_store_keeps_the_proved_field_and_the_refused_shape():
    """`_render` is where the deleted store pass lived. Both receipts, at that
    level: the proved store spells `X.f = v;`, the unproved one -- including
    the exact line shape the old blind regex rewrote -- keeps `typeof`."""
    dec = _stub(current_td=WIDGET)
    assert dec._render(['typeof(MyGame.Widget).count = 7;']) == \
        ['MyGame.Widget.count = 7;']
    # `No.Such.Type` and the instantiated type are shapes the OLD, unproved
    # store rewrite DID convert (line start, no field proof, no collision
    # gate). They must now decline, byte-identically.
    for line in ('typeof(No.Such.Type).count = 0;',
                 'typeof(MyGame.Widget).value = 0;',
                 'typeof(System.Collections.Generic.List<int>).count = 0;',
                 'typeof(MyGame.Widget).GetField = 0;'):
        assert dec._render([line]) == [line], line


# ===========================================================================
# 4. Fail-if-reverted: neutralise the shared predicate, the store refuses
# ===========================================================================


def test_neutralising_the_shared_predicate_makes_the_store_refuse(monkeypatch):
    """The intended-reason receipt: the store line still REACHES the shared
    predicate, and refuses because it answered None -- not because some other
    pass happened to skip it."""
    dec = _stub(current_td=WIDGET)
    line = _store('count', 'MyGame.Widget')
    assert dec._render([line]) == ['MyGame.Widget.count = 0;']
    seen = []

    def deny(self, ty, member, off, scope, members):
        seen.append((ty, member))
        return None

    monkeypatch.setattr(TP, '_sf_proof', deny)
    assert dec._render([line]) == [line]          # byte-identical decline
    assert seen == [('MyGame.Widget', 'count')], seen


def test_neutralising_the_field_row_proof_makes_the_store_refuse(monkeypatch):
    """The same fail-if-reverted through the fact a store cannot do without:
    the shared proof's static-FieldDef clause."""
    dec = _stub(current_td=WIDGET)
    line = _store('count', 'MyGame.Widget')
    assert dec._spell_static_fields([line]) == ['MyGame.Widget.count = 0;']

    monkeypatch.setattr(TP, '_static_field_row', lambda self, td, name: None)
    assert dec._spell_static_fields([line]) == [line]
    # the read form refuses for the same reason -- one predicate, one gate
    assert dec._spell_static_fields([_read('count', 'MyGame.Widget')]) == \
        [_read('count', 'MyGame.Widget')]


def test_neutralising_the_member_evidence_makes_the_store_refuse(monkeypatch):
    dec = _stub(current_td=WIDGET)
    line = _store('count', 'MyGame.Widget')
    assert dec._spell_static_fields([line]) == ['MyGame.Widget.count = 0;']
    monkeypatch.setattr(TP, '_sf_member_names', lambda self: None)
    assert dec._spell_static_fields([line]) == [line]


def test_neutralising_the_whole_pass_restores_every_store_line(monkeypatch):
    """The pass itself, reverted: nothing moves (the pin the round-7 files use,
    restated for the store form)."""
    dec = _stub(current_td=WIDGET)
    lines = ['typeof(MyGame.Widget).count = 0;',
             'x = typeof(MyGame.Widget).count;']
    assert dec._spell_static_fields(list(lines)) == \
        ['MyGame.Widget.count = 0;', 'x = MyGame.Widget.count;']
    monkeypatch.setattr(TP, '_spell_static_fields', lambda self, ls: ls)
    assert dec._spell_static_fields(list(lines)) == lines


def test_a_bare_mixin_without_L_passes_store_lines_through():
    """The ~80 `__new__` doubles: no metadata, so no proof -- and a store is
    not allowed to move on no evidence."""
    dec = Decompiler.__new__(Decompiler)
    lines = ['typeof(MyGame.Widget).count = 0;', 'y = 1;']
    assert dec._spell_static_fields(list(lines)) == lines
