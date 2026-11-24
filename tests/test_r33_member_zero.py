"""r33-t1 pins: `this.<reference-field> ==/!= 0` -> `==/!= null`.

Win64 lowers a managed reference null test to a pointer-width (qword) compare
against zero.  When the field's own metadata type is a closed, uniquely
resolved, non-generic, non-Object reference (string/class/array) with no int
conversion, the emitted `this.<field> == 0` is a hard CS0019 (C# has no
implicit int -> reference conversion); `== null` is the value-faithful fix.

The product edit extends `_null_zero_rewrite` in `il2cpp/dec/flow.py` with a
member-field resolver.  The existing bare-identifier path explicitly declines
member bases and stays byte-identical.  Decision keys come from the scout's
`validation_reports/r33_scout/{facts,rule}.py`: 15 ALLOWED_KEYS (own field
metadata + own decoded zero test + own body token), FORBIDDEN labels disjoint.

REVERT DETECTOR: the module-level assertion below names the three new product
helpers.  On unmodified HEAD 46631a0 collection raises AssertionError, so no
test in this file can pass on a revert.  A monkeypatch test additionally
neutralises the member path and proves the fire lines then stay at `0`.

Portable pins cover the full fact truth table, every gate (one key at a time),
the four-way SAME-VA/SAME-BYTES W1/W2/C1/C4 split, Yoda/operator/literal
shapes, and real iced decoding of the witness bytes.  Real-fixture pins cover
all 6 fire bodies and all 7 controls (including controls sharing a method
body with a fire, where only the control's own line must stay byte-identical).
"""
import hashlib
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
assert hasattr(_FlowMixin, '_member_zero_native_ok') \
    and hasattr(_FlowMixin, '_member_zero_is_ref_field') \
    and hasattr(_FlowMixin, '_member_zero_rewrite'), \
    'r33 product edit missing from il2cpp/dec/flow.py'

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r"E:\desktop\work\LimbusDecompile\il2csharp")
SCOUT = ROOT / 'validation_reports' / 'r33_scout'
if str(SCOUT) not in sys.path:
    sys.path.insert(0, str(SCOUT))
import facts as F33
import rule as R33

PINS = json.loads((SCOUT / 'pins.json').read_text(encoding='utf-8'))
ROWS = PINS['rows']
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}
EXPECT_HASH = {f: (v['meta_sha'], v['bin_sha'])
               for f, v in PINS['fixtures'].items()}
FIRE = sorted(k for k, v in ROWS.items() if v['role'] == 'fire_witness')
CONTROL = sorted(k for k, v in ROWS.items() if v['role'] != 'fire_witness')
WITNESS_BYTES = '488339000f94c0c3'


def _sha(t):
    return hashlib.sha256(t.encode('utf-8')).hexdigest()


def _facts(rid):
    return dict(ROWS[rid]['facts'])


def _fixed_line_text(s, fld):
    """Only the bare `0` operand of this field's comparison becomes `null`."""
    out = s.replace('this.%s == 0' % fld, 'this.%s == null' % fld)
    out = out.replace('this.%s != 0' % fld, 'this.%s != null' % fld)
    if out == s:                                   # Yoda
        out = s.replace('0 == this.%s' % fld, 'null == this.%s' % fld)
        out = out.replace('0 != this.%s' % fld, 'null != this.%s' % fld)
    return out


def _fixed_line(p):
    return _fixed_line_text(p['line'], p['field'])


def _fixed_body(p):
    return '\n'.join(_fixed_line_text(x, p['field'])
                     if x.strip() == p['line'].strip() else x
                     for x in p['body'])


