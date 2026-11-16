"""The `typeof(X).f = v;` STORE rewrite is decided by the READ path's proof.

`textpass` spells a provable `typeof(X).field` as `X.field`, because
`typeof(X)` is a `System.Type` and `Type.field` is a missing member. Round 7
gave the read form a real proof (`_sf_proof`: unique TypeDef by name, the ONE
static FieldDef re-derived from the field table, no hidden ancestor, no
local/parameter/member/nested-type shadow, `System.Type` deny set) but left an
OLDER, separate store rewrite in place (`_TYPEOF_KSTORE_RX`, a line-start
regex) with NEITHER the field-row proof NOR the collision gate. Round 8
removed it: the store form now goes through `_sf_proof` too.

That is the whole point of this file: the two statement forms must not be able
to disagree. Two passes answering "may I spell this as `X.f`?" differently is
the bug (round 7 lost a round to exactly that shape in `_fix_select` /
`_strip_dangling_default`). Round 2 of the repair then made the ONE function
two-moded, because sharing the read decision verbatim was wrong in BOTH
directions:

  * a WRITE needs a fact a read does not: ASSIGNABILITY. The field-row clause
    proves ownership only, so `_static_field_row` admits `static readonly`
    fields (CS0198) and get-only auto-property backing fields, whose access
    spelling is the property (CS0200). `_sf_unwritable` refuses both, on the
    store form only (F1);
  * a READ needs a fact a store does not: the `System.Type`/klass deny set
    exists so a read never turns a Type INSTANCE member into a field read. A
    store cannot be a Type member access at all, so the deny set is read-only
    (F2), and a store may likewise keep a constructed-generic type text
    (`Vector<int>.f = v;` is valid C#, `typeof(Vector<int>).f = v;` is not).

The stubs model the PRODUCTION metadata shape, not a friendlier one, because
the shapes differ per table: FIELD and METHOD rows hold decoded `str` names
while PROPERTY rows are raw int tuples into the string table (which is what
`auto_property_maps`/`_sf_unwritable` must read), and a TypeDef carries its
own `index`. A stub friendlier than that is how an inert gate stayed green in
round 7.
"""
import inspect
from types import SimpleNamespace as NS

import pytest

from il2cpp import Decompiler
from il2cpp.csharp import FA_INITONLY, FA_STATIC
from il2cpp.dec import textpass as textpass_mod
from il2cpp.dec.textpass import _TextPassMixin as TP

CP_TY = (0, 0x08 << 16)                      # System.Int32, no attributes
STATIC_INT = (0, (0x08 << 16) | FA_STATIC)   # static int
INSTANCE_REF = (0, 0x12 << 16)               # a class-typed instance field
STATIC_RO = (0, (0x08 << 16) | FA_STATIC | FA_INITONLY)   # static readonly

WIDGET, HOLDER, BARE, OUTER = 20, 30, 60, 70
NESTED_TIP, TYPE_TD, DERIVED_OF_WIDGET = 80, 90, 40
VECTOR = 15                                  # `Vector`1`, a generic type
MAP = 16                                     # `Map`2`, a rank-2 generic
ROW_COUNT, ROW_VALUE, ROW_NAME = 100, 101, 102
ROW_TAG, ROW_EPS, ROW_NESTED_EPS = 110, 120, 130
ROW_DERIVED_BASE_ONLY = 140
ROW_RO, ROW_GETONLY, ROW_SETTABLE = 103, 104, 105
ROW_SCOUNT = 164                              # a static on Vector1 (a generic)
ROW_MAP_COUNT = 166                          # a static on Map2 (arity 2)
ROW_DELIMITER = 165                          # a static field on System.Type


def _td(ns, name, field_start, field_count, parent=-1, **kw):
    return NS(namespace=ns, name=name, field_start=field_start,
              field_count=field_count, parent=parent, is_valuetype=False,
              property_count=0, event_count=0, nested_count=0, nested_start=0,
              method_start=0, method_count=0, **kw)


