"""r43-A pins: string/T[] home assigned bare `0` -> `null`.

A fully rendered whole-statement `X = 0;` is hard CS0029 when X's OWN body
declaration spells `string` or `T[]`.  The native extent stores a qword zero
(zero immediate or xor-zero idiom), so `X = null;` is value-faithful.  This is
a BODY-TEXT re-spelling on the last rendered lines (a sibling of the r30/r40/
r41/r42 chokes), NOT a return emitter, NOT a comparison fix (r33--r37), and
NOT any r19--r42 literal/cast/retype product.

Sharp decline gates pinned here:
  * 115 byte-identical controls -- the identical `0` token in int/uint/long/
    ulong/object/bool homes in the SAME freshly re-lifted bodies;
  * comparison heads (`X == 0`, `X != 0`, `X >= 0`, `X += 0`) never fire;
  * `object X = 0;` (legal boxing) never fires;
  * nonzero literals, string/comment text, control heads and dotted array
    homes outside the scout's proven census all decline;
  * the 4 decision keys are exactly the scout's, with a 204-mutation battery.

REVERT DETECTOR: module-level assertions name the new product entry points, so
collection fails on pre-edit HEAD ee89305.  A monkeypatch neutralises the path
and proves a witness returns to its bare spelling.  Every real-fixture test
loads its own Il2Cpp with a private synthetic-VA allocator and rebinds product
symbols from a FRESH import of the current sys.modules generation (commits
3df3be3/39ddb93/91ff4ed), and an autouse fixture restores the collection-time
generation after each test (no r42 `stack_scalar` pollution).

All body pins (tests/r43_A_pins.json) were derived from FRESH ee89305 re-lifts
in C:\\Temp\\_r43_A_base_t165wt (A) and C:\\Temp\\_r43_A_cand_t165wt (B).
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
from il2cpp.dec.build import _BuildMixin
from il2cpp.dec.literal_rules import (
    POST_RENDER_RULES, rule_named)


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


# Revert detector: none of these exists at pre-edit HEAD ee89305.
assert rule_named('r43-A') is not None, \
    'r43-A product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'ref_homes', 'body_facts',
              'native_facts', 'spelling', 'rewrite_refzero_assignments'):
    assert hasattr(RZ, _name), 'r43-A product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
SCOUT = MAIN / 'validation_reports' / 'r43_scout' / 'candidate_A'
PINS = json.loads((ROOT / 'tests' / 'r43_A_pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
AB_SCOUT = json.loads((SCOUT / 'ab_readiness.json').read_text(encoding='utf-8'))
AB = json.loads((ROOT / 'validation_reports' / 'r43_A_impl' / 'ab_result.json')
                .read_text(encoding='utf-8'))
VERDICT = json.loads((SCOUT / 'verdict.json').read_text(encoding='utf-8'))
COMPILE = json.loads(
    (SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
FIRE = PINS['fire']
CTRL = PINS['controls']


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


RULE = _load('r43_A_rule', SCOUT / 'rule.py')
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


# 23 MethodDefs are shared by the 52 fire rows and 115 control lines; one
# fresh re-lift per MethodDef is enough.  Bodies are plain strings, so caching
# them across tests is independent of the sys.modules generation restore.
_BODIES = {}


def _cached_relift(fid, mi, va):
    key = (fid, mi, va)
    if key not in _BODIES:
        _BODIES[key] = _relift(fid, mi, va)
    return _BODIES[key]


# ---------------------------------------------------------------------------
# 1. decision-key discipline, forbidden-input battery, scout parity
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(RZ.ALLOWED_KEYS) == set(RULE.ALLOWED_KEYS)
    assert len(RZ.ALLOWED_KEYS) == 4
    assert not (set(RZ.ALLOWED_KEYS) & set(RZ.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'sample_constant', 'majority', 'candidate_order', 'file_name',
                'tree_name', 'literal_value_identity'):
        assert bad in RZ.FORBIDDEN and bad not in RZ.ALLOWED_KEYS
    assert all(set(p['facts']) == set(RZ.ALLOWED_KEYS) for p in FIRE)


def test_pin_truth_table_matches_scout_rule():
    for p in FIRE:
        assert RZ.decide(p['facts']) is RULE.decide(p['facts'])
        assert RZ.decide(p['facts']) is True
    assert len(FIRE) == AB_SCOUT['expected']['fire_rows'] == 52
    assert len({(p['fixture'], p['mi'], p['va']) for p in FIRE}) == \
           AB_SCOUT['expected']['fire_methoddefs'] == 23


def test_every_one_of_four_keys_is_load_bearing():
    f = FIRE[0]['facts']
    for key in RZ.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert RZ.decide(q) is False


def test_forbidden_or_missing_keys_are_rejected():
    f = dict(body_sig=True, ref_home=True, fresh=True, native_zero=True)
    for q in (dict(f, mi=7965), dict(f, va='0x180de5380'),
              dict(f, owner_name='DateTimeFormatInfo'),
              {k: v for k, v in f.items() if k != 'native_zero'}):
        with pytest.raises(ValueError):
            RZ.decide(q)


def test_scout_forbidden_input_mutation_battery_zero_changes():
    mb = CENSUS['mutation_battery']
    assert mb['mutations'] == 204 and mb['changed'] == []
    assert RULE.mutation_battery() == mb


def test_scout_native_zero_evidence_on_every_fire():
    assert all(p['facts']['native_zero'] for p in FIRE)
    assert AB['predicate']['passed'] is True


# ---------------------------------------------------------------------------
# 2. pure rewrite gates: assignments only, homes, barriers, disjointness
# ---------------------------------------------------------------------------

class _Insn:
    """Minimal structured-immediate stand-in for the pure rewrite gates."""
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


def test_reference_home_declarations_and_assignments():
    lines = ['string[] textArray4 = textArray2;',
             'string obj13 = default;',
             'byte[] byteArray1 = value;',
             'textArray4 = 0;', 'obj13 = 0;', 'byteArray1 = 0;']
    homes, cands = RZ.body_facts(lines)
    assert homes == {'textArray4', 'obj13', 'byteArray1'}
    assert cands == ((3, 'textArray4'), (4, 'obj13'), (5, 'byteArray1'))
    dec, m = _fake_dec()
    out = RZ.rewrite_refzero_assignments(dec, m, lines)
    assert out[3:] == ['textArray4 = null;', 'obj13 = null;', 'byteArray1 = null;']
    assert lines[3] == 'textArray4 = 0;'  # never mutates input


def test_comparison_lines_never_fire():
    """CRITICAL disjointness: r33-r37 own `X == 0`; r43-A owns `X = 0`."""
    lines = ['string[] textArray4 = value;',
             'if (textArray4 == 0) {', 'if (textArray4 != 0) {',
             'flag = textArray4 == 0;', 'textArray4 += 0;',
             'textArray4 >= 0;', 'textArray4 = 0;']
    homes, cands = RZ.body_facts(lines)
    assert cands == ((6, 'textArray4'),)
    dec, m = _fake_dec()
    out = RZ.rewrite_refzero_assignments(dec, m, lines)
    assert out[:6] == lines[:6]
    assert out[6] == 'textArray4 = null;'


def test_object_home_boxing_is_legal_and_declines():
    lines = ['object obj7 = 0;', 'obj7 = 0;', 'int num2 = 0;']
    dec, m = _fake_dec()
    out = RZ.rewrite_refzero_assignments(dec, m, lines)
    assert out is lines


def test_control_head_is_not_a_declaration():
    """`return textArray6;` must not overwrite `string[] textArray6 = ...`."""
    lines = ['string[] textArray6 = default;', 'return textArray6;',
             'textArray6 = 0;']
    homes, cands = RZ.body_facts(lines)
    assert homes == {'textArray6'} and cands == ((2, 'textArray6'),)


def test_nonzero_literal_and_literal_comment_barrier():
    lines = ['string[] textArray4 = value;',
             'string s = "textArray4 = 0;";',
             '// textArray4 = 0;',
             '/* textArray4 = 0; */',
             'textArray4 = 1;']
    dec, m = _fake_dec()
    assert RZ.rewrite_refzero_assignments(dec, m, lines) is lines


def test_no_native_zero_or_wrong_extent_declines_byte_for_byte(monkeypatch):
    body = ['string[] textArray4 = value;', 'textArray4 = 0;']
    dec, m = _fake_dec([1, 2, 3])
    assert RZ.rewrite_refzero_assignments(dec, m, body) is body
    monkeypatch.setattr(RZ, 'HAVE_ICED', False)
    dec0, m0 = _fake_dec([0])
    assert RZ.rewrite_refzero_assignments(dec0, m0, body) is body
    monkeypatch.setattr(RZ, 'HAVE_ICED', True)
    assert RZ.rewrite_refzero_assignments(object(), object(), body) is body


def test_r38_r42_products_are_never_fired_on():
    lines = ['char character1 = 4294967295;',
             'int num1 = -1;',
             'ulong num2 = -1;',
             'bool flag1 = 0;',
             'System.DateTimeKind dateTimeKind1 = 2;',
             'string[] textArray4 = value;', 'textArray4 = 0;']
    dec, m = _fake_dec()
    out = RZ.rewrite_refzero_assignments(dec, m, lines)
    assert out[:5] == lines[:5]
    assert out[6] == 'textArray4 = null;'


def test_r40_r41_and_earlier_product_modules_byte_identical():
    """Only build.py's seam and the new refzeroassign.py may differ from HEAD."""
    for rel in ('il2cpp/dec/charnarrow.py', 'il2cpp/dec/intsigned.py',
                'il2cpp/dec/intunsigned.py', 'il2cpp/dec/boolasint.py',
                'il2cpp/dec/enumcast.py', 'il2cpp/dec/refzero.py',
                'il2cpp/dec/entrycapture.py', 'il2cpp/dec/stackframe.py'):
        assert (ROOT / rel).read_bytes() == (MAIN / rel).read_bytes(), rel


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/refzeroassign.py', ROOT / 'il2cpp/dec/build.py',
              Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


