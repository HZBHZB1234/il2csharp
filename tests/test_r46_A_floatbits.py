"""r46-A pins: float bit-pattern decimal in a float home -> shortest float.

A native store writes the IEEE-754 binary32 bits of a float into a four-byte
slot, but the rendered line reads `float NAME = 1065353216;`: a legal but
value-wrong `int -> float` conversion.  The product re-spells ONLY the proved
RHS as `1.0f` at the final-render body choke (il2cpp/dec/floatbits.py), using
this body's own declaration/RHS tokens and this MethodDef's own decoded
immediate.  No VA, name, MI, sample constant, source text or majority is read.

The pins are the A-relevant projection of the scout's 19-pin representative
subset (3 fire MethodDefs / 4 lines, 4 controls, 3 candidate-C non-float
disproofs).  Every real-fixture lift below uses a FRESH module generation and a
private per-Il2Cpp ``_synthetic_allocator``; an autouse fixture restores the
collection-time module generation after each test so the daemon's synthetic-VA
counter cannot leak between tests.
"""
import importlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from il2cpp.dec import floatbits as FB
from il2cpp.dec.build import _BuildMixin

# Revert detector: none of these exists at the pre-edit HEAD 2ca36e6.
assert hasattr(_BuildMixin, '_r46_A_floatbits_body_pass'), \
    'r46-A product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'homes_of', 'float_bits',
              'classify', 'native_immediates',
              'rewrite_float_bit_pattern_literals'):
    assert hasattr(FB, _name), 'r46-A product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(os.environ.get(
    'IL2CSHARP_FIXTURE_ROOT', r'E:\desktop\work\LimbusDecompile\il2csharp'))
BASE = Path(os.environ.get('R46_A_BASE_WT', r'C:\Temp\_r46_A_base_t179wt'))
CAND = ROOT
SCOUT = ROOT / 'validation_reports' / 'r46_scout'
EVID = ROOT / 'validation_reports' / 'r46_A'
PINS = json.loads((ROOT / 'tests' / 'r46_A_pins.json').read_text(encoding='utf-8'))
VERIFY = json.loads((EVID / 'ab_result.json').read_text(encoding='utf-8'))

FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}
FIRE = PINS['A_fire']
CONTROL = PINS['A_control'] + PINS['C_disproof']


