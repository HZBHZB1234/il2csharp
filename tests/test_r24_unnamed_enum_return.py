"""r24-t1 pins: explicit cast for an unnamed non-zero enum-return literal.

The product rule (`recover_unnamed_enum_return` in
`il2cpp/lifter/leafreturns.py`, wired into `analyze.py::_return_literal_text`)
must fire only when the method's OWN metadata return type is an enum
(ELEMENT_TYPE_VALUETYPE whose TypeDef.is_enum), its own decoded extent is
exactly `mov AL/AX/EAX, imm ; ret` byte-for-byte, the printed literal is that
raw immediate, and N != 0 is NOT one of that enum's own metadata member
values. Every same-VA / same-byte / same-text control (uint, zero, named
member, non-enum struct) declines, as do the byref / open-generic / unspellable
name / second-exit / prefix / EH / provenance siblings.

REVERT DETECTOR: the module-level import below names the new product symbol.
On unmodified HEAD f03d111 (and its scout base 879db53) that import raises
ImportError at collection time, so no test in this file can pass on a revert.
The wiring pin additionally fails if the symbol exists but was never called
from `_return_literal_text`.

Portable pins use a synthetic 2-instruction MethodDef (real iced decoding,
fake metadata) so each gate can be mutated one at a time. The last test is a
real-fixture pin (two hash-verified fixtures): it re-lifts the four fire
witnesses and the four byte-identical controls.
"""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder

from il2cpp.expr import Expr
from il2cpp.lifter.leafreturns import recover_unnamed_enum_return  # revert detector
from il2cpp.dec.analyze import _AnalyzeMixin  # return-emission wiring

VA = 0x1810E7710
# native encodings (mov + ret); raw bytes are what the recovery decodes
MOV_EAX_1F = bytes.fromhex('b81f000000c3')    # W1/W2 fire: 31
MOV_AL_1F = bytes.fromhex('b01fc3')           # AL lane, same immediate
MOV_AX_1F = bytes.fromhex('66b81f00c3')       # AX lane, same immediate
MOV_EAX_3F = bytes.fromhex('b83f000000c3')    # W3 fire: 63
MOV_EAX_FC0 = bytes.fromhex('b8c00f0000c3')   # W4 fire: 4032
XOR_EAX_EAX = bytes.fromhex('31c0c3')         # C1/C2 control: 0
MOV_EAX_FFFFFFFF = bytes.fromhex('b8ffffffffc3')  # C3 uint control (r23 shared bytes)
MOV_EAX_1 = bytes.fromhex('b801000000c3')     # C4 uint control
MOV_ECX_1F = bytes.fromhex('b91f000000c3')    # G2: wrong destination register
MOV_EAX_EBX = bytes.fromhex('89d8c3')         # G2: register, not immediate
MOV_EAX_MEM = bytes.fromhex('8b00c3')         # G2: memory operand
MOV_PREFIX = bytes.fromhex('f3b81f000000c3')  # G2: rep prefix
MOV_EXTRA = bytes.fromhex('b81f00000090c3')   # G2: extra instruction (3 insns)
CALL_RET = bytes.fromhex('e800000000c3')      # G2: call in the extent
RET_IMM = bytes.fromhex('b81f000000c20400')   # G2: ret imm16 / second exit

# metadata tuple indices used by the synthetic fixture
(T_ENUM, T_UINT, T_INT, T_STRUCT, T_CLASS, T_STRING, T_GINST, T_VAR,
 T_BYREF_ENUM, T_PTR, T_VOID, T_TYPEDBYREF, T_SBYTE, T_BOOL, T_CHAR) = range(15)

DEFAULT_MEMBERS = {0: 'None', 1: 'One', 2: 'Two', 4: 'Four'}
ENUM_MEMBERS = {0: 'None', 1: 'One', 2: 'Two', 4: 'Four', 8: 'Eight', 16: 'Sixteen'}


def _ty(data, te, byref=0):
    return (data, (te << 16) | (int(byref) << 29))


def _td(index, name, val=False, enum=False, gc=-1, declaring=-1):
    return NS(index=index, name=name, is_valuetype=val, is_enum=enum,
              generic_container=gc, declaring=declaring)