def _stub(current_td=None, *, shadow_nested=False, shadow_method=None,
          type_props=()):
    """A Decompiler carrying only the metadata the proof reads.

    PRODUCTION shapes, each one load-bearing:
      * FIELD and METHOD rows already hold decoded `str` names
        (`Metadata` calls `getstr` while parsing them), and `getstr` accepts
        only string-table INDICES -- so `getstr(field.name)` raises;
      * PROPERTY rows are raw `<5i` tuples whose [0] is a string-table index
        (`Metadata.properties` stores the struct as read), which is why
        `auto_property_maps` -- and therefore `_storage_name`'s auto-property
        respelling and `_sf_unwritable` -- can only work through `getstr`;
      * a TypeDef carries its own `index` (`auto_property_maps` keys on it).
    A stub friendlier than this is how an inert gate stayed green in round 7.
    """
    strings = []

    def stridx(text):
        strings.append(text)
        return len(strings) - 1

    tds = [_td('', '', 0, 0) for _ in range(100)]
    fields = [NS(name='', type=0) for _ in range(200)]
    types = [None] * 12
    types[0], types[1], types[2] = CP_TY, STATIC_INT, INSTANCE_REF
    types[3] = STATIC_RO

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

    # -- the WRITE-only facts (F1): a static readonly field and a get-only
    # static auto-property, both PROVED by the ownership clause
    tds[WIDGET].field_count = 6
    fields[ROW_RO] = NS(name='ro', type=3)                     # static readonly
    fields[ROW_GETONLY] = NS(name='<Get>k__BackingField', type=1)
    fields[ROW_SETTABLE] = NS(name='<Set>k__BackingField', type=1)
    # ... properties: (name idx, getter, setter, attrs, token). An
    # auto-property always has a getter; `Get` has NO setter (CS0200),
    # `Set` does (assignable).
    tds[WIDGET].property_count = 2
    tds[WIDGET].property_start = 0
    tds[WIDGET].method_count = 3
    tds[WIDGET].method_start = 2
    # `Vector`1`: a constructed generic whose metadata arity name the store
    # resolves, the shape the READ matcher cannot parse
    tds[VECTOR] = _td('', 'Vector`1', ROW_SCOUNT, 1)
    fields[ROW_SCOUNT] = NS(name='s_count', type=1)
    tds[MAP] = _td('', 'Map`2', ROW_MAP_COUNT, 1)
    fields[ROW_MAP_COUNT] = NS(name='count', type=1)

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

    # System.Type: the deny surface is DERIVED from these rows (a real static
    # field called `Delimiter` too -- writing it is legal C#)
    tds[TYPE_TD] = _td('System', 'Type', ROW_DELIMITER, 1)
    fields[ROW_DELIMITER] = NS(name='Delimiter', type=1)
    tds[TYPE_TD].property_count = len(type_props)
    tds[TYPE_TD].property_start = 0
    tds[TYPE_TD].method_count = 1
    tds[TYPE_TD].method_start = 0

    for i, td in enumerate(tds):
        td.index = i

    offsets = {WIDGET: [0x10, 0x18], HOLDER: [0x10], BARE: [0x10],
               DERIVED_OF_WIDGET: [0x10], OUTER: [0x10], TYPE_TD: [0x10],
               VECTOR: [0x10], MAP: [0x10]}
    chains = {WIDGET: (WIDGET,), HOLDER: (HOLDER,), BARE: (BARE,),
              DERIVED_OF_WIDGET: (DERIVED_OF_WIDGET, WIDGET),
              OUTER: (OUTER,), TYPE_TD: (TYPE_TD,), VECTOR: (VECTOR,),
              MAP: (MAP,)}
    smap = {WIDGET: {0x10: ('count', 1), 0x18: ('Name', 1)},
            HOLDER: {0x10: ('Tag', 1)}, BARE: {0x10: ('eps', 1)},
            DERIVED_OF_WIDGET: {0x10: ('count', 1)},
            VECTOR: {0x10: ('s_count', 1)},
            MAP: {0x10: ('count', 1)}}
    # methods[0] is System.Type's own; Widget's two accessors follow
    method_rows = [NS(name='Finalize'), NS(name=shadow_method or 'NoShadow')]
    method_rows.append(NS(name='get_Get'))
    method_rows.append(NS(name='set_Set'))
    method_rows.append(NS(name='get_Set'))
    prop_rows = [((stridx('Get')), 1, -1, 0, 0),
                 ((stridx('Set')), 3, 2, 0, 0)]
    prop_rows.extend(((stridx(p), 1, 2, 0, 0) for p in type_props))

    class _Meta:
        def __init__(self):
            self.typedefs = tds
            self.fields = fields
            self.properties = prop_rows
            self.events = []
            self.nested_types = nested_rows
            self.methods = method_rows
            self.strings = strings
            self.getstr_calls = 0

        def getstr(self, c):
            self.getstr_calls += 1
            if isinstance(c, str):
                raise TypeError('Metadata.getstr takes a string-table index')
            return self.strings[c]

        def type_fields(self, td):
            return list(range(td.field_start, td.field_start + td.field_count))

        def type_methods(self, td):
            return list(range(td.method_start,
                              td.method_start + td.method_count))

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
    """Both statement forms, decided one way; returns (read, store) outputs.

    Only for the shapes where the two modes agree -- which is every shape
    except the two write-only facts (assignability, F1) and the one
    write-only spelling freedom (a constructed-generic type text, F2).
    """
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


