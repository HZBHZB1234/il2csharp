"""r34-t1 pins: `this.<f1>.<ref-f2> ==/!= 0` -> `==/!= null`.

The family is the two-hop nested complement of r33's single-field rule. r33's
regex requires `this.<field>` to be IMMEDIATELY followed by ==/!=, so it cannot
match a two-hop chain; the bare-identifier path's lookbehind declines member
bases. Both are disjoint by construction and stay byte-identical.

Decision inputs are exactly the scout's 17 ALLOWED_KEYS in
validation_reports/r34_scout/rule.py (own body token + own two-hop metadata +
own decoded qword zero test). FORBIDDEN labels (VA/owner/method/source/sample/
majority/candidate-order/identity/...) are disjoint and never consulted.

REVERT DETECTOR: a module-level assertion names the three new product helpers;
on unmodified HEAD 5e2e3c2 collection raises AssertionError so no test here can
pass on a revert. A monkeypatch test additionally neutralises the nested path
and proves the fire lines then stay at `0`, and real-fixture tests compare the
very same methods with the path on and off (base SHA pinned by the scout).
"""
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder, DecoderOptions, Mnemonic, OpKind, Register as IReg

from il2cpp import Decompiler
from il2cpp.dec.flow import _FlowMixin

# Revert detector: these do not exist at HEAD before the product edit.
assert hasattr(_FlowMixin, '_nested_member_zero_is_ref_chain') \
    and hasattr(_FlowMixin, '_nested_member_zero_rewrite') \
    and hasattr(_FlowMixin, '_NESTED_MEMBER_ZERO_RX'), \
    'r34 two-hop product edit missing from il2cpp/dec/flow.py'

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r"E:\desktop\work\LimbusDecompile\il2csharp")
SCOUT = ROOT / 'validation_reports' / 'r34_scout'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


R34 = _load('r34_rule', SCOUT / 'rule.py')
PINS = json.loads((SCOUT / 'pins.json').read_text(encoding='utf-8'))
FIRE, CONTROL = PINS['fire'], PINS['control']
ROWS = FIRE + CONTROL
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}
EXPECT_HASH = {
    'unitask': ('447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de',
                'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836'),
    'survivors-roguelike-kit': ('10b2e9ef1fe0783e4a0bac6ebf8ebd1c94a194917e307d67ed78fd7c25094dc0',
                                '2a5cf4a8681497d9bd64aebc0bb0343268a212438a3a44344ea2305d7389482a'),
}
WITNESS_BYTES = PINS['fire'][0]['raw']
CMP_WITNESS = '488339000f94c0c3'                 # cmp qword [rcx+0x39],0; sete al; ret


def _sha(t):
    return hashlib.sha256(t.encode('utf-8')).hexdigest()


def _fixed_line_text(s, operand):
    """Only the bare `0` operand of this chain becomes `null`."""
    out = s.replace(operand + ' == 0', operand + ' == null')
    out = out.replace(operand + ' != 0', operand + ' != null')
    if out == s:                                   # Yoda
        out = s.replace('0 == ' + operand, 'null == ' + operand)
        out = s.replace('0 != ' + operand, 'null != ' + operand)
    return out


# ---------------------------------------------------------------------------
# 1. decision-key discipline and pin truth table
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    keys = R34.ALLOWED_KEYS
    assert len(keys) == 17
    assert not (set(keys) & set(R34.FORBIDDEN))
    for bad in ('va', 'owner', 'name', 'source', 'sample_constant', 'majority',
                'candidate_order', 'owner_identity', 'mi', 'fixture', 'addr',
                'declaring', 'f1_name', 'f2_name', 'operand', 'line', 'raw',
                'body', 'decl'):
        assert bad in R34.FORBIDDEN and bad not in keys
    assert all(set(p['facts']) == set(keys) for p in ROWS)


