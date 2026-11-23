"""r23-t1 pins: signed-narrow return from a `mov <AL/AX/EAX>, imm ; ret` leaf.

The product rule (`recover_mov_imm_signed_return` in
`il2cpp/lifter/leafreturns.py`, wired into `analyze.py::_return_literal_text`)
must fire only when the method's OWN metadata return type is a signed narrow
integer (ELEMENT_TYPE_I1/I2/I4), its own decoded extent is exactly
`mov AL/AX/EAX, imm ; ret` byte-for-byte, the printed literal is that raw
unsigned immediate, and its low-width signed value is negative. All same-VA /
same-byte / same-text controls (uint, byte, ushort, positive int) decline, as
do the enum / bool / char / reference / valuetype / 64-bit / byref siblings.

REVERT DETECTOR: the module-level import below names the new product symbol.
On unmodified HEAD 1b26caf (and its scout base 1d66b5e) the import raises
ImportError at collection time, so no test in this file can pass on a revert.

Portable pins use a synthetic 2-instruction MethodDef (real iced decoding,
fake metadata) so each gate can be mutated one at a time. A wiring pin calls
`_AnalyzeMixin._return_literal_text`, the real return-emission choke. The last
test is a real-fixture pin (unitask, SHA-pinned): it re-lifts the four fire
witnesses and the three same-VA/same-byte unsigned controls.
"""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder

from il2cpp.expr import Expr
from il2cpp.lifter.leafreturns import recover_mov_imm_signed_return  # revert detector
from il2cpp.dec.analyze import _AnalyzeMixin  # return-emission wiring

VA = 0x180DDCFA0
# native encodings (mov + ret)
MOV_EAX_FFFFFFFF = bytes.fromhex('b8ffffffffc3')   # mi 7793/7795 fire, 7794 control
MOV_AL_FF = bytes.fromhex('b0ffc3')                # mi 7791 fire, 7790 control
MOV_EAX_80000000 = bytes.fromhex('b800000080c3')   # mi 28523 fire
MOV_EAX_FFFF = bytes.fromhex('b8ffff0000c3')       # mi 7792 ushort control
MOV_AX_FFFF = bytes.fromhex('66b8ffffc3')          # 16-bit mov encoding
MOV_AL_7F = bytes.fromhex('b07fc3')                # G4: sign bit clear
MOV_EAX_1 = bytes.fromhex('b801000000c3')          # G4: positive immediate
MOV_ECX_FFFFFFFF = bytes.fromhex('b9ffffffffc3')   # G2: wrong destination register
MOV_EAX_EAX = bytes.fromhex('89c0c3')              # G2: register, not immediate
MOV_EAX_MEM = bytes.fromhex('8b00c3')              # G2: memory operand
MOV_PREFIX = bytes.fromhex('f3b8ffffffffc3')       # G2: rep prefix
MOV_EXTRA = bytes.fromhex('b8ffffffff90c3')        # G2: extra instruction (3 insns)
CALL_RET = bytes.fromhex('e800000000c3')           # G2: call in the extent
RET_IMM = bytes.fromhex('b8ffffffffc20400')        # G2: ret imm16 / second exit

# metadata tuple indices used by the synthetic fixture
T_SBYTE, T_BYTE, T_SHORT, T_USHORT = range(4)
T_INT, T_UINT, T_LONG, T_ULONG = range(4, 8)
T_BOOL, T_CHAR, T_STRUCT, T_CLASS, T_STRING, T_ENUM = range(8, 14)
T_BYREF_SBYTE, T_VAR, T_GINST, T_PTR, T_VOID, T_TYPEDBYREF = range(14, 20)
T_N_TYPES = 20


def _ty(data, te, byref=0):
    return (data, (te << 16) | (int(byref) << 29))


def _td(index, name, val=False, enum=False, gc=-1, declaring=-1):
    return NS(index=index, name=name, is_valuetype=val, is_enum=enum,
              generic_container=gc, declaring=declaring)


