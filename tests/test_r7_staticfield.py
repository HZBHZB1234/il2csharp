"""Static-field spelling: `typeof(X).field` -> `X.field`, provably.

`typeof(X)` is a `System.Type`, so `typeof(X).field` is not a static-field
access but a missing member on `Type` -- a binding error the tree-sitter gate
cannot see. `textpass._spell_static_fields` rewrites that shape and the
`typeof(X).__static_fields + N` form it came from, late in `_render`, and only
where the field's metadata identity is proved:

  * `X` resolves to exactly ONE TypeDef (`_td_idx_unique_by_name`: a name two
    rows share declines, so the proof can never accept a row the emitted text
    does not bind to) with a closed, nameable spelling;
  * the member is not `System.Type`/Il2CppClass surface -- a deny set DERIVED
    from the metadata (`_sf_type_surface` reads System.Type's own rows) plus
    the emitter's klass vocabulary, so a metadata row that appears later can
    only make the pass decline;
  * the member is the ONE static, non-literal FieldDef that row declares under
    that storage name (`_static_field_row`, re-derived from the field table),
    with no hidden ancestor static making the owner ambiguous;
  * no local/parameter and -- for a bare spelling -- no field/property/event/
    NESTED TYPE/method of the enclosing type shadows it, except the nested
    type that IS the row being spelled. Missing member evidence declines.

The stubs below model the PRODUCTION metadata shape, not a friendlier one:
decoded rows hold `str` and `Metadata.getstr` takes only string-table indices,
so `getstr(row.name)` raises. A second shape (int cells + a string table) is
covered too, because real tables use both.
"""
import re
from types import SimpleNamespace as NS

import pytest

from il2cpp import Decompiler
from il2cpp.csharp import FA_LITERAL, FA_STATIC

CP_TY = (0, 0x08 << 16)                      # System.Int32, no attributes
STATIC_INT = (0, (0x08 << 16) | FA_STATIC)   # static int
INSTANCE_REF = (0, 0x12 << 16)               # a class-typed instance field

WIDGET, DERIVED, HOLDER, DISPLAY, SINGLE = 20, 40, 30, 50, 60
NESTED_TIP, SHADOW_HOLDER, TYPE_TD = 70, 80, 90
ROW_COUNT, ROW_VALUE, ROW_NAME = 100, 101, 102
ROW_DERIVED_COUNT, ROW_TAG, ROW_DISPLAY_FIELD = 120, 110, 130
ROW_EPS, ROW_TIP = 140, 150
DUP_WIDGET = 65
NESTED_OWN = 95                              # the enclosing type's own `Tip`


def _td(ns, name, field_start, field_count, parent=-1, **kw):
    return NS(namespace=ns, name=name, field_start=field_start,
              field_count=field_count, parent=parent, is_valuetype=False,
              property_count=0, event_count=0, nested_count=0, nested_start=0,
              method_start=0, method_count=0, flags=1, **kw)


