"""r45-A real-fixture pins and line-granular A/B at fresh HEAD 8b19e53.

Only four of the seven FIRE MethodDefs and two decline MethodDefs are
re-lifted (modest pins); the full 87-row / 108,498-method census and the
seven-method A/B live in validation_reports/r45_scout/candidate_A/.
Every load uses a fresh sys.modules generation and a private
``_synthetic_allocator`` (commits 3df3be3 / 39ddb93 / 91ff4ed); an autouse
fixture restores the collection-time module generation after each test.
"""
import hashlib
import importlib
import json
import sys
from pathlib import Path

import pytest

from il2cpp.dec import objbool as OB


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


ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
BASE = Path(r'C:\Temp\_r45_A_base_t173wt')
CAND = Path(r'C:\Temp\_r45_A_impl_t173wt')
SCOUT = ROOT / 'validation_reports' / 'r45_scout' / 'candidate_A'
PINS = json.loads((ROOT / 'tests' / 'r45_A_pins.json').read_text(encoding='utf-8'))
AB = json.loads((SCOUT / 'ab_run_t173.json').read_text(encoding='utf-8'))

FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                 'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}


def _fresh_modules(source):
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.path.insert(0, str(ROOT / 'tools'))
    sys.path.insert(0, str(source))
    importlib.import_module('il2cpp')
    importlib.import_module('corpus_common')


def _relift_current(fid, mi, va):
    """Lift in the CURRENT module generation (no purge) for revert tests."""
    mod = importlib.import_module('il2cpp')
    D, L = mod.Decompiler, mod.Lifter
    from corpus_common import load
    mp, bp = FIXTURE_REL[fid]
    il = load(str(CAND), str(MAIN / mp), str(MAIN / bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    m = next((x for x in il.meta.methods
              if x.index == mi and hex(x.addr) == va), None)
    assert m is not None, (fid, mi, va)
    dec = D(L(il))
    body = [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]
    insns = (dec._decode(m) or (None, ()))[0] or ()
    return body, insns


def _relift(fid, mi, va, source):
    _fresh_modules(source)
    return _relift_current(fid, mi, va)


def _sha(body):
    return hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()


def _has(body, text):
    want = text.strip()
    return any(ln.strip() == want for ln in body)


FIRE = PINS['fire']
DECLINE = PINS['decline']
CONTROL = PINS['control']
FIRE_KEYS = sorted({(p['fixture'], p['mi'], p['va']) for p in FIRE})
DECLINE_KEYS = sorted({(p['fixture'], p['mi'], p['va']) for p in DECLINE})


def test_r45_A_pin_counts_and_seam():
    assert len(FIRE) == 4 and len(FIRE_KEYS) == 4
    assert len(DECLINE) >= 2 and len(DECLINE_KEYS) == 2
    assert CONTROL and len(CONTROL) == 8
    import inspect
    from il2cpp.dec.build import _BuildMixin
    assert hasattr(_BuildMixin, '_r45_objbool_body_pass')
    assert inspect.getsource(_BuildMixin.lift_method).count(
        'self._r45_objbool_body_pass(') == 3


@pytest.mark.parametrize('fid,mi,va', FIRE_KEYS)
def test_r45_A_real_fixture_fire_declaration_retyped(fid, mi, va):
    pins = [p for p in FIRE if (p['fixture'], p['mi'], p['va']) ==
            (fid, mi, va)]
    assert len(pins) == 1
    body, _ = _relift(fid, mi, va, CAND)
    p = pins[0]
    assert _sha(body) != p['body_sha256']       # base hash from fresh HEAD
    assert _has(body, p['expected_line'])
    assert not _has(body, p['decl_line'])
    for use in p['use_lines']:
        assert _has(body, use)                  # use lines byte-identical


@pytest.mark.parametrize('fid,mi,va', FIRE_KEYS[:2])
def test_r45_A_base_body_native_and_use_proof(fid, mi, va):
    body, insns = _relift(fid, mi, va, BASE)
    p = next(x for x in FIRE if (x['fixture'], x['mi'], x['va']) ==
             (fid, mi, va))
    assert _sha(body) == p['body_sha256']
    cands = [c for c in OB.body_facts(body) if c['decl_line'] == p['decl_line']]
    assert len(cands) == 1
    facts = dict(cands[0]['facts'], native_byte_bool=OB.native_byte_bool(insns))
    assert OB.decide(facts) is True
    assert all(facts[k] for k in OB.ALLOWED_KEYS)


@pytest.mark.parametrize('fid,mi,va', FIRE_KEYS)
def test_r45_A_real_fixture_controls_stay_byte_identical(fid, mi, va):
    body, _ = _relift(fid, mi, va, CAND)
    pins = [c for c in CONTROL if (c['fixture'], c['mi'], c['va']) ==
            (fid, mi, va)]
    assert pins
    for c in pins:
        assert _has(body, c['line']), c['line']


@pytest.mark.parametrize('fid,mi,va', DECLINE_KEYS)
def test_r45_A_real_fixture_declines_unchanged(fid, mi, va):
    body, insns = _relift(fid, mi, va, CAND)
    pins = [p for p in DECLINE if (p['fixture'], p['mi'], p['va']) ==
            (fid, mi, va)]
    assert pins
    for p in pins:
        assert _has(body, p['decl_line'])
        assert not _has(body, p['expected_line'])
    cands = [c for c in OB.body_facts(body)
             if any(c['decl_line'] == p['decl_line'] for p in pins)]
    assert cands
    for c in cands:
        facts = dict(c['facts'], native_byte_bool=OB.native_byte_bool(insns))
        assert OB.decide(facts) is False


def test_r45_A_ab_report_all_fires_zero_controls_zero_problems():
    assert AB['verdict'] == 'PASS'
    assert AB['head'] == '8b19e5347f2c225b636834136cda42e46a7ea7cd'
    assert AB['changed_fire'] == AB['fire_rows_total'] == 7
    assert AB['changed_control_or_decline'] == 0
    assert AB['extra_line_changes'] == 0 and AB['problems'] == []
    assert PINS['ab'] == {k: AB[k] for k in PINS['ab']}
    # Exactly one changed line per fire body, none in the native-decline body.
    assert [len(b['changed']) for b in AB['per_body']] == \
        [1, 1, 0, 1, 1, 1, 1, 1]


def test_r45_A_revert_detector_neutralised_path_restores_old_spelling(monkeypatch):
    _fresh_modules(CAND)
    neutral = lambda dec, m, body: body
    monkeypatch.setattr(OB, 'rewrite_object_boolean_homes', neutral)
    monkeypatch.setattr(importlib.import_module('il2cpp.dec.objbool'),
                        'rewrite_object_boolean_homes', neutral)
    body, _ = _relift_current('unitask', 11746, '0x18119ddd0')
    p = next(x for x in FIRE if x['mi'] == 11746)
    assert _has(body, p['decl_line'])
    assert not _has(body, p['expected_line'])