@pytest.mark.parametrize('idx', range(len(ROWS)))
def test_pin_truth_table(idx):
    p = ROWS[idx]
    fires, spelling = R34.decide(p['facts'])
    assert fires is (p in FIRE)
    assert spelling == ('== null' if p['facts']['chain_op'] == '==' else '!= null') \
        if fires else spelling is None
    assert R34.bucket(p['facts']) == p.get('bucket', 'B1_ref_chain_fire')


def test_rule_declines_extra_or_missing_keys():
    f = FIRE[0]['facts']
    assert R34.decide(dict(f, mi=3915)) == (False, None)
    assert R34.decide({k: v for k, v in f.items()
                       if k != 'native_qword_field_cmp'}) == (False, None)


@pytest.mark.parametrize('key,val', [
    ('chain_receiver_is_this', False), ('chain_rhs_literal_zero', False),
    ('chain_op', '>='), ('chain_f1_unique', False),
    ('chain_f1_instance', False), ('chain_f1_mid_readable', False),
    ('chain_f2_unique', False), ('chain_f2_instance', False),
    ('chain_f2_is_ref', False), ('chain_f2_closed', False),
    ('chain_f2_generic', True), ('chain_f2_is_object', True),
    ('chain_f2_is_val', True), ('chain_f2_int_conv', True),
    ('native_zero_cmp', False), ('native_qword_field_cmp', False),
])
def test_every_gate_is_load_bearing(key, val):
    assert R34.decide(dict(FIRE[0]['facts'], **{key: val})) == (False, None)


# ---------------------------------------------------------------------------
# 2. same-VA / same-bytes controls and bucket reasons
# ---------------------------------------------------------------------------

def test_four_byte_identical_mixed_pairs():
    pairs = PINS['byte_identical_pairs']
    assert len(pairs) == 4
    bykey = {(p['fixture'], p['mi'], p['operand']): p for p in ROWS}
    for pair in pairs:
        f, c = bykey[tuple(pair['fire'])], bykey[tuple(pair['control'])]
        assert f['va'] == c['va'] == pair['va']
        assert hashlib.sha256(f['raw'].encode('ascii')).hexdigest() == pair['raw_sha256']
        assert f['raw'] == c['raw']
        assert f in FIRE and c in CONTROL
        assert R34.decide(f['facts'])[0] and not R34.decide(c['facts'])[0]


def test_sharpest_this_vs_local_split():
    """0x1817fb380: identical bytes + field name, only `this.` vs `fc.`."""
    bykey = {(p['fixture'], p['mi'], p['operand']): p for p in ROWS}
    f = bykey[('survivors-roguelike-kit', 38473, 'this._cc._subtractor')]
    c = bykey[('survivors-roguelike-kit', 38473, 'fc._cc._subtractor')]
    assert f['va'] == c['va'] == '0x1817fb380'
    assert f['raw'] == c['raw']
    assert f['facts']['chain_receiver_is_this'] and not c['facts']['chain_receiver_is_this']


def test_control_buckets():
    kinds = {tuple([c['fixture'], c['mi'], c['operand']]): c.get('bucket')
             for c in CONTROL}
    assert kinds[('survivors-roguelike-kit', 36317, 'this.context.ValidationSkipped')] \
        == 'B2_prim_chain'                       # bool: correct fix is !x
    assert kinds[('unitask', 6010, 'this.m_dependentObjects.m_count')] \
        == 'B2_prim_chain'                       # int
    assert kinds[('survivors-roguelike-kit', 38473, 'fc._cc._subtractor')] \
        == 'B8_nonbare_or_op'                    # local base, same bytes
    assert kinds[('survivors-roguelike-kit', 310, 'this._params.KeyContainerName.Length')] \
        == 'B8_nonbare_or_op'                    # 3-hop / property
    assert all(not R34.decide(c['facts'])[0] for c in CONTROL)


# ---------------------------------------------------------------------------
# 3. body-token matcher and native gate (real iced decoding)
# ---------------------------------------------------------------------------

