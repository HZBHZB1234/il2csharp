"""r48-U pins: byte/ushort home with uint-range decimal -> unchecked cast.

The new sibling module `il2cpp/dec/narrowuint.py` re-SPELLS only the literal
token of a proved narrow-home line (`num4 = 4294967295;` ->
`num4 = unchecked((ushort)4294967295u);`).  The decision reads only this body's
own declaration homes / RHS tokens and this MethodDef's own decoded extent: the
32-bit immediate must be present and no native `imul` may appear (the FNV
wide-accumulator family needs widening, not narrowing).

Every real-fixture lift below uses a FRESH module generation and a private
per-Il2Cpp ``_synthetic_allocator``; an autouse fixture restores the
collection-time module generation after each test.  The 12 pins are the scout's
representative subset (2 U fires, 1 FNV decline, 9 non-U controls).
"""
import importlib
import importlib.util
import inspect
import json
import os
import sys
from pathlib import Path

import pytest

from il2cpp.dec import narrowuint as NU
from il2cpp.dec.build import _BuildMixin

# Revert detector: new module + new outermost choke present in all lift paths.
assert hasattr(_BuildMixin, '_r48_U_narrowuint_body_pass'), \
    'r48-U product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'homes_of', 'classify',
              'native_imms32', 'spelling', 'rewrite_narrow_uint_literals'):
    assert hasattr(NU, _name), 'narrowuint helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(os.environ.get(
    'IL2CSHARP_FIXTURE_ROOT', r'E:\desktop\work\LimbusDecompile\il2csharp'))
BASE = Path(os.environ.get('R48_U_BASE_WT', r'C:\Temp\_r48_U_base_t188wt'))
CAND = ROOT
SCOUT = MAIN / 'validation_reports' / 'r48_scout'
if not (SCOUT / 'candidate_ushort_narrow' / 'rule.py').is_file():
    SCOUT = ROOT / 'validation_reports' / 'r48_scout'
# Evidence is merged alongside the tests; when running from an isolated
# implementation worktree before merge, the worktree copy is used.
EVID = ROOT / 'validation_reports' / 'r48_U'
if not (EVID / 'ab_result.json').is_file():
    EVID = MAIN / 'validation_reports' / 'r48_U'
PINS = json.loads((ROOT / 'tests' / 'r48_U_pins.json').read_text(encoding='utf-8'))
AB = json.loads((EVID / 'ab_result.json').read_text(encoding='utf-8'))
PARITY = json.loads((EVID / 'parity.json').read_text(encoding='utf-8'))
MUT = json.loads((EVID / 'mutation_battery.json').read_text(encoding='utf-8'))
DET = json.loads((EVID / 'determinism.json').read_text(encoding='utf-8'))
FIRE = PINS['U_fire']
DECLINE = PINS['U_decline']
CONTROL = PINS['non_U_control']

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
        pytest.skip('r48-U fixture absent: %s' % fid)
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
        'scout_rule_U', SCOUT / 'candidate_ushort_narrow' / 'rule.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _has(body, text):
    want = str(text).strip()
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


class _StubImulIns:
    op_count = 0

    def __str__(self):
        return 'imul eax, ecx, 2166136261'

    def op_kind(self, k):
        return 'imm'

    def immediate(self, k):
        return 0


# ---------------------------------------------------------------------------
# 1. seam / decision-key discipline / exact scout mirror (no fixture needed)
# ---------------------------------------------------------------------------

def test_seam_wired_in_all_three_lift_paths():
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('self._r48_U_narrowuint_body_pass(') == 3
    assert src.count('self._r46_B_bool_int_body_pass(') == 3


def test_pin_counts_match_scout_12_pin_subset():
    assert PINS['counts'] == {'U_fire': 2, 'U_decline': 1,
                              'non_U_control': 9, 'total': 12}
    assert len(FIRE) == 2 and len(DECLINE) == 1 and len(CONTROL) == 9
    assert sum(len(p['changed_lines']) for p in FIRE) == 4
    assert len({(p['fixture'], p['mi']) for p in FIRE + DECLINE + CONTROL}) == 12


