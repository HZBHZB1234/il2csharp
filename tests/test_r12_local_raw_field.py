"""r12-t1 pins: soundness guards on the existing `&namedStructLocal` proof.

This file does NOT extend the set of respelled sites.  The addressed-local
branch (unique declaration -> unique same-width field -> respell) already
shipped in r11-t1; r12-t1 only tightens it.  Against pre-r12 source (07bec77)
exactly four pins fail and the other sixteen pass, so only these four are
genuine revert detectors:

* test_hidden_sret_ret_buffer_declines_with_perfect_proof
* test_sret_name_never_serves_as_a_typed_array_home
* test_more_than_one_declaration_declines
* test_byref_argument_is_an_address_escape

They pin three guards: the hidden `__ret` sret buffer is never a field home
(addressed and bare-array spellings), an addressed local must have exactly
one emitted declaration, and `out`/`ref`/`in name` is an address escape.

The positive pins are regression coverage for the pre-existing path, not a
new capability; the remaining tests are byte-identical decline counterexamples.
Do not claim site-count gains from this change: the fixed-order 100-method A/B
on both fresh r12_head fixtures measured 0 changed bodies and 0 lift errors.
Owners/spellings are synthetic; offsets follow the shipped r10-t1 value-type
`+0x10` rule.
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


def fake(value=True):
    """Type 0 `Payload` (value type), caller type 9; two 4-byte own fields."""
    payload = td(0, 'Payload', value=value)
    caller = td(9, 'Caller')
    typedefs = [payload] + [td(i, '_Unused%d' % i) for i in range(1, 9)] \
        + [caller]
    return FakeIl(
        typedefs,
        {0: {0x10: ('First', 11), 0x14: ('Second', 12)}, 9: {}},
        {0: {0x10: 'First', 0x14: 'Second'}, 9: {}},
        sizes={0: 8},
        names={0: 'Demo.Payload', 9: 'Demo.Caller'},
        sizes_of_fields={11: ('i4', 4), 12: ('f4', 4)},
    )


# ---------------------------------------------------------------- positives
def test_named_struct_local_respells_through_unique_declaration():
    """The addressed-local proof itself: one decl, unique field, exact width."""
    il = fake()
    lines = body(
        'Demo.Payload payload1 = default;',
        'float a = ((float*)((byte*)&payload1 + 0x0))[0];',
    )
    out = respell_typed_raw_fields(lines, il, 9)
    assert out[1] == 'float a = payload1.First;'
    assert out[0] == lines[0]


def test_named_struct_local_uses_value_type_boxed_header():
    """Native displacement 0x4 claims metadata row 0x14 (0x10 header)."""
    il = fake()
    lines = body(
        'Demo.Payload payload1 = default;',
        'float b = ((float*)((byte*)&payload1 + 0x4))[0];',
    )
    assert respell_typed_raw_fields(lines, il, 9)[1] == \
        'float b = payload1.Second;'


def test_named_struct_local_load_and_store_both_respell():
    il = fake()
    lines = body(
        'Demo.Payload payload1 = default;',
        '((float*)((byte*)&payload1 + 0x0))[0] = value;',
        'float b = ((float*)((byte*)&payload1 + 0x4))[0];',
    )
    out = respell_typed_raw_fields(lines, il, 9)
    assert out[1] == 'payload1.First = value;'
    assert out[2] == 'float b = payload1.Second;'


def test_hook_and_wiring_are_the_only_route_into_the_pass():
    il = fake()
    lines = body('float a = ((float*)((byte*)&payload1 + 0x0))[0];',
                 'Demo.Payload payload1 = default;')
    dec = Decompiler.__new__(Decompiler)
    dec.L = type('L', (), {'il': il})()
    dec.eh = None
    hooked = dec._typed_raw_field_pass(lines[::-1], 9)
    assert hooked[1] == 'float a = payload1.First;'
    src = inspect.getsource(Decompiler._lift_method)
    assert '_typed_raw_field_pass' in src


# --------------------------------------------------------- sret / decl / escape
def test_hidden_sret_ret_buffer_declines_with_perfect_proof():
    """__ret must decline even though every other proof holds.

    Without the _SRET_RX guard this exact body respells to `__ret.First`,
    which invents a source field assignment on a compiler sret home.
    """
    il = fake()
    lines = body(
        'Demo.Payload __ret = default;',
        'float a = ((float*)((byte*)&__ret + 0x0))[0];',
    )
    assert respell_typed_raw_fields(lines, il, 9) == lines
    # A numbered sret spelling is declined too.
    numbered = body('Demo.Payload __ret1 = default;',
                    'float a = ((float*)((byte*)&__ret1 + 0x0))[0];')
    assert respell_typed_raw_fields(numbered, il, 9) == numbered


def test_sret_name_never_serves_as_a_typed_array_home():
    il = fake()
    lines = body('Demo.Payload[] __ret = new Demo.Payload[4];',
                 '((float*)((byte*)__ret + 0x20))[0] = 1f;')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_more_than_one_declaration_declines():
    """A second declaration (no `=`, so the write scan misses it) must veto."""
    il = fake()
    lines = body(
        'Demo.Payload payload1 = default;',
        'float a = ((float*)((byte*)&payload1 + 0x0))[0];',
        'Demo.Payload payload1;',
    )
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_byref_argument_is_an_address_escape():
    """`out`/`ref` hands the home away without any literal `&name`."""
    il = fake()
    for kw in ('out', 'ref', 'in'):
        lines = body(
            'Demo.Payload payload1 = default;',
            'float a = ((float*)((byte*)&payload1 + 0x0))[0];',
            'Helper(%s payload1);' % kw,
        )
        assert respell_typed_raw_fields(lines, il, 9) == lines, kw


def test_literal_address_take_declines():
    il = fake()
    lines = body(
        'Demo.Payload payload1 = default;',
        'float a = ((float*)((byte*)&payload1 + 0x0))[0];',
        'Use(&payload1);',
    )
    assert respell_typed_raw_fields(lines, il, 9) == lines


# ---------------------------------------------------------------- declines
def test_untyped_objn_local_declines():
    il = fake()
    lines = body('object obj1 = null;',
                 'float a = ((float*)((byte*)obj1 + 0x0))[0];')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_ambiguous_type_name_declines():
    a, b = td(0, 'Payload', value=True), td(1, 'Payload', value=True)
    rows = [a, b] + [td(i, '_Unused%d' % i) for i in range(2, 9)] + [td(9, 'Caller')]
    il = FakeIl(rows,
                {0: {0x10: ('First', 11)}, 1: {0x10: ('Other', 11)}, 9: {}},
                {0: {0x10: 'First'}, 1: {0x10: 'Other'}, 9: {}},
                sizes={0: 4, 1: 4},
                names={0: 'A.Payload', 1: 'B.Payload', 9: 'Demo.Caller'},
                sizes_of_fields={11: ('i4', 4)})
    lines = body('Payload p = default;',
                 'float a = ((float*)((byte*)&p + 0x0))[0];')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_primitive_keyword_alias_declines():
    primitive = td(0, 'Int32')
    il = FakeIl([primitive, td(9, 'Caller')],
                {0: {0x10: ('m_value', 11)}, 9: {}},
                {0: {0x10: 'm_value'}, 9: {}},
                sizes={0: 4},
                names={0: 'int', 9: 'Demo.Caller'},
                sizes_of_fields={11: ('i4', 4)})
    lines = body('int intArray1 = default;',
                 'float a = ((float*)((byte*)&intArray1 + 0x0))[0];')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_addressed_array_local_declines():
    il = fake()
    lines = body('Demo.Payload[] payloadArray1 = new Demo.Payload[4];',
                 '((float*)((byte*)&payloadArray1 + 0x0))[0] = 1f;')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_wrong_width_declines():
    il = fake()
    lines = body('Demo.Payload payload1 = default;',
                 'long a = ((long*)((byte*)&payload1 + 0x0))[0];')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_offset_without_unique_field_declines():
    il = fake()
    lines = body('Demo.Payload payload1 = default;',
                 'float a = ((float*)((byte*)&payload1 + 0x2))[0];')
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_alias_write_declines():
    il = fake()
    lines = body(
        'Demo.Payload payload1 = default;',
        '((float*)((byte*)&payload1 + 0x0))[0] = a;',
        '((float*)((byte*)&payload1 + 0x0))[0] = b;',
    )
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_eh_region_declines_whole_method():
    il = fake()
    lines = body('Demo.Payload payload1 = default;',
                 'float a = ((float*)((byte*)&payload1 + 0x0))[0];')
    assert respell_typed_raw_fields(lines, il, 9, eh={'pads': [1]}) == lines


def test_cfg_boundary_between_declaration_and_use_declines():
    il = fake()
    lines = body(
        'Demo.Payload payload1 = default;',
        'if (flag) {',
        'float a = ((float*)((byte*)&payload1 + 0x0))[0];',
        '}',
    )
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_whole_local_write_declines():
    il = fake()
    lines = body(
        'Demo.Payload payload1 = default;',
        'float a = ((float*)((byte*)&payload1 + 0x0))[0];',
        'payload1 = other;',
    )
    assert respell_typed_raw_fields(lines, il, 9) == lines


def test_literals_and_comments_are_never_respelled():
    il = fake()
    literal = 'string s = "((float*)((byte*)&payload1 + 0x0))[0]";'
    line_comment = '// ((float*)((byte*)&payload1 + 0x0))[0] = c;'
    real = 'float a = ((float*)((byte*)&payload1 + 0x0))[0];'
    lines = body('Demo.Payload payload1 = default;', literal, line_comment, real)
    out = respell_typed_raw_fields(lines, il, 9)
    assert out[:3] == lines[:3]
    assert out[3] == 'float a = payload1.First;'