def _forms(name, ty, **kw):
    """`(read output, store output)` for one shape, undecided."""
    dec = _stub(**kw)
    read = dec._spell_static_fields([_read(name, ty)])[0]
    store = dec._spell_static_fields([_store(name, ty)])[0]
    return read, store


# ===========================================================================
# 1. ONE PREDICATE, TWO MODES: the read form and the store form cannot
# disagree except on the facts only one of them needs
# ===========================================================================


@pytest.mark.parametrize('name,ty,enclosing,read_ok,store_ok,why', [
    ('count', 'MyGame.Widget', WIDGET, True, True, 'the one static FieldDef of X'),
    ('Tag', 'Other.Holder', WIDGET, True, True, 'a bare-spelled type, dotted owner'),
    ('eps', 'Single', BARE, True, True, 'the WHOLE body belongs to the spelled type'),
    ('Set', 'MyGame.Widget', WIDGET, True, True, 'W: the property HAS a setter'),
    ('value', 'MyGame.Widget', WIDGET, False, False, 'an INSTANCE field, not a static'),
    ('count', 'No.Such.Type', WIDGET, False, False, 'no unique TypeDef for the text'),
    ('count', 'MyGame.Derived', WIDGET, False, False, 'an ancestor also carries `count`'),
    ('count', 'MyGame.Widget', OUTER, False, False, 'the enclosing type shadows `MyGame`'),
    ('GetField', 'MyGame.Widget', WIDGET, False, False, 'no static field of that name'),
    # F1: the field-row clause proves OWNERSHIP; these are not assignable
    ('ro', 'MyGame.Widget', WIDGET, True, False, 'W: `static readonly` is CS0198'),
    ('Get', 'MyGame.Widget', WIDGET, True, False, 'W: a get-only auto-property is CS0200'),
    # F2: the deny set is READ-only -- a store cannot be a Type member read
    ('Name', 'MyGame.Widget', WIDGET, False, True, 'R: a Type surface name, but also a real static field'),
    ('Delimiter', 'System.Type', WIDGET, False, True, 'R: `System.Type.Delimiter` is a real static field'),
])
def test_the_store_form_is_decided_by_the_read_paths_proof(name, ty, enclosing,
                                                           read_ok, store_ok,
                                                           why):
    """One decision, two modes: every clause the forms share fires for both,
    and the only differences are the ones the modes name."""
    read, store = _forms(name, ty, current_td=enclosing)
    assert (read != _read(name, ty)) == read_ok, read
    assert (store != _store(name, ty)) == store_ok, store
    if read_ok:
        assert read == 'x = %s.%s;' % (ty, name), read
    if store_ok:
        assert store == '%s.%s = 0;' % (ty, name), store


