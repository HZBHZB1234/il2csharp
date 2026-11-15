"""Round 6 signature facts the metadata states as CUSTOM ATTRIBUTES.

Three facts the emitter could not express before, each proved from
metadata and each declining to today's byte-identical text when the proof
is absent:

1. `this` on an extension receiver. The compiler marks an extension method
   with `System.Runtime.CompilerServices.ExtensionAttribute` on the METHOD
   -- `ParamDef` has no marker, and "first parameter of a static method" is
   not a proof (it would relabel every ordinary static helper).
2. `params` on a `ParamArrayAttribute` PARAMETER. The array shape alone is
   not a proof: `void M(int[] xs)` is not `void M(params int[] xs)`.
3. `typeof(OpenGeneric)` for a generic DEFINITION. A definition has no
   closed C# name, so the bare spelling is CS0305; the legal form is
   `typeof(Name<>)`.

The attribute decoder reads the v29+ blob header only (count + fixed 4-byte
constructor rows), and it is IMAGE-SCOPED: metadata tokens are per-image
rids, so rows carrying the same token value in different images describe
different types (measured on unitask: `Mono.RuntimeMarshal.
FreeAssemblyName`, 0x0600004A, would otherwise inherit UnityEngine's
`FreeFunctionAttribute` and an `AsyncStateMachineAttribute` from six other
images' row 74). The image row's trailing (customAttributeStart,
customAttributeCount) pair is used only when the windows are contiguous in
image order, inside the table, and token-ordered.

Every test below is portable: the metadata is a synthetic byte buffer with
the real layout, not a fixture.
"""
import struct
from types import SimpleNamespace as NS

import pytest

from il2cpp.emitter import Emitter
from il2cpp.runtime.types import _TypesMixin


# ---------------------------------------------------------------------------
# a stand-in Il2Cpp: only the three mixin methods the decoder needs
# ---------------------------------------------------------------------------
class _Meta:
    """metadata stand-in carrying the real header/table byte layout."""

    def __init__(self, d, hdr, version=31, methods=(), typedefs=()):
        self.d = d
        self.hdr = hdr
        self.version = version
        self.methods = list(methods)
        self.typedefs = list(typedefs)


class _Il(_TypesMixin):
    def __init__(self, meta):
        self.meta = meta


EXT = 'System.Runtime.CompilerServices.ExtensionAttribute'
PA = 'System.ParamArrayAttribute'
OBSOLETE = 'System.ObsoleteAttribute'

# ctor MethodDef row of each attribute type
CTOR_EXT, CTOR_PA, CTOR_OBSOLETE = 0, 1, 2
T_METHOD_A = 0x06000005     # image 0
T_METHOD_B = 0x06000007     # image 0, no attributes
T_PARAM_A = 0x08000001      # image 0
T_METHOD_SHARED = 0x06000009  # the SAME value in both images


def _blob(*ctors):
    """One attribute blob: compressed count, then fixed 4-byte ctors."""
    return bytes([len(ctors)]) + b''.join(struct.pack('<i', c) for c in ctors)


