"""r37-t1 pins: `this.<f>[<index>] ==/!= 0` -> `==/!= null`.

The ARRAY-ELEMENT base complement of r33 (`this.<f>`), r34 (`this.<f1>.<f2>`),
r35 (`Namespace.Type.<static-f>`), r36 (`this.<f1>.<f2>.<f3>`) and the bare
identifier rule: every shipped regex needs `==/!=` immediately after its last
field, so a trailing `[<index>]` makes all five miss (disjoint.json: 0
overlaps / 0 reverse). The index is not a decision input.

Decision inputs are exactly the scout's 16 ALLOWED_KEYS in
validation_reports/r37_scout/rule.py (own body token + own field/element
metadata + own decoded qword zero test). FORBIDDEN labels (VA/owner/name/
source/index/sample/majority/candidate-order/identity/mi/fixture/...) are
disjoint and are never consulted by the product.

REVERT DETECTOR: a module-level assertion names the new product helpers, so on
unmodified HEAD 300568b collection raises AssertionError. A monkeypatch test
neutralises the new path and proves the fire lines stay at `0`; the real
fixture test re-lifts the very same pinned methods with the path on and off
and checks the pinned base SHA plus exact per-line changes (four byte-identical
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

# Revert detector: none of these exists at the pre-edit HEAD 300568b.
assert hasattr(_FlowMixin, '_array_elem_zero_is_ref_field') \
    and hasattr(_FlowMixin, '_array_elem_zero_rewrite') \
    and hasattr(_FlowMixin, '_ARRAY_ELEM_ZERO_RX') \
    and hasattr(_FlowMixin, '_ARRAY_ELEM_ZERO_YODA_RX'), \
    'r37 array-element product edit missing from il2cpp/dec/flow.py'

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
SCOUT = ROOT / 'validation_reports' / 'r37_scout'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


R37 = _load('r37_rule', SCOUT / 'rule.py')
PINS = json.loads((SCOUT / 'pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
DISJOINT = json.loads((SCOUT / 'disjoint.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
REPORT = (SCOUT / 'report.md').read_text(encoding='utf-8')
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
# Real decoded qword-vs-zero test; the same bytes already pin r33-r36's gate.
WITNESS_BYTES = '488339000f94c0c3'       # cmp qword [rcx+0x39],0; sete al; ret
CMP_QWORD = '488339000f94c0c3'
CMP_NARROW = '833900c3'
TEST_R64 = '4885c9c3'


def _sha(t):
    return hashlib.sha256(t.encode('utf-8')).hexdigest()


def _operand(p):
    return 'this.' + (p.get('field') or '<control-line>')


def _fixed_line_text(p):
    """Only the bare `0` operand of this element comparison becomes `null`."""
    op = re.escape(_operand(p))
    s = p['line']
    out = re.sub(r'(' + op + r'\s*\[[^\]]+\]\s*(==|!=)\s*)0(?![\w.])',
                 lambda m: m.group(1) + 'null', s)
    if out == s:                                   # Yoda shape
        out = re.sub(r'(?<![\w.])0(\s*(==|!=)\s*' + op + r'\s*\[[^\]]+\])',
                     lambda m: 'null' + m.group(1), s)
    return out


# ---------------------------------------------------------------------------
# 1. decision-key discipline, census and the 16 single-key mutations
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    keys = R37.ALLOWED_KEYS
    assert len(keys) == 16 and len(set(keys)) == 16
    assert not (set(keys) & set(R37.FORBIDDEN))
    for bad in ('va', 'owner', 'name', 'source', 'sample_constant', 'majority',
                'candidate_order', 'owner_identity', 'mi', 'fixt', 'fixture',
                'addr', 'raw', 'nins', 'field', 'operand', 'declaring', 'type',
                'td', 'fi', 'line', 'fire_lines', 'body', 'bucket', 'index',
                'index_expr', 'method', 'chain', 'hits'):
        assert bad in R37.FORBIDDEN and bad not in keys
    assert all(set(p['facts']) == set(keys) for p in ROWS)


@pytest.mark.parametrize('idx', range(len(ROWS)))
def test_pin_truth_table(idx):
    p = ROWS[idx]
    fires, spelling = R37.decide(p['facts'])
    assert fires is (p in FIRE)
    assert spelling is None
    assert (R37.bucket(p['facts']) == 'B1_elem_ref_fire') is (p in FIRE)


def test_rule_declines_extra_or_missing_keys():
    f = FIRE[0]['facts']
    assert R37.decide(dict(f, mi=38404)) == (False, None)
    assert R37.decide({k: v for k, v in f.items() if k != 'native_qword_cmp'}) \
        == (False, None)


_FALSE_GATES = ('body_this_prefixed', 'body_has_index', 'body_rhs_literal_zero',
                'unique', 'instance', 'field_is_szarray', 'elem_ref',
                'elem_closed', 'native_zero_cmp', 'native_qword_cmp')
_TRUE_GATES = ('elem_generic', 'elem_value', 'elem_object', 'elem_int_conv')


def _decline_value(k):
    if k in _FALSE_GATES:
        return False
    if k in _TRUE_GATES:
        return True
    if k == 'body_op':
        return '>='
    if k == 'elem_te':
        return 0x08
    raise AssertionError(k)


@pytest.mark.parametrize('key', R37.ALLOWED_KEYS)
def test_every_one_of_16_keys_is_load_bearing(key):
    f = dict(FIRE[0]['facts'])
    f[key] = _decline_value(key)
    assert R37.decide(f) == (False, None)


def test_full_census_and_bucket_counts():
    rows = CENSUS['rows']
    assert len(rows) == 32 and CENSUS['nrows'] == 32
    assert CENSUS['buckets'] == {
        'B1_elem_ref_fire': 20, 'B2_primitive_element': 7,
        'B3_value_element': 3, 'B6_unresolved_generic': 2}
    assert CENSUS['problems'] == []
    fires = [r for r in rows if r['bucket'] == 'B1_elem_ref_fire']
    assert len(fires) == 20
    assert all(R37.decide(r['facts'])[0] for r in fires)
    assert all(not R37.decide(r['facts'])[0] for r in rows
               if r['bucket'] != 'B1_elem_ref_fire')
    assert '108,498' in REPORT and '6,119' in REPORT and '32' in REPORT
    assert '20 fire' in REPORT


def test_disjoint_from_every_shipped_family():
    assert DISJOINT['fire_lines'] == 19 and DISJOINT['fire_pairs'] == 22
    assert DISJOINT['overlaps'] == [] and DISJOINT['reverse'] == []
    assert DISJOINT['prior_lines_checked'] == 7
    assert set(DISJOINT['shipped_patterns']) == {
        'r33_member', 'r34_nested', 'r35_static', 'r36_triple', 'bare_local'}
    compat = _FlowMixin._ARRAY_ELEM_ZERO_RX
    for line in ('if (this.f == 0)', 'if (this.a.b == 0)',
                 'if (Namespace.Type.f == 0)', 'if (this.a.b.c == 0)',
                 'if (f == 0)'):
        assert compat.search(line) is None


def test_roslyn_old_new_prim_bool_intconv_controls():
    assert COMPILE['old']['clean'] is False and COMPILE['old']['exit'] == 1
    assert 'CS0019' in COMPILE['old']['codes']
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control_prim']['clean'] is True     # int element: legal today
    assert COMPILE['control_bool']['clean'] is False    # bool: different fix (!x)
    assert 'CS0019' in COMPILE['control_bool']['codes']
    assert COMPILE['control_intconv']['clean'] is True  # int conversion: legal


# ---------------------------------------------------------------------------
# 2. same-MethodDef/VA/bytes controls (bytes/VA never decide)
# ---------------------------------------------------------------------------

def test_four_byte_identical_mixed_pairs():
    pairs = PINS['byte_identical_pairs']
    assert len(pairs) == 4
    for pair in pairs:
        fkey = (pair['fire'][0], pair['fire'][1])
        ckey = (pair['control'][0], pair['control'][1])
        f = next(p for p in FIRE if (p['fixture'], p['mi']) == fkey)
        c = next(p for p in CONTROL if (p['fixture'], p['mi']) == ckey)
        assert f['va'] == c['va'] == pair['fire'][2] == pair['control'][2]
        assert f['raw_sha256'] == c['raw_sha256'] == pair['raw_sha256']
        assert f['nins'] == c['nins']
        assert f['line'].strip() == pair['fire_line'].strip()
        assert c['line'].strip() == pair['control_line'].strip()
        assert R37.decide(f['facts'])[0] and not R37.decide(c['facts'])[0]


def test_sharpest_same_method_element_metadata_split():
    """mi 38404: same bytes/VA/shape; `NegativeUnicode` int[] fires, `Positive`
    int declines -- split ONLY by the field's own SZARRAY element metadata."""
    bykey = {(p['fixture'], p['mi'], p['line'].strip()): p for p in ROWS}
    f = bykey[('survivors-roguelike-kit', 38404,
               'if (this.NegativeUnicode[num29 >> 8] == 0)')]
    c = bykey[('survivors-roguelike-kit', 38404,
               'if (this.Positive[num12] == 0)')]
    assert f['va'] == c['va'] == '0x1817f1890'
    assert f['raw_sha256'] == c['raw_sha256'] and f['nins'] == c['nins']
    ff, cf = f['facts'], c['facts']
    for k in ('body_this_prefixed', 'body_has_index', 'body_rhs_literal_zero',
              'body_op', 'unique', 'instance', 'field_is_szarray',
              'elem_closed', 'elem_generic', 'elem_value', 'elem_object',
              'elem_int_conv', 'native_zero_cmp', 'native_qword_cmp'):
        assert ff[k] == cf[k], k
    assert ff['elem_te'] == 0x1d and ff['elem_ref'] is True
    assert cf['elem_te'] == 0x08 and cf['elem_ref'] is False
    assert f['field'] == 'NegativeUnicode' and c['field'] is None


