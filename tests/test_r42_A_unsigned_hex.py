"""r42-A pins: `uint`/`ulong` home assigned a bare negative literal -> hex.

This is a BODY-TEXT literal re-spelling on the last rendered body lines (a
sibling of the r30/r40/r41 chokes), NOT a cast insertion and NOT a
return-shape emitter.  It mirrors validation_reports/r42_scout/candidate_A/
rule.py with exactly three ALLOWED_KEYS: own-body unsigned declaration +
bare negative literal (whole statement or ternary arm), own-body freshness,
and THIS MethodDef's own decoded immediate match.

Sharp decline gates pinned here:
  * 6 freshly re-lifted signed-home lines with the same 64-bit immediate
    (`int num92 = -4;`, `num27 = -1;`, `num1 = -2147483648;`, ...) stay
    byte-identical, including inside fire MethodDefs (SpookyHash has a dozen
    `int numN = -2401053088876216593;` lines that must NOT change);
  * 5 rows that vanished at HEAD decline;
  * r40 char lines and r41 positive uint-range int lines are never touched.

REVERT DETECTOR: module-level assertions name the new product entry points, so
collection fails on the pre-edit HEAD dd483b5.  A monkeypatch neutralises the
path and proves the witness lines return to their bare negative spelling.
Every real-fixture test loads its own Il2Cpp with a private synthetic-VA
allocator and rebinds product symbols from a FRESH import of the current
sys.modules generation (cf. commits 3df3be3/39ddb93), so re-lifts are
order-independent even after sibling A/B tests purge/re-import il2cpp.*.

All body pins (tests/r42_A_pins.json) were derived from FRESH dd483b5
re-lifts in C:\\Temp\\_r42_impl_t158wt -- no frozen trees.
"""
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from il2cpp import Decompiler, Lifter
from il2cpp.dec import charnarrow as CH
from il2cpp.dec import intsigned as IS
from il2cpp.dec import intunsigned as IU
from il2cpp.dec.build import _BuildMixin
from il2cpp.dec.literal_rules import (
    POST_RENDER_RULES, rule_named)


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
assert rule_named('r42-A') is not None, \
    'r42-A product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'body_facts',
              'native_facts', 'spelling', 'rewrite_unsigned_integer_literals'):
    assert hasattr(IU, _name), 'r42-A product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
# candidate_A is scout evidence, not product: read it from THIS checkout's
# authority path (it post-dates the pinned source HEAD dd483b5).
SCOUT = MAIN / 'validation_reports' / 'r42_scout' / 'candidate_A'
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
CONTROL_EVIDENCE = json.loads(
    (SCOUT / 'controls.json').read_text(encoding='utf-8'))