@pytest.fixture(autouse=True)
def _restore_module_generation():
    keys = [k for k in sys.modules
            if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']
    saved = {k: sys.modules[k] for k in keys}
    yield
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.modules.update(saved)


def _fresh_modules(source):
    """Load a NEW il2cpp module generation rooted at `source`."""
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.path.insert(0, str(ROOT / 'tools'))
    sys.path.insert(0, str(source))
    importlib.import_module('il2cpp')
    importlib.import_module('corpus_common')


def _fixture_paths(fid):
    mp, bp = FIXTURE_REL[fid]
    paths = (MAIN / mp, MAIN / bp)
    if not all(p.is_file() for p in paths):
        pytest.skip('r46-A fixture absent: %s' % fid)
    return paths


def _relift_current(fid, mi, va, source):
    """Lift in the CURRENT module generation (no purge)."""
    mod = importlib.import_module('il2cpp')
    from corpus_common import load
    mp, bp = _fixture_paths(fid)
    il = load(str(source), str(mp), str(bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    m = next((x for x in il.meta.methods
              if x.index == mi and hex(x.addr) == va), None)
    assert m is not None, (fid, mi, va)
    dec = mod.Decompiler(mod.Lifter(il))
    body = [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]
    insns = (dec._decode(m) or (None, ()))[0] or ()
    return body, insns


def _relift(source, fid, mi, va):
    _fresh_modules(source)
    return _relift_current(fid, mi, va, source)


def _load_scout_rule():
    """Load the scout's census.py (its `common` shares our module's name)."""
    saved = sys.modules.pop('common', None)
    sys.path.insert(0, str(SCOUT))
    spec = importlib.util.spec_from_file_location(
        'scout_census_A', SCOUT / 'candidate_A' / 'census.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if saved is not None:
        sys.modules['common'] = saved
    return mod


def _load_r47_d_rule():
    """Load r47-D's self-contained scout rule for declaration-form bodies.

    r46-A deliberately declined `float NAME = V;`; r47-D later added exactly
    that shape in the SAME floatbits.py module.  Assignment-form bodies still
    mirror r46-A exactly; declaration-form bodies mirror r47-D.
    """
    path = ROOT / 'validation_reports' / 'r47_scout' / 'candidate_D' / 'rule.py'
    spec = importlib.util.spec_from_file_location('scout_rule_D', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _has(body, text):
    want = text.strip()
    return any(str(x).strip() == want for x in body)


# ---------------------------------------------------------------------------
# 1. seam / decision-key discipline / exact scout mirror
# ---------------------------------------------------------------------------

def test_r46_A_seam_wired_in_all_three_lift_paths():
    import inspect
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('self._r46_A_floatbits_body_pass(') == 3
    assert src.count('self._r45_B_objboolcall_body_pass(') == 3
    assert src.count('self._r30_zero_rax_body_pass(') == 3


def test_pin_counts():
    assert len(FIRE) == 3 and len({(p['fixture'], p['mi']) for p in FIRE}) == 3
    assert sum(len(p['changed_lines']) for p in FIRE) == 4
    assert len(PINS['A_control']) == 4 and len(PINS['C_disproof']) == 3


def test_allowed_keys_exact_and_forbidden_disjoint():
    assert len(FB.ALLOWED_KEYS) == 5
    assert not (set(FB.ALLOWED_KEYS) & set(FB.FORBIDDEN))
    for bad in ('source_text', 'va', 'sample_constant', 'majority',
                'candidate_order', 'owner_identity', 'method_name',
                'field_name', 'mi_row', 'unrelated_raw_bytes'):
        assert bad in FB.FORBIDDEN and bad not in FB.ALLOWED_KEYS
    assert set(FB.ALLOWED_KEYS) == {
        'own_float_home', 'plain_decimal_rhs', 'not_zero_or_one',
        'short_finite_float_bits', 'native_imm_matches'}
    assert set(VERIFY['truth']) == {'fire', 'forbidden_rejected'} | {
        'decline_' + k for k in FB.ALLOWED_KEYS}


def test_float_bits_and_classify_mirror_scout_exactly():
    rule = _load_scout_rule()
    rule_d = _load_r47_d_rule()
    for v in (0, 1, 2, 0x3F800000, 0x40000000, 0x40490FDB, 1065353215,
              0x7F7FFFFF, 0x7F800000, 0xFF800000, 0x80000000, 0xFFFFFFFF,
              4294967296):
        assert FB.float_bits(v) == rule.float_bits(v), v
    assignment_bodies = [
        ['float real3;', 'real3 = 1065353216;'],
        ['float real3;', 'int real3 = 2;', 'real3 = 1065353216;'],
    ]
    declaration_bodies = [
        ['float real3 = 1065353216;'],
        ['float real3 = 0;'], ['float real3 = 1;'],
        ['float real3 = 0x3F800000;'], ['float real3 = 1f;'],
        ['float real3 = 1065353216u;'], ['int num4 = 1065353216;'],
        ['object obj5 = 1229800787;'], ['float real3 = 4294967296;'],
    ]
    for b in assignment_bodies:
        assert FB.homes_of(b) == rule.homes_of(b), b
        assert FB.classify(b) == rule.classify(b), b
    for b in declaration_bodies:
        assert FB.homes_of(b) == rule_d.homes_of(b), b
        # The scout rule annotates its fire rows with a `facts` dict for its
        # own mutation battery; the product rule returns only decision
        # payloads. Compare the payloads, not the evidence annotation.
        d_fires, d_declines = rule_d.classify(b)
        drop_facts = lambda rows: [
            {k: v for k, v in row.items() if k != 'facts'} for row in rows]
        assert FB.classify(b) == (drop_facts(d_fires),
                                  drop_facts(d_declines)), b


def test_shortest_round_trip_literal_is_1_0f():
    assert FB.float_bits(0x3F800000) == '1.0f'
    assert FB.float_bits(0) is None and FB.float_bits(1) is None
    assert FB.float_bits(0x7F800000) is None      # +inf is not finite
    assert FB.float_bits(0xFF800000) is None      # -inf / negative
    assert FB.float_bits(0x80000000) is None      # negative zero
    assert FB.float_bits(4294967296) is None      # out of uint32 range


def test_decide_truth_table_and_forbidden_keys():
    f = dict(own_float_home=True, plain_decimal_rhs=True,
             not_zero_or_one=True, short_finite_float_bits=True,
             native_imm_matches=True)
    assert FB.decide(f) is True
    for key in FB.ALLOWED_KEYS:
        q = dict(f); q[key] = False
        assert FB.decide(q) is False
    for q in (dict(f, va='0x181237260'), dict(f, mi=15127),
              dict(f, method_name='Foo'), dict(f, source_text='x'),
              {k: v for k, v in f.items() if k != 'native_imm_matches'}):
        with pytest.raises(ValueError):
            FB.decide(q)


def test_decline_gates_in_classify():
    # r46-A's scout recognizer fires on whole-statement ASSIGNMENT lines on a
    # proved float home. r47-D later added the declaration form in the same
    # module, so r46-A's own assignment shape and its decline reasons must stay
    # byte-identical while the declaration assertions live in test_r47_D_*.
    fires, declines = FB.classify([
        'float real3;', 'real3 = 0;', 'real3 = 1;'])
    assert not fires
    assert [d['reason'] for d in declines] == [
        'zero_or_one_int_is_exact', 'zero_or_one_int_is_exact']
    fires, declines = FB.classify([
        'float real3 = 4294967296;', 'float real3 = 0x3F800000;',
        'float real3 = 1f;'])
    # r47-D declines an out-of-range declaration with the same five-fact gate;
    # the hex and suffix shapes remain non-candidates.
    assert not fires
    assert [d['reason'] for d in declines] == ['not_short_finite_float_bits']
    fires, declines = FB.classify(['int num4 = 1065353216;'])
    assert not fires and not declines             # candidate-C non-float home
    # A `float NAME;` plus an out-of-range decimal is "not short float bits".
    fires, declines = FB.classify(['float real3;', 'real3 = 4294967296;'])
    assert not fires
    assert [d['reason'] for d in declines] == ['not_short_finite_float_bits']


def test_synthetic_rewrite_needs_native_proof(monkeypatch):
    class _StubDec:
        def __init__(self, m, insns):
            self._r30_extent = (m, insns)

    class _StubIns:
        op_count = 1

        def __init__(self, imm):
            self._imm = imm

        def op_kind(self, k):
            return 'imm'

        def immediate(self, k):
            return self._imm

    monkeypatch.setattr(FB, 'HAVE_ICED', True)
    monkeypatch.setattr(FB, '_IMM_KINDS', frozenset(('imm',)))
    m, body = object(), ['float real3;', 'real3 = 1065353216;']
    assert FB.rewrite_float_bit_pattern_literals(
        _StubDec(m, []), m, body) is body
    assert FB.rewrite_float_bit_pattern_literals(
        _StubDec(m, [_StubIns(0x3F800000)]), m, body) == [
            'float real3;', 'real3 = 1.0f;']
    assert body == ['float real3;', 'real3 = 1065353216;']  # input untouched


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/floatbits.py', ROOT / 'il2cpp/dec/build.py',
              ROOT / 'tests/r46_A_pins.json', Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


# ---------------------------------------------------------------------------
# 2. evidence artifact (fresh-lift A/B re-derived by validation_reports/r46_A)
# ---------------------------------------------------------------------------

def test_evidence_all_checks_pass():
    assert VERIFY['all_ok'] is True
    assert VERIFY['base_head'] == PINS['base_head']
    assert VERIFY['cand_head'] == PINS['base_head']
    assert len(VERIFY['results']) == 3 + 4 + 3
    assert all(r['ok'] for r in VERIFY['results'])
    assert all(ok for _n, ok, _g, _w in VERIFY['checks'])


# ---------------------------------------------------------------------------
# 3. real fixtures: every fire re-spells only its own lines
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('p', FIRE, ids=[str(p['mi']) for p in FIRE])
def test_r46_A_fire_line_granular_ab(p):
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, insns = _relift(CAND, fid, mi, va)
    assert len(old) == len(new)
    diffs = [i for i in range(len(old)) if old[i] != new[i]]
    assert diffs == p['changed_lines'], (mi, diffs)
    for i in diffs:
        assert old[i].strip() == p['old_line']
        assert new[i].strip() == p['new_line']
    # Native proof: 0x3F800000 is an immediate of THIS MethodDef's extent.
    from il2cpp.dec import floatbits as fresh_FB
    assert p['native_imm'] in fresh_FB.native_immediates(insns)
    # The base body is exactly what the scout's census fires on at those lines.
    rule = _load_scout_rule()
    fires, _ = rule.classify(old)
    assert sorted(f['line'] for f in fires) == p['changed_lines']


@pytest.mark.parametrize('p', CONTROL, ids=[str(p['mi']) for p in CONTROL])
def test_r46_A_control_and_nonfloat_home_byte_identical(p):
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, _ = _relift(CAND, fid, mi, va)
    assert new == old
    assert _has(new, p['line'])
    rule = _load_scout_rule()
    assert rule.classify(old)[0] == []


def test_r46_A_revert_detector_neutralised_path_restores_old_spelling():
    fid, mi, va = FIRE[0]['fixture'], FIRE[0]['mi'], FIRE[0]['va']
    _fresh_modules(CAND)
    fresh_FB = importlib.import_module('il2cpp.dec.floatbits')
    fresh_FB.rewrite_float_bit_pattern_literals = lambda dec, m, body: body
    body, _ = _relift_current(fid, mi, va, CAND)
    assert _has(body, FIRE[0]['old_line'])
    assert not _has(body, FIRE[0]['new_line'])