def _case(*, ret=T_ENUM, code=MOV_EAX_1F, raw=None, text='31',
          members=None, enum_name='Role', enum_flag=True, gc=-1,
          blocks=1, preds=(), eh=None, rv_same=True, return_reg='RAX',
          unk=False, no_bind=False, kind='int', ret_override=None):
    """Build one synthetic method + tracked state, returning (lift, rv, rty)."""
    types = [None] * 15
    types[T_ENUM] = _ty(T_ENUM, 0x11)             # enum TypeDef row
    types[T_UINT] = _ty(5, 0x09)                  # U4 control (C3/C4)
    types[T_INT] = _ty(4, 0x08)                   # I4 (signed-narrow r23 sibling)
    types[T_STRUCT] = _ty(T_STRUCT, 0x11)         # non-enum valuetype control
    types[T_CLASS] = _ty(0, 0x12)                 # reference (r21) control
    types[T_STRING] = _ty(1, 0x0e)
    types[T_GINST] = _ty(0x70000011, 0x15)
    types[T_VAR] = _ty(0, 0x13)
    types[T_BYREF_ENUM] = _ty(T_ENUM, 0x11, byref=1)
    types[T_PTR] = _ty(0, 0x0f)
    types[T_VOID] = _ty(0, 0x01)
    types[T_TYPEDBYREF] = _ty(0, 0x16)
    types[T_SBYTE] = _ty(0, 0x04)
    types[T_BOOL] = _ty(0, 0x02)
    types[T_CHAR] = _ty(0, 0x03)

    typedefs = [_td(i, 'T%d' % i) for i in range(15)]
    typedefs[T_ENUM] = _td(T_ENUM, enum_name, val=True, enum=enum_flag)
    typedefs[T_STRUCT] = _td(T_STRUCT, 'Struct', val=True)

    method = NS(name='get_Flags', return_type=ret, is_static=True,
                generic_container=gc, param_count=0, parameter_start=0,
                declaring=0, addr=VA, index=0)
    raw_code = raw if raw is not None else code
    data = bytearray(96)
    data[0:len(raw_code)] = raw_code
    va_map = {VA: 0}
    mem = DEFAULT_MEMBERS if members is None else members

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
    il.type_name = lambda t: 'Role'
    il.returns_sret = lambda t: False
    il.eh_regions = lambda va: eh
    il.enum_members = lambda td: dict(mem) if td == T_ENUM else None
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
              _td_of=lambda t: t[0] if il._type_enum(t) == 0x11 else None,
              meta=il.meta)
    rty = ret_override if ret_override is not None else il.types[ret]
    return lift, rv, rty


def _lit(kwargs):
    return kwargs.get('text', '31')


@pytest.mark.parametrize('kwargs,expect', [
    (dict(), '(Role)31'),                                        # W1/W2 shape
    (dict(code=MOV_AL_1F), '(Role)31'),                          # AL lane allowed
    (dict(code=MOV_AX_1F), '(Role)31'),                          # AX lane allowed
    (dict(code=MOV_EAX_3F, text='63'), '(Role)63'),              # W3 shape
    (dict(code=MOV_EAX_FC0, text='4032'), '(Role)4032'),         # W4 shape
    (dict(members=DEFAULT_MEMBERS), '(Role)31'),                 # unnamed in table
])
def test_fire_portable(kwargs, expect):
    lift, rv, rty = _case(**kwargs)
    assert recover_unnamed_enum_return(lift, _lit(kwargs), rty, rv) == expect