def test_the_only_shapes_a_store_accepts_and_a_read_refuses_are_the_write_only_facts():
    """The sweep behind the table above: `moved_read` is a SUBSET of
    `moved_store`, and the difference is exactly the shapes whose refusal
    comes from a READ-only clause.

    A second, private store predicate would show up here as an extra
    difference -- most obviously as a store that moves where the read keeps
    `typeof(...)` for a reason that is not one of the two modes' facts.
    """
    dec = _stub(current_td=HOLDER)      # a clean enclosing type: no shadows
    # (name, type text, mode) -- the mode is the ONE fact that makes the two
    # forms differ: 'W' a write-only assignability refusal, 'R' a read-only
    # deny-set refusal.
    shapes = [
        ('count', 'MyGame.Widget', None),
        ('value', 'MyGame.Widget', None),
        ('Tag', 'Other.Holder', None),
        ('eps', 'Single', None),
        ('Set', 'MyGame.Widget', None),         # the property has a setter
        ('ro', 'MyGame.Widget', 'W'),           # static readonly: CS0198
        ('Get', 'MyGame.Widget', 'W'),          # get-only auto-property: CS0200
        ('Name', 'MyGame.Widget', 'R'),         # deny set is read-only
        ('Delimiter', 'System.Type', 'R'),
        ('GetField', 'MyGame.Widget', None),
        ('initialized', 'MyGame.Widget', None),
        ('__static_fields', 'MyGame.Widget', None),
        ('eps', 'MyGame.Single', None),
        ('count', 'No.Such.Type', None),
        ('count', 'MyGame.Derived', None),
        ('count', 'a.b.c.d.e', None),
    ]
    read_lines = [_read(n, t) for n, t, _w in shapes]
    store_lines = [_store(n, t) for n, t, _w in shapes]
    read_out = dec._spell_static_fields(list(read_lines))
    store_out = dec._spell_static_fields(list(store_lines))
    moved_read = {i for i, (a, b) in enumerate(zip(read_lines, read_out))
                  if a != b}
    moved_store = {i for i, (a, b) in enumerate(zip(store_lines, store_out))
                   if a != b}
    assert moved_store, 'the sweep must move SOMETHING or it proves nothing'
    # the store's extra accepts are EXACTLY the read-only deny-set shapes...
    assert moved_store - moved_read == {i for i, (_n, _t, w) in enumerate(shapes)
                                        if w == 'R'}
    # ... and the read's extra accepts are EXACTLY the write-only refusals
    assert moved_read - moved_store == {i for i, (_n, _t, w) in enumerate(shapes)
                                        if w == 'W'}
    # every other shape is decided the same way by both forms
    assert moved_read & moved_store == {
        i for i, (_n, _t, w) in enumerate(shapes) if w is None and i in
        {j for j, (a, b) in enumerate(zip(store_lines, store_out)) if a != b}}


def test_the_store_is_not_special_cased_anywhere_in_the_module():
    """The pin against a second predicate: one decision function, with a
    `write` mode; no second store matcher that decides.

    Re-introducing a store regex that spells `X.f` without `_sf_proof` (the
    round-8 `_TYPEOF_KSTORE_RX` deletion) fails here, and so does a second
    `_sf_proof`-shaped function.
    """
    assert not hasattr(TP, '_TYPEOF_KSTORE_RX')
    src = inspect.getsource(textpass_mod)
    assert '_TYPEOF_KSTORE_RX =' not in src
    # ONE decision, with an explicit mode
    assert 'write' in inspect.signature(TP._sf_proof).parameters
    assert sorted(n for n in dir(TP) if n.startswith('_sf_proof')) == \
        ['_sf_proof']
    # the recognizers only ask the question: the read matcher and the
    # constructed-generic store scanner both feed `_sf_proof`
    assert hasattr(TP, '_SFSPELL_MEMBER_RX')
    assert 'typeof\\(' in TP._SFSPELL_MEMBER_RX.pattern
    sites = TP._sf_generic_write_sites(_stub(current_td=WIDGET),
                                       'typeof(Vector<int>).s_count = 0;')
    assert sites and all(len(s) == 4 and isinstance(s[2], str)
                         for s in sites), sites
    # the only remaining typeof-store rule answers a DIFFERENT question: a
    # blob store with no field name at offset 0 cannot be an lvalue at all
    # and becomes a comment -- it never mints `X.f`
    assert '_TYPEOF_STORE_0_RX' in src


def test_the_store_decision_reaches_the_shared_predicate_by_name():
    """The store line is handed to `_sf_proof` as (type text, member, write)
    -- the same call the read line makes, with the statement form as the
    mode. A private copy of the decision would not appear here."""
    dec = _stub(current_td=WIDGET)
    seen = []
    orig = TP._sf_proof

    def spy(self, ty, member, off, scope, members, write=False):
        seen.append((ty, member, off, write))
        return orig(self, ty, member, off, scope, members, write=write)

    TP._sf_proof = spy
    try:
        assert dec._spell_static_fields([_store('count', 'MyGame.Widget')]) == \
            ['MyGame.Widget.count = 0;']
    finally:
        TP._sf_proof = orig
    assert seen == [('MyGame.Widget', 'count', None, True)], seen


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


# ===========================================================================
# 1b. THE WRITE-ONLY FACTS (F1): ownership is not assignability
# ===========================================================================


