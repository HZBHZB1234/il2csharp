"""r45-B pins: `object NAME = bool-returning-call;` -> `bool NAME = call;`.

A body-text TYPE RECOVERY (sibling of r30/r40/r41/r42/r43), not a literal/cast
respelling.  The decision is candidate_B/rule.py's exact six-key AND:
own object-call declaration, all-Boolean uses, single declaration, own metadata
says EVERY same-named MethodDef returns bool, own extent proves call+byte-test,
no ternary/indirect RHS.  r45-A's setcc-ternary fires are line-disjoint (overlap
0) and contain `?`, so they are declined here; r42-B/r43-B operate on bool
homes and r33--r37/r40--r44 on comparisons/literals/casts, never object homes.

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
from il2cpp.dec import objboolcall as OB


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


# Revert detectors: none of these exists at the clean HEAD 8b19e53.
assert rule_named('r45-B') is not None, \
    'r45-B product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'call_name',
              'native_byte_call', 'boolean_uses_only', '_metadata_return_map',
              'rewrite_obj_bool_call_homes'):
    assert hasattr(OB, _name), 'r45-B product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
BASE = Path(r'C:\Temp\_r45_B_base_t174wt')
SCOUT = ROOT / 'validation_reports' / 'r45_scout' / 'candidate_B'
HERE = ROOT / 'validation_reports' / 'r45_B'
PINS = json.loads((HERE / 'pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
VERDICT = json.loads((SCOUT / 'verdict.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
AB = json.loads((HERE / 'ab_run_report.json').read_text(encoding='utf-8'))
FIRE = PINS['fire']
DECLINE = PINS['decline']


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


RULE = _load('r45B_rule', SCOUT / 'rule.py')
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': (
        'fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
        'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}


def _fresh_modules():
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.path.insert(0, str(ROOT / 'tools'))
    sys.path.insert(0, str(ROOT))
    importlib.import_module('il2cpp')
    importlib.import_module('corpus_common')


def _relift_current(fid, mi, va):
    """One fresh Il2Cpp per call, private allocator, current module generation."""
    from corpus_common import load
    mp, bp = FIXTURE_REL[fid]
    il = load(str(ROOT), str(MAIN / mp), str(MAIN / bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    m = next((x for x in il.meta.methods
              if x.index == mi and hex(x.addr) == va), None)
    assert m is not None, (fid, mi, va)
    D = importlib.import_module('il2cpp').Decompiler
    L = importlib.import_module('il2cpp').Lifter
    dec = D(L(il))
    return [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]


def _relift(fid, mi, va):
    _fresh_modules()
    return _relift_current(fid, mi, va)


def _sha(body):
    return hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()


def _has(body, text):
    want = str(text).strip()
    return any(str(ln).strip() == want for ln in body)


class _Insn:
    def __init__(self, text):
        self._text = text

    def __str__(self):
        return self._text


def _fake_dec(bool_map=None, insns=None):
    """Minimal decompiler: own extent + fixture-local metadata map."""
    m = object()
    il = SimpleNamespace(meta=SimpleNamespace(methods=()))
    dec = SimpleNamespace(
        L=SimpleNamespace(il=il),
        _r30_extent=(m, insns if insns is not None else
                     [_Insn('call 0x180000000'), _Insn('test al,al'),
                      _Insn('jne 0x180000010')]))
    return dec, m, (bool_map if bool_map is not None else {'Foo': {'bool'}})


def _rewrite(dec, m, bool_map, body):
    original = OB._metadata_return_map
    OB._metadata_return_map = lambda il: bool_map
    try:
        return OB.rewrite_obj_bool_call_homes(dec, m, body)
    finally:
        OB._metadata_return_map = original


def _fire_body(name='obj1', call='Foo(a)'):
    return ['unsafe', '{',
            '    object %s = %s;' % (name, call),
            '    if (%s)' % name,
            '    {',
            '        bool flag1 = %s;' % name,
            '    }',
            '}']


# ---------------------------------------------------------------------------
# 1. decision-key discipline, census, compile and disjointness evidence
# ---------------------------------------------------------------------------

def test_r45_B_allowed_keys_exact_and_forbidden_disjoint():
    assert set(OB.ALLOWED_KEYS) == set(RULE.ALLOWED_KEYS)
    assert len(OB.ALLOWED_KEYS) == 6
    assert not (set(OB.ALLOWED_KEYS) & set(OB.FORBIDDEN))
    for bad in RULE.FORBIDDEN_KEYS:
        assert bad in OB.FORBIDDEN and bad not in OB.ALLOWED_KEYS
    for r in CENSUS['rows']:
        assert set(r['facts']) == set(OB.ALLOWED_KEYS)
        assert OB.decide(r['facts']) is (r['bucket'] == 'FIRE')


def test_r45_B_pin_truth_table_matches_scout_rule():
    f = {k: True for k in OB.ALLOWED_KEYS}
    assert OB.decide(f) is RULE.decide(f) is True
    for key in OB.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert OB.decide(q) is False
        assert OB.decide(q) is RULE.decide(q)


def test_r45_B_forbidden_or_missing_keys_rejected():
    f = {k: True for k in OB.ALLOWED_KEYS}
    for q in (dict(f, mi=1318), dict(f, va='0x180e40b50'),
              dict(f, method_name='Lex'), dict(f, fixture_name='unitask'),
              {k: v for k, v in f.items() if k != 'metadata_bool_return'}):
        with pytest.raises(ValueError):
            OB.decide(q)


def test_r45_B_census_counts_mutation_battery_and_disjointness():
    assert CENSUS['n_fire_rows'] == 129 and CENSUS['n_fire_methoddefs'] == 125
    assert len(FIRE) == 12 and len(DECLINE) == 4
    assert PINS['counts']['full_controls'] == 6299
    assert CENSUS['disjointness']['line_overlap'] == 0
    mb = CENSUS['mutation_battery']
    assert mb['mutations'] == 221 and mb['changed'] == []
    assert RULE.mutation_battery() == mb


def test_r45_B_roslyn_old_new_control():
    assert COMPILE['old']['clean'] is False
    assert set(COMPILE['old']['error_codes']) == {'CS0266'}
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control']['clean'] is True
    assert VERDICT['verdict'] == 'proven' and VERDICT['failed'] == []


# ---------------------------------------------------------------------------
# 2. pure rewrite gates
# ---------------------------------------------------------------------------

def test_r45_B_fire_retypes_declaration_token_only():
    dec, m, mm = _fake_dec()
    body = _fire_body()
    out = _rewrite(dec, m, mm, body)
    assert out[2] == '    bool obj1 = Foo(a);'
    assert all(out[i] == body[i] for i in (0, 1, 3, 4, 5, 6, 7))
    assert body[2] == '    object obj1 = Foo(a);'   # input not mutated
    assert out is not body


def test_r45_B_boolean_use_forms_are_accepted():
    dec, m, mm = _fake_dec()
    body = ['unsafe', '{', '    object obj1 = Foo();',
            '    if (obj1)', '    while (!obj1)',
            '        bool flag1 = obj1;', '}']
    out = _rewrite(dec, m, mm, body)
    assert out[2] == '    bool obj1 = Foo();'
    ok, n = OB.boolean_uses_only([s.strip() for s in body], 'obj1', body[2].strip())
    assert ok is True and n == 3


def test_r45_B_no_native_byte_call_declines_identical_object():
    dec, m, mm = _fake_dec(insns=[_Insn('mov eax,1'), _Insn('test al,al'),
                                  _Insn('jne 0x180000010')])
    assert OB.native_byte_call(dec._r30_extent[1]) is False
    body = _fire_body()
    assert _rewrite(dec, m, mm, body) is body


def test_r45_B_wide_test_declines():
    dec, m, mm = _fake_dec(insns=[_Insn('call 0x180000000'),
                                  _Insn('test rax,rax'), _Insn('jne 0x180000010')])
    body = _fire_body()
    assert _rewrite(dec, m, mm, body) is body


def test_r45_B_mixed_metadata_returns_decline():
    dec, m, _ = _fake_dec()
    body = _fire_body()
    assert _rewrite(dec, m, {'Foo': {'bool', 'int'}}, body) is body
    assert _rewrite(dec, m, {'Foo': {'object'}}, body) is body
    assert _rewrite(dec, m, {}, body) is body


def test_r45_B_metadata_map_is_fixture_local_and_cached():
    class _FakeIl:
        def __init__(self, returns):
            self.meta = SimpleNamespace(methods=[
                SimpleNamespace(name='Foo', return_type=i)
                for i in range(len(returns))])
            self.types = [(t,) for t in returns]

        @staticmethod
        def type_name(t):
            return t[0]

    il = _FakeIl(['bool', 'bool'])
    assert OB._metadata_return_map(il) == {'Foo': {'bool'}}
    assert OB._metadata_return_map(il) is il.__dict__['_r45B_bool_return_map']
    mixed = OB._metadata_return_map(_FakeIl(['bool', 'int']))
    assert mixed == {'Foo': {'bool', 'int'}}


def test_r45_B_nonboolean_use_gate_declines():
    dec, m, mm = _fake_dec()
    for use in ('    Bar(obj1);', '    int num1 = obj1 ? 1 : 0;',
                '    if (obj1 == 1)', '    return obj1;'):
        body = ['unsafe', '{', '    object obj1 = Foo();', use, '}']
        assert _rewrite(dec, m, mm, body) is body, use
        ok, _n = OB.boolean_uses_only([s.strip() for s in body], 'obj1',
                                      body[2].strip())
        assert ok is False, use


def test_r45_B_ternary_and_indirect_rhs_decline():
    dec, m, mm = _fake_dec()
    for rhs in ('flag1 ? Foo() : Bar()', '/*indirect*/ Foo()'):
        body = ['unsafe', '{', '    object obj1 = %s;' % rhs, '}']
        assert OB.call_name(rhs) is None
        assert _rewrite(dec, m, mm, body) is body
    # r45-A's setcc-ternary shape is declined by the same RHS gate.
    a_body = ['unsafe', '{', '    object obj1 = flag1 ? 1 : 0;', '}']
    assert _rewrite(dec, m, mm, a_body) is a_body


def test_r45_B_second_declaration_declines():
    dec, m, mm = _fake_dec()
    body = ['unsafe', '{', '    object obj1 = Foo();',
            '    object obj1 = Foo();', '    if (obj1)', '}']
    assert _rewrite(dec, m, mm, body) is body


def test_r45_B_literal_comment_and_control_shapes_decline():
    dec, m, mm = _fake_dec()
    body = ['unsafe', '{',
            '    // object obj9 = Foo();',
            '    string s = "object obj8 = Foo();";',
            '    /* object obj7 = Foo(); */',
            '    if (obj1 == 1)',
            '}']
    assert _rewrite(dec, m, mm, body) is body
    body2 = _fire_body()
    body2 += ['    // object obj9 = Foo();',
              '    string s = "object obj8 = Foo();";']
    out = _rewrite(dec, m, mm, body2)
    assert out[2] == '    bool obj1 = Foo(a);'
    assert out[8] == body2[8] and out[9] == body2[9]


def test_r45_B_no_iced_declines_byte_for_byte(monkeypatch):
    monkeypatch.setattr(OB, 'HAVE_ICED', False)
    body = _fire_body()
    assert OB.rewrite_obj_bool_call_homes(object(), object(), body) is body


def test_r45_B_declines_bool_home_and_comparison_families():
    dec, m, mm = _fake_dec()
    bool_home = ['unsafe', '{', '    bool flag1 = Foo();',
                 '    if (flag1)', '}']
    assert _rewrite(dec, m, mm, bool_home) is bool_home
    comparison = ['unsafe', '{', '    object obj1 = Foo();',
                  '    if (obj1 == 0)', '}']
    assert _rewrite(dec, m, mm, comparison) is comparison


def test_r45_B_r43B_product_module_byte_identical():
    """Only build.py's seam and the new objboolcall.py differ from clean HEAD."""
    for rel in ('il2cpp/dec/boolzeroone.py', 'il2cpp/dec/boolasint.py',
                'il2cpp/dec/refzeroassign.py', 'il2cpp/dec/charnarrow.py',
                'il2cpp/dec/intsigned.py', 'il2cpp/dec/intunsigned.py',
                'il2cpp/dec/enumcast.py', 'il2cpp/dec/refzero.py',
                'il2cpp/dec/typedraw.py', 'il2cpp/dec/boolzeroone.py'):
        assert (ROOT / rel).read_bytes() == (BASE / rel).read_bytes(), rel


