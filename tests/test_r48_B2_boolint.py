"""r48-B2 pins: declaration-form bool home holding an out-of-domain decimal.

r46-B retypes a whole-statement assignment `flag3 = 6;` on a proved bool home.
r48-B2 adds exactly ONE shape on the same final-render choke in
il2cpp/dec/boolint.py: `bool flag3 = 6;` carries the declaration's trailing `;`
in the `_DECL` RHS capture, so the branch strips exactly that one `;` before the
out-of-domain decimal / native-immediate facts, adds the single-declaration and
all-int-compatible-uses gates from the scout's candidate_bool_decl/rule.py, and
re-spells ONLY that declaration's `bool` token to `int`.  The shipped
assignment-form rule (including its five-key `decide` and `uses_of`) is
untouched; every other line and every declined body stays byte-identical.

Inputs are only this body's own declaration/RHS tokens and this MethodDef's own
decoded extent.  No VA, name, MI, sample constant, source text, majority or
unrelated byte reaches a decision.  Every real-fixture lift below uses a FRESH
module generation and a private per-Il2Cpp ``_synthetic_allocator``; an autouse
fixture restores the collection-time module generation after each test.
"""
import importlib
import importlib.util
import inspect
import json
import os
import sys
from pathlib import Path

import pytest

from il2cpp.dec import boolint as BI
from il2cpp.dec.build import _BuildMixin

# Revert detectors: the r46-B seam and all B2 helpers must be present.
assert hasattr(_BuildMixin, '_r46_B_bool_int_body_pass'), \
    'r46-B product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'homes_of', 'uses_of',
              'classify', 'native_imms32', 'rewrite_bool_int_homes',
              '_DECL_ALLOWED_KEYS', 'decide_declaration',
              'classify_declaration', '_int_compatible_uses'):
    assert hasattr(BI, _name), 'boolint helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(os.environ.get(
    'IL2CSHARP_FIXTURE_ROOT', r'E:\desktop\work\LimbusDecompile\il2csharp'))
BASE = Path(os.environ.get('R48_B2_BASE_WT', r'C:\Temp\_r48_B2_base_t187wt'))
CAND = ROOT
SCOUT = MAIN / 'validation_reports' / 'r48_scout'
EVID = ROOT / 'validation_reports' / 'r48_B2'
if not (EVID / 'ab_result.json').is_file():
    EVID = MAIN / 'validation_reports' / 'r48_B2'
PINS = json.loads((ROOT / 'tests' / 'r48_B2_pins.json').read_text(encoding='utf-8'))
AB = json.loads((EVID / 'ab_result.json').read_text(encoding='utf-8'))
ALL = PINS['pins']
FIRE = [p for p in ALL if p['role'] == 'b2_fire']
BY_IDENT = {(p['fixture'], p['mi'], p['va']): p for p in ALL}

FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}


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
        pytest.skip('r48-B2 fixture absent: %s' % fid)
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
    """Load the scout's declaration-form B2 rule verbatim."""
    spec = importlib.util.spec_from_file_location(
        'scout_rule_B2', SCOUT / 'candidate_bool_decl' / 'rule.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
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
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('self._r46_B_bool_int_body_pass(') == 3
    assert src.count('self._r46_A_floatbits_body_pass(') == 3


def test_pin_counts_match_scout_12_pin_subset():
    assert len(ALL) == PINS['counts']['total'] == 12
    assert PINS['base_head'] == AB['base_head']
    assert len(AB['results']) == 12
    assert all(r['ok'] for r in AB['results'])
    assert AB['all_ok'] and AB['head_ok']
    assert len(FIRE) == 1 and FIRE[0]['mi'] == 89665


def test_both_decision_key_sets_exact_and_forbidden_disjoint():
    assert len(BI.ALLOWED_KEYS) == 5
    assert len(BI._DECL_ALLOWED_KEYS) == 6
    assert not (set(BI.ALLOWED_KEYS) & set(BI.FORBIDDEN))
    assert not (set(BI._DECL_ALLOWED_KEYS) & set(BI.FORBIDDEN))
    assert set(BI._DECL_ALLOWED_KEYS) == {
        'bool_home', 'out_of_domain_decimal', 'int_compatible_uses',
        'single_declaration', 'fresh', 'native_imm_matches'}
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'field_name', 'sample_constant', 'majority', 'candidate_order',
                'literal_value_identity', 'fixture_name'):
        assert bad in BI.FORBIDDEN
        assert bad not in BI.ALLOWED_KEYS and bad not in BI._DECL_ALLOWED_KEYS


