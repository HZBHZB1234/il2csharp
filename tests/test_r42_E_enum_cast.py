"""r42-E pins: enum-typed local assigned a bare nonzero int -> explicit cast.

This is a BODY-TEXT cast insertion on the last rendered body lines (a sibling
of the r30/r40/r41 chokes), NOT a return-shape emitter and NOT a literal
re-spelling.  The decision mirrors validation_reports/r42_scout/candidate_E/
rule.py with exactly four ALLOWED_KEYS: the local's OWN declaration resolving
to a unique metadata enum TypeDef, this body's own bare nonzero assignment,
this body's own freshness, and THIS MethodDef's own decoded immediate match.

Sharp decline gates pinned here:
  * 94 same-MethodDef/VA/native-byte `int X = N;` controls decline (the home
    is not a metadata enum);
  * 24 rows whose native extent does not materialize the literal decline;
  * short-name collisions (`Type` vs `System.Type`, duplicate `TokenType`)
    decline because only a namespace-qualified, metadata-unique full name is
    accepted; the cast uses that exact name, never a short-name guess;
  * enum zero, string/comment text, equality/control heads and r40/r41
    orthogonality all decline.

REVERT DETECTOR: module-level assertions name the new product entry points, so
collection fails on the pre-edit HEAD dd483b5.  A monkeypatch neutralises the
path and proves the witness line returns to its bare spelling.  Each real-
fixture test loads its own Il2Cpp with a private synthetic-VA allocator and
rebinds product symbols from the current sys.modules generation (commits
3df3be3/39ddb93).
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
from il2cpp.dec import enumcast as EC
from il2cpp.dec import intsigned as IS
from il2cpp.dec.build import _BuildMixin
from il2cpp.dec.literal_rules import (
    POST_RENDER_RULES, rule_named)

assert rule_named('r42-E') is not None, \
    'r42-E product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'enum_names_of',
              'body_facts', 'native_facts', 'spelling',
              'rewrite_enum_bare_int_casts'):
    assert hasattr(EC, _name), 'r42-E product helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r'E:\desktop\work\LimbusDecompile\il2csharp')
SCOUT = ROOT / 'validation_reports' / 'r42_scout' / 'candidate_E'
PINS = json.loads((SCOUT / 'pins.json').read_text(encoding='utf-8'))
CENSUS = json.loads((SCOUT / 'census.json').read_text(encoding='utf-8'))
VERDICT = json.loads((SCOUT / 'verdict.json').read_text(encoding='utf-8'))
COMPILE = json.loads((SCOUT / 'compilecheck' / 'compile_results.json').read_text(encoding='utf-8'))
FIRE = PINS['fire']
CONTROL = PINS['control']
DECLINE = PINS['decline']
REP_FIRE = PINS['representative_fire']
REP_CONTROL = PINS['representative_control']


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


RULE = _load('r42_E_rule', SCOUT / 'rule.py')
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}
from corpus_common import load, sha256 as fsha  # noqa: E402


def _product():
    """Resolve product symbols from the CURRENT sys.modules generation.

    Sibling A/B tests purge ``il2cpp.*`` and re-import from their own trees;
    symbols captured at collection time then belong to an older generation.
    """
    import importlib
    return (importlib.import_module('il2cpp').Decompiler,
            importlib.import_module('il2cpp').Lifter,
            importlib.import_module('il2cpp.dec.enumcast'))


def _relift(fid, mi, va):
    D, L, _cur = _product()
    mp, bp = FIXTURE_REL[fid]
    il = load(str(ROOT), str(MAIN / mp), str(MAIN / bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    m = next((x for x in il.meta.methods if x.index == mi and hex(x.addr) == va), None)
    assert m is not None, (fid, mi, va)
    dec = D(L(il))
    return [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]


def _sha(body):
    return hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()


def _has(body, text):
    want = text.strip()
    return any(ln.strip() == want for ln in body)


def _td(ns, name, enum):
    return SimpleNamespace(namespace=ns, name=name, is_enum=enum)


def _fake_il(tds):
    il = SimpleNamespace(meta=SimpleNamespace(typedefs=list(tds)))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    return il


class _Insn:
    def __init__(self, imm):
        self._imm = imm

    @property
    def op_count(self):
        return 1

    def op_kind(self, _i):
        return EC.OpKind.IMMEDIATE32

    def immediate(self, _i):
        return self._imm


def _fake_dec(imms, il):
    m = object()
    insns = [_Insn(v) for v in imms]
    return SimpleNamespace(L=SimpleNamespace(il=il), _r30_extent=(m, insns)), m


# ---------------------------------------------------------------------------
# 1. decision-key discipline, pinned truth table, forbidden-input battery
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(EC.ALLOWED_KEYS) == set(RULE.ALLOWED_KEYS)
    assert len(EC.ALLOWED_KEYS) == 4
    assert not (set(EC.ALLOWED_KEYS) & set(EC.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'sample_constant', 'majority', 'candidate_order', 'file_name',
                'tree_name', 'literal_value_identity'):
        assert bad in EC.FORBIDDEN and bad not in EC.ALLOWED_KEYS
    assert all(set(p['facts']) == set(EC.ALLOWED_KEYS)
               for p in FIRE + DECLINE)


@pytest.mark.parametrize('p', FIRE[:40] + DECLINE + REP_FIRE)
def test_pin_truth_table_matches_scout_rule(p):
    assert EC.decide(p['facts']) is RULE.decide(p['facts'])
    assert EC.decide(p['facts']) is (p['facts']['native_imm_matches'] and
                                      all(p['facts'].values()))


def test_control_pins_carry_no_decision_facts():
    for p in CONTROL:
        assert 'facts' not in p
        assert p['kind'] == 'same_literal_in_int_home_legal'


def test_every_one_of_four_keys_is_load_bearing():
    f = FIRE[0]['facts']
    for key in EC.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert EC.decide(q) is False


def test_forbidden_or_missing_keys_are_rejected():
    f = FIRE[0]['facts']
    for q in (dict(f, mi=189), dict(f, va='0x180D2E680'),
              dict(f, owner_name='SimpleCollator'),
              {k: v for k, v in f.items() if k != 'native_imm_matches'}):
        with pytest.raises(ValueError):
            EC.decide(q)


def test_scout_forbidden_input_mutation_battery_zero_changes():
    mb = VERDICT['decision_inputs']['mutation_battery']
    assert mb['mutations'] == 176 and mb['changed'] == []
    assert RULE.mutation_battery() == mb


def test_fresh_head_census_counts_and_pins():
    assert CENSUS['n_rows'] == 523
    assert CENSUS['bucket_counts'] == {
        'FIRE': 499, 'no_native_imm_decline': 24}
    assert CENSUS['n_fire_rows'] == 499 and CENSUS['n_fire_methoddefs'] == 160
    assert len(FIRE) == 499 and len(DECLINE) == 24 and len(CONTROL) == 94
    assert len({(p['fixture'], p['mi'], p['va']) for p in FIRE}) == 160
    assert PINS['head'] == 'dd483b5eb73a1b43bf860f8179578e005ea31b1e'
    assert PINS['source_fingerprint']


def test_all_160_fire_methoddefs_are_in_pins():
    got = {(p['fixture'], p['mi'], p['va']) for p in FIRE}
    want = {tuple(x) for x in CENSUS['fire_methoddefs']}
    assert got == want
    indexed = {(p['fixture'], p['mi'], p['va'], p['line'].strip(),
                p['literal']) for p in FIRE + DECLINE}
    for r in CENSUS['rows']:
        key = (r['fixture'], r['mi'], r['va'], r['line'].strip(), r['literal'])
        assert key in indexed, r


def test_representative_fire_covers_report_and_collision_shapes():
    keys = {(p['fixture'], p['mi']) for p in REP_FIRE}
    for fid, mi in (('unitask', 1307), ('unitask', 3978), ('unitask', 6298),
                    ('unitask', 6549), ('unitask', 7984), ('unitask', 28818),
                    ('survivors-roguelike-kit', 60744)):
        assert (fid, mi) in keys
    assert any(p['enum_type'] in ('System.TokenType', 'TokenType')
               for p in REP_FIRE)
    assert any(p['literal'] > 2 ** 32 for p in REP_FIRE)
    assert all(p['expected_line'].strip().endswith(
        EC.spelling(p['enum_type'], p['literal']) + ';') for p in REP_FIRE)


# ---------------------------------------------------------------------------
# 2. pure gates: exact metadata identity, collisions, barriers, orthogonality
# ---------------------------------------------------------------------------

def test_enum_names_of_requires_qualified_unique_metadata_typedef():
    il = _fake_il([_td('System', 'DateTimeKind', True),
                   _td('System', 'Type', False),
                   _td('', 'Type', True),          # short-name collision
                   _td('Foo', 'Type', True),
                   _td('Foo', 'Type', True),       # duplicate full name
                   _td('', 'TokenType', True)])
    names = EC.enum_names_of(il)
    assert names == frozenset(('System.DateTimeKind',))
    # The unique qualified enum is accepted; duplicate/qualified-class names
    # and every unqualified name are refused.
    assert 'System.DateTimeKind' in names
    assert 'Foo.Type' not in names and 'Type' not in names
    assert 'System.Type' not in names
    assert EC.enum_names_of(il) is names  # per-instance cache, not rebuilt


def test_unqualified_and_duplicate_enum_names_decline_byte_for_byte():
    il = _fake_il([_td('', 'Type', True), _td('Foo', 'Type', True),
                   _td('Foo', 'Type', True)])
    body = ['Type type1 = 1;', 'Foo.Type type2 = 1;', 'int num1 = 1;']
    dec, m = _fake_dec([1], il)
    assert EC.rewrite_enum_bare_int_casts(dec, m, body) is body


def test_native_immediate_and_zero_literal_gates():
    il = _fake_il([_td('System', 'DateTimeKind', True)])
    body = ['System.DateTimeKind dateTimeKind1;', 'dateTimeKind1 = 2;',
            'dateTimeKind1 = 0;', 'dateTimeKind1 = -2;']
    dec, m = _fake_dec([], il)
    assert EC.rewrite_enum_bare_int_casts(dec, m, body) is body
    dec, m = _fake_dec([2], il)
    out = EC.rewrite_enum_bare_int_casts(dec, m, body)
    assert out[1] == 'dateTimeKind1 = (System.DateTimeKind)2;'
    assert out[2] == 'dateTimeKind1 = 0;'
    assert out[3] == 'dateTimeKind1 = -2;'


def test_decl_with_init_and_bare_assignment_both_fire():
    il = _fake_il([_td('System.Threading', 'StackCrawlMark', True)])
    body = ['System.Threading.StackCrawlMark stackCrawlMark1 = 1;',
            'stackCrawlMark1 = 3;', 'stackCrawlMark1 += 3;',
            'if (stackCrawlMark1 == 3) {']
    dec, m = _fake_dec([1, 3], il)
    out = EC.rewrite_enum_bare_int_casts(dec, m, body)
    assert out[0] == ('System.Threading.StackCrawlMark stackCrawlMark1 = '
                      '(System.Threading.StackCrawlMark)1;')
    assert out[1] == 'stackCrawlMark1 = (System.Threading.StackCrawlMark)3;'
    assert out[2:] == body[2:]


def test_literal_comment_barrier_and_foreign_prefix_decline():
    il = _fake_il([_td('System', 'DateTimeKind', True)])
    body = ['System.DateTimeKind dateTimeKind1;',
            'string s = "dateTimeKind1 = 2;";',
            '// dateTimeKind1 = 2;',
            '/* dateTimeKind1 = 2; */',
            'int dateTimeKind1 = 2;']
    dec, m = _fake_dec([2], il)
    _declared, cands = EC.body_facts(body, EC.enum_names_of(il))
    assert cands == []
    assert EC.rewrite_enum_bare_int_casts(dec, m, body) is body


def test_trailing_comment_splice_and_span_not_global_replace():
    il = _fake_il([_td('System', 'DateTimeKind', True),
                   _td('System', 'DateTimeKind2', True)])
    body = ['System.DateTimeKind dateTimeKind1;',
            'dateTimeKind1 = 2; // 2 stays',
            'int dateTimeKind12 = 2;']
    dec, m = _fake_dec([2], il)
    out = EC.rewrite_enum_bare_int_casts(dec, m, body)
    assert out[1] == 'dateTimeKind1 = (System.DateTimeKind)2; // 2 stays'
    assert out[2] == body[2]
    assert body[1] == 'dateTimeKind1 = 2; // 2 stays'


def test_r40_r41_orthogonality():
    il = _fake_il([_td('System', 'DateTimeKind', True)])
    mixed = ['System.DateTimeKind dateTimeKind1 = 4294967295;',
             'int num1 = 4294967295;',
             'char character1 = 4294967295;']
    dec, m = _fake_dec([0xFFFFFFFF], il)
    out = EC.rewrite_enum_bare_int_casts(dec, m, mixed)
    assert out[0] == ('System.DateTimeKind dateTimeKind1 = '
                      '(System.DateTimeKind)4294967295;')
    assert out[1] == mixed[1] and out[2] == mixed[2]
    d2, m2 = _fake_dec([0xFFFFFFFF], il)
    assert IS.rewrite_int_uint_literals(d2, m2, mixed)[1] == 'int num1 = -1;'
    d3, m3 = _fake_dec([0xFFFFFFFF], il)
    assert CH.rewrite_char_integer_literals(d3, m3, mixed)[2] == \
        'char character1 = unchecked((char)4294967295u);'


def test_no_iced_or_stale_extent_declines_byte_for_byte(monkeypatch):
    il = _fake_il([_td('System', 'DateTimeKind', True)])
    body = ['System.DateTimeKind dateTimeKind1;', 'dateTimeKind1 = 2;']
    monkeypatch.setattr(EC, 'HAVE_ICED', False)
    dec, m = _fake_dec([2], il)
    assert EC.rewrite_enum_bare_int_casts(dec, m, body) is body
    monkeypatch.setattr(EC, 'HAVE_ICED', True)
    assert EC.rewrite_enum_bare_int_casts(SimpleNamespace(), object(), body) is body


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/enumcast.py', ROOT / 'il2cpp/dec/build.py',
              Path(__file__)):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


def test_r40_r41_and_earlier_product_modules_byte_identical():
    for rel in ('il2cpp/dec/charnarrow.py', 'il2cpp/dec/intsigned.py',
                'il2cpp/dec/refzero.py', 'il2cpp/dec/entrycapture.py'):
        assert (ROOT / rel).read_bytes() == (MAIN / rel).read_bytes(), rel


def test_roslyn_old_new_and_controls():
    assert COMPILE['old']['clean'] is False and 'CS0266' in COMPILE['old']['codes']
    assert COMPILE['new']['clean'] is True and COMPILE['new']['exit'] == 0
    assert COMPILE['control']['clean'] is True


# ---------------------------------------------------------------------------
# 3. real fixtures (fresh loads, private allocator, current module generation)
# ---------------------------------------------------------------------------

WITNESS_KEYS = [(p['fixture'], p['mi'], p['va']) for p in REP_FIRE
                if p['mi'] != 28818]


@pytest.mark.parametrize('fid,mi,va', WITNESS_KEYS)
def test_real_fixture_witness_lines_fire(fid, mi, va):
    pins = [p for p in FIRE if (p['fixture'], p['mi'], p['va']) == (fid, mi, va)]
    assert pins
    body = _relift(fid, mi, va)
    assert _sha(body) != pins[0]['base_body_sha256']
    for p in pins:
        assert _has(body, p['expected_line']), (mi, p['expected_line'])
        assert not _has(body, p['line']), (mi, p['line'])


@pytest.mark.parametrize('p', REP_CONTROL)
def test_real_fixture_controls_stay_verbatim(p):
    body = _relift(p['fixture'], p['mi'], p['va'])
    assert _has(body, p['line']), (p['mi'], p['line'])
    fire_methods = {(f['fixture'], f['mi'], f['va']) for f in FIRE}
    if (p['fixture'], p['mi'], p['va']) not in fire_methods:
        assert _sha(body) == p['base_body_sha256']


@pytest.mark.parametrize('p', [d for d in DECLINE][:12])
def test_real_fixture_no_native_imm_declines_byte_identical(p):
    body = _relift(p['fixture'], p['mi'], p['va'])
    assert _has(body, p['line'])
    fire_methods = {(f['fixture'], f['mi'], f['va']) for f in FIRE}
    if (p['fixture'], p['mi'], p['va']) not in fire_methods:
        assert _sha(body) == p['base_body_sha256'], (p['mi'], _sha(body))


def test_revert_detector_neutralised_path_restores_old_spelling(monkeypatch):
    neutral = lambda dec, m, body: body
    cur = _product()[2]
    monkeypatch.setattr(EC, 'rewrite_enum_bare_int_casts', neutral)
    monkeypatch.setattr(cur, 'rewrite_enum_bare_int_casts', neutral)
    p = next(p for p in FIRE if p['fixture'] == 'unitask' and p['mi'] == 3978)
    body = _relift('unitask', 3978, p['va'])
    assert _has(body, p['line'])
    assert not _has(body, p['expected_line'])
