"""r25-t1 pins: all-bits-set R4/R8 returns keep their exact IEEE-754 bits.

The product rule (`recover_nan_payload_return` in
`il2cpp/lifter/leafreturns.py`, wired additively into
`analyze.py::_return_literal_text` BEFORE r23) fires only when the method's
OWN metadata return type is closed R4/R8, its own decoded extent is exactly

    mov dword|qword ptr [rsp+disp], all-ones ;
    movss|movsd xmm0,[rsp+same disp] ; ret

byte-for-byte, and its own lifted body is the width-correct raw literal
(`4294967295` for R4, `-1` for R8). It then emits a fully qualified
`System.BitConverter` bit reinterpretation -- never `float.NaN` /
`double.NaN`, whose canonical payloads are different.

REVERT DETECTORS: (1) the module-level import below names the new product
symbol; on unmodified c5d1096 it raises ImportError at collection time so no
test in this file can pass on a revert. (2) `test_wiring_is_load_bearing`
patches the new call away and proves the old literal comes back. (3) an AST
pin proves every r19-r24 recovery and the earlier part of
`_return_literal_text` are unchanged except for the additive insertion.

Portable pins use a synthetic 3-instruction MethodDef with real iced decoding
and fake metadata, so each gate can be mutated one at a time. The final test
is a real-fixture pin over two hash-verified fixtures (4 fires, 6 controls).
"""
import ast
import hashlib
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder, OpKind

from il2cpp.expr import Expr
from il2cpp.lifter.leafreturns import (  # revert detector
    _NAN_ALLOWED_KEYS, _nan_payload_decision, recover_nan_payload_return,
    recover_mov_imm_signed_return, recover_unnamed_enum_return,
)
from il2cpp.dec.analyze import _AnalyzeMixin  # return-emission wiring

VA = 0x180DDCFC0
ROOT = Path(__file__).resolve().parents[1]
# Worktrees have no fixtures (git-ignored); fall back to the main checkout.
MAIN = Path(r"E:\desktop\work\LimbusDecompile\il2csharp")
FIXTURE_ROOTS = (ROOT, MAIN)

# native encodings: real iced-decoded instruction objects
FIRE_F32 = bytes.fromhex('c7442410fffffffff30f10442410c3')
FIRE_F64 = bytes.fromhex('48c7442410fffffffff20f10442410c3')
REG_F32 = bytes.fromhex('894c2408f30f10442408c3')       # mov [rsp+8],ecx
REG_F64 = bytes.fromhex('48894c2408f20f10442408c3')     # mov [rsp+8],rcx
ONES_F32 = bytes.fromhex('c7442410fffffffff30f10442410c3')
NOT_ONES_F32 = bytes.fromhex('c744241001000000f30f10442410c3')
WRONG_LOAD_F32 = bytes.fromhex('c7442410fffffffff20f10442410c3')  # movsd on a dword slot
WRONG_LOAD_REG = bytes.fromhex('c7442410fffffffff30f104c2410c3')  # xmm1
SLOT_MISMATCH = bytes.fromhex('c7442410fffffffff30f10442408c3')
WRONG_BASE = bytes.fromhex('c74510fffffffff30f10442410c3')        # [rbp+10]
PREFIX_F32 = bytes.fromhex('f3c7442410fffffffff30f10442410c3')
EXTRA_F32 = bytes.fromhex('c7442410ffffffff90f30f10442410c3')
CALL_F32 = bytes.fromhex('e800000000f30f10442410c3')
RET_IMM_F32 = bytes.fromhex('c7442410fffffffff30f10442410c20400')
UINT_RAX = bytes.fromhex('b8ffffffffc3')
ULONG_RAX = bytes.fromhex('48c7c0ffffffffc3')

CORRECT_F32 = 'return System.BitConverter.Int32BitsToSingle(-1);'
CORRECT_F64 = 'return System.BitConverter.Int64BitsToDouble(-1L);'
# leafreturns / `_return_literal_text` hand back only the expression; the
# emitter adds the `return ` and `;`. The full-line spellings above are what
# the generated source (and the scout rule) contains.
EXPR_F32 = CORRECT_F32[7:-1]
EXPR_F64 = CORRECT_F64[7:-1]

