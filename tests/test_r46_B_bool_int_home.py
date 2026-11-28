"""r46-B pins: out-of-domain integer literal in a proved bool home -> int.

A body-text TYPE RETYPE (sibling of r30/r40/r41/r42/r43/r45), not a cast and
not a literal-only re-spelling.  The product mirrors the scout's
``candidate_B/census.py`` recognizers exactly (same ``_DECL``/``_ASSIGN``/
``_INT`` gates, same ``homes_of``/``uses_of`` decline gates, same decl/tf line
selection) and adds one native proof: every out-of-domain value must be an
immediate of THIS MethodDef's own decoded extent.  Any Boolean-context use of
the home (``if (X)``, ``!X``, ``X ?``, ``X &&``, ``X ||``) declines the whole
home -- sur mi40779 @ 0x181888560 is the recorded pin.

Real-fixture tests load a fresh Il2Cpp per test with a private
``_synthetic_allocator`` and rebind product symbols from the CURRENT
sys.modules generation.  An autouse fixture restores the collection-time
module generation after every test so sibling modules keep valid classes.
"""
import hashlib
import gzip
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
from il2cpp.dec import boolint as BI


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


# Revert detectors: none of these exists at the clean HEAD 2ca36e6.
assert rule_named('r46-B') is not None, \
    'r46-B product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'homes_of', 'uses_of',
              'classify', 'native_imms32', 'rewrite_bool_int_homes'):
    assert hasattr(BI, _name), 'r46-B product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