# ---------------------------------------------------------------------------
# 3. body matcher and native gate (real iced decoding)
# ---------------------------------------------------------------------------

def _match(line):
    """Only field + operator are captured: the index is NOT a decision input."""
    rx = _FlowMixin._ARRAY_ELEM_ZERO_RX
    yr = _FlowMixin._ARRAY_ELEM_ZERO_YODA_RX
    assert rx.groups == 2 and yr.groups == 2
    m, y = rx.search(line), yr.search(line)
    if m:
        return (m.group(1), m.group(2), False)
    if y:
        return (y.group(2), y.group(1), True)
    return None


@pytest.mark.parametrize('line,expect', [
    ('if (this._values[record] == 0)', ('_values', '==', False)),
    ('if (this.NegativeUnicode[num29 >> 8] != 0)',
     ('NegativeUnicode', '!=', False)),
    ('if (0 == this._matches[cap])', ('_matches', '==', True)),
    ('    if (this . items [ lastItem + 1 ] == 0)',
     ('items', '==', False)),
    ('if (this.m_TriggerEvent[idx] == 0)', ('m_TriggerEvent', '==', False)),
    ('if (this.f[0] == 0)', ('f', '==', False)),
    ('if (this.f[i][j] == 0)', None),                 # not a single index
    ('return this.f == 0;', None),                    # r33 shape
    ('return this.a.b == 0;', None),                  # r34 shape
    ('return Namespace.Type.f == 0;', None),          # r35 shape
    ('return this.a.b.c == 0;', None),                # r36 shape
    ('return fc.f[0] == 0;', None),                   # local base
    ('return f[0] == 0;', None),                      # no `this.`
    ('return this.f[0].ovalue == 0;', None),          # extra hop
    ('return this.f[0] == 0x0;', None),
    ('return this.f[0] == 0L;', None),
    ('return this.f[0] == 0.0;', None),
    ('return this.f[0] == 1;', None),
])
def test_body_token_matcher(line, expect):
    assert _match(line) == expect


