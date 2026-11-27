"""r50-B2 pins: native-proven wide LEFT shift on a narrow integral home.

The sibling module ``il2cpp/dec/wideshift.py`` splices ONLY an explicit
``(ulong)`` cast on the narrow operand of a rendered ``IDENT << N`` line
(32<=N<=63) when THIS MethodDef's own decoded extent has ``shl r64,N`` and the
same N among its own immediates::

    kind << 62    ->    ((ulong)kind) << 62

Casting the WHOLE expression (``unchecked((ulong)(kind << 62))``) is CS0020
wrong-value and is explicitly rejected.  Right shifts, wide homes, member
tokens, literals/comments and every forbidden identity/VA/name input decline.

Every real-fixture lift uses a FRESH module generation (base twin / impl), a
private per-Il2Cpp synthetic allocator, and hash-verified fixtures; an autouse
fixture restores the collection-time module generation after each test.  The
18 pins are the scout's representative subset (3 B2 fires, 4 declines/
disproofs, 11 Roslyn witnesses), with exact old/new lines from the real A/B.
"""
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
import sys
from pathlib import Path

import pytest
from iced_x86 import Decoder, DecoderOptions

from il2cpp.dec import wideshift as WS
from il2cpp.dec.build import _BuildMixin

# Revert detector: new module + new outermost choke present in all lift paths.
assert hasattr(_BuildMixin, '_r50_B2_wideshift_body_pass'), \
    'r50-B2 product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'homes_of',
              'native_shift_facts', 'masked_lines', 'classify',
              'rewrite_narrow_wide_shifts'):
    assert hasattr(WS, _name), 'wideshift helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(os.environ.get(
    'IL2CSHARP_FIXTURE_ROOT', r'E:\desktop\work\LimbusDecompile\il2csharp'))
BASE = Path(os.environ.get('R50_B2_BASE_WT', r'C:\Temp\_r50_B2_base_t197wt'))
CAND = ROOT
SCOUT = MAIN / 'validation_reports' / 'r50_scout'
if not (SCOUT / 'rules_b2.py').is_file():
    SCOUT = ROOT / 'validation_reports' / 'r50_scout'
EVID = ROOT / 'validation_reports' / 'r50_B2'
if not (EVID / 'ab_result.json').is_file():
    EVID = MAIN / 'validation_reports' / 'r50_B2'
PINS = json.loads((ROOT / 'tests' / 'r50_B2_pins.json').read_text(encoding='utf-8'))
AB = json.loads((EVID / 'ab_result.json').read_text(encoding='utf-8'))
PARITY = json.loads((EVID / 'parity.json').read_text(encoding='utf-8'))
MUT = json.loads((EVID / 'mutation_battery.json').read_text(encoding='utf-8'))
COMPILE = json.loads((EVID / 'compilecheck' / 'compile_results.json').read_text(
    encoding='utf-8'))
FIRE = [p for p in PINS['ab_pins'] if p['rule'] == 'B2']
DECLINE = [p for p in PINS['ab_pins']
           if p['rule'] in ('MASK64', 'BROAD_B2')]
ROSLYN = [p for p in PINS['ab_pins'] if p['rule'] == 'ROSLYN']
ALL_PINS = FIRE + DECLINE + ROSLYN

EXPECT_HASHES = {
    'unitask': (
        '447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de',
        'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836',
    ),
    'survivors-roguelike-kit': (
        '10b2e9ef1fe0783e4a0bac6ebf8ebd1c94a194917e307d67ed78fd7c25094dc0',
        '2a5cf4a8681497d9bd64aebc0bb0343268a212438a3a44344ea2305d7389482a',
    ),
}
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
    importlib.import_module('corpus_common')
    return importlib.import_module('il2cpp')


def _fixture_paths(fid):
    mp, bp = FIXTURE_REL[fid]
    paths = (MAIN / mp, MAIN / bp)
    if not all(p.is_file() for p in paths):
        pytest.skip('r50-B2 fixture absent: %s' % fid)
    got = tuple(hashlib.sha256(p.read_bytes()).hexdigest() for p in paths)
    assert got == EXPECT_HASHES[fid], ('fixture hash drift', fid, got)
    return paths


def _lift_group_current(source, fid, keys):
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
    _fresh_modules(source)
    return _lift_group_current(source, fid, keys)


def _insns(hexbytes):
    return list(Decoder(64, bytes.fromhex(hexbytes), DecoderOptions.NONE))


def _stub(m, insns):
    return type('D', (), {'_r30_extent': (m, insns)})()


def _has(body, text):
    want = str(text).strip()
    return any(str(x).strip() == want for x in body)


def _load_scout_rule():
    spec = importlib.util.spec_from_file_location(
        'scout_b2_rule', SCOUT / 'rules_b2.py')
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(SCOUT))
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. seam / decision-key discipline / native gates (no fixture needed)
# ---------------------------------------------------------------------------

