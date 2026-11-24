"""r29-t1 pins: enum-typed switch case labels at `dec/emit.py::_emit_switch`.

At a native jump-table switch whose C# subject is a bare identifier binding
uniquely to one of THIS MethodDef's own metadata parameters, and whose parameter
type is a closed, non-generic, top-level enum TypeDef with readable member
constants, the emitter must print `case Enum.Member:` (named) or
`case (Enum)N:` (unnamed) instead of `case N:` (hard CS0266 for N != 0).

The product rule is `_EmitMixin._enum_switch_case_labels`, drop-in at the
`out.append('case %d:' ...)` choke of `_emit_switch`.  It reads only the exact
ALLOWED_KEYS of `validation_reports/r29_scout/rule.py`: own parameter metadata,
own decoded native jump table and own lifted body.  No VA / owner / name /
source text / sample constant / majority / candidate order / fixture identity.

REVERT DETECTOR: the module-level import of the new product constant raises
ImportError at collection time on unmodified HEAD (bfc900c), so no test in this
file can pass on a revert.  A monkeypatch test on the real fixtures proves the
call at the emission choke is load bearing: neutralising it restores every
`case N:` line byte-for-byte.

Portable pins use a synthetic MethodDef (fake metadata, real iced instruction
objects) so each gate can be mutated one at a time, plus direct decision-fact
pins machine-checked against the scout rule authority.  The last tests relift
both SHA-pinned real fixtures and check all 12 exact rows (6 fires, 6 controls)
against the frozen A/B SHA pins, including the unnamed case-17 cast.
"""
import ast
import importlib.util
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Mnemonic, OpKind

from il2cpp.dec.emit import (  # revert detector (absent on base HEAD)
    _EmitMixin, _R29_BARE, _R29_UNDER_RANGE,
)
from il2cpp.names import ident_name, safe_ident, sanitize

ROOT = Path(__file__).resolve().parents[1]
EMPTY = object()

# --------------------------------------------------------------------------
# synthetic MethodDef: enum param `mode`, int32 underlying, 4 case values
# --------------------------------------------------------------------------
ENUM_TD, UNDER_TY = 1, 2


def _ty(te, data=0):
    return (data, ((te & 0xff) << 16))


def _mk(**over):
    """Build a fake `self` for the unbound helper plus the case integer tuple."""
    enum_t = _ty(0x11, ENUM_TD)
    types = [None, enum_t, _ty(0x08)]          # enum valuetype, int32 underlying
    etd = NS(is_enum=True, is_valuetype=True, generic_container=-1,
             declaring=-1, element=UNDER_TY)
    m = NS(name='Select', addr=0x180000000, declaring=0, index=0)
    meta = NS(typedefs=[None, etd], fields=[], params=[],
              type_fields=lambda td: [],
              method_params=lambda mm: [NS(name='mode', type=ENUM_TD)])
    il = NS(types=types, meta=meta,
            _type_enum=lambda t: ((t[1] >> 16) & 0xff) if t else 0,
            td_of_ty=lambda t: t[0] if t else None,
            enum_members=lambda i: {0: 'Zero', 1: 'One', 5: 'Five'},
            type_name=lambda t: 'My.Ns.MyEnum')
    jmp = NS(mnemonic=Mnemonic.JMP, op0_kind=OpKind.REGISTER, ip=0x180000040)
    blks = [NS(switch_targets=[1, 2, 3, 4])]
    self = _EmitMixin()
    self.L = NS(il=il, meta=meta, _current_method=m)
    self._flat_insns = [jmp]
    self.entry_ip, self.last_ip = 0x180000000, 0x180000050
    self._jump_table = lambda insns, j, lo, hi: ([1, 2, 3, 4], 'RAX', 0x180001000)
    vals = (0, 1, 2, 5)
    for k, v in over.items():
        if k == 'vals':
            vals = v
        elif k == 'blocks':
            blks = v
        elif k == 'insns':
            self._flat_insns = v
        elif k == 'table':
            self._jump_table = v
    idx = over.get('idx', 'mode')
    return self, idx, vals, blks


def _labels(**over):
    self, idx, vals, blks = _mk(**over)
    return self._enum_switch_case_labels(idx, vals, blks)


FIRE = ['case My.Ns.MyEnum.Zero:', 'case My.Ns.MyEnum.One:',
        'case (My.Ns.MyEnum)2:', 'case My.Ns.MyEnum.Five:']

# --------------------------------------------------------------------------
# 1. portable fire + spelling
# --------------------------------------------------------------------------
def test_fire_named_and_cast_spelling():
    assert _labels() == FIRE