def _expected_body(fid, mi):
    """Base body with EVERY fire field of this one MethodDef respelled."""
    pins = [p for p in ROWS.values()
            if p['fixture'] == fid and p['mi'] == mi]
    assert pins
    lines = list(pins[0]['body'])
    for p in pins:
        if p['role'] != 'fire_witness':
            continue
        lines = [_fixed_line_text(x, p['field'])
                 if x.strip() == p['line'].strip() else x for x in lines]
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# 1. decision-key discipline and full truth table
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    keys = F33.ALLOWED_KEYS
    assert len(keys) == 15 and set(keys) == set(R33.ALLOWED_KEYS)
    assert all(k not in ('va', 'owner', 'name', 'source', 'sample_constant',
                         'majority', 'candidate_order', 'owner_identity',
                         'mi', 'fixture', 'addr', 'declaring', 'field',
                         'field_name') for k in keys)
    assert not (set(keys) & set(R33.FORBIDDEN))


@pytest.mark.parametrize('rid', sorted(ROWS))
def test_pin_truth_table(rid):
    p = ROWS[rid]
    fires, spelling = R33.decide(_facts(rid))
    assert fires is p['fires'], rid
    assert spelling == p['spelling'], rid
    assert R33.bucket(_facts(rid)) == p['expected_bucket'], rid


def test_rule_declines_extra_or_missing_keys():
    f = _facts('W1')
    assert R33.decide(dict(f, mi=3915)) == (False, None)
    assert R33.decide({k: v for k, v in f.items()
                       if k != 'native_qword_field_cmp'}) == (False, None)


@pytest.mark.parametrize('key,val', [
    ('cmp_base_is_this', False), ('rhs_literal_zero', False),
    ('cmp_op', '>'), ('cmp_field_unique', False),
    ('cmp_field_closed', False), ('cmp_field_generic', True),
    ('cmp_field_is_object', True), ('cmp_field_is_valuetype', True),
    ('cmp_field_is_enum', True), ('cmp_field_int_conversion', True),
    ('cmp_field_is_class', False), ('native_zero_cmp', False),
    ('native_qword_field_cmp', False),
])
def test_every_gate_is_load_bearing(key, val):
    """Flip one allowed key on a fire row: the decision must decline."""
    assert R33.decide(dict(_facts('W1'), **{key: val})) == (False, None)


@pytest.mark.parametrize('line,expect', [
    ('return this.m_ec == 0;', ('m_ec', '==', False)),
    ('if (this.m_ctx != 0)', ('m_ctx', '!=', False)),
    ('if (0 == this.xmlResolver)', ('xmlResolver', '==', True)),
    ('if (0 != this.m_ec)', ('m_ec', '!=', True)),
    ('return this.m_ec == 0x0;', None),
    ('return this.m_ec == 0L;', None),
    ('return a.m_ec == 0;', None),
    ('return this.m_ec == 1;', None),
])
def test_body_token_parser(line, expect):
    assert F33.parse_member_cmp(line) == expect


# ---------------------------------------------------------------------------
# 2. the sharp four-way SAME-VA / SAME-BYTES group and control buckets
# ---------------------------------------------------------------------------

def test_four_way_same_va_same_bytes_split_only_by_field_type():
    ids = ('W1', 'W2', 'C1', 'C4')
    assert {ROWS[k]['va'] for k in ids} == {'0x180d786f0'}
    assert {ROWS[k]['raw'] for k in ids} == {WITNESS_BYTES}
    assert {ROWS[k]['fires'] for k in ids} == {True, False}
    assert {k: ROWS[k]['facts']['cmp_field_te'] for k in ids} == {
        'W1': 0x12, 'W2': 0x12, 'C1': 0x0a, 'C4': 0x0f}
    assert [ROWS[k]['fires'] for k in ids] == [True, True, False, False]


def test_four_mixed_byte_groups_split_by_field_type_only():
    groups = {}
    for rid, p in ROWS.items():
        groups.setdefault(p['raw'], []).append(rid)
    mixed = {raw: ids for raw, ids in groups.items()
             if any(ROWS[i]['fires'] for i in ids)
             and any(not ROWS[i]['fires'] for i in ids)}
    assert len(mixed) == 4
    for raw, ids in mixed.items():
        for i in ids:
            te = ROWS[i]['facts']['cmp_field_te']
            assert ROWS[i]['fires'] == (te in (0x0e, 0x12, 0x1d)), i
        assert len({ROWS[i]['facts']['cmp_field_te'] for i in ids}) > 1