def _case(*, ret=T_INT, code=MOV_EAX_FFFFFFFF, raw=None, text='4294967295',
          blocks=1, preds=(), eh=None, rv_same=True, return_reg='RAX',
          unk=False, no_bind=False, kind='int', ret_override=None):
    """Build one synthetic method + tracked state, returning (lift, rv, rty)."""
    types = [None] * T_N_TYPES
    types[T_SBYTE] = _ty(0, 0x04)                 # I1 -- fire at width 8
    types[T_BYTE] = _ty(1, 0x05)                  # U1 -- control
    types[T_SHORT] = _ty(2, 0x06)                 # I2 -- fire at width 16
    types[T_USHORT] = _ty(3, 0x07)                # U2 -- control
    types[T_INT] = _ty(4, 0x08)                   # I4 -- fire at width 32
    types[T_UINT] = _ty(5, 0x09)                  # U4 -- control
    types[T_LONG] = _ty(6, 0x0a)                  # I8 -- deliberately excluded
    types[T_ULONG] = _ty(7, 0x0b)
    types[T_BOOL] = _ty(0, 0x02)
    types[T_CHAR] = _ty(0, 0x03)
    types[T_STRUCT] = _ty(8, 0x11)                # valuetype (r19/r20) control
    types[T_CLASS] = _ty(0, 0x12)                 # reference (r21) control
    types[T_STRING] = _ty(1, 0x0e)
    types[T_ENUM] = _ty(9, 0x11)                  # enum TypeDef row control
    types[T_BYREF_SBYTE] = _ty(0, 0x04, byref=1)
    types[T_VAR] = _ty(0, 0x13)
    types[T_GINST] = _ty(0x70000011, 0x15)
    types[T_PTR] = _ty(0, 0x0f)
    types[T_VOID] = _ty(0, 0x01)
    types[T_TYPEDBYREF] = _ty(0, 0x16)

    typedefs = [_td(i, 'T%d' % i) for i in range(T_N_TYPES)]
    typedefs[T_STRUCT] = _td(T_STRUCT, 'Struct', val=True)
    typedefs[T_ENUM] = _td(T_ENUM, 'Role', val=True, enum=True)

    method = NS(name='GetAllBitsSet', return_type=ret, is_static=True,
                generic_container=-1, param_count=0, parameter_start=0,
                declaring=0, addr=VA, index=0)
    raw_code = raw if raw is not None else code
    data = bytearray(96)
    data[0:len(raw_code)] = raw_code
    va_map = {VA: 0}

    il = NS(types=types)
    il.meta = NS(typedefs=typedefs, fields=[], methods=[method], params=[],
                 generic_parameters=[],
                 type_fields=lambda td: [], type_methods=lambda td: [],
                 method_params=lambda m: [])
    il._type_enum = lambda t: (t[1] >> 16) & 0xFF if t else 0

    def closed_key(t):
        if not isinstance(t, tuple) or len(t) != 2:
            return None
        te = (t[1] >> 16) & 0xFF
        if te in (0x13, 0x1e) or (t[1] >> 29) & 1:
            return None
        return (t[0], t[1])

    il._closed_type_key = closed_key
    il.type_name = lambda t: 'int'
    il.returns_sret = lambda t: False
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


def _lit(kwargs):
    return kwargs.get('text', '4294967295')


@pytest.mark.parametrize('kwargs,expect', [
    (dict(ret=T_SHORT, code=MOV_EAX_FFFFFFFF), '-1'),     # mi 7793, EAX carries AX
    (dict(ret=T_INT, code=MOV_EAX_FFFFFFFF), '-1'),       # mi 7795
    (dict(ret=T_SBYTE, code=MOV_AL_FF, text='255'), '-1'),  # mi 7791, AL carries I1
    (dict(ret=T_INT, code=MOV_EAX_80000000, text='2147483648'), '-2147483648'),  # mi 28523
    (dict(ret=T_SHORT, code=MOV_AX_FFFF, text='65535'), '-1'),  # native AX width
])
def test_fire_portable(kwargs, expect):
    lift, rv, rty = _case(**kwargs)
    assert recover_mov_imm_signed_return(lift, _lit(kwargs), rty, rv) == expect


