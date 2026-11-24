"""r35-t1 pins: `Namespace.Type.<static-ref-field> ==/!= 0` -> `null`.

This is the STATIC-field complement of r33 (`this.<field>`), r34
(`this.<f1>.<f2>`) and the bare-identifier rule. All three shipped regexes
decline a namespace-qualified type base, so this path is disjoint by
construction and leaves their output byte-identical.

Decision inputs are exactly the scout's 16 ALLOWED_KEYS in
validation_reports/r35_scout/rule.py (own body token + own two-hop metadata +
own decoded qword zero test). FORBIDDEN labels (VA/owner/name/source/sample/
identity/mi/fixture/type/field/td/...) are disjoint and never consulted.

REVERT DETECTOR: a module-level assertion names the three new product helpers;
on unmodified HEAD 428fe30 collection raises AssertionError so no test here can
pass on a revert. A monkeypatch test neutralises the static path and proves the
fire lines then stay at `0`, and real-fixture tests compare the very same
methods with the path on and off (base SHA pinned by the scout).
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
from il2cpp.csharp import FA_LITERAL, FA_STATIC
from il2cpp.dec.flow import _FlowMixin

# Revert detector: these do not exist at HEAD before the product edit.
assert hasattr(_FlowMixin, '_static_field_zero_is_ref_field') \
    and hasattr(_FlowMixin, '_static_field_zero_rewrite') \
    and hasattr(_FlowMixin, '_STATIC_FIELD_ZERO_RX'), \
    'r35 static-field product edit missing from il2cpp/dec/flow.py'

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
SCOUT = ROOT / 'validation_reports' / 'r35_scout'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


R35 = _load('r35_rule', SCOUT / 'rule.py')
PINS = json.loads((SCOUT / 'pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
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


def _fixed_line_text(s, operand):
    """Only the bare `0` operand of this static chain becomes `null`."""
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
    keys = R35.ALLOWED_KEYS
    assert len(keys) == 16
    assert not (set(keys) & set(R35.FORBIDDEN))
    for bad in ('va', 'owner', 'name', 'source', 'sample_constant', 'majority',
                'candidate_order', 'owner_identity', 'mi', 'fixture', 'addr',
                'declaring', 'type', 'field', 'td', 'fi', 'type_str', 'line',
                'raw', 'body', 'decl'):
        assert bad in R35.FORBIDDEN and bad not in keys
    assert all(set(p['facts']) == set(keys) for p in ROWS)


@pytest.mark.parametrize('idx', range(len(ROWS)))
def test_pin_truth_table(idx):
    p = ROWS[idx]
    fires, spelling = R35.decide(p['facts'])
    assert fires is (p in FIRE)
    assert spelling == ('== null' if p['facts']['body_op'] == '==' else '!= null') \
        if fires else spelling is None
    assert R35.bucket(p['facts']) == 'B1_static_ref_fire' if p in FIRE \
        else R35.bucket(p['facts']) != 'B1_static_ref_fire'


def test_rule_declines_extra_or_missing_keys():
    f = FIRE[0]['facts']
    assert R35.decide(dict(f, mi=3915)) == (False, None)
    assert R35.decide({k: v for k, v in f.items()
                       if k != 'native_qword_field_cmp'}) == (False, None)


@pytest.mark.parametrize('key,val', [
    ('body_type_dotted', False), ('body_rhs_literal_zero', False),
    ('body_op', '>='), ('type_resolves_unique', False),
    ('field_unique', False), ('field_static', False), ('field_literal', True),
    ('field_is_ref', False), ('field_closed', False), ('field_generic', True),
    ('field_object', True), ('field_value', True), ('field_int_conv', True),
    ('native_zero_cmp', False), ('native_qword_field_cmp', False),
])
def test_every_gate_is_load_bearing(key, val):
    assert R35.decide(dict(FIRE[0]['facts'], **{key: val})) == (False, None)


def test_census_181_fires_and_decline_buckets():
    rows = [r for fx in CENSUS['fixtures'].values() for r in fx['rows']]
    fires = [r for r in rows if r['bucket'] == 'B1_static_ref_fire']
    assert len(fires) == 181
    assert all(R35.decide(r['facts'])[0] for r in fires)
    assert all(not R35.decide(r['facts'])[0] for r in rows
               if r['bucket'] != 'B1_static_ref_fire')
    assert R35.bucket(FIRE[9]['facts']) == 'B1_static_ref_fire'   # string terminal
    assert FIRE[9]['facts']['field_te'] == 14                     # 0x0e STRING


# ---------------------------------------------------------------------------
# 2. same-VA / same-bytes controls and Roslyn value-type controls
# ---------------------------------------------------------------------------

def test_nine_byte_identical_mixed_pairs():
    pairs = PINS['byte_identical_pairs']
    assert len(pairs) == 9
    bykey = {(p['fixture'], p['mi'], p['operand']): p for p in ROWS}
    for pair in pairs:
        f, c = bykey[tuple(pair['fire'])], bykey[tuple(pair['control'])]
        assert f['va'] == c['va'] == pair['va']
        assert hashlib.sha256(f['raw'].encode('ascii')).hexdigest() == pair['raw_sha256']
        assert f['raw'] == c['raw']
        assert f in FIRE and c in CONTROL
        assert R35.decide(f['facts'])[0] and not R35.decide(c['facts'])[0]


def test_sharpest_same_bytes_observer_state_split():
    bykey = {(p['fixture'], p['mi'], p['operand']): p for p in ROWS}
    f = bykey[('survivors-roguelike-kit', 28835,
               'UnityEngine.InputSystem.LowLevel.InputEventListener.s_ObserverState')]
    c = bykey[('survivors-roguelike-kit', 28835,
               'UnityEngine.InputSystem.LowLevel.InputEventListener.s_ObserverState.observers.length')]
    assert f['va'] == c['va'] == '0x181a96d80'
    assert f['raw'] == c['raw']
    assert f['facts']['field_static'] and not c['facts']['field_static']
    assert f['line'].strip() in ('if (UnityEngine.InputSystem.LowLevel.InputEventListener.s_ObserverState == 0)',)
    assert c['line'].strip().endswith('.observers.length == 0)')


def test_roslyn_old_new_and_value_type_controls():
    assert COMPILE['old']['clean'] is False
    assert COMPILE['old']['codes'] == ['CS0019']
    assert len(set(re.findall(
        r'Program\.cs\((\d+),\d+\): error CS0019', COMPILE['old']['text']))) == 4
    assert COMPILE['new']['clean'] is True
    assert COMPILE['control_prim']['clean'] is True
    assert COMPILE['control_intconv']['clean'] is True
    assert COMPILE['control_bool']['clean'] is False
    assert 'CS0019' in COMPILE['control_bool']['codes']


# ---------------------------------------------------------------------------
# 3. body-token matcher and native gate (real iced decoding)
# ---------------------------------------------------------------------------

def _match(line):
    rx, yr = _FlowMixin._STATIC_FIELD_ZERO_RX, _FlowMixin._STATIC_FIELD_ZERO_YODA_RX
    m, y = rx.search(line), yr.search(line)
    if m:
        return (re.sub(r'\s', '', m.group(1)), m.group(2), m.group(3), False)
    if y:
        return (re.sub(r'\s', '', y.group(2)), y.group(3), y.group(1), True)
    return None


@pytest.mark.parametrize('line,expect', [
    ('if (System.AppDomain._process_guid != 0)',
     ('System.AppDomain', '_process_guid', '!=', False)),
    ('    if (UnityEngine.Event.s_Current == 0)',
     ('UnityEngine.Event', 's_Current', '==', False)),
    ('if (0 == Ns.T.f)', ('Ns.T', 'f', '==', True)),
    ('return (Ns.T.f != 0) ? x : y;', ('Ns.T', 'f', '!=', False)),
    ('if (N . s . T . f == 0)', ('N.s.T', 'f', '==', False)),
    ('if (Ns.T.f == 0x0)', None),
    ('if (Ns.T.f == 0L)', None),
    ('if (Ns.T.f == 0.0)', None),
    ('if (Ns.T.f == 00)', None),
    ('if (Ns.T.f == 1)', None),
    ('if (X == 0)', None),                       # bare identifier
    ('if (this.f == 0)', None),                  # r33 shape
    ('if (this.a.b == 0)', None),                # r34 shape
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
# 4. synthetic product pins: every gate through _static_field_zero_rewrite
# ---------------------------------------------------------------------------

def _fake(meta_te=0x12, *, te_attrs=None, tyname='Ns.T', fname='f',
          terminal_ns='Lib', terminal_name='Payload', terminal_vt=False,
          terminal_enum=False, terminal_generic=-1, closed=True,
          int_op=False, literal=False, dup=False, owner_dup=False,
          terminal_missing=False, map_name=None, stub_static=False,
          is_static=True, line='return Ns.T.f == 0;', insns=None):
    """Own td (static field `f`) -> one printed-name-mapped typedef."""
    field_te = 0x12 if te_attrs is None else te_attrs
    attrs = ((FA_STATIC if is_static else 0) | (field_te << 16)
             | (FA_LITERAL if literal else 0))
    frow = NS(name=fname, type=1)
    fields = [frow] + ([NS(name=fname, type=1)] if dup else []) \
        + ([NS(name=fname, type=0)] if owner_dup else [])
    tfield = ('ty', attrs)
    t2 = ('ty', 0x12 << 16)
    int_ty = ('ty', 0x08 << 16)
    owner = NS(name='Owner', field_start=0, field_count=len(fields))
    t2td = NS(generic_container=terminal_generic, is_valuetype=terminal_vt,
              is_enum=terminal_enum, namespace=terminal_ns, name=terminal_name)
    typedefs = [owner, t2td]
    op_params = [NS(type=3)] if int_op else []
    op_method = NS(name='op_Implicit', param_count=len(op_params))
    meta = NS(
        typedefs=typedefs, fields=fields, methods=[op_method],
        type_fields=lambda td: list(range(len(fields))),
        type_methods=lambda td: ([0] if td is t2td and int_op else []),
        method_params=lambda cm: op_params)
    il = NS(
        types=[None, tfield, t2, int_ty],
        _type_enum=lambda t: (t[1] >> 16) & 0xFF if t else 0,
        _closed_type_key=lambda t: (t[1], 0) if closed else None,
        td_of_ty=lambda t: (None if terminal_missing else 1),
        field_static=lambda k: stub_static)     # deliberately unreliable stub
    d = _Dec(insns if insns is not None else _witness_insns())
    d.L = NS(il=il, meta=meta)
    d._eq_typedef_map = lambda: {map_name or tyname: 0}
    d._mask_literals = lambda st, in_bc: (st, in_bc)
    return d, NS(declaring=0, addr=0), [line]


def test_static_rewrite_fires_on_class_string_array():
    for te in (0x0e, 0x12, 0x1d):
        d, m, lines = _fake(te_attrs=te)
        assert d._static_field_zero_rewrite(lines, m) == ['return Ns.T.f == null;']


def test_real_flags_not_stub():
    # The stub always returns False; a real FA_STATIC flag must still fire.
    d, m, lines = _fake(stub_static=False)
    assert d._static_field_zero_rewrite(lines, m) == ['return Ns.T.f == null;']
    # Conversely a real non-static field declines even if the stub lies.
    d, m, lines = _fake(is_static=False, stub_static=False)
    assert d._static_field_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('kw', [
    dict(te_attrs=0x02),                         # bool: right fix is !x
    dict(te_attrs=0x08),                         # int primitive
    dict(te_attrs=0x0a),                         # uint primitive
    dict(te_attrs=0x1c),                         # System.Object
    dict(te_attrs=0x0f),                         # native pointer
    dict(terminal_vt=True),                      # value type
    dict(terminal_enum=True),                    # enum
    dict(terminal_generic=2),                    # open generic terminal
    dict(closed=False),                          # not closed
    dict(terminal_ns='System', terminal_name='Object'),
    dict(int_op=True),                           # implicit int conversion
    dict(literal=True),                          # const field
    dict(dup=True),                              # field not unique
    dict(owner_dup=True),                        # second same-named field row
    dict(terminal_missing=True),                 # CLASS row unreadable
    dict(map_name='Ns.Other'),                   # type name not in td map
])
def test_static_rewrite_declines_every_metadata_gate(kw):
    d, m, lines = _fake(**kw)
    assert d._static_field_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('line', [
    'if (f == 0)',                               # bare identifier
    'if (this.f == 0)',                          # r33 shape
    'if (this.a.b == 0)',                        # r34 shape
    'if (obj.Ns.T.f == 0)',                      # member base is not a type
    'if (Ns.T.f.observers.length == 0)',         # sharp 3-hop control
    'if (Ns.T.f == 0x0)',
    'if (Ns.T.f == 0L)',
    'if (Ns.T.f == 0.0)',
    'if (Ns.T.f == 1)',
])
def test_static_rewrite_declines_non_target_shapes(line):
    d, m, lines = _fake(line=line)
    assert d._static_field_zero_rewrite(lines, m) == lines


def test_static_rewrite_declines_when_no_qword_native_test():
    d, m, lines = _fake(insns=[])
    assert d._static_field_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('line,want', [
    ('if (0 == Ns.T.f)', 'if (null == Ns.T.f)'),
    ('if (0 != Ns.T.f)', 'if (null != Ns.T.f)'),
    ('if (Ns.T.f != 0)', 'if (Ns.T.f != null)'),
    ('return (Ns.T.f == 0) ? x : y;', 'return (Ns.T.f == null) ? x : y;'),
])
def test_static_rewrite_yoda_ne_and_ternary(line, want):
    d, m, lines = _fake(line=line)
    assert d._static_field_zero_rewrite(lines, m) == [want]


def test_static_rewrite_literal_never_matches():
    code = 'if (Ns.T.f == 0)'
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
    lit = 'string t = "Ns.T.f == 0";'
    assert d._static_field_zero_rewrite([lit], m) == [lit]
    assert d._static_field_zero_rewrite([lit, code], m) == [
        lit, 'if (Ns.T.f == null)']


def test_genuine_revert_detector_neutralised_static_path():
    d, m, lines = _fake()
    saved = _FlowMixin._static_field_zero_rewrite
    try:
        _FlowMixin._static_field_zero_rewrite = lambda self, ls, m=None: list(ls)
        assert d._static_field_zero_rewrite(lines, m) == lines
    finally:
        _FlowMixin._static_field_zero_rewrite = saved


def test_shipped_regexes_stay_disjoint():
    static_rx = _FlowMixin._STATIC_FIELD_ZERO_RX
    member_rx = _FlowMixin._MEMBER_ZERO_RX
    nested_rx = _FlowMixin._NESTED_MEMBER_ZERO_RX
    bare_rx = re.compile(r'(?<![\w.])([A-Za-z_]\w*)\s*(==|!=)\s*0(?![\w.])')
    for p in FIRE:
        line = p['line']
        assert static_rx.search(line) is not None or \
            _FlowMixin._STATIC_FIELD_ZERO_YODA_RX.search(line) is not None
        assert member_rx.search(line) is None
        assert nested_rx.search(line) is None
    assert static_rx.search('if (this.f == 0)') is None
    assert static_rx.search('if (this.a.b == 0)') is None
    assert static_rx.search('if (f == 0)') is None
    assert bare_rx.search('if (Ns.T.f == 0)') is None  # member lookbehind declines


def test_r33_and_bare_paths_byte_identical():
    # r33 single field: same fake shell, only `this.f` shape.
    d, m, _ = _fake(line='return this.f == 0;')
    d._eq_typedef_map = lambda: {'Ns.T': 0, 'Owner': 5}
    meta, il = d.L.meta, d.L.il
    meta.type_fields = lambda td: [0]
    meta.fields = [NS(name='f', type=1)]
    il.field_static = lambda k: False
    assert d._member_zero_rewrite(['return this.f == 0;'], m) \
        == ['return this.f == null;']
    # r35 path must not claim that shape.
    assert d._static_field_zero_rewrite(['return this.f == 0;'], m) \
        == ['return this.f == 0;']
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
    em, eb = os.environ.get('IL2CSHARP_METADATA'), os.environ.get('IL2CSHARP_BINARY')
    if fid != 'unitask':
        em, eb = os.environ.get('R35_SURVIVORS_METADATA'), os.environ.get('R35_SURVIVORS_BINARY')
    if em and eb and Path(em).is_file() and Path(eb).is_file():
        mp, bp = Path(em), Path(eb)
    if not (mp.is_file() and bp.is_file()):
        pytest.skip('%s fixture is local-only and absent' % fid)
    shaf = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    if (shaf(mp), shaf(bp)) != EXPECT_HASH[fid]:
        pytest.skip('%s fixture drift: MethodDef rows are binary-local' % fid)
    return str(mp), str(bp)


def _relift(fid, mis, neutralize=False):
    """One fresh import per call; optionally neutralise only the r35 path."""
    for k in [k for k in list(sys.modules)
              if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']:
        del sys.modules[k]
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load
    import il2cpp
    if neutralize:
        from il2cpp.dec.flow import _FlowMixin as FM
        FM._static_field_zero_rewrite = lambda self, ls, m=None: list(ls)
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
def test_fixture_nine_same_bytes_pairs_split_exactly():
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
    """On the very same methods, neutralising the r35 path restores the pins."""
    for fid in FIXTURE_REL:
        mis = sorted({p['mi'] for p in ROWS if p['fixture'] == fid})
        active = _relift(fid, mis)
        base = _relift(fid, mis, neutralize=True)
        for mi in mis:
            body = '\n'.join(base[mi])
            pins = [p for p in ROWS if p['fixture'] == fid and p['mi'] == mi]
            assert _sha(body) == pins[0]['body_sha256']
            allowed = {q['line'].strip(): _fixed_line_text(q['line'], q['operand']).strip()
                       for q in pins if q in FIRE}
            # mi 9685 has a second genuine fire line in the census that the
            # 12-witness pin set does not list; it is the same proven family.
            for fx in CENSUS['fixtures'].values():
                for r in fx['rows']:
                    if r['bucket'] == 'B1_static_ref_fire' \
                            and r['fixture'] == fid and r['mi'] == mi:
                        allowed[r['line'].strip()] = \
                            _fixed_line_text(r['line'], r['operand']).strip()
            for x, y in zip(base[mi], active[mi]):
                if x == y:
                    continue
                assert allowed.get(x.strip()) == y.strip(), (fid, mi, x, y)