# metadata tuple indices used by the synthetic fixture
(T_F32, T_F64, T_U4, T_I4, T_U8, T_CLASS, T_VAR, T_PTR, T_VOID) = range(9)


def _ty(data, te, byref=0):
    return (data, (te << 16) | (int(byref) << 29))


def _case(*, ret=T_F32, code=FIRE_F32, raw=None, text='4294967295',
          kind='bits', return_reg='XMM0', rv_same=True, blocks=1, preds=(),
          eh=None, gc=-1, ret_override=None, tile_text=None, tile_kind=None,
          value_unk=False, value_nobind=False, value_text=None):
    """Build one synthetic method + tracked state, returning (lift, rv, rty)."""
    types = [None] * 9
    types[T_F32] = _ty(0, 0x0C)
    types[T_F64] = _ty(0, 0x0D)
    types[T_U4] = _ty(0, 0x09)
    types[T_I4] = _ty(0, 0x08)
    types[T_U8] = _ty(0, 0x0B)
    types[T_CLASS] = _ty(0, 0x12)
    types[T_VAR] = _ty(0, 0x13)
    types[T_PTR] = _ty(0, 0x0f)
    types[T_VOID] = _ty(0, 0x01)

    typedefs = [NS(index=i, name='T%d' % i, is_valuetype=False, is_enum=False,
                   generic_container=-1, declaring=-1) for i in range(9)]
    method = NS(name='GetAllBitsSet', return_type=ret, is_static=True,
                generic_container=gc, param_count=0, parameter_start=0,
                declaring=0, addr=VA, index=0)
    raw_code = raw if raw is not None else code
    data = bytearray(96)
    data[0:len(raw_code)] = raw_code

    il = NS(types=types)
    il.meta = NS(typedefs=typedefs, methods=[method], params=[],
                 generic_parameters=[], method_params=lambda m: [],
                 type_fields=lambda td: [], type_methods=lambda td: [])
    il._type_enum = lambda t: (t[1] >> 16) & 0xFF if t else 0

    def closed_key(t):
        if not isinstance(t, tuple) or len(t) != 2:
            return None
        te = (t[1] >> 16) & 0xFF
        if te in (0x13, 0x1e) or (t[1] >> 29) & 1:
            return None
        return (t[0], t[1])

    il._closed_type_key = closed_key
    il.type_name = lambda t: 'float' if il._type_enum(t) == 0x0C else 'double'
    il.returns_sret = lambda t: False
    il.eh_regions = lambda va: eh
    il.bin = NS(d=data, va2off=lambda va: 0 if va == VA else None)

    insns = list(Decoder(64, bytes(code), ip=VA))
    block = NS(insns=insns, bid=0, preds=list(preds))
    value = Expr(value_text or text, None, kind)
    value._unk = value_unk
    value._no_bind = value_nobind
    rv = value if rv_same else Expr(text, None, kind)
    regs = {'XMM0': value}
    for key in ('!mem:16:4', '!mem:16:8'):
        regs[key] = Expr(tile_text or text, None, tile_kind or kind)
    lift = NS(il=il, _current_method=method, out=NS(block=block),
              _blocks=[block] * blocks, _cur_ip=insns[-1].ip,
              regs=regs, _return_reg=return_reg, meta=il.meta)
    rty = ret_override if ret_override is not None else il.types[ret]
    return lift, rv, rty


def _f32(**kw):
    kw.setdefault('text', '4294967295')
    return _case(**kw)


def _f64(**kw):
    kw.setdefault('ret', T_F64)
    kw.setdefault('code', FIRE_F64)
    kw.setdefault('text', '-1')
    return _case(**kw)


@pytest.mark.parametrize('build,expect', [
    (_f32, CORRECT_F32),
    (_f64, CORRECT_F64),
])
def test_fire_portable(build, expect):
    lift, rv, rty = build()
    assert recover_nan_payload_return(lift, rv.text, rty, rv) == expect[7:-1]
    # the canonical NaN spellings are explicitly NOT what this rule emits
    assert 'NaN' not in expect and 'BitConverter' in expect