def test_r45_B_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/objboolcall.py', ROOT / 'il2cpp/dec/build.py',
              Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


# ---------------------------------------------------------------------------
# 3. real-fixture pins: every proved line retyped, declines byte-identical
# ---------------------------------------------------------------------------

WITNESS = [('unitask', 1318, '0x180e40b50'),
           ('unitask', 25791, '0x180fb6ae0'),
           ('survivors-roguelike-kit', 1737, '0x181256820')]


@pytest.mark.parametrize('fid,mi,va', WITNESS)
def test_r45_B_real_fixture_fire_retyped(fid, mi, va):
    rows = [r for r in CENSUS['rows'] if r['bucket'] == 'FIRE'
            and r['fixture'] == fid and r['mi'] == mi and r['va'] == va]
    assert rows
    body = _relift(fid, mi, va)
    assert _sha(body) != rows[0]['body_sha256']
    for p in rows:
        assert _has(body, p['expected_line']), p['expected_line']
        assert not _has(body, p['decl_line']), p['decl_line']


def test_r45_B_real_fixture_controls_in_fire_body_stay():
    body = _relift('unitask', 1318, '0x180e40b50')
    controls = [c for c in CENSUS['controls']
                if c['fixture'] == 'unitask' and c['mi'] == 1318
                and c.get('fresh_in_body')]
    assert controls
    for c in controls[:40]:
        assert _has(body, c['line']), c['line']