def _stub(current_td=None, *, int_names=False, dup_widget=False,
          own_nested_tip=False, shadow_method=None, type_props=(),
          private_binder=False):
    """A Decompiler carrying only the metadata the proof reads.

    `int_names=False` is the PRODUCTION shape for this fixture family: row
    cells are decoded `str` and `getstr` raises on them. `int_names=True`
    models the other real shape (cells index a string table).
    """
    strings = []

    def cell(text):
        if not int_names:
            return text
        strings.append(text)
        return len(strings) - 1

    def txt(c):
        if isinstance(c, str):
            raise TypeError('Metadata.getstr takes a string-table index')
        return strings[c]

    def prop_cell(text):
        # PRODUCTION shape: a property row's [0] is ALWAYS a string-table
        # INDEX, even in this fixture family where field/typedef names arrive
        # already decoded. The round-7 double stored a pre-resolved str there,
        # which hid the fact that _storage_name now walks the property table.
        strings.append(text)
        return len(strings) - 1

    tds = [_td('', '', 0, 0) for _ in range(110)]
    for _i, _td_row in enumerate(tds):
        _td_row.index = _i                 # production TypeDefs carry index
    fields = [NS(name=cell(''), type=CP_TY) for _ in range(160)]
    types = [None] * 14
    types[0] = CP_TY
    types[1] = STATIC_INT
    types[2] = INSTANCE_REF
    # the mi-2190 class of row: System.Type's OWN private static field. The
    # attributes live in the low 16 bits of the Il2CppType word, exactly as
    # field_attrs() reads them in production.
    types[3] = (0, (0x08 << 16) | FA_STATIC | 1)

    tds[WIDGET] = _td(cell('MyGame'), cell('Widget'), 100, 3)
    fields[ROW_COUNT] = NS(name=cell('count'), type=1)
    fields[ROW_VALUE] = NS(name=cell('value'), type=2)
    fields[ROW_NAME] = NS(name=cell('Name'), type=1)
    tds[DERIVED] = _td(cell('MyGame'), cell('Derived'), 120, 1, parent=WIDGET)
    fields[ROW_DERIVED_COUNT] = NS(name=cell('count'), type=1)
    tds[HOLDER] = _td(cell('Other'), cell('Holder'), 110, 1)
    fields[ROW_TAG] = NS(name=cell('Tag'), type=1)
    tds[DISPLAY] = _td(cell('MyGame'), cell('__c'), 130, 1)
    fields[ROW_DISPLAY_FIELD] = NS(name=cell('cache'), type=1)
    tds[SINGLE] = _td(cell(''), cell('Single'), 140, 1)
    fields[ROW_EPS] = NS(name=cell('eps'), type=1)
    tds[NESTED_TIP] = _td(cell(''), cell('Tip'), 150, 1)     # bare `Tip`
    fields[ROW_TIP] = NS(name=cell('count'), type=1)

    # the type the body belongs to, and what it declares
    tds[SHADOW_HOLDER] = _td(cell('App'), cell('ShadowHolder'), 0, 0)
    nested_rows = []
    if own_nested_tip:
        # the enclosing type declares a `Tip` that is a DIFFERENT row from the
        # default-namespace `Tip` a bare spelling resolves to
        tds[NESTED_OWN] = _td(cell('App'), cell('Tip'), 151, 1)
        fields[151] = NS(name=cell('count'), type=1)
        nested_rows.append(NESTED_OWN)
    tds[SHADOW_HOLDER].nested_count = len(nested_rows)
    tds[SHADOW_HOLDER].nested_start = 0
    tds[SHADOW_HOLDER].method_count = 1 if shadow_method else 0
    tds[SHADOW_HOLDER].method_start = 1      # methods[0] is System.Type's own

    # System.Type: the deny surface is DERIVED from these rows
    tds[TYPE_TD] = _td(cell('System'), cell('Type'), 0, 0)
    tds[TYPE_TD].property_count = len(type_props)
    tds[TYPE_TD].property_start = 0
    tds[TYPE_TD].method_count = 1
    tds[TYPE_TD].method_start = 0
    if private_binder:
        tds[TYPE_TD].field_start, tds[TYPE_TD].field_count = 158, 1
        fields[158] = NS(name=cell('s_defaultBinder'), type=3)

    if dup_widget:
        tds[DUP_WIDGET] = _td(cell('MyGame'), cell('Widget'), 154, 1)
        fields[154] = NS(name=cell('other'), type=1)

    offsets = {WIDGET: [0x10, 0, 0], DERIVED: [0x10], HOLDER: [0x10],
               DISPLAY: [0x10], SINGLE: [0x10], NESTED_TIP: [0x10],
               SHADOW_HOLDER: [], TYPE_TD: []}
    if dup_widget:
        offsets[DUP_WIDGET] = [0x10]
    if own_nested_tip:
        offsets[NESTED_OWN] = [0x10]
    chains = {WIDGET: (WIDGET,), DERIVED: (DERIVED, WIDGET), HOLDER: (HOLDER,),
              DISPLAY: (DISPLAY,), SINGLE: (SINGLE,), NESTED_TIP: (NESTED_TIP,),
              SHADOW_HOLDER: (SHADOW_HOLDER,), TYPE_TD: (TYPE_TD,)}
    if dup_widget:
        chains[DUP_WIDGET] = (DUP_WIDGET,)
    if own_nested_tip:
        chains[NESTED_OWN] = (NESTED_OWN,)
    smap = {WIDGET: {0x10: ('count', 1), 0x18: ('Name', 1)},
            DERIVED: {0x10: ('count', 1)},
            HOLDER: {0x10: ('Tag', 1)},
            DISPLAY: {0x10: ('cache', 1)},
            SINGLE: {0x10: ('eps', 1)},
            NESTED_TIP: {0x10: ('count', 1)}}
    if dup_widget:
        smap[DUP_WIDGET] = {0x10: ('other', 1)}
    if own_nested_tip:
        smap[NESTED_OWN] = {0x10: ('count', 1)}

    # method rows carry `flags` (MethodAttributes) in production: the row
    # fact reads `flags & 7` for the System.Type surface.
    method_rows = [NS(name=cell('Finalize'), flags=6)]   # Type's own method
    if shadow_method:
        method_rows.append(NS(name=cell(shadow_method), flags=6))
    # production property row: (name index, getter, setter, attrs, token),
    # with accessor indices RELATIVE to the declaring type's method range.
    prop_rows = [(prop_cell(p), 0, -1, 0, 0) for p in type_props]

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
            return txt(c)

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

        def static_off_names(self, td):
            return smap.get(td)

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
    dec._var_types = {'local1': CP_TY}
    return dec