def make_attr_metadata(blobs=None, windows=None, version=31, drop_tables=False,
                       ctor_rows=((CTOR_EXT, EXT), (CTOR_PA, PA),
                                  (CTOR_OBSOLETE, OBSOLETE))):
    """Build a metadata byte buffer with an attribute blob + range table.

    `blobs` is the sequence of blob byte strings laid out back to back;
    `windows` is a sequence of (start_row, row_count) per image.
    """
    if blobs is None:
        blobs = [_blob(CTOR_EXT), _blob(), _blob(CTOR_PA), _blob(CTOR_OBSOLETE)]
    offsets = []
    acc = 0
    for b in blobs:
        offsets.append(acc)
        acc += len(b)
    blob_data = b''.join(blobs)
    # rows: (token, blob start) -- image 0: A=ext, B=none, param_a=pa;
    # image 1: the same token value A but Obsolete.
    rows = [(T_METHOD_A, offsets[0]), (T_METHOD_B, offsets[1]),
            (T_PARAM_A, offsets[2]), (T_METHOD_SHARED, offsets[3])]
    if windows is None:
        windows = [(0, 3), (3, 1)]
    range_data = b''.join(struct.pack('<Ii', t, s) for t, s in rows)
    images = []
    prev_end = 0
    for start, count in windows:
        images.append((start, count))
        prev_end = start + count
    image_stride = 40
    image_data = bytearray()
    for start, count in images:
        row = bytearray(image_stride)
        struct.pack_into('<i', row, image_stride - 8, start)
        struct.pack_into('<I', row, image_stride - 4, max(count, 0))
        image_data += row
    d = blob_data + range_data + bytes(image_data)
    hdr = {
        'attributeDataOffset': 0,
        'attributeDataSize': len(blob_data),
        'attributeDataRangeOffset': len(blob_data),
        'attributeDataRangeSize': len(range_data),
        'imagesOffset': len(blob_data) + len(range_data),
        'imagesSize': len(image_data),
        'imagesCount': len(images),
    }
    if drop_tables:
        hdr = {}
    # attribute constructor rows: each is a MethodDef named '.ctor' owned by
    # the typedef that names the attribute type.
    methods, typedefs = [], []
    for ti, (ctor_index, full) in enumerate(ctor_rows):
        ns, _, name = full.rpartition('.')
        typedefs.append(NS(index=ti, namespace=ns, name=name, declaring=-1,
                           generic_container=-1, is_valuetype=False,
                           method_start=0, method_count=0, token=0x02000000 | (ti + 1)))
        while len(methods) <= ctor_index:
            methods.append(None)
        methods[ctor_index] = NS(name='.ctor', declaring=ti, token=0x06000000 | (ctor_index + 1),
                                 index=ctor_index)
    meta = _Meta(d, hdr, version=version, methods=methods, typedefs=typedefs)
    return _Il(meta)


# ---------------------------------------------------------------------------
# 1. the decoder: blob header, image windows, decline arms
# ---------------------------------------------------------------------------
def test_decoder_reads_ctor_list_from_the_blob_header():
    il = make_attr_metadata()
    assert il.has_custom_attr(T_METHOD_A, EXT, 0) is True
    assert il.has_custom_attr(T_PARAM_A, PA, 0) is True
    assert il.has_custom_attr(T_METHOD_A, PA, 0) is False
    assert il.has_custom_attr(T_METHOD_B, EXT, 0) is False   # a 0-count blob


def test_decoder_is_image_scoped_not_union_over_token_value():
    """The same token value in another image is a different row."""
    il = make_attr_metadata()
    assert il.has_custom_attr(T_METHOD_SHARED, OBSOLETE, 1) is True
    assert il.has_custom_attr(T_METHOD_SHARED, OBSOLETE, 0) is False
    assert il.has_custom_attr(T_METHOD_SHARED, EXT, 1) is False
    # and the two images really are disjoint answers for one token value
    assert il.custom_attr_ctors(T_METHOD_SHARED, 0) == frozenset()
    assert il.custom_attr_ctors(T_METHOD_SHARED, 1) == frozenset({CTOR_OBSOLETE})


def test_decoder_declines_without_an_image():
    il = make_attr_metadata()
    assert il.custom_attr_ctors(T_METHOD_A, -1) is None
    assert il.has_custom_attr(T_METHOD_A, EXT, -1) is None
    assert il.has_custom_attr(T_METHOD_A, EXT, None) is None


def test_decoder_declines_on_pre_v29_metadata():
    il = make_attr_metadata(version=27)
    assert il.has_custom_attr(T_METHOD_A, EXT, 0) is None


def test_decoder_declines_when_the_attribute_tables_are_absent():
    il = make_attr_metadata(drop_tables=True)
    assert il.has_custom_attr(T_METHOD_A, EXT, 0) is None


@pytest.mark.parametrize('windows', [
    [(1, 3), (3, 1)],      # first window does not start at row 0
    [(0, 2), (1, 2)],      # second window overlaps the first
    [(0, 4), (4, 4)],      # a window runs past the table
])
def test_decoder_declines_when_the_image_windows_are_not_contiguous(windows):
    il = make_attr_metadata(windows=windows)
    assert il.has_custom_attr(T_METHOD_A, EXT, 0) is None