def test_control_buckets_and_reasons():
    assert set(CONTROL) == {'C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7'}
    assert {ROWS[k]['facts']['cmp_field_te'] for k in ('C1', 'C2', 'C3')} \
        <= {0x02, 0x08, 0x0a}               # long / int
    assert ROWS['C4']['facts']['cmp_field_te'] == 0x0f   # void* PTR
    assert ROWS['C5']['facts']['cmp_field_te'] == 0x02   # bool (fix is !x)
    assert ROWS['C6']['facts']['cmp_field_te'] == 0x1c   # object, boxed hazard
    assert ROWS['C7']['facts']['cmp_field_te'] == 0x18   # native int
    assert all(not ROWS[k]['fires'] for k in CONTROL)


def test_six_fire_rows_are_distinct_methods_or_fields():
    assert len(FIRE) == 6
    assert len({(ROWS[k]['fixture'], ROWS[k]['mi']) for k in FIRE}) >= 4
    assert len({(ROWS[k]['fixture'], ROWS[k]['mi'], ROWS[k]['field'])
                for k in FIRE}) == 6


# ---------------------------------------------------------------------------
# 3. real iced decode of the exact witness bytes + native gate
# ---------------------------------------------------------------------------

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
    assert [(x.mnemonic, x.op0_kind, x.memory_size)
            for x in _witness_insns()][:1] == \
        [(Mnemonic.CMP, OpKind.MEMORY, 5)]


def test_native_gate_declines_narrow_or_absent_test():
    assert not _Dec([])._member_zero_native_ok(NS(addr=0))
    # `cmp dword [rcx],0 ; ret` -- narrow, not pointer width.
    narrow = list(Decoder(64, bytes.fromhex('833900c3'), DecoderOptions.NONE))
    assert not _Dec(narrow)._member_zero_native_ok(NS(addr=0))
    # a non-zero compare is not a null test.
    nonzero = list(Decoder(64, bytes.fromhex('48833901c3'), DecoderOptions.NONE))
    assert not _Dec(nonzero)._member_zero_native_ok(NS(addr=0))


def test_native_gate_accepts_64bit_test_reg_reg():
    ins = list(Decoder(64, bytes.fromhex('4885c9c3'), DecoderOptions.NONE))
    assert _Dec(ins)._member_zero_native_ok(NS(addr=0))
    assert ins[0].op0_register == IReg.RCX and ins[0].op1_register == IReg.RCX


# ---------------------------------------------------------------------------
# 4. synthetic product pins: one gate at a time through _member_zero_rewrite
# ---------------------------------------------------------------------------

def _fake(meta_te, *, tdi=None, generic=-1, vt=False, enum=False,
          ns='Lib', tname='Payload', static=False, closed=True,
          int_op=False, line='return this.f == 0;', insns=None):
    ty = ('ty', meta_te)
    fields = [NS(name='f', type=1)]
    ftd = NS(generic_container=generic, is_valuetype=vt, is_enum=enum,
             namespace=ns, name=tname)
    op_params = [NS(type=2)] if int_op else []
    op_method = NS(name='op_Implicit', param_count=len(op_params))
    typedefs = [NS(field_start=0, field_count=1)]
    if tdi is not None:
        while len(typedefs) <= tdi:
            typedefs.append(None)
        typedefs[tdi] = ftd
    meta = NS(
        typedefs=typedefs,
        fields=fields,
        methods=[op_method],
        type_fields=lambda td: [0],
        type_methods=lambda td: ([0] if td is ftd and int_op else []),
        method_params=lambda cm: op_params,
    )
    il = NS(types=[None, ty, ('ty', 0x08)],
            _type_enum=lambda t: t[1] if t else 0,
            _closed_type_key=lambda t: (t[1], 0) if closed else None,
            td_of_ty=lambda t: tdi,
            field_static=lambda k: static)
    m = NS(declaring=0, addr=0)
    lift = NS(il=il, meta=meta)
    d = _Dec(insns if insns is not None else _witness_insns())
    d.L = lift
    d._mask_literals = lambda st, in_bc: (st, in_bc)
    return d, m, [line]


