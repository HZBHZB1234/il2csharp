"""Round 8 (docs/audit-klass-member-r8.md): the Il2CppClass member spelling class.

`typeof(X).initialized` and `typeof(X).typeHierarchyDepth` are reads of
IL2CPP's OWN class structure, not of a source member. The text is produced by
`Lifter._klass_member(disp)`, an **offset -> name** table for the v31
`Il2CppClass` layout (0xE4 `initialized`, 0x130 `typeHierarchyDepth`,
0xC8 `typeHierarchy`, 0xB8 `static_fields`, 0x10 `name`, 0x18 `namespace`).
A static-field access is a different instruction: it reads the class's
`static_fields` blob (`typeof(X).__static_fields + N`) and is spelled `X.field`
by `_spell_static_fields` when the row proves.

So the class has TWO behaviours that must never be confused, and this file
pins both:

  * the MEMBER form is a class-structure read. It has no source member, so it
    is never spelled -- not even when the named type really declares a static
    field with that name (`initialized` IS ordinary source vocabulary: UniTask's
    `AsyncLazy<T>.initialized` and 17 Limbus types declare one). A predicate
    keyed on the spelling would fold a runtime read into a fabricated field;
  * the BLOB form is proved by IDENTITY (offset -> FieldDef) and must still be
    spelled when the field happens to be named `initialized` or
    `typeHierarchyDepth`. A blanket name ban would lose those.

`_sf_proof` draws that line in one clause: the deny surface is consulted only
when `member is not None` (`textpass.py`, the `member in surface` clause), and
the blob form resolves its name from `il.static_off_path`, i.e. from the
metadata's own static layout.
"""
from types import SimpleNamespace as NS

import pytest

from il2cpp import Decompiler, Lifter

FA_STATIC = 0x10

# the klass vocabulary the producer names, as (offset, member)
KLASS_LAYOUT = ((0xE4, 'initialized'), (0x130, 'typeHierarchyDepth'),
                (0xC8, 'typeHierarchy'), (0xB8, 'static_fields'),
                (0x10, 'name'), (0x18, 'namespace'))

WIDGET = 1          # MyGame.Widget: declares the two colliding static fields
OTHER = 2           # Other.Plain: an ordinary static field
ROWS = {'initialized': 100, 'typeHierarchyDepth': 101, 'count': 102}

# FieldAttributes live in the low 16 bits of the FIELD's Il2CppType word
# (csharp.field_attrs), so a `static` row is a type-tuple fact, not a
# FieldDef flag -- the production shape.
INT = (0, 0x08 << 16)                              # int, no attributes
STATIC_INT = (0, (0x08 << 16) | FA_STATIC | 6)      # public static int
REF = (0, 0x12 << 16 | 6)                           # a class-typed instance
TYPE_IDX_STATIC = 1
TYPE_IDX_REF = 2


