"""r40-t1 pins: `char X = L;` -> `(char)L` / `unchecked((char)Lu)`.

This is a BODY/DECLARATION text rewrite on the last rendered body lines (the
r30 refzero seam), not a return-shape or zero-comparison emitter.  The decision
mirrors validation_reports/r40_scout/rule.py with exactly four ALLOWED_KEYS:
own-body char declaration + bare decimal literal, own-body freshness, this
MethodDef's own decoded immediate match, and no 32-bit `imul` in that extent.

Sharp decline gates pinned here:
  * FormulaParser mi71057 @0x1803FB230: identical text `char character1 =
    2166136261;` and a matching `mov ebx,811C9DC5h`, but `imul ebx,eax,
    1000193h` (FNV wide accumulator) -- correct repair is uint widening.
  * 17 same-MethodDef/VA/native-bytes controls with char LHS and non-literal
    RHS stay byte-identical.
  * 2 scout over-counts (`object obj9/obj10 = 0;` in mi5013) are declined:
    their own freshly lifted LHS is object-typed; only a file-wide char-name
    scan mislabelled them.  Rewriting would change boxing semantics.
  * 2 no-matching-immediate and 6 other wide-accumulator rows decline.

REVERT DETECTOR: module-level assertions name the new product entry points, so
collection fails on the pre-edit HEAD ace87ce.  A monkeypatch neutralises the
path and proves the witness lines return to the uncast spelling; real-fixture
tests re-lift the three witness shapes plus every decline family from the
checked-out source.
"""
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from il2cpp import Decompiler, Lifter
from il2cpp.dec import charnarrow as CH
from il2cpp.dec import narrowuint as NU
from il2cpp.dec.build import _BuildMixin
from il2cpp.dec.literal_rules import (
    POST_RENDER_RULES, rule_named)

# Revert detector: none of these exists at the pre-edit HEAD ace87ce.
assert rule_named('r40') is not None, \
    'r40 product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'body_facts', 'native_facts',
              'spelling', 'rewrite_char_integer_literals'):
    assert hasattr(CH, _name), 'r40 product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
