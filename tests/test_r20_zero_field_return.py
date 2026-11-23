"""r20-t1 pins: zero-field struct return from a zero-register stub.

The product rule (`recover_zero_field_return` in
`il2cpp/lifter/leafreturns.py`) must fire only when all six metadata/native
gates agree, and decline on every same-native-shape control (notably the
bool getters that share the fire witnesses' exact two native bytes and VA).
These portable pins build a synthetic 2-instruction MethodDef (real iced
decoding, fake metadata) so each gate can be mutated one at a time.

REVERT DETECTOR: the module-level import below names the new product symbol.
On unmodified HEAD 89faff8 the import raises ImportError at collection time,
so every test in this file fails; none can pass on a revert.

The last test is a real-fixture pin (unitask, SHA-pinned): it re-lifts the two
witnesses and the two same-body controls. It skips cleanly when the local-only
fixture is absent.
"""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder

from il2cpp.expr import Expr
from il2cpp.lifter.leafreturns import recover_zero_field_return  # revert detector

VA = 0x1804004C0
XOR_AL = bytes.fromhex('32c0c3')       # xor al,al  ; ret
XOR_EAX = bytes.fromhex('31c0c3')      # xor eax,eax ; ret
MOV_ZERO = bytes.fromhex('b800000000c3')  # mov eax,0 ; ret
XOR_EXTRA = bytes.fromhex('31c090c3')  # xor eax,eax ; nop ; ret
XOR_MEM = bytes.fromhex('3200c3')      # xor al,[rax] ; ret
XOR_PREFIX = bytes.fromhex('f331c0c3')  # rep xor eax,eax ; ret


def _ty(data, te, byref=0, attrs=0):
    return (data, (attrs & 0xFFFF) | ((te & 0xFF) << 16) | (int(byref) << 29))


def _case(*, ret=0, fields=(), ctors=(), params=(), code=XOR_AL, raw=None,
          blocks=1, enum=False, sret=False, generic_method=False,
          text='0', rv_same=True, return_reg='RAX', unk=False,
          name='Test.R', eh=None):
    """Build one synthetic method + tracked state, returning (lift, rv, rty)."""
    il = NS()
    il.types = [
        _ty(0, 0x11),       # 0: R  (empty struct)
        _ty(1, 0x11),       # 1: E  (field type)
        _ty(2, 0x02),       # 2: bool      (G1 control)
        _ty(3, 0x08),       # 3: int       (G1 control)
        _ty(4, 0x11),       # 4: enum struct (G1 control)
        _ty(5, 0x0E, attrs=0x10),  # 5: static string field (ignored by G2)
        _ty(6, 0x13),       # 6: open generic VAR (G1 control)
        _ty(0, 0x11, byref=1),  # 7: byref R (G1 control)
        _ty(0, 0x1D),       # 8: R[] (G1 control)
        _ty(0, 0x15),       # 9: generic instantiation (G1 control)
        _ty(0, 0x01),       # 10: void
    ]
    names = {0: name, 1: 'Test.E', 2: 'bool', 3: 'int', 4: 'Test.E',
             5: 'string', 6: 'T', 7: 'R&', 8: 'R[]', 9: 'R<int>', 10: 'void'}

    instance_fields = [NS(name='f%d' % i, type=t) for i, t in enumerate(fields)]
    ctor_rows = []
    for cparams in ctors:
        ctor_rows.append(NS(name='.ctor', is_static=False, declaring=0,
                            param_count=len(cparams)))
    param_rows = [NS(name='p%d' % i, type=t) for i, t in enumerate(params)]
    method = NS(name='Empty', return_type=ret, is_static=True,
                generic_container=(-1 if not generic_method else 7),
                param_count=len(params), parameter_start=0, declaring=0,
                addr=VA, index=99)

    td = NS(index=0, is_valuetype=True, is_enum=enum, generic_container=-1,
            declaring=-1, field_start=0, field_count=len(instance_fields),
            method_start=0, method_count=len(ctor_rows), name='R')
    il.meta = NS(
        typedefs=[td, NS(index=4, is_valuetype=True, is_enum=True,
                         generic_container=-1, declaring=-1, name='ERole')],
        fields=instance_fields,
        methods=ctor_rows,
        params=param_rows,
        type_fields=lambda t: list(range(t.field_start, t.field_start + t.field_count)),
        type_methods=lambda t: list(range(t.method_start, t.method_start + t.method_count)),
        method_params=lambda m: il.meta.params[m.parameter_start:
                                               m.parameter_start + m.param_count],
    )
    il._type_enum = lambda t: (t[1] >> 16) & 0xFF if t else None

    def closed(t):
        if t is None:
            return None
        te, bits = t
        tte = (bits >> 16) & 0xFF
        if tte in (0x13, 0x1E):
            return None
        if 1 <= tte <= 0x0E or tte in (0x16, 0x18, 0x19, 0x1C):
            return (tte, (bits >> 29) & 1)
        return (tte, te, (bits >> 29) & 1)

    il._closed_type_key = closed
    il.type_name = lambda t: names.get(t[0], '?') if t else '?'
    il.returns_sret = lambda t: sret
    il.eh_regions = lambda va: eh
    data = bytearray(raw if raw is not None else code) + bytearray(max(0, 16 - len(raw or code)))
    il.bin = NS(d=data, va2off=lambda va: 0 if va == VA else None)

    insns = list(Decoder(64, bytes(code), ip=VA))
    block = NS(insns=insns, bid=0, preds=[])
    value = Expr(text, None, 'int')
    value._unk = unk
    rv = value if rv_same else Expr(text, None, 'int')
    lift = NS(il=il, _current_method=method, out=NS(block=block),
              _blocks=[block] * blocks, _cur_ip=insns[-1].ip,
              regs={'RAX': value}, _return_reg=return_reg)
    return lift, rv, il.types[ret]