def test_decide_truth_tables_and_forbidden_keys():
    five = dict(bool_home=True, out_of_domain_decimal=True,
                no_boolean_context_use=True, fresh=True, native_imm_matches=True)
    assert BI.decide(five) is True
    for key in BI.ALLOWED_KEYS:
        q = dict(five); q[key] = False
        assert BI.decide(q) is False
    six = dict(bool_home=True, out_of_domain_decimal=True,
               int_compatible_uses=True, single_declaration=True, fresh=True,
               native_imm_matches=True)
    assert BI.decide_declaration(six) is True
    for key in BI._DECL_ALLOWED_KEYS:
        q = dict(six); q[key] = False
        assert BI.decide_declaration(q) is False
    for q in (dict(six, va='0x1818bc1f0'), dict(six, mi=89665),
              dict(six, method_name='Validate'), dict(six, source_text='x'),
              dict(six, sample_constant=6),
              {k: v for k, v in six.items() if k != 'native_imm_matches'}):
        with pytest.raises(ValueError):
            BI.decide_declaration(q)


def test_int_compatible_uses_rejects_every_boolean_context():
    bool_homes = {'flag3', 'flag4'}
    cases = [
        (['bool flag3 = 6;', 'if (flag3) { x = 1; }'], 'boolean_head'),
        (['bool flag3 = 6;', 'while (flag3) { x = 1; }'], 'boolean_head'),
        (['bool flag3 = 6;', 'x = !flag3;'], 'bang'),
        (['bool flag3 = 6;', 'x = flag3 && y;'], 'shortcircuit_or_ternary'),
        (['bool flag3 = 6;', 'x = flag3 || y;'], 'shortcircuit_or_ternary'),
        (['bool flag3 = 6;', 'x = flag3 ? 1 : 2;'], 'shortcircuit_or_ternary'),
        (['bool flag3 = 6;', 'flag3 = true;'], 'bool_literal_assign'),
        (['bool flag3 = 6;', 'bool flag4 = flag3;'], 'bool_copy'),
        (['bool flag3 = 6;', 'flag4 = flag3;', 'bool flag4;'], 'bool_copy'),
    ]
    for body, reason in cases:
        ok, why = BI._int_compatible_uses(body, 'flag3', bool_homes)
        assert not ok and why[1] == reason, (body, why)
    # An int-context consumer is fine (the real fire body's shape).
    assert BI._int_compatible_uses(
        ['bool flag3 = 6;', 'int flag2 = flag3;', 'flag2 = flag3;'],
        'flag3', bool_homes) == (True, None)


def test_single_declaration_and_zero_one_gates():
    assert BI._single_declaration(['bool flag3 = 6;'], 'flag3') is True
    assert BI._single_declaration(
        ['bool flag3 = 6;', 'bool flag3 = 7;'], 'flag3') is False
    fires, declines = BI.classify_declaration([
        'bool flag3 = 6;', 'bool flag3 = 7;'])
    assert fires == []
    assert [d['reason'] for d in declines] == [
        'multiple_declarations', 'multiple_declarations']
    fires, declines = BI.classify_declaration([
        'bool a = 0;', 'bool b = 1;'])
    assert fires == []
    assert [d['reason'] for d in declines] == [
        'zero_or_one_is_legal_bool', 'zero_or_one_is_legal_bool']


