"""r51-C5 pins: native-proven variable-count wide shift on a narrow home.

The sibling module ``il2cpp/dec/varshift.py`` splices ONLY an explicit
``(ulong)`` cast on the narrow operand of a rendered ``IDENT << (expr & 63)``
line when THIS MethodDef's own decoded extent proves a 64-bit ``shl r64, cl``::

    num3 << (num4 & 63)    ->    ((ulong)num3) << (num4 & 63)

C# masks a narrow operand's count to five bits, so the >=32-th bit is
unreachable (CS0020 under the const probe).  Casting the WHOLE expression is
explicitly rejected, as are right shifts, literal counts, wide/member homes,
and forbidden identity/VA/name inputs.

Every real-fixture lift uses a FRESH module generation (base twin / impl), a
private per-Il2Cpp synthetic allocator, and hash-verified fixtures; an autouse
fixture restores the collection-time module generation after each test.  The
24 pins are the scout's representative subset, with exact old/new lines from
the real A/B for the three fires.
"""
import hashlib
import importlib
import inspect
import json
import os
import sys
from pathlib import Path

import pytest
from iced_x86 import Decoder, DecoderOptions

from il2cpp.dec import varshift as VS
from il2cpp.dec.build import _BuildMixin

assert hasattr(_BuildMixin, '_r51_C5_varshift_body_pass'), \
    'r51-C5 product seam missing from il2cpp/dec/build.py'
for _name in ('ALLOWED_KEYS', 'FORBIDDEN', 'decide', 'homes_of',
              'native_shl64_reg_count', 'masked_lines', 'classify',
              'rewrite_variable_count_shifts'):
    assert hasattr(VS, _name), 'varshift helper %s missing' % _name

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(os.environ.get(
    'IL2CSHARP_FIXTURE_ROOT', r'E:\desktop\work\LimbusDecompile\il2csharp'))
BASE = Path(os.environ.get('R51_C5_BASE_WT', r'C:\Temp\_r51_C5_base_t201wt'))
CAND = ROOT
SCOUT = MAIN / 'validation_reports' / 'r51_scout'
EVID = ROOT / 'validation_reports' / 'r51_C5'
PINS = json.loads((ROOT / 'tests' / 'r51_C5_pins.json').read_text(encoding='utf-8'))
AB = json.loads((EVID / 'ab_result.json').read_text(encoding='utf-8'))
CENSUS = json.loads((EVID / 'census.json').read_text(encoding='utf-8'))
NATIVE = json.loads((EVID / 'native_proof.json').read_text(encoding='utf-8'))
MUT = json.loads((EVID / 'mutation_battery.json').read_text(encoding='utf-8'))
COMPILE = json.loads((EVID / 'compilecheck' / 'compile_results.json').read_text(
    encoding='utf-8'))
FIRE = [p for p in PINS['ab_pins'] if p['rule'] == 'C5' and p['expect'] == 'cast_repair']
DECLINE = [p for p in PINS['ab_pins']
           if p['fixture'] != '-' and p['expect'] == 'byte_identical'
           and not (p['rule'] == 'C3' and p.get('changed_lines'))]
ROSLYN = [p for p in PINS['ab_pins'] if p['rule'] == 'ROSLYN']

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
        pytest.skip('r51-C5 fixture absent: %s' % fid)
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


# ---------------------------------------------------------------------------
# 1. seam / decision-key discipline / native gates (no fixture needed)
# ---------------------------------------------------------------------------

def test_seam_wired_outermost_in_all_three_lift_paths():
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('self._r51_C5_varshift_body_pass(') == 3
    assert src.count('self._r50_B2_wideshift_body_pass(') == 3
    for chunk in src.split('return self._r51_C5_varshift_body_pass(')[1:]:
        head = chunk.split('\n', 3)[0] + chunk.split('\n', 4)[1]
        assert 'self._r50_B2_wideshift_body_pass(' in head


def test_pin_counts_match_scout_24_pin_subset():
    assert PINS['counts'] == dict(C5_fire=3, C5_decline=1,
                                  other_controls=13, ROSLYN=7, total=24)
    assert len(FIRE) == 3 and len(ROSLYN) == 7
    assert sum(len(p['changed_lines']) for p in FIRE) == 3


