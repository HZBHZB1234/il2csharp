"""r44 pins: dotted / generic-array home assigned bare `0` -> `null`.

This EXTENDS the shipped r43-A pass (`il2cpp/dec/refzeroassign.py`).  The product
edit is exactly one seam: the `_TYPE` regex used by `_DECL` is widened from a
single simple type name to a dotted / generic / multi-rank array spelling.  No
new module, no new choke, no `build.py` change, no change to `decide()`,
`_ASSIGN_ZERO_MASKED`, `_ASSIGN_ZERO_RAW`, or `native_facts()`.

Sharp gates pinned here:
  * 108 fresh-HEAD fire rows / 64 MethodDefs rewrite `= 0;` -> `= null;`;
  * 554 byte-identical controls in the SAME bodies (legal int/bool/boxing
    zeros, comparisons, casts);
  * ZERO line-level overlap with r43-A (52 rows) and r43-B (75 rows); MethodDef
    coincidences (mi51978, mi80911/28818/28821) rewrite DIFFERENT lines;
  * the 8 `X = 0f;` float-RHS rows in 3 dotted-array bodies DECLINE (a distinct
    RHS shape -- the recognizer needs a bare `0;`);
  * a genuine revert (neutralised rewrite) restores the bare spelling;
  * both r43-A's old pins and these new pins pass together (160 fire rows total).

Pins were derived from FRESH HEAD 7ff0fd8 re-lifts in
C:\\Temp\\_r44_base_t170wt (A) and C:\\Temp\\_r44_impl_t170wt (B).  Every real
fixture test loads its own Il2Cpp with a private synthetic-VA allocator and
rebinds product symbols from a FRESH import of the current sys.modules
generation (commits 3df3be3/39ddb93/91ff4ed); an autouse fixture restores the
collection-time generation after each test (no test_warm_daemon/stack_scalar
pollution).
"""
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from il2cpp import Decompiler, Lifter  # noqa: F401
from il2cpp.dec import refzeroassign as RZ
from il2cpp.dec.build import _BuildMixin  # noqa: F401


@pytest.fixture(autouse=True)
def _restore_module_generation():
    """Keep this file's sys.modules purging from leaking to later files."""
    keys = [k for k in sys.modules
            if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']
    saved = {k: sys.modules[k] for k in keys}
    yield
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.modules.update(saved)


# Revert detector: the widened `_TYPE` does not exist at pre-r44 HEAD.
assert RZ._TYPE == (r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:<[^;=]*>)?(?:\[\])*'), \
    'r44 _TYPE widening missing from il2cpp/dec/refzeroassign.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'ref_homes', 'body_facts',
              'native_facts', 'spelling', 'rewrite_refzero_assignments'):
    assert hasattr(RZ, _name), 'r43-A/r44 product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
