"""r43-B pins: a bool home assigned bare 0/1 -> re-spell as false/true.

A body-text final-render rewrite (sibling of r30/r40/r41/r42), NOT a retype
and NOT a cast.  The decision is candidate_B/rule.py's exact four-key AND:
body_sig, bool_uses (all uses Boolean in this body), fresh, native_bool.
r42-B is disjoint by construction (literal outside {0,1} + integer use ->
retype bool to int); mi63432 @ 0x181576b90 is declined here by the all-
Boolean-uses gate and stays byte-identical under both fixes.

Real-fixture tests load a fresh Il2Cpp per test with a private
``_synthetic_allocator`` and rebind product symbols from the CURRENT
sys.modules generation (commits 3df3be3 / 39ddb93 / 91ff4ed), so this module
passes both alone and after sibling A/B tests purge/re-import il2cpp.*.  An
autouse fixture restores the collection-time module generation after every
test so other modules' bound classes stay valid.
"""
import hashlib
import importlib
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from il2cpp.dec.build import _BuildMixin
from il2cpp.dec.literal_rules import (
    POST_RENDER_RULES, rule_named)
from il2cpp.dec import boolzeroone as BZ
from il2cpp.dec import boolasint as BA


@pytest.fixture(autouse=True)
def _restore_module_generation():
    """Keep per-test sys.modules purging from leaking to later test files."""
    keys = [k for k in sys.modules
            if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']
    saved = {k: sys.modules[k] for k in keys}
    yield
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.modules.update(saved)


# Revert detectors: none of these exists at the pre-edit HEAD ee89305.
assert rule_named('r43-B') is not None, \
    'r43-B product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'bool_homes',
              'bool_uses_only', 'native_facts', 'rewrite_bool_zero_one'):
    assert hasattr(BZ, _name), 'r43-B product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