VERDICT = json.loads((SCOUT / 'verdict.json').read_text(encoding='utf-8'))
AB = json.loads((SCOUT / 'ab_readiness.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
PINS = json.loads((ROOT / 'tests' / 'r42_A_pins.json').read_text(encoding='utf-8'))
FIRE = PINS['fire']
CTRL = PINS['controls']
CTRL_ROWS = CONTROL_EVIDENCE['controls']


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


RULE = _load('r42_A_rule', SCOUT / 'rule.py')
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                 'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}


def _fresh():
    """Drop every loaded il2cpp.* / corpus_common and import THIS generation.

    Sibling A/B tests purge/re-import the package; symbols captured at
    collection time (IU/IS/CH below) then belong to an older generation.
    Re-lifts must use the CURRENT one so a monkeypatch, the fixture object and
    the product choke all agree.
    """
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    import importlib
    from il2cpp import Decompiler as _D, Lifter as _L
    return _D, _L, importlib.import_module('il2cpp.dec.intunsigned')


def _relift(fid, mi, product=None):
    # One Il2Cpp per test, with a private synthetic-VA allocator, so
    # re-lifting neither reads nor advances types._SYNTH_NEXT_VA.
    from corpus_common import load
    D, L, _cur_iu = product or _fresh()
    mp, bp = FIXTURE_REL[fid]
    il = load(str(ROOT), str(MAIN / mp), str(MAIN / bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    m = il.meta.methods[mi]
    dec = D(L(il))
    return [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]


def _sha(body):
    return hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()


def _has(body, text):
    return any(ln.strip() == text.strip() for ln in body)


# ---------------------------------------------------------------------------
# 1. decision-key discipline, pinned truth table, forbidden-input battery
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(IU.ALLOWED_KEYS) == set(RULE.ALLOWED_KEYS)
    assert len(IU.ALLOWED_KEYS) == 3
    assert not (set(IU.ALLOWED_KEYS) & set(IU.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'sample_constant', 'majority', 'candidate_order', 'file_name',
                'tree_name', 'literal_value_identity'):
        assert bad in IU.FORBIDDEN and bad not in IU.ALLOWED_KEYS
    assert all(set(p['facts']) == set(IU.ALLOWED_KEYS)
               for p in CENSUS['rows'])


def test_pin_truth_table_matches_scout_rule():
    for r in CENSUS['rows']:
        assert IU.decide(r['facts']) is RULE.decide(r['facts'])
        assert IU.decide(r['facts']) is (r['bucket'] == 'FIRE')
    assert len(FIRE) == AB['expected_fire_rows'] == 6
    assert len({(p['fixture'], p['mi']) for p in FIRE}) == \
           AB['expected_fire_methoddefs'] == 4


def test_every_one_of_three_keys_is_load_bearing():
    f = FIRE[0]
    facts = dict(body_sig=True, fresh=True, native_imm_matches=True)
    for key in IU.ALLOWED_KEYS:
        q = dict(facts)
        q[key] = False
        assert IU.decide(q) is False
    assert IU.decide(facts) is True


def test_forbidden_or_missing_keys_are_rejected():
    f = dict(body_sig=True, fresh=True, native_imm_matches=True)
    for q in (dict(f, mi=31667), dict(f, va='0x181280720'),
              dict(f, owner_name='InputDevice'),
              {k: v for k, v in f.items() if k != 'native_imm_matches'}):
        with pytest.raises(ValueError):
            IU.decide(q)


def test_scout_forbidden_input_mutation_battery_zero_changes():
    mb = VERDICT['decision_inputs']['mutation_battery']
    assert mb['mutations'] == 192 and mb['changed'] == []
    assert RULE.mutation_battery() == mb


def test_census_and_spelling_thresholds():
    assert CENSUS['bucket_counts'] == {'FIRE': 6}
    assert CENSUS['n_rows'] == 6 and CENSUS['discovery_errors'] == 0
    assert IU.spelling(1, 64) == '0xFFFFFFFFFFFFFFFFUL'
    assert IU.spelling(1, 32) == '0xFFFFFFFFU'
    assert IU.spelling(2401053088876216593, 64) == '0xDEADBEEFDEADBEEFUL'
    for p in FIRE:
        pat = (-p['literal']) & ((1 << p['width']) - 1)
        assert int(IU.spelling(p['literal'], p['width']).rstrip('UL'), 16) == pat
        assert p['new_line'] == p['old_line'].replace(
            '-' + str(p['literal']), IU.spelling(p['literal'], p['width']))


# ---------------------------------------------------------------------------
# 2. pure rewrite gates: spans, signed homes, barriers, orthogonality
# ---------------------------------------------------------------------------

class _Insn:
    """Minimal structured-immediate stand-in for the pure rewrite gates."""
    def __init__(self, imm=None):
        self._imm = imm

    @property
    def op_count(self):
        return 1 if self._imm is not None else 0

    def op_kind(self, _i):
        return IU.OpKind.IMMEDIATE64

    def immediate(self, _i):
        return self._imm

    def __str__(self):
        return 'mov eax, 0FFFFFFFFh'


def _fake_dec(imms):
    m = object()
    return SimpleNamespace(_r30_extent=(m, [_Insn(v) for v in imms])), m


def test_span_rewrite_preserves_digits_inside_identifiers_and_comments():
    body = ['ulong num1 = -1; // -1 stays',
            'ulong num1x = 0;']
    dec, m = _fake_dec([0xFFFFFFFFFFFFFFFF])
    out = IU.rewrite_unsigned_integer_literals(dec, m, body)
    assert out[0] == 'ulong num1 = 0xFFFFFFFFFFFFFFFFUL; // -1 stays'
    assert out[1] == 'ulong num1x = 0;'
    assert body[0] == 'ulong num1 = -1; // -1 stays'


def test_signed_and_already_unsigned_controls_decline():
    for p in CTRL_ROWS:
        facts = dict(body_sig=False, fresh=True, native_imm_matches=True)
        assert IU.decide(facts) is False
        body = [p['line']]
        dec, m = _fake_dec([0xFFFFFFFFFFFFFFFF])
        assert IU.rewrite_unsigned_integer_literals(dec, m, body) is body
    body = ['ulong num2 = 0xFFFFFFFFFFFFFFFF;', 'uint u = 0xFFFFFFFFU;']
    dec, m = _fake_dec([0xFFFFFFFFFFFFFFFF])
    assert IU.rewrite_unsigned_integer_literals(dec, m, body) is body


def test_ternary_arm_of_unsigned_home_fires_but_signed_home_declines():
    body = ['ulong num1 = !flag ? -1 : dev;',
            'long num2 = !flag ? -1 : dev;']
    dec, m = _fake_dec([0xFFFFFFFFFFFFFFFF])
    out = IU.rewrite_unsigned_integer_literals(dec, m, body)
    assert out[0] == 'ulong num1 = !flag ? 0xFFFFFFFFFFFFFFFFUL : dev;'
    assert out[1] == 'long num2 = !flag ? -1 : dev;'


def test_declaration_shape_excludes_equality_and_control_heads():
    lines = ['ulong num3;', 'return obj1 == -1;',
             'if (num3 == -1) {', 'num3 += -1;', 'int num2 = -1;']
    names, cands = IU.body_facts(lines)
    assert names == {'num3': 64} and cands == []


def test_literal_and_comment_barrier():
    masked = ['ulong num3;',
              'string s = "ulong num4 = -1;";',
              '// ulong num4 = -1;',
              '/* ulong num4 = -1; */']
    names, cands = IU.body_facts(masked)
    assert names == {'num3': 64} and cands == []


def test_no_iced_or_wrong_extent_declines_byte_for_byte(monkeypatch):
    body = ['ulong num2 = -1;']
    monkeypatch.setattr(IU, 'HAVE_ICED', False)
    assert IU.rewrite_unsigned_integer_literals(object(), object(), body) is body
    monkeypatch.setattr(IU, 'HAVE_ICED', True)
    dec, m = _fake_dec([0xFFFFFFFFFFFFFFFF])
    assert IU.rewrite_unsigned_integer_literals(dec, object(), body) is body


def test_r40_and_r41_lines_are_never_fired_on():
    body = ['char character1 = 4294967295;',
            'int num1 = 4294967295;',
            'ulong num2 = -1;']
    dec, m = _fake_dec([0xFFFFFFFFFFFFFFFF])
    out = IU.rewrite_unsigned_integer_literals(dec, m, body)
    assert out[:2] == body[:2]
    assert out[2] == 'ulong num2 = 0xFFFFFFFFFFFFFFFFUL;'
    # The r41 pass may have already respelled int num1 = -1; -- still no fire.
    dec2, m2 = _fake_dec([0xFFFFFFFFFFFFFFFF])
    out2 = IU.rewrite_unsigned_integer_literals(
        dec2, m2, ['int num1 = -1;', 'ulong num2 = -1;'])
    assert out2[0] == 'int num1 = -1;'
    assert out2[1] == 'ulong num2 = 0xFFFFFFFFFFFFFFFFUL;'


def test_r40_r41_and_earlier_product_modules_byte_identical():
    """Only build.py's seam and the new intunsigned.py may differ from HEAD."""
    for rel in ('il2cpp/dec/charnarrow.py', 'il2cpp/dec/intsigned.py',
                'il2cpp/dec/refzero.py', 'il2cpp/dec/entrycapture.py'):
        assert (ROOT / rel).read_bytes() == (MAIN / rel).read_bytes(), rel


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/intunsigned.py', ROOT / 'il2cpp/dec/build.py',
              Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


def test_roslyn_old_new_and_controls():
    assert COMPILE['old']['clean'] is False
    assert set(COMPILE['old']['codes']) == {'CS0029', 'CS0031'}
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control']['clean'] is True


# ---------------------------------------------------------------------------
# 3. real fixtures: all 6 fire rows change, every control stays identical
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('p', FIRE, ids=[p['fixture'] + ':mi' + str(p['mi'])
                                        + ':' + p['old_line'][:18] for p in FIRE])
def test_real_fixture_fire_rows_respelled(p):
    body = _relift(p['fixture'], p['mi'])
    assert _sha(body) == p['cand_body_sha256']
    assert _sha(body) != p['base_body_sha256']
    assert _has(body, p['new_line'])
    assert not _has(body, p['old_line'])


@pytest.mark.parametrize('p', CTRL)
def test_real_fixture_signed_controls_byte_identical(p):
    body = _relift(p['fixture'], p['mi'])
    assert _sha(body) == p['base_body_sha256'] == p['cand_body_sha256']
    assert _has(body, p['line'])


def test_spookyhash_signed_siblings_unchanged():
    """Same body, same 64-bit immediate, signed homes: all stay verbatim."""
    body = _relift('survivors-roguelike-kit', 54342)
    signed = [ln for ln in body
              if 'int num' in ln and '-2401053088876216593' in ln]
    assert len(signed) >= 7
    assert _has(body, 'num3 = 0xDEADBEEFDEADBEEFUL;')
    assert not _has(body, 'num3 = -2401053088876216593;')


def test_revert_detector_neutralised_path_restores_old_spelling(monkeypatch):
    neutral = lambda dec, m, body: body
    prod = _fresh()
    monkeypatch.setattr(prod[2], 'rewrite_unsigned_integer_literals', neutral)
    # Also patch the collection-time generation (pure gates above).
    monkeypatch.setattr(IU, 'rewrite_unsigned_integer_literals', neutral)
    body = _relift('unitask', 31667, product=prod)
    assert _has(body, 'ulong num2 = -1;')
    assert _has(body, 'ulong num1 = !this.m_Initialized ? -1 : this.m_DeviceId;')
    assert not _has(body, 'ulong num2 = 0xFFFFFFFFFFFFFFFFUL;')
