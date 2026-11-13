"""fix 198: narrow-width / packed-aggregate extraction (A-1 bool spill,
A-2 packed value-type member, A-3 0x7FFFFFFF abs mask).

The lifter must turn three native shapes into their C# source shape and,
by default, leave every unproved shape byte-for-byte as today:

  A-1  `movzx eax,word [rsp+40h]; shr ax,8` over a byte-composed stack word
       (constant low byte, real bool high byte)  ->  the high byte's value.
  A-2  `shr rdx,20h` / `cmp edx,[...]` on a by-value `ValueTuple<int,int>`
       in one GPR                                   ->  `.Item2` / `.Item1`.
  A-3  `andps xmm,[0x7FFFFFFF x4]`                 ->  `Mathf.Abs(expr)`.
"""
from types import SimpleNamespace as NS

from il2cpp import Expr
from il2cpp.lifter.insn import _is_abs_mask
from test_recovery_followup import lifter

INT = (0, 0x08 << 16)
BOOL = (0, 0x02 << 16)
TUPLE = (0x2000, 0x15 << 16)       # System.ValueTuple<int,int> (closed generic)


def _il(*, closed=True, is_value=True, paths=None, sizes=None):
    paths = paths if paths is not None else {
        (0x10): ('Item1', INT), (0x14): ('Item2', INT)}
    sizes = sizes if sizes is not None else {TUPLE: 8, INT: 4, BOOL: 1}

    def path(ty, key, depth, seen):
        if ty == TUPLE:
            return paths.get(key)
        return None

    return NS(
        types=[],
        _type_enum=lambda t: (t[1] >> 16) & 0xFF if t else 0,
        _sf_field_size=lambda t, depth: sizes.get(t),
        _sf_field_path=path,
        _closed_type_key=lambda t: t if (closed or t != TUPLE) else None,
        instance_field_chain=lambda td: {})


def _lift(*, closed=True, is_value=True, paths=None, sizes=None):
    il = _il(closed=closed, paths=paths, sizes=sizes)
    lift = lifter(il=il)
    lift.meta.typedefs = [NS(is_valuetype=is_value, flags=0, bitfield=0xc01,
                             field_start=0, field_count=0)]
    lift._td_of = lambda ty: 0 if ty == TUPLE else None
    # every real scalar member layout is default-packed / closed
    lift._piece_layout_proven = lambda ty, seen=frozenset(): True
    return lift


# --- A-2: second field of a packed 8-byte value type ----------------------

def test_shr_of_packed_value_type_names_second_field():
    lift = _lift()
    got = lift._packed_subfield(Expr('x', TUPLE, 'obj'), 4, 4)
    assert got.text == 'x.Item2'
    assert got.ty == INT and got.kind == 'int'


def test_low_cmp_of_packed_value_type_names_first_field():
    lift = _lift()
    got = lift._packed_subfield(Expr('x', TUPLE, 'obj'), 0, 4)
    assert got.text == 'x.Item1'


# --- A-1: 16-bit bool spill composed into a stack word --------------------

def _word_composite():
    # low byte = constant 1, high byte = the captured 1-byte bool call
    # (the movzx word load proves the composite width; the bool's own
    # metadata size is one byte, so the strict sub-width rule admits it)
    low = Expr('1', None, 'int')
    flag = Expr('list.IsCompanionPersonality(id)', BOOL, 'int')
    parts = [(0, low, 0, 1), (1, flag, 0, 1)]
    word = Expr('s_40', None, 'bits')
    word._parts = parts
    return word, flag


def test_bool_spill_shift_selects_the_high_byte_value():
    lift = _lift()
    word, _flag = _word_composite()
    got = lift._packed_subfield(word, 1, 1)     # `shr ax,8` -> byte 1
    assert got.text == 'list.IsCompanionPersonality(id)'


# --- A-3: the 0x7FFFFFFF sign-clear mask is Mathf.Abs ----------------------

def test_abs_mask_is_recognised():
    assert _is_abs_mask(b'\xff\xff\xff\x7f' * 4)


# --- negatives: decline to today's spelling --------------------------------

def test_unclosed_generic_value_type_is_kept():
    lift = _lift(closed=False)
    origin = Expr('x', TUPLE, 'obj')
    assert lift._packed_subfield(origin, 4, 4) is origin


def test_nested_or_wrong_width_field_is_kept():
    # a nested descent ('.' in the path) is not one member
    nested = _lift(paths={0x14: ('inner.Item2', INT)})
    origin = Expr('x', TUPLE, 'obj')
    assert nested._packed_subfield(origin, 4, 4) is origin
    # a member whose declared width disagrees with the read is not it either
    wide = _lift(sizes={TUPLE: 8, INT: 8})
    origin2 = Expr('x', TUPLE, 'obj')
    assert wide._packed_subfield(origin2, 4, 4) is origin2


def test_byref_and_real_nan_mask_are_kept():
    lift = _lift()
    byref = Expr('x', (TUPLE[0], (0x15 << 16) | (1 << 29)), 'ptr')
    assert lift._packed_subfield(byref, 4, 4) is byref
    # a genuine quiet-NaN constant (0x7FC00000) is not the abs mask
    assert not _is_abs_mask(b'\x00\x00\xc0\x7f' * 4)
    assert not _is_abs_mask(b'\xff\xff\xff\x7f' * 2)
    assert not _is_abs_mask(None)
