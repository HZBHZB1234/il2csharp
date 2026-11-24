"""r28-t1 pins: nonzero char return from an adjacent `mov ACC,imm ; ret` BLOCK.

The product rule (`recover_char_mov_imm_return` in
`il2cpp/lifter/leafreturns.py`, wired into `analyze.py::_return_literal_text`)
must fire only when the method's OWN metadata return type is ELEMENT_TYPE_CHAR
(0x03, closed, not byref, not generic), its OWN decoded native extent holds a
byte-exact adjacent `mov EAX|AX|AL, imm ; ret` pair in ONE block (RET one byte,
no segment/REP prefix), imm is a nonzero UTF-16 code unit, and the body's only
bare integer return is that immediate.  It then spells chr(imm) as a C# char
literal (`'\\uFFFF'`, `'\"'`, ...) instead of a bare int (hard CS0266).

The rule is BLOCK-LOCAL: mi 29187/38135 fire from a 2-instruction return block
(bid 9, with predecessors) inside a 48-instruction method -- an entry-leaf /
one-block restriction would decline them.  The byte-identical enum twin mi
34652 (SAME VA and SAME bytes as the char witness mi 31273) declines at G1 by
its own return metadata alone.  The r22 zero-char leaf declines (imm must be
nonzero), and int/uint/sbyte mov-imms decline (r23 territory).

REVERT DETECTOR: the module-level imports name the new product symbols. On
unmodified HEAD 769d522 (and its scout base 849725e) they raise ImportError at
collection time, so no test in this file can pass on a revert. A second,
monkeypatch-based detector proves the wiring is load bearing.

Portable pins use a synthetic 2-instruction MethodDef (real iced decoding,
fake metadata) so each gate can be mutated one at a time, plus direct
decision-fact pins machine-checked against the scout rule authority. The last
test is a real-fixture pin (both SHA-pinned fixtures): 3 fires (incl. the
block-local pair) and all 7 byte-identical controls.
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
    recover_char_mov_imm_return, _char_mov_imm_decision,
    _CHAR_MOV_IMM_ALLOWED_KEYS, _char_mov_imm_literal,
    recover_char_zero_return,
)
from il2cpp.dec.analyze import _AnalyzeMixin  # return-emission wiring

VA = 0x180F20E10
SITE = 0x180F20E75
MOV_FFFF = bytes.fromhex('b8ffff0000c3')          # mov eax,0FFFFh ; ret
MOV_22 = bytes.fromhex('b822000000c3')            # mov eax,22h ; ret
MOV_AX = bytes.fromhex('66b8ffffc3')              # mov ax,0FFFFh ; ret
MOV_AL = bytes.fromhex('b0ffc3')                  # mov al,0FFh ; ret (255)
MOV_NONADJ = bytes.fromhex('b8220000004883c428c3')  # mov; add rsp,28h; ret
MOV_PREFIX = bytes.fromhex('f3b8ffff0000c3')      # REP prefix on mov
MOV_RET_IMM = bytes.fromhex('b8ffff0000c20400')    # ret imm16 (2-byte RET)
MOV_ECX = bytes.fromhex('b9ffff0000c3')            # wrong destination reg
MOV_EXTRA = bytes.fromhex('b8ffff000090c3')        # mov; nop; ret (extra insn)

# metadata tuples used by the synthetic fixture
T_CHAR, T_INT, T_UINT, T_SBYTE, T_ENUM = range(5)
T_BYREF_CHAR, T_VAR, T_GINST, T_VOID = range(5, 9)
T_N_TYPES = 9


def _ty(data, te, byref=0):
    return (data, ((te & 0xff) << 16) | (int(byref) << 29))


def _case(*, ret=T_CHAR, code=MOV_FFFF, raw=None, text='65535', bid=0,
          preds=(), extra_blocks=(), method_generic=-1, byref=False,
          sret=False, eh=None, rv_same=True, return_reg='RAX',
          unk=False, no_bind=False, kind='int', ret_override=None,
          second_site=False):
    """Build one synthetic method + tracked state, returning (lift, rv, rty)."""
    types = [None] * T_N_TYPES
    types[T_CHAR] = _ty(0, 0x03)                  # ELEMENT_TYPE_CHAR -- fire
    types[T_INT] = _ty(0, 0x08)                   # r23 int control
    types[T_UINT] = _ty(0, 0x09)                  # uint control
    types[T_SBYTE] = _ty(0, 0x04)                 # r23 sbyte control
    types[T_ENUM] = _ty(9, 0x11)                  # enum twin (same VA/bytes)
    types[T_BYREF_CHAR] = _ty(0, 0x03, byref=1)
    types[T_VAR] = _ty(0, 0x13)                   # open generic
    types[T_GINST] = _ty(0x70000011, 0x15)
    types[T_VOID] = _ty(0, 0x01)
    if byref:
        types[T_CHAR] = _ty(0, 0x03, byref=1)

    typedefs = [NS(index=i, name='T%d' % i, is_valuetype=(i == T_ENUM),
                   is_enum=(i == T_ENUM), generic_container=-1, declaring=-1)
                for i in range(T_N_TYPES)]

    method = NS(name='EscapedAscii', return_type=ret, is_static=True,
                generic_container=method_generic, param_count=2,
                parameter_start=0, declaring=0, addr=VA, index=0,
                flags=0, iflags=0)

    raw_code = raw if raw is not None else code
    data = bytearray(128)
    data[0:len(raw_code)] = raw_code
    il = NS(types=types)
    il.meta = NS(methods=[method], typedefs=typedefs, fields=[], params=[],
                 type_fields=lambda td: [], type_methods=lambda td: [],
                 method_params=lambda m: [], enum_members=lambda i: {})
    il._type_enum = lambda t: (t[1] >> 16) & 0xFF if t else 0

    def closed_key(t):
        if t is None:
            return None
        te = (t[1] >> 16) & 0xff
        if (t[1] >> 29) & 1 or te in (0x13, 0x1e):
            return None
        return (te, t[0], 0)

    il._closed_type_key = closed_key
    il.type_name = lambda t: 'char'
    il.returns_sret = lambda t: sret
    il.eh_regions = lambda va: eh
    il.bin = NS(d=data, va2off=lambda va: 0 if va == VA else None)

    insns = list(Decoder(64, bytes(code), ip=VA))
    block = NS(insns=insns, bid=bid, preds=list(preds))
    blocks = [block] + list(extra_blocks)
    if second_site:
        # A second adjacent mov-ret site in the SAME method -> two bare
        # integer returns -> G4 must decline.
        other = list(Decoder(64, MOV_22, ip=VA + 0x100))
        blocks.append(NS(insns=other, bid=99, preds=[0]))
    value = Expr(text, None, kind)
    value._unk, value._no_bind = unk, no_bind
    rv = value if rv_same else Expr(text, None, kind)
    lift = NS(il=il, _current_method=method, out=NS(block=block),
              _blocks=blocks, _cur_ip=insns[-1].ip,
              regs={'RAX': value}, _return_reg=return_reg,
              _td_of=lambda t: None, meta=il.meta)
    rty = ret_override if ret_override is not None else il.types[ret]
    return lift, rv, rty


def _facts(**over):
    """A fire fact dict, each gate independently mutable."""
    f = dict(ret_te=0x03, ret_closed=True, ret_is_byref=False,
             ret_generic=False, native_shape='mov_acc_imm_ret_adjacent',
             imm=65535, byte_exact=True, no_prefix=True, one_byte_ret=True,
             body_literals=(65535,))
    f.update(over)
    return f


ROOT = Path(__file__).resolve().parents[1]


def _scout_rule():
    """Load the authority rule from the scout report shipped at this HEAD."""
    p = ROOT / 'validation_reports' / 'r28_scout' / 'rule.py'
    spec = importlib.util.spec_from_file_location('_r28_scout_rule', p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---- 1. fire witnesses, portable -----------------------------------------
def test_fire_65535_portable():
    lift, rv, rty = _case()
    assert recover_char_mov_imm_return(lift, '65535', rty, rv) == "'\\uFFFF'"


def test_fire_34_readable_ascii_portable():
    lift, rv, rty = _case(code=MOV_22, text='34')
    assert recover_char_mov_imm_return(lift, '34', rty, rv) == "'\"'"


@pytest.mark.parametrize('imm,expect', [
    (32, "' '"), (34, "'\"'"), (65, "'A'"), (126, "'~'"),
    (39, "'\\''"), (92, "'\\\\'"), (127, "'\\u007F'"),
    (128, "'\\u0080'"), (0x41F, "'\\u041F'"), (65535, "'\\uFFFF'"),
])
def test_char_literal_spelling(imm, expect):
    assert _char_mov_imm_literal(imm) == expect
    # the scout authority agrees on the exact spelling
    scout = _scout_rule()
    assert scout.char_literal(imm) == expect
    f = _facts(imm=imm, body_literals=(imm,))
    assert _char_mov_imm_decision(f)[1] == 'return %s;' % expect


def test_decision_keys_are_exact_allowed_evidence():
    scout = _scout_rule()
    assert set(_facts()) == set(_CHAR_MOV_IMM_ALLOWED_KEYS) == set(scout.ALLOWED_KEYS)
    assert not (set(_CHAR_MOV_IMM_ALLOWED_KEYS) & set(scout.FORBIDDEN))
    assert _char_mov_imm_decision(_facts()) == scout.decide(_facts()) == \
        (True, 'return \'\\uFFFF\';')
    with pytest.raises(ValueError):
        _char_mov_imm_decision(_facts(va=VA))       # forbidden evidence key
    with pytest.raises(ValueError):
        _char_mov_imm_decision(dict(_facts(), mi=29187))


def test_decision_matches_scout_on_every_gate_variant():
    scout = _scout_rule()
    variants = [_facts(**o) for o in (
        {}, dict(ret_te=0x08), dict(ret_te=0x09), dict(ret_te=0x04),
        dict(ret_te=0x11), dict(ret_closed=False), dict(ret_is_byref=True),
        dict(ret_generic=True), dict(native_shape='other'),
        dict(byte_exact=False), dict(no_prefix=False), dict(one_byte_ret=False),
        dict(imm=0), dict(imm=65536), dict(imm=True), dict(imm='65535'),
        dict(body_literals=(34,)), dict(body_literals=(65535, 34)),
        dict(body_literals=()),
    )]
    for f in variants:
        assert _char_mov_imm_decision(f) == scout.decide(f), f


# ---- 2. per-gate declines (direct decision facts) ------------------------
@pytest.mark.parametrize('over', [
    dict(ret_te=0x08),                 # G1 int (r23 territory)
    dict(ret_te=0x09),                 # G1 uint
    dict(ret_te=0x04),                 # G1 sbyte (r23 territory)
    dict(ret_te=0x11),                 # G1 valuetype / enum twin
    dict(ret_closed=False),            # G1 open return type
    dict(ret_is_byref=True),           # G1 byref return
    dict(ret_generic=True),            # G1 generic method
    dict(native_shape='other'),        # G2 (e.g. non-adjacent mov/ret)
    dict(byte_exact=False),            # G2 byte re-decode disagrees
    dict(no_prefix=False),             # G2 segment/REP prefix
    dict(one_byte_ret=False),          # G2 ret imm16
    dict(imm=0),                       # G3 r22 zero-char family
    dict(imm=65536),                   # G3 out of UTF-16 range
    dict(imm=True),                    # G3 bool is not a code unit
    dict(body_literals=(34,)),         # G4 literal != imm
    dict(body_literals=(65535, 34)),   # G4 more than one bare return
    dict(body_literals=()),            # G4 no bare return
])
def test_decline_by_gate(over):
    assert _char_mov_imm_decision(_facts(**over)) == (False, None)


# ---- 3. native-shape / metadata / provenance declines --------------------
@pytest.mark.parametrize('kwargs', [
    dict(code=MOV_22, text='34'),       # a different code unit (fires correctly)
])
def test_varied_code_units(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_char_mov_imm_return(lift, kwargs['text'], rty, rv) == "'\"'"


@pytest.mark.parametrize('kwargs,text', [
    (dict(ret=T_INT), '65535'),          # G1 int, same bytes/VA
    (dict(ret=T_UINT), '65535'),         # G1 uint
    (dict(ret=T_SBYTE), '255'),          # G1 sbyte
    (dict(ret=T_ENUM), '34'),            # G1 enum twin, same bytes/VA
    (dict(byref=True), '65535'),         # G1 byref char
    (dict(method_generic=3), '65535'),   # G1 generic method
    (dict(ret=T_VAR), '65535'),          # G1 open generic return
    (dict(ret=T_GINST), '65535'),        # G1 generic instance return
    (dict(ret=T_VOID), '65535'),         # G1 void
    (dict(sret=True), '65535'),          # G1 hidden sret buffer
    (dict(ret_override=_ty(0, 0x08)), '65535'),  # return tuple != signature
    (dict(code=MOV_NONADJ, text='34'), '34'),    # G2 mov/ret NOT adjacent
    (dict(code=MOV_PREFIX), '65535'),    # G2 REP prefix
    (dict(code=MOV_RET_IMM), '65535'),   # G2 ret imm16 (2-byte RET)
    (dict(code=MOV_ECX), '65535'),       # G2 wrong destination register
    (dict(code=MOV_EXTRA), '65535'),     # G2 third instruction in the block
    (dict(raw=MOV_ECX), '65535'),        # G2 decoded bytes disagree with raw
    (dict(code=bytes.fromhex('31c0c3'), text='0'), '0'),  # r22 zero
    (dict(second_site=True), '65535'),   # G4 two bare integer returns
    (dict(eh=(0, 1)), '65535'),          # EH boundary at this address
    (dict(return_reg='XMM0'), '65535'),  # value not in RAX
    (dict(rv_same=False), '65535'),      # same text, different Expr
    (dict(unk=True), '65535'),           # unknown tracked value
    (dict(no_bind=True), '65535'),       # not the mov's tracked value
    (dict(kind='obj'), '65535'),         # not a tracked integer
    (dict(text='65534'), '65534'),       # printed literal != immediate
])
def test_decline_metadata_native_provenance(kwargs, text):
    lift, rv, rty = _case(**kwargs)
    assert recover_char_mov_imm_return(lift, text, rty, rv) is None


def test_same_va_same_bytes_enum_twin_declines():
    """The enum twin is separated ONLY by its own return metadata (G1)."""
    char_l, char_rv, char_rty = _case(code=MOV_22, text='34')
    enum_l, enum_rv, enum_rty = _case(code=MOV_22, text='34', ret=T_ENUM)
    assert char_l._current_method.addr == enum_l._current_method.addr == VA
    assert bytes(char_l.il.bin.d[:6]) == bytes(enum_l.il.bin.d[:6]) == MOV_22
    assert char_l.il._type_enum(char_rty) == 0x03
    assert enum_l.il._type_enum(enum_rty) == 0x11
    assert recover_char_mov_imm_return(char_l, '34', char_rty, char_rv) == "'\"'"
    assert recover_char_mov_imm_return(enum_l, '34', enum_rty, enum_rv) is None


def test_block_local_non_entry_block_fires():
    """W1/W2: the mov-ret is ONE block (bid 9, with preds) of a larger method."""
    other = list(Decoder(64, bytes.fromhex('31c04883c428c3'), ip=VA + 0x40))
    pred_block = NS(insns=other, bid=2, preds=[])
    lift, rv, rty = _case(bid=9, preds=[2, 8], extra_blocks=[pred_block])
    assert lift.out.block.bid == 9 and list(lift.out.block.preds) == [2, 8]
    assert len(lift._blocks) == 2
    assert recover_char_mov_imm_return(lift, '65535', rty, rv) == "'\\uFFFF'"


def test_r22_char_zero_family_stays_untouched():
    """imm==0 / `xor reg,reg; ret` is r22; this rule declines it."""
    lift, rv, rty = _case(code=bytes.fromhex('31c0c3'), text='0')
    assert recover_char_mov_imm_return(lift, '0', rty, rv) is None
    assert recover_char_zero_return(lift, '0', rty, rv) == "'\\0'"


# ---- 4. wiring at the real return-emission choke -------------------------
def test_wiring_at_return_emission():
    lift, rv, rty = _case()
    assert _AnalyzeMixin._return_literal_text(None, lift, '65535', rty, rv) == \
        "'\\uFFFF'"
    lift, rv, rty = _case(code=MOV_22, text='34')
    assert _AnalyzeMixin._return_literal_text(None, lift, '34', rty, rv) == "'\"'"
    # controls keep their exact text through the same choke
    for kwargs, text, expect in (
        (dict(ret=T_INT), '65535', '65535'),
        (dict(code=MOV_NONADJ, text='34'), '34', '34'),
        (dict(code=bytes.fromhex('31c0c3'), text='0'), '0', "'\\0'"),
    ):
        lift, rv, rty = _case(**kwargs)
        assert _AnalyzeMixin._return_literal_text(None, lift, text, rty, rv) == expect


def test_wiring_is_load_bearing(monkeypatch):
    """Genuine revert detector: neutralise the new call and the fire reverts."""
    lift, rv, rty = _case()
    assert _AnalyzeMixin._return_literal_text(None, lift, '65535', rty, rv) == \
        "'\\uFFFF'"
    import il2cpp.dec.analyze as az
    monkeypatch.setattr(az, 'recover_char_mov_imm_return', lambda *a, **k: None)
    assert _AnalyzeMixin._return_literal_text(None, lift, '65535', rty, rv) == '65535'


# ---- 5. AST guard: r19-r27 functions unchanged ---------------------------
class _StripR28:
    """Strip ONLY r28's additive nodes for the inherited AST guards."""

    @staticmethod
    def strip_functions(src):
        tree = ast.parse(src)

        class T(ast.NodeTransformer):
            def visit_FunctionDef(self, node):
                if node.name in ('_char_mov_imm_decision', '_char_mov_imm_literal',
                                 'recover_char_mov_imm_return'):
                    return None
                return self.generic_visit(node)

        return {n.name: ast.dump(n) for n in T().visit(tree).body
                if isinstance(n, ast.FunctionDef)}

    @staticmethod
    def strip_emission(src):
        for n in ast.parse(src).body:
            if isinstance(n, ast.ClassDef) and n.name == '_AnalyzeMixin':
                for m in n.body:
                    if isinstance(m, ast.FunctionDef) \
                            and m.name == '_return_literal_text':
                        additive = {'char_mov_imm', 'struct_default'}
                        m.body = [s for s in m.body
                                  if not (isinstance(s, ast.Assign)
                                          and any(isinstance(t, ast.Name)
                                                  and t.id in additive
                                                  for t in s.targets))
                                  and not (isinstance(s, ast.If)
                                           and isinstance(s.test, ast.Compare)
                                           and isinstance(s.test.left, ast.Name)
                                           and s.test.left.id in additive)]
                        return ast.dump(m)
        raise AssertionError('_return_literal_text not found')