def test_a_write_to_a_static_readonly_field_is_refused():
    """`FA_INITONLY` is CS0198. The ownership clause admits the row (that is
    the gap round 2 closes), so the refusal has to come from the write leg --
    and the READ of the same field stays legal and keeps rewriting."""
    dec = _stub(current_td=WIDGET)
    assert dec._static_field_row(WIDGET, 'ro') == (WIDGET, ROW_RO)
    assert dec._sf_unwritable((WIDGET, ROW_RO)) is True
    store = _store('ro', 'MyGame.Widget')
    assert dec._spell_static_fields([store]) == [store]
    assert dec._spell_static_fields([_read('ro', 'MyGame.Widget')]) == \
        ['x = MyGame.Widget.ro;']


def test_a_write_to_a_get_only_auto_property_is_refused():
    """The backing field's access spelling is the PROPERTY (`_storage_name`),
    so a store would be `MyGame.Widget.Get = 0;` -- CS0200 for a get-only
    auto-property. The field row proves; the write leg refuses."""
    dec = _stub(current_td=WIDGET)
    from il2cpp.csharp import auto_property_name
    il = dec.L.il
    # evidence is real on the production property-row shape (int cells)
    assert auto_property_name(il, ROW_GETONLY) == 'Get'
    assert auto_property_name(il, ROW_SETTABLE) == 'Set'
    assert dec._sf_has_setter(WIDGET, 'Get') is False
    assert dec._sf_has_setter(WIDGET, 'Set') is True
    assert dec._static_field_row(WIDGET, 'Get') == (WIDGET, ROW_GETONLY)
    assert dec._sf_unwritable((WIDGET, ROW_GETONLY)) is True
    store = _store('Get', 'MyGame.Widget')
    assert dec._spell_static_fields([store]) == [store]
    # the read of the same property stays legal
    assert dec._spell_static_fields([_read('Get', 'MyGame.Widget')]) == \
        ['x = MyGame.Widget.Get;']
    # ... and the property that DOES have a setter is writable
    assert dec._spell_static_fields([_store('Set', 'MyGame.Widget')]) == \
        ['MyGame.Widget.Set = 0;']


def test_the_write_gates_are_not_inert_on_the_production_shape():
    """Round 7's lesson applied to the new clause: the evidence must be
    non-empty on the shape the fixtures really have (decoded `str` field
    names, int-indexed property rows), or the gate is green and dead."""
    from il2cpp.csharp import FA_INITONLY as INIT, field_attrs
    dec = _stub(current_td=WIDGET)
    il, meta = dec.L.il, dec.L.meta
    assert field_attrs(il, meta.fields[ROW_RO]) & INIT          # readonly
    assert not field_attrs(il, meta.fields[ROW_COUNT]) & INIT   # plain static
    # one refusal per clause, one accept -- a gate that always says the same
    # thing would still pass a single-shape test
    assert dec._sf_unwritable((WIDGET, ROW_RO)) is True          # INITONLY
    assert dec._sf_unwritable((WIDGET, ROW_GETONLY)) is True     # no setter
    assert dec._sf_unwritable((WIDGET, ROW_SETTABLE)) is False   # setter
    assert dec._sf_unwritable((WIDGET, ROW_COUNT)) is False      # plain field


def test_the_write_gates_decline_without_metadata():
    """No `il` is no evidence: a store must not be admitted on it."""
    dec = Decompiler.__new__(Decompiler)
    assert dec._sf_unwritable((WIDGET, ROW_COUNT)) is True
    assert dec._sf_has_setter(WIDGET, 'Set') is False


def test_the_statement_form_classifier_reads_comparisons_as_reads():
    """`_sf_write_tail` is the recognizer the mode is chosen with: a
    comparison must never be handed to the write leg."""
    dec = _stub(current_td=WIDGET)
    cases = [('f = 0;', True), ('f  =  0;', True), ('f += 1;', True),
             ('f -= 1;', True), ('f *= 1;', True), ('f /= 1;', True),
             ('f %= 1;', True), ('f &= 1;', True), ('f |= 1;', True),
             ('f ^= 1;', True), ('f <<= 1;', True), ('f >>= 1;', True),
             ('f++;', True), ('f--;', True),
             ('f == 0;', False), ('f != 0;', False), ('f <= 0;', False),
             ('f >= 0;', False), ('f > 0;', False), ('f < 0;', False),
             ('f.x', False), ('f;', False), ('f)', False)]
    for text, write in cases:
        assert dec._sf_write_tail(text, 1) is write, text