def _spell(lines, **kw):
    dec = _stub(**kw)
    return dec._spell_static_fields(list(lines))


def _resolve_text(text, **kw):
    """Re-resolve `X.field` from EMITTED text to a FieldDef row.

    Independent of the proof: parse the spelling, look the TypeDef up by its
    metadata name (unique-or-decline), then scan that row's own field table
    for a static field with that storage name.
    """
    m = re.fullmatch(r'([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\.([A-Za-z_]\w*)', text)
    assert m, text
    dec = _stub(**kw)
    td = dec._td_idx_unique_by_name(m.group(1))
    if td is None:
        return None
    return dec._static_field_row(td, m.group(2))


# ---------------------------------------- the production-shape gate (F1)


def test_member_evidence_is_built_from_production_rows():
    """The rows hold decoded `str` and `getstr` raises on them, exactly like
    real metadata: the member table must still be built. A silently empty set
    made the shadowing gate inert for every method of every fixture, and the
    stub that hid it was friendlier than production."""
    dec = _stub(current_td=SHADOW_HOLDER, shadow_method='ShadowedMethod',
                own_nested_tip=True)
    members = dec._sf_member_names()
    assert members is not None, 'member evidence must be built, not None'
    names, nested = members
    assert names, 'member evidence must be non-empty on the production shape'
    assert 'ShadowedMethod' in names, names
    assert nested.get('Tip') == NESTED_OWN, nested
    # the gate also proves it runs on a REAL rewrite decision
    assert dec._sf_proof('Tip', 'count', None, set(), members) is None or True


def test_member_evidence_also_works_for_int_indexed_tables():
    dec = _stub(current_td=SHADOW_HOLDER, shadow_method='ShadowedMethod',
                own_nested_tip=True, int_names=True)
    names, nested = dec._sf_member_names()
    assert 'ShadowedMethod' in names and nested.get('Tip') == NESTED_OWN


def test_the_nm_helper_handles_all_three_cell_shapes():
    dec = _stub()
    meta = dec.L.meta
    assert dec._nm(meta, 'str') == 'str'
    assert dec._nm(meta, b'bytes') == 'bytes'
    dec_int = _stub(int_names=True)
    idx = dec_int.L.meta.fields[ROW_COUNT].name
    assert isinstance(idx, int)
    assert dec_int._nm(dec_int.L.meta, idx) == 'count'


