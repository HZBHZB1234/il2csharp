"""r51-C3 pins: operand-local `(ulong)` cast on native-proven member tokens.

The C3 branch lives in ``il2cpp/dec/wideshift.py`` and shares the shipped
r50-B2 outermost body choke.  It fires only on a rendered ``X.Y << N``
(32<=N<=63) when THIS MethodDef's own decoded extent proves a narrow memory
load into the same register family that a genuine 64-bit ``shl r64,N`` shifts,
with N among that extent's own immediates::

    value.hi << 32    ->    ((ulong)value.hi) << 32

Parenthesized operands, unlinked member rows, B2-covered declared homes,
right shifts, literals/comments and all forbidden identity/name/VA inputs
decline.  The cast is OPERAND-LOCAL: an int sink is CS0034 (Roslyn
``c3_member_splice_only``), the same caveat the shipped B2 rows already carry;
we never claim full recompilability for int sinks and never cast the whole
expression (CS0020 / wrong value).

Every real-fixture lift uses a FRESH module generation (base twin / impl), a
private per-Il2Cpp synthetic allocator and hash-verified fixtures; an autouse
fixture restores the collection-time generation after each test.  The 24 pins
are the scout's exact subset (4 C3 fires, 10 other declines/controls, 7 Roslyn
witnesses, 3 C5 out-of-scope witnesses) with real A/B line expectations.
"""
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
import re
import sys
from pathlib import Path

import pytest
from iced_x86 import Decoder, DecoderOptions

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(os.environ.get(
    'IL2CSHARP_FIXTURE_ROOT', r'E:\desktop\work\LimbusDecompile\il2csharp'))
BASE = Path(os.environ.get('R51_C3_BASE_WT', r'C:\Temp\_r51_C3_base_t200wt'))
EVID = ROOT / 'validation_reports' / 'r51_C3'
SCOUT = ROOT / 'validation_reports' / 'r51_scout'

from il2cpp.dec import wideshift as WS  # noqa: E402
from il2cpp.dec.build import _BuildMixin  # noqa: E402

# Revert detectors: B2 choke intact, C3 helpers present in the same module.
assert hasattr(_BuildMixin, '_r50_B2_wideshift_body_pass'), \
    'shipped B2 outermost choke missing'
for _name in ('decide_c3', 'native_c3_facts', 'classify_member_wide_shifts',
              'rewrite_member_wide_shifts', 'rewrite_narrow_wide_shifts'):
    assert hasattr(WS, _name), 'C3 helper %s missing' % _name

PINS = json.loads((ROOT / 'tests' / 'r51_C3_pins.json').read_text(encoding='utf-8'))
PARITY = json.loads((EVID / 'parity.json').read_text(encoding='utf-8'))
AB = json.loads((EVID / 'ab_result.json').read_text(encoding='utf-8'))
MUT = json.loads((EVID / 'mutation_battery.json').read_text(encoding='utf-8'))
COMPILE = json.loads((EVID / 'compilecheck' / 'compile_results.json').read_text(
    encoding='utf-8'))
FIRE = [p for p in PINS['ab_pins'] if p['rule'] == 'C3' and p['role'] == 'fire']
NONFIRE = [p for p in PINS['ab_pins'] if p['fixture'] != '-' and p not in FIRE]
ROSLYN = [p for p in PINS['ab_pins'] if p['rule'] == 'ROSLYN']
ALL_PINS = PINS['ab_pins']  # 24 scout pins, including two '-' shape controls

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
        pytest.skip('r51-C3 fixture absent: %s' % fid)
    got = tuple(hashlib.sha256(p.read_bytes()).hexdigest() for p in paths)
    assert got == EXPECT_HASHES[fid], ('fixture hash drift', fid, got)
    return paths


def _lift_group(source, fid, keys):
    _fresh_modules(source)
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


def _insns(hexbytes):
    return list(Decoder(64, bytes.fromhex(hexbytes), DecoderOptions.NONE))


def _stub(m, insns):
    return type('D', (), {'_r30_extent': (m, insns)})()


def _load_scout_rule():
    spec = importlib.util.spec_from_file_location(
        'scout_c3_rule', SCOUT / 'rules_r51.py')
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(SCOUT))
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. product seam, key discipline, native/shape gates (no fixture needed)
# ---------------------------------------------------------------------------

def test_seam_shares_existing_outermost_choke():
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('self._r50_B2_wideshift_body_pass(') == 3
    src2 = inspect.getsource(WS.rewrite_narrow_wide_shifts)
    assert 'rewrite_member_wide_shifts' in src2
    assert '_rewrite_declared_home_wide_shifts' in src2