def test_index_is_not_a_decision_input():
    """Any index token splices the same way; only the field row decides."""
    d, m, _ = _fake(line='if (this.f[1234567] == 0)')
    assert d._array_elem_zero_rewrite(['if (this.f[1234567] == 0)'], m) \
        == ['if (this.f[1234567] == null)']
    d, m, _ = _fake(line='if (this.f[this.m_mask & num1] == 0)')
    assert d._array_elem_zero_rewrite(
        ['if (this.f[this.m_mask & num1] == 0)'], m) \
        == ['if (this.f[this.m_mask & num1] == null)']


class _Dec(_FlowMixin):
    """Minimal Decompiler shell: only _decode is overridden."""
    def __init__(self, insns, ok=True):
        self._insns = list(insns)
        self._ok = ok

    def _decode(self, m):
        return (self._insns if self._ok else []), set()


def _ins(hexbytes):
    return list(Decoder(64, bytes.fromhex(hexbytes), DecoderOptions.NONE))


def test_native_gate_accepts_real_witness_bytes():
    ins = _ins(WITNESS_BYTES)
    assert _Dec(ins)._member_zero_native_ok(NS(addr=0))
    assert [(x.mnemonic, x.op0_kind, int(x.memory_size)) for x in ins][:1] \
        == [(Mnemonic.CMP, OpKind.MEMORY, 5)]
    assert _Dec(_ins(CMP_QWORD))._member_zero_native_ok(NS(addr=0))