def test_declaration_classify_matches_scout_rule_exactly():
    rule = _load_scout_rule()
    bodies = [
        ['bool flag3 = 6;'],
        ['    bool flag3 = 6;', '    flag2 = flag3;'],
        ['int flag2;', 'bool flag3 = 6;', 'flag2 = flag3;'],
        ['bool flag3 = 4;'], ['bool flag3 = 0;'], ['bool flag3 = 1;'],
        ['bool flag3 = 6;', 'bool flag3 = 7;'],
        ['bool flag3 = 6;', 'if (flag3) { x = 1; }'],
        ['bool flag3 = 6;', 'x = !flag3;'],
        ['bool flag3 = 6;', 'x = flag3 && y;'],
        ['bool flag3 = 6;', 'x = flag3 ? 1 : 2;'],
        ['bool flag3 = 6;', 'flag3 = true;'],
        ['bool flag3 = 6;', 'bool flag4 = flag3;'],
        ['bool flag3 = 6;', 'int flag4 = flag3;'],
        ['bool flag3 = 0x6;'], ['bool flag3 = 6u;'],
        ['static bool flag3 = 6;'], ['bool flag3 = 6; // trailing'],
        ['bool flag3 = 6; x = 1;'], ['bool flag3;', 'flag3 = 6;'],
        ['int flag3 = 6;'], ['object flag3 = 6;'],
        ['bool flag3 = -6;'], ['bool flag3 = 6 ;  '],
        ['bool flag100 = 160;', 'bool flag170 = 173;',
         'bool flag170 = 8203;'],
    ]
    for b in bodies:
        pf, pd = BI.classify_declaration(b)
        sf, sd = rule.classify(b)
        assert [(x['line'], x['name'], x['v'], x['text']) for x in pf] == \
               [(x['line'], x['name'], x['v'], x['text']) for x in sf], b
        assert [x['reason'] for x in pd] == [x['reason'] for x in sd], b


def test_shipped_assignment_form_not_widened():
    # The five-key gate and the assignment-form uses_of remain the shipped ones.
    fires, _ = BI.classify(['bool flag3;', 'flag3 = 6;'])
    assert len(fires) == 1 and fires[0]['values'] == [6]
    assert BI.decide.__doc__.startswith('The r46-B gate')
    assert BI.decide_declaration.__doc__.startswith('The r48-B2 six-key AND')
    # A bool copy declines in the NEW decl branch but the shipped five-key
    # assignment recognizer keeps its own (unchanged) uses_of semantics.
    assert BI.classify_declaration(
        ['bool flag3 = 6;', 'bool flag4 = flag3;'])[0] == []


def test_synthetic_rewrite_declaration_with_own_native_proof(monkeypatch):
    monkeypatch.setattr(BI, 'HAVE_ICED', True)
    monkeypatch.setattr(BI, '_IMM_KINDS', frozenset(('imm',)))
    m = object()
    body = ['bool flag3 = 6;']
    # No own immediate -> byte-identical (native gate).
    assert BI.rewrite_bool_int_homes(_StubDec(m, []), m, body) is body
    # Incorrect extent owner -> byte-identical.
    assert BI.rewrite_bool_int_homes(
        _StubDec(object(), [_StubIns(6)]), m, body) is body
    # Own immediate -> only the declaration's bool token changes.
    assert BI.rewrite_bool_int_homes(
        _StubDec(m, [_StubIns(6)]), m, body) == ['int flag3 = 6;']
    assert body == ['bool flag3 = 6;']  # input list never mutated


def test_synthetic_rewrite_declines_all_controls(monkeypatch):
    monkeypatch.setattr(BI, 'HAVE_ICED', True)
    monkeypatch.setattr(BI, '_IMM_KINDS', frozenset(('imm',)))
    m = object()
    # 4 is deliberately absent from this extent: the `= 4;` row must decline
    # on the native gate exactly as mi29814/mi40465 do in the real fixtures.
    insns = [_StubIns(6), _StubIns(5)]
    for b in (['bool flag3 = 4;'], ['bool a = 0;'], ['bool a = 1;'],
              ['bool a = 0x6;'], ['bool a = 6u;'], ['int a = 6;'],
              ['object a = 6;'], ['bool a = 6;', 'bool a = 7;'],
              ['bool a = 6;', 'if (a) { x = 1; }'],
              ['bool a = 6;', 'bool b = a;', 'bool b;']):
        assert BI.rewrite_bool_int_homes(_StubDec(m, insns), m, b) is b, b


