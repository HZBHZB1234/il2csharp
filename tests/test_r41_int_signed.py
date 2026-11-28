"""r41-t1 pins: `int X = L;` (uint-range) -> signed decimal literal.

This is a BODY-TEXT literal re-spelling on the last rendered body lines (a
sibling of the r30/r40 body-text chokes), NOT a cast insertion and NOT a
return-shape emitter.  The decision mirrors validation_reports/r41_scout/rule.py
with exactly four ALLOWED_KEYS: own-body int declaration + bare decimal
literal, own-body freshness, this MethodDef's own decoded immediate match, and
no 32-bit `imul` in that extent.

Sharp decline gates pinned here:
  * 8 same-MethodDef/VA/native-byte `object X = L;` / `long X = L;` controls
    decline via the int type gate (18 control lines total);
  * 9 wide-accumulator rows with a matching immediate but a 32-bit `imul`
    decline (correct repair may be uint widening);
  * 5 rows that vanished at HEAD decline;
  * char-orthogonality: this pass never fires on a char-declared line, and
    r40's charnarrow pass never fires on an int-declared line.

REVERT DETECTOR: module-level assertions name the new product entry points, so
collection fails on the pre-edit HEAD 69d5573.  A monkeypatch neutralises the
path and proves the witness lines return to their bare uint spelling; real
fixture tests re-lift the fire/control/decline shapes from the checked-out
source.  Each real-fixture test loads its own Il2Cpp with a private synthetic-VA
allocator and rebinds product symbols from the current sys.modules generation,
so it is order-independent even after sibling A/B tests purge/re-import
il2cpp.* (cf. commit 3df3be3, test_r40_char_narrow).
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
from il2cpp.dec.build import _BuildMixin
from il2cpp.dec.literal_rules import (
    POST_RENDER_RULES, rule_named)

# Revert detector: none of these exists at the pre-edit HEAD 69d5573.
assert rule_named('r41') is not None, \
    'r41 product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'body_facts', 'native_facts',
              'spelling', 'rewrite_int_uint_literals'):
    assert hasattr(IS, _name), 'r41 product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
# Pins/rule are source-controlled evidence: read them from THIS checkout, not
# from the absolute owner-machine path (which may hold an older revision).
SCOUT = ROOT / 'validation_reports' / 'r41_scout'
PINS = json.loads((SCOUT / 'pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
VERDICT = json.loads((SCOUT / 'verdict.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
FIRE = PINS['fire']
CONTROL = PINS['control']
BYTE_CTRL = PINS['byte_identical_controls']
WIDE = PINS['wide_accum']
STALE = PINS['not_fresh']


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


RULE = _load('r41_rule', SCOUT / 'rule.py')
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}
from corpus_common import load, sha256 as fsha  # noqa: E402  (sys.path from ROOT/tools)


def _product():
    """Resolve the product symbols from the CURRENT sys.modules generation.

    Sibling A/B tests (r31-r37) purge ``il2cpp.*`` and re-import it from their
    own tree.  Symbols captured at collection time then belong to an older
    module generation, while the current ``build.py`` resolves the r41 choke
    through sys.modules on every lift.  Rebinding here keeps the re-lift
    classes, the fixture object and any monkeypatch on ONE generation, so this
    module passes both alone and in the full-suite collection order.
    """
    import importlib
    from il2cpp import Decompiler as _D, Lifter as _L
    return (_D, _L, importlib.import_module('il2cpp.dec.intsigned'))


def _relift(fid, mi):
    # Load per test (never a module-level cached Il2Cpp) and give THIS instance
    # a private synthetic-VA allocator, so re-lifting neither reads nor
    # advances types._SYNTH_NEXT_VA (cf. commit 3df3be3).
    D, L, _cur_is = _product()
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


def _find_pin(mi, role=None, fid=None):
    pool = FIRE if role == 'fire' else (CONTROL if role == 'control' else FIRE + CONTROL)
    return [p for p in pool if p['mi'] == mi and (fid is None or p['fixture'] == fid)]


class _Insn:
    """Minimal structured immediate/imul stand-in for the pure rewrite gates."""
    def __init__(self, imm=None, imul=False):
        self._imm = imm
        self._imul = imul

    @property
    def op_count(self):
        return 1 if self._imm is not None else 0

    def op_kind(self, _i):
        return IS.OpKind.IMMEDIATE32

    def immediate(self, _i):
        return self._imm

    def __str__(self):
        return 'imul eax, ecx, 1000193h' if self._imul else 'mov eax, 0FFFFFFFFh'


def _fake_dec(imms, imul=False):
    m = object()
    insns = [_Insn(v) for v in imms]
    if imul:
        insns.append(_Insn(imul=True))
    return SimpleNamespace(_r30_extent=(m, insns)), m


# ---------------------------------------------------------------------------
# 1. decision-key discipline, pinned truth table, forbidden-input battery
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(IS.ALLOWED_KEYS) == set(RULE.ALLOWED_KEYS)
    assert len(IS.ALLOWED_KEYS) == 4
    assert not (set(IS.ALLOWED_KEYS) & set(IS.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'sample_constant', 'majority', 'candidate_order', 'file_name',
                'tree_name', 'literal_value_identity'):
        assert bad in IS.FORBIDDEN and bad not in IS.ALLOWED_KEYS
    assert all(set(p['facts']) == set(IS.ALLOWED_KEYS)
               for p in FIRE + CONTROL + STALE)


@pytest.mark.parametrize('p', FIRE + BYTE_CTRL + WIDE + STALE)
def test_pin_truth_table_matches_scout_rule(p):
    assert IS.decide(p['facts']) is RULE.decide(p['facts'])
    assert IS.decide(p['facts']) is (p in FIRE)


def test_every_one_of_four_keys_is_load_bearing():
    f = FIRE[0]['facts']
    for key, bad in (('body_sig', False), ('fresh', False),
                     ('native_imm_matches', False), ('native_imul32', True)):
        q = dict(f)
        q[key] = bad
        assert IS.decide(q) is False


def test_forbidden_or_missing_keys_are_rejected():
    f = FIRE[0]['facts']
    for q in (dict(f, mi=189), dict(f, va='0x180D2E680'),
              dict(f, owner_name='SimpleCollator'),
              {k: v for k, v in f.items() if k != 'native_imul32'}):
        with pytest.raises(ValueError):
            IS.decide(q)


def test_scout_forbidden_input_mutation_battery_zero_changes():
    mb = VERDICT['decision_inputs']['mutation_battery']
    assert mb['mutations'] == 176 and mb['changed'] == []
    assert RULE.mutation_battery() == mb


def test_census_and_spelling_thresholds():
    # Re-derived from FRESH HEAD re-lifts of both fixtures (not frozen trees):
    # the old 133/84 fire set was incomplete (e.g. unitask mi311).
    assert CENSUS['bucket_counts'] == {
        'FIRE': 613, 'wide_accum_decline': 163, 'not_fresh': 5}
    assert CENSUS['n_rows'] == 781 and len(CENSUS['fire_methoddefs']) == 297
    assert len(FIRE) == 451 and len(BYTE_CTRL) == 18
    assert len({(p['fixture'], p['mi'], p['va']) for p in BYTE_CTRL}) == 8
    assert len(WIDE) == 9 and len(STALE) == 5


def test_fresh_head_census_every_fire_row_is_pinned():
    """No fire discovered at HEAD may remain outside pins/A-B."""
    fresh = json.loads((ROOT / 'validation_reports' / 'r41_scout' /
                        'fresh_census.json').read_text(encoding='utf-8'))
    assert fresh['head'] == CENSUS['repair_head']
    assert fresh['lift_errors'] == 0
    rows = {(p['fixture'], p['mi'], p['var'], p['literal'], p['line'].strip())
            for p in FIRE}
    for r in fresh['rows']:
        if r['bucket'] != 'FIRE':
            continue
        assert (r['fixture'], r['mi'], r['var'], r['literal'],
                r['line'].strip()) in rows, r
    assert any(p['fixture'] == 'unitask' and p['mi'] == 311
               and p['va'] == '0x180d38660' and p['expected_line'].strip() ==
               'num1 = -1;' for p in FIRE)
    # The un-gated full scan also caught survivors mi40364, which the
    # immediate-gated cross-check missed because its pre-lift decode returned
    # a stale extent; it is pinned too.
    assert any(p['fixture'] == 'survivors-roguelike-kit' and p['mi'] == 40364
               and p['expected_line'].strip() == 'num2 = -12;' for p in FIRE)
    assert IS.spelling(2 ** 31) == '-2147483648'
    assert IS.spelling(4294967295) == '-1'
    assert IS.spelling(4286611584) == '-8355712'
    assert IS.spelling(2160642248) == '-2134325048'


@pytest.mark.parametrize('p', [p for p in FIRE
                               if p['literal'] in (4294967295, 4286611584,
                                                   2160642248)][:6])
def test_witness_shapes_spelled_value_faithfully(p):
    assert p['expected_line'].strip().endswith(IS.spelling(p['literal']) + ';')
    assert int(IS.spelling(p['literal'])) + 2 ** 32 == p['literal']
    assert _find_pin(p['mi'], 'fire', p['fixture'])


# ---------------------------------------------------------------------------
# 2. pure rewrite gates (sharp controls, imul, char orthogonality, barriers)
# ---------------------------------------------------------------------------

def test_span_rewrite_preserves_digits_inside_identifiers_and_comments():
    """The literal is replaced by SPAN, never by `line.replace(str(L), ...)`."""
    body = ['int num1 = 4294967295; // 4294967295 stays',
            'int num4294967295 = 48;']
    dec, m = _fake_dec([0xFFFFFFFF, 48])
    out = IS.rewrite_int_uint_literals(dec, m, body)
    assert out[0] == 'int num1 = -1; // 4294967295 stays'
    assert out[1] == 'int num4294967295 = 48;'   # out of the uint range
    assert body[0] == 'int num1 = 4294967295; // 4294967295 stays'


def test_sharp_imul_control_declines_despite_identical_text_and_immediate():
    sharp = [p for p in WIDE if p['mi'] == 2597]
    assert sharp and sharp[0]['facts'] == dict(
        body_sig=True, fresh=True, native_imm_matches=True, native_imul32=True)
    assert IS.decide(sharp[0]['facts']) is False
    body = ['int num5 = 4294967295;']
    dec, m = _fake_dec([0xFFFFFFFF], imul=True)
    assert IS.rewrite_int_uint_literals(dec, m, body) is body


def test_every_wide_accumulator_and_stale_row_declines():
    assert len(WIDE) == 9 and len(STALE) == 5
    for p in WIDE + STALE:
        assert IS.decide(p['facts']) is False
    body = ['int num1 = 4294967295;']
    dec, m = _fake_dec([])                       # no matching immediate
    assert IS.rewrite_int_uint_literals(dec, m, body) is body


def test_same_va_object_and_long_controls_decline_via_int_type_gate():
    body = ['int num1 = 4294967295;',
            'object obj3 = 4294967295;',
            'long num10 = 4294967295;']
    dec, m = _fake_dec([0xFFFFFFFF])
    out = IS.rewrite_int_uint_literals(dec, m, body)
    assert out[0] == 'int num1 = -1;'
    assert out[1] == 'object obj3 = 4294967295;'
    assert out[2] == 'long num10 = 4294967295;'
    for p in BYTE_CTRL:
        assert p['facts']['body_sig'] is False
        assert IS.decide(p['facts']) is False
        single = [p['line']]
        dec2, m2 = _fake_dec([0xFFFFFFFF])
        assert IS.rewrite_int_uint_literals(dec2, m2, single) is single


def test_char_orthogonality_r41_never_touches_char_lines():
    body = ['int num1 = 4294967295;',
            'char character1 = 4294967295;',
            'char character1 = 4294967295u;']
    dec, m = _fake_dec([0xFFFFFFFF])
    out = IS.rewrite_int_uint_literals(dec, m, body)
    assert out[0] == 'int num1 = -1;'
    assert out[1] == 'char character1 = 4294967295;'
    assert out[2] == 'char character1 = 4294967295u;'
    names, cands = IS.body_facts(['char character1 = 4294967295;'])
    assert names == set() and cands == []


def test_char_orthogonality_r40_never_touches_int_lines():
    body = ['int num1 = 4294967295;',
            'num3 = 4294967295;',
            'object obj3 = 4294967295;']
    dec2, m2 = _fake_dec([0xFFFFFFFF])
    dec2._r30_extent = (m2, [_Insn(0xFFFFFFFF)])
    # r40's own body facts name no char local; every bare assignment is then
    # skipped by the own-body declaration gate, so the int lines stay verbatim.
    names, _cands = CH.body_facts(body)
    assert names == set()
    assert CH.rewrite_char_integer_literals(dec2, m2, body) is body
    # A mixed body: r40 changes only the char line, r41 only the int line.
    mixed = ['int num1 = 4294967295;', 'char character1 = 4294967295;']
    d3, m3 = _fake_dec([0xFFFFFFFF])
    r40_out = CH.rewrite_char_integer_literals(d3, m3, mixed)
    assert r40_out[0] == 'int num1 = 4294967295;'
    assert r40_out[1] == 'char character1 = unchecked((char)4294967295u);'
    d4, m4 = _fake_dec([0xFFFFFFFF])
    r41_out = IS.rewrite_int_uint_literals(d4, m4, mixed)
    assert r41_out[0] == 'int num1 = -1;'
    assert r41_out[1] == 'char character1 = 4294967295;'


def test_declaration_shape_excludes_equality_and_control_heads():
    lines = ['int num1;', 'return obj1 == 4294967295;',
             'if (num1 == 48) {', 'num1 += 48;', 'uint num2 = 4294967295;']
    names, cands = IS.body_facts(lines)
    assert 'num1' in names and 'num2' not in names
    assert cands == []


def test_literal_and_comment_barrier_and_trailing_comment_splice():
    masked_only = ['int num1;',
                   'string s = "int num2 = 4294967295;";',
                   '// int num2 = 4294967295;',
                   '/* int num2 = 4294967295; */']
    names, cands = IS.body_facts(masked_only)
    assert names == {'num1'} and cands == []
    names, cands = IS.body_facts(['int num1 = 4294967295; // keep me'])
    assert cands == [(0, 'num1', 4294967295)]


def test_no_iced_declines_byte_for_byte(monkeypatch):
    body = ['int num1 = 4294967295;']
    monkeypatch.setattr(IS, 'HAVE_ICED', False)
    assert IS.rewrite_int_uint_literals(object(), object(), body) is body


def test_r40_and_earlier_product_modules_byte_identical():
    """Only build.py's seam and the new intsigned.py may differ from clean HEAD."""
    for rel in ('il2cpp/dec/charnarrow.py', 'il2cpp/dec/refzero.py',
                'il2cpp/dec/entrycapture.py'):
        assert (ROOT / rel).read_bytes() == (MAIN / rel).read_bytes(), rel


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/intsigned.py', ROOT / 'il2cpp/dec/build.py',
              Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