def test_roslyn_old_new_and_controls():
    assert COMPILE['old']['clean'] is False
    assert set(COMPILE['old']['codes']) == {'CS0029'}
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control']['clean'] is True


# ---------------------------------------------------------------------------
# 3. real fixtures: all 52 fire rows change, every control stays identical
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('p', FIRE, ids=[p['fixture'] + ':mi' + str(p['mi'])
                                        + ':' + p['line'][:18] for p in FIRE])
def test_real_fixture_fire_rows_respelled(p):
    body = _cached_relift(p['fixture'], p['mi'], p['va'])
    assert _sha(body) == p['cand_body_sha256']
    assert _sha(body) != p['base_body_sha256']
    assert _has(body, p['new_line'])
    assert not _has(body, p['line'])


@pytest.mark.parametrize('p', CTRL)
def test_real_fixture_controls_byte_identical(p):
    body = _cached_relift(p['fixture'], p['mi'], p['va'])
    assert _has(body, p['line'])
    if not p['in_fire_body']:
        assert _sha(body) == p['base_body_sha256'] == p['cand_body_sha256']


def test_revert_detector_neutralised_path_restores_old_spelling(monkeypatch):
    neutral = lambda dec, m, body: body
    prod = _fresh()
    monkeypatch.setattr(prod[2], 'rewrite_refzero_assignments', neutral)
    monkeypatch.setattr(RZ, 'rewrite_refzero_assignments', neutral)
    body = _relift('unitask', 7965, '0x180de5380', product=prod)
    assert _has(body, 'textArray4 = 0;')
    assert not _has(body, 'textArray4 = null;')