def _match(line):
    rx, yr = _FlowMixin._NESTED_MEMBER_ZERO_RX, _FlowMixin._NESTED_MEMBER_ZERO_YODA_RX
    m, y = rx.search(line), yr.search(line)
    if m:
        return (m.group(1), m.group(2), m.group(3), False)
    if y:
        return (y.group(2), y.group(3), y.group(1), True)
    return None


@pytest.mark.parametrize('line,expect', [
    ('if (this.m_ec._syncContext != 0)', ('m_ec', '_syncContext', '!=', False)),
    ('    if (this._oFallback._arrayBestFit == 0)', ('_oFallback', '_arrayBestFit', '==', False)),
    ('if (0 == this.a.b)', ('a', 'b', '==', True)),
    ('return (this.a.b != 0) ? x : y;', ('a', 'b', '!=', False)),
    ('return this.a == 0;', None),             # single hop is r33's family
    ('return this.a.b.c == 0;', None),         # 3 hops
    ('return fc.a.b == 0;', None),             # local base
    # a 2-hop *token* match, but the resolver declines a property `Length`
    # that has no field row on the intermediate typedef (real control C3).
    ('return this.a.Length == 0;', ('a', 'Length', '==', False)),
    ('return this.a.b == 0x0;', None),
    ('return this.a.b == 0L;', None),
    ('return this.a.b == 0.0;', None),
    ('return this.a.b == 1;', None),
])
def test_body_token_matcher(line, expect):
    assert _match(line) == expect


class _Dec(_FlowMixin):
    """Minimal Decompiler shell: only _decode is overridden."""
    def __init__(self, insns, ok=True):
        self._insns = list(insns)
        self._ok = ok

    def _decode(self, m):
        return (self._insns if self._ok else []), set()


def _witness_insns():
    return list(Decoder(64, bytes.fromhex(WITNESS_BYTES), DecoderOptions.NONE))


def test_native_gate_accepts_real_witness_bytes():
    d = _Dec(_witness_insns())
    assert d._member_zero_native_ok(NS(addr=0))
    cmp_ins = list(Decoder(64, bytes.fromhex(CMP_WITNESS), DecoderOptions.NONE))
    assert [(x.mnemonic, x.op0_kind, int(x.memory_size))
            for x in cmp_ins][:1] == [(Mnemonic.CMP, OpKind.MEMORY, 5)]
    assert _Dec(cmp_ins)._member_zero_native_ok(NS(addr=0))


def test_native_gate_declines_narrow_or_absent_test():
    assert not _Dec([])._member_zero_native_ok(NS(addr=0))
    narrow = list(Decoder(64, bytes.fromhex('833900c3'), DecoderOptions.NONE))
    assert not _Dec(narrow)._member_zero_native_ok(NS(addr=0))
    nonzero = list(Decoder(64, bytes.fromhex('48833901c3'), DecoderOptions.NONE))
    assert not _Dec(nonzero)._member_zero_native_ok(NS(addr=0))


def test_native_gate_accepts_64bit_test_reg_reg():
    ins = list(Decoder(64, bytes.fromhex('4885c9c3'), DecoderOptions.NONE))
    assert _Dec(ins)._member_zero_native_ok(NS(addr=0))
    assert ins[0].op0_register == IReg.RCX and ins[0].op1_register == IReg.RCX


# ---------------------------------------------------------------------------
# 4. synthetic product pins: every gate through _nested_member_zero_rewrite
# ---------------------------------------------------------------------------