SCOUT = MAIN / 'validation_reports' / 'r44_scout' / 'candidate_A'
IMPL = ROOT / 'validation_reports' / 'r44_impl'
PINS = json.loads((ROOT / 'tests' / 'r44_pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
READY = json.loads((SCOUT / 'ab_readiness.json').read_text(encoding='utf-8'))
AB = json.loads((IMPL / 'ab_result.json').read_text(encoding='utf-8'))
OVERLAP = json.loads((SCOUT / 'overlap.json').read_text(encoding='utf-8'))
DISJOINT = json.loads((SCOUT / 'disjointness.json').read_text(encoding='utf-8'))
VERDICT = json.loads((SCOUT / 'verdict.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
FIRE = PINS['fire']
CTRL = PINS['controls']
FLOAT = PINS['float_rhs']


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


RULE = _load('r44_rule', SCOUT / 'rule.py')
RULE_A = _load('r43_A_rule_scout',
               MAIN / 'validation_reports' / 'r43_scout' / 'candidate_A' / 'rule.py')
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}


def _fresh():
    """Drop every loaded il2cpp.* / corpus_common and import THIS generation."""
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    import importlib
    from il2cpp import Decompiler as _D, Lifter as _L
    return _D, _L, importlib.import_module('il2cpp.dec.refzeroassign')


def _relift(fid, mi, va, product=None):
    from corpus_common import load
    D, L, _cur = product or _fresh()
    mp, bp = FIXTURE_REL[fid]
    il = load(str(ROOT), str(MAIN / mp), str(MAIN / bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    m = next((x for x in il.meta.methods
              if x.index == mi and hex(x.addr) == va), None)
    assert m is not None, (fid, mi, va)
    dec = D(L(il))
    return [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]


def _sha(body):
    return hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()


def _has(body, text):
    want = text.strip()
    return any(ln.strip() == want for ln in body)


# Bodies are plain strings, so caching across tests is independent of the
# sys.modules generation restore (same discipline as test_r43_A).
_BODIES = {}


def _cached_relift(fid, mi, va):
    key = (fid, mi, va)
    if key not in _BODIES:
        _BODIES[key] = _relift(fid, mi, va)
    return _BODIES[key]


# ---------------------------------------------------------------------------
# 1. exact seam, decision discipline, scout parity
# ---------------------------------------------------------------------------

def test_only_type_regex_widened_and_narrow_is_strict_subset():
    assert RZ._TYPE == RULE.WIDE_TYPE_SRC
    assert RZ._TYPE != CENSUS['narrow_type_regex']
    for p in FIRE:
        ty = p['declared_type']
        assert RULE.WIDE_TYPE.fullmatch(ty), ty
        assert not RULE.NARROW_TYPE.fullmatch(ty), ty
        assert '.' in ty or '<' in ty
        assert ty.endswith('[]')


def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(RZ.ALLOWED_KEYS) == set(RULE.ALLOWED_KEYS) == set(RULE_A.ALLOWED_KEYS)
    assert len(RZ.ALLOWED_KEYS) == 4
    assert not (set(RZ.ALLOWED_KEYS) & set(RZ.FORBIDDEN))
    assert all(set(p['facts']) == set(RZ.ALLOWED_KEYS) for p in FIRE)


def test_pin_truth_table_matches_scout_rule_and_counts():
    for p in FIRE:
        assert RZ.decide(p['facts']) is RULE.decide(p['facts']) is True
    assert len(FIRE) == READY['expected']['fire_rows'] == CENSUS['n_fire_rows'] == 108
    assert len({(p['fixture'], p['mi'], p['va']) for p in FIRE}) == \
           READY['expected']['fire_methoddefs'] == CENSUS['n_fire_methoddefs'] == 64


def test_every_one_of_four_keys_is_load_bearing():
    f = FIRE[0]['facts']
    for key in RZ.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert RZ.decide(q) is False


def test_forbidden_or_missing_keys_are_rejected():
    f = dict(body_sig=True, ref_home=True, fresh=True, native_zero=True)
    for q in (dict(f, mi=3306), dict(f, va='0x180e91f40'),
              dict(f, owner_name='MonoCustomAttrs'),
              {k: v for k, v in f.items() if k != 'native_zero'}):
        with pytest.raises(ValueError):
            RZ.decide(q)


def test_scout_forbidden_input_mutation_battery_zero_changes():
    mb = CENSUS['mutation_battery']
    assert mb['mutations'] == 204 and mb['changed'] == []
    assert RULE.mutation_battery() == mb


def test_scout_verdict_and_roslyn_evidence():
    assert VERDICT['all_passed'] is True and len(VERDICT['checks']) == 25
    assert VERDICT['fire_rows'] == 108 and VERDICT['controls'] == 554
    assert COMPILE['old']['clean'] is False and COMPILE['old']['codes'] == ['CS0029']
    assert COMPILE['generic_old']['clean'] is False
    assert COMPILE['generic_old']['codes'] == ['CS0029']
    for k in ('new', 'generic_new', 'control'):
        assert COMPILE[k]['clean'] is True and COMPILE[k]['exit'] == 0


# ---------------------------------------------------------------------------
# 2. pure rewrite gates
# ---------------------------------------------------------------------------

class _Insn:
    def __init__(self, imm=None):
        self._imm = imm

    @property
    def op_count(self):
        return 1 if self._imm is not None else 0

    def op_kind(self, _i):
        return RZ.OpKind.IMMEDIATE32

    def immediate(self, _i):
        return self._imm

    def __str__(self):
        return 'mov eax, 0'


def _fake_dec(imms=(0,)):
    m = object()
    return SimpleNamespace(_r30_extent=(m, [_Insn(v) for v in imms])), m


def test_dotted_generic_and_multirank_array_homes_fire():
    lines = [
        'UnityEngine.Vector2[] vector2Array1 = vertices;',
        'System.Collections.Generic.KeyValuePair<string, object>[] pairArray1 = default;',
        'UnityEngine.Vector2[][] grid1 = value;',
        'vector2Array1 = 0;', 'pairArray1 = 0;', 'grid1 = 0;']
    homes, cands = RZ.body_facts(lines)
    assert homes == {'vector2Array1', 'pairArray1', 'grid1'}
    assert cands == ((3, 'vector2Array1'), (4, 'pairArray1'), (5, 'grid1'))
    dec, m = _fake_dec()
    out = RZ.rewrite_refzero_assignments(dec, m, lines)
    assert out[3:] == ['vector2Array1 = null;', 'pairArray1 = null;',
                       'grid1 = null;']
    assert lines[3] == 'vector2Array1 = 0;'  # never mutates input


def test_r43_A_simple_homes_still_fire_after_widening():
    lines = ['string[] textArray4 = value;', 'string obj13 = default;',
             'byte[] byteArray1 = value;',
             'textArray4 = 0;', 'obj13 = 0;', 'byteArray1 = 0;']
    dec, m = _fake_dec()
    out = RZ.rewrite_refzero_assignments(dec, m, lines)
    assert out[3:] == ['textArray4 = null;', 'obj13 = null;',
                       'byteArray1 = null;']


def test_float_rhs_shape_declines():
    lines = ['UnityEngine.Vector2[] vector2Array1 = vertices;',
             'vector2Array1 = 0f;']
    homes, cands = RZ.body_facts(lines)
    assert homes == {'vector2Array1'} and cands == ()
    dec, m = _fake_dec()
    assert RZ.rewrite_refzero_assignments(dec, m, lines) is lines


def test_comparisons_casts_and_control_heads_never_fire():
    lines = ['UnityEngine.Vector2[] vector2Array1 = value;',
             'if (vector2Array1 == 0) {', 'if (vector2Array1 != 0) {',
             'flag = vector2Array1 >= 0;', 'vector2Array1 += 0;',
             'vector2Array1 = (UnityEngine.Vector2[])0;',
             'return vector2Array1;', 'vector2Array1 = 1;']
    dec, m = _fake_dec()
    out = RZ.rewrite_refzero_assignments(dec, m, lines)
    assert out is lines


def test_object_bool_and_value_homes_decline():
    lines = ['object obj7 = 0;', 'bool flag1 = 0;', 'int num2 = 0;',
             'obj7 = 0;', 'flag1 = 0;', 'num2 = 0;']
    dec, m = _fake_dec()
    assert RZ.rewrite_refzero_assignments(dec, m, lines) is lines


def test_ambiguous_and_nonzero_and_literal_barrier():
    lines = ['UnityEngine.Vector2[] vector2Array1 = value;',
             'object vector2Array1 = value;',  # ambiguous home
             'string s = "vector2Array1 = 0;";', '// vector2Array1 = 0;',
             '/* vector2Array1 = 0; */', 'vector2Array1 = 0;']
    homes, cands = RZ.body_facts(lines)
    assert 'vector2Array1' not in homes and cands == ()
    dec, m = _fake_dec()
    assert RZ.rewrite_refzero_assignments(dec, m, lines) is lines


def test_no_native_zero_or_wrong_extent_declines_byte_for_byte(monkeypatch):
    body = ['UnityEngine.Vector2[] vector2Array1 = value;', 'vector2Array1 = 0;']
    dec, m = _fake_dec([1, 2, 3])
    assert RZ.rewrite_refzero_assignments(dec, m, body) is body
    monkeypatch.setattr(RZ, 'HAVE_ICED', False)
    dec0, m0 = _fake_dec([0])
    assert RZ.rewrite_refzero_assignments(dec0, m0, body) is body
    monkeypatch.setattr(RZ, 'HAVE_ICED', True)
    assert RZ.rewrite_refzero_assignments(object(), object(), body) is body


def test_r38_r42_products_never_fired_on():
    lines = ['char character1 = 4294967295;', 'int num1 = -1;',
             'bool flag1 = 0;', 'System.DateTimeKind dateTimeKind1 = 2;',
             'UnityEngine.Vector2[] vector2Array1 = value;',
             'vector2Array1 = 0;']
    dec, m = _fake_dec()
    out = RZ.rewrite_refzero_assignments(dec, m, lines)
    assert out[:4] == lines[:4] and out[5] == 'vector2Array1 = null;'


def test_earlier_product_modules_byte_identical():
    for rel in ('il2cpp/dec/charnarrow.py', 'il2cpp/dec/intsigned.py',
                'il2cpp/dec/intunsigned.py', 'il2cpp/dec/boolasint.py',
                'il2cpp/dec/enumcast.py', 'il2cpp/dec/refzero.py',
                'il2cpp/dec/entrycapture.py', 'il2cpp/dec/stackframe.py',
                'il2cpp/dec/build.py'):
        assert (ROOT / rel).read_bytes() == (MAIN / rel).read_bytes(), rel


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/refzeroassign.py', ROOT / 'il2cpp/dec/build.py',
              Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


# ---------------------------------------------------------------------------
# 3. disjointness with r43-A / r43-B / r33-r37 and combined 160 rows
# ---------------------------------------------------------------------------

def test_line_level_disjointness_with_r43_A_and_B():
    assert OVERLAP['r43_A']['line_overlap'] == []
    assert OVERLAP['r43_B']['line_overlap'] == []
    assert OVERLAP['r43_A']['their_fire_rows'] == 52
    assert OVERLAP['r43_B']['their_fire_rows'] == 75
    # MethodDef coincidences rewrite DIFFERENT lines in the same body.
    r43a_mi = {mi for _f, mi, _v in OVERLAP['r43_A']['methoddef_overlap']}
    r43b_mi = {mi for _f, mi, _v in OVERLAP['r43_B']['methoddef_overlap']}
    assert 51978 in r43a_mi
    assert {80911, 28818, 28821} <= r43b_mi
    for p in FIRE:
        if p['mi'] in r43a_mi | r43b_mi:
            assert p['declared_type'].endswith('[]') and '.' in p['declared_type']


def test_comparisons_bool_homes_and_r33_r37_lines_byte_identical():
    d = DISJOINT
    assert d['r43A_simple_rows_at_head'] == 0
    assert d['r43B_bool_home_rows'] == 0
    assert d['comparison_or_cast_rows'] == 196
    assert d['widened_rows_narrow_match'] == 0
    assert d['no_fire_outside_declared_array'] is True
    assert d['no_fire_on_bool_home'] is True
    assert d['no_fire_on_comparison'] is True
    assert d['no_fire_on_cast'] is True


def test_combined_r43_A_and_r44_fire_set_is_160_rows():
    pins_a = json.loads((ROOT / 'tests' / 'r43_A_pins.json').read_text(encoding='utf-8'))
    # Row counts are literal: repeated line text inside one body is several
    # rows, so dedupe by (fixture, mi, va, line) would undercount r43-A.
    assert len(pins_a['fire']) == 52 and len(FIRE) == 108
    assert 52 + 108 == 160
    # The scout proved zero LINE-level overlap (MethodDef coincidences rewrite
    # different lines), so the union is exactly the two disjoint row sets.
    assert OVERLAP['r43_A']['line_overlap'] == []
    assert OVERLAP['r43_B']['line_overlap'] == []


# ---------------------------------------------------------------------------
# 4. real fixtures: fresh HEAD re-lifts
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('p', FIRE,
                         ids=[p['fixture'] + ':mi' + str(p['mi'])
                              + ':li' + str(p['li']) for p in FIRE])
def test_real_fixture_fire_rows_respelled(p):
    body = _cached_relift(p['fixture'], p['mi'], p['va'])
    assert _sha(body) == p['cand_body_sha256']
    assert _sha(body) != p['base_body_sha256']
    assert _has(body, p['new_line'])
    assert not _has(body, p['line'])


@pytest.mark.parametrize('p', CTRL)
def test_real_fixture_same_body_controls_byte_identical(p):
    body = _cached_relift(p['fixture'], p['mi'], p['va'])
    assert _sha(body) == p['cand_body_sha256']
    assert len(body) > p['li']
    assert body[p['li']].strip() == p['line'].strip()


@pytest.mark.parametrize('p', FLOAT)
def test_real_fixture_float_rhs_rows_decline(p):
    body = _cached_relift(p['fixture'], p['mi'], p['va'])
    assert _sha(body) == p['body_cand_sha256']
    assert body[p['li']].strip() == p['line'].strip()
    assert body[p['li']].strip() == p['cand_line'].strip()
    assert '= null;' not in body[p['li']]
    lhs = p['line'].split('=')[0].strip()
    assert not any(ln.strip() == lhs + ' = null;' for ln in body)


def test_float_only_body_is_byte_identical_to_base():
    rows = [p for p in FLOAT if p['mi'] == 25661]
    assert rows
    b = _cached_relift('unitask', 25661, '0x180fbf8a0')
    assert _sha(b) == rows[0]['body_base_sha256'] == rows[0]['body_cand_sha256']


def test_revert_detector_neutralised_path_restores_old_spelling(monkeypatch):
    neutral = lambda dec, m, body: body
    prod = _fresh()
    monkeypatch.setattr(prod[2], 'rewrite_refzero_assignments', neutral)
    monkeypatch.setattr(RZ, 'rewrite_refzero_assignments', neutral)
    body = _relift('survivors-roguelike-kit', 51978, '0x181d46160', product=prod)
    assert _has(body, 'vector2Array1 = 0;')
    assert not _has(body, 'vector2Array1 = null;')


# ---------------------------------------------------------------------------
# 5. A/B evidence
# ---------------------------------------------------------------------------

def test_ab_readiness_and_real_ab_pass():
    assert READY['patch']['seam'].startswith('il2cpp/dec/refzeroassign.py')
    assert READY['simulation']['verdict'] == 'PASS'
    assert READY['simulation']['changed_fire'] == 108
    assert READY['simulation']['changed_control'] == 0
    assert READY['simulation']['extra'] == 0
    assert READY['simulation']['problems'] == 0
    assert AB['verdict'] == 'PASS'
    assert AB['changed_fire'] == AB['fire_rows_total'] == 108
    assert AB['changed_control'] == 0 and AB['control_rows'] == 554
    assert AB['extra'] == 0 and AB['problems'] == 0
    assert AB['head'] == PINS['head'] == AB['base_head'] == PINS['base_head'] == \
           '7ff0fd87aaf467686d049f73f02b32e8e8ed1c73'
    # Scout HEAD 3aac288 and task HEAD 7ff0fd8 differ only by scout artifacts;
    # the base source fingerprint is byte-identical to the scout's.
    assert CENSUS['head'] == READY['expected']['head'] == \
           '3aac2880e4a120d92058726286ac253f77b62e6e'
    assert AB['base_source_fingerprint'] == PINS['base_source_fingerprint'] == \
           CENSUS['source_fingerprint'] == READY['expected']['source_fingerprint']
    assert AB['source_fingerprint'] == PINS['source_fingerprint']
