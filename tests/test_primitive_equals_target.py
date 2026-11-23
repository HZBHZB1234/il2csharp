"""r16-t3/t65 portable pins for `_shared_primitive_equals_target`.

The resolver names a folded `T.Equals(T)` only when EVERY candidate is a
primitive scalar owner whose own TypeDef.byval row and one declared parameter
are that same primitive, the receiver is a native stack slot, and RDX carries
a metadata-typed load-shaped value.  No fixture is required: metadata rows,
the six callee bytes and both argument expressions are constructed here so the
counterexamples the review demonstrated are pinned directly.  The two
`test_rejects_*` pins plus the literal/computed/receiver declines are the
t65 revert detectors (six pins fail on the pre-t65 helper); the ambiguity,
width, generic/static/return tests are regression coverage for pre-existing
guards and pass on both sides.
"""
from types import SimpleNamespace as NS

from il2cpp import Expr, Lifter, MethodDef, ParamDef

INT = (200, 0x08 << 16)
UINT = (268, 0x09 << 16)
STRUCT = (300, 0x11 << 16)
BOOL = (302, 0x02 << 16)
MISMATCH = (999, 0x08 << 16)
RET_BOOL = (1, 0x02 << 16)
EQ32 = bytes.fromhex('39110f94c0c3')   # cmp [rcx], edx ; sete al ; ret
EQ8 = bytes.fromhex('38110f94c0c3')    # cmp [rcx], dl  ; sete al ; ret


def _method(index, declaring, param_type, name='Equals'):
    return MethodDef(index, name, declaring, 3, param_type, -1, 0, 0, 0, 0, 1)


def _td(index, byval):
    return NS(index=index, byval=byval, is_valuetype=True,
              generic_container=-1, name='td%d' % index)


def _indexed(rows):
    """TypeDef table with real row indices, as the resolver expects."""
    table = [None] * (max(rows) + 1)
    for index, row in rows.items():
        table[index] = row
    return table


def _decoder(code=EQ32):
    return NS(read=lambda va, n: code)


def _setup():
    """Int32/UInt32 share a body; the rest are adversarial candidates."""
    lift = Lifter.__new__(Lifter)
    lift.meta = NS(
        methods=[
            _method(0, 200, 0),   # Int32.Equals(int)      -> true owner
            _method(1, 268, 1),   # UInt32.Equals(uint)    -> co-candidate
            _method(2, 300, 0),   # MyStruct.Equals(int)   -> non-primitive
            _method(3, 301, 0),   # row data 999, declared 301 -> self-mismatch
            _method(4, 200, 0),   # second Int32.Equals(int) -> ambiguous
            _method(5, 302, 5),   # Boolean.Equals(bool)
        ],
        typedefs=_indexed({
            200: _td(200, 0), 268: _td(268, 1), 300: _td(300, 2),
            301: _td(301, 4), 302: _td(302, 5),
        }),
        method_params=lambda m: [ParamDef('obj', 0, m.parameter_start)],
    )
    lift.il = NS(types=[INT, UINT, STRUCT, RET_BOOL, MISMATCH, BOOL])
    lift.bin = _decoder()
    return lift


def _call(lift, cands, arg=None, recv=None, target=0x180e4c380):
    arg = arg if arg is not None else Expr('vector.m_Position.m_Z', INT, 'int')
    recv = recv if recv is not None else Expr('&s_18', None, 'ptr')
    return lift._shared_primitive_equals_target(
        cands, [recv, arg], target)


PAIR = [('method', 0), ('method', 1)]


def test_int32_argument_selects_the_primitive_owner():
    lift = _setup()
    assert _call(lift, PAIR) == ('method', 0)
    assert _call(lift, list(reversed(PAIR))) == ('method', 0)


def test_bool_width_body_and_bool_owner():
    lift = _setup()
    lift.bin = _decoder(EQ8)
    assert _call(lift, [('method', 5), ('method', 1)],
                 arg=Expr('flag1', BOOL, 'int')) == ('method', 5)


def test_rejects_non_primitive_owner_claiming_the_argument():
    lift = _setup()
    # Pre-t65: MyStruct.Equals(int) is the sole param match and is accepted.
    assert _call(lift, [('method', 2), ('method', 1)]) is None


def test_rejects_owner_whose_own_row_is_not_its_parameter_type():
    lift = _setup()
    # Pre-t65: declaring TypeDef 301 is a valuetype, so its Equals(int) wins.
    assert _call(lift, [('method', 3), ('method', 1)]) is None


def test_declines_two_owners_claiming_the_same_argument():
    lift = _setup()
    assert _call(lift, [('method', 0), ('method', 4)]) is None


def test_declines_metadata_typed_literal_argument():
    lift = _setup()
    # Pre-t65: _piece_value's numeric text carries the same primitive type.
    for text in ('36', '0x24', 'true', 'false', 'null'):
        assert _call(lift, PAIR, arg=Expr(text, INT, 'int')) is None, text


def test_declines_computed_argument():
    lift = _setup()
    assert _call(lift, PAIR, arg=Expr('a + 1', INT, 'int')) is None


def test_declines_non_stack_receivers():
    lift = _setup()
    for text in ('&this.m_Value', '&arr[0]', '&data_100', 's_18', '&x.y[0]'):
        assert _call(lift, PAIR, recv=Expr(text, None, 'ptr')) is None, text


def test_accepts_stack_slot_receivers():
    lift = _setup()
    for text in ('&s_18', '&s_ffffffffffffffd0'):
        assert _call(lift, PAIR, recv=Expr(text, None, 'ptr')) == ('method', 0)


def test_native_body_gate_is_width_correct_and_six_bytes():
    lift = _setup()
    for code in (bytes.fromhex('3a110f94c0c3'),   # wrong cmp opcode
                 bytes.fromhex('4839110f94c0'),   # 64-bit cmp, shifted tail
                 bytes.fromhex('39110f94c0'),     # truncated body
                 EQ8):                            # wrong width for int arg
        lift.bin = _decoder(code)
        assert _call(lift, PAIR) is None, code.hex()


def test_generic_static_or_wrong_return_closes_the_address():
    lift = _setup()
    m = lift.meta.methods[0]
    m.generic_container = 0
    assert _call(lift, PAIR) is None
    m.generic_container = -1
    m.flags = 0x10
    assert _call(lift, PAIR) is None
    m.flags = 0
    m.return_type = 0
    assert _call(lift, PAIR) is None