def test_a_compound_assignment_takes_the_write_leg_too():
    """`+=` / `++` are writes as much as `=` is, so the assignability fact
    applies to them: a writable static rewrites, a readonly one refuses."""
    dec = _stub(current_td=WIDGET)
    assert dec._spell_static_fields(['typeof(MyGame.Widget).count += 1;']) == \
        ['MyGame.Widget.count += 1;']
    assert dec._spell_static_fields(['typeof(MyGame.Widget).count++;']) == \
        ['MyGame.Widget.count++;']
    for line in ('typeof(MyGame.Widget).ro += 1;',
                 'typeof(MyGame.Widget).ro++;',
                 'typeof(MyGame.Widget).Get += 1;'):
        assert dec._spell_static_fields([line]) == [line], line


# ===========================================================================
# 1c. THE WRITE-ONLY SPELLING FREEDOM (F2): a store may keep a constructed
#     generic type text, because it is already the C# spelling it will emit
# ===========================================================================


def test_a_store_keeps_a_constructed_generic_type_text():
    """Pre-round-8 HEAD emitted `Vector<int>.s_count = 1;` (valid C#) for
    this shape; the read-only matcher cost it. The store leg keeps the text
    and proves ownership through the metadata arity name `` `N ``."""
    dec = _stub(current_td=WIDGET)
    got = dec._render(['typeof(Vector<int>).s_count = 1;'])
    assert got == ['Vector<int>.s_count = 1;'], got
    # a rank-2 shape counts TOP-LEVEL arguments, not commas at any depth
    got = dec._render(['typeof(Map<string, List<int>>).count = 1;'])
    assert got == ['Map<string, List<int>>.count = 1;'], got
    # the instantiation does not change ownership: the field lives on the
    # generic definition row, and the emitted text keeps the instantiation
    assert dec._render(['typeof(Vector<string>).s_count = 1;']) == \
        ['Vector<string>.s_count = 1;']


def test_the_read_of_a_constructed_generic_still_declines():
    """The read leg still needs a nameable, closed type text: `Vector<int>.f`
    as a READ could bind an instance member through a type name, which is why
    `_SFSPELL_TYPE_RX` exists. The store leg's freedom is exactly the store's.
    """
    read = 'x = typeof(Vector<int>).s_count;'
    assert _spell([read], current_td=WIDGET) == [read]


def test_a_generic_store_still_proves_ownership_and_the_collision_gates():
    line = 'typeof(Vector<int>).s_count = 1;'
    # no such field on the generic definition row
    assert _spell(['typeof(Vector<int>).nosuch = 1;'],
                  current_td=WIDGET) == ['typeof(Vector<int>).nosuch = 1;']
    # an arity that no TypeDef row carries (`Vector`2` does not exist)
    assert _spell(['typeof(Vector<int, int>).s_count = 1;'],
                  current_td=WIDGET) == \
        ['typeof(Vector<int, int>).s_count = 1;']
    # a local named like the type text's binding segment
    dec = _stub(current_td=WIDGET)
    dec._var_types['Vector'] = INSTANCE_REF
    assert dec._spell_static_fields([line]) == [line]
    # a member of the enclosing type with that name
    dec2 = _stub(current_td=OUTER, shadow_method='Vector')
    assert dec2._spell_static_fields([line]) == [line]
    # control: the same store with no shadow proves
    assert _spell([line], current_td=WIDGET) == ['Vector<int>.s_count = 1;']


def test_a_generic_store_whose_type_text_is_not_c_sharp_declines():
    """The kept text becomes the emitted LHS, so it must BE a C# spelling."""
    for ty in ('Vector`1', 'Vector<int>[]', 'Vector<int>?', 'Vector<>',
               'Vector<int,>', 'Vector<int', 'Vector<int>>', 'int', 'a..b'):
        line = 'typeof(%s).s_count = 1;' % ty
        assert _spell([line], current_td=WIDGET) == [line], ty


def test_the_generic_store_also_refuses_an_unassignable_field():
    line = 'typeof(Vector<int>).nosuchreadonly = 1;'
    dec = _stub(current_td=WIDGET)
    assert dec._spell_static_fields([line]) == [line]