@pytest.mark.parametrize('kwargs', [
    # G1 -- own metadata return is not this enum valuetype TD
    dict(ret=T_UINT),                                 # C3/C4 non-enum, same shape
    dict(ret=T_INT),                                  # signed-narrow r23 sibling
    dict(ret=T_STRUCT),                               # valuetype but not an enum
    dict(ret=T_CLASS),                                # r21 reference family
    dict(ret=T_STRING),
    dict(ret=T_GINST),                                # generic instantiation
    dict(ret=T_VAR),                                  # open generic parameter
    dict(ret=T_PTR),                                  # pointer
    dict(ret=T_VOID),                                 # void
    dict(ret=T_TYPEDBYREF),                           # typed-byref
    dict(ret=T_BYREF_ENUM),                           # byref enum
    dict(enum_flag=False),                            # TD.is_enum clear
    dict(gc=0),                                       # open generic method
    dict(enum_name='Bad<Name>'),                      # unspellable name
    dict(enum_name='class'),                          # C# keyword name
    dict(ret_override=_ty(9, 0x11)),                  # tuple != method signature
    # G2 -- exact native leaf
    dict(code=MOV_ECX_1F),                            # wrong destination register
    dict(code=MOV_EAX_EBX),                           # register operand
    dict(code=MOV_EAX_MEM),                           # memory operand
    dict(code=MOV_PREFIX),                            # rep prefix
    dict(code=MOV_EXTRA),                             # extra instruction
    dict(code=CALL_RET),                              # call in the extent
    dict(code=RET_IMM),                               # ret imm16 / second exit
    dict(raw=MOV_EAX_3F),                             # bytes disagree with block
    dict(blocks=2),                                   # second exit
    dict(preds=(0,)),                                 # not the entry leaf block
    dict(eh=(0, 1)),                                  # EH boundary
    # G3 -- printed literal is not the raw immediate's tracked Expr
    dict(rv_same=False),                              # same text, different Expr
    dict(unk=True),                                   # unknown tracked value
    dict(no_bind=True),                               # not the mov's value
    dict(kind='obj'),                                 # not a tracked integer
    dict(return_reg='XMM0'),                          # value is not in RAX
    dict(text='32'),                                  # printed literal != imm
    # G4 -- zero or already named
    dict(code=XOR_EAX_EAX, text='0', members={1: 'One'}),  # implicit zero rule
    dict(members={0: 'None', 1: 'One', 31: 'ThirtyOne'}),   # named member
])
def test_decline_by_default(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_unnamed_enum_return(lift, _lit(kwargs), rty, rv) is None


def test_same_va_same_bytes_same_text_uint_control_declines():
    """C3: the uint method shares the exact VA, bytes and printed text of an
    r23 fire row; only each method's own metadata return type may decide."""
    fire, frv, frty = _case()
    cu, cuv, curt = _case(ret=T_UINT)
    assert fire._current_method.addr == cu._current_method.addr
    assert bytes(fire.il.bin.d[:6]) == bytes(cu.il.bin.d[:6])
    assert recover_unnamed_enum_return(fire, '31', frty, frv) == '(Role)31'
    assert recover_unnamed_enum_return(cu, '31', curt, cuv) is None


def test_zero_and_named_member_controls_decline():
    """C1/C2: zero is implicitly convertible; a named member already folds."""
    zero, zv, zrty = _case(code=XOR_EAX_EAX, text='0', members={1: 'One'})
    named, nv, nrty = _case(members={0: 'None', 31: 'ThirtyOne'})
    assert recover_unnamed_enum_return(zero, '0', zrty, zv) is None
    assert recover_unnamed_enum_return(named, '31', nrty, nv) is None


def test_wiring_at_return_emission():
    """The rule must be reached from `_return_literal_text`, not merely exist,
    and every earlier family / control keeps its exact spelling."""
    lift, rv, rty = _case()
    assert _AnalyzeMixin._return_literal_text(None, lift, '31', rty, rv) == '(Role)31'
    # earlier siblings and controls are byte-identical
    for kwargs, text, expected in (
            (dict(code=MOV_EAX_FFFFFFFF, text='4294967295', ret=T_SBYTE), '4294967295', '-1'),
            (dict(code=MOV_EAX_FFFFFFFF, text='4294967295', ret=T_INT), '4294967295', '-1'),
            (dict(ret=T_UINT), '31', '31'),                       # uint control
            (dict(code=MOV_EAX_1, text='1', ret=T_BOOL), '1', 'true'),
            (dict(code=MOV_EAX_1, text='1', ret=T_INT), '1', '1'),
            (dict(code=XOR_EAX_EAX, text='0', members={1: 'One'}), '0', '0'),
            (dict(members={0: 'None', 31: 'ThirtyOne'}), '31', 'Role.ThirtyOne')):
        lift, rv, rty = _case(**kwargs)
        assert _AnalyzeMixin._return_literal_text(None, lift, text, rty, rv) == expected


FIXTURES = {
    'unitask': dict(
        meta='fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
        bin='fixtures/unitask/build/GameAssembly.dll',
        hashes=('447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de',
                'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836')),
    'survivors-roguelike-kit': dict(
        meta='fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
        bin='fixtures/survivors-roguelike-kit/build/GameAssembly.dll',
        hashes=('10b2e9ef1fe0783e4a0bac6ebf8ebd1c94a194917e307d67ed78fd7c25094dc0',
                '2a5cf4a8681497d9bd64aebc0bb0343268a212438a3a44344ea2305d7389482a')),
}
# (fixture, mi, expected body)
ROWS = [
    ('unitask', 9984, 'return (DynamicAtlasFilters)31;'),
    ('survivors-roguelike-kit', 12516, 'return (DynamicAtlasFilters)31;'),
    ('survivors-roguelike-kit', 34457, 'return (RestrictionFlags)63;'),
    ('survivors-roguelike-kit', 37263, 'return (SslProtocols)4032;'),
    ('survivors-roguelike-kit', 34480, 'return 0;'),
    ('survivors-roguelike-kit', 34781, 'return 0;'),
    ('unitask', 7794, 'return 4294967295;'),
    ('survivors-roguelike-kit', 94035, 'return 1;'),
]
ROOT = Path(__file__).resolve().parents[1]
# The worktree has no fixtures (git-ignored); fall back to the main checkout.
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
FIXTURE_ROOTS = (ROOT, MAIN)


def _find(cfg, key):
    rel = FIXTURES[cfg][key]
    for base in FIXTURE_ROOTS:
        p = base / rel
        if p.is_file():
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            if sha == FIXTURES[cfg]['hashes'][0 if key == 'meta' else 1]:
                return str(p)
    return None


@pytest.mark.game
def test_fixture_witnesses_and_controls():
    """Real hash-verified MethodDef rows: 4 fire + 4 byte-identical controls."""
    import sys
    loaded = {}
    for fid in FIXTURES:
        meta, binary = _find(fid, 'meta'), _find(fid, 'bin')
        if not (meta and binary):
            pytest.skip('%s fixture is local-only or drifted' % fid)
        loaded[fid] = (meta, binary)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load
    from il2cpp import Lifter, Decompiler

    decs, bodies = {}, {}
    for fid, (meta, binary) in loaded.items():
        il = load(str(ROOT), meta, binary)
        decs[fid] = (il, Decompiler(Lifter(il)))

    def body(fid, mi):
        il, dec = decs[fid]
        m = il.meta.methods[mi]
        return '\n'.join(dec.lift_method(m, il.meta.typedefs[m.declaring])).strip()

    for fid, mi, expected in ROWS:
        assert body(fid, mi) == expected, (fid, mi)
