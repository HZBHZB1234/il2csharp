"""r42-B pins: bool local consumed as an integer -> retype the local to int.

A body-text final-render rewrite (sibling of r30/r40/r41), NOT a cast and NOT
a literal re-spelling.  The decision is candidate_B/rule.py's exact four-key
AND; two conservative own-body refinements keep the scout's byte-identical
controls and the mixed-bool-use local untouched:

  * a name with a direct boolean use in its own body declines (mi40779's two
    census-FIRE rows: ``if (!flag2)``, ``flag2 = false``);
  * a bool declaration with a boolean-value initializer declines (the three
    pinned controls ``bool flag1 = isHeaderValue;``, ``bool flag2 = false;``,
    ``bool flag7 = flag2;``).

Real-fixture tests load a fresh Il2Cpp per test with a private
``_synthetic_allocator`` and rebind product symbols from the CURRENT
sys.modules generation (commits 3df3be3 / 39ddb93), so this module passes both
alone and after sibling A/B tests purge/re-import il2cpp.*.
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
from il2cpp.dec import boolasint as BA
from il2cpp.dec import boolint as BI


@pytest.fixture(autouse=True)
def _restore_module_generation():
    """Keep this file's sys.modules purging from leaking to later files.

    _fresh() deletes every ``il2cpp.*``/``corpus_common`` module and re-imports
    them. Later test modules (e.g. test_stack_scalar_zero_register.py) bind
    their classes at collection time, so leaving the new generation in place
    makes their run-time imports a different class object. Snapshot the
    collection-time modules once and restore them after every test.
    """
    keys = [k for k in sys.modules
            if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']
    saved = {k: sys.modules[k] for k in keys}
    yield
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.modules.update(saved)


# Revert detector: none of these exists at the pre-edit HEAD dd483b5.
assert rule_named('r42-B') is not None, \
    'r42-B product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'body_facts',
              'direct_bool_uses', 'bool_declarations', 'native_facts',
              'rewrite_bool_as_int'):
    assert hasattr(BA, _name), 'r42-B product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
BASE = Path(r'C:\Temp\_r42_base_t159wt')
SCOUT = ROOT / 'validation_reports' / 'r42_scout' / 'candidate_B'
PINS = json.loads((SCOUT / 'pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
VERDICT = json.loads((SCOUT / 'verdict.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
AB = json.loads((SCOUT / 'ab_run_report.json').read_text(encoding='utf-8'))
FIRE = PINS['fire']
DECLINED = PINS['fire_evidence_declined']
CONTROL = PINS['control']
NOCTX = PINS['no_int_context_decline']


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


RULE = _load('r42B_rule', SCOUT / 'rule.py')
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}
sys.path.insert(0, str(ROOT / 'tools'))
from corpus_common import load, sha256 as fsha  # noqa: E402


def _product():
    """Current-generation product symbols (sibling A/B tests re-import)."""
    from il2cpp import Decompiler as _D, Lifter as _L
    return _D, _L, importlib.import_module('il2cpp.dec.boolasint')


def _relift(fid, mi):
    D, L, _cur = _product()
    mp, bp = FIXTURE_REL[fid]
    il = load(str(ROOT), str(MAIN / mp), str(MAIN / bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    m = il.meta.methods[mi]
    dec = D(L(il))
    return [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]


def _sha(body):
    return hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()


def _has(body, text):
    want = text.strip()
    return any(ln.strip() == want for ln in body)


class _Insn:
    """Minimal immediate stand-in for pure rewrite gates."""

    def __init__(self, imm=None):
        self._imm = imm

    @property
    def op_count(self):
        return 1 if self._imm is not None else 0

    def op_kind(self, _i):
        return BA.OpKind.IMMEDIATE32

    def immediate(self, _i):
        return self._imm

    def __str__(self):
        return 'mov eax, 3'


def _fake_dec(imms):
    return SimpleNamespace(_r30_extent=(object(), [_Insn(v) for v in imms]))


def _fire_body():
    return ['unsafe', '{',
            '    bool flag1 = 3;',
            '    int num8 = flag1 + num4;',
            '}']


def _rewrite(dec, body):
    return BA.rewrite_bool_as_int(dec, dec._r30_extent[0], body)


# ---------------------------------------------------------------------------
# 1. decision-key discipline, truth table, battery
# ---------------------------------------------------------------------------

def test_r42_B_allowed_keys_exact_and_forbidden_disjoint():
    assert set(BA.ALLOWED_KEYS) == set(RULE.ALLOWED_KEYS)
    assert len(BA.ALLOWED_KEYS) == 4
    assert not (set(BA.ALLOWED_KEYS) & set(BA.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'sample_constant', 'majority', 'candidate_order',
                'literal_value_identity', 'file_name', 'tree_name'):
        assert bad in BA.FORBIDDEN and bad not in BA.ALLOWED_KEYS
    for r in CENSUS['rows']:
        if r['bucket'] == 'FIRE':
            assert set(r['facts']) == set(BA.ALLOWED_KEYS)
            assert BA.decide(r['facts']) is True
        else:
            assert BA.decide(r['facts']) is False


def test_r42_B_pin_truth_table_matches_scout_rule():
    f = dict(body_sig=True, int_context_use=True, fresh=True,
             native_imm_matches=True)
    assert BA.decide(f) is RULE.decide(f) is True
    for key in BA.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert BA.decide(q) is False
        assert BA.decide(q) is RULE.decide(q)


def test_r42_B_forbidden_or_missing_keys_rejected():
    f = dict(body_sig=True, int_context_use=True, fresh=True,
             native_imm_matches=True)
    for q in (dict(f, mi=29814), dict(f, va='0x180f35ad0'),
              dict(f, owner_name='IPAddressParser'),
              {k: v for k, v in f.items() if k != 'fresh'}):
        with pytest.raises(ValueError):
            BA.decide(q)


def test_r42_B_scout_mutation_battery_zero_changes():
    mb = CENSUS['decision_inputs']['mutation_battery']
    assert mb['mutations'] == 204 and mb['changed'] == []
    assert RULE.mutation_battery() == mb


def test_r42_B_census_counts_and_refinement_counts():
    assert CENSUS['bucket_counts'] == {
        'no_int_context_decline': 41, 'FIRE': 5}
    assert len(FIRE) == 3 and len(DECLINED) == 2 and len(CONTROL) == 3
    assert len(NOCTX) == 41
    assert len({(p['fixture'], p['mi'], p['va']) for p in FIRE}) == 3
    assert all(p['reason'] == 'direct_bool_use_and_bool_literal_initializer'
               for p in DECLINED)


def test_r42_B_roslyn_old_new_control():
    assert COMPILE['old']['clean'] is False
    assert set(COMPILE['old']['codes']) == {'CS0029', 'CS0019'}
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control']['clean'] is True
    assert VERDICT['verdict'] == 'proven' and VERDICT['problems'] == []


# ---------------------------------------------------------------------------
# 2. pure rewrite gates
# ---------------------------------------------------------------------------

def test_r42_B_fire_shape_retypes_declaration_only():
    body = _fire_body()
    out = _rewrite(_fake_dec([3, 4]), body)
    assert out[2] == '    int flag1 = 3;'
    assert out[3] == '    int num8 = flag1 + num4;'
    assert body[2] == '    bool flag1 = 3;'      # input not mutated
    assert out is not body


def test_r42_B_no_native_immediate_declines_identical_object():
    body = _fire_body()
    assert _rewrite(_fake_dec([]), body) is body


def test_r42_B_no_int_context_declines_all_41_shapes():
    # The census's dead bool locals have a bare int but no int consumer.
    body = ['unsafe', '{', '    bool flag6 = 62;', '}']
    assert _rewrite(_fake_dec([62]), body) is body
    names, uses, cands = BA.body_facts(body)
    assert names == {'flag6'} and uses == set() and cands == [(2, 'flag6', 62)]


def test_r42_B_direct_bool_use_declines_mi40779_shape():
    body = ['unsafe', '{', '            bool flag2 = false;',
            '            if (!flag2)', '            flag2 = 2;',
            '            else if (flag2 != 2)', '}']
    names, uses, cands = BA.body_facts(body)
    assert 'flag2' in uses
    assert cands == [(4, 'flag2', 2)]
    assert BA.direct_bool_uses(body, names) == {'flag2'}
    assert _rewrite(_fake_dec([2]), body) is body


def test_r42_B_bool_literal_initializer_controls_decline():
    for line in ('bool flag1 = isHeaderValue;', 'bool flag2 = false;',
                 'bool flag7 = flag2;'):
        body = ['unsafe', '{', '    ' + line,
                '    int num8 = flag1 + num4;', '}']
        assert _rewrite(_fake_dec([3, 4]), body) is body, line
    names, _uses, cands = BA.body_facts(['bool flag2 = false;',
                                         'bool flag7 = flag2;'])
    assert cands == []
    decls = BA.bool_declarations(['bool flag2 = false;', 'bool flag7 = flag2;'],
                                 names)
    assert decls == {}


def test_r42_B_hex_expression_initializer_keeps_exact_rhs():
    body = ['unsafe', '{', '    bool flag1 = (isNegative + 0x8);',
            '    flag1 = 3;', '    if (flag1 >= obj12)', '}']
    out = _rewrite(_fake_dec([3, 8]), body)
    assert out[2] == '    int flag1 = (isNegative + 0x8);'
    assert out[3] == '    flag1 = 3;'


def test_r42_B_literal_and_comment_barrier():
    body = ['unsafe', '{', '    bool flag1 = 3;',
            '    // bool flag9 = 4;',
            '    string s = "bool flag5 = 4;";',
            '    /* bool flag8 = 3; */',
            '    int num8 = flag1 + num4;', '}']
    names, uses, cands = BA.body_facts(body)
    assert names == {'flag1'} and uses == {'flag1'}
    assert cands == [(2, 'flag1', 3)]
    out = _rewrite(_fake_dec([3, 4]), body)
    assert out[2] == '    int flag1 = 3;'
    assert out[3] == body[3] and out[4] == body[4] and out[5] == body[5]
    # The census's whole-statement shape deliberately declines a trailing
    # comment; the masked tokens never create a false candidate.
    tc = _fire_body()
    tc[2] = '    bool flag1 = 3; // keep me'
    assert _rewrite(_fake_dec([3, 4]), tc) is tc
    names2, _uses2, cands2 = BA.body_facts(
        ['    string s = "bool flag5 = 4;";', '    /* bool flag8 = 3; */'])
    assert names2 == set() and cands2 == []


def test_r42_B_no_iced_declines_byte_for_byte(monkeypatch):
    monkeypatch.setattr(BA, 'HAVE_ICED', False)
    body = _fire_body()
    assert BA.rewrite_bool_as_int(object(), object(), body) is body


def test_r42_B_declaration_shape_excludes_comparison_and_equality():
    lines = ['bool flag1;', 'return obj1 == 3;', 'if (flag1 == 3) {',
             'flag1 += 3;', 'int num2 = 3;']
    names, uses, cands = BA.body_facts(lines)
    assert 'flag1' in names and cands == []


def test_r42_B_r19_to_r41_product_modules_byte_identical():
    """Only build.py's seam and the new boolasint.py may differ from clean HEAD."""
    for rel in ('il2cpp/dec/charnarrow.py', 'il2cpp/dec/intsigned.py',
                'il2cpp/dec/refzero.py', 'il2cpp/dec/entrycapture.py',
                'il2cpp/dec/typedraw.py'):
        assert (ROOT / rel).read_bytes() == (BASE / rel).read_bytes(), rel


