"""r49-A1 pins: int home with a decimal above UInt32.MaxValue -> low32 literal.

The new sibling module ``il2cpp/dec/intwide.py`` re-SPELLS only the literal
token of a proved already-rendered ``int`` home line (``num3 = 4294977024;``
-> ``num3 = 9728;``).  The decision reads only this body's own declaration
homes / RHS tokens and this MethodDef's own decoded extent: the FULL 64-bit
value must be an immediate of that extent and no native ``imul`` may appear.
A low-32-only immediate (unitask mi29375 ``num2 = 4294967297;``) declines.

*** HONESTY CAVEAT ***  This is a line-local compile repair of the rendered
int home (r41's mechanism), NOT recovery of the original 64-bit mask type.
Native ``bt rdx,rax`` uses the full mask with an upper bit in range; do not
read the Roslyn-clean spelling as value-faithfulness.

Every real-fixture lift uses a FRESH module generation rooted at one of two
isolated worktrees (base twin / implementation), a private per-Il2Cpp synthetic
allocator, and hash-verified fixtures; an autouse fixture restores the
collection-time module generation after each test.  The 25 pins are the
scout's representative subset (3 A1 fires, 6 unique A1 declines, 15 controls /
disproofs), with exact old/new lines recorded from the real base-vs-impl A/B.
"""
import importlib
import importlib.util
import inspect
import json
import os
import sys
from pathlib import Path

import pytest

from il2cpp.dec import intwide as IW
from il2cpp.dec.build import _BuildMixin

# Revert detector: new module + new outermost choke present in all lift paths.
assert hasattr(_BuildMixin, '_r49_A1_intwide_body_pass'), \
    'r49-A1 product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'homes_of', 'classify',
              'native_imms64', 'signed_low32', 'rewrite_int_wide_literals'):
    assert hasattr(IW, _name), 'intwide helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(os.environ.get(
    'IL2CSHARP_FIXTURE_ROOT', r'E:\desktop\work\LimbusDecompile\il2csharp'))
BASE = Path(os.environ.get('R49_A1_BASE_WT', r'C:\Temp\_r49_A1_base'))
CAND = ROOT
SCOUT = MAIN / 'validation_reports' / 'r49_scout'
if not (SCOUT / 'candidate_A1' / 'rule.py').is_file():
    SCOUT = ROOT / 'validation_reports' / 'r49_scout'
EVID = ROOT / 'validation_reports' / 'r49_A1'
if not (EVID / 'ab_result.json').is_file():
    EVID = MAIN / 'validation_reports' / 'r49_A1'
PINS = json.loads((ROOT / 'tests' / 'r49_A1_pins.json').read_text(encoding='utf-8'))
AB = json.loads((EVID / 'ab_result.json').read_text(encoding='utf-8'))
PARITY = json.loads((EVID / 'parity.json').read_text(encoding='utf-8'))
MUT = json.loads((EVID / 'mutation_battery.json').read_text(encoding='utf-8'))
COMPILE = json.loads((EVID / 'compilecheck' / 'compile_results.json').read_text(
    encoding='utf-8'))
FIRE = PINS['A1_fire']
DECLINE = PINS['A1_decline']
CONTROL = PINS['control']
ALL_PINS = FIRE + DECLINE + CONTROL

FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}