def test_roslyn_old_new_and_controls():
    assert COMPILE['old']['clean'] is False and 'CS0266' in COMPILE['old']['codes']
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control_object']['clean'] is True
    assert COMPILE['control_wide']['clean'] is True


# ---------------------------------------------------------------------------
# 3. real fixtures: every witness fires, every pinned control stays identical
# ---------------------------------------------------------------------------

WITNESS_MIS = [('unitask', 189), ('unitask', 224), ('unitask', 311),
               ('unitask', 30312), ('survivors-roguelike-kit', 69680)]


@pytest.mark.parametrize('fid,mi', WITNESS_MIS)
def test_real_fixture_witness_lines_fire(fid, mi):
    before = [p for p in FIRE if p['fixture'] == fid and p['mi'] == mi]
    assert before
    body = _relift(fid, mi)
    assert _sha(body) != before[0]['body_sha256']
    for p in before:
        assert _has(body, p['expected_line']), (mi, p['expected_line'])
        assert not _has(body, p['line']), (mi, p['line'])


@pytest.mark.parametrize('fid,mi', [
    ('unitask', 196),                  # long control
    ('unitask', 197),                  # long control
    ('unitask', 1322),                 # object control
    ('unitask', 29055),                # long control
])
def test_real_fixture_controls_are_byte_identical(fid, mi):
    """The object/long control LINES stay verbatim; the whole body may still
    change because these controls live inside FIRE MethodDefs."""
    pins = [p for p in BYTE_CTRL if p['fixture'] == fid and p['mi'] == mi]
    assert pins
    body = _relift(fid, mi)
    for p in pins:
        assert _has(body, p['line']), (fid, mi, p['line'])
    for p in _find_pin(mi, 'fire', fid):
        assert _has(body, p['expected_line']), (mi, p['expected_line'])