@pytest.mark.parametrize('kwargs', [
    # G1 -- own metadata return is not closed R4/R8
    dict(ret=T_U4),                                   # same imm + same literal, uint/RAX
    dict(ret=T_I4),                                   # same imm, int/RAX
    dict(ret=T_U8),                                   # 64-bit all-ones, ulong/RAX
    dict(ret=T_CLASS),                                # reference return
    dict(ret=T_VAR),                                  # open generic parameter
    dict(ret=T_PTR),                                  # pointer
    dict(ret=T_VOID),                                 # void
    dict(ret=T_F32, ret_override=_ty(0, 0x0D)),       # tuple disagrees with signature
    dict(ret=T_F32, gc=0),                            # open generic method
    dict(ret=T_F32, ret_override=_ty(0, 0x0C, byref=1)),  # byref float
    # G2 -- exact native leaf
    dict(code=REG_F32, text='4294967295'),            # register slot, no immediate
    dict(code=WRONG_LOAD_F32),                        # movsd on the dword slot
    dict(code=WRONG_LOAD_REG),                        # XMM1, not XMM0
    dict(code=SLOT_MISMATCH),                         # store/load slot differ
    dict(code=WRONG_BASE),                            # RBP, not RSP
    dict(code=PREFIX_F32),                            # REP prefix
    dict(code=EXTRA_F32),                             # extra instruction
    dict(code=CALL_F32),                              # call in the extent
    dict(code=RET_IMM_F32),                           # ret imm16 / second exit
    dict(raw=NOT_ONES_F32),                           # bytes disagree with block
    dict(blocks=2),                                   # second exit
    dict(preds=(0,)),                                 # not the entry leaf block
    dict(eh=(0, 1)),                                  # EH boundary
    dict(return_reg='RAX'),                           # float returned in RAX
    # G3/G4 -- immediate must be all-ones and the body must be its spelling
    dict(code=NOT_ONES_F32, text='1'),                # not all-ones
    dict(text='4294967294'),                          # body literal != immediate
    dict(text='-1'),                                  # 32-bit must spell unsigned
    # provenance -- the returned value IS the stored bit pattern
    dict(rv_same=False),                              # same text, different Expr
    dict(kind='int'),                                 # integer, not raw bits
    dict(value_unk=True),                             # unknown seed
    dict(value_nobind=True),                          # not the store's value
    dict(tile_kind='int'),                            # stack tile is not the bits
    dict(tile_text='1'),                              # stack tile text differs
])
def test_decline_by_default(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_nan_payload_return(lift, str(rv.text), rty, rv) is None


def test_same_literal_uint_int_ulong_controls_decline():
    """C1/C2/C3: identical all-ones immediate and printed literal, RAX ABI."""
    f, frv, frty = _f32()
    assert recover_nan_payload_return(f, '4294967295', frty, frv) == EXPR_F32
    for ret, code, text in ((T_U4, UINT_RAX, '4294967295'),
                            (T_I4, UINT_RAX, '-1'),
                            (T_U8, ULONG_RAX, '-1')):
        c, cv, ct = _case(ret=ret, code=code, text=text, kind='int',
                          return_reg='RAX')
        assert recover_nan_payload_return(c, text, ct, cv) is None


def test_register_slot_controls_decline():
    """C4/C5/C6: float/double + stack-slot XMM0 load, but no immediate store."""
    for code, text in ((REG_F32, 'x'), (REG_F64, 'x')):
        c, cv, ct = _case(code=code, text=text, kind='obj')
        assert recover_nan_payload_return(c, text, ct, cv) is None


def test_rule_inputs_are_structurally_restricted():
    assert _NAN_ALLOWED_KEYS == frozenset((
        'ret_te', 'is_byref', 'ret_closed', 'native_shape',
        'imm_bits', 'body_literal'))
    forbidden = {'va', 'owner', 'name', 'method_name', 'source',
                 'sample_constant', 'majority', 'candidate_order',
                 'owner_identity', 'game_text'}
    assert not (forbidden & set(_NAN_ALLOWED_KEYS))
    with pytest.raises(ValueError):
        _nan_payload_decision({'ret_te': 0x0C})

    # exact behavioural twin of the scout's executable rule over a small
    # cross-product of the allowed fact space
    scout = MAIN / 'validation_reports' / 'r25_scout' / 'rule.py'
    if not scout.is_file():
        pytest.skip('scout rule.py is not present in this checkout')
    import importlib.util
    spec = importlib.util.spec_from_file_location('r25_scout_rule', scout)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for te in (None, 0x08, 0x0C, 0x0D):
        for byref in (False, True):
            for closed in (False, True):
                for shape in (None, mod.SHAPE_R4, mod.SHAPE_R8):
                    for imm in (None, 1, 0xFFFFFFFF, (1 << 64) - 1):
                        for body in (None, -1, 1, 4294967295):
                            facts = dict(ret_te=te, is_byref=byref,
                                         ret_closed=closed, native_shape=shape,
                                         imm_bits=imm, body_literal=body)
                            assert _nan_payload_decision(facts) == mod.apply(facts)


def test_wiring_at_return_emission():
    """The rule must be reached from `_return_literal_text`, not merely exist."""
    for build, text, expect in ((_f32, '4294967295', CORRECT_F32),
                                (_f64, '-1', CORRECT_F64)):
        lift, rv, rty = build()
        assert _AnalyzeMixin._return_literal_text(None, lift, text, rty, rv) == expect[7:-1]
    # earlier families and their controls are byte-identical
    for kwargs, text, expected in (
            (dict(ret=T_U4, code=UINT_RAX, text='4294967295', kind='int',
                  return_reg='RAX'), '4294967295', '4294967295'),
            (dict(ret=T_I4, code=UINT_RAX, text='-1', kind='int',
                  return_reg='RAX'), '-1', '-1'),
            (dict(ret=T_U8, code=ULONG_RAX, text='-1', kind='int',
                  return_reg='RAX'), '-1', '-1'),
            (dict(code=REG_F32, text='x', kind='obj'), 'x', 'x'),
            (dict(code=REG_F64, text='x', kind='obj'), 'x', 'x'),
            (dict(code=NOT_ONES_F32, text='1'), '1', '1')):
        lift, rv, rty = _case(**kwargs)
        assert _AnalyzeMixin._return_literal_text(None, lift, text, rty, rv) == expected


@pytest.mark.parametrize('build', [_f32, _f64])
def test_r23_r24_decline_on_the_fire_shape(build):
    """The r25 wire is additive but ordered before r23; r23/r24 must still
    decline the stack-slot + XMM0 fire shape, so no earlier pin can move."""
    lift, rv, rty = build()
    assert recover_mov_imm_signed_return(lift, rv.text, rty, rv) is None
    assert recover_unnamed_enum_return(lift, rv.text, rty, rv) is None
    assert recover_nan_payload_return(lift, rv.text, rty, rv) is not None


def test_wiring_is_load_bearing(monkeypatch):
    """Genuine revert detector: remove the new call and the old literal returns."""
    lift, rv, rty = _f32()
    assert _AnalyzeMixin._return_literal_text(None, lift, '4294967295', rty, rv) == EXPR_F32
    import il2cpp.dec.analyze as az
    monkeypatch.setattr(az, 'recover_nan_payload_return', lambda *a, **k: None)
    assert _AnalyzeMixin._return_literal_text(None, lift, '4294967295', rty, rv) == '4294967295'


class _StripR25(ast.NodeTransformer):
    """Remove ONLY the additive r25 nodes so the rest can be compared to HEAD."""

    def visit_Assign(self, node):
        names = [n.id for t in node.targets for n in ast.walk(t)
                 if isinstance(n, ast.Name)]
        if names and all(n.startswith('_NAN_') or n == 'nan_payload' for n in names):
            return None
        return self.generic_visit(node)

    def visit_If(self, node):
        t = node.test
        if isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) \
                and t.left.id == 'nan_payload':
            return None
        return self.generic_visit(node)

    def visit_FunctionDef(self, node):
        if node.name.startswith('_nan_') or node.name == 'recover_nan_payload_return':
            return None
        return self.generic_visit(node)

    def visit_ImportFrom(self, node):
        node.names = [a for a in node.names
                      if a.name != 'recover_nan_payload_return']
        return node