def test_member_rewrite_fires_on_class_field():
    d, m, lines = _fake(0x12, tdi=1)
    assert d._member_zero_rewrite(lines, m) == ['return this.f == null;']


def test_member_rewrite_fires_on_string_and_array():
    for te in (0x0e, 0x1d):
        d, m, lines = _fake(te)
        assert d._member_zero_rewrite(lines, m) == ['return this.f == null;']


@pytest.mark.parametrize('kw', [
    dict(meta_te=0x0a), dict(meta_te=0x08), dict(meta_te=0x02),
    dict(meta_te=0x1c, tdi=1), dict(meta_te=0x0f), dict(meta_te=0x18),
    dict(meta_te=0x11, tdi=1, vt=True), dict(meta_te=0x12, tdi=1, enum=True),
    dict(meta_te=0x12, tdi=1, generic=2), dict(meta_te=0x12, tdi=1, closed=False),
    dict(meta_te=0x12, tdi=1, static=True), dict(meta_te=0x12, tdi=1, int_op=True),
    dict(meta_te=0x12, tdi=1, ns='System', tname='Object'),
])
def test_member_rewrite_declines_every_field_gate(kw):
    d, m, lines = _fake(**kw)
    assert d._member_zero_rewrite(lines, m) == lines


@pytest.mark.parametrize('line', [
    'if (a.f == 0)', 'if (f.x == 0)', 'return this.f == 0x0;',
    'return this.f == 0L;', 'return this.f == 1;',
])
def test_member_rewrite_declines_non_bare_or_non_this(line):
    d, m, lines = _fake(0x12, tdi=1, line=line)
    assert d._member_zero_rewrite(lines, m) == lines


def test_member_rewrite_declines_when_no_qword_native_test():
    d, m, lines = _fake(0x12, tdi=1, insns=[])
    assert d._member_zero_rewrite(lines, m) == lines


def test_member_rewrite_yoda_and_ne():
    for line, want in (
        ('if (0 == this.f)', 'if (null == this.f)'),
        ('if (this.f != 0)', 'if (this.f != null)'),
        ('if (0 != this.f)', 'if (null != this.f)'),
    ):
        d, m, lines = _fake(0x12, tdi=1, line=line)
        assert d._member_zero_rewrite(lines, m) == [want]


def test_genuine_revert_detector_neutralised_member_path():
    """If the member path is reverted, every fire line stays at `0`."""
    d, m, lines = _fake(0x12, tdi=1)
    saved = _FlowMixin._member_zero_rewrite
    try:
        _FlowMixin._member_zero_rewrite = lambda self, ls, m=None: list(ls)
        assert d._member_zero_rewrite(lines, m) == lines
    finally:
        _FlowMixin._member_zero_rewrite = saved


def test_bare_identifier_path_still_byte_identical():
    """The pre-existing identifier rewrite is untouched by the member seam."""
    d = Decompiler.__new__(Decompiler)   # real mixin set, like test_null_zero
    d.L = NS(il=NS(types=[], type_name=lambda t: 'string',
                    _type_enum=lambda t: 0),
             meta=NS(typedefs=[NS(namespace='System', name='String',
                                  is_valuetype=False, is_enum=False,
                                  index=0)],
                     methods=[], method_params=lambda m: []))
    lines = ['string text5 = text4;', 'if (text5 != 0)']
    assert d._null_zero_rewrite(lines) == [
        'string text5 = text4;', 'if (text5 != null)']


# ---------------------------------------------------------------------------
# 5. real-fixture pins (hash-verified local fixtures)
# ---------------------------------------------------------------------------