def test_seam_wired_outermost_in_all_three_lift_paths():
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('self._r50_B2_wideshift_body_pass(') == 3
    assert src.count('self._r49_A1_intwide_body_pass(') == 3
    # In every path B2 is the last wrapper, so it sees the final spellings.
    for chunk in src.split('return self._r50_B2_wideshift_body_pass(')[1:]:
        head = chunk.split('\n', 3)[0] + chunk.split('\n', 4)[1]
        assert 'self._r49_A1_intwide_body_pass(' in head


def test_pin_counts_match_scout_18_pin_subset():
    assert PINS['counts'] == dict(B2_fire=3, MASK64_decline=3,
                                  BROAD_B2_disproof=1, ROSLYN=11, total=18)
    assert len(FIRE) == 3 and len(DECLINE) == 4 and len(ROSLYN) == 11
    assert len(ALL_PINS) == 18
    # One B2 pin overlaps an r51-C3 member fire, so its fresh A/B now lists
    # both changed lines (see validation_reports/r51_C3/compat_b2_pins.py).
    assert sum(len(p['changed_lines']) for p in FIRE) == 6


def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(WS.ALLOWED_KEYS) == {
        'narrow_integral_home', 'left_shift_ge32', 'native_shl_op',
        'shift_count_own_imm', 'fresh'}
    assert not (set(WS.ALLOWED_KEYS) & set(WS.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'field_name', 'sample_constant', 'majority', 'candidate_order',
                'file_name', 'tree_name', 'fixture_name',
                'raw_bytes_outside_own_extent'):
        assert bad in WS.FORBIDDEN and bad not in WS.ALLOWED_KEYS


def test_decide_truth_table_and_forbidden_keys():
    rule = _load_scout_rule()
    assert rule.ALLOWED_KEYS == WS.ALLOWED_KEYS
    assert rule.FORBIDDEN == WS.FORBIDDEN
    good = {k: True for k in WS.ALLOWED_KEYS}
    assert WS.decide(good) is True and rule.decide(good) is True
    for key in WS.ALLOWED_KEYS:
        q = dict(good)
        q[key] = False
        assert WS.decide(q) is False and rule.decide(q) is False
    for q in (dict(good, va='0x180d55a27'), dict(good, mi=1116),
              dict(good, method_name='NumberBufferToDecimal'),
              dict(good, source_text='x << 62'),
              dict(good, sample_constant=62),
              {k: v for k, v in good.items() if k != 'native_shl_op'}):
        with pytest.raises(ValueError):
            WS.decide(q)


def test_signature_has_no_forbidden_input_channel():
    assert list(inspect.signature(WS.classify).parameters) == [
        'body', 'shl64_counts', 'imms64']
    assert list(inspect.signature(WS.rewrite_narrow_wide_shifts).parameters) == [
        'decompiler', 'm', 'body']


def test_native_shl64_gate_is_load_bearing():
    body = ['int kind;', 'long ticks = kind << 62;']
    m = object()
    for code, fires in (('48c1e03e', 1),    # shl rax,62
                        ('48c1e73e', 1),    # shl rdi,62
                        ('c1e03e', 0)):     # shl eax,62 (narrow register)
        insns = _insns(code)
        counts, imms = WS.native_shift_facts(insns)
        got = WS.classify(body, counts, imms)[0]
        assert len(got) == fires, (code, counts, got)
        out = WS.rewrite_narrow_wide_shifts(_stub(m, insns), m, body)
        assert (out is not body) is bool(fires)
        if fires:
            assert out[1] == 'long ticks = ((ulong)kind) << 62;'
    # Count present as an immediate but not as a 64-bit SHL count -> decline.
    insns = _insns('48c1e020')             # shl rax,32
    counts, imms = WS.native_shift_facts(insns)
    assert WS.classify(body, counts, imms)[0] == []
    assert WS.rewrite_narrow_wide_shifts(_stub(m, insns), m, body) is body
    # Wrong extent owner declines byte-for-byte.
    insns = _insns('48c1e03e')
    assert WS.rewrite_narrow_wide_shifts(_stub(object(), insns), m, body) is body


def test_decline_gates_are_bytecode_identical():
    insns = _insns('48c1e03e')
    counts, imms = WS.native_shift_facts(insns)
    m = object()
    bodies = [
        ['long ticks = kind << 62;'],              # no declared home
        ['object kind;', 'long x = kind << 62;'],  # object home
        ['bool flag;', 'long x = flag << 62;'],    # bool home
        ['ulong wide;', 'long x = wide << 62;'],   # legal wide shift
        ['int kind;', 'long x = kind >> 62;'],     # right shift sign extension
        ['int kind;', 'long x = obj.kind << 62;'],  # member, not this local
    ]
    for body in bodies:
        fires, declines = WS.classify(body, counts, imms)
        assert fires == [], body
        assert WS.rewrite_narrow_wide_shifts(_stub(m, insns), m, body) is body


def test_surgical_span_preserves_comments_strings_and_other_lines():
    insns = _insns('48c1e03e')
    m = object()
    body = ['int kind;',
            'long a = kind << 62; // kind << 62 stays',
            'long b = "kind << 62" == s ? kind << 62 : 0;',
            'int kind62 = 1; /* kind << 62 */',
            'int other;',
            'long c = other << 20;']
    out = WS.rewrite_narrow_wide_shifts(_stub(m, insns), m, body)
    assert out[0] == body[0] and out[3] == body[3]
    assert out[4] == body[4] and out[5] == body[5]
    assert out[1] == 'long a = ((ulong)kind) << 62; // kind << 62 stays'
    assert out[2] == ('long b = "kind << 62" == s ? ((ulong)kind) << 62 : 0;')
    assert body[1] == 'long a = kind << 62; // kind << 62 stays'  # no mutation
    assert not any('unchecked' in ln for ln in out)


def test_multiple_fire_spans_on_one_line_are_all_cast():
    insns = _insns('48c1e03e48c1e72e')
    counts, imms = WS.native_shift_facts(insns)
    m = object()
    body = ['int a;', 'int b;', 'ulong x = a << 62 | b << 46;']
    fires, _ = WS.classify(body, counts, imms)
    assert {f['ident'] for f in fires} == {'a', 'b'}
    out = WS.rewrite_narrow_wide_shifts(_stub(m, insns), m, body)
    assert out[2] == 'ulong x = ((ulong)a) << 62 | ((ulong)b) << 46;'


def test_evidence_all_checks_pass():
    assert AB['all_ok'] is True
    assert AB['base_head'].startswith('1b128e2') and \
        AB['impl_head'].startswith('1b128e2')
    assert AB['declines_byte_identical'] is True
    assert PARITY['coarse_ok'] is True
    assert PARITY['coarse_counts'] == dict(
        methods=108498, fire=77, decline_no_declared_home=152,
        decline_home_object=116, decline_home_bool=5, decline_home_ulong=1)
    assert (PARITY['native_shl64_methods'], PARITY['native_shl64_ok']) == (43, True)
    assert PARITY['changed_methods'] == 43
    assert PARITY['every_other_line_identical'] is True
    assert MUT['changed'] == 0 and MUT['checks'] > 0
    assert MUT['decide_key_checks']['forbidden_rejected'] == \
        MUT['decide_key_checks']['checks']


def test_roslyn_old_new_and_control():
    assert COMPILE['b2_old']['codes'] == ['CS0019'] and not COMPILE['b2_old']['clean']
    assert COMPILE['b2_wrong']['codes'] == ['CS0020']  # whole-expression cast
    assert COMPILE['b2_correct']['clean'] and COMPILE['b2_correct']['exit'] == 0
    assert COMPILE['control']['clean']
    assert {p['mi']: p['expect'] for p in ROSLYN} == {
        'b2_old': 'CS0019', 'b2_wrong': 'CS0020', 'b2_correct': 'clean',
        'mask_old': 'clean', 'mask_retype': 'CS0266',
        'mask_cascade': 'CS0266', 'mask_dead': 'clean',
        'mask_control': 'clean', 'mask_low32_wrong': 'CS0020',
        'mask_low32_wrong2': 'CS0020', 'control': 'clean'}


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/wideshift.py', ROOT / 'il2cpp/dec/build.py',
              ROOT / 'tests/r50_B2_pins.json', Path(__file__),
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
    pins = [p for p in FIRE + DECLINE if p['fixture'] == fid]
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
        assert ob is not None and nb is not None and len(ob) == len(nb)
        diffs = [i for i in range(len(ob)) if ob[i] != nb[i]]
        assert diffs == p['changed_lines'], (fid, k, diffs)
        for i, want_old, want_new in zip(diffs, p['old_lines'], p['new_lines']):
            assert ob[i].strip() == want_old, (fid, k, i, ob[i])
            assert nb[i].strip() == want_new, (fid, k, i, nb[i])
            assert 'unchecked' not in nb[i] and '((ulong)' in nb[i]
        if not p['changed_lines']:
            assert ob == nb, (fid, k, diffs[:5])


def test_revert_detector_old_spelling_restored():
    p = FIRE[0]
    fresh = _fresh_modules(CAND)
    ws = importlib.import_module('il2cpp.dec.wideshift')
    ws.rewrite_narrow_wide_shifts = lambda dec, m, body: body
    body = _lift_group_current(CAND, p['fixture'], [(p['mi'], p['va'])])[
        (p['mi'], p['va'])]
    for ln in p['old_lines']:
        assert _has(body, ln), (p['mi'], ln)
    for ln in p['new_lines']:
        assert not _has(body, ln), (p['mi'], ln)
    assert fresh is not None