def test_forbidden_inputs_cannot_enter_decision():
    assert list(inspect.signature(BI.classify_declaration).parameters) == ['body']
    assert list(inspect.signature(BI.rewrite_bool_int_homes).parameters) == \
        ['decompiler', 'm', 'body']
    assert list(inspect.signature(BI.decide_declaration).parameters) == ['facts']
    six = dict(bool_home=True, out_of_domain_decimal=True,
               int_compatible_uses=True, single_declaration=True, fresh=True,
               native_imm_matches=True)
    for bad in ('source_text', 'va', 'sample_constant', 'majority',
                'candidate_order', 'owner_identity', 'method_name',
                'field_name', 'mi_row', 'unrelated_raw_bytes'):
        with pytest.raises(ValueError):
            BI.decide_declaration(dict(six, **{bad: 'x'}))


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/boolint.py', ROOT / 'il2cpp/dec/build.py',
              ROOT / 'tests/r48_B2_pins.json', Path(__file__),
              EVID / 'ab_result.json', EVID / 'verdict.json'):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


# ---------------------------------------------------------------------------
# 2. evidence artifact + Roslyn proof
# ---------------------------------------------------------------------------

def test_roslyn_value_proof():
    cr = json.loads((EVID / 'compilecheck' / 'compile_results.json').read_text(
        encoding='utf-8'))
    assert cr['fire_old']['codes'] == ['CS0029'] and not cr['fire_old']['clean']
    assert cr['fire_new']['clean'] and cr['control']['clean']
    assert cr['old']['codes'] == ['CS0019', 'CS0029'] and not cr['old']['clean']
    assert cr['new']['clean']


# ---------------------------------------------------------------------------
# 3. real fixtures: base vs impl, only the proved declaration line changes
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('p', FIRE, ids=[str(p['mi']) for p in FIRE])
def test_r48_B2_fire_line_granular_ab(p):
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, insns = _relift(CAND, fid, mi, va)
    assert len(old) == len(new)
    diffs = [i for i in range(len(old)) if old[i] != new[i]]
    assert diffs == p['b2_expect_changed_lines'], (mi, diffs)
    for i in diffs:
        assert old[i].strip() == p['old_line']
        assert new[i].strip() == p['new_line']
    from il2cpp.dec import boolint as fresh_BI
    assert p['native_imm'] in fresh_BI.native_imms32(insns)


@pytest.mark.parametrize('p', [p for p in ALL if p not in FIRE],
                         ids=['%s_%d' % (p['fixture'][:3], p['mi']) for p in ALL
                              if p not in FIRE])
def test_r48_B2_decline_and_control_byte_identical(p):
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, _ = _relift(CAND, fid, mi, va)
    # These pins are non-B2 bodies. The two `u_fire` pins legitimately carry
    # r48-U's accepted uint-range narrowing on their own literal lines; only
    # those exact token changes are permitted here, never any B2 change.
    if 'u_expect_changed_lines' in p:
        diffs = [i for i in range(len(old)) if old[i] != new[i]]
        assert diffs == p['u_expect_changed_lines'], (mi, diffs)
        for i, before, after in zip(diffs, p['u_old_lines'], p['u_new_lines']):
            assert old[i].strip() == before, (mi, i, old[i])
            assert new[i].strip() == after, (mi, i, new[i])
        return
    assert new == old, (mi, p['rule'], p['role'])


def test_r48_B2_revert_detector_old_spelling_restored():
    p = FIRE[0]
    fid, mi, va = p['fixture'], p['mi'], p['va']
    _fresh_modules(CAND)
    fresh_BI = importlib.import_module('il2cpp.dec.boolint')
    fresh_BI.rewrite_bool_int_homes = lambda dec, m, body: body
    body, _ = _relift_current(fid, mi, va, CAND)
    assert _has(body, p['old_line'])
    assert not _has(body, p['new_line'])
