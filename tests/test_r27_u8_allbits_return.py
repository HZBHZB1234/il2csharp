"""r27-t1 pins: unsigned all-bits-set return from a `mov RAX,imm64 ; ret` leaf.

The product rule (`recover_u8_allbits_return` in
`il2cpp/lifter/leafreturns.py`, wired into `analyze.py::_return_literal_text`)
must fire only when the method's OWN metadata return type is closed
ELEMENT_TYPE_U8 (0x0b), register-returned (not byref, not sret, not generic),
its own decoded extent is exactly `mov RAX,imm64 ; ret` byte-for-byte (one
block, one exit, no prefix/EH), imm bit 63 is set, and its printed literal is
that immediate's signed-64 spelling. It then spells the exact unsigned
decimal of THIS instruction with the C# `UL` suffix, e.g.
`18446744073709551615UL`.

REVERT DETECTOR: the module-level import below names the new product symbols.
On unmodified HEAD b4ce3d8 (and its scout base fd4659e) those imports raise
ImportError at collection time, so no test in this file can pass on a revert.
A second, monkeypatch-based detector proves the wiring is load bearing.

Portable pins use a synthetic two-instruction MethodDef (real iced decoding,
fake metadata) so each gate can be mutated one at a time, plus direct
decision-fact pins that machine-check the exact allowed-evidence key set
against the scout rule authority. A wiring pin calls the real return-emission
choke. The last test is a real-fixture pin (both SHA-pinned fixtures): the 2
fires (including their byte-identical long twins) and all 12 controls.
"""
import ast
import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder

from il2cpp.expr import Expr
from il2cpp.lifter.leafreturns import (  # revert detector
    recover_u8_allbits_return, _u8_allbits_decision, _U8_ALLOWED_KEYS,
    recover_mov_imm_signed_return,
)
from il2cpp.dec.analyze import _AnalyzeMixin  # return-emission wiring

VA = 0x180DDCFB0
# 48 C7 C0 imm32 sign-extended to 64 bits: iced normalizes it to imm64.
MOV_RAX_ALLONES = bytes.fromhex('48c7c0ffffffffc3')        # -1 -> U64_MAX
MOV_RAX_MIN = bytes.fromhex('48b80000000000000080c3')      # INT64_MIN -> 2^63
MOV_RAX_POS = bytes.fromhex('48c7c080000000c3')            # +128, no change
MOV_EAX_ALLONES = bytes.fromhex('b8ffffffffc3')            # G2: EAX/imm32
MOV_RAX_RCX = bytes.fromhex('48c7c1ffffffffc3')            # G2: wrong dest
MOV_RAX_MEM = bytes.fromhex('48c700ffffffffc3')            # G2: memory op
MOV_RAX_EXTRA = bytes.fromhex('48c7c0ffffffff90c3')        # G2: third insn
MOV_RAX_PREFIX = bytes.fromhex('f348c7c0ffffffffc3')       # G2: REP prefix
MOV_RAX_RET_IMM = bytes.fromhex('48c7c0ffffffffc20400')    # G2: ret imm16

TY_U8, TY_I8, TY_U4, TY_I4, TY_VOID, TY_VAR = range(6)


def _ty(data, te, byref=0):
    return (data, ((te & 0xff) << 16) | (int(byref) << 29))