def test_pin_counts_and_evidence_contract():
    assert PINS['counts'] == dict(total=24, C3_fire=4, C3_decline=2,
                                  other_decline=11, ROSLYN=7)
    assert len(FIRE) == 4 and len(NONFIRE) == 11 and len(ROSLYN) == 7
    assert len(ALL_PINS) == 24
    assert sum(len(p['changed_lines']) for p in FIRE) == 5
    assert all(p['changed_lines'] == [] for p in NONFIRE)
    assert PARITY['ok'] is True and AB['ok'] is True and MUT['ok'] is True
    assert PARITY['counts']['methods'] == 108498
    assert PARITY['counts']['fires'] == 42
    assert PARITY['counts']['fire_methods'] == 19
    assert PARITY['counts']['decline:no_32load_link'] == 1
    assert AB['summary']['fire_rows'] == 42
    assert AB['summary']['changed_rows'] == 37
    assert AB['summary']['non_fire_methods_byte_identical'] is True


def test_exact_decision_keys_and_truth_table():
    rule = _load_scout_rule()
    assert WS.C3_ALLOWED_KEYS == rule.C3_KEYS
    assert WS.FORBIDDEN == rule.FORBIDDEN
    assert not (WS.C3_ALLOWED_KEYS & WS.FORBIDDEN)
    good = {k: True for k in WS.C3_ALLOWED_KEYS}
    assert WS.decide_c3(good) is True and rule.decide_c3(good) is True
    for key in WS.C3_ALLOWED_KEYS:
        q = dict(good)
        q[key] = False
        assert WS.decide_c3(q) is False and rule.decide_c3(q) is False
    for q in (dict(good, va='0x180ea68c0'), dict(good, mi=3557),
              dict(good, fixture_name='unitask'),
              dict(good, method_name='Foo'), dict(good, source_text='x << 32'),
              dict(good, sample_constant=32),
              {k: v for k, v in good.items() if k != 'fresh'}):
        with pytest.raises(ValueError):
            WS.decide_c3(q)
    assert list(inspect.signature(WS.classify_member_wide_shifts).parameters) == [
        'body', 'shl64_from_32load', 'imms64']
    assert list(inspect.signature(WS.rewrite_member_wide_shifts).parameters) == [
        'decompiler', 'm', 'body']
    assert list(inspect.signature(WS.native_c3_facts).parameters) == ['insns']
    assert MUT['truth_table_cases'] == 16 and MUT['truth_table_mismatch'] == 0
    assert MUT['forbidden_mutations_rejected'] >= 20


def test_native_load_link_is_load_bearing():
    body = ['int num1;', 'int num1 = (value.hi << 32) + value.mid;']
    m = object()
    for code, fires in (('448b430449c1e020', 1),   # mov r8d,[rbx+4]; shl r8,32
                        ('8b4b0448c1e120', 1),    # mov ecx,[rbx+4]; shl rcx,32
                        ('448b4304c1e020', 0),    # shl eax,32 (narrow dest)
                        ('488b430449c1e020', 0),  # 64-bit memory load
                        ('448b430448c1e03e', 0),  # wrong family / wrong count
                        ('b82000000049c1e020', 0),  # imm only, no load
                        ('49c1e020448b4304', 0)):  # load after the SHL
        ins = _insns(code)
        links = WS.native_c3_facts(ins)
        got = WS.classify_member_wide_shifts(body, links,
                                             WS.native_shift_facts(ins)[1])[0]
        out = WS.rewrite_narrow_wide_shifts(_stub(m, ins), m, body)
        assert len(got) == fires, (code, got)
        assert (out is not body) is bool(fires), code
        if fires:
            assert out[1] == ('int num1 = (((ulong)value.hi) << 32) + '
                              'value.mid;')
            assert 'unchecked' not in out[1]


def test_shape_and_b2_home_declines_are_byte_identical():
    m = object()
    ins = _insns('448b430449c1e020')
    d = _stub(m, ins)
    bodies = [
        ['int num1 = ((value.hi) << 32) + value.mid;'],
        ['int num1 = (num1 << 32) + value.mid;'],
        ['int num1 = (value.hi << 20) + value.mid;'],
        ['int num1 = (value.hi >> 32) + value.mid;'],
        ['uint value_hi;', 'uint x = value_hi << 32;'],  # B2-covered home
        ['int num1 = "value.hi << 32" == s ? 1 : 2; // value.hi << 32'],
    ]
    # C3 itself declines every one of these shapes.  The shipped B2 branch may
    # still cast a declared narrow home (that is its job, unchanged by C3).
    for body in bodies:
        assert WS.rewrite_member_wide_shifts(d, m, body) == body, body
    b2body = ['uint value_hi;', 'uint x = value_hi << 32;']
    assert WS.rewrite_member_wide_shifts(d, m, b2body) == b2body
    assert WS.rewrite_narrow_wide_shifts(d, m, b2body)[1] == \
        'uint x = ((ulong)value_hi) << 32;'
    wrong = type('D', (), {'_r30_extent': (object(), _insns('448b430449c1e020'))})()
    assert WS.rewrite_member_wide_shifts(
        wrong, m, ['int num1 = (value.hi << 32) + value.mid;'])[0] == \
        'int num1 = (value.hi << 32) + value.mid;'


