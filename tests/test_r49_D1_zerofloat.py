"""r49-D1 pins: integral-home ``NAME = 0f;`` assignment -> ``NAME = 0;``.

The new sibling module ``il2cpp/dec/zerofloat.py`` re-SPELLS only the RHS token
of a proved whole-statement assignment into a non-float integral home
(``num1 = 0f;`` -> ``num1 = 0;``).  fix 97b normalizes the DECLARATION form
only; the assignment form has no declaration token and stays CS0266/CS0029.
``0f`` and ``0`` are the same zero in every numeric type, so only that token
changes; a zero-producing instruction in this MethodDef's own decoded extent
is required.  Float/double/object/string/bool homes, declarations and every
non-numeric home stay byte-identical.

Every real-fixture lift below uses a FRESH module generation and a private
per-Il2Cpp ``_synthetic_allocator``; an autouse fixture restores the
collection-time module generation after each test.  The 25 pins are the
scout's representative subset (6 D1 fires by home type, 3 D1 controls,
10 A1 witness/decline controls and 6 bounded-disproof controls).
"""
import importlib
import importlib.util
import inspect
import json
import os
import sys
from pathlib import Path

import pytest

from il2cpp.dec import zerofloat as Z
from il2cpp.dec.build import _BuildMixin

# Revert detector: new module + new outermost choke present in all lift paths.
assert hasattr(_BuildMixin, '_r49_D1_zerofloat_body_pass'), \
    'r49-D1 product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'homes_of', 'classify',
              'native_facts', 'spelling', 'rewrite_zero_float_assignments'):
    assert hasattr(Z, _name), 'zerofloat helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(os.environ.get(
    'IL2CSHARP_FIXTURE_ROOT', r'E:\desktop\work\LimbusDecompile\il2csharp'))
BASE = Path(os.environ.get('R49_D1_BASE_WT', r'C:\Temp\_r49_D1_base_t193wt'))
CAND = ROOT
SCOUT = MAIN / 'validation_reports' / 'r49_scout'
if not (SCOUT / 'candidate_D1' / 'rule.py').is_file():
    SCOUT = ROOT / 'validation_reports' / 'r49_scout'
EVID = ROOT / 'validation_reports' / 'r49_D1'
if not (EVID / 'ab_result.json').is_file():
    EVID = MAIN / 'validation_reports' / 'r49_D1'