WRAP = 'new Test.R()'


def test_fire_portable_revert_detector():
    lift, rv, rty = _case()
    assert recover_zero_field_return(lift, '0', rty, rv) == WRAP


def test_fire_eax_encoding():
    lift, rv, rty = _case(code=XOR_EAX)
    assert recover_zero_field_return(lift, '0', rty, rv) == WRAP


def test_fire_static_field_is_ignored():
    lift, rv, rty = _case(fields=(5,))  # FA_STATIC field only
    assert recover_zero_field_return(lift, '0', rty, rv) == WRAP


@pytest.mark.parametrize('kwargs', [
    dict(ret=2),                   # G1: bool return (same-VA control shape)
    dict(ret=3),                   # G1: int primitive
    dict(ret=4, enum=True),        # G1: enum, not struct
    dict(ret=6),                   # G1: open generic VAR
    dict(ret=7),                   # G1: byref return
    dict(ret=8),                   # G1: array return
    dict(ret=9),                   # G1: generic instantiation
    dict(generic_method=True),     # G1: open generic method
    dict(fields=(1,)),             # G2: one instance field (r19 family)
    dict(ctors=((),)),             # G2: one instance .ctor
    dict(code=MOV_ZERO),           # G3: not xor (mov eax,0)
    dict(code=XOR_MEM),            # G3: memory operand
    dict(code=XOR_PREFIX),         # G3: rep prefix
    dict(code=XOR_EXTRA),          # G3: three instructions
    dict(raw=XOR_EAX),             # G3: raw bytes disagree with block decode
    dict(blocks=2),                # G3/5: second exit / EH pad
    dict(eh=(0, 1)),               # G3: EH boundary
    dict(params=(3,)),             # G4: declared parameter
    dict(sret=True),               # G4: hidden sret buffer
    dict(rv_same=False),           # G5: same text, different Expr
    dict(return_reg='XMM0'),       # G5: zero is not in RAX
    dict(unk=True),                # G5: unknown tracked value
    dict(name='Test.<>c__R'),      # G6: unspellable generated name
])
def test_decline_by_default(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_zero_field_return(lift, '0', rty, rv) is None


def test_nonzero_text_declines():
    lift, rv, rty = _case()
    assert recover_zero_field_return(lift, '1', rty, rv) is None


EXPECT_META = '447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de'
EXPECT_BIN = 'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836'
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.game
def test_fixture_fire_and_same_body_controls():
    """Real MI rows: the two witnesses wrap; the two same-body controls do not.

    The unitask build is local-only; point IL2CSHARP_METADATA/IL2CSHARP_BINARY
    at it. The SHA pair pins the exact binary-local MI rows used here.
    """
    meta, binary = os.environ.get('IL2CSHARP_METADATA'), os.environ.get('IL2CSHARP_BINARY')
    if not (meta and binary and Path(meta).is_file() and Path(binary).is_file()):
        pytest.skip('set IL2CSHARP_METADATA/IL2CSHARP_BINARY for the unitask fixture')
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    if sha(meta) != EXPECT_META or sha(binary) != EXPECT_BIN:
        pytest.skip('unitask fixture drift: MI rows are binary-local')

    import sys
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load
    from il2cpp import Lifter, Decompiler

    il = load(str(ROOT), meta, binary)
    dec = Decompiler(Lifter(il))

    def body(mi):
        m = il.meta.methods[mi]
        return '\n'.join(dec.lift_method(m, il.meta.typedefs[m.declaring]))

    assert body(20213).strip() == (
        'return new Cysharp.Threading.Tasks.SwitchToThreadPoolAwaitable();')
    assert body(20214).strip() == (
        'return new Cysharp.Threading.Tasks.SwitchToTaskPoolAwaitable();')
    # SAME VA, SAME NATIVE BYTES -- only the method's own return type differs.
    assert body(2102).strip() == 'return false;'
    assert body(2104).strip() == 'return false;'