SCOUT = MAIN / 'validation_reports' / 'r40_scout'
PINS = json.loads((SCOUT / 'pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
FIRE, CONTROL = PINS['fire'], PINS['control']


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


RULE = _load('r40_rule', SCOUT / 'rule.py')
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}
_LOAD = {}


def _il(fid):
    if fid not in _LOAD:
        mp, bp = FIXTURE_REL[fid]
        il = load(str(ROOT), str(MAIN / mp), str(MAIN / bp))
        # Test isolation: give this Il2Cpp its own synthetic-VA allocator so
        # re-lifting does not advance the process-wide types._SYNTH_NEXT_VA.
        # The daemon's test_synth_base_is_not_the_module_default pins that
        # counter at its initial value; a shared allocator would leak into it.
        il.__dict__['_synthetic_allocator'] = [0x70000000]
        _LOAD[fid] = il
    return _LOAD[fid]


from corpus_common import load, sha256 as fsha  # noqa: E402  (sys.path from ROOT/tools)


def _relift(fid, mi):
    il = _il(fid)
    m = il.meta.methods[mi]
    dec = Decompiler(Lifter(il))
    return [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]


def _sha(body):
    return hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()


def _has(body, text):
    return any(ln.strip() == text.strip() for ln in body)


def _find_pin(mi, role=None, fid=None):
    pool = FIRE if role == 'fire' else (CONTROL if role == 'control' else FIRE + CONTROL)
    return [p for p in pool if p['mi'] == mi and (fid is None or p['fixture'] == fid)]


# ---------------------------------------------------------------------------
# 1. decision-key discipline, pinned truth table, forbidden-input battery
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(CH.ALLOWED_KEYS) == set(RULE.ALLOWED_KEYS)
    assert len(CH.ALLOWED_KEYS) == 4
    assert not (set(CH.ALLOWED_KEYS) & set(CH.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'sample_constant', 'majority', 'candidate_order', 'file_name',
                'tree_name', 'literal_value_identity'):
        assert bad in CH.FORBIDDEN and bad not in CH.ALLOWED_KEYS
    assert all(set(p['facts']) == set(CH.ALLOWED_KEYS) for p in FIRE + CONTROL)


@pytest.mark.parametrize('p', FIRE + CONTROL)
def test_pin_truth_table_matches_scout_rule(p):
    assert CH.decide(p['facts']) is RULE.decide(p['facts'])
    assert CH.decide(p['facts']) is (p in FIRE)


def test_every_one_of_four_keys_is_load_bearing():
    f = FIRE[0]['facts']
    for key, bad in (('body_sig', False), ('fresh', False),
                     ('native_imm_matches', False), ('native_imul32', True)):
        q = dict(f)
        q[key] = bad
        assert CH.decide(q) is False


def test_forbidden_or_missing_keys_are_rejected():
    f = FIRE[0]['facts']
    for q in (dict(f, mi=9629), dict(f, va='0x180E1DE50'),
              dict(f, owner_name='BinaryReader'),
              {k: v for k, v in f.items() if k != 'native_imul32'}):
        with pytest.raises(ValueError):
            CH.decide(q)


def test_scout_forbidden_input_mutation_battery_zero_changes():
    mb = CENSUS['mutation_battery']
    assert mb['mutations'] == 165 and mb['changed'] == []
    assert RULE.mutation_battery() == mb


def test_census_and_spelling_thresholds():
    assert CENSUS['bucket_counts'] == {
        'FIRE': 74, 'no_native_imm_decline': 2,
        'wide_accum_decline': 6, 'not_fresh': 1}
    assert CENSUS['n_rows'] == 83 and len(CENSUS['fire_methoddefs']) == 31
    assert len(FIRE) == 71 and len({(p['fixture'], p['mi']) for p in FIRE}) == 30
    assert len(PINS['overcount']) == 3
    assert CH.spelling(0) == '(char)0'
    assert CH.spelling(48) == '(char)48'
    assert CH.spelling(65535) == '(char)65535'
    assert CH.spelling(65536) == 'unchecked((char)65536u)'
    assert CH.spelling(4294967295) == 'unchecked((char)4294967295u)'


@pytest.mark.parametrize('p', [p for p in FIRE if p['literal'] in (48, 4294967294, 4294967295)][:6])
def test_witness_shapes_spelled_value_faithfully(p):
    assert p['expected_line'].strip().endswith(CH.spelling(p['literal']) + ';')
    assert _find_pin(p['mi'], 'fire', p['fixture'])


@pytest.mark.parametrize('var', ['character10', 'obj32'])
def test_span_rewrite_preserves_digits_inside_identifiers(var):
    """The literal is replaced by SPAN, never by `line.replace(str(L), ...)`."""
    pins = [p for p in FIRE if p['var'] == var]
    assert pins
    for p in pins:
        assert p['line'].split('=')[0] == p['expected_line'].split('=')[0]
        body = _relift(p['fixture'], p['mi'])
        assert _has(body, p['expected_line'])
        assert not _has(body, p['line'])


# ---------------------------------------------------------------------------
# 2. decline gates (sharp imul, no immediate, over-count, same-VA non-literal)
# ---------------------------------------------------------------------------

def test_sharp_imul_control_declines_despite_identical_text_and_immediate():
    sharp = [p for p in PINS['wide_accum'] if p['mi'] == 71057]
    assert len(sharp) == 1
    p = sharp[0]
    assert p['va'].lower() == '0x1803fb230'
    assert p['line'].strip() == 'char character1 = 2166136261;'
    assert p['facts'] == dict(body_sig=True, fresh=True,
                              native_imm_matches=True, native_imul32=True)
    assert CH.decide(p['facts']) is False


def test_every_wide_accumulator_and_no_immediate_row_declines():
    assert len(PINS['wide_accum']) == 6 and len(PINS['no_native_imm']) == 2
    for p in PINS['wide_accum'] + PINS['no_native_imm']:
        assert p['facts']['fresh'] and CH.decide(p['facts']) is False
    # The sharp control has EVERY other gate true; only the imul gate stops it.
    sharp = [p for p in PINS['wide_accum'] if p['mi'] == 71057][0]
    assert all(sharp['facts'][k] for k in CH.ALLOWED_KEYS
               if k != 'native_imul32')


def test_scout_overcount_and_same_va_nonliteral_controls_decline():
    assert [(p['mi'], p['line'].strip()) for p in PINS['overcount']] == [
        (5013, 'object obj9 = 0;'), (5013, 'object obj10 = 0;'),
        (4870, 'object obj12 = 0;')]
    assert len(PINS['same_va_nonliteral']) >= 17
    for p in PINS['overcount'] + PINS['same_va_nonliteral']:
        assert p['facts']['body_sig'] is False
        assert CH.decide(p['facts']) is False


def test_roslyn_old_new_and_controls():
    assert COMPILE['old']['clean'] is False and 'CS0266' in COMPILE['old']['codes']
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control_char']['clean'] is True
    assert COMPILE['control_wide']['clean'] is True


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/charnarrow.py', ROOT / 'il2cpp/dec/build.py',
              Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


def test_declaration_shape_excludes_equality_and_control_heads():
    """The `return obj1 == 36` regression must never block `char character1`."""
    lines = ['char character1;', 'return obj1 == 36;',
             'if (character1 == 48) {', 'for (character1 = 0; ; ) {',
             'character1 += 48;']
    names, cands = CH.body_facts(lines)
    assert 'character1' in names
    assert cands == []


def test_literal_and_comment_barrier_and_trailing_comment_splice():
    masked_only = [
        'char character1;',
        'string s = "char character2 = 48;";',
        '// char character2 = 48;',
        '/* char character2 = 48; */',
        "char c = '4';",
    ]
    names, cands = CH.body_facts(masked_only)
    assert 'character1' in names and 'c' in names
    assert cands == []
    names, cands = CH.body_facts(['char character1 = 48; // keep me'])
    assert cands == [(0, 'character1', 48)]


def test_no_iced_declines_byte_for_byte(monkeypatch):
    body = ['char character1 = 48;']
    monkeypatch.setattr(CH, 'HAVE_ICED', False)
    assert CH.rewrite_char_integer_literals(object(), object(), body) is body


# ---------------------------------------------------------------------------
# 3. real fixtures: every witness fires, every pinned control stays identical
# ---------------------------------------------------------------------------

WITNESS_MIS = [('unitask', 9629), ('unitask', 29527), ('unitask', 1730)]


@pytest.mark.parametrize('fid,mi', WITNESS_MIS)
def test_real_fixture_witness_lines_fire(fid, mi):
    before = [p for p in FIRE if p['fixture'] == fid and p['mi'] == mi]
    assert before
    body = _relift(fid, mi)
    # Every pinned fire line is respelled, and the whole body differs from
    # its clean-base SHA (the A/B driver performs the line-by-line proof).
    assert _sha(body) != before[0]['body_sha256']
    for p in before:
        assert _has(body, p['expected_line']), (mi, p['expected_line'])
        assert not _has(body, p['line']), (mi, p['line'])


@pytest.mark.parametrize('fid,mi', [
    ('survivors-roguelike-kit', 71057),   # sharp imul control
    ('unitask', 4515),                    # second imul control
    ('unitask', 5013),                    # scout over-counts (object LHS)
    ('unitask', 6846),                    # no matching native immediate
])
def test_real_fixture_declines_are_byte_identical(fid, mi):
    """Control-only methods: the WHOLE body must match the clean base SHA."""
    pins = [p for p in CONTROL if p['fixture'] == fid and p['mi'] == mi]
    assert pins and not _find_pin(mi, 'fire', fid)
    body = _relift(fid, mi)
    assert _sha(body) == pins[0]['body_sha256'], (fid, mi)
    for p in pins:
        assert _has(body, p['line']), (fid, mi, p['line'])


@pytest.mark.parametrize('mi', [2856, 1704, 1720, 4870])
def test_real_fixture_mixed_body_controls_stay_unchanged(mi):
    """Same-VA char/non-literal controls inside FIRE methods stay intact.

    The A/B driver proves the line-by-line base/candidate diff; here the
    control lines must still be present verbatim while the fire lines are
    respelled.
    """
    pins = [p for p in CONTROL if p['fixture'] == 'unitask' and p['mi'] == mi]
    fires = _find_pin(mi, 'fire', 'unitask')
    assert pins and fires
    body = _relift('unitask', mi)
    for p in pins:
        assert _has(body, p['line']), (mi, p['line'])
    for p in fires:
        assert _has(body, p['expected_line']), (mi, p['expected_line'])


def test_revert_detector_neutralised_path_restores_old_spelling(monkeypatch):
    # r48-U also narrows this same uint-range literal in a char home. Neutralise
    # that later accepted pass too, so this detector still isolates r40 alone.
    monkeypatch.setattr(CH, 'rewrite_char_integer_literals',
                        lambda dec, m, body: body)
    monkeypatch.setattr(NU, 'rewrite_narrow_uint_literals',
                        lambda dec, m, body: body)
    body = _relift('unitask', 9629)
    assert _has(body, 'char character1 = 4294967295;')
    assert not _has(body, 'char character1 = unchecked((char)4294967295u);')