def _case(*, code=MOV_RAX_ALLONES, raw=None, text='-1', ret_is_long=False,
          method_generic=-1, byref=False, sret=False, blocks=1, preds=(),
          eh=None, rv_same=True, return_reg='RAX', unk=False, no_bind=False,
          kind='int', ret_ty_override=None, ret_override=None):
    """Build one synthetic method + tracked state, returning (lift, rv, rty)."""
    types = [None] * 6
    types[TY_U8] = _ty(0, 0x0b)
    types[TY_I8] = _ty(1, 0x0a)
    types[TY_U4] = _ty(2, 0x09)
    types[TY_I4] = _ty(3, 0x08)
    types[TY_VOID] = _ty(4, 0x01)
    types[TY_VAR] = _ty(5, 0x13)
    ret_idx = TY_I8 if ret_is_long else TY_U8
    rty = types[ret_idx]
    if byref:
        rty = _ty(rty[0], (rty[1] >> 16) & 0xff, byref=1)
        types.append(rty)

    method = NS(name='GetUInt64WithAllBitsSet', return_type=ret_idx,
                is_static=True, generic_container=method_generic,
                param_count=0, addr=VA, index=0, flags=0, iflags=0)

    il = NS(types=types, meta=NS(methods=[method], typedefs=[], fields=[]))
    il._type_enum = lambda t: (t[1] >> 16) & 0xFF if t else 0
    il._closed_type_key = lambda t: (
        None if (t is None or (t[1] >> 29) & 1
                 or ((t[1] >> 16) & 0xff) in (0x13, 0x1e))
        else ((t[1] >> 16) & 0xff, t[0], 0))
    il.returns_sret = lambda t: sret
    il.eh_regions = lambda va: eh
    raw_code = raw if raw is not None else code
    data = bytearray(96)
    data[0:len(raw_code)] = raw_code
    il.bin = NS(d=data, va2off=lambda va: 0 if va == VA else None)

    insns = list(Decoder(64, bytes(code), ip=VA))
    block = NS(insns=insns, bid=0, preds=list(preds))
    value = Expr(text, None, kind)
    value._unk, value._no_bind = unk, no_bind
    rv = value if rv_same else Expr(text, None, kind)
    lift = NS(il=il, _current_method=method, out=NS(block=block),
              _blocks=[block] * blocks, _cur_ip=insns[-1].ip,
              regs={'RAX': value}, _return_reg=return_reg, meta=il.meta)
    rty = ret_override if ret_override is not None else (
        ret_ty_override if ret_ty_override is not None else rty)
    return lift, rv, rty


def _facts(**over):
    """A fire fact dict, each gate independently mutable."""
    f = dict(ret_te=0x0b, ret_closed=True, ret_is_byref=False, ret_sret=False,
             ret_generic=False, native_shape='mov_rax_imm64_ret', imm_width=8,
             imm64=(1 << 64) - 1, byte_exact=True, one_block=True,
             one_exit=True, no_prefix=True, no_eh=True, body_literal=-1)
    f.update(over)
    return f


ROOT = Path(__file__).resolve().parents[1]


