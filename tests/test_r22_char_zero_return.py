"""r22-t1 pins: char-typed return from a zero-register stub is `'\\0'`.

The product rule (`recover_char_zero_return` in
`il2cpp/lifter/leafreturns.py`) must fire only when the method's own metadata
return type is ELEMENT_TYPE_CHAR (0x03) primitive, its own decoded extent is
exactly `xor al,al` / `xor ax,ax` / `xor eax,eax` then `ret`, and the returned
value is the tracked literal zero from that instruction. All same-native
controls -- notably the int returns at the witnesses' exact VA and bytes that
emit the SAME text `return 0;` -- decline, as do the enum and reference (r21)
sibling families.

REVERT DETECTOR: the module-level import below names the new product symbol.
On unmodified HEAD 71da8c0 (and its scout base 93561e0) the import raises
ImportError at collection time, so no test in this file can pass on a revert.

Portable pins use a synthetic 2-instruction MethodDef (real iced decoding,
fake metadata) so each gate can be mutated one at a time. A wiring pin calls
`_AnalyzeMixin._return_literal_text`, the real return-emission choke. The last
test is a real-fixture pin (unitask, SHA-pinned): it re-lifts the two fire
witnesses and the three same-VA/same-byte controls.
"""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder

from il2cpp.expr import Expr
from il2cpp.lifter.leafreturns import recover_char_zero_return  # revert detector
from il2cpp.dec.analyze import _AnalyzeMixin  # return-emission wiring

VA = 0x18043ACD0
XOR_AL = bytes.fromhex('32c0c3')
XOR_AX = bytes.fromhex('6631c0c3')
XOR_EAX = bytes.fromhex('31c0c3')
MOV_ZERO = bytes.fromhex('b800000000c3')
XOR_MEM = bytes.fromhex('3200c3')
XOR_PREFIX = bytes.fromhex('f331c0c3')
XOR_EXTRA = bytes.fromhex('31c090c3')
XOR_RCX = bytes.fromhex('31c9c3')
CALL_RET = bytes.fromhex('e800000000c3')
RET_IMM = bytes.fromhex('31c0c20400')

# metadata tuples used by the synthetic fixture
T_CHAR, T_INT, T_BOOL, T_LONG, T_CLASS, T_STRING = range(6)
T_SZARRAY, T_STRUCT, T_ENUM, T_BYREF_CHAR, T_PTR = range(6, 11)
T_VAR, T_VOID, T_TYPEDBYREF, T_GINST = range(11, 15)
T_N_TYPES = 15

PTR_STR = 0x70000001


def _ty(data, te, byref=0):
    return (data, (te << 16) | (int(byref) << 29))


def _td(index, name, val=False, enum=False, gc=-1, declaring=-1):
    return NS(index=index, name=name, is_valuetype=val, is_enum=enum,
              generic_container=gc, declaring=declaring)


