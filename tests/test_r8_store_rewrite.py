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

# field/type attributes: the low 16 bits ARE FieldAttributes, access mask
# included (`attrs & 7`: 1 private, 3 assembly, 4 protected, 6 public). A
# mask of 0 is compiler-controlled and must decline, so the stubs spell it.
PUB, PRIV, ASM, PROT = 6, 1, 3, 4
CP_TY = (0, 0x08 << 16)                      # System.Int32, no attributes
STATIC_INT = (0, (0x08 << 16) | FA_STATIC | PUB)      # public static int
STATIC_PRIV = (0, (0x08 << 16) | FA_STATIC | PRIV)    # private static int
STATIC_ASM = (0, (0x08 << 16) | FA_STATIC | ASM)      # internal static int
STATIC_PROT = (0, (0x08 << 16) | FA_STATIC | PROT)    # protected static int
INSTANCE_REF = (0, 0x12 << 16 | PUB)         # a class-typed instance field
STATIC_RO = (0, (0x08 << 16) | FA_STATIC | FA_INITONLY | PUB)  # static readonly

WIDGET, HOLDER, BARE, OUTER = 20, 30, 60, 70
NESTED_TIP, TYPE_TD, DERIVED_OF_WIDGET = 80, 90, 40
VECTOR = 15                                  # `Vector`1`, a generic type
MAP = 16                                     # `Map`2`, a rank-2 generic
NESTED_HOLDER = 17                           # nested inside HOLDER
NESTED_DEEP = 18                             # nested inside NESTED_HOLDER
NESTED_DERIVED = 19                          # nested inside DERIVED_OF_WIDGET
NESTED_WIDGET = 21                           # nested inside WIDGET
ROW_COUNT, ROW_VALUE, ROW_NAME = 100, 101, 102
ROW_TAG, ROW_EPS, ROW_NESTED_EPS = 110, 120, 130
ROW_DERIVED_BASE_ONLY = 140
ROW_PRIV, ROW_ASM, ROW_PROT = 111, 112, 113
ROW_WPRIV = 106                       # Widget's private static
ROW_WPROT = 107                      # Widget's protected static
ROW_PRIVPROP, ROW_PRIVSET = 108, 114
ROW_RO, ROW_GETONLY, ROW_SETTABLE = 103, 104, 105
# each TypeDef owns its own contiguous field island
ROW_SCOUNT, ROW_VRO, ROW_VGETONLY = 170, 171, 172   # Vector`1`'s statics
ROW_MAP_COUNT = 175                                 # Map`2`'s static
ROW_DELIMITER, ROW_BINDER = 180, 181  # Type: readonly + private/writable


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
    types[4], types[5], types[6] = STATIC_PRIV, STATIC_ASM, STATIC_PROT

    # the type whose static field a proved spelling must name
    tds[WIDGET] = _td('MyGame', 'Widget', 100, 3)
    fields[ROW_COUNT] = NS(name='count', type=1)      # static
    fields[ROW_VALUE] = NS(name='value', type=2)      # instance
    fields[ROW_NAME] = NS(name='Name', type=1)        # static, Type-surface
    tds[HOLDER] = _td('Other', 'Holder', 110, 4)
    fields[ROW_TAG] = NS(name='Tag', type=1)             # public
    fields[ROW_PRIV] = NS(name='priv', type=4)           # private
    fields[ROW_ASM] = NS(name='asm', type=5)             # internal
    fields[ROW_PROT] = NS(name='prot', type=6)           # protected
    tds[BARE] = _td('', 'Single', 120, 1)
    fields[ROW_EPS] = NS(name='eps', type=1)
    # Derived : Widget, and it HIDES `count` -> the owner is ambiguous
    tds[DERIVED_OF_WIDGET] = _td('MyGame', 'Derived', 140, 1,
                                 parent=WIDGET)
    fields[ROW_DERIVED_BASE_ONLY] = NS(name='count', type=1)

    # -- the WRITE-only facts (F1): a static readonly field and a get-only
    # static auto-property, both PROVED by the ownership clause
    tds[WIDGET].field_count = 9
    fields[ROW_RO] = NS(name='ro', type=3)                     # static readonly
    fields[ROW_GETONLY] = NS(name='<Get>k__BackingField', type=1)
    fields[ROW_SETTABLE] = NS(name='<Set>k__BackingField', type=1)
    fields[ROW_WPRIV] = NS(name='wpriv', type=4)               # private static
    fields[ROW_WPROT] = NS(name='wprot', type=6)               # protected static
    # an auto-property whose SETTER IS PRIVATE (`X.Prop = v` is CS0272)
    fields[ROW_PRIVPROP] = NS(name='<Priv>k__BackingField', type=1)
    # ... properties: (name idx, getter, setter, attrs, token). An
    # auto-property always has a getter; `Get` has NO setter (CS0200),
    # `Set` does (assignable).
    tds[WIDGET].property_count = 3
    tds[WIDGET].property_start = 0
    tds[WIDGET].method_count = 4
    tds[WIDGET].method_start = 2
    # `Vector`1`: a constructed generic whose metadata arity name the store
    # resolves, the shape the READ matcher cannot parse. It carries the same
    # two write-only refusals a generic owner can have -- a `static readonly`
    # field and a get-only static auto-property -- so the generic-store pins
    # test assignability and not merely a missing field.
    tds[VECTOR] = _td('', 'Vector`1', ROW_SCOUNT, 3)
    fields[ROW_SCOUNT] = NS(name='s_count', type=1)
    fields[ROW_VRO] = NS(name='s_ro', type=3)                  # static readonly
    fields[ROW_VGETONLY] = NS(name='<VGet>k__BackingField', type=1)
    tds[VECTOR].property_count = 1
    tds[VECTOR].property_start = 3          # after WIDGET's three rows
    tds[VECTOR].method_count = 1
    tds[VECTOR].method_start = 5            # after WIDGET's accessors
    tds[MAP] = _td('', 'Map`2', ROW_MAP_COUNT, 1)
    fields[ROW_MAP_COUNT] = NS(name='count', type=1)
    # a type NESTED inside Holder, and a type nested inside THAT: C# gives a
    # nested type the enclosing type's private access at any depth. The fact
    # comes from the owner table below, never from `declaring`.
    tds[NESTED_HOLDER] = _td('Other', 'NestedInHolder', 115, 1)
    fields[115] = NS(name='', type=0)
    tds[NESTED_DEEP] = _td('Other', 'DeepInNested', 116, 1)
    fields[116] = NS(name='', type=0)

    # the type the body belongs to, and the members that shadow a spelling.
    # It declares a FIELD named `MyGame`: C# binds `MyGame.Widget` to that
    # member, not to the namespace, so a spelling starting with `MyGame`
    # cannot be proved from inside this type.
    tds[OUTER] = _td('MyGame', 'Outer', 150, 1)
    fields[150] = NS(name='MyGame', type=2)
    # THE OWNER TABLE, exactly the production shape: a flat `nested_types`
    # list ranged by each owner's `nested_start`/`nested_count`. `declaring`
    # stays at its default (-1): on production metadata that field is an
    # Il2CppType index and must never be the fact source, so a stub that
    # hard-coded it would be measuring the stub (round 4's blocker).
    nested_rows = [NESTED_HOLDER, NESTED_DEEP]
    tds[HOLDER].nested_start, tds[HOLDER].nested_count = 0, 1
    tds[NESTED_HOLDER].nested_start, tds[NESTED_HOLDER].nested_count = 1, 1
    tds[OUTER].nested_start = len(nested_rows)
    if shadow_nested:
        tds[NESTED_TIP] = _td('MyGame', 'Single', 130, 1)
        fields[ROW_NESTED_EPS] = NS(name='eps', type=1)
        nested_rows.append(NESTED_TIP)
    tds[OUTER].nested_count = len(nested_rows) - tds[OUTER].nested_start
    tds[OUTER].method_count = 1 if shadow_method else 0
    tds[OUTER].method_start = 1          # methods[0] is System.Type's own
    # a type nested inside the DERIVED type: it has the derived type's
    # protected access to the BASE (`Derived : Widget`, `NestedInDerived`
    # nested in Derived), which the body's base chain alone never shows
    tds[NESTED_DERIVED] = _td('MyGame', 'NestedInDerived', 117, 1,
                              parent=DERIVED_OF_WIDGET)
    fields[117] = NS(name='', type=0)
    tds[DERIVED_OF_WIDGET].nested_start = len(nested_rows)
    nested_rows.append(NESTED_DERIVED)
    tds[DERIVED_OF_WIDGET].nested_count = 1
    # ... and a type nested directly inside Widget itself (cell 1)
    tds[NESTED_WIDGET] = _td('MyGame', 'NestedInWidget', 118, 1)
    fields[118] = NS(name='', type=0)
    tds[WIDGET].nested_start = len(nested_rows)
    nested_rows.append(NESTED_WIDGET)
    tds[WIDGET].nested_count = 1

    # System.Type: the deny surface is DERIVED from these rows (a real static
    # field called `Delimiter` too -- writing it is legal C#)
    tds[TYPE_TD] = _td('System', 'Type', ROW_DELIMITER, 2)
    fields[ROW_DELIMITER] = NS(name='Delimiter', type=3)   # static readonly
    fields[ROW_BINDER] = NS(name='s_defaultBinder', type=4)  # private, writable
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
    smap = {WIDGET: {0x10: ('count', 1), 0x18: ('Name', 1),
                     0x20: ('ro', 1)},
            HOLDER: {0x10: ('Tag', 1)}, BARE: {0x10: ('eps', 1)},
            DERIVED_OF_WIDGET: {0x10: ('count', 1)},
            VECTOR: {0x10: ('s_count', 1)},
            MAP: {0x10: ('count', 1)}}
    # methods[0] is System.Type's own; Widget's two accessors follow
    method_rows = [NS(name='Finalize', flags=PUB),
                   NS(name=shadow_method or 'NoShadow', flags=PUB)]
    method_rows.append(NS(name='get_Get', flags=PUB))
    method_rows.append(NS(name='set_Set', flags=PUB))
    method_rows.append(NS(name='get_Set', flags=PUB))
    method_rows.append(NS(name='get_VGet', flags=PUB))   # Vector's get-only
    method_rows.append(NS(name='get_Priv', flags=PUB))
    method_rows.append(NS(name='set_Priv', flags=PRIV))   # PRIVATE setter
    # `flags` is the CLI MethodAttributes word (access mask in bits 0-2), the
    # same field `emitter.emit_property` reads to spell `{ get; private set; }`.
    # accessor indices are RELATIVE to the type's method range, exactly as the
    # production rows are (`Emitter._rel_method` reads them the same way):
    # Widget.method_start is 2, Vector's is 5.
    prop_rows = [((stridx('Get')), 0, -1, 0, 0),     # mi 2 get_Get
                 ((stridx('Set')), 2, 1, 0, 0),      # mi 4 get_Set / 3 set_Set
                 ((stridx('Priv')), 4, 5, 0, 0),     # mi 6 get_Priv / 7 set_Priv
                 ((stridx('VGet')), 0, -1, 0, 0)]    # mi 5 get_VGet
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

        def static_off_names(self, td):
            # the SDM/`sugar._static_field_name` view of the same map: the
            # named fold (`_fold_static_addrs`) reads this, so a stub without
            # it silently cannot fold and a pipeline-ordering test would be
            # measuring the stub instead of the pass
            return {k: v[0] for k, v in (smap.get(td) or {}).items()}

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