def test_r42_B_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/boolasint.py', ROOT / 'il2cpp/dec/build.py',
              Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


# ---------------------------------------------------------------------------
# 3. real-fixture pins: fire retyped, declines/controls byte-identical
# ---------------------------------------------------------------------------

WITNESS = [('unitask', 29814), ('survivors-roguelike-kit', 40465),
           ('survivors-roguelike-kit', 76898)]


@pytest.mark.parametrize('fid,mi', WITNESS)
def test_r42_B_real_fixture_fire_retyped(fid, mi):
    pins = [p for p in FIRE if p['fixture'] == fid and p['mi'] == mi]
    assert pins
    body = _relift(fid, mi)
    assert _sha(body) != pins[0]['body_sha256']
    for p in pins:
        assert _has(body, p['expected_line']), (mi, p['expected_line'])
        assert not _has(body, p['decl_line']), (mi, p['decl_line'])
        assert _has(body, p['line']) or p['line'] == p['decl_line']


@pytest.mark.parametrize('fid,mi', [('survivors-roguelike-kit', 40779)])
def test_r42_B_real_fixture_bool_use_decline_byte_identical(fid, mi):
    pins = [p for p in DECLINED if p['fixture'] == fid and p['mi'] == mi]
    assert len(pins) == 2
    body = _relift(fid, mi)
    assert _sha(body) == pins[0]['body_sha256']
    for p in pins:
        assert _has(body, p['line'])
    for p in CONTROL:
        if p['mi'] == mi:
            assert _has(body, p['line'])