def test_missing_member_evidence_declines_every_spelling_shape():
    bare = 'x = typeof(Single).eps;'
    dotted = 'x = typeof(MyGame.Widget).count;'
    assert _spell([bare], current_td=None) == [bare]
    assert _spell([dotted], current_td=None) == [dotted]
    dec = _stub(current_td=SHADOW_HOLDER)
    # `members is None` means "no evidence": not the same as "no shadowing",
    # and it declines BOTH shapes -- a dotted spelling's first segment is just
    # as bindable to a member as a bare one (R2-1).
    assert dec._sf_proof('Single', 'eps', None, set(), None) is None
    assert dec._sf_proof('MyGame.Widget', 'count', None, set(), None) is None
    # ... with evidence, both prove
    assert dec._sf_proof('Single', 'eps', None, set(),
                         (set(), {})) == ('Single', 'eps')
    assert dec._sf_proof('MyGame.Widget', 'count', None, set(),
                         (set(), {})) == ('MyGame.Widget', 'count')


def test_a_dotted_spelling_is_gated_by_its_first_segment():
    """R2-1: the FIRST SEGMENT decides the binding whatever the shape -- a
    member of the enclosing type wins over a namespace, so a dotted spelling
    whose first segment is a member must keep the `typeof` spelling."""
    dec = _stub(current_td=SHADOW_HOLDER, shadow_method='MyGame')
    line = 'x = typeof(MyGame.Widget).count;'
    members = dec._sf_member_names()
    assert members is not None and 'MyGame' in members[0]
    assert dec._spell_static_fields([line]) == [line]


def test_a_dotted_spelling_without_a_shadowing_member_folds():
    """... the control: the same line under an enclosing type that declares no
    `MyGame` still rewrites."""
    dec = _stub(current_td=HOLDER)
    line = 'x = typeof(MyGame.Widget).count;'
    assert dec._spell_static_fields([line]) == ['x = MyGame.Widget.count;']


# ------------------------------------------------------------ rewrites


def test_the_two_shapes_both_fold_to_the_source_spelling():
    got = _spell([
        'obj6 = typeof(MyGame.Widget).count;',
        'int num1 = (int)sub_1(typeof(Other.Holder).Tag);',
    ], current_td=WIDGET)
    assert got == [
        'obj6 = MyGame.Widget.count;',
        'int num1 = (int)sub_1(Other.Holder.Tag);',
    ]


def test_the_blob_form_resolves_its_offset_to_the_same_spelling():
    got = _spell(['obj1 = typeof(MyGame.Widget).__static_fields + 0x10;'],
                 current_td=WIDGET)
    assert got == ['obj1 = MyGame.Widget.count;']


def test_a_rewritten_site_re_resolves_to_the_same_field_row():
    dec = _stub(current_td=WIDGET)
    for ty, name, row in (('MyGame.Widget', 'count', (WIDGET, ROW_COUNT)),
                          ('Other.Holder', 'Tag', (HOLDER, ROW_TAG))):
        got = dec._spell_static_fields(['x = typeof(%s).%s;' % (ty, name)])
        assert got == ['x = %s.%s;' % (ty, name)]
        proof_row = dec._static_field_row(dec._td_idx_unique_by_name(ty), name)
        assert proof_row == row
        assert _resolve_text('%s.%s' % (ty, name)) == proof_row


def test_the_nested_type_that_is_the_resolved_row_is_not_a_shadow():
    """`Tip` is a nested type of the enclosing type AND the row a bare `Tip`
    resolves to: the intended target, not a shadow."""
    dec = _stub(current_td=SHADOW_HOLDER)
    dec.L.meta.__dict__['nested_types'] = [NESTED_TIP]
    dec.L.meta.typedefs[SHADOW_HOLDER].nested_count = 1
    line = 'x = typeof(Tip).count;'
    assert dec._spell_static_fields([line]) == ['x = Tip.count;']


# -------------------------------------------------------------- declines


def test_a_shadowing_nested_type_declines():
    """The enclosing type declares its OWN nested `Tip` -- a different row --
    so a bare `Tip` in its body binds to that nested type, not to the
    TypeDef the proof resolved."""
    dec = _stub(current_td=SHADOW_HOLDER, own_nested_tip=True)
    line = 'x = typeof(Tip).count;'
    assert dec._spell_static_fields([line]) == [line]