def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(NU.ALLOWED_KEYS) == {
        'narrow_home', 'out_of_range_decimal', 'native_imm_matches',
        'no_native_imul32', 'fresh'}
    assert not (set(NU.ALLOWED_KEYS) & set(NU.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'sample_constant', 'majority', 'candidate_order', 'tree_name'):
        assert bad in NU.FORBIDDEN and bad not in NU.ALLOWED_KEYS


def test_decide_truth_table_and_forbidden_keys():
    f = dict(narrow_home=True, out_of_range_decimal=True,
             native_imm_matches=True, no_native_imul32=True, fresh=True)
    assert NU.decide(f) is True
    for key in NU.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert NU.decide(q) is False
    for q in (dict(f, va='0x1810a87c0'), dict(f, mi=2514),
              dict(f, method_name='Foo'), dict(f, source_text='x'),
              {k: v for k, v in f.items() if k != 'native_imm_matches'}):
        with pytest.raises(ValueError):
            NU.decide(q)


def test_spelling_is_value_faithful_unchecked_cast():
    assert NU.spelling('ushort', 4294967295) == 'unchecked((ushort)4294967295u)'
    assert NU.spelling('byte', 4294967295) == 'unchecked((byte)4294967295u)'


def test_classify_matches_scout_rule_exactly():
    rule = _load_scout_rule()
    bodies = [
        ['ushort num4 = 4294967295;'],
        ['byte num2 = 4294967295;'],
        ['ushort num4;', 'num4 = 4294967295;'],
        ['char character1 = 2166136261;'],
        ['ushort num4 = 65535;'],
        ['ushort num4 = 0xffffffff;'],
        ['int num2 = 4294967295;'],
        ['float num2 = 4294967295;'],
        ['ushort num4 = 4294967295u;'],
        ['ushort a = 4294967295;', 'ushort a = 1;'],
        ['bool flag3 = 6;'],
    ]
    for b in bodies:
        pf, pd = NU.classify(b)
        sf, sd = rule.classify(b)
        assert [(x['line'], x['name'], x['type'], x['v'], x['text']) for x in pf] == \
               [(x['line'], x['name'], x['type'], x['v'], x['text']) for x in sf], b
        assert [(x['line'], x['reason'], x['text']) for x in pd] == \
               [(x['line'], x['reason'], x['text']) for x in sd], b


def test_decline_gates_in_classify():
    fires, declines = NU.classify([
        'ushort num4 = 4294967295;', 'byte num2 = 4294967295;',
        'ushort num5 = 65535;', 'ushort num6 = 0xffffffff;',
        'ushort num7 = 4294967295u;', 'int num8 = 4294967295;',
        'bool flag3 = 6;'])
    assert [(f['line'], f['type'], f['v']) for f in fires] == \
        [(0, 'ushort', 4294967295), (1, 'byte', 4294967295)]
    # hex/suffixed RHS, non-narrow homes and bool homes produce no decision row
    assert [d['reason'] for d in declines] == ['in_range']


def test_synthetic_rewrite_with_own_native_proof(monkeypatch):
    monkeypatch.setattr(NU, 'HAVE_ICED', True)
    monkeypatch.setattr(NU, '_IMM_KINDS', frozenset(('imm',)))
    m = object()
    body = ['ushort num4 = 4294967295;']
    # no own immediate -> byte-identical
    assert NU.rewrite_narrow_uint_literals(_StubDec(m, []), m, body) is body
    # proved own immediate -> only the literal token changes
    assert NU.rewrite_narrow_uint_literals(
        _StubDec(m, [_StubIns(0xFFFFFFFF)]), m, body) == \
        ['ushort num4 = unchecked((ushort)4294967295u);']
    assert body == ['ushort num4 = 4294967295;']  # input never mutated
    # wrong extent owner -> decline
    assert NU.rewrite_narrow_uint_literals(
        _StubDec(object(), [_StubIns(0xFFFFFFFF)]), m, body) is body


def test_synthetic_rewrite_declines_imul_and_other_shapes(monkeypatch):
    monkeypatch.setattr(NU, 'HAVE_ICED', True)
    monkeypatch.setattr(NU, '_IMM_KINDS', frozenset(('imm',)))
    m = object()
    # native imul present -> the whole body declines (FNV widening family)
    assert NU.rewrite_narrow_uint_literals(
        _StubDec(m, [_StubIns(0xFFFFFFFF), _StubImulIns()]), m,
        ['ushort num4 = 4294967295;']) == ['ushort num4 = 4294967295;']
    insns = [_StubIns(0xFFFFFFFF), _StubIns(2)]
    for b in (['ushort num4 = 65535;'], ['ushort num4 = 0xffffffff;'],
              ['ushort num4 = 4294967295u;'], ['int num8 = 4294967295;'],
              ['float num8 = 4294967295;'], ['bool flag3 = 6;']):
        assert NU.rewrite_narrow_uint_literals(_StubDec(m, insns), m, b) is b, b


def test_forbidden_inputs_cannot_enter_decision():
    assert list(inspect.signature(NU.classify).parameters) == ['body']
    assert list(inspect.signature(NU.rewrite_narrow_uint_literals).parameters) == \
        ['decompiler', 'm', 'body']
    f = dict(narrow_home=True, out_of_range_decimal=True,
             native_imm_matches=True, no_native_imul32=True, fresh=True)
    for bad in ('source_text', 'va', 'sample_constant', 'majority',
                'candidate_order', 'owner_identity', 'method_name',
                'field_name', 'mi_row', 'unrelated_raw_bytes'):
        with pytest.raises(ValueError):
            NU.decide(dict(f, **{bad: 'x'}))


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/narrowuint.py', ROOT / 'il2cpp/dec/build.py',
              ROOT / 'tests/r48_U_pins.json', Path(__file__),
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
    assert len(AB['results']) == 12
    assert all(r['ok'] for r in AB['results'])
    assert (PARITY['corpus_rows'], PARITY['classify_mismatches']) == (108498, 0)
    assert (PARITY['native_shape_rows'], PARITY['imul_declined_rows'],
            PARITY['changed_lines'], PARITY['changed_methoddefs']) == \
        (70, 48, 22, 20)
    assert MUT['mutations'] == 1360 and MUT['changed'] == []
    assert DET['all_identical'] is True and DET['mismatches'] == 0
    cr = json.loads((EVID / 'compilecheck' / 'compile_results.json').read_text(
        encoding='utf-8'))
    assert cr['old']['codes'] == ['CS0266'] and not cr['old']['clean']
    assert cr['new']['clean'] and cr['control']['clean']


# ---------------------------------------------------------------------------
# 3. real fixtures: base vs impl, only the proved lines change
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('p', FIRE, ids=[str(p['mi']) for p in FIRE])
def test_r48_U_fire_line_granular_ab(p):
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, insns = _relift(CAND, fid, mi, va)
    assert len(old) == len(new)
    diffs = [i for i in range(len(old)) if old[i] != new[i]]
    assert diffs == p['changed_lines'], (mi, diffs)
    for n, i in enumerate(diffs):
        assert old[i].strip() == p['old_lines'][n]
        assert new[i].strip() == p['new_lines'][n]
    from il2cpp.dec import narrowuint as fresh_NU
    native, imul = fresh_NU.native_imms32(insns)
    assert p['native_imm'] in native and not imul


def test_r48_U_fnv_decline_byte_identical():
    p = DECLINE[0]
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, insns = _relift(CAND, fid, mi, va)
    assert new == old
    assert _has(new, p['expect_line'])
    from il2cpp.dec import narrowuint as fresh_NU
    native, imul = fresh_NU.native_imms32(insns)
    assert p['native_imm'] in native and imul


@pytest.mark.parametrize('p', CONTROL, ids=[
    '%s_%d' % (p['fixture'][:3], p['mi']) for p in CONTROL])
def test_r48_U_non_U_control_byte_identical(p):
    fid, mi, va = p['fixture'], p['mi'], p['va']
    old, _ = _relift(BASE, fid, mi, va)
    new, _ = _relift(CAND, fid, mi, va)
    # mi89665 is a non-U body but is r48-B2's single declaration-form bool
    # fire; its accepted bool->int token change is the only permitted diff.
    if 'b2_expect_changed_lines' in p:
        diffs = [i for i in range(len(old)) if old[i] != new[i]]
        assert diffs == p['b2_expect_changed_lines'], (mi, diffs)
        for i in diffs:
            assert old[i].strip() == p['b2_old_line'], (mi, i, old[i])
            assert new[i].strip() == p['b2_new_line'], (mi, i, new[i])
        return
    assert new == old


def test_r48_U_revert_detector_old_spelling_restored():
    p = FIRE[1]
    fid, mi, va = p['fixture'], p['mi'], p['va']
    _fresh_modules(CAND)
    fresh_NU = importlib.import_module('il2cpp.dec.narrowuint')
    fresh_NU.rewrite_narrow_uint_literals = lambda dec, m, body: body
    body, _ = _relift_current(fid, mi, va, CAND)
    assert _has(body, p['old_lines'][0])
    assert not _has(body, p['new_lines'][0])