def _case(*, ret=T_CHAR, code=XOR_EAX, raw=None, blocks=1, preds=(), eh=None,
          text='0', rv_same=True, return_reg='RAX', unk=False, no_bind=False,
          kind='int', sret=False, ret_override=None):
    """Build one synthetic method + tracked state, returning (lift, rv, rty)."""
    types = [None] * T_N_TYPES
    types[T_CHAR] = _ty(0, 0x03)                  # ELEMENT_TYPE_CHAR -- fire
    types[T_INT] = _ty(0, 0x08)                   # SAME-VA / SAME-TEXT control
    types[T_BOOL] = _ty(0, 0x02)
    types[T_LONG] = _ty(0, 0x0a)
    types[T_CLASS] = _ty(0, 0x12)                 # reference (r21) control
    types[T_STRING] = _ty(1, 0x0e)
    types[T_SZARRAY] = _ty(PTR_STR, 0x1d)
    types[T_STRUCT] = _ty(8, 0x11)                # valuetype (r19/r20) control
    types[T_ENUM] = _ty(9, 0x11)                  # enum TypeDef row control
    types[T_BYREF_CHAR] = _ty(0, 0x03, byref=1)
    types[T_PTR] = _ty(0, 0x0f)
    types[T_VAR] = _ty(0, 0x13)
    types[T_VOID] = _ty(0, 0x01)
    types[T_TYPEDBYREF] = _ty(0, 0x16)
    types[T_GINST] = _ty(0x70000011, 0x15)

    typedefs = [_td(i, 'T%d' % i) for i in range(T_N_TYPES)]
    typedefs[T_STRUCT] = _td(T_STRUCT, 'Struct', val=True)
    typedefs[T_ENUM] = _td(T_ENUM, 'Role', val=True, enum=True)

    ptr_map = {PTR_STR: types[T_STRING]}

    method = NS(name='GetNextChar', return_type=ret, is_static=True,
                generic_container=-1, param_count=0, parameter_start=0,
                declaring=0, addr=VA, index=0)
    raw_code = raw if raw is not None else code
    data = bytearray(96)
    data[0:len(raw_code)] = raw_code
    data[32:40] = PTR_STR.to_bytes(8, 'little')
    va_map = {VA: 0}

    il = NS(types=types)
    il.meta = NS(typedefs=typedefs, fields=[], methods=[method], params=[],
                 generic_parameters=[],
                 type_fields=lambda td: [], type_methods=lambda td: [],
                 method_params=lambda m: [])
    il._type_enum = lambda t: (t[1] >> 16) & 0xFF if t else 0

    def closed_key(t):
        if t is None:
            return None
        te = (t[1] >> 16) & 0xFF
        if te in (0x13, 0x1e):
            return None
        return (t[0], t[1])

    il._closed_type_key = closed_key
    il.type_from_ptr = lambda p: ptr_map.get(p)
    il.type_name = lambda t: 'char'
    il.returns_sret = lambda t: sret
    il.eh_regions = lambda va: eh
    il.bin = NS(d=data, va2off=lambda va: va_map.get(va))

    insns = list(Decoder(64, bytes(code), ip=VA))
    block = NS(insns=insns, bid=0, preds=list(preds))
    value = Expr(text, None, kind)
    value._unk = unk
    value._no_bind = no_bind
    rv = value if rv_same else Expr(text, None, kind)
    lift = NS(il=il, _current_method=method, out=NS(block=block),
              _blocks=[block] * blocks, _cur_ip=insns[-1].ip,
              regs={'RAX': value}, _return_reg=return_reg,
              _td_of=lambda t: None, meta=il.meta)
    rty = ret_override if ret_override is not None else il.types[ret]
    return lift, rv, rty