def test_r19_r27_functions_ast_identical():
    """Every r19-r27 function and the emission logic are untouched by r28."""
    def at_head(rel):
        return subprocess.check_output(['git', 'show', 'HEAD:' + rel],
                                       cwd=str(ROOT), text=True)

    rel = 'il2cpp/lifter/leafreturns.py'
    base = _StripR28.strip_functions(at_head(rel))
    cur = _StripR28.strip_functions((ROOT / rel).read_text(encoding='utf-8'))
    assert set(base).issubset(set(cur))
    for name, dump in base.items():
        assert cur[name] == dump, 'r19-r27 function %s changed' % name

    rel2 = 'il2cpp/dec/analyze.py'
    assert _StripR28.strip_emission((ROOT / rel2).read_text(encoding='utf-8')) == \
        _StripR28.strip_emission(at_head(rel2))


# ---- 6. real fixtures: 3 fires + 7 byte-identical controls ---------------
MAIN = Path(r"E:\desktop\work\LimbusDecompile\il2csharp")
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
# (fixture, mi, role, expected-return-line presence)
FIRE = {29187: "return '\\uFFFF';", 38135: "return '\\uFFFF';",
        31273: "return '\"';"}
CONTROL = {
    7795: 'return -1;', 7794: 'return 4294967295;',
    4522: "return '\\0';",
    34652: 'return XmlTypeCode.NmToken;', 9571: 'return 4294967295;',
    31472: 'return 34;', 9568: 'return -1;',
}
PER_FIXTURE = {'unitask': (29187, 7795, 7794, 4522),
               'survivors-roguelike-kit': (31273, 38135, 34652, 9571, 31472, 9568)}