@pytest.mark.parametrize('fid,mi', [
    ('survivors-roguelike-kit', 76898),
])
def test_r42_B_real_fixture_controls_in_fire_method_stay(fid, mi):
    pins = [p for p in CONTROL if p['fixture'] == fid and p['mi'] == mi]
    assert pins
    body = _relift(fid, mi)
    for p in pins:
        assert _has(body, p['line']), (mi, p['line'])


@pytest.mark.parametrize('p', NOCTX[:4])
def test_r42_B_real_fixture_no_int_context_declines_byte_identical(p):
    body = _relift(p['fixture'], p['mi'])
    assert _sha(body) == p['body_sha256']
    assert _has(body, p['line'])


def test_r42_B_ab_report_three_fires_zero_controls_zero_problems():
    assert AB['status'] == 'pass'
    assert len(AB['changed_fire']) == 3
    assert AB['changed_control'] == []
    assert AB['changed_declined'] == []
    assert AB['changed_no_int_context'] == []
    assert AB['problems'] == []
    assert sorted(AB['changed_fire']) == sorted(AB['expected_changed_fire'])


def test_r42_B_revert_detector_neutralised_path_restores_old_spelling(monkeypatch):
    neutral = lambda dec, m, body: body
    monkeypatch.setattr(BA, 'rewrite_bool_as_int', neutral)
    monkeypatch.setattr(_product()[2], 'rewrite_bool_as_int', neutral)
    # r46-B/r48-B2 later retype out-of-domain bool homes to int; neutralise
    # them too so this detector still isolates r42-B alone.
    monkeypatch.setattr(BI, 'rewrite_bool_int_homes', neutral)
    body = _relift('unitask', 29814)
    assert _has(body, 'bool flag1 = 3;')
    assert not _has(body, 'int flag1 = 3;')