@pytest.mark.parametrize('kwargs', [
    dict(),                              # CHAR return, xor eax,eax; ret
    dict(code=XOR_AL),                   # narrow xor encoding
    dict(code=XOR_AX),                   # 16-bit xor encoding
])
def test_fire_portable(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_char_zero_return(lift, '0', rty, rv) == "'\\0'"


@pytest.mark.parametrize('kwargs', [
    dict(ret=T_INT),                     # SAME-TEXT int control: must not move
    dict(ret=T_BOOL),                    # bool sugar family
    dict(ret=T_LONG),                    # other primitive
    dict(ret=T_CLASS),                   # reference (r21) control
    dict(ret=T_STRING),
    dict(ret=T_SZARRAY),
    dict(ret=T_STRUCT),                  # r19/r20 valuetype family
    dict(ret=T_ENUM),                    # enum control
    dict(ret=T_BYREF_CHAR),              # G1/G4 byref
    dict(ret=T_PTR),                     # G1/G4 pointer
    dict(ret=T_VAR),                     # G1/G4 open generic
    dict(ret=T_GINST),                   # G1 generic instantiation
    dict(ret=T_VOID),
    dict(ret=T_TYPEDBYREF),
    dict(code=MOV_ZERO),                 # G2: not an xor
    dict(code=XOR_MEM),                  # G2: memory operand
    dict(code=XOR_PREFIX),               # G2: rep prefix
    dict(code=XOR_EXTRA),                # G2: extra instruction
    dict(code=XOR_RCX),                  # G2: wrong zero register
    dict(code=CALL_RET),                 # G2: call in the extent
    dict(code=RET_IMM),                  # G2: ret imm16
    dict(code=XOR_AL, raw=XOR_EAX),      # G2: block decode disagrees with bytes
    dict(blocks=2),                      # G2/G3: second exit
    dict(preds=(0,)),                    # G2: not the entry leaf block
    dict(eh=(0, 1)),                     # G2: EH boundary
    dict(rv_same=False),                 # G3: same text, different Expr
    dict(unk=True),                      # G3: unknown tracked value
    dict(no_bind=True),                  # G3: not the xor's value
    dict(kind='obj'),                    # G3: not a tracked integer zero
    dict(return_reg='XMM0'),             # G3: zero is not in RAX
    dict(text='1'),                      # G3: not a zero literal
    dict(sret=True),                     # G4: hidden sret buffer
    dict(ret_override=_ty(0, 0x08)),     # G4: return tuple != method signature
])
def test_decline_by_default(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_char_zero_return(lift, '0', rty, rv) is None


def test_same_va_same_bytes_same_text_int_control_declines():
    """All three native/printed discriminators are identical; only each
    method's own return type may decide. No VA/byte/text/constant shortcut."""
    fire, frv, frty = _case(ret=T_CHAR)
    control, crv, crty = _case(ret=T_INT)
    assert fire._current_method.addr == control._current_method.addr
    assert bytes(fire.il.bin.d[:3]) == bytes(control.il.bin.d[:3])
    assert frty == fire.il.types[T_CHAR] and crty == control.il.types[T_INT]
    assert recover_char_zero_return(fire, '0', frty, frv) == "'\\0'"
    assert recover_char_zero_return(control, '0', crty, crv) is None


def test_wiring_at_return_emission():
    """The rule must be reached from `_return_literal_text`, not merely exist."""
    lift, rv, rty = _case(ret=T_CHAR)
    assert _AnalyzeMixin._return_literal_text(None, lift, '0', rty, rv) == "'\\0'"
    # earlier sibling families must keep their own spelling byte-identically
    for ctl, expected in ((T_INT, '0'), (T_ENUM, '0'), (T_CLASS, 'null')):
        lift, rv, rty = _case(ret=ctl)
        assert _AnalyzeMixin._return_literal_text(None, lift, '0', rty, rv) == expected


EXPECT_META = '447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de'
EXPECT_BIN = 'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836'
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.game
def test_fixture_witnesses_and_same_native_controls():
    """Real MI rows: 4522/4598 fire; 2320/7452/25294 same-stub controls."""
    meta, binary = os.environ.get('IL2CSHARP_METADATA'), os.environ.get('IL2CSHARP_BINARY')
    if not (meta and binary and Path(meta).is_file() and Path(binary).is_file()):
        meta = str(ROOT / 'fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat')
        binary = str(ROOT / 'fixtures/unitask/build/GameAssembly.dll')
    if not (Path(meta).is_file() and Path(binary).is_file()):
        pytest.skip('unitask fixture is local-only and absent')
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    if sha(meta) != EXPECT_META or sha(binary) != EXPECT_BIN:
        pytest.skip('unitask fixture drift: MI rows are binary-local')

    import sys
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load
    from il2cpp import Lifter, Decompiler

    il = load(str(ROOT), meta, binary)
    dec = Decompiler(Lifter(il))

    def body(mi):
        m = il.meta.methods[mi]
        return '\n'.join(dec.lift_method(m, il.meta.typedefs[m.declaring])).strip()

    # All five MethodDefs share VA 0x18043acd0 and `xor eax,eax; ret`.
    assert body(4522) == "return '\\0';"   # DecoderExceptionFallbackBuffer.GetNextChar
    assert body(4598) == "return '\\0';"   # EncoderExceptionFallbackBuffer.GetNextChar
    assert body(2320) == 'return 0;'                         # int control, same text
    assert body(7452) == 'return BindingFlags.Default;'      # enum control
    assert body(25294) == 'return null;'                     # reference/r21 control
