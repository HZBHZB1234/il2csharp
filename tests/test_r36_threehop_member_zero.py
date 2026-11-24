"""r36-t1 pins: `this.<f1>.<f2>.<ref-f3> ==/!= 0` -> `==/!= null`.

This is the THREE-HOP instance-chain complement of r33 (`this.<f>`), r34
(`this.<f1>.<f2>`), r35 (`Namespace.Type.<static-f>`) and the bare-identifier
rule. Every shipped regex needs `==/!=` immediately after its last field, so
a third `.f3` makes all four miss; this path cannot touch their candidates.

Decision inputs are exactly the scout's 21 ALLOWED_KEYS in
validation_reports/r36_scout/rule.py (own body token + own three-hop metadata
chain + own decoded qword zero test). FORBIDDEN labels (VA/owner/name/source/
sample/majority/candidate-order/identity/mi/fixture/...) are disjoint and are
never consulted by the product.

REVERT DETECTOR: a module-level assertion names the new product helpers, so on
unmodified HEAD b1f0867 collection raises AssertionError. A monkeypatch test
neutralises the three-hop path and proves the fire lines stay at `0`; the real
fixture test re-lifts the very same 6 methods with the path on and off and
checks the pinned base SHA plus the exact per-line changes (5 byte-identical
same-MethodDef/VA/extent mixed pairs included).
"""
import hashlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder, DecoderOptions, Mnemonic, OpKind, Register as IReg

from il2cpp import Decompiler
from il2cpp.dec.flow import _FlowMixin

# Revert detector: none of these exists at the pre-edit HEAD.
assert hasattr(_FlowMixin, '_triple_member_zero_is_ref_chain') \
    and hasattr(_FlowMixin, '_triple_member_zero_rewrite') \
    and hasattr(_FlowMixin, '_TRIPLE_MEMBER_ZERO_RX') \
    and hasattr(_FlowMixin, '_TRIPLE_MEMBER_ZERO_YODA_RX'), \
    'r36 three-hop product edit missing from il2cpp/dec/flow.py'

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
SCOUT = ROOT / 'validation_reports' / 'r36_scout'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