BASE = Path(r'C:\Temp\_r43_base_t166wt')
SCOUT = ROOT / 'validation_reports' / 'r43_scout' / 'candidate_B'
PINS = json.loads((SCOUT / 'pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
VERDICT = json.loads((SCOUT / 'verdict.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
AB_PATH = SCOUT / 'ab_run_report.json'
AB = json.loads(AB_PATH.read_text(encoding='utf-8')) if AB_PATH.exists() else {}
FIRE = PINS['fire']
DECLINE = PINS['decline']
CONTROL = PINS['control']


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


RULE = _load('r43B_rule', SCOUT / 'rule.py')
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                 'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}


def _fresh_modules(source=None):
    """Per-test fresh module generation for the source tree under test."""
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.path.insert(0, str(ROOT / 'tools'))
    sys.path.insert(0, str(source or ROOT))
    importlib.import_module('il2cpp')
    importlib.import_module('corpus_common')


def _product():
    """Current-generation product symbols (siblings re-import il2cpp.*)."""
    D = importlib.import_module('il2cpp').Decompiler
    L = importlib.import_module('il2cpp').Lifter
    return D, L, importlib.import_module('il2cpp.dec.boolzeroone'), \
        importlib.import_module('il2cpp.dec.boolasint')


def _relift_current(fid, mi, va=None, source=None):
    """Lift from the CURRENT module generation (no purge) for monkeypatch tests."""
    D, L, _, _ = _product()
    from corpus_common import load
    mp, bp = FIXTURE_REL[fid]
    il = load(str(source or ROOT), str(MAIN / mp), str(MAIN / bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    m = next((x for x in il.meta.methods
              if x.index == mi and (va is None or hex(x.addr) == va)), None)
    assert m is not None, (fid, mi, va)
    dec = D(L(il))
    return [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]


def _relift(fid, mi, va=None, source=None):
    _fresh_modules(source)
    return _relift_current(fid, mi, va, source)


def _sha(body):
    return hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()


def _has(body, text):
    want = text.strip()
    return any(ln.strip() == want for ln in body)


class _Insn:
    """Minimal immediate/mnemonic stand-in for pure rewrite gates."""

    def __init__(self, imm=None, text='mov eax, 3'):
        self._imm = imm
        self._text = text

    @property
    def op_count(self):
        return 1 if self._imm is not None else 0

    def op_kind(self, _i):
        return BZ.OpKind.IMMEDIATE32

    def immediate(self, _i):
        return self._imm

    def __str__(self):
        return self._text


def _fake_dec(imms, xor=False):
    insns = [_Insn(v) for v in imms]
    if xor:
        insns.append(_Insn(None, 'xor eax,eax'))
    return SimpleNamespace(_r30_extent=(object(), insns))


def _fire_body(lit=0):
    return ['unsafe', '{',
            '    bool flag91 = %d;' % lit,
            '    if (flag91)',
            '    {',
            '        flag91 = %d;' % lit,
            '    }',
            '}']


def _rewrite(dec, body):
    return BZ.rewrite_bool_zero_one(dec, dec._r30_extent[0], body)


# ---------------------------------------------------------------------------
# 1. decision-key discipline, truth table, battery
# ---------------------------------------------------------------------------

def test_r43_B_allowed_keys_exact_and_forbidden_disjoint():
    assert set(BZ.ALLOWED_KEYS) == set(RULE.ALLOWED_KEYS)
    assert len(BZ.ALLOWED_KEYS) == 4
    assert not (set(BZ.ALLOWED_KEYS) & set(BZ.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'sample_constant', 'majority', 'candidate_order',
                'literal_value_identity', 'file_name', 'tree_name',
                'body_text_outside_this_body'):
        assert bad in BZ.FORBIDDEN and bad not in BZ.ALLOWED_KEYS
    for r in CENSUS['rows']:
        assert set(r['facts']) == set(BZ.ALLOWED_KEYS)
        assert BZ.decide(r['facts']) is (r['bucket'] == 'FIRE')


def test_r43_B_pin_truth_table_matches_scout_rule():
    f = dict(body_sig=True, bool_uses=True, fresh=True, native_bool=True)
    assert BZ.decide(f) is RULE.decide(f) is True
    for key in BZ.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert BZ.decide(q) is False
        assert BZ.decide(q) is RULE.decide(q)


def test_r43_B_forbidden_or_missing_keys_rejected():
    f = dict(body_sig=True, bool_uses=True, fresh=True, native_bool=True)
    for q in (dict(f, mi=25668), dict(f, va='0x180fa4990'),
              dict(f, owner_name='TextGenerator'),
              {k: v for k, v in f.items() if k != 'native_bool'}):
        with pytest.raises(ValueError):
            BZ.decide(q)


def test_r43_B_scout_mutation_battery_zero_changes():
    mb = VERDICT['decision_inputs']['mutation_battery']
    assert mb['mutations'] == 204 and mb['changed'] == []
    assert RULE.mutation_battery() == mb


def test_r43_B_census_counts_and_families():
    assert CENSUS['n_fire_rows'] == 75 and CENSUS['n_fire_methoddefs'] == 8
    assert CENSUS['n_controls'] == 2146
    assert len(FIRE) == 75 and len(DECLINE) == 330 and len(CONTROL) == 2146
    fire_mis = {(p['fixture'], p['mi']) for p in FIRE}
    assert len(fire_mis) == 8
    d = next(p for p in DECLINE if p['mi'] == 63432)
    assert d['va'] == '0x181576b90'
    assert d['facts']['bool_uses'] is False and d['facts']['native_bool'] is True
    assert d['line'] == 'flag1 = 1;' and d['expected_line'] == 'flag1 = true;'


def test_r43_B_roslyn_old_new_control():
    assert COMPILE['old']['clean'] is False
    assert set(COMPILE['old']['codes']) == {'CS0029'}
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control']['clean'] is True
    assert VERDICT['verdict'] == 'proven' and VERDICT['problems'] == []


# ---------------------------------------------------------------------------
# 2. pure rewrite gates
# ---------------------------------------------------------------------------

def test_r43_B_fire_shape_respells_literal_token_only():
    body = _fire_body(0)
    out = _rewrite(_fake_dec([0]), body)
    assert out[2] == '    bool flag91 = false;'
    assert out[5] == '        flag91 = false;'
    assert out[3] == '    if (flag91)'           # Boolean use untouched
    assert body[2] == '    bool flag91 = 0;'      # input not mutated
    assert out is not body
    one = _rewrite(_fake_dec([1]), _fire_body(1))
    assert one[2] == '    bool flag91 = true;'
    assert one[5] == '        flag91 = true;'


def test_r43_B_no_native_immediate_declines_identical_object():
    body = _fire_body(0)
    assert _rewrite(_fake_dec([]), body) is body


def test_r43_B_xor_zero_counts_as_native_zero():
    body = _fire_body(0)
    out = _rewrite(_fake_dec([], xor=True), body)
    assert out[2] == '    bool flag91 = false;'


def test_r43_B_all_boolean_uses_gate_declines_mi63432_shape():
    # The exact mi63432 shape: a bool home with a non-Boolean consumer.
    body = ['unsafe', '{', '    bool flag1 = this._fNotNull;',
            '    flag1 = 1;', '    sqlDouble1 = flag1;', '}']
    names = BZ.bool_homes(body)
    assert 'flag1' in names
    ok, uses = BZ.bool_uses_only(body, 'flag1', names)
    assert ok is False and uses == 0
    assert _rewrite(_fake_dec([1]), body) is body


def test_r43_B_nonboolean_uses_decline():
    for use in ('    int num8 = flag1 + num4;',
                '    arr[flag1] = 1;',
                '    Foo(flag1);',
                '    if (flag1 == 1)'):
        body = ['unsafe', '{', '    bool flag1 = 0;',
                '    flag1 = 0;', use, '}']
        assert _rewrite(_fake_dec([0, 1]), body) is body, use
        ok, _uses = BZ.bool_uses_only(body, 'flag1')
        assert ok is False, use


def test_r43_B_boolean_use_forms_are_accepted():
    # Exactly the scout's Boolean-use recognizer: a bare `if (X)` head, a line
    # starting with `!X`, `bool Y = X` (Y a bool home), and `X&&`/`X||`.
    # `while (!X)` is NOT in the scout's gate (its `!` regex is anchored), and
    # neither is `X && other` with a space after the operator (its trailing
    # `\b` needs a word char), so such bodies decline byte-for-byte rather than
    # being broadened past the scout's 75-row census.
    body = ['unsafe', '{', '    bool flag1 = 0;',
            '    if (flag1)', '    !flag1',
            '    bool flag2 = flag1;',
            '    if (flag1&&other)', '}']
    ok, uses = BZ.bool_uses_only(body, 'flag1')
    assert ok is True and uses == 4
    assert _rewrite(_fake_dec([0]), body)[2] == '    bool flag1 = false;'
    narrow = ['unsafe', '{', '    bool flag1 = 0;', '    while (!flag1)', '}']
    assert BZ.bool_uses_only(narrow, 'flag1')[0] is False
    assert _rewrite(_fake_dec([0]), narrow) is narrow


def test_r43_B_literal_and_comment_barrier():
    body = ['unsafe', '{', '    bool flag1 = 0;',
            '    // bool flag9 = 0;',
            '    string s = "bool flag5 = 1;";',
            '    /* bool flag8 = 0; */',
            '    if (flag1)', '}']
    out = _rewrite(_fake_dec([0]), body)
    assert out[2] == '    bool flag1 = false;'
    assert out[3] == body[3] and out[4] == body[4] and out[5] == body[5]
    assert BZ.bool_homes(['    string s = "bool flag5 = 1;";',
                          '    /* bool flag8 = 0; */']) == set()
    # A trailing comment keeps the whole-statement shape from firing.
    tc = _fire_body(0)
    tc[2] = '    bool flag91 = 0; // keep me'
    out2 = _rewrite(_fake_dec([0]), tc)
    # The commented declaration is not a census row; the plain assignment
    # line in the same body is still a proved fire row.
    assert out2[2] == tc[2]
    assert out2[5] == '        flag91 = false;'


def test_r43_B_no_iced_declines_byte_for_byte(monkeypatch):
    monkeypatch.setattr(BZ, 'HAVE_ICED', False)
    body = _fire_body(0)
    assert BZ.rewrite_bool_zero_one(object(), object(), body) is body


def test_r43_B_declaration_shape_excludes_comparison_and_equality():
    lines = ['bool flag1;', 'flag1 = 0;', 'return obj1 == 0;', 'if (flag1)',
             'int num2 = 0;']
    # No bool declaration WITH initializer -> not a home -> no fire.
    assert BZ.bool_homes(lines) == set()
    assert _rewrite(_fake_dec([0]), lines) is lines


# ---------------------------------------------------------------------------
# 3. disjointness from r42-B (bool-as-int retype)
# ---------------------------------------------------------------------------

def test_r43_B_disjoint_from_r42B_pure_shapes():
    # r42-B only considers bare literals OUTSIDE {0,1}: a 0/1 body has none.
    b01 = _fire_body(0)
    names, int_uses, cands = BA.body_facts(b01)
    assert 'flag91' in names and cands == []
    # r43-B only considers {0,1}: a >1 r42-B body is untouched by it.
    bint = ['unsafe', '{', '    bool flag1 = 3;',
            '    int num8 = flag1 + num4;', '}']
    assert _rewrite(_fake_dec([3]), bint) is bint
    ba_dec = _fake_dec([3])
    ba_out = BA.rewrite_bool_as_int(ba_dec, ba_dec._r30_extent[0], bint)
    assert ba_out[2] == '    int flag1 = 3;'


def test_r43_B_census_fire_methoddefs_disjoint_from_r42B():
    """No MethodDef is a fire witness for both r42-B and r43-B on real fixtures."""
    c42 = json.loads((ROOT / 'validation_reports/r42_scout/candidate_B/census.json')
                     .read_text(encoding='utf-8'))
    m42 = {(r['fixture'], r['mi']) for r in c42['rows'] if r['bucket'] == 'FIRE'}
    m43 = {(p['fixture'], p['mi']) for p in FIRE}
    assert m42 and m43 and not (m42 & m43)
    # mi63432 is a decline row in r43-B (non-Boolean use) and absent from
    # r42-B's census entirely: neither fix touches it.
    assert not any(r['mi'] == 63432 for r in c42['rows'])
    assert any(p['mi'] == 63432 and p['facts']['bool_uses'] is False
               for p in DECLINE)


def test_r43_B_r42B_product_module_byte_identical():
    """Only build.py's seam and the new boolzeroone.py differ from clean HEAD."""
    for rel in ('il2cpp/dec/boolasint.py', 'il2cpp/dec/charnarrow.py',
                'il2cpp/dec/intsigned.py', 'il2cpp/dec/intunsigned.py',
                'il2cpp/dec/enumcast.py', 'il2cpp/dec/refzero.py',
                'il2cpp/dec/entrycapture.py', 'il2cpp/dec/typedraw.py'):
        assert (ROOT / rel).read_bytes() == (BASE / rel).read_bytes(), rel


def test_r43_B_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/boolzeroone.py', ROOT / 'il2cpp/dec/build.py',
              Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


# ---------------------------------------------------------------------------
# 4. real-fixture pins: fire re-spelled, declines/controls byte-identical
# ---------------------------------------------------------------------------

WITNESS = [('unitask', 25668, '0x180fa4990'),
           ('survivors-roguelike-kit', 69443, '0x181cb2ce0'),
           ('survivors-roguelike-kit', 69520, '0x181cbecf0')]


@pytest.mark.parametrize('fid,mi,va', WITNESS)
def test_r43_B_real_fixture_fire_respelled(fid, mi, va):
    pins = [p for p in FIRE if p['fixture'] == fid and p['mi'] == mi
            and p['va'] == va]
    assert pins
    body = _relift(fid, mi, va)
    assert _sha(body) != pins[0]['body_sha256']
    for p in pins:
        assert _has(body, p['expected_line']), (mi, p['expected_line'])
        assert not _has(body, p['line']), (mi, p['line'])


@pytest.mark.parametrize('fid,mi,va', [
    ('survivors-roguelike-kit', 63432, '0x181576b90'),
])
def test_r43_B_real_fixture_mi63432_decline_byte_identical(fid, mi, va):
    pins = [p for p in DECLINE if p['fixture'] == fid and p['mi'] == mi]
    assert len(pins) == 1
    body = _relift(fid, mi, va)
    assert _sha(body) == pins[0]['body_sha256']
    for p in pins:
        assert _has(body, p['line'])
        assert not _has(body, p['expected_line'])


def test_r43_B_real_fixture_controls_in_fire_method_stay():
    pins = [p for p in CONTROL if p['fixture'] == 'unitask' and p['mi'] == 25668]
    assert pins
    body = _relift('unitask', 25668, '0x180fa4990')
    for p in pins[:40]:
        assert _has(body, p['line']), p['line']


def test_r43_B_ab_report_all_fires_zero_controls_zero_problems():
    assert AB['status'] == 'pass'
    assert len(AB['changed_fire']) == AB['n_fire'] == 75
    assert sorted(AB['changed_fire']) == sorted(AB['expected_changed_fire'])
    assert AB['changed_control'] == []
    assert AB['changed_decline'] == []
    assert AB['extra'] == []
    assert AB['problems'] == []


def test_r43_B_revert_detector_neutralised_path_restores_old_spelling(monkeypatch):
    _fresh_modules()
    neutral = lambda dec, m, body: body
    monkeypatch.setattr(BZ, 'rewrite_bool_zero_one', neutral)
    monkeypatch.setattr(_product()[2], 'rewrite_bool_zero_one', neutral)
    body = _relift_current('unitask', 25668, '0x180fa4990')
    assert _has(body, 'flag58 = 0;')
    assert not _has(body, 'flag58 = false;')