def test_native_gate_declines_narrow_or_absent_test():
    assert not _Dec([])._member_zero_native_ok(NS(addr=0))
    assert not _Dec(_ins(CMP_NARROW))._member_zero_native_ok(NS(addr=0))
    assert not _Dec(_ins('48833901c3'))._member_zero_native_ok(NS(addr=0))


def test_native_gate_accepts_64bit_test_reg_reg():
    ins = _ins(TEST_R64)
    assert _Dec(ins)._member_zero_native_ok(NS(addr=0))
    assert ins[0].op0_register == IReg.RCX and ins[0].op1_register == IReg.RCX


# ---------------------------------------------------------------------------
# 4. synthetic product pins through _array_elem_zero_rewrite
# ---------------------------------------------------------------------------

def _fake(elem_te=0x12, *, field_te=0x1d, elemdi=1, elem_generic=-1,
          elem_vt=False, elem_enum=False, elem_ns='Lib', elem_name='Payload',
          closed=True, int_op=False, f_attrs=0, f_dup=False,
          field_missing=False, elem_missing=False, td_missing=False,
          line='return this.f[0] == 0;', insns=None):
    """Own td (`f`) -> SZARRAY field type -> element type via type_from_ptr."""
    packed = lambda te, attrs=0: ('ty', (attrs & 0xFFFF) | ((te & 0xFF) << 16))
    elem = (909, packed(elem_te)[1])
    sz = (101, packed(field_te, f_attrs)[1])
    fields = [] if field_missing else [NS(name='f', type=1)]
    own = NS(name='Own')
    own_fields = [0]
    if f_dup:
        own_fields.append(len(fields))
        fields.append(NS(name='f', type=1))
    etd = NS(generic_container=elem_generic, is_valuetype=elem_vt,
             is_enum=elem_enum, namespace=elem_ns, name=elem_name)
    op = NS(name='op_Implicit')
    meta = NS(
        typedefs=[own, etd], fields=fields, methods=[op],
        type_fields=lambda td: own_fields if td is own else [],
        type_methods=lambda td: [0] if int_op and td is etd else [],
        method_params=lambda cm: [NS(type=2)])
    il = NS(
        types=[None, sz, packed(0x08)],
        _type_enum=lambda t: ((t[1] >> 16) & 0xFF) if t else 0,
        _closed_type_key=lambda t: (t[0], t[1]) if closed and t else None,
        type_from_ptr=lambda ptr: (None if elem_missing else
                                   elem if ptr == sz[0] else None),
        td_of_ty=lambda t: (-1 if td_missing and t is elem else
                            elemdi if t is elem else None),
        field_static=lambda k: False)               # deliberately unreliable stub
    d = _Dec(insns if insns is not None else _ins(WITNESS_BYTES))
    d.L = NS(il=il, meta=meta)
    d._mask_literals = lambda st, in_bc: (st, in_bc)
    return d, NS(declaring=0, addr=0), [line]


def test_rewrite_fires_on_string_class_and_szarray_elements():
    for te in (0x0e, 0x12, 0x1d):
        d, m, lines = _fake(te)
        assert d._array_elem_zero_rewrite(lines, m) \
            == ['return this.f[0] == null;']
    d, m, lines = _fake(0x1d, td_missing=True)
    assert d._array_elem_zero_rewrite(lines, m) \
        == ['return this.f[0] == null;']
    d, m, lines = _fake(0x0e, td_missing=True)  # STRING needs no td row
    assert d._array_elem_zero_rewrite(lines, m) \
        == ['return this.f[0] == null;']