def test_decoder_declines_when_a_window_is_not_token_ordered():
    # swap the first two rows' tokens so image 0's window descends
    il = make_attr_metadata()
    d = bytearray(il.meta.d)
    ro = il.meta.hdr['attributeDataRangeOffset']
    first = struct.unpack_from('<I', d, ro)[0]
    second = struct.unpack_from('<I', d, ro + 8)[0]
    struct.pack_into('<I', d, ro, second)
    struct.pack_into('<I', d, ro + 8, first)
    il.meta.d = bytes(d)
    assert il.has_custom_attr(T_METHOD_A, EXT, 0) is None


def test_decoder_declines_when_a_constructor_row_is_out_of_range():
    il = make_attr_metadata()
    d = bytearray(il.meta.d)
    # the first blob's single ctor row -> an impossible MethodDef index
    struct.pack_into('<i', d, 1, 999999)
    il.meta.d = bytes(d)
    assert il.has_custom_attr(T_METHOD_A, EXT, 0) is None
    # a bad row must not poison an unrelated image's window
    assert il.has_custom_attr(T_METHOD_SHARED, OBSOLETE, 1) is True


def test_decoder_rejects_an_implausible_attribute_count():
    il = make_attr_metadata()
    d = bytearray(il.meta.d)
    d[0] = 0xF0          # 5-byte compressed form: a huge count
    d[1:5] = struct.pack('<I', 0x7FFFFFFF)
    il.meta.d = bytes(d)
    assert il.has_custom_attr(T_METHOD_A, EXT, 0) is None


# ---------------------------------------------------------------------------
# 2. signatures: `this` / `params`
# ---------------------------------------------------------------------------
VOID = (0, 0x01 << 16)
INT = (0, 0x08 << 16)
INT_ARRAY = (50, 0x1d << 16)
REF_INT = (0, (0x08 << 16) | (1 << 29))
TYPE_NAMES = {VOID: 'void', INT: 'int', INT_ARRAY: 'int[]', REF_INT: 'int'}
I_VOID, I_INT, I_INT_ARRAY, I_REF_INT = 0, 1, 2, 3

STATIC_CLASS = 0x80 | 0x100      # abstract + sealed -- how C# spells static


class _SigIl:
    """The emitter-facing surface: types, names, and the attribute decoder."""

    def __init__(self, attr_il):
        self.types = [VOID, INT, INT_ARRAY, REF_INT]
        self._attr = attr_il
        self.meta = attr_il.meta if attr_il is not None else None
        self._nested = {}

    def type_name(self, t):
        return TYPE_NAMES.get(t, 'object')

    def _type_enum(self, t):
        return (t[1] >> 16) & 0xFF if t else 0

    def has_custom_attr(self, token, full_name, image=-1):
        if self._attr is None:
            return None
        return self._attr.has_custom_attr(token, full_name, image)

    def _nested_owner(self, ti):
        return None

    def _type_param_names(self, td):
        return ['T'] * getattr(td, 'arity', 0)


def make_sig_emitter(attr_il, methods, typedefs):
    """Emitter surface over the SAME metadata the attribute decoder reads.

    The attribute constructor rows, the attribute typedefs and the method
    under test live in one metadata: appending the test method (with a
    fresh row index) and slotting its TypeDef at its own index keeps every
    row reference -- ctor indices, `.declaring` -- valid, exactly as the
    real metadata does.
    """
    base = attr_il.meta
    for m in methods:
        m.index = len(base.methods)
        base.methods.append(m)
    for td in typedefs:
        while len(base.typedefs) <= td.index:
            base.typedefs.append(NS(index=len(base.typedefs), namespace='', name='',
                                    declaring=-1, generic_container=-1,
                                    is_valuetype=False, method_start=0,
                                    method_count=0))
        base.typedefs[td.index] = td
    e = Emitter.__new__(Emitter)
    il = _SigIl(attr_il)
    meta = NS(methods=base.methods, typedefs=base.typedefs, fields=[],
              generic_containers=[], generic_parameters=[], gp_constraints=[],
              param_default_values={},
              getstr=lambda i: 'P',
              method_params=lambda m: getattr(m, 'ps', []),
              type_methods=lambda td: [], type_fields=lambda td: [],
              generic_container_params=lambda gc: [],
              generic_param=lambda gi: None,
              generic_param_constraints=lambda gi: [])
    e.meta = meta
    il.meta = meta
    e.il = il
    return e