@pytest.fixture(autouse=True)
def _restore_module_generation():
    keys = [k for k in sys.modules
            if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']
    saved = {k: sys.modules[k] for k in keys}
    yield
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.modules.update(saved)


def _fresh_modules(source):
    """Load a NEW il2cpp module generation rooted at `source`."""
    for k in list(sys.modules):
        if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common':
            del sys.modules[k]
    sys.path.insert(0, str(MAIN / 'tools'))
    sys.path.insert(0, str(source))
    corpus_common = importlib.import_module('corpus_common')
    mod = importlib.import_module('il2cpp')
    return corpus_common, mod


def _fixture_paths(fid):
    mp, bp = FIXTURE_REL[fid]
    paths = (MAIN / mp, MAIN / bp)
    if not all(p.is_file() for p in paths):
        pytest.skip('r49-A1 fixture absent: %s' % fid)
    return paths


def _lift_group_current(source, fid, keys):
    """Fresh Il2Cpp in the CURRENT module generation; lift all keys."""
    import corpus_common as cc
    mod = importlib.import_module('il2cpp')
    mp, bp = _fixture_paths(fid)
    il = cc.load(str(source), str(mp), str(bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    dec = mod.Decompiler(mod.Lifter(il))
    out = {}
    for mi, va in keys:
        m = next((x for x in il.meta.methods
                  if x.index == mi and hex(x.addr) == va), None)
        assert m is not None, (fid, mi, va)
        out[(mi, va)] = [str(x) for x in
                         dec.lift_method(m, il.meta.typedefs[m.declaring])]
    return out


def _lift_group(source, fid, keys):
    """Fresh generation + fresh Il2Cpp, then lift all keys with that instance."""
    _fresh_modules(source)
    return _lift_group_current(source, fid, keys)


def _load_scout_rule():
    spec = importlib.util.spec_from_file_location(
        'scout_a1_rule', SCOUT / 'candidate_A1' / 'rule.py')
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(SCOUT))
    spec.loader.exec_module(mod)
    return mod


def _has(body, text):
    want = str(text).strip()
    return any(str(x).strip() == want for x in body)


class _StubDec:
    def __init__(self, m, insns):
        self._r30_extent = (m, insns)


class _StubIns:
    op_count = 1

    def __init__(self, imm, imul=False):
        self._imm = imm
        self._imul = imul

    def op_kind(self, _k):
        return 'imm'

    def immediate(self, _k):
        return self._imm

    def __str__(self):
        return ('imul eax, ecx, 2166136261' if self._imul
                else 'mov rdx, %d' % self._imm)


# ---------------------------------------------------------------------------
# 1. seam / decision-key discipline / exact scout mirror (no fixture needed)
# ---------------------------------------------------------------------------

def test_seam_wired_outermost_in_all_three_lift_paths():
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('self._r49_A1_intwide_body_pass(') == 3
    assert src.count('self._r48_U_narrowuint_body_pass(') == 3
    assert src.count('self._r46_B_bool_int_body_pass(') == 3


def test_pin_counts_match_scout_25_pin_subset():
    assert PINS['counts'] == dict(A1_fire=3, A1_decline=7, control=15, total=25)
    assert len(FIRE) == 3 and len(DECLINE) == 7 and len(CONTROL) == 15
    assert sum(len(p['changed_lines']) for p in FIRE) == 8
    assert {p['value'] for p in FIRE} == {4294977024, 1099511628801}


def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(IW.ALLOWED_KEYS) == {
        'int_home', 'decimal_above_uint32', 'full_width_native_imm',
        'no_native_imul32', 'fresh'}
    assert not (set(IW.ALLOWED_KEYS) & set(IW.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'field_name', 'sample_constant', 'majority', 'candidate_order',
                'literal_value_identity', 'file_name', 'tree_name',
                'raw_bytes_outside_own_extent'):
        assert bad in IW.FORBIDDEN and bad not in IW.ALLOWED_KEYS


def test_decide_truth_table_and_forbidden_keys():
    f = {k: True for k in IW.ALLOWED_KEYS}
    assert IW.decide(f) is True
    for key in IW.ALLOWED_KEYS:
        q = dict(f)
        q[key] = False
        assert IW.decide(q) is False
    for q in (dict(f, va='0x180d4ca10'), dict(f, mi=1089),
              dict(f, method_name='Foo'), dict(f, source_text='x'),
              dict(f, sample_constant=4294977024),
              {k: v for k, v in f.items() if k != 'full_width_native_imm'}):
        with pytest.raises(ValueError):
            IW.decide(q)


def test_signature_has_no_forbidden_input_channel():
    assert list(inspect.signature(IW.classify).parameters) == [
        'body', 'imms64', 'imul']
    assert list(inspect.signature(IW.rewrite_int_wide_literals).parameters) == [
        'decompiler', 'm', 'body']


def test_spelling_is_signed_low32_not_value_faithful_mask():
    assert IW.signed_low32(4294977024) == 9728
    assert IW.signed_low32(1099511628801) == 1025
    assert IW.signed_low32((1 << 32) + 0xFFFFFFFF) == -1
    for v in (2 ** 32, 4294977024, 1099511628801, 2 ** 63 - 1):
        lo = IW.signed_low32(v) & 0xFFFFFFFF
        assert lo == (v & 0xFFFFFFFF), (v, lo)


def test_classify_matches_scout_rule_exactly():
    rule = _load_scout_rule()
    bodies = [
        ['int num1068 = 1099511628801;'],
        ['num3 = 4294977024;'],
        ['int num3;', 'num3 = 4294977024;'],
        ['int num3 = 4294967297;'],
        ['int num3 = 4294967295;'],            # r41's range, not ours
        ['int num3 = 0x100002600;'],
        ['int num3 = 4294977024u;'],
        ['long num3 = 4294977024;'],
        ['object obj3 = 4294977024;'],
        ['ushort num3 = 4294977024;'],
        ['int num3 = 9223372036854775808;'],   # > LONG_MAX
        ['// int num3 = 4294977024;'],
    ]
    full = {4294977024, 1099511628801, 4294967297}
    for b in bodies:
        pf, pd = IW.classify(b, full, False)
        sf, sd = rule.classify_a1(b, full, False)
        assert [(x['line'], x['name'], x['v'], x['shape'], x['new'], x['text'])
                for x in pf] == \
               [(x['line'], x['name'], x['v'], x['shape'], x['new'], x['text'])
                for x in sf], b
        assert [(x['line'], x['reason'], x['text']) for x in pd] == \
               [(x['line'], x['reason'], x['text']) for x in sd], b


def test_native_full_width_and_imul_gates_are_load_bearing(monkeypatch):
    monkeypatch.setattr(IW, 'HAVE_ICED', True)
    monkeypatch.setattr(IW, '_IMM_KINDS', frozenset(('imm',)))
    m = object()
    body = ['int num1068 = 1099511628801;']
    v = 1099511628801
    # only the low 32 bits in this extent -> decline byte-for-byte
    assert IW.rewrite_int_wide_literals(
        _StubDec(m, [_StubIns(v & 0xFFFFFFFF)]), m, body) is body
    # full-width own immediate -> only the literal token changes
    assert IW.rewrite_int_wide_literals(
        _StubDec(m, [_StubIns(v)]), m, body) == ['int num1068 = 1025;']
    assert body == ['int num1068 = 1099511628801;']  # input never mutated
    # a native imul declines even when the full immediate is present
    assert IW.rewrite_int_wide_literals(
        _StubDec(m, [_StubIns(v), _StubIns(0, True)]), m, body) is body
    # wrong extent owner declines
    assert IW.rewrite_int_wide_literals(
        _StubDec(object(), [_StubIns(v)]), m, body) is body


def test_surgical_span_preserves_identifier_comment_and_other_lines(monkeypatch):
    monkeypatch.setattr(IW, 'HAVE_ICED', True)
    monkeypatch.setattr(IW, '_IMM_KINDS', frozenset(('imm',)))
    m = object()
    body = ['int num3;',
            'num3 = 4294977024; // 4294977024 stays',
            'int num4294977024 = 1;',
            'long num9 = 4294977024;']
    out = IW.rewrite_int_wide_literals(
        _StubDec(m, [_StubIns(4294977024)]), m, body)
    assert out[0] == body[0]
    assert out[1] == 'num3 = 9728; // 4294977024 stays'
    assert out[2] == body[2] and out[3] == body[3]


def test_decline_gates_in_classify():
    fires, declines = IW.classify(
        ['int num3;', 'num3 = 4294977024;', 'num3 = 4294967297;',
         'int x = 4294967295;', 'long y = 4294977024;',
         'num3 = 0x100002600;', 'num3 = 4294977024u;'],
        {4294977024}, False)   # 4294967297 has only a low-32 immediate
    assert [(f['line'], f['v'], f['new']) for f in fires] == [(1, 4294977024, 9728)]
    assert [d['reason'] for d in declines] == ['no_full_width_imm']


def test_evidence_all_checks_pass():
    assert AB['all_ok'] is True
    assert AB['base_head'] == PINS['base_head']
    assert AB['A1_fire_rows'] == 8 and AB['A1_fire_methods'] == 3
    assert AB['A1_declines_byte_identical'] is True
    assert AB['controls_byte_identical'] is True
    assert (PARITY['corpus_rows'], PARITY['corpus_mismatches']) == (108498, 0)
    assert (PARITY['native_shape_rows'], PARITY['native_fires'],
            PARITY['native_declines'], PARITY['native_mismatches'],
            PARITY['spelling_mismatches']) == (43, 8, 35, 0, 0)
    assert MUT['mutations'] and not MUT['changed']
    assert MUT['decide_key_checks']['forbidden_rejected'] == \
        MUT['decide_key_checks']['checks']


def test_roslyn_old_new_and_control():
    assert COMPILE['a1_old']['codes'] == ['CS0266'] and not COMPILE['a1_old']['clean']
    assert COMPILE['a1_new']['clean'] and COMPILE['a1_new']['exit'] == 0
    assert COMPILE['a1_decl_old']['codes'] == ['CS0266'] and \
        not COMPILE['a1_decl_old']['clean']
    assert COMPILE['a1_decl_new']['clean'] and COMPILE['a1_decl_new']['exit'] == 0
    assert COMPILE['control']['clean']


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/intwide.py', ROOT / 'il2cpp/dec/build.py',
              ROOT / 'tests/r49_A1_pins.json', Path(__file__),
              EVID / 'ab_result.json', EVID / 'parity.json',
              EVID / 'mutation_battery.json',
              EVID / 'compilecheck/compile_results.json'):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


# ---------------------------------------------------------------------------
# 2. real fixtures: base vs impl, only the proved lines change
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('fid', ['unitask', 'survivors-roguelike-kit'])
def test_real_fixture_pins_line_granular_ab(fid):
    pins = [p for p in ALL_PINS if p['fixture'] == fid]
    assert pins
    keys = []
    for p in pins:
        k = (p['mi'], p['va'])
        if k not in keys:
            keys.append(k)
    old = _lift_group(BASE, fid, keys)
    new = _lift_group(CAND, fid, keys)
    for p in pins:
        k = (p['mi'], p['va'])
        ob, nb = old[k], new[k]
        assert len(ob) == len(nb), (fid, k)
        diffs = [i for i in range(len(ob)) if ob[i] != nb[i]]
        # D1 is shape-disjoint from A1 but both can fire in one body. Pins
        # that are D1 fires carry r49-D1's exact `0f` -> `0` token changes.
        if 'd1_expect_changed_lines' in p:
            assert diffs == p['d1_expect_changed_lines'], (fid, k, diffs)
            for i, before, after in zip(diffs, p['d1_old_lines'],
                                        p['d1_new_lines']):
                assert ob[i].strip() == before, (fid, k, i, ob[i])
                assert nb[i].strip() == after, (fid, k, i, nb[i])
            continue
        assert diffs == p['changed_lines'], (fid, k, diffs)
        if p['role'] == 'fire' and p['rule'] == 'A1':
            assert len(diffs) == len(p['old_lines'])
            for i, want_old, want_new in zip(diffs, p['old_lines'], p['new_lines']):
                assert ob[i].strip() == want_old, (fid, k, i, ob[i])
                assert nb[i].strip() == want_new, (fid, k, i, nb[i])
        else:
            assert ob == nb, (fid, k, diffs[:5])


def test_revert_detector_old_spelling_restored():
    p = FIRE[0]
    _fresh_modules(CAND)
    fresh = importlib.import_module('il2cpp.dec.intwide')
    fresh.rewrite_int_wide_literals = lambda dec, m, body: body
    body = _lift_group_current(CAND, p['fixture'], [(p['mi'], p['va'])])[
        (p['mi'], p['va'])]
    for ln in p['old_lines']:
        assert _has(body, ln), (p['mi'], ln)
    for ln in p['new_lines']:
        assert not _has(body, ln), (p['mi'], ln)
