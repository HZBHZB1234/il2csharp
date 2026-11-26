"""r45-A pins: byte-boolean ``object`` home -> ``bool`` (declaration only).

A body-text type-recovery rewrite, sibling of the r30/r40/r41/r42/r43 body
passes.  The decision is candidate_A/rule.py's exact six-key AND:
object_ternary_home, all_boolean_uses, single_decl, native_byte_bool,
no_ternary_cond, bool_condition.  Real-fixture pins live in
``test_r45_A_fixture_ab.py``; this file pins the decision gates, the
declaration-only invariance and disjointness from r33--r44.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from il2cpp.dec.build import _BuildMixin
from il2cpp.dec import objbool as OB


@pytest.fixture(autouse=True)
def _restore_module_generation():
    """Per-test module purges must not leak into later test files."""
    keys = [k for k in sys.modules
            if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']
    saved = {k: sys.modules[k] for k in keys}
    yield
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.modules.update(saved)


ROOT = Path(__file__).resolve().parents[1]
BASE = Path(r'C:\Temp\_r45_A_base_t173wt')
SCOUT = ROOT / 'validation_reports' / 'r45_scout' / 'candidate_A'
PINS = json.loads((ROOT / 'tests' / 'r45_A_pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
VERDICT = json.loads((SCOUT / 'verdict.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


RULE = _load('r45A_rule', SCOUT / 'rule.py')

# Revert detectors: none of this exists at pre-edit HEAD 8b19e53.
assert hasattr(_BuildMixin, '_r45_objbool_body_pass'), \
    'r45-A product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'parse_ternary',
              'bool_condition', 'native_byte_bool', 'body_facts',
              'rewrite_object_boolean_homes'):
    assert hasattr(OB, _name), 'r45-A product helper %s missing' % _name


def _fire_body(decl='object obj9 = (a > b ? 1 : 0);', use='if (obj9)'):
    return ['unsafe', '{', '    ' + decl, '    ' + use, '}']


def _fake_dec(insns=(), m=None):
    return type('Dec', (), {'_r30_extent': (m or object(), tuple(insns))})()


def _rewrite(dec, body):
    return OB.rewrite_object_boolean_homes(dec, dec._r30_extent[0], body)


_NATIVE = ('setbe al', 'test eax,eax', 'je 0x18119ddd8')


# ---------------------------------------------------------------------------
# 1. decision-key discipline, census facts, Roslyn and mutation battery
# ---------------------------------------------------------------------------

def test_r45_A_allowed_keys_exact_and_forbidden_disjoint():
    assert set(OB.ALLOWED_KEYS) == set(RULE.ALLOWED_KEYS)
    assert len(OB.ALLOWED_KEYS) == 6
    assert not (set(OB.ALLOWED_KEYS) & set(OB.FORBIDDEN))
    for bad in RULE.FORBIDDEN_KEYS:
        assert bad in OB.FORBIDDEN and bad not in OB.ALLOWED_KEYS
    for r in CENSUS['rows']:
        assert set(r['facts']) == set(OB.ALLOWED_KEYS)
        assert OB.decide(r['facts']) is RULE.decide(r['facts']) is \
            (r['bucket'] == 'FIRE')


def test_r45_A_truth_table_and_forbidden_or_missing_keys():
    f = dict.fromkeys(OB.ALLOWED_KEYS, True)
    assert OB.decide(f) is RULE.decide(f) is True
    for key in OB.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert OB.decide(q) is False
        assert OB.decide(q) is RULE.decide(q)
    for q in (dict(f, mi=11746), dict(f, va='0x18119ddd0'),
              dict(f, fixture_name='unitask'),
              {k: v for k, v in f.items() if k != 'native_byte_bool'}):
        with pytest.raises(ValueError):
            OB.decide(q)


def test_r45_A_scout_mutation_battery_zero_changes():
    mb = CENSUS['mutation_battery']
    assert mb['mutations'] == 221 and mb['changed'] == []
    assert RULE.mutation_battery() == mb
    assert PINS['census_counts']['mutations'] == 221
    assert PINS['census_counts']['changed'] == []


def test_r45_A_full_census_and_roslyn_gate():
    c = PINS['census_counts']
    assert (c['rows'], c['fire'], c['methoddefs'], c['controls']) == \
        (87, 7, 7, 222)
    assert VERDICT['verdict'] == 'proven' and VERDICT['failed'] == []
    assert set(COMPILE['old']['error_codes']) == {'CS0023', 'CS0266'}
    assert COMPILE['new']['clean'] and COMPILE['control']['clean']
    assert COMPILE['decline']['clean']
    d = CENSUS['disjointness']
    assert all(d[k] == 0 for k in (
        'fire_zero_assign_lines', 'fire_zero_comparison_lines',
        'fire_big_integer_lines', 'fire_char_home_lines',
        'fire_bool01_home_lines'))


# ---------------------------------------------------------------------------
# 2. pure gates: condition, native triple, body uses, declaration-only change
# ---------------------------------------------------------------------------

def test_r45_A_parse_ternary_and_bool_condition():
    assert OB.parse_ternary('(a > b ? 1 : 0)') == ('true', 'a > b')
    assert OB.parse_ternary('(a > b ? 0 : 1)') == ('false', 'a > b')
    assert OB.parse_ternary('(x ? 1 : 0)') == ('true', 'x')
    assert OB.parse_ternary('((a > b) ? 1 : 0 ? 1 : 0)') == (None, None)
    assert OB.bool_condition('a > b') is True
    assert OB.bool_condition('(x <= y)') is True
    assert OB.bool_condition('num1') is False
    assert OB.bool_condition('num1', {'num1'}) is True


def test_r45_A_native_triple_gate_exact():
    assert OB.native_byte_bool(_NATIVE) is True
    assert OB.native_byte_bool(('setbe al', 'test eax,eax')) is False
    assert OB.native_byte_bool(('setbe al', 'mov eax,eax', 'je 0x1')) is False
    assert OB.native_byte_bool(('mov eax,1', 'test eax,eax', 'je 0x1')) is False
    # byte-width mismatch: setcc al, test of a different register
    assert OB.native_byte_bool(('setbe al', 'test ebx,ebx', 'je 0x1')) is False
    # no consumed condition -> no fire
    assert OB.native_byte_bool(('setbe r8b', 'test r8d,r8d')) is False


def test_r45_A_pure_fire_retypes_declaration_line_only():
    body = _fire_body()
    out = _rewrite(_fake_dec(_NATIVE), body)
    assert out[2] == '    bool obj9 = a > b;'
    assert out[3] == '    if (obj9)'         # use line byte-identical
    assert body[2] == '    object obj9 = (a > b ? 1 : 0);'  # input untouched
    assert out is not body
    assert len(out) == len(body)


def test_r45_A_all_boolean_uses_gate_declines_mixed_uses():
    for use in ('if (obj9 == null)', 'if (obj9 == 0)', 'Foo(obj9)',
                'return obj9;', 'int num1 = obj9 + 1;', 'obj9 = 1;',
                'bool flag1 = obj9; bool flag2 = !obj9; if (flag2)'):
        body = _fire_body(use=use)
        cands = OB.body_facts(body)
        assert cands and cands[0]['facts']['all_boolean_uses'] is False, use
        assert _rewrite(_fake_dec(_NATIVE), body) is body, use


def test_r45_A_allowed_boolean_use_forms():
    for use in ('if (obj9)', 'if (!obj9)', 'while (obj9)',
                'bool flag1 = obj9;', 'flag1 = obj9;'):
        body = ['unsafe', '{', '    bool flag1 = true;',
                '    object obj9 = (a > b ? 1 : 0);', '    ' + use, '}']
        cands = OB.body_facts(body)
        assert cands and cands[0]['facts']['all_boolean_uses'] is True, use
        out = _rewrite(_fake_dec(_NATIVE), body)
        assert out[3] == '    bool obj9 = a > b;'


def test_r45_A_native_and_condition_gates_decline():
    body = _fire_body()
    assert _rewrite(_fake_dec(()), body) is body          # no triple
    assert _rewrite(_fake_dec(('setbe al', 'test eax,eax')), body) is body
    numeric = _fire_body('object obj9 = (num1 ? 1 : 0);')
    c = OB.body_facts(numeric)[0]
    assert c['facts']['bool_condition'] is False
    assert _rewrite(_fake_dec(_NATIVE), numeric) is numeric


def test_r45_A_false_polarity_duplicate_and_nested_decline():
    for decl in ('object obj9 = (a > b ? 0 : 1);',
                 'object obj9 = ((a ? 1 : 0) ? 1 : 0);'):
        body = _fire_body(decl)
        assert _rewrite(_fake_dec(_NATIVE), body) is body
    dup = ['unsafe', '{', '    object obj9 = (a > b ? 1 : 0);',
           '    object obj9 = (c > d ? 1 : 0);', '    if (obj9)', '}']
    assert _rewrite(_fake_dec(_NATIVE), dup) is dup


def test_r45_A_literal_and_comment_barrier():
    body = ['unsafe', '{', '    string s = "object obj9 = (a > b ? 1 : 0);";',
            '    // object obj8 = (a > b ? 1 : 0);',
            '    object obj9 = (a > b ? 1 : 0);',
            '    // obj9', '    if (obj9)', '}']
    out = _rewrite(_fake_dec(_NATIVE), body)
    assert out[4] == '    bool obj9 = a > b;'
    assert out[1] == body[1] and out[2] == body[2] and out[5] == body[5]
    with_name = ['unsafe', '{', '    object obj9 = (a > b ? 1 : 0);',
                 '    string s = "obj9";', '    if (obj9)', '}']
    assert _rewrite(_fake_dec(_NATIVE), with_name) is not with_name


def test_r45_A_no_iced_declines_byte_for_byte(monkeypatch):
    monkeypatch.setattr(OB, 'HAVE_ICED', False)
    body = _fire_body()
    assert OB.rewrite_object_boolean_homes(object(), object(), body) is body


def test_r45_A_disjoint_from_r33_r44_shapes():
    # r43-B bool 0/1 home: no object declaration, nothing to retype.
    b01 = ['unsafe', '{', '    bool flag1 = 0;', '    if (flag1)', '}']
    assert _rewrite(_fake_dec(_NATIVE), b01) is b01
    # r33--r37 zero/null comparisons are use lines, never rewritten here.
    cmpbody = ['unsafe', '{', '    object obj9 = (a > b ? 1 : 0);',
               '    if (obj9 == 0)', '    if (obj9 == null)', '}']
    assert _rewrite(_fake_dec(_NATIVE), cmpbody) is cmpbody


def test_r45_A_r19_r44_product_sources_byte_identical():
    """Only build.py's seam and the new objbool.py may differ from clean HEAD."""
    changed = []
    for p in (ROOT / 'il2cpp').rglob('*.py'):
        rel = p.relative_to(ROOT)
        # build.py accumulates every batch sibling seam; objboolcall.py is
        # the r45-B sibling merged alongside r45-A in the same batch. The
        # r46 modules are new files (not edits to any r19-r45 rule), so they
        # belong on this post-HEAD whitelist too; this test only asserts that
        # no PRE-EXISTING product source changed.
        if str(rel) in ('il2cpp\\dec\\build.py', 'il2cpp\\dec\\objbool.py',
                        'il2cpp\\dec\\objboolcall.py',
                        'il2cpp\\dec\\floatbits.py',
                        'il2cpp\\dec\\boolint.py'):
            continue
        other = BASE / rel
        if not other.exists() or p.read_bytes() != other.read_bytes():
            changed.append(str(rel))
    assert changed == []
    assert (ROOT / 'il2cpp/dec/build.py').read_bytes() != \
        (BASE / 'il2cpp/dec/build.py').read_bytes()


def test_r45_A_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/objbool.py', ROOT / 'il2cpp/dec/build.py',
              ROOT / 'tests/r45_A_pins.json', Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name