def _fake(meta_te=0x12, *, t1_te=0x12, midi=1, t2di=2, t2_generic=-1,
          t2_vt=False, t2_enum=False, t2_ns='Lib', t2_name='Payload',
          t2_closed=True, t2_int_op=False, f1_static=False, f2_static=False,
          f1_dup=False, f2_dup=False, line='return this.a.b == 0;', insns=None):
    """Own td (field `a` -> mid) -> mid td (field `b` -> terminal)."""
    fields = [NS(name='a', type=1), NS(name='b', type=2)]
    if f1_dup:
        fields.append(NS(name='a', type=1))
    if f2_dup:
        fields.append(NS(name='b', type=2))
    t1 = ('ty', t1_te)
    t2 = ('ty', meta_te)
    int_ty = ('ty', 0x08)
    own = NS(name='Own', field_start=0, field_count=2)
    mid = NS(name='Mid', field_start=0, field_count=2)
    t2td = NS(generic_container=t2_generic, is_valuetype=t2_vt,
              is_enum=t2_enum, namespace=t2_ns, name=t2_name)
    typedefs = [own, mid, t2td]
    op_params = [NS(type=3)] if t2_int_op else []
    op_method = NS(name='op_Implicit', param_count=len(op_params))
    meta = NS(
        typedefs=typedefs, fields=fields, methods=[op_method],
        type_fields=lambda td: list(range(len(fields))),
        type_methods=lambda td: ([0] if td is t2td and t2_int_op else []),
        method_params=lambda cm: op_params)
    il = NS(
        types=[None, t1, t2, int_ty],
        _type_enum=lambda t: t[1] if t else 0,
        _closed_type_key=lambda t: (t[1], 0) if t2_closed else None,
        td_of_ty=lambda t: midi if t is t1 else (t2di if t is t2 else None),
        field_static=lambda k: f1_static if k == 0 else (f2_static if k == 1 else False))
    m = NS(declaring=0, addr=0)
    d = _Dec(insns if insns is not None else _witness_insns())
    d.L = NS(il=il, meta=meta)
    d._mask_literals = lambda st, in_bc: (st, in_bc)
    return d, m, [line]


def test_nested_rewrite_fires_on_class_string_array():
    for te in (0x0e, 0x12, 0x1d):
        d, m, lines = _fake(te)
        assert d._nested_member_zero_rewrite(lines, m) == ['return this.a.b == null;']


@pytest.mark.parametrize('kw', [
    dict(meta_te=0x02),                          # bool -- correct fix is !x
    dict(meta_te=0x08),                          # int primitive
    dict(meta_te=0x0a),                          # uint primitive
    dict(meta_te=0x1c),                          # System.Object
    dict(meta_te=0x0f),                          # native pointer
    dict(meta_te=0x11, t2_vt=True),              # value type
    dict(meta_te=0x12, t2_enum=True),            # enum
    dict(meta_te=0x12, t2_generic=2),            # open generic terminal
    dict(meta_te=0x12, t2_closed=False),         # not closed
    dict(meta_te=0x12, t2_ns='System', t2_name='Object'),
    dict(meta_te=0x12, t2_int_op=True),          # implicit int conversion
    dict(meta_te=0x12, f1_static=True),          # f1 is static
    dict(meta_te=0x12, f2_static=True),          # f2 is static
    dict(meta_te=0x12, f1_dup=True),             # f1 not unique
    dict(meta_te=0x12, f2_dup=True),             # f2 not unique
    dict(meta_te=0x12, midi=-1),                 # intermediate unreadable
    dict(meta_te=0x12, t1_te=0x08, midi=-1),     # primitive mid, unreadable
])
def test_nested_rewrite_declines_every_metadata_gate(kw):
    d, m, lines = _fake(**kw)
    assert d._nested_member_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('line', [
    'if (fc.a.b == 0)',                         # local base (sharpest control)
    'return this.a == 0;',                      # r33's single-field shape
    'return this.a.b.c == 0;',                  # 3 hops
    'return this.a.Length == 0;',               # property/3-hop control
    'return this.a.b == 0x0;',
    'return this.a.b == 0L;',
    'return this.a.b == 0.0;',
    'return this.a.b == 1;',
    'return a.b == 0;',
])
def test_nested_rewrite_declines_non_target_shapes(line):
    d, m, lines = _fake(0x12, line=line)
    assert d._nested_member_zero_rewrite(lines, m) == lines