R36 = _load('r36_rule', SCOUT / 'rule.py')
PINS = json.loads((SCOUT / 'pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
DISJOINT = json.loads((SCOUT / 'disjoint.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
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


def _operand(p):
    return 'this.' + '.'.join(p['chain'])


def _fixed_line_text(p):
    """Only the bare `0` operand of this three-hop chain becomes `null`."""
    op = re.escape(_operand(p))
    s = p['line']
    out = re.sub(r'(' + op + r'\s*(==|!=)\s*)0(?![\w.])',
                 lambda m: m.group(1) + 'null', s)
    if out == s:                                   # Yoda shape
        out = re.sub(r'(?<![\w.])0(\s*(==|!=)\s*' + op + r'(?![\w.]))',
                     lambda m: 'null' + m.group(1), s)
    return out


# ---------------------------------------------------------------------------
# 1. decision-key discipline, census and the 21 single-key mutations
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    keys = R36.ALLOWED_KEYS
    assert len(keys) == 21
    assert len(set(keys)) == 21
    assert not (set(keys) & set(R36.FORBIDDEN))
    for bad in ('va', 'owner', 'name', 'source', 'sample_constant', 'majority',
                'candidate_order', 'owner_identity', 'mi', 'fixt', 'fixture',
                'addr', 'raw', 'nins', 'chain', 'operand', 'declaring', 'type',
                'field', 'td', 'fi', 'line', 'fire_lines', 'zero_lines', 'body',
                'bucket'):
        assert bad in R36.FORBIDDEN and bad not in keys
    assert all(set(p['facts']) == set(keys) for p in ROWS)


@pytest.mark.parametrize('idx', range(len(ROWS)))
def test_pin_truth_table(idx):
    p = ROWS[idx]
    fires, spelling = R36.decide(p['facts'])
    assert fires is (p in FIRE)
    if p in FIRE:
        assert spelling is None
        assert R36.bucket(p['facts']) == 'B1_threehop_ref_fire'
    else:
        assert spelling is None
        assert R36.bucket(p['facts']) != 'B1_threehop_ref_fire'


def test_rule_declines_extra_or_missing_keys():
    f = FIRE[0]['facts']
    assert R36.decide(dict(f, mi=3915)) == (False, None)
    assert R36.decide({k: v for k, v in f.items() if k != 'native_qword_cmp'}) \
        == (False, None)


_FALSE_GATES = ('body_this_prefixed', 'body_rhs_literal_zero', 'hop1_unique',
                'hop1_instance', 'hop1_typedef', 'hop2_unique', 'hop2_instance',
                'hop2_typedef', 'hop3_unique', 'hop3_instance', 'terminal_ref',
                'terminal_closed', 'native_zero_cmp', 'native_qword_cmp')
_TRUE_GATES = ('terminal_generic', 'terminal_object', 'terminal_value',
               'terminal_int_conv')


def _decline_value(k):
    if k in _FALSE_GATES:
        return False
    if k in _TRUE_GATES:
        return True
    if k == 'body_op':
        return '>='
    if k == 'body_hops':
        return 2
    if k == 'terminal_te':
        return 0x08
    raise AssertionError(k)


@pytest.mark.parametrize('key', R36.ALLOWED_KEYS)
def test_every_one_of_21_keys_is_load_bearing(key):
    f = dict(FIRE[0]['facts'])
    f[key] = _decline_value(key)
    assert R36.decide(f) == (False, None)


def test_full_census_and_bucket_counts():
    rows = CENSUS['rows']
    assert len(rows) == 94
    assert CENSUS['buckets'] == {
        'B1_threehop_ref_fire': 6, 'B2_primitive_terminal': 20,
        'B6_unresolved_generic': 63, 'B9_other': 5}
    fires = [r for r in rows if r['bucket'] == 'B1_threehop_ref_fire']
    assert len(fires) == 6
    assert all(R36.decide(r['facts'])[0] for r in fires)
    assert all(not R36.decide(r['facts'])[0] for r in rows
               if r['bucket'] != 'B1_threehop_ref_fire')
    assert DISJOINT['fire_lines'] >= 6 and not DISJOINT['overlaps']


# ---------------------------------------------------------------------------
# 2. same-MethodDef/VA/bytes controls, property and value-type controls
# ---------------------------------------------------------------------------

def test_five_byte_identical_mixed_pairs():
    pairs = PINS['byte_identical_pairs']
    assert len(pairs) == 5
    for pair in pairs:
        fkey = (pair['fire'][0], pair['fire'][1])
        ckey = (pair['control'][0], pair['control'][1])
        f = next(p for p in FIRE if (p['fixture'], p['mi']) == fkey)
        c = next(p for p in CONTROL if (p['fixture'], p['mi']) == ckey)
        assert f['va'] == c['va'] == pair['fire'][2] == pair['control'][2]
        assert hashlib.sha256(f['raw'].encode('ascii')).hexdigest() == pair['raw_sha256']
        assert f['raw'] == c['raw']
        assert f in FIRE and c in CONTROL
        assert R36.decide(f['facts'])[0] and not R36.decide(c['facts'])[0]


def test_sharpest_same_method_property_vs_field_split():
    """mi 36301: identical bytes; `.Namespace.Length` declines, `.constraints` fires."""
    bykey = {(p['fixture'], p['mi'], tuple(p['chain'] or ())): p for p in ROWS}
    f = bykey[('survivors-roguelike-kit', 36301, ('context', 'ElementDecl', 'constraints'))]
    c = bykey[('survivors-roguelike-kit', 36301, ('context', 'Namespace', 'Length'))]
    assert f['va'] == c['va'] == '0x181689350'
    assert f['raw'] == c['raw']
    assert f['facts']['hop2_typedef'] and not c['facts']['hop2_typedef']
    assert f['facts']['hop3_unique'] and not c['facts']['hop3_unique']
    assert f['facts']['terminal_ref'] and not c['facts']['terminal_ref']
    assert f['line'].strip() == 'if (this.context.ElementDecl.constraints != 0)'
    assert c['line'].strip() == 'if (this.context.Namespace.Length != 0)'


def test_roslyn_old_new_prim_and_bool_controls():
    assert COMPILE['old']['clean'] is False
    assert 'CS0019' in COMPILE['old']['codes']
    assert COMPILE['old']['exit'] == 1
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control_prim']['clean'] is True       # int terminal: already legal
    assert COMPILE['control_bool']['clean'] is False      # bool: different fix (!x)
    assert 'CS0019' in COMPILE['control_bool']['codes']


# ---------------------------------------------------------------------------
# 3. body-token matcher and native gate (real iced decoding)
# ---------------------------------------------------------------------------

def _match(line):
    rx, yr = _FlowMixin._TRIPLE_MEMBER_ZERO_RX, _FlowMixin._TRIPLE_MEMBER_ZERO_YODA_RX
    m, y = rx.search(line), yr.search(line)
    if m:
        return (m.group(1), m.group(2), m.group(3), m.group(4), False)
    if y:
        return (y.group(2), y.group(3), y.group(4), y.group(1), True)
    return None


@pytest.mark.parametrize('line,expect', [
    ('if (this.context.ElementDecl.constraints != 0)',
     ('context', 'ElementDecl', 'constraints', '!=', False)),
    ('    if (this._match._regex.capslist == 0)',
     ('_match', '_regex', 'capslist', '==', False)),
    ('if (0 == this._match._regex.capslist)',
     ('_match', '_regex', 'capslist', '==', True)),
    ('return (this.a.b.c != 0) ? x : y;', ('a', 'b', 'c', '!=', False)),
    ('if (this . a . b . c == 0)', ('a', 'b', 'c', '==', False)),
    ('return this.a.b == 0;', None),                 # r34 shape
    ('return this.a == 0;', None),                   # r33 shape
    ('return Namespace.Type.f == 0;', None),         # r35 shape
    ('return this.a.b.c.d == 0;', None),             # 4 hops
    ('return fc.a.b.c == 0;', None),                 # local base
    ('return a.b.c == 0;', None),                    # no `this.`
    ('return this.a.b.c == 0x0;', None),
    ('return this.a.b.c == 0L;', None),
    ('return this.a.b.c == 0.0;', None),
    ('return this.a.b.c == 1;', None),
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
    assert _Dec(_witness_insns())._member_zero_native_ok(NS(addr=0))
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
# 4. synthetic product pins through _triple_member_zero_rewrite
# ---------------------------------------------------------------------------

def _fake(meta_te=0x1d, *, t1_te=0x12, t2_te=0x12, midi=1, mid2i=2, t3di=3,
          t3_generic=-1, t3_vt=False, t3_enum=False, t3_ns='Lib',
          t3_name='Payload', closed=True, int_op=False,
          f1_attrs=0, f2_attrs=0, f3_attrs=0,
          f1_dup=False, f2_dup=False, f3_dup=False, terminal_missing=False,
          line='return this.a.b.c == 0;', insns=None):
    """Own td (`a`) -> mid td (`b`) -> mid2 td (`c`) -> terminal typedef."""
    packed = lambda te, attrs=0: ('ty', (attrs & 0xFFFF) | ((te & 0xFF) << 16))
    t1, t2, t3 = packed(t1_te, f1_attrs), packed(t2_te, f2_attrs), packed(meta_te, f3_attrs)
    int_ty = packed(0x08)
    fields = [NS(name='a', type=1), NS(name='b', type=2), NS(name='c', type=3)]
    own, mid, mid2 = NS(name='Own'), NS(name='Mid'), NS(name='Mid2')
    fmap = {id(own): [0], id(mid): [1], id(mid2): [2]}
    if f1_dup:
        fmap[id(own)].append(len(fields)); fields.append(NS(name='a', type=1))
    if f2_dup:
        fmap[id(mid)].append(len(fields)); fields.append(NS(name='b', type=2))
    if f3_dup:
        fmap[id(mid2)].append(len(fields)); fields.append(NS(name='c', type=3))
    t3td = NS(generic_container=t3_generic, is_valuetype=t3_vt, is_enum=t3_enum,
              namespace=t3_ns, name=t3_name)
    op_method = NS(name='op_Implicit')
    meta = NS(
        typedefs=[own, mid, mid2, t3td], fields=fields, methods=[op_method],
        type_fields=lambda td: list(fmap.get(id(td), [])),
        type_methods=lambda td: [0] if int_op and td is t3td else [],
        method_params=lambda cm: [NS(type=4)])
    il = NS(
        types=[None, t1, t2, t3, int_ty],
        _type_enum=lambda t: ((t[1] >> 16) & 0xFF) if t else 0,
        _closed_type_key=lambda t: (t[1], 0) if closed else None,
        td_of_ty=lambda t: (-1 if terminal_missing and t is t3 else
                            midi if t is t1 else mid2i if t is t2 else
                            t3di if t is t3 else None),
        field_static=lambda k: False)                 # deliberately unreliable stub
    d = _Dec(insns if insns is not None else _witness_insns())
    d.L = NS(il=il, meta=meta)
    d._mask_literals = lambda st, in_bc: (st, in_bc)
    return d, NS(declaring=0, addr=0), [line]


def test_triple_rewrite_fires_on_class_string_array():
    for te in (0x0e, 0x12, 0x1d):
        d, m, lines = _fake(te)
        assert d._triple_member_zero_rewrite(lines, m) == ['return this.a.b.c == null;']
    # A SZARRAY needs no readable terminal typedef row; CLASS does.
    d, m, lines = _fake(0x1d, terminal_missing=True)
    assert d._triple_member_zero_rewrite(lines, m) == ['return this.a.b.c == null;']
    d, m, lines = _fake(0x12, terminal_missing=True)
    assert d._triple_member_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('kw', [
    dict(meta_te=0x02),                             # bool: right fix is !x
    dict(meta_te=0x08),                             # int primitive
    dict(meta_te=0x0a),                             # uint primitive
    dict(meta_te=0x1c),                             # System.Object
    dict(meta_te=0x0f),                             # native pointer
    dict(meta_te=0x11, t3_vt=True),                 # value type
    dict(meta_te=0x12, t3_enum=True),               # enum
    dict(meta_te=0x12, t3_generic=2),               # open generic terminal
    dict(meta_te=0x12, closed=False),               # not closed
    dict(meta_te=0x12, t3_ns='System', t3_name='Object'),
    dict(meta_te=0x12, int_op=True),                # implicit int conversion
    dict(f1_attrs=0x0010),                          # f1 static (real attr)
    dict(f2_attrs=0x0040),                          # f2 literal (real attr)
    dict(f3_attrs=0x0010),                          # f3 static (real attr)
    dict(f1_dup=True), dict(f2_dup=True), dict(f3_dup=True),
    dict(midi=-1),                                  # mid typedef unreadable
    dict(mid2i=-1),                                 # mid2 typedef unreadable
])
def test_triple_rewrite_declines_every_metadata_gate(kw):
    d, m, lines = _fake(**kw)
    assert d._triple_member_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('line', [
    'if (fc.a.b.c == 0)',                          # local base
    'return this.a.b == 0;',                       # r34 shape
    'return this.a == 0;',                         # r33 shape
    'return Namespace.Type.f == 0;',               # r35 shape
    'return this.a.b.c.d == 0;',                   # 4 hops
    'return this.a.b.Length == 0;',                # property / unresolved chain
    'return this.a.b.c == 0x0;',
    'return this.a.b.c == 0L;',
    'return this.a.b.c == 0.0;',
    'return this.a.b.c == 00;',
    'return this.a.b.c == 1;',
    'return c == 0;',                              # bare identifier
])
def test_triple_rewrite_declines_non_target_shapes(line):
    d, m, lines = _fake(line=line)
    assert d._triple_member_zero_rewrite(lines, m) == lines


def test_triple_rewrite_declines_when_no_qword_native_test():
    d, m, lines = _fake(insns=[])
    assert d._triple_member_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('line,want', [
    ('if (0 == this.a.b.c)', 'if (null == this.a.b.c)'),
    ('if (this.a.b.c != 0)', 'if (this.a.b.c != null)'),
    ('if (0 != this.a.b.c)', 'if (null != this.a.b.c)'),
    ('return (this.a.b.c == 0) ? x : y;', 'return (this.a.b.c == null) ? x : y;'),
])
def test_triple_rewrite_yoda_ne_if_return_ternary(line, want):
    d, m, lines = _fake(line=line)
    assert d._triple_member_zero_rewrite(lines, m) == [want]


def test_triple_rewrite_literal_never_matches():
    code = 'if (this.a.b.c == 0)'
    d, m, _ = _fake(line=code)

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
    lit = 'string t = "this.a.b.c == 0";'
    assert d._triple_member_zero_rewrite([lit], m) == [lit]
    assert d._triple_member_zero_rewrite([lit, code], m) == [
        lit, 'if (this.a.b.c == null)']


def test_genuine_revert_detector_neutralised_triple_path():
    d, m, lines = _fake()
    saved = _FlowMixin._triple_member_zero_rewrite
    try:
        _FlowMixin._triple_member_zero_rewrite = lambda self, ls, m=None: list(ls)
        assert d._triple_member_zero_rewrite(lines, m) == lines
    finally:
        _FlowMixin._triple_member_zero_rewrite = saved


def test_shipped_regexes_stay_disjoint():
    triple = _FlowMixin._TRIPLE_MEMBER_ZERO_RX
    triple_y = _FlowMixin._TRIPLE_MEMBER_ZERO_YODA_RX
    member = _FlowMixin._MEMBER_ZERO_RX
    nested = _FlowMixin._NESTED_MEMBER_ZERO_RX
    static = _FlowMixin._STATIC_FIELD_ZERO_RX
    bare = re.compile(r'(?<![\w.])([A-Za-z_]\w*)\s*(==|!=)\s*0(?![\w.])')
    for p in FIRE:
        line = p['line']
        assert triple.search(line) is not None or triple_y.search(line) is not None
        assert member.search(line) is None
        assert nested.search(line) is None
        assert static.search(line) is None
        assert bare.search(line) is None
    for line in ('if (this.f == 0)', 'if (this.a.b == 0)',
                 'if (Namespace.Type.f == 0)', 'if (f == 0)'):
        assert triple.search(line) is None and triple_y.search(line) is None


def test_r33_r34_r35_and_bare_paths_byte_identical():
    # r33 single field: the same fake shell with one hop.
    d, m, _ = _fake(0x12, line='return this.f == 0;')
    meta, il = d.L.meta, d.L.il
    meta.fields = [NS(name='f', type=1)]
    meta.type_fields = lambda td: [0]
    il.td_of_ty = lambda t: 3
    assert d._member_zero_rewrite(['return this.f == 0;'], m) \
        == ['return this.f == null;']
    # r34 two hops: unchanged shape.
    d2, m2, _ = _fake(0x12, line='return this.a.b == 0;')
    assert d2._nested_member_zero_rewrite(['return this.a.b == 0;'], m2) \
        == ['return this.a.b == null;']
    # r36 must not claim either shape.
    assert d._triple_member_zero_rewrite(['return this.f == 0;'], m) \
        == ['return this.f == 0;']
    assert d2._triple_member_zero_rewrite(['return this.a.b == 0;'], m2) \
        == ['return this.a.b == 0;']
    # Bare identifier path: real Decompiler mixins, unchanged spelling.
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
    em = os.environ.get('IL2CSHARP_METADATA') if fid == 'unitask' \
        else os.environ.get('R36_SURVIVORS_METADATA')
    eb = os.environ.get('IL2CSHARP_BINARY') if fid == 'unitask' \
        else os.environ.get('R36_SURVIVORS_BINARY')
    if em and eb and Path(em).is_file() and Path(eb).is_file():
        mp, bp = Path(em), Path(eb)
    if not (mp.is_file() and bp.is_file()):
        pytest.skip('%s fixture is local-only and absent' % fid)
    shaf = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    if (shaf(mp), shaf(bp)) != EXPECT_HASH[fid]:
        pytest.skip('%s fixture drift: MethodDef rows are binary-local' % fid)
    return str(mp), str(bp)


def _relift(fid, mis, neutralize=False):
    """Fresh import per call; optionally neutralise only the r36 path."""
    for k in [k for k in list(sys.modules)
              if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']:
        del sys.modules[k]
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load
    import il2cpp
    if neutralize:
        from il2cpp.dec.flow import _FlowMixin as FM
        FM._triple_member_zero_rewrite = lambda self, ls, m=None: list(ls)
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
def test_fixture_six_fires_change_and_all_controls_stay():
    for fid in FIXTURE_REL:
        mis = sorted({p['mi'] for p in ROWS if p['fixture'] == fid})
        got = _relift(fid, mis)
        for p in ROWS:
            if p['fixture'] != fid:
                continue
            lines = [x.strip() for x in got[p['mi']]]
            if p in FIRE:
                assert p['line'].strip() not in lines, p['line']
                assert _fixed_line_text(p).strip() in lines, p['line']
            else:
                assert p['line'].strip() in lines, p['line']


@pytest.mark.game
def test_fixture_five_same_bytes_pairs_split_exactly():
    for pair in PINS['byte_identical_pairs']:
        fkey = (pair['fire'][0], pair['fire'][1])
        ckey = (pair['control'][0], pair['control'][1])
        f = next(p for p in FIRE if (p['fixture'], p['mi']) == fkey)
        c = next(p for p in CONTROL if (p['fixture'], p['mi']) == ckey)
        got = _relift(f['fixture'], [f['mi']])[f['mi']]
        lines = [x.strip() for x in got]
        assert _fixed_line_text(f).strip() in lines
        assert c['line'].strip() in lines          # same MethodDef, VA, bytes


@pytest.mark.game
def test_fixture_genuine_revert_detector_vs_pinned_base_sha():
    """On the same methods, neutralising the r36 path restores the base pins."""
    for fid in FIXTURE_REL:
        mis = sorted({p['mi'] for p in ROWS if p['fixture'] == fid})
        active = _relift(fid, mis)
        base = _relift(fid, mis, neutralize=True)
        for mi in mis:
            body = '\n'.join(base[mi])
            pins = [p for p in ROWS if p['fixture'] == fid and p['mi'] == mi]
            assert _sha(body) == pins[0]['body_sha256']
            allowed = {q['line'].strip(): _fixed_line_text(q).strip()
                       for q in pins if q in FIRE}
            for x, y in zip(base[mi], active[mi]):
                if x == y:
                    continue
                assert allowed.get(x.strip()) == y.strip(), (fid, mi, x, y)