def test_allowed_keys_exact_and_forbidden_disjoint():
    assert set(VS.ALLOWED_KEYS) == {
        'narrow_integral_home', 'variable_count_mask63_rendered',
        'native_shl64_reg_count', 'fresh'}
    assert len(VS.FORBIDDEN) == 16
    assert not (set(VS.ALLOWED_KEYS) & set(VS.FORBIDDEN))
    for bad in ('source_text', 'va', 'mi', 'method_name', 'owner_name',
                'field_name', 'sample_constant', 'majority', 'candidate_order',
                'file_name', 'tree_name', 'fixture_name',
                'raw_bytes_outside_own_extent'):
        assert bad in VS.FORBIDDEN and bad not in VS.ALLOWED_KEYS


def test_decide_truth_table_and_forbidden_keys():
    good = {k: True for k in VS.ALLOWED_KEYS}
    assert VS.decide(good) is True
    for key in VS.ALLOWED_KEYS:
        q = dict(good)
        q[key] = False
        assert VS.decide(q) is False
    for q in (dict(good, va='0x18194cf40'), dict(good, mi=64474),
              dict(good, method_name='M'), dict(good, source_text='x << (k & 63)'),
              dict(good, sample_constant=63),
              {k: v for k, v in good.items() if k != 'native_shl64_reg_count'}):
        with pytest.raises(ValueError):
            VS.decide(q)


def test_signature_has_no_forbidden_input_channel():
    assert list(inspect.signature(VS.classify).parameters) == ['body', 'has_native_cl']
    assert list(inspect.signature(VS.rewrite_variable_count_shifts).parameters) == [
        'decompiler', 'm', 'body']


def test_native_cl_count_gate_is_load_bearing():
    body = ['int num3;', 'ulong x = num3 << (num4 & 63);']
    m = object()
    for code, fires in (('48d3e0', 1),    # shl rax,cl
                        ('49d3e2', 1),    # shl r10,cl
                        ('48d3e5', 1),    # shl rbp,cl
                        ('48c1e028', 0),  # shl rax,40 (B2 literal shape)
                        ('c1d020', 0),    # shl eax,cl (narrow destination)
                        ('48d3e8', 0),    # shr rax,cl (right shift)
                        ('48d3f8', 0)):   # sar rax,cl
        insns = _insns(code)
        nat = VS.native_shl64_reg_count(insns)
        got = VS.classify(body, nat)[0]
        assert len(got) == fires, (code, nat, got)
        out = VS.rewrite_variable_count_shifts(_stub(m, insns), m, body)
        assert (out is not body) is bool(fires)
        if fires:
            assert out[1] == 'ulong x = ((ulong)num3) << (num4 & 63);'
    # Wrong extent owner declines byte-for-byte.
    insns = _insns('48d3e0')
    assert VS.rewrite_variable_count_shifts(_stub(object(), insns), m, body) is body


def test_decline_gates_are_byte_identical():
    insns = _insns('48d3e0')
    m = object()
    bodies = [
        ['ulong x = num3 << (num4 & 63);'],             # no declared home
        ['object num3;', 'ulong x = num3 << (num4 & 63);'],
        ['bool num3;', 'ulong x = num3 << (num4 & 63);'],
        ['ulong num3;', 'ulong x = num3 << (num4 & 63);'],
        ['int num3;', 'ulong x = num3 >> (num4 & 63);'],
        ['int num3;', 'ulong x = obj.num3 << (num4 & 63);'],
        ['int num3;', 'ulong x = num3 << 40;'],         # B2 literal shape
        ['int num3;', 'ulong x = num3 << (num4 & 31);'],
    ]
    for body in bodies:
        assert VS.classify(body, True)[0] == [], body
        assert VS.rewrite_variable_count_shifts(_stub(m, insns), m, body) is body


