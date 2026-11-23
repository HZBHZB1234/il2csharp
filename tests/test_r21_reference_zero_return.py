"""r21-t1 pins: reference-typed return from a zero-register stub is `null`.

The product rule (`recover_reference_zero_return` in
`il2cpp/lifter/leafreturns.py`) must fire only when the method's own metadata
return type is a closed reference, its own decoded extent is exactly
`xor al,al` / `xor ax,ax` / `xor eax,eax` then `ret`, and the returned value is
the tracked literal zero from that instruction. All same-native controls --
notably the int returns at the witnesses' exact VA and bytes -- decline.

REVERT DETECTOR: the module-level import below names the new product symbol.
On unmodified HEAD 0b6d685 the import raises ImportError at collection time,
so no test in this file can pass on a revert.

Portable pins use a synthetic 2-instruction MethodDef (real iced decoding,
fake metadata) so each gate can be mutated one at a time. A wiring pin calls
`_AnalyzeMixin._return_literal_text`, the real return-emission choke. The last
test is a real-fixture pin (unitask, SHA-pinned): it re-lifts the two fire
witnesses and the two same-VA/same-byte int controls.
"""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder

from il2cpp.expr import Expr
from il2cpp.lifter.leafreturns import recover_reference_zero_return  # revert detector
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
T_CLASS, T_STRING, T_SZARRAY, T_ARRAY, T_GINST_REF = range(5)
T_OBJECT, T_BOOL, T_INT, T_STRUCT, T_ENUM = range(5, 10)
T_BYREF_STR, T_PTR, T_VAR, T_OPEN_CLASS, T_GINST_VAL = range(10, 15)
T_SZARRAY_PTR, T_GINST_OPEN, T_VOID, T_ARRAY_OPEN = range(15, 19)
T_TYPEDBYREF, T_ARRAY_BAD, T_NESTED_OPEN, T_GINST_NESTED = range(19, 23)

PTR_STR, PTR_PTR, PTR_VAR = 0x70000001, 0x70000002, 0x70000003
INST_REF, INST_VAL, INST_OPEN, INST_NESTED = range(0x70000011, 0x70000015)
ARRAY_STR_VA, ARRAY_PTR_VA, ARRAY_VAR_VA, ARRAY_BAD_VA = range(0x70000021, 0x70000025)


def _ty(data, te, byref=0):
    return (data, (te << 16) | (int(byref) << 29))


def _td(index, name, val=False, enum=False, gc=-1, declaring=-1):
    return NS(index=index, name=name, is_valuetype=val, is_enum=enum,
              generic_container=gc, declaring=declaring)


def _case(*, ret=T_CLASS, code=XOR_EAX, raw=None, blocks=1, preds=(), eh=None,
          text='0', rv_same=True, return_reg='RAX', unk=False, no_bind=False,
          kind='int'):
    """Build one synthetic method + tracked state, returning (lift, rv, rty)."""
    types = [None] * 23
    types[T_CLASS] = _ty(0, 0x12)                 # closed reference TypeDef
    types[T_STRING] = _ty(1, 0x0e)                # STRING
    types[T_SZARRAY] = _ty(PTR_STR, 0x1d)         # string[]
    types[T_ARRAY] = _ty(ARRAY_STR_VA, 0x14)      # string[,]
    types[T_GINST_REF] = _ty(INST_REF, 0x15)      # List<string>
    types[T_OBJECT] = _ty(0, 0x1c)                # OBJECT
    types[T_BOOL] = _ty(0, 0x02)
    types[T_INT] = _ty(0, 0x08)                   # same-VA int control
    types[T_STRUCT] = _ty(8, 0x11)
    types[T_ENUM] = _ty(9, 0x11)                  # enum TypeDef row
    types[T_BYREF_STR] = _ty(1, 0x0e, byref=1)
    types[T_PTR] = _ty(0, 0x0f)
    types[T_VAR] = _ty(0, 0x13)
    types[T_OPEN_CLASS] = _ty(13, 0x12)           # open generic TypeDef
    types[T_GINST_VAL] = _ty(INST_VAL, 0x15)      # closed struct instantiation
    types[T_SZARRAY_PTR] = _ty(PTR_PTR, 0x1d)     # pointer[] -- G4 decline
    types[T_GINST_OPEN] = _ty(INST_OPEN, 0x15)    # List<T> -- G4 decline
    types[T_VOID] = _ty(0, 0x01)
    types[T_ARRAY_OPEN] = _ty(ARRAY_VAR_VA, 0x14)
    types[T_TYPEDBYREF] = _ty(0, 0x16)
    types[T_ARRAY_BAD] = _ty(ARRAY_BAD_VA, 0x14)  # unreadable descriptor
    types[T_NESTED_OPEN] = _ty(21, 0x12)
    types[T_GINST_NESTED] = _ty(INST_NESTED, 0x15)

    typedefs = [_td(i, 'T%d' % i) for i in range(23)]
    typedefs[4] = _td(4, 'List`1', gc=1)          # generic class definition
    typedefs[8] = _td(8, 'Struct', val=True)
    typedefs[9] = _td(9, 'Role', val=True, enum=True)
    typedefs[13] = _td(13, 'Open`1', gc=2)
    typedefs[14] = _td(14, 'Struct`1', val=True, gc=3)
    typedefs[21] = _td(21, 'Nested', declaring=13)

    ptr_map = {PTR_STR: types[T_STRING], PTR_PTR: types[T_PTR],
               PTR_VAR: types[T_VAR]}
    synth = {
        INST_REF: (_ty(4, 0x12), (types[T_STRING],)),
        INST_VAL: (_ty(14, 0x11), (types[T_STRING],)),
        INST_OPEN: (_ty(4, 0x12), (types[T_VAR],)),
        INST_NESTED: (_ty(21, 0x12), (types[T_STRING],)),
    }

    method = NS(name='get_Value', return_type=ret, is_static=True,
                generic_container=-1, param_count=0, parameter_start=0,
                declaring=0, addr=VA, index=0)
    raw_code = raw if raw is not None else code
    data = bytearray(96)
    data[0:len(raw_code)] = raw_code
    for off, ptr in ((32, PTR_STR), (40, PTR_PTR), (48, PTR_VAR)):
        data[off:off + 8] = ptr.to_bytes(8, 'little')
    va_map = {VA: 0, ARRAY_STR_VA: 32, ARRAY_PTR_VA: 40, ARRAY_VAR_VA: 48}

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

    def td_of(t):
        s = synth.get(t[0]) if t else None
        if s is None:
            return None
        base = s[0]
        if base and (base[1] >> 16) & 0xFF in (0x11, 0x12):
            return base[0]
        return None

    il._closed_type_key = closed_key
    il.td_of_ty = td_of
    il.type_from_ptr = lambda p: ptr_map.get(p)
    il._generic_inst_args = lambda t: tuple(synth[t[0]][1]) if t and t[0] in synth else None
    il.type_name = lambda t: 'ref%d' % (t[0] if t else -1)
    il.returns_sret = lambda t: False
    il.eh_regions = lambda va: eh
    il.__dict__['_synthetic_insts'] = synth
    il.bin = NS(d=data, va2off=lambda va: va_map.get(va))

    insns = list(Decoder(64, bytes(code), ip=VA))
    block = NS(insns=insns, bid=0, preds=list(preds))
    value = Expr(text, None, kind)
    value._unk = unk
    value._no_bind = no_bind
    rv = value if rv_same else Expr(text, None, kind)
    lift = NS(il=il, _current_method=method, out=NS(block=block),
              _blocks=[block] * blocks, _cur_ip=insns[-1].ip,
              regs={'RAX': value}, _return_reg=return_reg)
    return lift, rv, il.types[ret]