class _StripR26(_StripR25):
    """Also strip ONLY r26's additive nodes so the r19-r25 AST guard survives.

    r26 is a new additive recovery beside r25, not a change to any earlier
    function: its module constants, its two helpers, its import and its call
    in `_return_literal_text` are the only new nodes. Stripping them keeps
    this guard's meaning -- r19-r25 functions stay byte-for-byte unchanged.
    """

    def visit_Assign(self, node):
        names = [n.id for t in node.targets for n in ast.walk(t)
                 if isinstance(n, ast.Name)]
        if names and all(n.startswith('_MOV_IMM_STRUCT_') or n == 'mov_imm_struct'
                         for n in names):
            return None
        return super().visit_Assign(node)

    def visit_If(self, node):
        t = node.test
        if isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) \
                and t.left.id == 'mov_imm_struct':
            return None
        return super().visit_If(node)

    def visit_FunctionDef(self, node):
        if node.name in ('_mov_imm_struct_decision',
                         'recover_mov_imm_struct_return'):
            return None
        return super().visit_FunctionDef(node)

    def visit_ImportFrom(self, node):
        node.names = [a for a in node.names
                      if a.name != 'recover_mov_imm_struct_return']
        return super().visit_ImportFrom(node)


class _StripR27(_StripR26):
    """Also strip ONLY r27's additive nodes so the r19-r25 AST guard survives.

    r27 is a new additive recovery beside r25/r26, not a change to any earlier
    function: its module constants, its two helpers, its import and its call
    in `_return_literal_text` are the only new nodes. Stripping them keeps this
    guard's meaning -- r19-r25 functions stay byte-for-byte unchanged.
    """

    def visit_Assign(self, node):
        names = [n.id for t in node.targets for n in ast.walk(t)
                 if isinstance(n, ast.Name)]
        if names and all(n.startswith('_U8_') or n == 'u8_allbits'
                         for n in names):
            return None
        return super().visit_Assign(node)

    def visit_If(self, node):
        t = node.test
        if isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) \
                and t.left.id == 'u8_allbits':
            return None
        return super().visit_If(node)

    def visit_FunctionDef(self, node):
        if node.name in ('_u8_allbits_decision',
                         'recover_u8_allbits_return'):
            return None
        return super().visit_FunctionDef(node)

    def visit_ImportFrom(self, node):
        node.names = [a for a in node.names
                      if a.name != 'recover_u8_allbits_return']
        return super().visit_ImportFrom(node)