BASE = Path(r'C:\Temp\_r46_B_base_t180wt')
SCOUT = ROOT / 'validation_reports' / 'r46_scout'
HERE = ROOT / 'validation_reports' / 'r46_B'
PINS = json.loads((HERE / 'pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads(
    (SCOUT / 'candidate_B' / 'census.json').read_text(encoding='utf-8'))
VERDICT = json.loads((SCOUT / 'verdict.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (HERE / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
AB = json.loads((HERE / 'ab_run_report.json').read_text(encoding='utf-8'))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# The r46-B scout recorded its rule as census.classify + ab_rule.apply_B.
CENSUS_RULE = _load('r46B_census', SCOUT / 'candidate_B' / 'census.py')
AB_RULE = _load('r46B_ab_rule', SCOUT / 'ab_rule.py')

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
    """One fixture load from the CURRENT module generation, private allocator."""
    from corpus_common import load
    mp, bp = FIXTURE_REL[fid]
    il = load(str(ROOT), str(MAIN / mp), str(MAIN / bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    m = next((x for x in il.meta.methods
              if x.index == mi and hex(x.addr) == va), None)
    assert m is not None, (fid, mi, va)
    pkg = importlib.import_module('il2cpp')
    dec = pkg.Decompiler(pkg.Lifter(il))
    return [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]


def _relift(fid, mi, va):
    """One fresh module generation + one fresh Il2Cpp per test."""
    _fresh_modules()
    return _relift_current(fid, mi, va)


def _sha(body):
    return hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()


def _has(body, text):
    want = str(text).strip()
    return any(str(ln).strip() == want for ln in body)


class _Insn:
    def __init__(self, imm):
        self._imm = imm

    @property
    def op_count(self):
        return 1

    def op_kind(self, _i):
        return BI.OpKind.IMMEDIATE32

    def immediate(self, _i):
        return self._imm

    def __str__(self):
        return 'mov eax, %d' % self._imm


def _fake_dec(imms):
    return SimpleNamespace(_r30_extent=(object(), [_Insn(v) for v in imms]))


def _rewrite(dec, body):
    return BI.rewrite_bool_int_homes(dec, dec._r30_extent[0], body)


def _fire_body():
    return ['unsafe', '{',
            '    bool flag1;',
            '    flag1 = 2;',
            '    flag1 = true;',
            '    flag1 = false;',
            '}']


# ---------------------------------------------------------------------------
# 1. decision-key discipline and full-corpus parity with the scout rule
# ---------------------------------------------------------------------------

def test_r46_B_allowed_keys_exact_and_forbidden_disjoint():
    assert set(BI.ALLOWED_KEYS) == {
        'bool_home', 'out_of_domain_decimal', 'no_boolean_context_use',
        'fresh', 'native_imm_matches'}
    assert not (set(BI.ALLOWED_KEYS) & set(BI.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'field_name', 'sample_constant', 'majority', 'candidate_order',
                'raw_bytes_outside_own_extent', 'fixture_name'):
        assert bad in BI.FORBIDDEN and bad not in BI.ALLOWED_KEYS


def test_r46_B_pin_truth_table_matches_gate():
    f = {k: True for k in BI.ALLOWED_KEYS}
    assert BI.decide(f) is True
    for key in BI.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert BI.decide(q) is False
    for q in (dict(f, mi=184), dict(f, va='0x180d2fa30'),
              dict(f, method_name='Sort'), dict(f, source_text='bool flag5'),
              {k: v for k, v in f.items() if k != 'native_imm_matches'}):
        with pytest.raises(ValueError):
            BI.decide(q)


def test_r46_B_classify_matches_scout_on_full_fresh_corpus():
    """All 108,498 rows: same fires, same declines, exact key dictionaries."""
    nf = nm = 0
    path = SCOUT / 'corpus.jsonl.gz'
    with gzip.open(path, 'rt', encoding='utf-8') as fh:
        for raw in fh:
            row = json.loads(raw)
            body = row['body']
            got_f, got_d = BI.classify(body)
            want_f, want_d = CENSUS_RULE.classify(body)
            assert got_f == want_f and got_d == want_d, row['mi']
            nf += len(got_f)
            nm += bool(got_f)
    assert nf == CENSUS['n_fire_homes'] == PINS['census_summary']['n_fire_homes']
    assert nm == CENSUS['n_fire_methoddefs'] == 23


def test_r46_B_scout_evidence_and_roslyn_old_new_control():
    assert PINS['counts']['total'] == 19
    assert PINS['counts']['B_fire'] == 4 and PINS['counts']['B_control'] == 4
    assert PINS['counts']['B_decline_gate'] == 1
    cand_b = next(c for c in VERDICT['candidates'] if c['id'] == 'B')
    assert cand_b['verdict'] == 'PROVEN'
    assert all(VERDICT['global_checks'].values())
    assert COMPILE['old']['clean'] is False
    assert set(COMPILE['old']['codes']) == {'CS0029'}
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control']['clean'] is True


# ---------------------------------------------------------------------------
# 2. pure rewrite gates: fire shape, every decline, line locality
# ---------------------------------------------------------------------------

def test_r46_B_fire_retypes_declaration_and_true_false_only():
    body = _fire_body()
    out = _rewrite(_fake_dec([2]), body)
    assert out[2] == '    int flag1;'
    assert out[3] == '    flag1 = 2;'
    assert out[4] == '    flag1 = 1;'
    assert out[5] == '    flag1 = 0;'
    assert all(out[i] == body[i] for i in (0, 1, 6))
    assert body[2] == '    bool flag1;'      # input not mutated
    assert out is not body


def test_r46_B_bool_declaration_initializer_parity_with_census():
    # The census captures a declaration's RHS WITH its trailing `;`, so its
    # tf_lines contain only whole-RHS assignment statements.  Mirror that
    # exactly: this shape is not among the 29 proved homes.
    body = ['unsafe', '{', '    bool flag1 = true;', '    flag1 = 3;', '}']
    want, want_changed, _ = AB_RULE.apply_B(body)
    out = _rewrite(_fake_dec([3]), body)
    assert out == want and want_changed == [2]
    assert out[2] == '    int flag1 = true;'
    assert out[3] == '    flag1 = 3;'


def test_r46_B_no_native_immediate_declines_identical_object():
    body = _fire_body()
    assert _rewrite(_fake_dec([]), body) is body
    assert BI.native_imms32([]) == set()
    assert BI.native_imms32([_Insn(0xFFFFFFFF)]) == {0xFFFFFFFF}


def test_r46_B_zero_one_only_home_declines():
    body = ['unsafe', '{', '    bool flag1;',
            '    flag1 = 0;', '    flag1 = 1;', '}']
    fires, declines = BI.classify(body)
    assert fires == [] and declines == []
    assert _rewrite(_fake_dec([0, 1]), body) is body


def test_r46_B_hex_and_suffixed_literals_decline():
    for lit in ('0x3E', '3U', '2L', '3f', '2u'):
        body = ['unsafe', '{', '    bool flag1;', '    flag1 = %s;' % lit, '}']
        fires, _declines = BI.classify(body)
        assert fires == [], lit
        assert _rewrite(_fake_dec([2, 3, 62]), body) is body, lit


def test_r46_B_ambiguous_home_type_declines():
    body = ['unsafe', '{', '    bool flag1;', '    int flag1 = 3;', '}']
    assert BI.homes_of([str(x).strip() for x in body]).get('flag1') is None
    fires, _declines = BI.classify(body)
    assert fires == []
    assert _rewrite(_fake_dec([3]), body) is body


def test_r46_B_boolean_context_use_declines_mi40779_shape():
    body = ['unsafe', '{', '    bool flag2 = false;',
            '    if (!flag2)', '    flag2 = 2;',
            '    else if (flag2 - 1)', '}']
    fires, declines = BI.classify(body)
    assert fires == []
    assert declines and declines[0]['reason'] == 'boolean_context_use'
    assert _rewrite(_fake_dec([2]), body) is body
    for use in ('    if (flag2)', '    flag1 = flag2 ? 2 : 1;',
                '    int num = flag2 && 1;'):
        b = ['unsafe', '{', '    bool flag2;', '    flag2 = 2;', use, '}']
        assert _rewrite(_fake_dec([2]), b) is b, use


def test_r46_B_true_false_assignment_without_out_of_domain_declines():
    body = ['unsafe', '{', '    bool flag1;', '    flag1 = true;', '}']
    assert BI.classify(body)[0] == []
    assert _rewrite(_fake_dec([]), body) is body


def test_r46_B_literal_comment_and_other_home_lines_untouched():
    body = ['unsafe', '{',
            '    bool flag1;',
            '    flag1 = 4;',
            '    int num1 = 4;',
            '    string s = "bool flag9 = 4;";',
            '    // bool flag8 = 4;',
            '    /* bool flag7 = 4; */',
            '}']
    out = _rewrite(_fake_dec([4]), body)
    assert out[2] == '    int flag1;'
    assert all(out[i] == body[i] for i in (0, 1, 3, 4, 5, 6, 7, 8))


def test_r46_B_no_iced_declines_byte_for_byte(monkeypatch):
    monkeypatch.setattr(BI, 'HAVE_ICED', False)
    body = _fire_body()
    assert BI.rewrite_bool_int_homes(object(), object(), body) is body


def test_r46_B_scout_apply_B_parity_on_pure_body():
    body = _fire_body()
    want, want_changed, _ = AB_RULE.apply_B(body)
    got = _rewrite(_fake_dec([2]), body)
    assert got == want
    assert want_changed == [2, 4, 5]


# ---------------------------------------------------------------------------
# 3. real-fixture pins (fresh loads, private allocator) + A/B report
# ---------------------------------------------------------------------------

def test_r46_B_ab_report_counts_and_lines():
    assert AB['status'] == 'pass'
    assert AB['head_base'] == AB['head_cand']
    assert AB['fire_methoddefs'] == AB['census_fire_methoddefs'] == 23
    assert AB['fire_homes'] == AB['census_fire_homes'] == 29
    assert AB['changed_control'] == [] and AB['problems'] == []
    assert len(AB['per_body']) == 23


@pytest.mark.parametrize('pin', PINS['B_fire'])
def test_r46_B_real_fixture_fire_retains_exact_scout_diff(pin):
    key = (pin['fixture'], pin['mi'], pin['va'])
    rec = next(p for p in PINS['B_fire_expected']
               if (p['fixture'], p['mi'], p['va']) == key)
    per = next(p for p in AB['per_body']
               if (p['fixture'], p['mi'], p['va']) == key)
    body = _relift(*key)
    assert _sha(body) == per['cand_sha']
    for d in rec['diffs']:
        assert body[d['line']] == d['new']
        assert body[d['line']] != d['old']
    assert per['changed'] == rec['changed_lines']


@pytest.mark.parametrize('pin', PINS['B_control'])
def test_r46_B_real_fixture_control_stays_bool(pin):
    key = (pin['fixture'], pin['mi'], pin['va'])
    body = _relift(*key)
    assert _has(body, pin['line'])
    assert BI.classify(body)[0] == []
    assert not any(str(ln).strip().startswith('int flag1 = ') for ln in body)


@pytest.mark.parametrize('pin', PINS['B_decline_gate'])
def test_r46_B_real_fixture_boolean_context_decline_byte_identical(pin):
    key = (pin['fixture'], pin['mi'], pin['va'])
    body = _relift(*key)
    for line in pin['expected_lines']:
        assert _has(body, line), (key, line)
    fires, declines = BI.classify(body)
    assert fires == []
    assert any(d['reason'] == pin['reason'] for d in declines)


def test_r46_B_revert_detector_neutralised_seam_restores_old_spelling(monkeypatch):
    neutral = lambda dec, m, body: body
    # The choke lazily imports from the CURRENT generation, so patch that one.
    _fresh_modules()
    monkeypatch.setattr(importlib.import_module('il2cpp.dec.boolint'),
                        'rewrite_bool_int_homes', neutral)
    pin = next(p for p in PINS['B_fire'] if p['mi'] == 184)
    body = _relift_current(pin['fixture'], pin['mi'], pin['va'])
    assert _has(body, 'bool flag5;')
    assert _has(body, 'bool flag6;')
    assert not _has(body, 'int flag5;')
    assert not _has(body, 'int flag6;')


def test_r46_B_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/boolint.py', ROOT / 'il2cpp/dec/build.py',
              HERE / 'pins.json', HERE / 'ab_run_report.json', Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name