@pytest.mark.parametrize('mi', [189, 224, 30312])
def test_real_fixture_mixed_body_controls_stay_unchanged(mi):
    """Same-VA object/long controls inside FIRE methods stay intact."""
    pins = [p for p in BYTE_CTRL if p['fixture'] == 'unitask' and p['mi'] == mi]
    fires = _find_pin(mi, 'fire', 'unitask')
    assert pins and fires
    body = _relift('unitask', mi)
    for p in pins:
        assert _has(body, p['line']), (mi, p['line'])
    for p in fires:
        assert _has(body, p['expected_line']), (mi, p['expected_line'])


@pytest.mark.parametrize('mi', [2597, 1737, 28937])
def test_real_fixture_wide_accumulators_byte_identical(mi):
    pins = [p for p in WIDE if p['fixture'] == 'unitask' and p['mi'] == mi]
    assert pins and not _find_pin(mi, 'fire', 'unitask')
    body = _relift('unitask', mi)
    assert _sha(body) == pins[0]['body_sha256'], (mi, _sha(body))
    for p in pins:
        assert _has(body, p['line']), (mi, p['line'])


def test_revert_detector_neutralised_path_restores_old_spelling(monkeypatch):
    neutral = lambda dec, m, body: body
    # Patch the module generation that build.py will import during this lift,
    # not only the collection-time reference (sibling A/B tests re-import
    # il2cpp.* and leave the captured reference stale).
    monkeypatch.setattr(IS, 'rewrite_int_uint_literals', neutral)
    monkeypatch.setattr(_product()[2], 'rewrite_int_uint_literals', neutral)
    body = _relift('unitask', 189)
    assert _has(body, 'int num1 = 4294967295;')
    assert not _has(body, 'int num1 = -1;')
