"""r19-t1 pins: single-field struct forwarding-return wrap.

The product rule (`recover_forwarding_struct_return` in
`il2cpp/lifter/leafreturns.py`) must fire only when all six metadata/native
gates agree, and decline on every same-native-shape control. These portable
pins build a synthetic 2-instruction MethodDef (real iced decoding, fake
metadata) so the six gates can be mutated one at a time without a fixture.

REVERT DETECTOR: the module-level import below names the new product symbol.
On the unmodified HEAD 6dad830 source the import raises ImportError at
collection time, so every test in this file fails; none can pass on a revert.

The last test is a real-fixture pin (unitask): it re-lifts the two witnesses
and the two same-body controls. It skips cleanly when the fixture is absent.
"""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder

from il2cpp.expr import Expr
from il2cpp.lifter.leafreturns import recover_forwarding_struct_return  # revert detector

VA = 0x1802EACB0
MOV64 = bytes.fromhex('4889c8c3')      # mov rax,rcx ; ret
MOV32 = bytes.fromhex('89c8c3')        # mov eax,ecx ; ret
MOV_MEM = bytes.fromhex('488b01c3')    # mov rax,[rcx] ; ret (memory operand)
MOV_EXTRA = bytes.fromhex('904889c8c3')  # nop ; mov rax,rcx ; ret (3 insns)


def _ty(data, te, byref=0, attrs=0):
    return (data, (attrs & 0xFFFF) | ((te & 0xFF) << 16) | (int(byref) << 29))


def _case(*, ret=0, fields=(1,), ctors=((1,),), params=(1,), code=MOV64,
          blocks=1, shared_provenance=True, is_static=True, enum=False,
          ctor_flags=0x1806, text='p'):
    """Build one synthetic method + tracked state, returning (lift, text, rty)."""
    il = NS()
    il.types = [
        _ty(0, 0x11),       # 0: R  (single-field struct)
        _ty(1, 0x11),       # 1: E  (value type field/param)
        _ty(2, 0x0E),       # 2: string   (control return)
        _ty(3, 0x03),       # 3: long     (control return)
        _ty(4, 0x0E, attrs=0x10),  # 4: static string field
        _ty(5, 0x11),       # 5: E2 (wrong-type value type)
        _ty(0, 0x01),       # 6: void (ctor return)
    ]
    names = {0: 'Test.R', 1: 'Test.E', 2: 'string', 3: 'long',
             4: 'string', 5: 'Test.E2', 6: 'void'}

    instance_fields = [NS(name='f%d' % i, type=t) for i, t in enumerate(fields)]
    ctor_rows = []
    param_rows = []
    for cparams in ctors:
        start = len(param_rows)
        param_rows.extend(NS(name='cp%d' % i, type=t)
                          for i, t in enumerate(cparams))
        ctor_rows.append(NS(name='.ctor', is_static=False, generic_container=-1,
                            declaring=0, param_count=len(cparams),
                            parameter_start=start, flags=ctor_flags, iflags=0,
                            return_type=6, addr=0))
    pstart = len(param_rows)
    param_rows.extend(NS(name='p', type=t) for t in params)
    method = NS(name='Forward', return_type=ret, is_static=is_static,
                generic_container=-1, param_count=len(params),
                parameter_start=pstart, declaring=0, addr=VA, index=99)

    td = NS(index=0, is_valuetype=True, is_enum=enum, generic_container=-1,
            declaring=-1, field_start=0, field_count=len(instance_fields),
            method_start=0, method_count=len(ctor_rows), name='R')
    il.meta = NS(
        typedefs=[td, NS(index=1, is_valuetype=True, is_enum=False,
                         generic_container=-1, declaring=-1,
                         field_start=0, field_count=0,
                         method_start=0, method_count=0, name='E')],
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
    il.returns_sret = lambda t: False
    data = bytearray(code) + bytearray(max(0, 16 - len(code)))
    il.bin = NS(d=data, va2off=lambda va: 0 if va == VA else None)

    insns = list(Decoder(64, bytes(code), ip=VA))
    block = NS(insns=insns, bid=0, preds=[])
    ety = il.types[params[0]] if params else il.types[1]
    value = Expr(text, ety, 'int')
    source = value if shared_provenance else Expr(text, ety, 'int')
    lift = NS(il=il, _current_method=method, out=NS(block=block),
              _blocks=[block] * blocks, _cur_ip=insns[-1].ip,
              regs={'RAX': value, 'RCX': source})
    return lift, text, il.types[ret]


WRAP = 'new Test.R(p)'


def test_fire_portable_revert_detector():
    lift, text, rty = _case()
    assert recover_forwarding_struct_return(lift, text, rty) == WRAP


def test_fire_32bit_register_move():
    lift, text, rty = _case(code=MOV32)
    assert recover_forwarding_struct_return(lift, text, rty) == WRAP


@pytest.mark.parametrize('kwargs', [
    dict(ret=2),                          # gate 1: string return (mi 33 control)
    dict(ret=3),                          # gate 1: long return  (mi 1020 control)
    dict(enum=True),                      # gate 1: enum, not struct
    dict(fields=(1, 5)),                  # gate 2: two instance fields
    dict(fields=(4,)),                    # gate 2: only a static field
    dict(ctors=((5,),)),                  # gate 3: ctor takes the wrong type
    dict(ctors=((1,), (1, 5))),           # gate 3: not exactly one ctor
    dict(ctor_flags=0x1802),              # gate 3: private ctor
    dict(params=(5,)),                    # gate 4: parameter type != field type
    dict(params=(1, 1)),                  # gate 4: two declared parameters
    dict(params=()),                      # gate 4: no declared parameter
    dict(is_static=False),                # gate 4/6: arg0 is `this`, not param0
    dict(code=MOV_MEM),                   # gate 5: memory operand
    dict(code=MOV_EXTRA),                 # gate 5: three instructions
    dict(blocks=2),                       # gate 5: second exit / EH pad
    dict(shared_provenance=False),        # gate 6: same text, different value
])
def test_decline_by_default(kwargs):
    lift, text, rty = _case(**kwargs)
    assert recover_forwarding_struct_return(lift, text, rty) is None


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
        return "\n".join(dec.lift_method(m, il.meta.typedefs[m.declaring]))

    assert body(19852).strip() == (
        'return new Cysharp.Threading.Tasks.CancellationTokenAwaitable(cancellationToken);')
    assert body(20138).strip() == (
        'return new Cysharp.Threading.Tasks.YieldAwaitable(timing);')
    assert body(33).strip() == 'return msg;'
    assert body(1020).strip() == 'return value;'