class _StripR28(_StripR27):
    """Also strip ONLY r28's additive nodes so the r19-r25 AST guard survives.

    r28 is a new additive recovery beside r25/r26/r27: its module constants,
    its three helpers, its import and its call in `_return_literal_text` are the
    only new nodes. Stripping them keeps this guard's meaning -- r19-r25
    functions stay byte-for-byte unchanged.
    """

    def visit_Assign(self, node):
        names = [n.id for t in node.targets for n in ast.walk(t)
                 if isinstance(n, ast.Name)]
        if names and all(n.startswith('_CHAR_') or n == 'char_mov_imm'
                         for n in names):
            return None
        return super().visit_Assign(node)

    def visit_If(self, node):
        t = node.test
        if isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) \
                and t.left.id == 'char_mov_imm':
            return None
        return super().visit_If(node)

    def visit_FunctionDef(self, node):
        if node.name in ('_char_mov_imm_decision', '_char_mov_imm_literal',
                         'recover_char_mov_imm_return'):
            return None
        return super().visit_FunctionDef(node)

    def visit_ImportFrom(self, node):
        node.names = [a for a in node.names
                      if a.name != 'recover_char_mov_imm_return']
        return super().visit_ImportFrom(node)


class _StripR31(_StripR28):
    """Also strip ONLY r31's additive nodes so the r19-r24 AST guard survives.

    r31 is a new additive recovery beside r20: its module constants/helpers,
    its import alias and its single Assign/If in `_return_literal_text` are the
    only new nodes.  Stripping them keeps this guard's meaning -- every r19-r24
    function stays byte-for-byte unchanged.
    """

    def visit_Assign(self, node):
        names = [n.id for t in node.targets for n in ast.walk(t)
                 if isinstance(n, ast.Name)]
        if names and all(n.startswith('_ZRS_') or n == 'struct_default'
                         for n in names):
            return None
        return super().visit_Assign(node)

    def visit_If(self, node):
        t = node.test
        if isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) \
                and t.left.id == 'struct_default':
            return None
        return super().visit_If(node)

    def visit_FunctionDef(self, node):
        if node.name in ('_zrs_decision', '_zrs_zeroes_return_reg',
                         '_zrs_strict_zero_sites', '_zrs_instance_fields',
                         '_zrs_int_conversion',
                         'recover_struct_zero_default_return'):
            return None
        return super().visit_FunctionDef(node)

    def visit_ImportFrom(self, node):
        node.names = [a for a in node.names
                      if a.name != 'recover_struct_zero_default_return']
        return super().visit_ImportFrom(node)