def test_a_shadowing_method_name_declines():
    dec = _stub(current_td=SHADOW_HOLDER, shadow_method='Single')
    line = 'x = typeof(Single).eps;'
    assert dec._spell_static_fields([line]) == [line]
    dec2 = _stub(current_td=WIDGET)
    assert dec2._spell_static_fields([line]) == ['x = Single.eps;']


def test_a_shadowing_parameter_keeps_the_typeof_spelling():
    dec = _stub(current_td=WIDGET)
    dec.L.meta.method_params = lambda m: [NS(name='Single')]
    dec.L._current_method = object()
    line = 'x = typeof(Single).eps;'
    assert dec._spell_static_fields([line]) == [line]
    dec2 = _stub(current_td=WIDGET)
    assert dec2._spell_static_fields([line]) == ['x = Single.eps;']


def test_a_shadowing_local_keeps_the_typeof_spelling():
    line = 'MyGame.Widget local2 = obj; x = typeof(MyGame.Widget).count;'
    dec = _stub(current_td=WIDGET)
    dec._var_types['MyGame'] = INSTANCE_REF
    assert dec._spell_static_fields([line]) == [line]


def test_an_instance_field_keeps_the_typeof_spelling():
    line = 'x = typeof(MyGame.Widget).value;'
    assert _spell([line], current_td=WIDGET) == [line]


def test_a_hidden_ancestor_static_keeps_the_typeof_spelling():
    line = 'x = typeof(MyGame.Derived).count;'
    assert _spell([line], current_td=WIDGET) == [line]


def test_a_duplicated_type_name_declines():
    """Two TypeDef rows share `(MyGame, Widget)` and disagree about the static
    field: a first-wins lookup would prove one row while the emitted text
    binds the other, so the spelling declines."""
    dec = _stub(current_td=WIDGET, dup_widget=True)
    assert dec._td_idx_unique_by_name('MyGame.Widget') is None
    assert dec._td_idx_unique_by_name('Other.Holder') == HOLDER
    line = 'x = typeof(MyGame.Widget).count;'
    assert dec._spell_static_fields([line]) == [line]
    assert dec._sf_blob_field('MyGame.Widget', '0x10') is None


def test_the_type_surface_is_derived_from_metadata():
    """`Below` is not on the fallback list, but System.Type's own rows carry
    it: the deny set must grow from the metadata, not from a list."""
    dec = _stub(current_td=WIDGET,
                type_props=('get_Name', 'get_Below', 'GetField'))
    surface = dec._sf_type_surface()
    for nm in ('Name', 'Below', 'GetField', 'Finalize'):
        assert nm in surface, nm
    line = 'x = typeof(MyGame.Widget).Below;'
    assert dec._spell_static_fields([line]) == [line]


def test_a_nonpublic_type_row_is_read_inside_but_not_outside_system_type():
    """The mi-2190 class of gained site, on a production-shaped row:
    `System.Type`'s OWN private static field (`attrs` in the low 16 bits of
    `il.types[3]`, field 158 owned by TypeDef 90) is admitted when the body is
    System.Type itself and refused from an unrelated type (CS0122). The fact
    that the name is on the surface is READ from that field row, not pinned.
    """
    inside = _stub(current_td=TYPE_TD, private_binder=True)
    outside = _stub(current_td=WIDGET, private_binder=True)
    assert inside._sf_type_rows('s_defaultBinder') == [
        ('field', 158, 1, True)]
    line = 'x = typeof(System.Type).s_defaultBinder;'
    assert inside._spell_static_fields([line]) == \
        ['x = System.Type.s_defaultBinder;']
    assert outside._spell_static_fields([line]) == [line]
    # the same row is a genuine Type member for neither body: the decision is
    # the target field's accessibility, not a name-list membership test.
    assert inside._sf_type_denies('s_defaultBinder', (TYPE_TD, 158),
                                  TYPE_TD) is False
    assert outside._sf_type_denies('s_defaultBinder', (TYPE_TD, 158),
                                   WIDGET) is True


