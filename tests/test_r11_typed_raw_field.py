"""r11-t1 pins: typed-base raw address -> unique metadata field.

The pass is decline-by-default, so the positive pins matter as much as the
counterexamples.  Every positive test here FAILS if the new module/wiring is
reverted (import or hook disappears); the wiring pin additionally fails if
the call site in ``_lift_method`` is removed while the module is kept.

Owners/spellings are synthetic, not copied from a game source; the offsets
follow the shipped r10-t1 rule (value-type field rows carry an extra 0x10
boxed header) and the array rule (0x20 array header, exact element stride).
"""
import inspect

from il2cpp.dec import Decompiler
from il2cpp.dec.typedraw import respell_typed_raw_fields


class FakeIl:
    """The exact metadata surface the pass reads, nothing more."""

    def __init__(self, typedefs, chains, own, sizes=None, names=None,
                 sizes_of_fields=None):
        self.meta = type('M', (), {'typedefs': typedefs})()
        self.types = sizes_of_fields or {}
        self._chains = chains
        self._own = own
        self._sizes = sizes or {}
        self._names = names or {}

    def type_name(self, ty, depth=0):
        td, _bits = ty
        return self._names.get(td, self.meta.typedefs[td].name)

    def instance_field_chain(self, td):
        return self._chains.get(td)

    def field_offset_map(self, td):
        return self._own.get(td)

    def value_type_size(self, td):
        return self._sizes.get(td)

    def _sf_field_size(self, ty, depth):
        return ty[1] if isinstance(ty, tuple) and len(ty) == 2 else None


def td(index, name, namespace='Demo', value=False):
    return type('TD', (), {
        'index': index, 'name': name, 'namespace': namespace,
        'is_valuetype': value,
    })()


def body(*lines):
    return list(lines)


def fake(names=None, value=False, extra=()):
    """One type 0 (Payload) plus a caller type 9."""
    payload = td(0, 'Payload', value=value)
    caller = td(9, 'Caller')
    # typedef lists are dense in a real binary: index 9 must exist at slot 9
    typedefs = [payload] + [td(i, '_Unused%d' % i) for i in range(1, 9)] \
        + [caller] + list(extra)
    return FakeIl(
        typedefs,
        {0: {0x10: ('First', 11), 0x14: ('Second', 12)},
         9: {0x18: ('Handle', 13)}},
        {0: {0x10: 'First', 0x14: 'Second'}, 9: {0x18: 'Handle'}},
        sizes={0: 8},
        names={0: 'Demo.Payload', 9: 'Demo.Caller'},
        sizes_of_fields={11: ('i4', 4), 12: ('f4', 4), 13: ('ref', 8)},
    )


# ---------------------------------------------------------------- positives
def test_value_type_local_uses_boxed_header_normalization():
    il = fake(value=True)
    lines = body(
        'Demo.Payload payload1 = default;',
        'float a = ((float*)((byte*)&payload1 + 0x0))[0];',
        'float b = ((float*)((byte*)&payload1 + 0x4))[0];',
        'float pad = ((float*)((byte*)&payload1 + 0x2))[0];',
    )
    out = respell_typed_raw_fields(lines, il, 9)
    assert out[1] == 'float a = payload1.First;'
    assert out[2] == 'float b = payload1.Second;'
    # native 0x2 -> metadata 0x12: no row starts there; decline.
    assert out[3] == lines[3]


def test_this_class_field_from_owner_typedef():
    il = fake()
    lines = body('((long*)((byte*)this + 0x18))[0] = 0;')
    assert respell_typed_raw_fields(lines, il, 9)[0] == 'this.Handle = 0;'


def test_typed_array_element_stride_and_index():
    il = fake(value=True)
    lines = body(
        'Demo.Payload[] payloadArray1 = new Demo.Payload[4];',
        '((float*)((byte*)payloadArray1 + 0x20))[0] = 1f;',
        '((float*)((byte*)payloadArray1 + 0x24))[0] = 2f;',
        '((float*)((byte*)payloadArray1 + 0x28))[0] = 3f;',
    )
    out = respell_typed_raw_fields(lines, il, 9)
    # 0x20 header + i*8; native field 0 / 4.
    assert out[1] == 'payloadArray1[0].First = 1f;'
    assert out[2] == 'payloadArray1[0].Second = 2f;'
    assert out[3] == 'payloadArray1[1].First = 3f;'


def test_hook_and_wiring_are_the_only_route_into_the_pass():
    il = fake(value=True)
    lines = body('float a = ((float*)((byte*)&payload1 + 0x0))[0];',
                 'Demo.Payload payload1 = default;')
    dec = Decompiler.__new__(Decompiler)
    dec.L = type('L', (), {'il': il})()
    dec.eh = None
    # declaration must precede the use for the CFG proof
    hooked = dec._typed_raw_field_pass(lines[::-1], 9)
    assert hooked[1] == 'float a = payload1.First;'
    src = inspect.getsource(Decompiler._lift_method)
    assert '_typed_raw_field_pass' in src