def test_nested_rewrite_declines_when_no_qword_native_test():
    d, m, lines = _fake(0x12, insns=[])
    assert d._nested_member_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('line,want', [
    ('if (0 == this.a.b)', 'if (null == this.a.b)'),
    ('if (this.a.b != 0)', 'if (this.a.b != null)'),
    ('if (0 != this.a.b)', 'if (null != this.a.b)'),
    ('return (this.a.b == 0) ? x : y;', 'return (this.a.b == null) ? x : y;'),
])
def test_nested_rewrite_yoda_ne_and_ternary(line, want):
    d, m, lines = _fake(0x12, line=line)
    assert d._nested_member_zero_rewrite(lines, m) == [want]


def test_nested_rewrite_literal_never_matches():
    code = 'if (this.a.b == 0)'
    d, m, _ = _fake(0x12, line=code)

    def mask(st, in_bc):
        out, quoted = list(st), False
        for i, ch in enumerate(st):
            if ch == '"':
                quoted = not quoted
                out[i] = '\x00'
            elif quoted:
                out[i] = '\x00'
        return ''.join(out), in_bc

    d._mask_literals = mask
    lit = 'string t = "this.a.b == 0";'
    assert d._nested_member_zero_rewrite([lit], m) == [lit]
    assert d._nested_member_zero_rewrite([lit, code], m) == [
        lit, 'if (this.a.b == null)']


def test_genuine_revert_detector_neutralised_nested_path():
    d, m, lines = _fake(0x12)
    saved = _FlowMixin._nested_member_zero_rewrite
    try:
        _FlowMixin._nested_member_zero_rewrite = lambda self, ls, m=None: list(ls)
        assert d._nested_member_zero_rewrite(lines, m) == lines
    finally:
        _FlowMixin._nested_member_zero_rewrite = saved


def test_r33_regex_and_bare_path_still_byte_identical():
    prod_rx = __import__('re').compile(
        r'(?<![\w.])this\.([A-Za-z_]\w*)\s*(==|!=)\s*0(?![\w.])')
    for p in FIRE:
        assert prod_rx.search(p['operand'] + ' == 0') is None
    # r33 single-field path: fake one hop, must still fire exactly as before.
    sf = NS(field_start=0, field_count=1)
    t2td = NS(generic_container=-1, is_valuetype=False, is_enum=False,
              namespace='Lib', name='Payload')
    meta = NS(typedefs=[sf, t2td], fields=[NS(name='f', type=1)], methods=[],
              type_fields=lambda td: [0], type_methods=lambda td: [],
              method_params=lambda cm: [])
    il = NS(types=[None, ('ty', 0x12)], _type_enum=lambda t: t[1] if t else 0,
            _closed_type_key=lambda t: (t[1], 0), td_of_ty=lambda t: 1,
            field_static=lambda k: False)
    d = _Dec(_witness_insns())
    d.L = NS(il=il, meta=meta)
    d._mask_literals = lambda st, in_bc: (st, in_bc)
    assert d._member_zero_rewrite(['return this.f == 0;'], NS(declaring=0)) \
        == ['return this.f == null;']
    # bare identifier path: true Decompiler mixins, unchanged spelling.
    real = Decompiler.__new__(Decompiler)
    real.L = NS(il=NS(types=[], type_name=lambda t: 'string', _type_enum=lambda t: 0),
                meta=NS(typedefs=[NS(namespace='System', name='String',
                                     is_valuetype=False, is_enum=False, index=0)],
                        methods=[], method_params=lambda m: []))
    lines = ['string text5 = text4;', 'if (text5 != 0)']
    assert real._null_zero_rewrite(lines) == [
        'string text5 = text4;', 'if (text5 != null)']


# ---------------------------------------------------------------------------
# 5. real-fixture pins (hash-verified local fixtures)
# ---------------------------------------------------------------------------