def P(p_type, name, token):
    return NS(type=p_type, name=name, token=token)


def M(name='Foo', static=True, token=T_METHOD_A, ps=(), image=0,
      generic_container=-1, index=0, flags=None):
    return NS(name=name, is_static=static, return_type=I_VOID,
              flags=(0x16 if static else 0x06) if flags is None else flags, declaring=10, generic_container=generic_container,
              parameter_start=0, ps=list(ps), token=token, image=image, index=index,
              param_count=len(ps), addr=0, slot=0xFFFF)


def TD(flags=STATIC_CLASS, name='Ext', index=10):
    return NS(index=index, name=name, namespace='', flags=flags, parent=-1,
              generic_container=-1, declaring=-1, interfaces_count=0,
              nested_count=0, nested_start=0, method_start=0, method_count=0,
              vtable_count=0, is_valuetype=False, is_enum=False)


def sig(attr_il, m, td):
    e = make_sig_emitter(attr_il, [m], [td])
    return e.method_sig(m, td)


def test_extension_receiver_takes_this():
    il = make_attr_metadata()
    m = M(ps=[P(I_INT, 'value', T_PARAM_A)])
    assert sig(il, m, TD()) == 'public static void Foo(this int value)'


def test_params_parameter_takes_params():
    il = make_attr_metadata()
    m = M(name='Sum', static=False, token=T_METHOD_B,
          ps=[P(I_INT_ARRAY, 'xs', T_PARAM_A)])
    assert sig(il, m, TD(flags=0)) == 'public void Sum(params int[] xs)'


def test_ordinary_array_parameter_keeps_its_spelling():
    """No ParamArrayAttribute row: an array parameter is not `params`."""
    il = make_attr_metadata()
    m = M(name='Sum', static=False, token=T_METHOD_B,
          ps=[P(I_INT_ARRAY, 'xs', 0x08000099)])
    assert sig(il, m, TD(flags=0)) == 'public void Sum(int[] xs)'


def test_ordinary_static_helper_keeps_its_first_parameter():
    """A static method WITHOUT the attribute is not an extension method."""
    il = make_attr_metadata()
    m = M(ps=[P(I_INT, 'value', T_PARAM_A)])
    m.token = T_METHOD_B
    assert sig(il, m, TD()) == 'public static void Foo(int value)'


@pytest.mark.parametrize('flags,name', [
    (0x80, 'abstract class'),          # abstract only
    (0x100, 'sealed class'),           # sealed only
    (0x80 | 0x100 | 0x20, 'interface'),  # abstract+sealed interface bits
])
def test_this_declines_outside_a_static_class(flags, name):
    il = make_attr_metadata()
    m = M(ps=[P(I_INT, 'value', T_PARAM_A)])
    out = sig(il, m, TD(flags=flags))
    assert '(this ' not in out and 'Foo(int value)' in out


def test_this_declines_on_a_non_static_method():
    il = make_attr_metadata()
    m = M(static=False, ps=[P(I_INT, 'value', T_PARAM_A)])
    assert sig(il, m, TD()) == 'public void Foo(int value)'


def test_this_declines_on_a_byref_receiver():
    """`this ref`/`this in` receivers are not proved this round: the
    emitted `ref` spelling already owns that position."""
    il = make_attr_metadata()
    m = M(ps=[P(I_REF_INT, 'value', T_PARAM_A), P(I_INT, 'other', 0x08000002)])
    assert sig(il, m, TD()) == 'public static void Foo(ref int value, int other)'


def test_params_declines_on_a_byref_parameter():
    il = make_attr_metadata()
    m = M(name='Sum', static=False, token=T_METHOD_B,
          ps=[P(I_REF_INT, 'xs', T_PARAM_A)])
    assert sig(il, m, TD(flags=0)) == 'public void Sum(ref int xs)'


def test_params_declines_when_the_parameter_is_not_an_array():
    """The attribute alone is not enough: C# requires an array type."""
    il = make_attr_metadata()
    m = M(name='Sum', static=False, token=T_METHOD_B,
          ps=[P(I_INT, 'xs', T_PARAM_A)])
    assert sig(il, m, TD(flags=0)) == 'public void Sum(int xs)'