def test_surgical_span_preserves_comments_strings_and_other_lines():
    m = object()
    insns = _insns('48d3e0')
    body = ['int num3;',
            'ulong a = num3 << (num4 & 63); // num3 << (num4 & 63) stays',
            'ulong b = "num3 << (num4 & 63)" == s ? num3 << (num4 & 63) : 0;',
            'int num363 = 1; /* num3 << (num4 & 63) */',
            'int other;',
            'ulong c = other << (num4 & 31);']
    out = VS.rewrite_variable_count_shifts(_stub(m, insns), m, body)
    assert out[0] == body[0] and out[3] == body[3]
    assert out[4] == body[4] and out[5] == body[5]
    assert out[1] == ('ulong a = ((ulong)num3) << (num4 & 63); '
                      '// num3 << (num4 & 63) stays')
    assert out[2] == ('ulong b = "num3 << (num4 & 63)" == s ? '
                      '((ulong)num3) << (num4 & 63) : 0;')
    assert body[1] == 'ulong a = num3 << (num4 & 63); // num3 << (num4 & 63) stays'
    assert not any('unchecked' in ln for ln in out)


def test_multiple_fire_spans_on_one_line_are_all_cast():
    insns = _insns('48d3e048d3e9')
    m = object()
    body = ['int a;', 'uint b;',
            'ulong x = a << (k & 63) | b << (j & 63);']
    fires, _ = VS.classify(body, True)
    assert {f['ident'] for f in fires} == {'a', 'b'}
    out = VS.rewrite_variable_count_shifts(_stub(m, insns), m, body)
    assert out[2] == ('ulong x = ((ulong)a) << (k & 63) | '
                      '((ulong)b) << (j & 63);')


def test_evidence_all_checks_pass():
    assert AB['all_ok'] is True and AB['fire_rows_changed'] == 3
    assert AB['declines_byte_identical'] is True
    assert CENSUS['counts']['methods'] == 108498
    assert CENSUS['counts']['fire'] == 3
    assert sum(v for k, v in CENSUS['counts'].items()
               if k.startswith('decline:')) == 34
    assert CENSUS['counts']['decline:no_native_shl64_reg'] == 2
    assert NATIVE['all_proved'] is True and len(NATIVE['rows']) == 3
    assert MUT['changed'] == 0 and MUT['checks'] == 25
    assert MUT['forbidden_rejected'] == MUT['forbidden_total'] == 20


def test_roslyn_old_wrong_new():
    assert COMPILE['c5_old']['codes'] == ['CS0020'] and not COMPILE['c5_old']['clean']
    assert COMPILE['c5_correct']['clean'] and COMPILE['c5_correct']['exit'] == 0
    assert COMPILE['control']['clean']
    assert COMPILE['b2_wrong']['codes'] == ['CS0020']
    assert {p['mi']: p['expect'] for p in ROSLYN} == {
        'b2_old': 'CS0019', 'b2_wrong': 'CS0020', 'b2_correct': 'clean',
        'c3_ulong_sink_old': 'CS0019', 'c3_ulong_sink_cast': 'clean',
        'c5_old': 'CS0020', 'c5_correct': 'clean'}


def test_source_format_lf_no_bom():
    for p in (ROOT / 'il2cpp/dec/varshift.py', ROOT / 'il2cpp/dec/build.py',
              ROOT / 'tests/r51_C5_pins.json', Path(__file__),
              EVID / 'ab_result.json', EVID / 'census.json',
              EVID / 'native_proof.json', EVID / 'mutation_battery.json',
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
        is_fire = p in FIRE
        # Pins record 1-based line numbers; `diffs` are 0-based indices.
        want_diffs = ([i - 1 for i in p['changed_lines']] if is_fire else [])
        assert diffs == want_diffs, (fid, k, diffs)
        if is_fire:
            for i, want_old, want_new in zip(diffs, p['old_lines'], p['new_lines']):
                assert ob[i].strip() == want_old, (fid, k, i, ob[i])
                assert nb[i].strip() == want_new, (fid, k, i, nb[i])
                assert 'unchecked' not in nb[i] and '((ulong)' in nb[i]
        else:
            assert ob == nb, (fid, k, diffs[:5])


def test_revert_detector_old_spelling_restored():
    p = FIRE[0]
    fresh = _fresh_modules(CAND)
    vs = importlib.import_module('il2cpp.dec.varshift')
    vs.rewrite_variable_count_shifts = lambda dec, m, body: body
    body = _lift_group_current(CAND, p['fixture'], [(p['mi'], p['va'])])[
        (p['mi'], p['va'])]
    for ln in p['old_lines']:
        assert _has(body, ln), (p['mi'], ln)
    for ln in p['new_lines']:
        assert not _has(body, ln), (p['mi'], ln)
    assert fresh is not None