def _host(*, with_rows=True, enclosing_named=None):
    """A Decompiler carrying only what `_spell_static_fields` proves with.

    The production shapes that matter here: FIELD rows hold decoded `str`
    names, a TypeDef carries `index`, and the static layout is reachable only
    through `il.static_off_path(td, disp)` -- the identity route.
    """
    tds = [NS(namespace='', name='', field_start=0, field_count=0, parent=-1,
              is_valuetype=False, property_count=0, event_count=0,
              nested_count=0, nested_start=0, method_start=0, method_count=0,
              index=i) for i in range(6)]
    field_rows = [NS(name='', type=0, attrs=0) for _ in range(120)]
    tds[WIDGET] = NS(namespace='MyGame', name='Widget', field_start=100,
                     field_count=3, parent=-1, is_valuetype=False,
                     property_count=0, event_count=0, nested_count=0,
                     nested_start=0, method_start=0, method_count=0,
                     index=WIDGET)
    for name, row in ROWS.items():
        field_rows[row] = NS(name=name, type=TYPE_IDX_STATIC)
    tds[OTHER] = NS(namespace='Other', name='Plain', field_start=110,
                    field_count=1, parent=-1, is_valuetype=False,
                    property_count=0, event_count=0, nested_count=0,
                    nested_start=0, method_start=0, method_count=0,
                    index=OTHER)
    field_rows[110] = NS(name='count', type=TYPE_IDX_STATIC)
    if enclosing_named is not None:
        tds[3] = NS(namespace='MyGame', name='Enclosing', field_start=111,
                    field_count=1, parent=-1, is_valuetype=False,
                    property_count=0, event_count=0, nested_count=0,
                    nested_start=0, method_start=0, method_count=0, index=3)
        field_rows[111] = NS(name=enclosing_named, type=TYPE_IDX_STATIC)

    layout = {WIDGET: {'initialized': 0x10, 'typeHierarchyDepth': 0x18,
                       'count': 0x20},
              OTHER: {'count': 0x10}} if with_rows else {}

    class _Meta:
        def __init__(self):
            self.typedefs = tds
            self.fields = field_rows
            self.properties = []
            self.events = []
            self.nested_types = []
            self.methods = []

        def getstr(self, c):
            if isinstance(c, str):
                raise TypeError('getstr takes a string-table index')
            return ''

        def type_fields(self, td):
            return list(range(td.field_start, td.field_start + td.field_count))

        def type_methods(self, td):
            return []

        def method_params(self, m):
            return []

    class _Il:
        types = [INT, STATIC_INT, REF]

        def __init__(self):
            self.meta = _Meta()
            self.field_offsets = {}

        def base_chain_tds(self, td):
            return (td,)

        def static_off_path(self, td, disp, ty=None):
            for name, off in layout.get(td, {}).items():
                if off == disp:
                    return (name, STATIC_INT)
            return None

        def _type_enum(self, t):
            return (t[1] >> 16) & 0xFF if t else 0

    il = _Il()
    lift = NS(meta=il.meta, il=il, _current_method=None,
              _current_td=0, _var_types={}, slot_types={}, _type_hints={})
    dec = Decompiler.__new__(Decompiler)
    dec.L = lift
    dec._var_types = {}
    return dec


def _spell(lines, **kw):
    dec = _host(**kw)
    return dec._spell_static_fields(list(lines))


# --- the producer: identity is the LAYOUT ------------------------------

def test_the_klass_vocabulary_is_the_class_layout_not_a_name_list():
    """The name comes from `_klass_member(disp)` -- an offset table.

    That is what makes the emitted spelling a *structure* fact: the very same
    text would appear for any type whose class header is read at that offset,
    so no source member can be attached to it by spelling.
    """
    lift = Lifter.__new__(Lifter)
    for disp, member in KLASS_LAYOUT:
        assert lift._klass_member(disp) == member
    # an offset the table does not know stays honest hex, never a guess
    assert lift._klass_member(0x144) == '0x144'


# --- the MEMBER form: never spelled, even with a colliding field --------

@pytest.mark.parametrize('member', ('initialized', 'typeHierarchyDepth'))
def test_a_klass_member_read_is_never_spelled_even_when_a_field_has_that_name(member):
    """The trap the spellings invite: `MyGame.Widget` really declares
    `static int initialized;`, so a name-keyed predicate would fold the
    runtime read into that field. Identity says they are different things:
    one is the class header at 0xE4, the other is a slot in the static blob.
    """
    line = 'x = typeof(MyGame.Widget).%s;' % member
    assert _spell([line]) == [line]


def test_the_store_form_is_a_different_claim_and_the_lifter_never_emits_one():
    """A STORE to `typeof(X).initialized` is not a klass read.

    `_klass_member` is produced on the memory-READ path only
    (`values.py`, the `klass`/`usage` base branch), so the write-shaped text
    can only come from a static-field store, which the round-8 store proof
    decides by identity (`write=True` drops the read-only deny clause). The
    census in docs/audit-klass-member-r8.md finds 0 store-shaped klass sites
    in either built tree, i.e. this freedom is unreachable for the class --
    and it stays spelled, so a real static field named `initialized` is still
    writable.
    """
    assert _spell(['typeof(MyGame.Widget).initialized = 0;']) == \
        ['MyGame.Widget.initialized = 0;']
    # ... and with no such row the store declines like any other
    assert _spell(['typeof(MyGame.Unknown).initialized = 0;']) == \
        ['typeof(MyGame.Unknown).initialized = 0;']