def test_params_declines_on_a_parameter_that_carries_a_default():
    """`params int[] xs = null` is CS1751: the default suffix is the older
    emitted fact, so it wins and the marker is dropped."""
    il = make_attr_metadata()
    m = M(name='Sum', static=False, token=T_METHOD_B,
          ps=[P(I_INT_ARRAY, 'xs', T_PARAM_A)])
    e = make_sig_emitter(il, [m], [TD(flags=0)])
    e._param_default_suffix = lambda *a: (' = null', True)
    e._strip_mid_defaults = lambda ps, info: ps
    assert e.method_sig(m, TD(flags=0)) == \
        'public void Sum(int[] xs = null)'


def test_both_modifiers_decline_when_the_blob_is_unreadable():
    il = make_attr_metadata(version=27)
    m = M(ps=[P(I_INT, 'value', T_PARAM_A), P(I_INT_ARRAY, 'rest', 0x08000002)])
    assert sig(il, m, TD()) == 'public static void Foo(int value, int[] rest)'


def test_constructor_parameters_take_params_but_never_this():
    il = make_attr_metadata()
    ctor = M(name='.ctor', static=False, token=T_METHOD_B,
             ps=[P(I_INT_ARRAY, 'xs', T_PARAM_A)])
    e = make_sig_emitter(il, [ctor], [TD(index=10, name='Bag')])
    assert e.ctor_sig(ctor, TD(index=10, name='Bag')) == 'public Bag(params int[] xs)'


def test_this_and_params_use_the_declaring_methods_image():
    """A parameter row is only meaningful in its method's image window."""
    il = make_attr_metadata()
    m = M(ps=[P(I_INT, 'value', T_PARAM_A)])
    m.image = 1                     # the OTHER image: no Extension row
    assert sig(il, m, TD()) == 'public static void Foo(int value)'


# ---------------------------------------------------------------------------
# 3. `typeof(<generic definition<>>)`
# ---------------------------------------------------------------------------
DEF_OPEN = 'RGame.ScriptableCoreKit.VariableSlot'
DEF_TWO = 'System.Collections.Generic.Dictionary'
CLOSED = 'System.Collections.Generic.List'
IFACE_PLAIN = 'Cysharp.Threading.Tasks.IUniTaskSource'


class _TypeIl:
    """type_name surface for the typeof table: name -> arity of a DEFINITION."""

    def __init__(self, typedefs, nested=()):
        self.meta = NS(typedefs=typedefs)
        self.names = {}
        self.nested = set(nested)

    def type_name(self, t):
        return self.names.get(t, 'object')

    def _nested_owner(self, ti):
        return 0 if ti in self.nested else None


def make_typeof_emitter(specs):
    """`specs`: [(emitted spelling, metadata name, arity, nested)]."""
    tds, names, nested = [], {}, []
    for i, (emitted, meta_name, arity, nestedflag) in enumerate(specs):
        tds.append(NS(index=i, name=meta_name, namespace='', declaring=-1,
                      generic_container=(i if arity else -1),
                      is_valuetype=False, nested_count=1 if nestedflag else 0,
                      nested_start=0, method_start=0, method_count=0))
        names[(i, 0x12 << 16)] = emitted
        if nestedflag:
            nested.append(i)
    il = _TypeIl(tds, nested)
    il.names = names
    e = Emitter.__new__(Emitter)
    e.il = il
    e.meta = il.meta
    return e


def test_typeof_a_generic_definition_becomes_the_open_form():
    e = make_typeof_emitter([(DEF_OPEN, 'VariableSlot`1', 1, False)])
    line = 'Type t = Type.GetTypeFromHandle(typeof(%s));' % DEF_OPEN
    assert e._open_generic_typeof(line) == (
        'Type t = Type.GetTypeFromHandle(typeof(%s<>));' % DEF_OPEN)


def test_typeof_uses_the_short_spelling_the_file_really_carries():
    """After `strip_namespaces` the argument is the last path segment."""
    e = make_typeof_emitter([(DEF_OPEN, 'VariableSlot`1', 1, False)])
    assert e._open_generic_typeof('var t = typeof(VariableSlot);') == \
        'var t = typeof(VariableSlot<>);'