def _scout_rule():
    """Load the authority rule from the scout report shipped at this HEAD."""
    p = ROOT / 'validation_reports' / 'r27_scout' / 'rule.py'
    spec = importlib.util.spec_from_file_location('_r27_scout_rule', p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---- 1. fire witnesses, portable -----------------------------------------
def test_fire_all_ones_portable():
    lift, rv, rty = _case()
    assert recover_u8_allbits_return(lift, '-1', rty, rv) == \
        '18446744073709551615UL'


def test_fire_value_comes_from_this_instruction():
    """A different high-bit imm64 yields its own exact unsigned decimal."""
    lift, rv, rty = _case(code=MOV_RAX_MIN, text=str(-(1 << 63)))
    assert recover_u8_allbits_return(lift, str(-(1 << 63)), rty, rv) == \
        '9223372036854775808UL'


def test_decision_keys_are_exact_allowed_evidence():
    scout = _scout_rule()
    assert set(_facts()) == set(_U8_ALLOWED_KEYS) == set(scout.ALLOWED_KEYS)
    assert not (set(_U8_ALLOWED_KEYS) & set(scout.FORBIDDEN))
    assert _u8_allbits_decision(_facts()) == scout.decide(_facts()) == \
        (True, 'return 18446744073709551615UL;')
    with pytest.raises(ValueError):
        _u8_allbits_decision(_facts(va=VA))  # forbidden evidence key
    with pytest.raises(ValueError):
        _u8_allbits_decision(dict(_facts(), mi=7796))


def test_decision_matches_scout_on_every_gate_variant():
    scout = _scout_rule()
    variants = [_facts(**o) for o in (
        {}, dict(ret_te=0x0a), dict(ret_closed=False),
        dict(ret_is_byref=True), dict(ret_sret=True), dict(ret_generic=True),
        dict(native_shape='other'), dict(imm_width=4), dict(imm64=128),
        dict(imm64=True), dict(imm64=-1), dict(imm64=1 << 64),
        dict(byte_exact=False), dict(one_block=False), dict(one_exit=False),
        dict(no_prefix=False), dict(no_eh=False), dict(body_literal=1),
    )]
    for f in variants:
        assert _u8_allbits_decision(f) == scout.decide(f), f


def test_r19_r26_functions_ast_identical():
    """No r19-r26 function was edited: only additive r27 nodes were added."""
    def top_functions(src):
        return {n.name: ast.dump(n) for n in ast.parse(src).body
                if isinstance(n, ast.FunctionDef)}

    def head(rel):
        return subprocess.check_output(['git', 'show', 'HEAD:' + rel],
                                       cwd=str(ROOT), text=True)

    rel = 'il2cpp/lifter/leafreturns.py'
    base = top_functions(head(rel))
    cur = top_functions((ROOT / rel).read_text(encoding='utf-8'))
    assert set(base).issubset(set(cur))
    for name, dump in base.items():
        assert cur[name] == dump, 'r19-r26 function %s changed' % name

    def method(src):
        for n in ast.parse(src).body:
            if isinstance(n, ast.ClassDef) and n.name == '_AnalyzeMixin':
                for m in n.body:
                    if isinstance(m, ast.FunctionDef) \
                            and m.name == '_return_literal_text':
                        # strip the additive r27/r28/r31 Assign/If from the current
                        # AST (r28/r31 are additive beside r27, not r19-r26 edits)
                        additive = {'u8_allbits', 'char_mov_imm', 'struct_default'}

                        def is_additive(s):
                            if isinstance(s, ast.Assign):
                                return any(isinstance(t, ast.Name)
                                           and t.id in additive
                                           for t in s.targets)
                            return (isinstance(s, ast.If)
                                    and isinstance(s.test, ast.Compare)
                                    and isinstance(s.test.left, ast.Name)
                                    and s.test.left.id in additive)

                        m.body = [s for s in m.body if not is_additive(s)]
                        return ast.dump(m)
        raise AssertionError('_return_literal_text not found')

    rel2 = 'il2cpp/dec/analyze.py'
    assert method((ROOT / rel2).read_text(encoding='utf-8')) == method(head(rel2))


# ---- 2. per-gate declines (direct decision facts) ------------------------
@pytest.mark.parametrize('over', [
    dict(ret_te=0x0a),                 # G1 long twin (SAME bytes/VA)
    dict(ret_te=0x09),                 # G1 uint
    dict(ret_te=0x08),                 # G1 int (r23 territory)
    dict(ret_te=0x0d),                 # G1 double (r25 territory)
    dict(ret_te=0x11),                 # G1 valuetype (r26 territory)
    dict(ret_closed=False),            # G1
    dict(ret_is_byref=True),           # G1
    dict(ret_sret=True),               # G1
    dict(ret_generic=True),            # G1
    dict(native_shape='other'),        # G2
    dict(imm_width=4),                 # G2
    dict(imm64=128),                   # G3 positive immediate
    dict(imm64=True),                  # G3 bool is not an int immediate
    dict(imm64=-1),                    # G3 not an unsigned 64-bit value
    dict(imm64=1 << 64),               # G3 out of range
    dict(byte_exact=False),            # G2
    dict(one_block=False),             # G2
    dict(one_exit=False),              # G2
    dict(no_prefix=False),             # G2
    dict(no_eh=False),                 # G2
    dict(body_literal=1),              # G4 printed literal != signed imm
])
def test_decline_by_gate(over):
    assert _u8_allbits_decision(_facts(**over)) == (False, None)


# ---- 3. native-shape / metadata / provenance declines --------------------
@pytest.mark.parametrize('kwargs', [
    dict(code=MOV_EAX_ALLONES),        # G2 32-bit destination
    dict(code=MOV_RAX_RCX),            # G2 wrong destination register
    dict(code=MOV_RAX_MEM),            # G2 memory operand
    dict(code=MOV_RAX_EXTRA),          # G2 third instruction
    dict(code=MOV_RAX_PREFIX),         # G2 REP prefix
    dict(code=MOV_RAX_RET_IMM),        # G2 ret imm16 / wrong length
    dict(code=MOV_RAX_POS, text='128'),  # G3 high bit clear
    dict(raw=MOV_RAX_RCX),             # decoded bytes disagree with raw
    dict(blocks=2),                    # second block/exit
    dict(preds=(0,)),                  # not the entry leaf
    dict(eh=(0, 1)),                   # EH boundary
    dict(ret_is_long=True),            # G1 long twin, same bytes + VA
    dict(byref=True),                  # G1
    dict(sret=True),                   # G1
    dict(method_generic=0),            # G1 generic method
    dict(return_reg='XMM0'),           # value not in RAX
    dict(rv_same=False),               # same text, different Expr
    dict(unk=True),                    # unknown tracked value
    dict(no_bind=True),                # not the mov's value
    dict(kind='obj'),                  # not a tracked integer
    dict(text='-2'),                   # printed literal != immediate
    dict(ret_override=NS()),           # return tuple != method signature
])
def test_decline_metadata_native_provenance(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_u8_allbits_return(lift, kwargs.get('text', '-1'), rty, rv) is None


def test_long_twin_same_va_same_bytes_declines():
    """The I8 twin is separated ONLY by its own return metadata."""
    u8, rv8, rty8 = _case()
    i8, rvi, rtyi = _case(ret_is_long=True)
    assert u8.meta.methods[0].addr == i8.meta.methods[0].addr == VA
    assert bytes(u8.il.bin.d[:8]) == bytes(i8.il.bin.d[:8]) == MOV_RAX_ALLONES
    assert u8.il._type_enum(rty8) == 0x0b and i8.il._type_enum(rtyi) == 0x0a
    assert recover_u8_allbits_return(u8, '-1', rty8, rv8) == \
        '18446744073709551615UL'
    assert recover_u8_allbits_return(i8, '-1', rtyi, rvi) is None


def test_r23_signed_narrow_function_declines_u8():
    """r23's TE set {I1,I2,I4} is disjoint from U8: it never sees mi7796."""
    lift, rv, rty = _case()
    assert lift.il._type_enum(rty) == 0x0b
    assert recover_mov_imm_signed_return(lift, '-1', rty, rv) is None


# ---- 4. wiring at the real return-emission choke -------------------------
def test_wiring_at_return_emission():
    lift, rv, rty = _case()
    assert _AnalyzeMixin._return_literal_text(None, lift, '-1', rty, rv) == \
        '18446744073709551615UL'
    lift, rv, rty = _case(code=MOV_RAX_MIN, text=str(-(1 << 63)))
    assert _AnalyzeMixin._return_literal_text(
        None, lift, str(-(1 << 63)), rty, rv) == '9223372036854775808UL'
    # controls keep their exact text through the same choke
    lift, rv, rty = _case(ret_is_long=True)
    assert _AnalyzeMixin._return_literal_text(None, lift, '-1', rty, rv) == '-1'
    lift, rv, rty = _case(code=MOV_RAX_POS, text='128')
    assert _AnalyzeMixin._return_literal_text(None, lift, '128', rty, rv) == '128'


def test_wiring_is_load_bearing(monkeypatch):
    """Genuine revert detector: neutralise the new call and the fire reverts."""
    lift, rv, rty = _case()
    assert _AnalyzeMixin._return_literal_text(None, lift, '-1', rty, rv) == \
        '18446744073709551615UL'
    import il2cpp.dec.analyze as az
    monkeypatch.setattr(az, 'recover_u8_allbits_return',
                        lambda *a, **k: None)
    assert _AnalyzeMixin._return_literal_text(None, lift, '-1', rty, rv) == '-1'


# ---- 5. real fixtures: 2 fires + 12 byte-identical controls --------------
META = {
    'unitask': ('447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de',
                'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836',
                'fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors': ('10b2e9ef1fe0783e4a0bac6ebf8ebd1c94a194917e307d67ed78fd7c25094dc0',
                  '2a5cf4a8681497d9bd64aebc0bb0343268a212438a3a44344ea2305d7389482a',
                  'fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                  'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}
# Worktrees carry only tracked files; the licensed game data is local-only in
# the main checkout (the same fallback ab_ready.py uses), never distributed.
MAIN = Path(r"E:\desktop\work\LimbusDecompile\il2csharp")
EXPECT = 'return 18446744073709551615UL;'


@pytest.mark.game
def test_fixture_fires_and_twelve_controls():
    """Both SHA-pinned fixtures: 2 fires, long twins and 10 more controls."""
    import sys
    sys.path.insert(0, str(MAIN / 'tools'))
    from corpus_common import load, sha256
    from il2cpp import Lifter, Decompiler

    per_fixture = {
        'unitask': (7796, 7797, 7794, 7795, 7798, 7799, 1610),
        'survivors': (9573, 9574, 9571, 9572, 9575, 9576, 2091),
    }
    fire = {7796, 9573}
    twins = {7796: 7797, 9573: 9574}
    expect_control = {
        7797: 'return -1;', 7794: 'return 4294967295;',
        7795: 'return -1;', 7798: 'return System.BitConverter.Int32BitsToSingle(-1);',
        7799: 'return System.BitConverter.Int64BitsToDouble(-1L);',
        1610: 'return 12874512;', 9574: 'return -1;',
        9571: 'return 4294967295;', 9572: 'return -1;',
        9575: 'return System.BitConverter.Int32BitsToSingle(-1);',
        9576: 'return System.BitConverter.Int64BitsToDouble(-1L);',
        2091: 'return 12874512;',
    }
    rows, addr = {}, {}
    for fid, (eh, eb, mp, bp) in META.items():
        meta, binary = str(ROOT / mp), str(ROOT / bp)
        if not (Path(meta).is_file() and Path(binary).is_file()):
            meta, binary = str(MAIN / mp), str(MAIN / bp)
        if not (Path(meta).is_file() and Path(binary).is_file()):
            pytest.skip('%s fixture is local-only and absent' % fid)
        if sha256(Path(meta)) != eh or sha256(Path(binary)) != eb:
            pytest.skip('%s fixture drift: MI rows are binary-local' % fid)
        il = load(str(ROOT), meta, binary)
        dec = Decompiler(Lifter(il))
        for mi in per_fixture[fid]:
            m = il.meta.methods[mi]
            addr[mi] = m.addr
            rows[mi] = '\n'.join(
                dec.lift_method(m, il.meta.typedefs[m.declaring])).strip()
        # the long twin really shares the fire's address and decoded bytes
        for w, c in twins.items():
            if w not in per_fixture[fid]:
                continue
            assert addr[w] == addr[c]
            fm, cm = il.meta.methods[w], il.meta.methods[c]
            fo, co = il.bin.va2off(fm.addr), il.bin.va2off(cm.addr)
            assert bytes(il.bin.d[fo:fo + 8]) == bytes(il.bin.d[co:co + 8])

    for mi in fire:
        assert rows[mi] == EXPECT, 'fire mi%d = %r' % (mi, rows[mi])
    for mi, want in expect_control.items():
        assert rows[mi] == want, 'control mi%d changed: %r' % (mi, rows[mi])