PINS = json.loads((ROOT / 'tests' / 'r49_D1_pins.json').read_text(encoding='utf-8'))
AB = json.loads((EVID / 'ab_result.json').read_text(encoding='utf-8'))
PARITY = json.loads((EVID / 'parity.json').read_text(encoding='utf-8'))
VERDICT = json.loads((EVID / 'verdict.json').read_text(encoding='utf-8'))
FIRE = PINS['D1_fire']
OTHER = PINS['other_control']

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
        pytest.skip('r49-D1 fixture absent: %s' % fid)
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
    """Load the scout's rule.py by path (no package import)."""
    spec = importlib.util.spec_from_file_location(
        'scout_rule_D1', SCOUT / 'candidate_D1' / 'rule.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _StubDec:
    def __init__(self, m, insns):
        self._r30_extent = (m, insns)


class _StubImmIns:
    op_count = 1

    def __init__(self, imm):
        self._imm = imm

    def op_kind(self, k):
        return 'imm'

    def immediate(self, k):
        return self._imm


class _StubXorIns:
    op_count = 0

    def __str__(self):
        return 'xor r15d, r15d'


# ---------------------------------------------------------------------------
# 1. seam / decision-key discipline / exact scout mirror (no fixture needed)
# ---------------------------------------------------------------------------

def test_seam_wired_in_all_three_lift_paths():
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('self._r49_D1_zerofloat_body_pass(') == 3
    assert src.count('self._r48_U_narrowuint_body_pass(') == 3


def test_pin_counts_match_scout_25_pin_subset():
    assert PINS['counts'] == {'D1_fire': 6, 'other_control': 19, 'total': 25}
    assert len(FIRE) == 6 and len(OTHER) == 19
    assert sum(len(p['changed_lines']) for p in FIRE) == 11
    assert len({(p['fixture'], p['mi'], p['va']) for p in FIRE + OTHER}) == 24


def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(Z.ALLOWED_KEYS) == {
        'nonfloat_integral_home', 'zero_float_spelling',
        'native_zero_witness', 'fresh'}
    assert not (set(Z.ALLOWED_KEYS) & set(Z.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'field_name', 'sample_constant', 'majority', 'candidate_order',
                'file_name', 'tree_name', 'fixture_name'):
        assert bad in Z.FORBIDDEN and bad not in Z.ALLOWED_KEYS


def test_decide_truth_table_and_forbidden_keys():
    f = dict(nonfloat_integral_home=True, zero_float_spelling=True,
             native_zero_witness=True, fresh=True)
    assert Z.decide(f) is True
    for key in Z.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert Z.decide(q) is False
    for q in (dict(f, va='0x180e3a950'), dict(f, mi=1303),
              dict(f, method_name='Foo'), dict(f, source_text='x'),
              {k: v for k, v in f.items() if k != 'native_zero_witness'}):
        with pytest.raises(ValueError):
            Z.decide(q)


def test_classify_matches_scout_rule_exactly():
    rule = _load_scout_rule()
    bodies = [
        ['int num1 = obj7;', 'num1 = 0f;'],
        ['ushort num4;', 'num4 = 0F;'],
        ['byte b1 = 0;', 'b1 = 0d;'],
        ['long n = 0;', 'n = 0D;'],
        ['float f = 0f;', 'f = 0f;'],
        ['double d = 0;', 'd = 0f;'],
        ['object o = 0;', 'o = 0f;'],
        ['string s = null;', 's = 0f;'],
        ['bool flag = false;', 'flag = 0f;'],
        ['int x = 0f;'],                      # declaration: fix 97b owns it
        ['num1 == 0f;'],                      # comparison, not assignment
        ['num1 += 0f;'],                      # compound, not assignment
        ['num1 = 0.0f;'],                     # not the exact zero token
        ['// num1 = 0f;'],                    # comment
        ['int num1 = obj7;', 'num1 = 0f; // keep'],
    ]
    for b in bodies:
        pf, pd = Z.classify(b, {0}, {'xor'})
        sf, sd = rule.classify_d1(b, {0}, {'xor'})
        key = lambda xs: [(x['line'], x.get('name'), x.get('rhs'),
                           x.get('reason'), x['text']) for x in xs]
        assert key(pf) == key(sf), b
        assert key(pd) == key(sd), b


def test_classify_respects_zero_witness_and_home():
    body = ['int num1 = obj7;', 'num1 = 0f;']
    fires, declines = Z.classify(body, {0}, {'xor'})
    assert [(f['line'], f['home'], f['rhs']) for f in fires] == [(1, 'int', '0f')]
    assert declines == []
    fires, declines = Z.classify(body, {5}, {'mov'})
    assert fires == [] and [d['reason'] for d in declines] == ['no_native_zero']


def test_synthetic_rewrite_own_native_proof(monkeypatch):
    monkeypatch.setattr(Z, 'HAVE_ICED', True)
    monkeypatch.setattr(Z, '_IMM_KINDS', frozenset(('imm',)))
    m = object()
    body = ['int num1 = obj7;', 'num1 = 0f;']
    # no own zero witness -> byte-identical
    assert Z.rewrite_zero_float_assignments(_StubDec(m, []), m, body) is body
    # zero immediate -> only that RHS token changes; input never mutated
    assert Z.rewrite_zero_float_assignments(
        _StubDec(m, [_StubImmIns(0)]), m, body) == \
        ['int num1 = obj7;', 'num1 = 0;']
    assert body == ['int num1 = obj7;', 'num1 = 0f;']
    # xor register-zeroing witness also fires
    assert Z.rewrite_zero_float_assignments(
        _StubDec(m, [_StubXorIns()]), m, body)[1] == 'num1 = 0;'
    # wrong extent owner -> decline
    assert Z.rewrite_zero_float_assignments(
        _StubDec(object(), [_StubImmIns(0)]), m, body) is body


def test_synthetic_rewrite_declines_other_homes(monkeypatch):
    monkeypatch.setattr(Z, 'HAVE_ICED', True)
    monkeypatch.setattr(Z, '_IMM_KINDS', frozenset(('imm',)))
    m = object()
    insns = [_StubImmIns(0)]
    for b in (['float f = 0;', 'f = 0f;'], ['double d = 0;', 'd = 0f;'],
              ['object o = null;', 'o = 0f;'], ['string s = null;', 's = 0f;'],
              ['bool flag = false;', 'flag = 0f;'],
              ['int num1 = 0f;'], ['num1 == 0f;'], ['num1 += 0f;']):
        assert Z.rewrite_zero_float_assignments(_StubDec(m, insns), m, b) is b, b


def test_forbidden_inputs_cannot_enter_decision():
    assert list(inspect.signature(Z.classify).parameters) == \
        ['body', 'imms32', 'ops']
    assert list(inspect.signature(Z.rewrite_zero_float_assignments).parameters) == \
        ['decompiler', 'm', 'body']
    f = dict(nonfloat_integral_home=True, zero_float_spelling=True,
             native_zero_witness=True, fresh=True)
    for bad in ('source_text', 'va', 'sample_constant', 'majority',
                'candidate_order', 'owner_identity', 'method_name',
                'field_name', 'mi_row', 'unrelated_raw_bytes'):
        with pytest.raises(ValueError):
            Z.decide(dict(f, **{bad: 'x'}))


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/zerofloat.py', ROOT / 'il2cpp/dec/build.py',
              ROOT / 'tests/r49_D1_pins.json', Path(__file__),
              EVID / 'ab_result.json', EVID / 'parity.json',
              EVID / 'verdict.json'):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


# ---------------------------------------------------------------------------
# 2. evidence artifacts + Roslyn value proof
# ---------------------------------------------------------------------------

def test_evidence_all_checks_pass():
    assert AB['all_ok'] is True
    assert AB['base_head'] == PINS['base_head']
    assert AB['pins'] == 25 and len(AB['results']) == 25
    assert all(r['ok'] for r in AB['results'])
    assert AB['fire_count'] == 6 and AB['byte_identical_others'] is True
    assert (PARITY['corpus_shape_rows'], PARITY['fires'], PARITY['declines'],
            PARITY['classify_mismatches']) == (5023, 39, 0, 0)
    assert PARITY['ab_mismatch_count'] == 0
    assert PARITY['all_fires_have_native_zero'] is True
    assert PARITY['mutation_changed'] == []
    assert VERDICT['all_ok'] is True
    cr = json.loads((EVID / 'compilecheck' / 'compile_results.json').read_text(
        encoding='utf-8'))
    assert cr['old_uncompilable'] and cr['d1_old']['codes'] == ['CS0266']
    assert cr['new_clean'] and not cr['d1_new']['codes']
    assert cr['control_clean']


# ---------------------------------------------------------------------------
# 3. real fixtures: base vs impl, only the proved lines change
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('p', FIRE, ids=[str(p['mi']) for p in FIRE])
def test_r49_D1_fire_line_granular_ab(p):
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, insns = _relift(CAND, fid, mi, va)
    assert len(old) == len(new)
    diffs = [i for i in range(len(old)) if old[i] != new[i]]
    assert diffs == p['changed_lines'], (mi, diffs)
    for n, i in enumerate(diffs):
        assert old[i].strip() == p['old_lines'][n]
        assert new[i].strip() == p['new_lines'][n]
    from il2cpp.dec import zerofloat as fresh_Z
    nf = fresh_Z.native_facts(insns)
    assert nf['native_zero'] is True


@pytest.mark.parametrize('p', OTHER, ids=[
    '%s_%s_%d' % (p['rule'], p['role'][:3], p['mi']) for p in OTHER])
def test_r49_D1_other_pins_byte_identical(p):
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, _ = _relift(CAND, fid, mi, va)
    # These three pins are A1 fires: a body can legitimately carry A1's
    # low32 literal spelling while D1 declines. Only those exact lines may
    # differ here; no D1 token change is permitted.
    if 'a1_expect_changed_lines' in p:
        diffs = [i for i in range(len(old)) if old[i] != new[i]]
        assert diffs == p['a1_expect_changed_lines'], (mi, diffs)
        for i, before, after in zip(diffs, p['a1_old_lines'],
                                    p['a1_new_lines']):
            assert old[i].strip() == before, (mi, i, old[i])
            assert new[i].strip() == after, (mi, i, new[i])
        return
    assert new == old, (p['rule'], p['role'], mi)


def test_r49_D1_revert_detector_old_spelling_restored():
    p = FIRE[2]  # mi1303, two int-home assignment lines
    fid, mi, va = p['fixture'], p['mi'], p['va']
    _fresh_modules(CAND)
    fresh_Z = importlib.import_module('il2cpp.dec.zerofloat')
    fresh_Z.rewrite_zero_float_assignments = lambda dec, m, body: body
    body, _ = _relift_current(fid, mi, va, CAND)
    for want in p['old_lines']:
        assert any(str(x).strip() == want for x in body), want
    for want in p['new_lines']:
        assert not any(str(x).strip() == want for x in body), want