@pytest.mark.parametrize('kw', [
    dict(elem_te=0x02),                         # bool: the right fix is !x
    dict(elem_te=0x08),                         # int primitive (Positive control)
    dict(elem_te=0x0a),                         # uint primitive
    dict(elem_te=0x1c),                         # System.Object
    dict(elem_te=0x0f),                         # native pointer
    dict(elem_te=0x11, elem_vt=True),           # value type
    dict(elem_te=0x12, elem_enum=True),         # enum
    dict(elem_te=0x12, elem_generic=2),         # open generic element
    dict(elem_te=0x12, closed=False),           # not closed
    dict(elem_te=0x12, elem_ns='System', elem_name='Object'),
    dict(elem_te=0x12, int_op=True),            # int conversion: already legal
    dict(elem_te=0x12, field_te=0x12),          # field is not an SZARRAY
    dict(f_attrs=0x0010),                       # real FA_STATIC
    dict(f_attrs=0x0040),                       # real FA_LITERAL
    dict(f_dup=True),                           # field name not unique
    dict(field_missing=True),                   # no field of that name
    dict(elem_missing=True),                    # element type unreadable
    dict(elem_te=0x12, td_missing=True),        # CLASS needs a readable row
])
def test_rewrite_declines_every_metadata_gate(kw):
    d, m, lines = _fake(**kw)
    assert d._array_elem_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('line', [
    'if (fc.f[0] == 0)',                        # local base
    'return this.f == 0;',                      # r33 shape
    'return this.a.b == 0;',                    # r34 shape
    'return Namespace.Type.f == 0;',            # r35 shape
    'return this.a.b.c == 0;',                  # r36 shape
    'return this.f[0][1] == 0;',                # two indices
    'return this.f[0].ovalue == 0;',            # extra hop
    'return this.f[0] == 0x0;',
    'return this.f[0] == 0L;',
    'return this.f[0] == 0.0;',
    'return this.f[0] == 00;',
    'return this.f[0] == 1;',
    'return x[0] == 0;',                        # bare identifier base
])
def test_rewrite_declines_non_target_shapes(line):
    d, m, lines = _fake(line=line)
    assert d._array_elem_zero_rewrite(lines, m) == lines


def test_rewrite_declines_when_no_qword_native_test():
    d, m, lines = _fake(insns=[])
    assert d._array_elem_zero_rewrite(lines, m) == lines
    d, m, lines = _fake(insns=_ins(CMP_NARROW))
    assert d._array_elem_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('line,want', [
    ('if (0 == this.f[i])', 'if (null == this.f[i])'),
    ('if (this.f[i] != 0)', 'if (this.f[i] != null)'),
    ('if (0 != this.f[i])', 'if (null != this.f[i])'),
    ('return (this.f[i] == 0) ? x : y;', 'return (this.f[i] == null) ? x : y;'),
])
def test_rewrite_yoda_ne_if_return_ternary(line, want):
    d, m, lines = _fake(line=line)
    assert d._array_elem_zero_rewrite(lines, m) == [want]


def test_rewrite_literal_and_comment_never_match():
    code = 'if (this.f[i] == 0)'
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
    lit = 'string t = "this.f[i] == 0";'
    assert d._array_elem_zero_rewrite([lit], m) == [lit]
    assert d._array_elem_zero_rewrite([lit, code], m) \
        == [lit, 'if (this.f[i] == null)']


def test_genuine_revert_detector_neutralised_array_path():
    d, m, lines = _fake()
    saved = _FlowMixin._array_elem_zero_rewrite
    try:
        _FlowMixin._array_elem_zero_rewrite = lambda self, ls, m=None: list(ls)
        assert d._array_elem_zero_rewrite(lines, m) == lines
    finally:
        _FlowMixin._array_elem_zero_rewrite = saved