def _at_head(rel, rev='c5d1096'):
    out = subprocess.run(['git', 'show', '%s:%s' % (rev, rel)],
                         cwd=str(MAIN), capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


@pytest.mark.parametrize('rel', [
    'il2cpp/lifter/leafreturns.py',
    'il2cpp/dec/analyze.py',
])
def test_r19_r24_code_ast_identical(rel):
    """Every r19-r24 recovery and the earlier emission logic are untouched."""
    cur = ast.parse((ROOT / rel).read_text(encoding='utf-8'))
    base = ast.parse(_at_head(rel))
    assert ast.dump(_StripR31().visit(cur)) == ast.dump(base)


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
# (fixture, MethodDef row, expected body): 4 fires + 6 controls.
# mi 7796 is the r27 HANDOFF: it was the U8 -1 control here, and r27 now spells
# its own high-bit immediate as `UL`. Its dedicated pin is test_r27_*.
ROWS = [
    ('unitask', 7798, CORRECT_F32),
    ('unitask', 7799, CORRECT_F64),
    ('survivors-roguelike-kit', 9575, CORRECT_F32),
    ('survivors-roguelike-kit', 9576, CORRECT_F64),
    ('unitask', 7794, 'return 4294967295;'),
    ('unitask', 7795, 'return -1;'),
    ('unitask', 7796, 'return 18446744073709551615UL;'),
    ('survivors-roguelike-kit', 42934, 'return x;'),
    ('survivors-roguelike-kit', 42938, 'return x;'),
    ('survivors-roguelike-kit', 42943, 'return x;'),
]


def _find(cfg, key):
    rel = FIXTURES[cfg][key]
    for base in FIXTURE_ROOTS:
        p = base / rel
        if p.is_file():
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            if sha == FIXTURES[cfg]['hashes'][0 if key == 'meta' else 1]:
                return str(p)
    return None


@pytest.mark.game
def test_fixture_witnesses_and_controls():
    """Real hash-verified rows: 4 fires (incl. survivors) + 6 controls."""
    import sys
    loaded = {}
    for fid in FIXTURES:
        meta, binary = _find(fid, 'meta'), _find(fid, 'bin')
        if not (meta and binary):
            pytest.skip('%s fixture is local-only or drifted' % fid)
        loaded[fid] = (meta, binary)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load
    from il2cpp import Lifter, Decompiler

    decs = {}
    for fid, (meta, binary) in loaded.items():
        il = load(str(ROOT), meta, binary)
        decs[fid] = (il, Decompiler(Lifter(il)))

    def body(fid, mi):
        il, dec = decs[fid]
        m = il.meta.methods[mi]
        return '\n'.join(dec.lift_method(m, il.meta.typedefs[m.declaring])).strip()

    for fid, mi, expected in ROWS:
        assert body(fid, mi) == expected, (fid, mi)