@pytest.mark.parametrize('kwargs', [
    dict(ret=T_UINT),                              # same bytes + same text, U4
    dict(ret=T_BYTE, code=MOV_AL_FF, text='255'),   # same bytes + same text, U1
    dict(ret=T_USHORT, code=MOV_EAX_FFFF, text='65535'),  # native shape, U2
    dict(ret=T_ULONG),                             # unsigned 64-bit
    dict(ret=T_LONG),                              # I8: mov eax zero-extends
    dict(ret=T_BOOL),                              # bool sugar family
    dict(ret=T_CHAR),                              # r22 char family
    dict(ret=T_STRUCT),                            # r19/r20 valuetype family
    dict(ret=T_CLASS),                             # r21 reference family
    dict(ret=T_STRING),
    dict(ret=T_ENUM),                              # enum spelling family
    dict(ret=T_BYREF_SBYTE),                       # G1 byref
    dict(ret=T_VAR),                               # G1 open generic
    dict(ret=T_GINST),                             # G1 generic instantiation
    dict(ret=T_PTR),                               # G1 pointer
    dict(ret=T_VOID),                              # G1 void
    dict(ret=T_TYPEDBYREF),                        # G1 typed-byref
    dict(code=MOV_AL_FF, text='255', ret=T_INT),    # G2: AL cannot carry I4
    dict(code=MOV_AX_FFFF, text='65535', ret=T_SBYTE),  # G2: AX cannot carry I1
    dict(code=MOV_EAX_FFFF, text='65535', ret=T_UINT),  # G2 + G1 control
    dict(code=MOV_EAX_1, text='1'),                 # G4: low sign bit clear
    dict(code=MOV_AL_7F, text='127', ret=T_SBYTE),  # G4: low sign bit clear
    dict(code=MOV_ECX_FFFFFFFF),                   # G2: wrong register
    dict(code=MOV_EAX_EAX),                        # G2: register operand
    dict(code=MOV_EAX_MEM),                        # G2: memory operand
    dict(code=MOV_PREFIX),                         # G2: rep prefix
    dict(code=MOV_EXTRA),                          # G2: extra instruction
    dict(code=CALL_RET),                           # G2: call in extent
    dict(code=RET_IMM),                            # G2: ret imm16 / second exit
    dict(code=MOV_AL_FF, raw=MOV_EAX_FFFFFFFF, text='255'),  # G2: bytes disagree
    dict(blocks=2),                                # G2/G3: second exit
    dict(preds=(0,)),                              # G2: not the entry leaf block
    dict(eh=(0, 1)),                               # G2: EH boundary
    dict(rv_same=False),                           # G3: same text, different Expr
    dict(unk=True),                                # G3: unknown tracked value
    dict(no_bind=True),                            # G3: not the mov's value
    dict(kind='obj'),                              # G3: not a tracked integer
    dict(return_reg='XMM0'),                       # G3: value is not in RAX
    dict(text='1'),                                # G3: printed literal != imm
    dict(ret_override=_ty(4, 0x09)),               # G1: tuple != method signature
])
def test_decline_by_default(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_mov_imm_signed_return(lift, _lit(kwargs), rty, rv) is None


def test_same_va_same_bytes_same_text_unsigned_controls_decline():
    """All native/printed discriminators are identical; only each method's
    own return type may decide. No VA/byte/text/constant shortcut."""
    fire, frv, frty = _case(ret=T_INT, code=MOV_EAX_FFFFFFFF)
    cu, cuv, curt = _case(ret=T_UINT, code=MOV_EAX_FFFFFFFF)
    cb, cbv, cbrt = _case(ret=T_BYTE, code=MOV_AL_FF, text='255')
    assert fire._current_method.addr == cu._current_method.addr
    assert bytes(fire.il.bin.d[:6]) == bytes(cu.il.bin.d[:6])
    assert recover_mov_imm_signed_return(fire, '4294967295', frty, frv) == '-1'
    assert recover_mov_imm_signed_return(cu, '4294967295', curt, cuv) is None
    assert recover_mov_imm_signed_return(cb, '255', cbrt, cbv) is None


def test_wiring_at_return_emission():
    """The rule must be reached from `_return_literal_text`, not merely exist."""
    lift, rv, rty = _case(ret=T_SHORT, code=MOV_EAX_FFFFFFFF)
    assert _AnalyzeMixin._return_literal_text(None, lift, '4294967295', rty, rv) == '-1'
    # earlier sibling families and same-byte unsigned controls keep their text
    for ret, code, text, expected in (
            (T_INT, MOV_EAX_FFFFFFFF, '4294967295', '-1'),  # same fire type
            (T_UINT, MOV_EAX_FFFFFFFF, '4294967295', '4294967295'),
            (T_BYTE, MOV_AL_FF, '255', '255'),
            (T_USHORT, MOV_EAX_FFFF, '65535', '65535'),
            (T_BOOL, MOV_EAX_1, '1', 'true'),
            (T_INT, MOV_EAX_1, '1', '1')):
        lift, rv, rty = _case(ret=ret, code=code, text=text)
        assert _AnalyzeMixin._return_literal_text(None, lift, text, rty, rv) == expected


EXPECT_META = '447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de'
EXPECT_BIN = 'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836'
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.game
def test_fixture_witnesses_and_same_native_controls():
    """Real MI rows: 7793/7795/7791/28523 fire; 7794/7790/7792 controls."""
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

    # exact full-statement equality: catches a doubled `return return -1;;`
    assert body(7793) == 'return -1;'        # GetInt16WithAllBitsSet (short)
    assert body(7795) == 'return -1;'        # GetInt32WithAllBitsSet (int)
    assert body(7791) == 'return -1;'        # GetSByteWithAllBitsSet (sbyte)
    assert body(28523) == 'return -2147483648;'  # BaseRaycaster.get_sortOrderPriority
    # same VA / same bytes / same printed text unsigned controls unchanged
    assert body(7794) == 'return 4294967295;'  # GetUInt32WithAllBitsSet (uint)
    assert body(7790) == 'return 255;'          # GetByteWithAllBitsSet (byte)
    assert body(7792) == 'return 65535;'        # GetUInt16WithAllBitsSet (ushort)