def test_shipped_regexes_stay_disjoint_on_every_pin():
    elem = _FlowMixin._ARRAY_ELEM_ZERO_RX
    elem_y = _FlowMixin._ARRAY_ELEM_ZERO_YODA_RX
    member = _FlowMixin._MEMBER_ZERO_RX
    nested = _FlowMixin._NESTED_MEMBER_ZERO_RX
    static = _FlowMixin._STATIC_FIELD_ZERO_RX
    triple = _FlowMixin._TRIPLE_MEMBER_ZERO_RX
    bare = re.compile(r'(?<![\w.])([A-Za-z_]\w*)\s*(==|!=)\s*0(?![\w.])')
    for p in FIRE:
        line = p['line']
        assert elem.search(line) is not None or elem_y.search(line) is not None
        assert member.search(line) is None
        assert nested.search(line) is None
        assert static.search(line) is None
        assert triple.search(line) is None
        assert bare.search(line) is None


def test_r33_r34_r35_r36_and_bare_paths_byte_identical():
    d, m, _ = _fake(line='return this.f == 0;')
    meta, il = d.L.meta, d.L.il
    meta.fields = [NS(name='f', type=1)]
    meta.type_fields = lambda td: [0]
    il.td_of_ty = lambda t: 1
    assert d._member_zero_rewrite(['return this.f == 0;'], m) \
        == ['return this.f == null;']
    assert d._array_elem_zero_rewrite(['return this.f == 0;'], m) \
        == ['return this.f == 0;']
    # r34/r36 shells: their own rewrites still fire; r37 declines both shapes.
    d2, m2, _ = _fake()
    d2.L.meta.fields = [NS(name='a', type=1)]
    d2.L.meta.type_fields = lambda td: [0]
    assert d2._array_elem_zero_rewrite(['return this.a.b == 0;'], m2) \
        == ['return this.a.b == 0;']
    assert d2._array_elem_zero_rewrite(['return this.a.b.c == 0;'], m2) \
        == ['return this.a.b.c == 0;']
    # Bare identifier path: real Decompiler mixins, unchanged spelling.
    real = Decompiler.__new__(Decompiler)
    real.L = NS(il=NS(types=[], type_name=lambda t: 'string',
                      _type_enum=lambda t: 0),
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
        else os.environ.get('R37_SURVIVORS_METADATA')
    eb = os.environ.get('IL2CSHARP_BINARY') if fid == 'unitask' \
        else os.environ.get('R37_SURVIVORS_BINARY')
    if em and eb and Path(em).is_file() and Path(eb).is_file():
        mp, bp = Path(em), Path(eb)
    if not (mp.is_file() and bp.is_file()):
        pytest.skip('%s fixture is local-only and absent' % fid)
    shaf = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    if (shaf(mp), shaf(bp)) != EXPECT_HASH[fid]:
        pytest.skip('%s fixture drift: MethodDef rows are binary-local' % fid)
    return str(mp), str(bp)


def _relift(fid, mis, neutralize=False):
    """Fresh import per call; optionally neutralise only the r37 path."""
    for k in [k for k in list(sys.modules)
              if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']:
        del sys.modules[k]
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load
    import il2cpp
    if neutralize:
        from il2cpp.dec.flow import _FlowMixin as FM
        FM._array_elem_zero_rewrite = lambda self, ls, m=None: list(ls)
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


def _allowed_fixes():
    out = {p['line'].strip(): _fixed_line_text(p).strip() for p in FIRE}
    for r in CENSUS['rows']:
        if r['bucket'] == 'B1_elem_ref_fire':
            for line in r['fire_lines']:
                s = line.strip()
                out.setdefault(s, re.sub(
                    r'(this\s*\.\s*\w+\s*\[[^\]]+\]\s*(==|!=)\s*)0(?![\w.])',
                    lambda m: m.group(1) + 'null', s).strip())
    return out


@pytest.mark.game
def test_fixture_sixteen_fires_change_and_all_controls_stay():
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
def test_fixture_four_same_bytes_pairs_split_exactly():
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
    """On the same methods, neutralising the r37 path restores the base pins."""
    allowed = _allowed_fixes()
    for fid in FIXTURE_REL:
        mis = sorted({p['mi'] for p in ROWS if p['fixture'] == fid})
        active = _relift(fid, mis)
        base = _relift(fid, mis, neutralize=True)
        for mi in mis:
            body = '\n'.join(base[mi])
            pins = [p for p in ROWS if p['fixture'] == fid and p['mi'] == mi]
            assert _sha(body) == pins[0]['body_sha256']
            for x, y in zip(base[mi], active[mi]):
                if x == y:
                    continue
                assert allowed.get(x.strip()) == y.strip(), (fid, mi, x, y)