@pytest.mark.parametrize('member', ('initialized', 'typeHierarchyDepth'))
def test_a_klass_member_read_is_not_spelled_even_with_no_metadata_rows(member):
    """Decline-by-default must not depend on the collision existing."""
    line = 'x = typeof(MyGame.Widget).%s;' % member
    assert _spell([line], with_rows=False) == [line]


def test_a_klass_member_read_inside_a_type_that_shadows_the_name_still_declines():
    line = 'x = typeof(MyGame.Widget).initialized;'
    assert _spell([line], enclosing_named='initialized') == [line]


# --- the BLOB form: proved by identity, spelled anyway -----------------

@pytest.mark.parametrize('member,off', (('initialized', '0x10'),
                                        ('typeHierarchyDepth', '0x18')))
def test_the_blob_form_still_spells_a_real_field_named_after_a_klass_member(
        member, off):
    """The other half of identity: `MyGame.Widget.initialized` is a real
    static field, proved by the offset inside the blob. A blanket name ban
    would lose it -- which is why the deny surface is consulted only for the
    MEMBER form.
    """
    line = 'x = typeof(MyGame.Widget).__static_fields + %s;' % off
    assert _spell([line]) == ['x = MyGame.Widget.%s;' % member]


def test_an_unproved_population_is_byte_identical():
    """The pass touches only what it proves; every other line survives as
    written, including both colliding spellings side by side."""
    body = [
        'if (typeof(MyGame.Widget).initialized != 0)',
        '{',
        '    Debug.LogError(text1);',
        '}',
        'if (((byte*)obj7 + 0x130)[0] >= typeof(T).typeHierarchyDepth)',
        'if (!(typeof(MyGame.Widget).initialized))',
        'y = typeof(MyGame.Unknown).__static_fields + 0x10;',
        'z = typeof(MyGame.Widget).__static_fields + 0x20;',
        'w = typeof(MyGame.Widget).count;',
    ]
    out = _spell(body)
    assert out[:6] == body[:6]                     # klass + unknown: untouched
    assert out[6] == body[6]                       # unprovable type: untouched
    assert out[7] == 'z = MyGame.Widget.count;'    # proved by the blob offset
    # the MEMBER form of a plain static field is the pass's normal case: it
    # is proved by the field row, exactly as the blob form is by the offset
    assert out[8] == 'w = MyGame.Widget.count;'


# --- the decision on real output ---------------------------------------

@pytest.mark.game('limbus')
def test_every_klass_member_line_in_a_real_body_is_left_byte_identical(
        raw_game_decompiler):
    """The census behind docs/audit-klass-member-r8.md, as an assertion.

    On the archived `limbus` build, no emitted `typeof(X).<klass member>` line
    may change when the spelling pass runs again over the finished body: the
    class is a runtime read with no source member, and the pass must keep
    declining it. This is the decision pin, not a coverage pin.
    """
    import re
    il, dec = raw_game_decompiler
    klass = {'static_fields', 'initialized', 'name', 'namespace',
             'typeHierarchy', 'typeHierarchyDepth', 'element_class', 'parent',
             'byval_arg', 'this_arg', 'instance_size', 'natural_size',
             'cast_class'}
    pat = re.compile(r'typeof\(([^()]*)\)\.([A-Za-z_]\w*)')
    md = il.meta
    seen = 0
    for mi in range(0, 400):
        m = md.methods[mi]
        if not m.addr:
            continue
        td = md.typedefs[m.declaring]
        lines = dec.lift_method(m, td)
        hits = [ln for ln in lines
                if any(x.group(2) in klass for x in pat.finditer(ln))]
        if not hits:
            continue
        again = dec._spell_static_fields(list(lines))
        assert again == lines, 'a klass-member body changed at mi %d' % mi
        seen += len(hits)
    assert seen, 'the fixture prefix carried no klass-member site'