def test_roslyn_old_cast_and_honest_int_sink_caveat():
    assert COMPILE['c3_member_old']['codes'] == ['CS0020']
    assert COMPILE['c3_member_cast']['clean']
    assert COMPILE['c3_ulong_sink_old']['codes'] == ['CS0019']
    assert COMPILE['c3_ulong_sink_cast']['clean']
    # Documented, not hidden: operand-only splice into an int sink is CS0034.
    assert COMPILE['c3_member_splice_only']['codes'] == ['CS0034']
    assert {p['mi']: p['expect'] for p in ROSLYN} == {
        'b2_old': 'CS0019', 'b2_wrong': 'CS0020', 'b2_correct': 'clean',
        'c3_ulong_sink_old': 'CS0019', 'c3_ulong_sink_cast': 'clean',
        'c5_old': 'CS0020', 'c5_correct': 'clean'}


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/wideshift.py', ROOT / 'il2cpp/dec/build.py',
              ROOT / 'tests/r51_C3_pins.json', Path(__file__),
              EVID / 'parity.json', EVID / 'ab_result.json',
              EVID / 'mutation_battery.json', EVID / 'pins.json',
              EVID / 'compilecheck/compile_results.json'):
        data = p.read_bytes()
        assert data.count(b'\r') == 0, p.name
        assert not data.startswith(b'\xef\xbb\xbf'), p.name


# ---------------------------------------------------------------------------
# 2. real fixture A/B: only the C3 pins change, and only at member spans
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('fid', ['unitask', 'survivors-roguelike-kit'])
def test_real_fixture_pins_line_granular_ab(fid):
    pins = [p for p in FIRE + NONFIRE if p['fixture'] == fid]
    assert pins
    keys = []
    for p in pins:
        k = (p['mi'], p['va'])
        if k not in keys:
            keys.append(k)
    old = _lift_group(BASE, fid, keys)
    new = _lift_group(ROOT, fid, keys)
    for p in pins:
        ob, nb = old[(p['mi'], p['va'])], new[(p['mi'], p['va'])]
        assert len(ob) == len(nb)
        diffs = [i for i in range(len(ob)) if ob[i] != nb[i]]
        # C5 is disjoint from C3 but both can fire in one body. mi64474 is
        # an out-of-scope C5 fire pin; allow exactly C5's operand-local cast.
        if 'c5_expect_changed_lines' in p:
            assert diffs == p['c5_expect_changed_lines'], (fid, p['mi'], diffs)
            for i, before, after in zip(diffs, p['c5_old_lines'],
                                        p['c5_new_lines']):
                assert ob[i].strip() == before, (fid, p['mi'], i, ob[i])
                assert nb[i].strip() == after, (fid, p['mi'], i, nb[i])
            continue
        assert diffs == p['changed_lines'], (fid, p['mi'], diffs)
        for i in diffs:
            old_line, new_line = ob[i], nb[i]
            assert 'unchecked' not in new_line and '((ulong)' in new_line
            for tok in p['tokens']:
                if tok + ' << ' in old_line:
                    assert new_line.replace('((ulong)' + tok + ')', tok) == \
                        old_line, (fid, p['mi'], i, old_line, new_line)
        if not p['changed_lines']:
            assert ob == nb, (fid, p['mi'])


def test_revert_detector_old_spelling_restored():
    p = FIRE[0]
    _fresh_modules(ROOT)
    ws = importlib.import_module('il2cpp.dec.wideshift')
    ws.rewrite_member_wide_shifts = lambda dec, m, body: body
    body = _lift_group_current = None
    # Lift with the patched generation (no fresh import in between).
    import corpus_common as cc
    import il2cpp
    mp, bp = _fixture_paths(p['fixture'])
    il = cc.load(str(ROOT), str(mp), str(bp))
    il.__dict__['_synthetic_allocator'] = [0x70000000]
    dec = il2cpp.Decompiler(il2cpp.Lifter(il))
    m = next(x for x in il.meta.methods
             if x.index == p['mi'] and hex(x.addr) == p['va'])
    got = [str(x) for x in dec.lift_method(m, il.meta.typedefs[m.declaring])]
    for i in p['changed_lines']:
        assert re.search(r'\b' + re.escape(p['tokens'][0]) + r'\s*<<',
                         got[i]), (i, got[i])
        assert '((ulong)' not in got[i], (i, got[i])