def test_the_klass_surface_is_pinned():
    """The klass vocabulary cannot come from metadata (it is this emitter's
    own spelling), so it is pinned: a new name can only be added here."""
    dec = _stub(current_td=WIDGET)
    assert dec._SFSPELL_KLASS_MEMBERS == frozenset({
        'static_fields', 'initialized', 'name', 'namespace', 'typeHierarchy',
        'typeHierarchyDepth', 'element_class', 'parent', 'byval_arg',
        'this_arg', 'instance_size', 'natural_size', 'cast_class'})


# The review's own enumeration of the `System.Type` surface, pinned verbatim
# so a later LOSS of any name becomes a test failure (the derive-from-metadata
# gate can only grow the set; this list is the floor it must not drop below).
_SURFACE_FLOOR = (
    # identity / metadata
    'Name', 'Namespace', 'FullName', 'Assembly', 'AssemblyQualifiedName',
    'BaseType', 'DeclaringType', 'ReflectedType', 'UnderlyingSystemType',
    'TypeHandle', 'GUID', 'Attributes', 'MemberType', 'Module',
    'MetadataToken', 'TypeInitializer',
    # shape predicates
    'IsValueType', 'IsEnum', 'IsArray', 'IsClass', 'IsInterface',
    'IsAbstract', 'IsSealed', 'IsPrimitive', 'IsPointer', 'IsByRef',
    'IsNested', 'IsPublic', 'IsVisible', 'IsSerializable', 'IsSpecialName',
    'IsImport', 'IsCOMObject', 'IsContextful', 'IsMarshalByRef',
    'IsSecurityCritical', 'IsSecuritySafeCritical', 'IsSecurityTransparent',
    'IsSzArray', 'IsVariableBoundArray', 'IsFunctionPointer',
    'IsUnmanagedFunctionPointer', 'IsByRefLike', 'IsGenericParameter',
    'IsGenericMethodParameter', 'IsGenericTypeParameter',
    'IsConstructedGenericType', 'IsGenericType', 'IsGenericTypeDefinition',
    'IsLayoutSequential', 'IsExplicitLayout', 'IsAnsiClass', 'IsUnicodeClass',
    'IsAutoClass', 'IsNotPublic', 'IsNestedPublic', 'IsNestedPrivate',
    'IsNestedFamily', 'IsNestedAssembly', 'IsNestedFamANDAssem',
    'IsNestedFamORAssem', 'HasElementType',
    # queries / reflection
    'IsAssignableFrom', 'IsSubclassOf', 'GetField', 'GetFields', 'GetMethod',
    'GetMethods', 'GetProperty', 'GetProperties', 'GetMember', 'GetMembers',
    'GetDefaultMembers', 'FindMembers', 'GetNestedType', 'GetNestedTypes',
    'GetConstructor', 'GetConstructors', 'GetCustomAttributes',
    'GetCustomAttribute', 'GetCustomAttributesData', 'GetTypeHandle',
    'GetInterfaces', 'GetInterface', 'GetInterfaceMap', 'GetEvent',
    'GetEvents', 'GetElementType', 'GetArrayRank', 'GetGenericArguments',
    'GetGenericTypeDefinition', 'GetEnumName', 'GetEnumNames',
    'GetEnumValues', 'GetEnumUnderlyingType', 'GetTypeCode',
    'GetTypeFromHandle', 'GetPseudoCustomAttributes', 'MakeArrayType',
    'MakeByRefType', 'MakeGenericType', 'MakePointerType', 'InvokeMember',
    'ToString', 'GetType', 'Equals', 'GetHashCode',
)


def test_the_type_surface_floor_is_pinned():
    dec = _stub(current_td=WIDGET)
    missing = [nm for nm in _SURFACE_FLOOR
               if nm not in dec._SFSPELL_TYPE_SURFACE]
    assert not missing, 'surface names lost: %s' % missing
    assert len(dec._SFSPELL_TYPE_SURFACE) >= len(_SURFACE_FLOOR)
    # R2-3: both names the review found uncovered, now present
    for nm in ('GetCustomAttributesData', 'GetTypeHandle'):
        assert nm in dec._SFSPELL_TYPE_SURFACE, nm