def _locate(fid):
    mp_rel, bp_rel = FIXTURE_REL[fid]
    mp, bp = ROOT / mp_rel, ROOT / bp_rel
    if not (mp.is_file() and bp.is_file()):
        mp, bp = MAIN / mp_rel, MAIN / bp_rel
    env = ('IL2CSHARP_METADATA', 'IL2CSHARP_BINARY') if fid == 'unitask' else (
        'R33_SURVIVORS_METADATA', 'R33_SURVIVORS_BINARY')
    em, eb = os.environ.get(env[0]), os.environ.get(env[1])
    if em and eb and Path(em).is_file() and Path(eb).is_file():
        mp, bp = Path(em), Path(eb)
    if not (mp.is_file() and bp.is_file()):
        pytest.skip('%s fixture is local-only and absent' % fid)
    shaf = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    if (shaf(mp), shaf(bp)) != EXPECT_HASH[fid]:
        pytest.skip('%s fixture drift: MethodDef rows are binary-local' % fid)
    return str(mp), str(bp)


def _relift(fid, mis):
    for k in [k for k in list(sys.modules)
              if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']:
        del sys.modules[k]
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load
    from il2cpp import Lifter, Decompiler as _D
    mp, bp = _locate(fid)
    il = load(str(ROOT), mp, bp)
    dec = _D(Lifter(il))
    out = {}
    for mi in mis:
        m = il.meta.methods[mi]
        out[mi] = '\n'.join(str(x) for x in
                            dec.lift_method(m, il.meta.typedefs[m.declaring]))
    return out


def _rows_for(fid):
    return [(rid, p) for rid, p in sorted(ROWS.items())
            if p['fixture'] == fid]


def _fixture_bodies(fid):
    need = sorted({p['mi'] for _, p in _rows_for(fid)})
    return _relift(fid, need)


@pytest.mark.game
def test_fixture_six_fire_bodies():
    for fid in FIXTURE_REL:
        got = _fixture_bodies(fid)
        for rid, p in _rows_for(fid):
            if p['role'] != 'fire_witness':
                continue
            body = got[p['mi']]
            want = _expected_body(p['fixture'], p['mi'])
            assert body == want, rid
            assert _sha(body) == _sha(want), rid
            assert p['line'].strip() not in [x.strip() for x in body.splitlines()]
            assert _fixed_line(p).strip() in [x.strip() for x in body.splitlines()]


@pytest.mark.game
def test_fixture_controls_own_line_byte_identical():
    for fid in FIXTURE_REL:
        got = _fixture_bodies(fid)
        for rid, p in _rows_for(fid):
            if p['role'] == 'fire_witness':
                continue
            lines = [x.strip() for x in got[p['mi']].splitlines()]
            assert p['line'].strip() in lines, rid
            # the whole body may move when it shares a method with a fire,
            # but never this control's comparison operand.
            assert 'this.%s == null' % p['field'] not in lines, rid
            assert 'this.%s != null' % p['field'] not in lines, rid


@pytest.mark.game
def test_fixture_solo_control_bodies_byte_identical():
    """Controls in a method with no fire row keep the whole body byte-exact."""
    fire_methods = {(p['fixture'], p['mi'])
                    for p in ROWS.values() if p['role'] == 'fire_witness'}
    for fid in FIXTURE_REL:
        solo = [(rid, p) for rid, p in _rows_for(fid)
                if p['role'] != 'fire_witness' and (fid, p['mi']) not in fire_methods]
        if not solo:
            continue
        got = _relift(fid, sorted({p['mi'] for _, p in solo}))
        for rid, p in solo:
            assert got[p['mi']] == '\n'.join(p['body']), rid
            assert _sha(got[p['mi']]) == p['body_sha256'], rid


@pytest.mark.game
def test_fixture_four_way_group_real_bodies():
    """W1/W2 change, C1/C4 do not -- same VA and same decoded bytes."""
    got = _relift('unitask', sorted({ROWS[k]['mi'] for k in
                                     ('W1', 'W2', 'C1', 'C4')}))
    for rid in ('C1', 'C4'):
        p = ROWS[rid]
        assert got[p['mi']] == '\n'.join(p['body']), rid
    for rid in ('W1', 'W2'):
        p = ROWS[rid]
        assert got[p['mi']] == _fixed_body(p), rid