@pytest.mark.parametrize('fid,mi,va', [
    ('unitask', 1356, '0x180e3e000'),
    ('unitask', 3432, '0x180eacca0'),
])
def test_r45_B_real_fixture_decline_byte_identical(fid, mi, va):
    row = next(p for p in DECLINE if p['fixture'] == fid and p['mi'] == mi
               and p['va'] == va)
    body = _relift(fid, mi, va)
    assert _sha(body) == next(r['body_sha256'] for r in CENSUS['rows']
                              if r['fixture'] == fid and r['mi'] == mi
                              and r['va'] == va and r['call'] == row['call'])
    assert _has(body, next(r['decl_line'] for r in CENSUS['rows']
                           if r['fixture'] == fid and r['mi'] == mi
                           and r['va'] == va and r['call'] == row['call']))


def test_r45_B_in_body_decline_line_stays_while_fire_line_changes():
    """survivors mi458: `obj21 = k.TestBit(...)` declines in a body that fires."""
    fid, mi, va = 'survivors-roguelike-kit', 458, '0x1810c0400'
    body = _relift(fid, mi, va)
    decl = next(r['decl_line'] for r in CENSUS['rows']
                if r['fixture'] == fid and r['mi'] == mi and r['call'] == 'TestBit'
                and r['bucket'] == 'decline')
    fire = next(r for r in CENSUS['rows']
                if r['fixture'] == fid and r['mi'] == mi and r['bucket'] == 'FIRE')
    assert _has(body, decl)
    assert _has(body, fire['expected_line'])
    assert not _has(body, fire['decl_line'])


def test_r45_B_ab_report_all_fires_zero_controls_zero_problems():
    assert AB['status'] == 'pass'
    assert AB['head_base'] == AB['head_cand']
    assert AB['head_base'].startswith('8b19e53')
    assert AB['pinned_fire_rows'] == AB['changed_fire'] == 12
    assert AB['changed_fire_lines'] >= 12
    assert AB['changed_control'] == []
    assert AB['changed_decline'] == []
    assert AB['extra'] == []
    assert AB['problems'] == []
    assert len({p['fixture'] for p in FIRE}) == 2


def test_r45_B_revert_detector_neutralised_path_restores_old_spelling(monkeypatch):
    _fresh_modules()
    neutral = lambda dec, m, body: body
    monkeypatch.setattr(OB, 'rewrite_obj_bool_call_homes', neutral)
    monkeypatch.setattr(importlib.import_module('il2cpp.dec.objboolcall'),
                        'rewrite_obj_bool_call_homes', neutral)
    body = _relift_current('unitask', 1318, '0x180e40b50')
    row = next(p for p in FIRE if p['fixture'] == 'unitask' and p['mi'] == 1318)
    assert _has(body, row['decl_line'])
    assert not _has(body, row['expected_line'])