@pytest.mark.game
def test_fixture_fires_and_controls():
    """Both SHA-pinned fixtures: 3 fires (incl block-local) + 7 controls."""
    import sys
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load, sha256
    from il2cpp import Lifter, Decompiler

    rows, addr, raw8 = {}, {}, {}
    for fid, cfg in FIXTURES.items():
        meta, binary = str(ROOT / cfg['meta']), str(ROOT / cfg['bin'])
        if not (Path(meta).is_file() and Path(binary).is_file()):
            meta, binary = str(MAIN / cfg['meta']), str(MAIN / cfg['bin'])
        if not (Path(meta).is_file() and Path(binary).is_file()):
            pytest.skip('%s fixture is local-only and absent' % fid)
        if sha256(Path(meta)) != cfg['hashes'][0] or sha256(Path(binary)) != cfg['hashes'][1]:
            pytest.skip('%s fixture drift: MI rows are binary-local' % fid)
        il = load(str(ROOT), meta, binary)
        dec = Decompiler(Lifter(il))
        for mi in PER_FIXTURE[fid]:
            m = il.meta.methods[mi]
            addr[mi] = m.addr
            off = il.bin.va2off(m.addr)
            raw8[mi] = bytes(il.bin.d[off:off + 6])
            rows[mi] = '\n'.join(
                dec.lift_method(m, il.meta.typedefs[m.declaring])).strip()

    # same-VA / same-bytes enum twin: only return metadata separates them
    assert addr[31273] == addr[34652]
    assert raw8[31273] == raw8[34652]

    for mi, expect in FIRE.items():
        assert rows[mi].count(expect) == 1, 'fire mi%d missing %r: %r' % (mi, expect, rows[mi][-200:])
    # W1/W2 block-local pair still has its many computed char returns intact
    assert 'return 65535;' not in rows[29187]
    assert 'return 65535;' not in rows[38135]
    assert 'return 34;' not in rows[31273]

    for mi, expect in CONTROL.items():
        assert expect in rows[mi], 'control mi%d changed: %r' % (mi, rows[mi][-200:])