# ---------------------------------------------------------------- declines
def test_unknown_obj_base_is_untouched():
    il = fake(value=True)
    lines = body('object obj1 = null;',
                 'float a = ((float*)((byte*)obj1 + 0x0))[0];')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_primitive_alias_array_declines():
    # System.Int32 prints as `int` from type_name; its `m_value` row is not
    # a C# field an `int[]` element can access.  The primitive keyword must
    # never be usable as a typedef name in the declaration index.
    primitive = td(0, 'Int32')
    il = FakeIl([primitive, td(9, 'Caller')],
                {0: {0x10: ('m_value', 11)}, 9: {}},
                {0: {0x10: 'm_value'}, 9: {}},
                sizes={0: 4},
                names={0: 'int', 9: 'Demo.Caller'},
                sizes_of_fields={11: ('i4', 4)})
    lines = body('int[] intArray1 = default;',
                 '((int*)((byte*)intArray1 + 0x20))[0] = 7;')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_ambiguous_type_name_declines():
    # Two rows both print as `Payload`; the short-name key must be absent
    # from the unique-name index even though each full name is unique.
    a, b = td(0, 'Payload', value=True), td(1, 'Payload', value=True)
    rows = [a, b] + [td(i, '_Unused%d' % i) for i in range(2, 9)] + [td(9, 'Caller')]
    il = FakeIl(rows,
                {0: {0x10: ('First', 11)}, 1: {0x10: ('Other', 11)},
                 9: {}},
                {0: {0x10: 'First'}, 1: {0x10: 'Other'}, 9: {}},
                sizes={0: 4, 1: 4},
                names={0: 'A.Payload', 1: 'B.Payload', 9: 'Demo.Caller'},
                sizes_of_fields={11: ('i4', 4)})
    lines = body('Payload p = default;',
                 'float a = ((float*)((byte*)&p + 0x0))[0];')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_overlapping_field_declines():
    # Wide covers 0x10..0x18 and Narrow starts at 0x18: the exact row at
    # native 0x8 is not the sole owner of those bytes.
    il = fake()
    il._chains[0] = {0x10: ('Wide', 20), 0x18: ('Narrow', 21)}
    il._own[0] = {0x10: 'Wide', 0x18: 'Narrow'}
    il.types[20] = ('i8', 8)
    il.types[21] = ('i4', 4)
    il._chains[9] = {0x4: ('Wide', 20), 0x8: ('Narrow', 21)}
    il._own[9] = {0x4: 'Wide', 0x8: 'Narrow'}
    lines = body('int a = ((int*)((byte*)this + 0x8))[0];')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_ambiguous_offset_declines():
    class Ambiguous:
        def items(self):
            return [(0x10, ('First', 11)), (0x10, ('Shadow', 12))]

    il = fake(value=True)
    il._chains[0] = Ambiguous()
    il._own[0] = {0x10: 'First', 0x14: 'Shadow'}
    lines = body('Demo.Payload p = default;',
                 'float a = ((float*)((byte*)&p + 0x0))[0];')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_wrong_width_declines_even_with_unique_field():
    il = fake()
    lines = body(
        'int a = ((int*)((byte*)this + 0x18))[0];',
        'long b = ((long*)((byte*)this + 0x19))[0];',
    )
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_static_method_this_declines():
    il = fake()
    lines = body('((long*)((byte*)this + 0x18))[0] = 0;')
    assert respell_typed_raw_fields(lines, il, 9, is_static=True) == lines


def test_duplicate_alias_store_declines_all_sites():
    il = fake()
    lines = body(
        '((long*)((byte*)this + 0x18))[0] = a;',
        '((long*)((byte*)this + 0x18))[0] = b;',
    )
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_literals_and_comments_are_never_respelled():
    """r11-t5 F4: the scanner must see code only, never literal/comment text."""
    il = fake()
    literal = 'string s = "literal ((long*)((byte*)this + 0x18))[0] inside";'
    line_comment = '// ((long*)((byte*)this + 0x18))[0] = comment;'
    block_comment = '/* ((long*)((byte*)this + 0x18))[0] = block; */'
    real = '((long*)((byte*)this + 0x18))[0] = 0;'
    out = respell_typed_raw_fields(
        body(literal, line_comment, block_comment, real), il, 9)
    assert out[:3] == [literal, line_comment, block_comment]
    assert out[3] == 'this.Handle = 0;'


def test_eh_and_cfg_crossing_decline():
    il = fake(value=True)
    lines = body('Demo.Payload p = default;',
                 'float a = ((float*)((byte*)&p + 0x0))[0];')
    assert respell_typed_raw_fields(lines, il, 9, eh={'pads': [1]}) == lines
    crossed = body('Demo.Payload p = default;',
                   'if (flag) {',
                   'float a = ((float*)((byte*)&p + 0x0))[0];',
                   '}')
    assert respell_typed_raw_fields(crossed, il, 9) == crossed