def test_typeof_a_two_arity_definition_uses_both_commas():
    e = make_typeof_emitter([(DEF_TWO, 'Dictionary`2', 2, False)])
    assert e._open_generic_typeof('var t = typeof(%s);' % DEF_TWO) == \
        'var t = typeof(%s<,>);' % DEF_TWO


@pytest.mark.parametrize('line', [
    'var t = typeof(System.Collections.Generic.List<int>);',
    'var t = typeof(List<Dictionary<string, int>>);',
    'var t = typeof(int);',
    'var t = typeof(string);',
    'var t = typeof(System.Type);',
    'var t = typeof(int[]);',
    'var t = typeof(System.Type*);',
])
def test_closed_and_primitive_typeof_forms_are_untouched(line):
    e = make_typeof_emitter([(DEF_OPEN, 'VariableSlot`1', 1, False),
                             (DEF_TWO, 'Dictionary`2', 2, False),
                             (CLOSED, 'List`1', 1, False)])
    assert e._open_generic_typeof(line) == line


def test_typeof_does_not_rewrite_inside_a_string_literal_or_comment():
    e = make_typeof_emitter([(DEF_OPEN, 'VariableSlot`1', 1, False)])
    text = '\n'.join(['Debug.Log("typeof(%s)");' % DEF_OPEN,
                      '// typeof(%s)' % DEF_OPEN,
                      'var t = typeof(%s);' % DEF_OPEN])
    assert e._open_generic_typeof(text) == '\n'.join([
        'Debug.Log("typeof(%s)");' % DEF_OPEN,
        '// typeof(%s)' % DEF_OPEN,
        'var t = typeof(%s<>);' % DEF_OPEN])


def test_typeof_declines_a_definition_beside_a_same_named_type():
    """`IUniTaskSource` (plain) vs `IUniTaskSource<T>`: the bare spelling
    names two metadata rows, so nothing is proved and the text is kept."""
    e = make_typeof_emitter([(IFACE_PLAIN, 'IUniTaskSource', 0, False),
                             (IFACE_PLAIN, 'IUniTaskSource`1', 1, False)])
    line = 'var t = typeof(%s);' % IFACE_PLAIN
    assert e._open_generic_typeof(line) == line


def test_typeof_declines_two_definitions_with_one_spelling():
    e = make_typeof_emitter([(DEF_OPEN, 'VariableSlot`1', 1, False),
                             (DEF_OPEN, 'VariableSlot`2', 2, False)])
    line = 'var t = typeof(%s);' % DEF_OPEN
    assert e._open_generic_typeof(line) == line


def test_typeof_declines_a_nested_generic_definition():
    """A nested type's name carries its owner's mirrored parameters, so the
    open form is not derivable from the arity suffix."""
    e = make_typeof_emitter([(DEF_OPEN, 'VariableSlot`1', 1, True)])
    line = 'var t = typeof(%s);' % DEF_OPEN
    assert e._open_generic_typeof(line) == line


def test_typeof_declines_a_metadata_name_ending_in_an_arity_suffix():
    """`Foo_1` is indistinguishable from the emitter's own collision name."""
    e = make_typeof_emitter([('NS.Foo_1', 'Foo_1`1', 1, False)])
    line = 'var t = typeof(NS.Foo_1);'
    assert e._open_generic_typeof(line) == line


def test_typeof_declines_when_no_metadata_names_the_argument():
    e = make_typeof_emitter([(DEF_OPEN, 'VariableSlot`1', 1, False)])
    line = 'var t = typeof(System.Mystery.Type);'
    assert e._open_generic_typeof(line) == line


def test_typeof_is_idempotent_and_handles_several_sites_on_one_line():
    e = make_typeof_emitter([(DEF_OPEN, 'VariableSlot`1', 1, False)])
    line = 'if (typeof(%s) == typeof(%s)) { }' % (DEF_OPEN, DEF_OPEN)
    once = e._open_generic_typeof(line)
    assert once == 'if (typeof(%s<>) == typeof(%s<>)) { }' % (DEF_OPEN, DEF_OPEN)
    assert e._open_generic_typeof(once) == once