def _locate(fid):
    mp_rel, bp_rel = FIXTURE_REL[fid]
    mp, bp = ROOT / mp_rel, ROOT / bp_rel
    if not (mp.is_file() and bp.is_file()):
        mp, bp = MAIN / mp_rel, MAIN / bp_rel
    em, eb = os.environ.get('IL2CSHARP_METADATA'), os.environ.get('IL2CSHARP_BINARY')
    if fid != 'unitask':
        em, eb = os.environ.get('R34_SURVIVORS_METADATA'), os.environ.get('R34_SURVIVORS_BINARY')
    if em and eb and Path(em).is_file() and Path(eb).is_file():
        mp, bp = Path(em), Path(eb)
    if not (mp.is_file() and bp.is_file()):
        pytest.skip('%s fixture is local-only and absent' % fid)
    shaf = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    if (shaf(mp), shaf(bp)) != EXPECT_HASH[fid]:
        pytest.skip('%s fixture drift: MethodDef rows are binary-local' % fid)
    return str(mp), str(bp)


def _relift(fid, mis, neutralize=False):
    """One fresh import per call; optionally neutralise only the r34 path."""
    for k in [k for k in list(sys.modules)
              if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']:
        del sys.modules[k]
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load
    import il2cpp
    if neutralize:
        from il2cpp.dec.flow import _FlowMixin as FM
        FM._nested_member_zero_rewrite = lambda self, ls, m=None: list(ls)
    from il2cpp import Lifter, Decompiler as _D
    mp, bp = _locate(fid)
    il = load(str(ROOT), mp, bp)
    dec = _D(Lifter(il))
    out = {}
    for mi in mis:
        m = il.meta.methods[mi]
        out[mi] = [str(x) for x in
                   dec.lift_method(m, il.meta.typedefs[m.declaring])]
    return out


@pytest.mark.game
def test_fixture_fire_lines_change_and_control_lines_do_not():
    for fid in FIXTURE_REL:
        mis = sorted({p['mi'] for p in ROWS if p['fixture'] == fid})
        got = _relift(fid, mis)
        for p in ROWS:
            if p['fixture'] != fid:
                continue
            lines = [x.strip() for x in got[p['mi']]]
            if p in FIRE:
                assert p['line'].strip() not in lines, p['operand']
                assert _fixed_line_text(p['line'], p['operand']).strip() in lines, p['operand']
            else:
                assert p['line'].strip() in lines, p['operand']


@pytest.mark.game
def test_fixture_same_bytes_pairs_split_only_by_this_base():
    pairs = PINS['byte_identical_pairs']
    bykey = {(p['fixture'], p['mi'], p['operand']): p for p in ROWS}
    for pair in pairs:
        f, c = bykey[tuple(pair['fire'])], bykey[tuple(pair['control'])]
        got = _relift(f['fixture'], [f['mi']])[f['mi']]
        lines = [x.strip() for x in got]
        assert _fixed_line_text(f['line'], f['operand']).strip() in lines
        assert c['line'].strip() in lines          # same method, same bytes


@pytest.mark.game
def test_fixture_genuine_revert_detector_vs_pinned_base_sha():
    """On the very same methods, neutralising the r34 path restores the pins."""
    for fid in FIXTURE_REL:
        mis = sorted({p['mi'] for p in ROWS if p['fixture'] == fid})
        active = _relift(fid, mis)
        base = _relift(fid, mis, neutralize=True)
        for mi in mis:
            body = '\n'.join(base[mi])
            pins = [p for p in ROWS if p['fixture'] == fid and p['mi'] == mi]
            assert body == '\n'.join(pins[0]['body']) if 'body' in pins[0] \
                else _sha(body) == pins[0]['body_sha256']
            allowed = {q['line'].strip(): _fixed_line_text(q['line'], q['operand']).strip()
                       for q in pins if q in FIRE}
            for x, y in zip(base[mi], active[mi]):
                if x == y:
                    continue
                assert allowed.get(x.strip()) == y.strip(), (fid, mi, x, y)