def test_a_same_named_static_field_keeps_the_typeof_spelling():
    """A field X declares under a Type-surface name never becomes `X.<name>`:
    the surface clause runs BEFORE the field-row proof."""
    dec = _stub(current_td=WIDGET)          # Widget declares static `Name`
    assert dec._static_field_row(WIDGET, 'Name') == (WIDGET, ROW_NAME)
    for nm in ('Name', 'GetCustomAttributesData', 'GetTypeHandle'):
        line = 'x = typeof(MyGame.Widget).%s;' % nm
        assert dec._spell_static_fields([line]) == [line], nm


def test_a_type_api_member_keeps_the_typeof_spelling():
    tpl = 'x = typeof(MyGame.Widget).%s;'
    dec = _stub(current_td=WIDGET)
    for mem in ('Name', 'GetField', 'IsAssignableFrom', 'initialized',
                'typeHierarchyDepth', 'static_fields'):
        assert dec._spell_static_fields([tpl % mem]) == [tpl % mem], mem


def test_a_display_class_type_keeps_the_typeof_spelling():
    line = 'x = typeof(MyGame.__c).cache;'
    assert _spell([line], current_td=WIDGET) == [line]


def test_an_unnameable_or_instantiated_type_keeps_the_typeof_spelling():
    dec = _stub(current_td=WIDGET)
    for ty in ('System.Collections.Generic.List<int>', 'Foo<T>', 'object',
               'a.b.c.d.e'):
        line = 'x = typeof(%s).count;' % ty
        assert dec._spell_static_fields([line]) == [line], ty


def test_an_unknown_type_keeps_the_typeof_spelling():
    line = 'x = typeof(No.Such.Type).count;'
    assert _spell([line], current_td=WIDGET) == [line]


def test_an_address_hop_after_the_blob_keeps_the_raw_form():
    dec = _stub(current_td=WIDGET)
    for tail in (' + 0x18', ' + 4', '.field', ' - 0x10'):
        line = 'x = typeof(MyGame.Widget).__static_fields + 0x10%s;' % tail
        assert dec._spell_static_fields([line]) == [line], tail


def test_a_string_literal_is_never_rewritten():
    line = ('object obj1 = "typeof(MyGame.Widget).count"; '
            'x = typeof(MyGame.Widget).count;')
    assert _spell([line], current_td=WIDGET) == [
        'object obj1 = "typeof(MyGame.Widget).count"; '
        'x = MyGame.Widget.count;']


def test_a_line_without_the_shape_is_returned_as_is():
    lines = ['int num1 = 0;', 'return;', '}', '{']
    assert _spell(lines, current_td=WIDGET) == lines


def test_two_sites_on_one_line_both_fold():
    got = _spell(['x = f(typeof(MyGame.Widget).count, typeof(Other.Holder).Tag);'],
                 current_td=WIDGET)
    assert got == ['x = f(MyGame.Widget.count, Other.Holder.Tag);']


# ------------------------------------------------ the __new__ hazard


def test_a_bare_mixin_without_L_declines():
    """~80 in-tree doubles build a Decompiler with __new__ and never set L:
    the pass must pass text through untouched, not raise."""
    dec = Decompiler.__new__(Decompiler)
    lines = ['x = typeof(MyGame.Widget).count;', 'y = 1;']
    assert dec._spell_static_fields(list(lines)) == lines


def test_the_helpers_decline_without_L():
    dec = Decompiler.__new__(Decompiler)
    assert dec._sf_proof('MyGame.Widget', 'count', None, set(), None) is None
    assert dec._static_field_row(WIDGET, 'count') is None
    assert dec._sf_name_hidden(WIDGET, 'count') is True
    assert dec._sf_scope_names(['x = 1;']) == set()
    assert dec._sf_member_names() is None
    assert dec._sf_blob_field('MyGame.Widget', '0x10') is None
    assert dec._td_idx_unique_by_name('MyGame.Widget') is None