def test_the_generic_store_needs_the_shared_predicate(monkeypatch):
    """Fail-if-reverted for the store-only spelling freedom: neutralise the
    shared predicate and the generic store refuses too (its acceptance must
    never come from the matcher)."""
    dec = _stub(current_td=WIDGET)
    line = 'typeof(Vector<int>).s_count = 1;'
    assert dec._spell_static_fields([line]) == ['Vector<int>.s_count = 1;']
    monkeypatch.setattr(TP, '_sf_proof', lambda *a, **k: None)
    assert dec._spell_static_fields([line]) == [line]


def test_a_store_to_a_read_only_deny_set_name_is_admitted_while_the_read_is_not():
    """F2 receipt: `Widget` really does declare a static field called `Name`,
    and `System.Type` really does declare `Delimiter`. The deny set exists so a
    READ does not turn a `System.Type` INSTANCE member into a field read; a
    store cannot be a Type member access at all, so on the store form the
    field-row proof is the whole name proof. Both shapes then spell valid C#
    (`MyGame.Widget.Name = 1;`) where the read leg keeps `typeof(...)`.
    """
    dec = _stub(current_td=WIDGET)
    assert dec._static_field_row(WIDGET, 'Name') == (WIDGET, ROW_NAME)
    assert dec._static_field_row(TYPE_TD, 'Delimiter') == (TYPE_TD,
                                                           ROW_DELIMITER)
    for ty, mem in (('MyGame.Widget', 'Name'), ('System.Type', 'Delimiter')):
        read = _read(mem, ty)
        assert dec._spell_static_fields([read]) == [read]
        store = _store(mem, ty)
        assert dec._spell_static_fields([store]) == ['%s.%s = 0;' % (ty, mem)]
    # every OTHER surface name still declines on the store form too: there is
    # no static field of that name, so the ownership clause refuses it
    for mem in ('FullName', 'GetField', 'GetFields', 'initialized',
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


def test_a_store_inside_a_SAME_LINE_string_or_comment_is_never_rewritten():
    """What the masking actually proves: a literal or a comment ON THE SAME
    LINE is blanked before the scan. Multi-line block comments and verbatim
    strings are NOT covered -- see the documented limits below, which are
    xfail receipts rather than a claim that "a comment is never rewritten".
    """
    dec = _stub(current_td=WIDGET)
    lines = ['object obj1 = "typeof(MyGame.Widget).count = 0;";',
             '// typeof(MyGame.Widget).count = 0;',
             _store('count', 'MyGame.Widget')]
    got = dec._spell_static_fields(list(lines))
    assert got[0] == lines[0] and got[1] == lines[1]
    assert got[2] == 'MyGame.Widget.count = 0;'


# ------------------------------------------------ DOCUMENTED KNOWN LIMITS
#
# `_mask_line_spans(line, False)` starts every line with "not inside a block
# comment", and a verbatim/raw string literal that spans lines is not tracked
# either, so a `typeof(X).f = v;`-shaped line INSIDE a multi-line comment or
# string is treated as code and rewritten. Both are pre-existing (identical
# on the pre-round-8 arm, which rewrote the same lines), LATENT in the trees
# measured so far, and NOT a property this pass proves -- so they are pinned
# as strict xfail: the assertion is the DESIRED behaviour, it fails today,
# and it must turn into an XPASS (and then be deleted) only when the pass
# grows real multi-line masking.


@pytest.mark.xfail(strict=True, reason='multi-line block comments are not tracked')
def test_KNOWN_LIMIT_a_store_inside_a_multiline_block_comment_is_rewritten():
    dec = _stub(current_td=WIDGET)
    lines = ['/* a note', _store('count', 'MyGame.Widget'), '*/']
    assert dec._spell_static_fields(list(lines)) == lines


@pytest.mark.xfail(strict=True, reason='multi-line verbatim strings are not tracked')
def test_KNOWN_LIMIT_a_store_inside_a_multiline_verbatim_string_is_rewritten():
    dec = _stub(current_td=WIDGET)
    lines = ['object obj1 = @"first line', _store('count', 'MyGame.Widget'),
             'last line";']
    assert dec._spell_static_fields(list(lines)) == lines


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

    def deny(self, ty, member, off, scope, members, write=False):
        seen.append((ty, member, write))
        return None

    monkeypatch.setattr(TP, '_sf_proof', deny)
    assert dec._render([line]) == [line]          # byte-identical decline
    assert seen == [('MyGame.Widget', 'count', True)], seen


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
