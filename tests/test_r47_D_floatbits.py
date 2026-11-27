"""r47-D pins: declaration-form float bit-pattern decimal -> shortest float.

r46-A re-spells a whole-statement assignment `real3 = 1065353216;` on a proved
float home.  r47-D adds exactly ONE shape on the same final-render choke in
il2cpp/dec/floatbits.py: a declaration `float real255 = 1065353216;` carries a
trailing `;` in the _DECL RHS, so the rule strips exactly that one `;` before
the SAME _INT / five-fact / native-immediate gates, then re-spells only the RHS
token (`= 1.0f;`).  r46-A's assignment rule is NOT widened.

Inputs are only this body's own declaration/RHS tokens and this MethodDef's own
decoded extent.  No VA, name, MI, sample constant, source text, majority or
unrelated byte reaches a decision.  Every real-fixture lift below uses a FRESH
module generation and a private per-Il2Cpp ``_synthetic_allocator``; an autouse
fixture restores the collection-time module generation after each test.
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

# Revert detector: r46-A seam and r47-D declaration handling both present.
assert hasattr(_BuildMixin, '_r46_A_floatbits_body_pass'), \
    'r46-A product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'homes_of', 'float_bits',
              'classify', 'native_immediates',
              'rewrite_float_bit_pattern_literals'):
    assert hasattr(FB, _name), 'floatbits helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(os.environ.get(
    'IL2CSHARP_FIXTURE_ROOT', r'E:\desktop\work\LimbusDecompile\il2csharp'))
BASE = Path(os.environ.get('R47_D_BASE_WT', r'C:\Temp\_r47_D_base_t184wt'))
CAND = ROOT
SCOUT = MAIN / 'validation_reports' / 'r47_scout'
# Evidence is merged alongside the tests; when running from an isolated
# implementation worktree before merge, fall back to that worktree's copy.
EVID = ROOT / 'validation_reports' / 'r47_D'
if not (EVID / 'ab_result.json').is_file():
    EVID = MAIN / 'validation_reports' / 'r47_D'
PINS = json.loads((ROOT / 'tests' / 'r47_D_pins.json').read_text(encoding='utf-8'))
AB = json.loads((EVID / 'ab_result.json').read_text(encoding='utf-8'))

FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}
FIRE = PINS['D_fire']
DECLINE = PINS['D_decline']
# One representative per byte-identical control shape (full 25-pin coverage is
# exercised by validation_reports/r47_D/ab_run.py with grouped fresh loads).
CONTROL = [
    PINS['D_control_zero_declaration'][0],
    PINS['control_r46A_assignment_not_declaration'][0],
    PINS['control_r46B_bool_home'][0],
    PINS['candidate_G_sample'][0],   # object home
    PINS['candidate_G_sample'][2],   # int home
]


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
    sys.path.insert(0, str(MAIN / 'tools'))
    sys.path.insert(0, str(source))
    importlib.import_module('il2cpp')
    importlib.import_module('corpus_common')


def _fixture_paths(fid):
    mp, bp = FIXTURE_REL[fid]
    paths = (MAIN / mp, MAIN / bp)
    if not all(p.is_file() for p in paths):
        pytest.skip('r47-D fixture absent: %s' % fid)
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
    """Load the scout's rule.py (its `common` shares our module's name)."""
    saved = sys.modules.pop('common', None)
    sys.path.insert(0, str(SCOUT))
    spec = importlib.util.spec_from_file_location(
        'scout_rule_D', SCOUT / 'candidate_D' / 'rule.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if saved is not None:
        sys.modules['common'] = saved
    return mod


def _has(body, text):
    want = text.strip()
    return any(str(x).strip() == want for x in body)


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


# ---------------------------------------------------------------------------
# 1. seam / decision-key discipline / exact scout mirror (no fixture needed)
# ---------------------------------------------------------------------------

def test_seam_wired_in_all_three_lift_paths():
    import inspect
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('self._r46_A_floatbits_body_pass(') == 3
    assert src.count('self._r45_B_objboolcall_body_pass(') == 3


def test_pin_counts_match_scout_25_pin_subset():
    assert PINS['counts']['total'] == 25
    # The scout counts the two-row unitask body as two pins; our D_fire list
    # groups them into one MethodDef entry with two changed_lines.
    n_fire_rows = sum(len(p['changed_lines']) for p in PINS['D_fire'])
    n_others = sum(len(PINS[k]) for k in (
        'D_decline', 'D_control_zero_declaration',
        'control_zero_declaration', 'control_r46A_assignment_not_declaration',
        'control_r46B_bool_home', 'candidate_G_sample'))
    assert n_fire_rows + n_others == 25
    assert n_fire_rows == 3
    assert len({(p['fixture'], p['mi']) for p in FIRE}) == 2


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


def test_decide_truth_table_and_forbidden_keys():
    f = dict(own_float_home=True, plain_decimal_rhs=True,
             not_zero_or_one=True, short_finite_float_bits=True,
             native_imm_matches=True)
    assert FB.decide(f) is True
    for key in FB.ALLOWED_KEYS:
        q = dict(f); q[key] = False
        assert FB.decide(q) is False
    for q in (dict(f, va='0x1810a87c0'), dict(f, mi=28821),
              dict(f, method_name='Foo'), dict(f, source_text='x'),
              {k: v for k, v in f.items() if k != 'native_imm_matches'}):
        with pytest.raises(ValueError):
            FB.decide(q)


def test_shortest_round_trip_literal_is_1_0f():
    assert FB.float_bits(0x3F800000) == '1.0f'
    assert FB.float_bits(0) is None and FB.float_bits(1) is None
    assert FB.float_bits(2) is None             # subnormal: the over-wide decline
    assert FB.float_bits(0x7F800000) is None    # +inf
    assert FB.float_bits(0xFF800000) is None    # -inf / negative
    assert FB.float_bits(0x80000000) is None    # negative zero
    assert FB.float_bits(4294967296) is None    # out of uint32 range


def test_declaration_form_matches_scout_rule_exactly():
    rule = _load_scout_rule()
    bodies = [
        ['float real255 = 1065353216;'],
        ['float real11 = 1065353216;', 'float real1 = 0;'],
        ['float real255 = 0;'], ['float real255 = 1;'],
        ['float real14 = 2;'],
        ['float real255 = 0x3F800000;'],
        ['float real255 = 1065353216f;'],
        ['float real255 = 1065353216u;'],
        ['int num2 = 1065353216;'],
        ['object obj1 = 1065353216;'],
        ['float real255 = 4294967296;'],
    ]
    for b in bodies:
        pf, pd = FB.classify(b)
        sf, sd = rule.classify(b)
        assert [(x['line'], x['v'], x['new_rhs']) for x in pf] == \
               [(x['line'], x['v'], x['new_rhs']) for x in sf], b
        assert [x['reason'] for x in pd] == [x['reason'] for x in sd], b


def test_declination_gates_in_classify():
    # 0/1 exact conversions, hex/suffixed RHS, subnormal 2, and non-float homes
    # all decline; declaration-form 0x3F800000 fires.
    fires, declines = FB.classify([
        'float real255 = 1065353216;', 'float real1 = 0;', 'float real2 = 1;',
        'float real14 = 2;', 'float real3 = 0x3F800000;',
        'float real4 = 1065353216f;', 'int num2 = 1065353216;',
        'object obj5 = 1065353216;'])
    assert [(f['line'], f['new_rhs']) for f in fires] == [(0, '1.0f')]
    assert [d['reason'] for d in declines] == [
        'zero_or_one_int_is_exact', 'zero_or_one_int_is_exact',
        'not_short_finite_float_bits']


def test_r46A_assignment_rule_not_widened():
    # The r46-A whole-statement assignment shape is still present and unchanged;
    # r47-D only adds the declaration shape and never strips in the ASSIGN branch.
    fires, _ = FB.classify(['float real3;', 'real3 = 1065353216;'])
    assert [(f['line'], f['new_rhs']) for f in fires] == [(1, '1.0f')]
    assert not FB.classify(['int num3;', 'num3 = 1065353216;'])[0]


def test_synthetic_rewrite_declaration_form_with_own_native_proof(monkeypatch):
    monkeypatch.setattr(FB, 'HAVE_ICED', True)
    monkeypatch.setattr(FB, '_IMM_KINDS', frozenset(('imm',)))
    m = object()
    body = ['float real255 = 1065353216;']
    # no own immediate -> byte-identical
    assert FB.rewrite_float_bit_pattern_literals(
        _StubDec(m, []), m, body) is body
    # proved own immediate -> only the RHS token changes
    assert FB.rewrite_float_bit_pattern_literals(
        _StubDec(m, [_StubIns(0x3F800000)]), m, body) == ['float real255 = 1.0f;']
    assert body == ['float real255 = 1065353216;']  # input never mutated
    # wrong extent owner -> decline
    assert FB.rewrite_float_bit_pattern_literals(
        _StubDec(object(), [_StubIns(0x3F800000)]), m, body) is body


def test_synthetic_rewrite_declines_overwide_and_nonstrings(monkeypatch):
    monkeypatch.setattr(FB, 'HAVE_ICED', True)
    monkeypatch.setattr(FB, '_IMM_KINDS', frozenset(('imm',)))
    m = object()
    insns = [_StubIns(0x3F800000), _StubIns(2)]
    for b in (['float real14 = 2;'], ['float real255 = 0;'],
              ['float real255 = 1;'], ['float real255 = 0x3F800000;'],
              ['float real255 = 1065353216f;'], ['int num2 = 1065353216;'],
              ['object obj1 = 1065353216;']):
        assert FB.rewrite_float_bit_pattern_literals(
            _StubDec(m, insns), m, b) is b, b


def test_forbidden_inputs_cannot_enter_decision():
    import inspect
    # classify/rewrite have no context slot for VA/name/MI/source text.
    assert list(inspect.signature(FB.classify).parameters) == ['body']
    assert list(inspect.signature(FB.rewrite_float_bit_pattern_literals).parameters) == \
        ['decompiler', 'm', 'body']
    f = dict(own_float_home=True, plain_decimal_rhs=True,
             not_zero_or_one=True, short_finite_float_bits=True,
             native_imm_matches=True)
    for bad in ('source_text', 'va', 'sample_constant', 'majority',
                'candidate_order', 'owner_identity', 'method_name',
                'field_name', 'mi_row', 'unrelated_raw_bytes'):
        with pytest.raises(ValueError):
            FB.decide(dict(f, **{bad: 'x'}))


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/floatbits.py', ROOT / 'il2cpp/dec/build.py',
              ROOT / 'tests/r47_D_pins.json', Path(__file__),
              EVID / 'ab_result.json', EVID / 'verdict.json'):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


# ---------------------------------------------------------------------------
# 2. evidence artifact + Roslyn value proof
# ---------------------------------------------------------------------------

def test_evidence_all_checks_pass():
    assert AB['all_ok'] is True
    assert AB['base_head'] == PINS['base_head']
    assert len(AB['results']) == 2 + 1 + 15   # 2 fire MI, 1 decline, 15 control rows
    assert all(r['ok'] for r in AB['results'])
    cr = json.loads((EVID / 'compilecheck' / 'compile_results.json').read_text(
        encoding='utf-8'))
    assert cr['old']['codes'] == ['CS0020'] and not cr['old']['clean']
    assert cr['new']['clean'] and cr['control']['clean']
    assert cr['v2_old']['clean'] and cr['v2_naive']['codes'] == ['CS0020']


# ---------------------------------------------------------------------------
# 3. real fixtures: base vs impl, only the proved declaration lines change
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('p', FIRE, ids=[str(p['mi']) for p in FIRE])
def test_r47_D_fire_line_granular_ab(p):
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, insns = _relift(CAND, fid, mi, va)
    assert len(old) == len(new)
    diffs = [i for i in range(len(old)) if old[i] != new[i]]
    assert diffs == p['changed_lines'], (mi, diffs)
    for i in diffs:
        assert old[i].strip() == p['old_line']
        assert new[i].strip() == p['new_line']
    from il2cpp.dec import floatbits as fresh_FB
    assert p['native_imm'] in fresh_FB.native_immediates(insns)


def test_r47_D_decline_subnormal_ab():
    p = DECLINE[0]
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, insns = _relift(BASE, fid, mi, va)
    new, _ = _relift(CAND, fid, mi, va)
    assert new == old
    assert _has(new, p['expect_line'])
    from il2cpp.dec import floatbits as fresh_FB
    assert p['expect_imm'] in fresh_FB.native_immediates(insns)


@pytest.mark.parametrize('p', CONTROL, ids=[
    '%s_%d' % (p['fixture'][:3], p['mi']) for p in CONTROL])
def test_r47_D_control_byte_identical(p):
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, _ = _relift(CAND, fid, mi, va)
    # mi26580 is a non-D body but carries r49-D1's accepted `0f` -> `0`
    # assignment repair on its own integral home; that exact token change
    # is the only permitted difference.
    if 'd1_expect_changed_lines' in p:
        diffs = [i for i in range(len(old)) if old[i] != new[i]]
        assert diffs == p['d1_expect_changed_lines'], (mi, diffs)
        for i in diffs:
            assert old[i].strip() == p['d1_old_line'], (mi, i, old[i])
            assert new[i].strip() == p['d1_new_line'], (mi, i, new[i])
    else:
        assert new == old, (p['rule'] if 'rule' in p else '', mi)
    if 'line' in p:
        if isinstance(p['line'], int):
            assert str(new[p['line']]).strip() == str(p['text']).strip()
        else:
            assert _has(new, p['line'])


def test_r47_D_revert_detector_old_spelling_restored():
    fid, mi, va = FIRE[1]['fixture'], FIRE[1]['mi'], FIRE[1]['va']
    _fresh_modules(CAND)
    fresh_FB = importlib.import_module('il2cpp.dec.floatbits')
    fresh_FB.rewrite_float_bit_pattern_literals = lambda dec, m, body: body
    body, _ = _relift_current(fid, mi, va, CAND)
    assert _has(body, FIRE[1]['old_line'])
    assert not _has(body, FIRE[1]['new_line'])