def test_facts_keys_match_scout_allowed_keys():
    """The product reads exactly the scout rule's ALLOWED_KEYS, nothing else."""
    p = ROOT / 'validation_reports' / 'r29_scout' / 'rule.py'
    spec = importlib.util.spec_from_file_location('_r29_scout_rule', p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.spelling_for('My.Ns.MyEnum',
                            (('Zero', 0), ('Five', 5), ('One', 1)), (0, 1, 2, 5)) \
        == [(a, b) for a, b in zip(['case 0:', 'case 1:', 'case 2:', 'case 5:'], FIRE)]
    assert set(mod.ALLOWED_KEYS) == {
        'subject_is_unique_param', 'subject_enum_td_valid',
        'subject_enum_spelling', 'subject_enum_members', 'subject_underlying_te',
        'native_table_unique', 'native_table_count', 'body_switch_count',
        'body_case_values', 'body_subject_is_bare_ident'}
    assert not (set(mod.ALLOWED_KEYS) & set(mod.FORBIDDEN))


# --------------------------------------------------------------------------
# 2. per-gate declines: each returns None (today's byte-identical text)
# --------------------------------------------------------------------------
def test_decline_int_parameter_same_cases():
    """G2: int param with the same cases compiles today; wrong-fire -> CS0266."""
    self, _, vals, blks = _mk()
    self.L.il.types[ENUM_TD] = _ty(0x08, ENUM_TD)
    assert self._enum_switch_case_labels('mode', vals, blks) is None


def test_decline_enum_local_not_param():
    """G1: an enum-typed LOCAL (not a metadata param) is out of scope."""
    assert _labels(idx='t1000') is None
    assert _labels(idx='statModifyType1') is None


def test_decline_int_local_same_cases():
    """G1: int local with the same case integers and 6-entry table declines."""
    assert _labels(idx='num1') is None


def test_decline_non_identifier_subject():
    for idx in ('a + b', 'obj.field', '1x', '', 'a.b', None):
        assert _labels(idx=idx) is None


def test_decline_multiple_switches():
    two = [NS(switch_targets=[1, 2]), NS(switch_targets=[3, 4])]
    assert _labels(blocks=two) is None


def test_decline_native_table_gates():
    # two distinct decoded tables (two `jmp reg` instructions in the extent)
    j2 = NS(mnemonic=Mnemonic.JMP, op0_kind=OpKind.REGISTER, ip=0x180000048)
    def two_tables(insns, j, lo, hi):
        return ([1, 2, 3, 4], 'RAX', 0x180001000) if j == 0 else \
               ([5, 6], 'RAX', 0x180002000)
    self, _, vals, blks = _mk(table=two_tables)
    self._flat_insns = list(self._flat_insns) + [j2]
    assert self._enum_switch_case_labels('mode', vals, blks) is None
    # no decoded table
    assert _labels(table=lambda *a: (None, None, None)) is None
    # entry count != case count
    self, _, vals, blks = _mk()
    self._jump_table = lambda *a: ([1, 2, 3], 'RAX', 0x180001000)
    assert self._enum_switch_case_labels('mode', vals, blks) is None
    # too few entries
    self._jump_table = lambda *a: ([1], 'RAX', 0x180001000)
    assert self._enum_switch_case_labels('mode', (0,), blks) is None


def test_decline_duplicate_and_out_of_range_values():
    assert _labels(vals=(0, 1, 1, 5)) is None      # CS0152
    # int8 underlying: 200 is outside [-128,127] -> CS0221 cast; decline
    self, _, _, blks = _mk()
    etd = self.L.meta.typedefs[ENUM_TD]
    etd.element = UNDER_TY
    self.L.il.types[UNDER_TY] = _ty(0x04)          # ELEMENT_TYPE_I1
    self.L.il.enum_members = lambda i: {0: 'Zero'}
    self._jump_table = lambda *a: ([1, 2], 'RAX', 0x180001000)
    assert self._enum_switch_case_labels('mode', (0, 200), blks) is None


def test_decline_enum_metadata_gates():
    # nested enum (declaring >= 0)
    self, _, vals, blks = _mk()
    self.L.meta.typedefs[ENUM_TD].declaring = 7
    assert self._enum_switch_case_labels('mode', vals, blks) is None
    # generic enum container
    self, _, vals, blks = _mk()
    self.L.meta.typedefs[ENUM_TD].generic_container = 3
    assert self._enum_switch_case_labels('mode', vals, blks) is None
    # not an enum
    self, _, vals, blks = _mk()
    self.L.meta.typedefs[ENUM_TD].is_enum = False
    assert self._enum_switch_case_labels('mode', vals, blks) is None
    # empty member table
    self, _, vals, blks = _mk()
    self.L.il.enum_members = lambda i: {}
    assert self._enum_switch_case_labels('mode', vals, blks) is None
    # unspellable type name
    self, _, vals, blks = _mk()
    self.L.il.type_name = lambda t: 'bad name'
    assert self._enum_switch_case_labels('mode', vals, blks) is None
    # unknown underlying element type
    self, _, vals, blks = _mk()
    self.L.meta.typedefs[ENUM_TD].element = -1
    self.L.meta.type_fields = lambda td: []
    assert self._enum_switch_case_labels('mode', vals, blks) is None


def test_fact_level_byte_identical_control():
    """Change only the 4 enum metadata facts of a fire -> decline; back -> fire."""
    p = ROOT / 'validation_reports' / 'r29_scout' / 'rule.py'
    spec = importlib.util.spec_from_file_location('_r29_scout_rule_fact', p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    pins = json.loads((ROOT / 'validation_reports' / 'r29_scout' / 'pins.json')
                      .read_text(encoding='utf-8'))
    rows = pins['rows']
    fire = next(r for r in rows if r['fire'])
    ctrl = next(r for r in rows if r['mi'] in (8040, 9833))
    # JSON round-trips the scout's tuples to lists; restore them before decide
    def _tupled(f):
        f = dict(f)
        mm = f['subject_enum_members']
        f['subject_enum_members'] = tuple((nm, v) for nm, v in mm) if mm else None
        f['body_case_values'] = tuple(f['body_case_values'])
        return f
    wf, cf = _tupled(fire['facts']), _tupled(ctrl['facts'])
    assert set(wf) == set(mod.ALLOWED_KEYS) == set(cf)
    keys = ('subject_enum_td_valid', 'subject_enum_spelling',
            'subject_enum_members', 'subject_underlying_te')
    swapped = dict(wf)
    for k in keys:
        swapped[k] = cf[k]
    assert mod.decide(swapped) == (False, None)
    back = dict(cf)
    for k in keys:
        back[k] = wf[k]
    assert mod.decide(back)[0] is True
    # the swap touched ONLY those 4 keys: every other fact stays byte-identical
    for name, src, dst in (('swapped', wf, swapped), ('back', cf, back)):
        for k in set(src) - set(keys):
            assert dst[k] == src[k], (name, k)


# --------------------------------------------------------------------------
# 3. AST guard: r19-r28 recoveries and their emission logic untouched
# --------------------------------------------------------------------------
def _at_head(rel):
    return subprocess.check_output(['git', 'show', 'HEAD:' + rel],
                                   cwd=str(ROOT), text=True)


def _emit_funcs(src):
    tree = ast.parse(src)
    cls = next(n for n in tree.body
               if isinstance(n, ast.ClassDef) and n.name == '_EmitMixin')
    return {n.name: ast.dump(n) for n in cls.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_r19_r28_emit_and_recovery_ast_guard():
    """Every earlier emit function is byte-identical AST; only _emit_switch
    gained the additive drop-in and the new helper/constants."""
    rel = 'il2cpp/dec/emit.py'
    base = _emit_funcs(_at_head(rel))
    cur = _emit_funcs((ROOT / rel).read_text(encoding='utf-8'))
    assert set(base).issubset(set(cur))
    for name in base:
        if name == '_emit_switch':
            continue
        assert cur[name] == base[name], 'pre-existing emit function changed: %s' % name
    assert '_enum_switch_case_labels' in cur and '_emit_switch' in cur
    # the sanctioned drop-in still contains the original integer fallback
    src = (ROOT / rel).read_text(encoding='utf-8')
    assert "out.append('case %d:' % (cv + base))" in src


class _StripR31(ast.NodeTransformer):
    """Strip ONLY r31's additive nodes so the inherited whole-file guard keeps
    its meaning: every r19-r28 function/constant is byte-identical AST.

    r31 is a new additive recovery beside r20 (a new helper set/constants in
    leafreturns.py, one import alias and one Assign/If in analyze.py), not an
    edit of any earlier function.  Stripping exactly those nodes keeps this
    guard checking what it always checked.
    """

    def visit_Assign(self, node):
        names = [n.id for t in node.targets for n in ast.walk(t)
                 if isinstance(n, ast.Name)]
        if names and all(n.startswith('_ZRS_') or n == 'struct_default'
                         for n in names):
            return None
        return self.generic_visit(node)

    def visit_If(self, node):
        t = node.test
        if isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) \
                and t.left.id == 'struct_default':
            return None
        return self.generic_visit(node)

    def visit_FunctionDef(self, node):
        if node.name in ('_zrs_decision', '_zrs_zeroes_return_reg',
                         '_zrs_strict_zero_sites', '_zrs_instance_fields',
                         '_zrs_int_conversion',
                         'recover_struct_zero_default_return'):
            return None
        return self.generic_visit(node)

    def visit_ImportFrom(self, node):
        node.names = [a for a in node.names
                      if a.name != 'recover_struct_zero_default_return']
        return node


@pytest.mark.parametrize('rel', [
    'il2cpp/lifter/leafreturns.py',
    'il2cpp/dec/analyze.py',
])
def test_r19_r28_recovery_files_ast_identical(rel):
    strip = _StripR31()
    cur = strip.visit(ast.parse((ROOT / rel).read_text(encoding='utf-8')))
    # HEAD may already contain r31 (suite run at/after the r31 commit); strip
    # it there too so the guard compares r19-r28 code in both arms regardless
    # of the checkout position.
    base = strip.visit(ast.parse(_at_head(rel)))
    assert ast.dump(cur) == ast.dump(base)


# --------------------------------------------------------------------------
# 4. real fixtures: 6 fires + 6 byte-identical controls + revert detector
# --------------------------------------------------------------------------
MAIN = Path(r"E:\desktop\work\LimbusDecompile\il2csharp")
FIXTURES = {
    'unitask': dict(
        meta='fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
        bin='fixtures/unitask/build/GameAssembly.dll',
        hashes=('447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de',
                'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836')),
    'survivors-roguelike-kit': dict(
        meta='fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
        bin='fixtures/survivors-roguelike-kit/build/GameAssembly.dll',
        hashes=('10b2e9ef1fe0783e4a0bac6ebf8ebd1c94a194917e307d67ed78fd7c25094dc0',
                '2a5cf4a8681497d9bd64aebc0bb0343268a212438a3a44344ea2305d7389482a')),
}


def _sha(lines):
    import hashlib
    return hashlib.sha256("\n".join(str(x) for x in lines).encode('utf-8')).hexdigest()


def _fixture_bodies(monkeypatch=None):
    import sys
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load, sha256
    from il2cpp import Lifter, Decompiler
    ready = json.loads((ROOT / 'validation_reports' / 'r29_scout' /
                        'ab_readiness.json').read_text(encoding='utf-8'))
    loaded = {}
    for fid, cfg in FIXTURES.items():
        meta, binary = str(ROOT / cfg['meta']), str(ROOT / cfg['bin'])
        if not (Path(meta).is_file() and Path(binary).is_file()):
            meta, binary = str(MAIN / cfg['meta']), str(MAIN / cfg['bin'])
        if not (Path(meta).is_file() and Path(binary).is_file()):
            pytest.skip('%s fixture is local-only and absent' % fid)
        if sha256(Path(meta)) != cfg['hashes'][0] or sha256(Path(binary)) != cfg['hashes'][1]:
            pytest.skip('%s fixture drift: MI rows are binary-local' % fid)
        loaded[fid] = load(str(ROOT), meta, binary)
    bodies = {}
    for row in ready['base_body_rows']:
        il = loaded[row['fixture']]
        dec = Decompiler(Lifter(il))
        m = il.meta.methods[row['mi']]
        bodies[(row['fixture'], row['mi'])] = dec.lift_method(
            m, il.meta.typedefs[m.declaring])
    return ready, bodies


@pytest.mark.game
def test_fixture_fires_and_controls():
    """Exact 6 fire SHAs (incl unnamed cast) + 6 byte-identical controls."""
    ready, bodies = _fixture_bodies()
    for row in ready['base_body_rows']:
        key = (row['fixture'], row['mi'])
        want = row['expected_body_sha256'] if row['role'] == 'fire' \
            else row['base_body_sha256']
        assert _sha(bodies[key]) == want, \
            '%s %s mi%d' % (row['role'], row['fixture'], row['mi'])
    mi889 = '\n'.join(str(x) for x in
                      [b for (fid, mi), b in bodies.items() if mi == 889][0])
    assert 'case (System.TypeCode)17:' in mi889
    mi308 = '\n'.join(str(x) for x in
                      [b for (fid, mi), b in bodies.items() if mi == 308][0])
    assert 'case System.StringComparison.Ordinal:' in mi308


@pytest.mark.game
def test_revert_detector_neutralising_call_restores_bare_ints(monkeypatch):
    """Genuine revert detector at the real emission choke."""
    ready, before = _fixture_bodies()
    fire = [r for r in ready['base_body_rows'] if r['role'] == 'fire']
    assert any('case RGame.CommonStat.StatModifyType.Add:' in
               '\n'.join(str(x) for x in before[(r['fixture'], r['mi'])])
               for r in fire if r['mi'] == 71131)
    orig = _EmitMixin._enum_switch_case_labels
    monkeypatch.setattr(_EmitMixin, '_enum_switch_case_labels',
                        lambda self, idx, vals, blocks: None)
    try:
        _, reverted = _fixture_bodies()
    finally:
        monkeypatch.setattr(_EmitMixin, '_enum_switch_case_labels', orig)
    row = next(r for r in fire if r['mi'] == 71131)
    key = (row['fixture'], row['mi'])
    assert _sha(reverted[key]) == row['base_body_sha256']
    assert 'case 0:' in '\n'.join(str(x) for x in reverted[key])