def _mask_one(line, in_block=False):
    from il2cpp.dec import textpass as _tp
    return _tp._mask_line_spans(line, in_block)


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
    ('s_defaultBinder', 'System.Type', TYPE_TD, False, True, 'R: private writable field, spelled from INSIDE System.Type'),
    ('Delimiter', 'System.Type', WIDGET, False, False, 'R+W: deny-set-named AND static readonly (12 of 13 are)'),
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
        ('s_defaultBinder', 'System.Type', None),  # private: outside refuses
        ('Delimiter', 'System.Type', None),     # deny-set name AND readonly: both refuse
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
    auto-property. The field row proves; the write leg refuses, and the
    setter it asks about is read FROM THE PROPERTY ROW."""
    dec = _stub(current_td=WIDGET)
    from il2cpp.csharp import auto_property_name
    il = dec.L.il
    # evidence is real on the production property-row shape (int cells)
    assert auto_property_name(il, ROW_GETONLY) == 'Get'
    assert auto_property_name(il, ROW_SETTABLE) == 'Set'
    assert dec._sf_property_setter(WIDGET, 'Get') is None          # get-only
    assert dec._sf_property_setter(WIDGET, 'Set') == 3             # abs MethodDef idx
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


def test_a_store_through_a_non_public_setter_declines_from_another_type():
    """R2-1: the emitter KEEPS the modifier (`{ get; private set; }`), so a
    store through a private setter is CS0272 from outside the declaring type
    -- measured on unitask: all 9 settable static backings it admits have a
    non-public setter (5 private, 4 assembly); survivors 45, of which 35 are
    non-public (24 private, 11 assembly, 10 public).

    The production witness (`%TEMP%\\r8_setter_receipt.py`): unitask's
    `Cysharp.Threading.Tasks.PlayerLoopHelper.<IsEditorApplicationQuitting>
    k__BackingField` is not initonly, resolves to property
    `IsEditorApplicationQuitting`, and its setter row (absolute MethodDef
    20026) has `flags & 7 == 1` -- the `{ get; private set; }` the emitter
    prints at PlayerLoopHelper.cs:74. `_sf_unwritable` refuses it from
    `System.Type` and admits it from inside `PlayerLoopHelper`, which is the
    C# rule.
    """
    store = _store('Priv', 'MyGame.Widget')
    # from another type: refused, byte-identically
    outside = _stub(current_td=HOLDER)
    assert outside._sf_property_setter(WIDGET, 'Priv') == 7
    assert outside._spell_static_fields([store]) == [store]
    # from the declaring type itself: admitted (C# allows private here)
    inside = _stub(current_td=WIDGET)
    assert inside._spell_static_fields([store]) == \
        ['MyGame.Widget.Priv = 0;']
    # the READ is not an accessor call and keeps folding from either body
    read = _read('Priv', 'MyGame.Widget')
    assert outside._spell_static_fields([read]) == \
        ['x = MyGame.Widget.Priv;']


def test_a_store_of_a_non_public_field_is_governed_by_the_field_bits():
    """The plain-field case: the emitted text names the FIELD, so the FIELD's
    own access mask decides. Private is legal inside the declaring type,
    internal only in the same image, protected only from a derived type."""
    outside = _stub(current_td=WIDGET)              # a DIFFERENT type
    for name in ('priv', 'asm', 'prot'):
        line = _store(name, 'Other.Holder')
        assert outside._spell_static_fields([line]) == [line], name
    # the same shape with HOLDER's PUBLIC field still moves: the gate is the
    # mask, not the spelling
    assert outside._spell_static_fields([_store('Tag', 'Other.Holder')]) == \
        ['Other.Holder.Tag = 0;']
    # inside the declaring type, private/internal/protected all admit
    inside = _stub(current_td=HOLDER)
    assert inside._sf_accessible(HOLDER, PRIV, HOLDER) is True
    assert inside._sf_accessible(HOLDER, ASM, HOLDER) is True
    assert inside._sf_accessible(HOLDER, PROT, HOLDER) is True
    for name in ('priv', 'asm', 'prot'):
        assert inside._spell_static_fields([_store(name, 'Other.Holder')]) == \
            ['Other.Holder.%s = 0;' % name], name
    # a protected static is also legal from a DERIVED type ...
    derived = _stub(current_td=DERIVED_OF_WIDGET)
    assert derived._sf_accessible(WIDGET, PROT, DERIVED_OF_WIDGET) is True
    # ... but a private one is not
    assert derived._sf_accessible(WIDGET, PRIV, DERIVED_OF_WIDGET) is False
    assert derived._spell_static_fields([_store('wprot', 'MyGame.Widget')]) == \
        ['MyGame.Widget.wprot = 0;']
    assert derived._spell_static_fields([_store('wpriv', 'MyGame.Widget')]) == \
        [_store('wpriv', 'MyGame.Widget')]


def test_internal_is_per_image(monkeypatch):
    """`internal` (and the two mixed masks) turn on the image/assembly the
    body is emitted into. Same image admits, a different image declines, and
    no image table at all declines."""
    dec = _stub(current_td=HOLDER)
    # state A: the stub has no image table -> every non-public relation declines
    assert dec._sf_td_image(HOLDER) is None
    assert dec._sf_accessible(WIDGET, ASM, HOLDER) is False
    # state B: both types in image 0 -> same assembly
    monkeypatch.setattr(TP, '_sf_td_image',
                        lambda self, td: 0 if td in (HOLDER, WIDGET,
                                                    DERIVED_OF_WIDGET) else None)
    assert dec._sf_accessible(WIDGET, ASM, HOLDER) is True
    assert dec._sf_accessible(WIDGET, 5, HOLDER) is True    # internal OR derived
    assert dec._sf_accessible(WIDGET, 2, HOLDER) is False   # needs derived too
    assert dec._sf_accessible(WIDGET, 2, DERIVED_OF_WIDGET) is True
    # state C: HOLDER in another image -> internal declines again
    monkeypatch.setattr(TP, '_sf_td_image',
                        lambda self, td: 1 if td == HOLDER else 0)
    assert dec._sf_accessible(WIDGET, ASM, HOLDER) is False
    assert dec._sf_accessible(WIDGET, 5, HOLDER) is False   # neither holds
    assert dec._sf_accessible(WIDGET, 4, DERIVED_OF_WIDGET) is True   # derived
    # state D: the DERIVED type in another image -> private protected declines
    monkeypatch.setattr(TP, '_sf_td_image',
                        lambda self, td: 1 if td == DERIVED_OF_WIDGET else 0)
    assert dec._sf_accessible(WIDGET, 2, DERIVED_OF_WIDGET) is False
    # an unknown/compiler-controlled mask never admits
    assert dec._sf_accessible(WIDGET, 0, HOLDER) is False
    assert dec._sf_accessible(WIDGET, 0, WIDGET) is False


def test_a_store_with_no_body_type_declines():
    """Accessibility needs to know where the store is emitted; a body with no
    resolvable TypeDef (`_current_td` unset, the ~80 `__new__` doubles) is no
    evidence, so every store declines."""
    dec = _stub(current_td=None)
    for line in (_store('count', 'MyGame.Widget'), _store('ro', 'MyGame.Widget')):
        assert dec._spell_static_fields([line]) == [line], line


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


def test_a_nested_type_can_write_its_enclosing_types_private_member():
    """C# gives a NESTED type the enclosing type's private/protected access
    (Roslyn: `class A { private static int Q; class N { void M() { A.Q = 1;
    } } }` compiles), and the emitter emits it nested there.

    The fact comes from the metadata's OWN owner table (`nested_start` /
    `nested_count` + `nested_types`), not from `TypeDef.declaring` -- that
    field is an Il2CppType index on production metadata, which is what made
    this gate dead (round 4's blocker). The stub therefore carries a real
    owner table and leaves `declaring` at -1.
    """
    nested = _stub(current_td=NESTED_HOLDER)
    assert nested._sf_td_owner(NESTED_HOLDER) == HOLDER
    assert nested._sf_td_owner(NESTED_DEEP) == NESTED_HOLDER
    assert nested._sf_td_owner(HOLDER) is None          # top-level: no owner
    assert nested._sf_nested_inside(NESTED_HOLDER, HOLDER) is True
    assert nested._sf_nested_inside(NESTED_DEEP, HOLDER) is True   # 2 hops
    assert nested._sf_nested_inside(WIDGET, HOLDER) is False
    # the derived type is NOT nested: `parent` is the base class
    assert nested._sf_nested_inside(DERIVED_OF_WIDGET, WIDGET) is False
    line = _store('priv', 'Other.Holder')
    assert nested._spell_static_fields([line]) == ['Other.Holder.priv = 0;']
    # ... at depth two as well
    deep = _stub(current_td=NESTED_DEEP)
    assert deep._spell_static_fields([line]) == ['Other.Holder.priv = 0;']
    # ... while a body outside the nesting still declines
    assert _stub(current_td=WIDGET)._spell_static_fields([line]) == [line]
    # the PROTECTED static of the owner is legal from the nested type too
    prot = _store('prot', 'Other.Holder')
    assert nested._spell_static_fields([prot]) == ['Other.Holder.prot = 0;']
    assert _stub(current_td=WIDGET)._spell_static_fields([prot]) == [prot]
    # and the private setter takes the same rule
    prop = _store('Priv', 'MyGame.Widget')
    nested_in_widget = NESTED_HOLDER      # nested in Holder, not in Widget
    assert _stub(current_td=nested_in_widget)._spell_static_fields([prop]) == \
        [prop]


def test_the_two_protected_cells_roslyn_accepts():
    """R3-1: the protected arm (`family`) must be evaluated over the body's
    ENCLOSING chain, not its base chain alone. Two cells that compile
    (csc 6.0.428, C# 10) and that a body-only reading refuses:

      class C1 { protected static int P; class N { static void M() {
                   C1.P = 1; } } }                    // nested in the owner
      class B { protected static int P; }
      class D : B { class N { static void M() { B.P = 1; } } }
                                                      // nested in a derived type
    and the two cells it must still refuse: the base's PRIVATE static from
    either place.
    """
    # cell 1 -- nested in the OWNER itself: NestedInWidget writes Widget's
    # protected static (and its private one, which any nested type may use)
    prot = _store('wprot', 'MyGame.Widget')
    owner_nested = _stub(current_td=NESTED_WIDGET)
    assert owner_nested._sf_accessible(WIDGET, PROT, NESTED_WIDGET) is True
    assert owner_nested._spell_static_fields([prot]) == \
        ['MyGame.Widget.wprot = 0;']
    assert owner_nested._spell_static_fields(
        [_store('wpriv', 'MyGame.Widget')]) == ['MyGame.Widget.wpriv = 0;']
    # cell 2 -- nested in a DERIVED type: NestedInDerived (parent=Derived,
    # Derived : Widget) writes Widget's protected static
    dec = _stub(current_td=NESTED_DERIVED)
    assert dec._sf_enclosing_chain(NESTED_DERIVED) == (NESTED_DERIVED,
                                                       DERIVED_OF_WIDGET)
    assert dec._sf_accessible(WIDGET, PROT, NESTED_DERIVED) is True
    assert dec._spell_static_fields([prot]) == ['MyGame.Widget.wprot = 0;']
    # ... the derived type itself, too (the plain family relation)
    assert _stub(current_td=DERIVED_OF_WIDGET)._sf_accessible(
        WIDGET, PROT, DERIVED_OF_WIDGET) is True
    # the private cell stays refused from both places (private is not
    # inherited, and nesting in a derived type does not reach the base's
    # private members either)
    priv = _store('wpriv', 'MyGame.Widget')
    assert _stub(current_td=NESTED_DERIVED)._spell_static_fields([priv]) == \
        [priv]
    assert _stub(current_td=NESTED_HOLDER)._spell_static_fields([priv]) == \
        [priv]
    # the family relation does not stretch sideways: HOLDER is not derived
    # from Widget, so a Holder body gets nothing from Widget's protected
    assert _stub(current_td=HOLDER)._sf_accessible(WIDGET, PROT, HOLDER) is \
        False
    assert _stub(current_td=HOLDER)._sf_accessible(WIDGET, PROT,
                                                   NESTED_HOLDER) is False
    # famandassem needs the family relation as well (and, with no image
    # table in the stub, cannot prove the assembly half either)
    assert _stub(current_td=NESTED_DERIVED)._sf_accessible(
        WIDGET, 2, NESTED_DERIVED) is False


def test_a_long_comment_cannot_hide_a_store_from_the_classifier():
    """R3-2: the NUL fold runs over the whole remainder before the match, so
    a comment of ANY length between the member and its `=` still classifies
    as a write. A fixed 48-character window hid the operator for a longer
    comment and handed the store to the READ leg."""
    dec = _stub(current_td=WIDGET)
    for pad in (0, 47, 48, 60, 200):
        comment = '/*' + 'y' * pad + '*/'
        masked, _blk = _mask_one('typeof(MyGame.Widget).ro %s = 0;' % comment)
        assert dec._sf_write_tail(masked, len('typeof(MyGame.Widget).ro')) \
            is True, pad
    long_comment = '/*' + 'x' * 60 + '*/'
    store = 'typeof(MyGame.Widget).ro %s = 0;' % long_comment
    assert dec._spell_static_fields([store]) == [store]
    ok = 'typeof(MyGame.Widget).count %s = 0;' % long_comment
    assert dec._spell_static_fields([ok]) == \
        ['MyGame.Widget.count %s = 0;' % long_comment]


def test_the_nested_walk_is_bounded_and_cycle_safe():
    """The owner walk keeps its 32-hop bound and cycle guard on the NEW fact
    source: a malformed table (a cycle, a self-owner) must answer False, not
    hang or admit a distant type."""
    dec = _stub(current_td=HOLDER)
    # a self-owner and a two-type cycle, injected through the public cache
    dec._sf_nested_owner_cache = {HOLDER: HOLDER,
                                  NESTED_HOLDER: NESTED_DEEP,
                                  NESTED_DEEP: NESTED_HOLDER}
    assert dec._sf_nested_inside(HOLDER, WIDGET) is False      # self-owner
    assert dec._sf_nested_inside(NESTED_HOLDER, BARE) is False  # cycle
    # a 40-hop chain is cut by the bound, and only a true ancestor answers
    chain = {1000 + i: 1001 + i for i in range(40)}
    dec._sf_nested_owner_cache = chain
    assert dec._sf_nested_inside(1000, 1040) is False          # beyond 32
    assert dec._sf_nested_inside(1000, 1010) is True
    dec._sf_nested_owner_cache = {1000 + i: 1001 + i for i in range(31)}
    assert dec._sf_nested_inside(1000, 1031) is True           # inside 32
    # an unknown child (not in the table) is False, never a crash
    dec._sf_nested_owner_cache = {}
    assert dec._sf_nested_inside(WIDGET, HOLDER) is False


def test_the_nested_owner_fact_comes_from_the_owner_table_in_the_source():
    """Structural half of the fix: `_sf_nested_inside` must read
    `_sf_td_owner`, and `_sf_td_owner` must read `nested_types` -- never
    `TypeDef.declaring`. Reverting the fact source to `declaring` fails here
    AND in every real-metadata pair assertion below."""
    import inspect
    walk = inspect.getsource(TP._sf_nested_inside)
    owner = inspect.getsource(TP._sf_td_owner)
    # the WALK reads the owner fact ...
    assert '_sf_td_owner(' in walk
    # ... and the OWNER reads `nested_types` ...
    assert 'nested_types' in owner and 'nested_start' in owner
    # ... and NEITHER reads `TypeDef.declaring` in code (the docstrings may
    # name it -- they record why it is unusable)
    for src in (walk, owner):
        code_only = src.split('"""')[-1]           # drop the docstring text
        assert 'declaring' not in code_only, src
    # ... and the cache is per instance, never a class attribute
    assert not hasattr(TP, '_sf_nested_owner_cache')


def test_the_nested_owner_fact_is_live_on_the_real_metadata():
    """REAL-METADATA pin, and the fail-if-reverted proof.

    On unitask the owner table has 1,974 (owner, nested) rows and on survivors
    4,108. Every one is a REAL pair: `_sf_nested_inside(child, owner)` must
    answer True for all of them, so reverting the fact source to
    `TypeDef.declaring` (which is an Il2CppType index: 3,560 negative /
    1,974 out of range on unitask, 7,462 / 4,108 on survivors, ZERO valid
    TypeDef indices) fails this test on the first pair. A nested-in-nested
    pair is walked to its true owner, and a distant type is not admitted.
    """
    for fixture, expected in (('unitask', 1974),
                              ('survivors-roguelike-kit', 4108)):
        meta = _fixture_metadata(fixture)
        dec = _meta_only_decompiler(meta)
        n = len(meta.typedefs)
        pairs = 0
        deep = None
        for td in meta.typedefs:
            start = td.nested_start
            for k in range(start, start + td.nested_count):
                child = meta.nested_types[k]
                pairs += 1
                assert 0 <= child < n
                # the walk answers TRUE on the real pair ...
                assert dec._sf_nested_inside(child, td.index) is True, \
                    (fixture, td.index, child)
                # ... and the OLD fact source answers False, on real data
                d = meta.typedefs[child].declaring
                assert not (0 <= d < n), (fixture, child, d)
                # the owner table says the child is td's, directly
                assert dec._sf_td_owner(child) == td.index
                if deep is None:
                    for k2 in range(meta.typedefs[child].nested_start,
                                    meta.typedefs[child].nested_start
                                    + meta.typedefs[child].nested_count):
                        deep = (td.index, child, meta.nested_types[k2])
                        break
        assert pairs == expected, (fixture, pairs)
        # a nested-in-nested chain reaches the TOP owner, not just its parent
        assert deep is not None, fixture
        top, mid, leaf = deep
        assert dec._sf_nested_inside(leaf, mid) is True
        assert dec._sf_nested_inside(leaf, top) is True
        # ... and a type from OUTSIDE the subtree is not admitted
        distant = next(i for i in range(n)
                       if i not in (top, mid, leaf)
                       and not dec._sf_nested_inside(i, top))
        assert dec._sf_nested_inside(distant, top) is False


def _fixture_metadata(game_id):
    """Cached `Metadata` for a registered fixture, or skip."""
    from il2cpp import Metadata
    cache = _fixture_metadata.__dict__.setdefault('_cache', {})
    if game_id not in cache:
        cache[game_id] = Metadata(_fixture_paths(game_id)[0])
    return cache[game_id]


def _meta_only_decompiler(meta):
    """A Decompiler double with only `L.meta`, for metadata-only facts."""
    dec = Decompiler.__new__(Decompiler)
    dec.L = NS(meta=meta)
    return dec


def test_the_blob_leg_and_the_named_fold_agree_on_a_store():
    """Criterion-2 ordering: `structure._structure` runs `_member_fold`
    (`sugar._fold_static_addrs`) BEFORE the render, and that fold mints the
    NAMED form for every resolvable blob -- including a store. So a blob
    store that reaches `textpass` is one whose offset did NOT resolve (and
    declines anyway); the `write=` on the blob leg is belt-and-braces so a
    future reordering cannot spell an unassignable store. Both halves are
    measured here."""
    from il2cpp.dec.sugar import _SugarMixin        # noqa: F401  (documents the owner)
    dec = _stub(current_td=WIDGET)
    # half 1: the fold turns the blob store into the named store
    src = 'typeof(MyGame.Widget).__static_fields + 0x10 = 1;'
    folded = dec._fold_static_addrs(src)
    assert folded == 'typeof(MyGame.Widget).count = 1;', folded
    # ... and the readonly offset folds too, leaving the named form to decide
    folded_ro = dec._fold_static_addrs(
        'typeof(MyGame.Widget).__static_fields + 0x20 = 1;')
    assert folded_ro == 'typeof(MyGame.Widget).ro = 1;', folded_ro
    # half 2: the named form then takes the write leg (refused here)
    assert dec._spell_static_fields([folded_ro]) == [folded_ro]
    assert dec._spell_static_fields([folded]) == \
        ['MyGame.Widget.count = 1;']
    # and an UNRESOLVED blob is what the blob leg still sees -- declined by
    # the ownership clause on both forms
    unres = 'typeof(MyGame.Widget).__static_fields + 0x40 = 1;'
    assert dec._fold_static_addrs(unres) == unres
    assert dec._spell_static_fields([unres]) == [unres]


def test_the_private_setter_row_on_the_real_metadata():
    """Fixture-backed pin (METADATA ONLY -- no binary, no registration, so it
    costs ~2 s): the production witness for the accessibility clause.

    On unitask's own `global-metadata.dat`, `PlayerLoopHelper`'s
    `<IsEditorApplicationQuitting>k__BackingField` has a property row whose
    setter is RELATIVE to the type's method range; resolving it that way
    names `set_IsEditorApplicationQuitting` with `flags & 7 == 1` (private) --
    the `{ get; private set; }` the emitter prints. Using the row value as an
    ABSOLUTE method index names a different method, which is exactly the bug
    this pin exists to keep out.

    The census half: across the whole fixture, EVERY property setter resolved
    through the relative reading is named `set_<property>`, and the settable
    static auto-property backings include non-public setters (5 private + 4
    assembly here, 0 public) -- so a name scan alone would have admitted all
    of them from any type.
    """
    paths = _fixture_paths('unitask')
    from il2cpp import Metadata
    meta = Metadata(paths[0])
    td = next(x for x in meta.typedefs
              if x.namespace == 'Cysharp.Threading.Tasks'
              and x.name == 'PlayerLoopHelper')
    # -- the relative reading names the accessor; the absolute one does not
    rel = absi = None
    for k in range(td.property_count):
        row = meta.properties[td.property_start + k]
        if meta.getstr(row[0]) == 'IsEditorApplicationQuitting':
            rel = row[2]
            break
    assert isinstance(rel, int) and rel >= 0
    mi = td.method_start + rel
    assert meta.methods[mi].name == 'set_IsEditorApplicationQuitting'
    assert meta.methods[mi].flags & 7 == 1                 # private
    other = td.method_start + (rel ^ 1)                    # some sibling row
    assert (meta.methods[rel].name != meta.methods[mi].name
            or rel == mi)
    del absi, other
    # -- census: every property setter, resolved relatively, is named set_<p>
    checked = 0
    for td2 in meta.typedefs:
        for k in range(td2.property_count):
            row = meta.properties[td2.property_start + k]
            name, setter = meta.getstr(row[0]), row[2]
            if not isinstance(setter, int) or setter < 0:
                continue
            m = meta.methods[td2.method_start + setter]
            # an explicit interface implementation keeps its dotted name
            # (System.Collections.Generic.IList<T>.set_Item), so the pin is
            # on the SUFFIX
            want = 'set_' + name.rsplit('.', 1)[-1]
            assert m.name == want or m.name.endswith('.' + want), (name, m.name)
            checked += 1
    assert checked > 1000, checked        # the pin is not vacuous
    # -- census: the settable static backings, with their setter visibilities
    visibility = {}
    for td2 in meta.typedefs:
        for k in range(td2.field_count):
            fi = td2.field_start + k
            raw = meta.fields[fi].name
            if not (isinstance(raw, str) and raw.startswith('<')
                    and raw.endswith('>k__BackingField')):
                continue
            prop = raw[1:-len('>k__BackingField')]
            for k2 in range(td2.property_count):
                row = meta.properties[td2.property_start + k2]
                if meta.getstr(row[0]) != prop or row[2] < 0:
                    continue
                bits = meta.methods[td2.method_start + row[2]].flags & 7
                visibility[bits] = visibility.get(bits, 0) + 1
                break
    assert visibility.get(6, 0) + visibility.get(1, 0) + \
        visibility.get(3, 0) >= 9, visibility
    assert visibility.get(1, 0) >= 1 and visibility.get(3, 0) >= 1, visibility


def _fixture_paths(game_id):
    """`conftest.fixture_paths`, or skip when the fixture is not registered."""
    import conftest
    paths = conftest.fixture_paths(game_id)
    if paths is None:
        import pytest as _p
        _p.skip('fixture %r is not registered here' % game_id)
    return paths


def test_the_write_gates_decline_without_metadata():
    """No `il` is no evidence: a store must not be admitted on it."""
    dec = Decompiler.__new__(Decompiler)
    assert dec._sf_unwritable((WIDGET, ROW_COUNT)) is True
    assert dec._sf_property_setter(WIDGET, 'Set') is None    # no metadata
    assert dec._sf_accessible(WIDGET, 6, HOLDER) is True     # public: always
    assert dec._sf_accessible(WIDGET, 1, HOLDER) is False    # no il: decline


def test_a_blob_store_to_a_readonly_field_declines_byte_identically():
    """F1: the blob leg (`typeof(X).__static_fields + N`) is a READ of the
    addressed field unless its tail assigns to it, so the statement form has
    to reach `_sf_proof` from THAT leg too. `m.end()` sits right after the
    offset digits, so `... + 0x20 = 1;` classifies as a write and the
    assignability clause refuses it -- while the read of the same field still
    spells `X.ro`."""
    dec = _stub(current_td=WIDGET)
    store = 'typeof(MyGame.Widget).__static_fields + 0x20 = 1;'
    assert dec._spell_static_fields([store]) == [store]
    read = 'x = typeof(MyGame.Widget).__static_fields + 0x20;'
    assert dec._spell_static_fields([read]) == ['x = MyGame.Widget.ro;']
    # ... the same blob offset of a WRITABLE field still stores (the mode is
    # not a blanket refuse of the blob form)
    assert dec._spell_static_fields(
        ['typeof(MyGame.Widget).__static_fields + 0x10 = 1;']) == \
        ['MyGame.Widget.count = 1;']
    # a `++` tail is declined by the PRE-EXISTING address-hop guard (a `+`
    # after the offset is indistinguishable from an address hop), which is
    # conservative and unchanged here -- the store shape that matters is the
    # plain `= v` one.
    assert dec._spell_static_fields(
        ['typeof(MyGame.Widget).__static_fields + 0x10++;']) == \
        ['typeof(MyGame.Widget).__static_fields + 0x10++;']


def test_a_blob_store_to_a_get_only_property_slot_declines():
    """The same leg, through the second write-only clause: a backing field
    whose property has no setter is refused on the blob WRITE and still
    spelled on the blob READ."""
    dec = _stub(current_td=WIDGET)
    orig = dec.L.il.static_off_path
    dec.L.il.static_off_path = lambda td, k, ty=None: (
        ('Get', CP_TY) if (td, k) == (WIDGET, 0x28) else orig(td, k, ty))
    store = 'typeof(MyGame.Widget).__static_fields + 0x28 = 1;'
    assert dec._spell_static_fields([store]) == [store]
    read = 'x = typeof(MyGame.Widget).__static_fields + 0x28;'
    assert dec._spell_static_fields([read]) == ['x = MyGame.Widget.Get;']


def test_the_blob_leg_consults_the_statement_form_in_the_source():
    """The structural half of F1: every leg of `_sf_rewrite_line` passes a
    mode, or one of them can spell a store another would refuse."""
    src = inspect.getsource(TP._sf_rewrite_line)
    assert src.count('_sf_write_tail(') == 2, src
    assert 'write=write' in src


def test_the_statement_form_classifier_reads_comparisons_as_reads():
    """`_sf_write_tail` is the recognizer the mode is chosen with: a
    comparison must never be handed to the write leg, and a masked comment or
    literal between the member and its `=` must not hide the write.

    F2's three cases: a COMMENT-SPLIT `=` is a write (the masked NUL run is
    whitespace, not an operator), `??=` is a write, and `=>` stays a read --
    a lambda arrow is not an assignment, so treating it as one would hand a
    non-store to the assignability clause.
    """
    dec = _stub(current_td=WIDGET)
    cases = [('f = 0;', True), ('f  =  0;', True), ('f += 1;', True),
             ('f -= 1;', True), ('f *= 1;', True), ('f /= 1;', True),
             ('f %= 1;', True), ('f &= 1;', True), ('f |= 1;', True),
             ('f ^= 1;', True), ('f <<= 1;', True), ('f >>= 1;', True),
             ('f ??= 0;', True), ('f++;', True), ('f--;', True),
             # a comment/literal between the member and its `=` arrives as a
             # NUL run in the masked text -- whitespace, not an operator
             ('f \x00\x00\x00\x00\x00 = 0;', True),
             ('f\x00\x00\x00\x00\x00??= 0;', True),
             ('f == 0;', False), ('f != 0;', False), ('f <= 0;', False),
             ('f >= 0;', False), ('f > 0;', False), ('f < 0;', False),
             ('f => 0;', False), ('f ?? 0;', False), ('f ? 0 : 1;', False),
             ('f.x', False), ('f;', False), ('f)', False)]
    for text, write in cases:
        assert dec._sf_write_tail(text, 1) is write, text
    # ... and end to end: the comment-split store takes the write leg, so a
    # readonly field refuses it instead of being spelled
    line = 'typeof(MyGame.Widget).ro /* n */ = 1;'
    assert dec._spell_static_fields([line]) == [line]
    line2 = 'typeof(MyGame.Widget).count /* n */ = 1;'
    assert dec._spell_static_fields([line2]) == \
        ['MyGame.Widget.count /* n */ = 1;']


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


def test_the_generic_store_refuses_the_fields_a_write_cannot_assign():
    """F4: `Vector`1` carries the two write-only refusals a generic owner can
    have, so this pin tests ASSIGNABILITY and not merely a missing field.

    Before this, the old test proved only that a name the definition row does
    not declare declines -- which says nothing about the write clause.
    """
    dec = _stub(current_td=WIDGET)
    # the rows exist and the ownership clause admits them
    assert dec._static_field_row(VECTOR, 's_ro') == (VECTOR, ROW_VRO)
    assert dec._sf_unwritable((VECTOR, ROW_VRO)) is True
    assert dec._static_field_row(VECTOR, 'VGet') == (VECTOR, ROW_VGETONLY)
    assert dec._sf_unwritable((VECTOR, ROW_VGETONLY)) is True
    for line in ('typeof(Vector<int>).s_ro = 1;',
                 'typeof(Vector<int>).s_ro += 1;',
                 'typeof(Vector<int>).VGet = 1;',
                 'typeof(Vector<int>).nosuchreadonly = 1;'):
        assert dec._spell_static_fields([line]) == [line], line
    # ... while a writable generic static still moves (the gate is not blanket)
    assert dec._spell_static_fields(['typeof(Vector<int>).s_count = 1;']) == \
        ['Vector<int>.s_count = 1;']
    # and the two refused ones stay refused on another instantiation
    for ty in ('Vector<string>', 'Vector<Vector<int>>'):
        line = 'typeof(%s).s_ro = 1;' % ty
        assert dec._spell_static_fields([line]) == [line], ty


def test_the_generic_store_needs_the_shared_predicate(monkeypatch):
    """Fail-if-reverted for the store-only spelling freedom: neutralise the
    shared predicate and the generic store refuses too (its acceptance must
    never come from the matcher)."""
    dec = _stub(current_td=WIDGET)
    line = 'typeof(Vector<int>).s_count = 1;'
    assert dec._spell_static_fields([line]) == ['Vector<int>.s_count = 1;']
    monkeypatch.setattr(TP, '_sf_proof', lambda *a, **k: None)
    assert dec._spell_static_fields([line]) == [line]


def test_the_read_only_deny_set_receipt_on_the_real_metadata():
    """F2/F1 receipt, with the counters the fixtures really have.

    Two independent checks of the deny set, both measured with
    `%TEMP%\\r8_denyset_census.py` on the fixtures' own metadata:
      * unitask declares 13 statics whose storage name is in the deny set:
        12 are `static readonly` (so the WRITE clause refuses them and the
        READ clause keeps them declined) and exactly ONE is writable --
        `System.Type.s_defaultBinder`, which is PRIVATE. survivors declares
        14 (8 readonly), limbus 19 (10 readonly); the writable extras there
        are the real `initialized`-named client fields (`DG.Tweening.DOTween`,
        `Steamworks.SteamClient`, ...) that make a name-keyed fold unsafe.
      * `%TEMP%\\r8_write_census.py`: a private member (field or setter) is
        spellable ONLY from inside its own type, so a store from any other
        type is CS0122/CS0272 -- which is the accessibility clause's job.
    So the pair here is: `s_defaultBinder` (private, writable) = store
    spelled from INSIDE `System.Type` and kept on every other body; and
    `Delimiter` (initonly) = read kept / store refused everywhere.
    """
    # ... both rows are real static FieldDefs, proved by the ownership clause
    dec = _stub(current_td=WIDGET)
    assert dec._static_field_row(TYPE_TD, 's_defaultBinder') == (TYPE_TD,
                                                                 ROW_BINDER)
    assert dec._static_field_row(TYPE_TD, 'Delimiter') == (TYPE_TD,
                                                           ROW_DELIMITER)
    # the read of each is NOT an accessor call: the deny set keeps both
    for mem in ('s_defaultBinder', 'Delimiter'):
        assert dec._spell_static_fields([_read(mem, 'System.Type')]) == \
            [_read(mem, 'System.Type')]
    # a private writable field: refused from another type, spelled inside it
    outside = _store('s_defaultBinder', 'System.Type')
    assert dec._spell_static_fields([outside]) == [outside]
    inside = _stub(current_td=TYPE_TD)
    assert inside._spell_static_fields([outside]) == \
        ['System.Type.s_defaultBinder = 0;']
    # the readonly one: refused by the write clause on every body
    for body in (WIDGET, TYPE_TD):
        d = _stub(current_td=body)
        assert d._spell_static_fields([_store('Delimiter', 'System.Type')]) == \
            [_store('Delimiter', 'System.Type')]
    # every surface name with no field row declines on BOTH forms
    for mem in ('FullName', 'GetField', 'GetFields', 'initialized',
                'typeHierarchyDepth', '__static_fields', 'static_fields',
                'IsAssignableFrom', 'GetCustomAttributeData'):
        for body in (WIDGET, TYPE_TD):
            line = _store(mem, 'MyGame.Widget')
            assert _stub(current_td=body)._spell_static_fields([line]) == \
                [line], (mem, body)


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