@pytest.mark.parametrize('kwargs', [
    dict(),                              # CLASS reference return
    dict(code=XOR_AL),                   # narrow xor encoding
    dict(code=XOR_AX),                   # 16-bit xor encoding
    dict(ret=T_STRING),
    dict(ret=T_SZARRAY),
    dict(ret=T_ARRAY),
    dict(ret=T_OBJECT),
    dict(ret=T_GINST_REF),                # closed generic class instantiation
])
def test_fire_portable(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_reference_zero_return(lift, '0', rty, rv) == 'null'


@pytest.mark.parametrize('kwargs', [
    dict(ret=T_BOOL),                    # same stub, wrong C# spelling family
    dict(ret=T_INT),                     # same-VA int control
    dict(ret=T_STRUCT),                  # r19/r20 value-type family
    dict(ret=T_ENUM),
    dict(ret=T_BYREF_STR),               # G1/G4 byref
    dict(ret=T_PTR),                     # G1/G4 pointer
    dict(ret=T_VAR),                     # G1/G4 open generic
    dict(ret=T_OPEN_CLASS),              # G1 open generic definition
    dict(ret=T_GINST_VAL),               # G1 reference-def gate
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
    dict(ret=T_SZARRAY_PTR),             # G4: nested pointer
    dict(ret=T_GINST_OPEN),              # G4: nested open generic
    dict(ret=T_ARRAY_OPEN),              # G4: open generic array element
    dict(ret=T_ARRAY_BAD),               # G4: unreadable array descriptor
    dict(ret=T_GINST_NESTED),            # G4: open generic owner
])
def test_decline_by_default(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_reference_zero_return(lift, '0', rty, rv) is None


def test_return_tuple_must_match_method_signature():
    lift, rv, _ = _case()
    mismatch = lift.il.types[T_INT]
    assert recover_reference_zero_return(lift, '0', mismatch, rv) is None


def test_same_va_same_bytes_int_control_declines():
    """The two native shapes are identical; only each method's own return
    type may decide. No VA/byte/constant/majority shortcut can pass this."""
    fire, frv, frty = _case(ret=T_CLASS)
    control, crv, crty = _case(ret=T_INT)
    assert fire._current_method.addr == control._current_method.addr
    assert bytes(fire.il.bin.d[:3]) == bytes(control.il.bin.d[:3])
    assert recover_reference_zero_return(fire, '0', frty, frv) == 'null'
    assert recover_reference_zero_return(control, '0', crty, crv) is None


def test_wiring_at_return_emission():
    """The rule must be reached from `_return_literal_text`, not merely exist."""
    lift, rv, rty = _case(ret=T_SZARRAY)
    assert _AnalyzeMixin._return_literal_text(None, lift, '0', rty, rv) == 'null'
    control, crv, crty = _case(ret=T_INT)
    assert _AnalyzeMixin._return_literal_text(None, control, '0', crty, crv) == '0'


EXPECT_META = '447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de'
EXPECT_BIN = 'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836'
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.game
def test_fixture_witnesses_and_same_native_controls():
    """Real MI rows: 25294/7209 wrap, 2320/2318 (same VA/bytes) decline."""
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

    # All four MethodDefs share VA 0x18043acd0 and `xor eax,eax; ret`.
    assert body(25294) == 'return null;'   # RenderPipelineAsset.get_renderingLayerMaskNames
    assert body(7209) == 'return null;'    # SignatureType.get_FullName
    assert body(2320) == 'return 0;'       # ValueTuple.GetHashCode (int control)
    assert body(2318) == 'return 0;'       # ValueTuple.CompareTo (int control)
