"""r26-t1 pins: one-field value type returned from a `mov EAX,imm32 ; ret` leaf.

The product rule (`recover_mov_imm_struct_return` in
`il2cpp/lifter/leafreturns.py`, wired into `analyze.py::_return_literal_text`)
must fire only when the method's OWN metadata return type is a closed non-enum
non-generic register-returned 4-byte value type with exactly one instance field
and one public closed 1-arg ctor, its own decoded extent is exactly
`mov EAX,imm32 ; ret` byte-for-byte, and its printed literal is that immediate.
It then spells `new <FullReturnTypeName>((<EnumFullName>)imm)` for an enum field
and `new <FullReturnTypeName>(imm)` for an integer field.

REVERT DETECTOR: the module-level import below names the new product symbols.
On unmodified HEAD b4fae34 (and its scout base d20ee3b) those imports raise
ImportError at collection time, so no test in this file can pass on a revert.

Portable pins use a synthetic 2-instruction MethodDef (real iced decoding, fake
metadata) so each gate can be mutated one at a time, plus direct decision-fact
pins that machine-check the exact allowed-evidence key set. A wiring pin calls
`_AnalyzeMixin._return_literal_text`, the real return-emission choke. The last
test is a real-fixture pin (both SHA-pinned fixtures): the 2 fires (including the
enum-field cast) and all 9 byte-identical controls.
"""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder

from il2cpp.expr import Expr
from il2cpp.lifter.leafreturns import (  # revert detector
    recover_mov_imm_struct_return, _mov_imm_struct_decision,
    _MOV_IMM_STRUCT_ALLOWED_KEYS,
)
from il2cpp.dec.analyze import _AnalyzeMixin  # return-emission wiring

VA = 0x180356330
MOV_EAX_8 = bytes.fromhex('b808000000c3')       # W1 enum field, imm 8
MOV_EAX_FFFD = bytes.fromhex('b8fdff0000c3')    # W2 int field, imm 65533
MOV_EAX_1 = bytes.fromhex('b801000000c3')       # controls, imm 1
MOV_EAX_ECX = bytes.fromhex('89c8c3')           # G2: register operand
MOV_EAX_MEM = bytes.fromhex('8b00c3')           # G2: memory operand (r19 shape)
MOV_EAX_8_EXTRA = bytes.fromhex('b80800000090c3')  # G2: 3rd insn
MOV_PREFIX = bytes.fromhex('f3b808000000c3')    # G2: rep prefix
RET_IMM = bytes.fromhex('b808000000c20400')     # G2: ret imm16 / 2nd exit
MOV_AL_8 = bytes.fromhex('b008c3')              # G2: wrong destination lane

# synthetic metadata slots
TY_I4, TY_U2, TY_CHAR, TY_VOID, TY_VAR, TY_I8, TY_CLASS, TY_ENUMREF, TY_RET = range(9)
TD_R, TD_ENUM = 0, 1


def _ty(data, te, byref=0, attrs=0):
    return (data, ((te & 0xff) << 16) | (int(byref) << 29) | (attrs & 0xffff))


def _td(index, name, val=True, enum=False, gc=-1, declaring=-1):
    return NS(index=index, name=name, is_valuetype=val, is_enum=enum,
              generic_container=gc, declaring=declaring, has_cctor=False)


def _case(*, code=MOV_EAX_8, raw=None, text='8', ret_name='Ns.R',
          field_kind='i4', field_name='int', enum_name='Ns.E',
          field_static=False, ctors=((6, 'i4'),), implicits=(),
          ret_is_enum=False, ret_is_vt=True, ret_generic=-1,
          method_generic=-1, sf_size=4, field_size=4, sret=False,
          blocks=1, preds=(), eh=None, rv_same=True, return_reg='RAX',
          unk=False, no_bind=False, kind='int', ret_override=None,
          ret_ty_override=None, type_methods_override=None):
    """Build one synthetic method + tracked state, returning (lift, rv, rty)."""
    types = [None] * 9
    types[TY_I4] = _ty(0, 0x08)
    types[TY_U2] = _ty(1, 0x07)
    types[TY_CHAR] = _ty(2, 0x03)
    types[TY_VOID] = _ty(3, 0x01)
    types[TY_VAR] = _ty(4, 0x13)
    types[TY_I8] = _ty(5, 0x0a)
    types[TY_CLASS] = _ty(6, 0x12)
    types[TY_ENUMREF] = _ty(TD_ENUM, 0x11)
    ret_ty = _ty(TD_R, 0x11)
    types[TY_RET] = ret_ty

    fmap = {'i4': types[TY_I4], 'u2': types[TY_U2], 'char': types[TY_CHAR],
            'var': types[TY_VAR], 'i8': types[TY_I8], 'class': types[TY_CLASS],
            'enum': types[TY_ENUMREF]}
    fty = fmap[field_kind]
    if field_static:
        fty = _ty(fty[0], (fty[1] >> 16) & 0xff, attrs=0x10)
        types.append(fty)

    typedefs = [_td(TD_R, ret_name, val=ret_is_vt, enum=ret_is_enum,
                    gc=ret_generic),
                _td(TD_ENUM, enum_name, val=True, enum=True)]

    field = NS(name='value', type=TY_I4)
    # `field.type` is an index into il.types; make it point at the chosen type.
    ftype_index = next((i for i, t in enumerate(types) if t == fty), TY_I4)
    field.type = ftype_index

    methods = []
    method = NS(name='get_Value', return_type=TY_RET, is_static=True,
                generic_container=method_generic, param_count=0,
                parameter_start=0, declaring=TD_R, addr=VA, index=0,
                flags=0, iflags=0)
    methods.append(method)
    tmethods = []
    for access, pk in ctors:
        pi = {'i4': TY_I4, 'u2': TY_U2, 'char': TY_CHAR, 'enum': TY_ENUMREF}.get(pk, TY_I4)
        cm = NS(name='.ctor', flags=access | 0x1800 | 0x80, iflags=0,
                is_static=False, generic_container=-1, declaring=TD_R,
                param_count=1, parameter_start=len(_case._params),
                return_type=TY_VOID, addr=VA + 0x40, index=len(methods), image=0)
        cm._pk = (pi,)
        methods.append(cm)
        tmethods.append(len(methods) - 1)
    for pk in implicits:
        pi = {'i4': TY_I4, 'u2': TY_U2, 'char': TY_CHAR, 'enum': TY_ENUMREF}.get(pk, TY_I4)
        cm = NS(name='op_Implicit', flags=6 | 0x1800 | 0x80, iflags=0,
                is_static=True, generic_container=-1, declaring=TD_R,
                param_count=1, parameter_start=len(_case._params),
                return_type=TY_RET, addr=VA + 0x80, index=len(methods), image=0)
        cm._pk = (pi,)
        methods.append(cm)
        tmethods.append(len(methods) - 1)

    il = NS(types=types)
    il.meta = NS(typedefs=typedefs, fields=[field], methods=methods,
                 params=[], generic_parameters=[],
                 type_fields=lambda td: [0],
                 type_methods=(type_methods_override or (lambda td: list(tmethods))),
                 method_params=lambda m: [NS(type=p, name='p%d' % i)
                                          for i, p in enumerate(getattr(m, '_pk', ()))])
    il._type_enum = lambda t: (t[1] >> 16) & 0xFF if t else 0
    il._closed_type_key = lambda t: (None if (t is None or (t[1] >> 29) & 1
                                              or ((t[1] >> 16) & 0xff) in (0x13, 0x1e))
                                     else ((t[1] >> 16) & 0xff, t[0], 0))

    names = {types[TY_I4]: 'int', types[TY_U2]: 'ushort', types[TY_CHAR]: 'char',
             types[TY_VOID]: 'void', types[TY_VAR]: 'T', types[TY_I8]: 'long',
             types[TY_CLASS]: 'object', types[TY_ENUMREF]: enum_name,
             ret_ty: ret_name}
    il.type_name = lambda t, depth=0: names.get(t, ret_name)
    il.enum_members = lambda td: None
    il.returns_sret = lambda t: sret

    def sf(t, depth):
        if t == ret_ty:
            return sf_size
        return field_size
    il._sf_field_size = sf
    il.eh_regions = lambda va: eh
    raw_code = raw if raw is not None else code
    data = bytearray(96)
    data[0:len(raw_code)] = raw_code
    il.bin = NS(d=data, va2off=lambda va: 0 if va == VA else None)

    insns = list(Decoder(64, bytes(code), ip=VA))
    block = NS(insns=insns, bid=0, preds=list(preds))
    value = Expr(text, None, kind)
    value._unk, value._no_bind = unk, no_bind
    rv = value if rv_same else Expr(text, None, kind)
    lift = NS(il=il, _current_method=method, out=NS(block=block),
              _blocks=[block] * blocks, _cur_ip=insns[-1].ip,
              regs={'RAX': value}, _return_reg=return_reg,
              _td_of=lambda t: (t[0] if t and ((t[1] >> 16) & 0xFF) in (0x11, 0x12)
                                else None), meta=il.meta)
    rty = ret_override if ret_override is not None else (
        ret_ty_override if ret_ty_override is not None else types[TY_RET])
    return lift, rv, rty


_case._params = []


def _facts(**over):
    """A fire fact dict, each gate independently mutable."""
    f = dict(ret_te=0x11, ret_closed=True, ret_is_vt=True, ret_is_enum=False,
             ret_generic=False, ret_sret=False, ret_sf_size=4, ret_name='Ns.R',
             field_count=1, field_te=0x08, field_size=4, field_closed=True,
             field_is_enum=False, field_name='int',
             ctor_count=1, ctor_public_single=True,
             ctor_param_matches_field=True, implicit_from_imm=False,
             native_shape='mov_eax_imm_ret', imm=8, imm_width=4,
             byte_exact=True, one_block=True, one_exit=True, no_prefix=True,
             no_eh=True, body_literal=8)
    f.update(over)
    return f


# ---- 1. the two fire witnesses, portable ---------------------------------
def test_fire_int_field_portable():
    lift, rv, rty = _case(code=MOV_EAX_FFFD, text='65533',
                          ret_name='Unity.Collections.Unicode.Rune')
    assert recover_mov_imm_struct_return(lift, '65533', rty, rv) == \
        'new Unity.Collections.Unicode.Rune(65533)'


def test_fire_enum_field_portable():
    lift, rv, rty = _case(code=MOV_EAX_8, text='8', field_kind='enum',
                          ctors=((6, 'enum'),),
                          ret_name='Cysharp.Threading.Tasks.YieldAwaitable',
                          field_name='Cysharp.Threading.Tasks.PlayerLoopTiming',
                          enum_name='Cysharp.Threading.Tasks.PlayerLoopTiming')
    assert recover_mov_imm_struct_return(lift, '8', rty, rv) == \
        'new Cysharp.Threading.Tasks.YieldAwaitable((Cysharp.Threading.Tasks.PlayerLoopTiming)8)'


def test_decision_keys_are_exact_allowed_evidence():
    assert set(_facts()) == set(_MOV_IMM_STRUCT_ALLOWED_KEYS)
    assert _mov_imm_struct_decision(_facts()) == (True, 'new Ns.R(8)')
    with pytest.raises(ValueError):
        _mov_imm_struct_decision(_facts(va=VA))  # forbidden evidence key


def test_r19_r25_functions_ast_identical():
    """No r19-r25 function was edited: only additive r26 nodes were added."""
    import ast
    import subprocess

    def top_functions(src):
        return {n.name: ast.dump(n) for n in ast.parse(src).body
                if isinstance(n, ast.FunctionDef)}

    def head(rel):
        return subprocess.check_output(['git', 'show', 'HEAD:' + rel],
                                       cwd=str(ROOT), text=True)

    rel = 'il2cpp/lifter/leafreturns.py'
    cur = top_functions((ROOT / rel).read_text(encoding='utf-8'))
    base = top_functions(head(rel))
    for name in ('recover_leaf_struct_return', 'recover_leaf_struct_zero_return',
                 'recover_forwarding_struct_return', 'recover_zero_field_return',
                 'recover_reference_zero_return', 'recover_char_zero_return',
                 'recover_mov_imm_signed_return', 'recover_unnamed_enum_return',
                 'recover_nan_payload_return', '_copy_constructor',
                 '_nan_payload_decision'):
        assert cur[name] == base[name], 'r19-r25 function %s changed' % name

    def method(src):
        for n in ast.parse(src).body:
            if isinstance(n, ast.ClassDef) and n.name == '_AnalyzeMixin':
                for m in n.body:
                    if isinstance(m, ast.FunctionDef) \
                            and m.name == '_return_literal_text':
                        # strip the additive r26/r27/r28/r31 Assign/If nodes so
                        # the guard's meaning is unchanged: r19-r26 emission
                        # logic stays byte-for-byte identical.
                        additive = {'mov_imm_struct', 'u8_allbits',
                                    'char_mov_imm', 'struct_default'}

                        def is_additive(s):
                            if isinstance(s, ast.Assign):
                                return any(isinstance(t, ast.Name)
                                           and t.id in additive
                                           for t in s.targets)
                            return (isinstance(s, ast.If)
                                    and isinstance(s.test, ast.Compare)
                                    and isinstance(s.test.left, ast.Name)
                                    and s.test.left.id in additive)

                        m.body = [s for s in m.body if not is_additive(s)]
                        return ast.dump(m)
        raise AssertionError('_return_literal_text not found')

    rel2 = 'il2cpp/dec/analyze.py'
    assert method((ROOT / rel2).read_text(encoding='utf-8')) == method(head(rel2))


# ---- 2. per-gate declines (direct decision facts) ------------------------
@pytest.mark.parametrize('over', [
    dict(ret_te=0x08),                    # G1 not a valuetype
    dict(ret_is_vt=False),                # G1
    dict(ret_is_enum=True),               # G1 (r24 family)
    dict(ret_closed=False),               # G1
    dict(ret_generic=True),               # G1
    dict(ret_sret=True),                  # G1
    dict(ret_sf_size=2),                  # G1 (ProfilerCategory)
    dict(ret_sf_size=8),                  # G1
    dict(native_shape='other'),           # G2
    dict(imm_width=8),                    # G2
    dict(byte_exact=False),               # G2
    dict(one_block=False),                # G2
    dict(one_exit=False),                 # G2
    dict(no_prefix=False),                # G2
    dict(no_eh=False),                    # G2
    dict(field_count=0),                  # G3
    dict(field_count=2),                  # G3
    dict(field_size=2),                   # G3 (ProfilerCategory)
    dict(field_closed=False),             # G3
    dict(field_te=0x13),                  # G3 open field (not scalar, not enum)
    dict(ctor_count=3),                   # G4 (FourCC)
    dict(ctor_public_single=False),       # G4 (internal ctor)
    dict(ctor_param_matches_field=False),  # G4
    dict(implicit_from_imm=True),         # G5 (FourCC int->FourCC)
    dict(imm=-1),                         # G6
    dict(imm=True),                       # G6 bool is not an int immediate
    dict(body_literal=9),                 # G6 printed literal != immediate
])
def test_decline_by_gate(over):
    assert _mov_imm_struct_decision(_facts(**over)) == (False, None)


# ---- 3. the two control families, portable -------------------------------
def test_fourcc_control_declines_same_bytes():
    """3 public ctors + implicit int->FourCC: same bytes, name and literal."""
    lift, rv, rty = _case(code=MOV_EAX_8, text='8',
                          ret_name='UnityEngine.InputSystem.Utilities.FourCC',
                          ctors=((6, 'i4'), (6, 'char'), (6, 'char')),
                          implicits=('i4',))
    assert recover_mov_imm_struct_return(lift, '8', rty, rv) is None


def test_profiler_control_declines_same_bytes():
    """2-byte field + internal ctor + implicit: same native bytes."""
    lift, rv, rty = _case(code=MOV_EAX_1, text='1', sf_size=2, field_size=2,
                          field_kind='u2', ctors=((3, 'u2'),),
                          implicits=('i4',),
                          ret_name='Unity.Profiling.ProfilerCategory')
    assert recover_mov_imm_struct_return(lift, '1', rty, rv) is None


# ---- 4. native-shape and provenance declines -----------------------------
@pytest.mark.parametrize('kwargs', [
    dict(code=MOV_EAX_ECX),                       # register operand, not imm
    dict(code=MOV_EAX_MEM),                       # memory operand (r19 shape)
    dict(code=MOV_EAX_8_EXTRA),                   # 3rd instruction
    dict(code=MOV_PREFIX),                        # rep prefix
    dict(code=RET_IMM),                           # ret imm16
    dict(code=MOV_AL_8),                          # wrong destination lane
    dict(raw=MOV_EAX_FFFD, text='8'),             # decoded bytes disagree
    dict(blocks=2),                               # second block/exit
    dict(preds=(0,)),                             # not the entry leaf
    dict(eh=(0, 1)),                              # EH boundary
    dict(return_reg='XMM0'),                      # value not in RAX
    dict(rv_same=False),                          # same text, different Expr
    dict(unk=True),                               # unknown tracked value
    dict(no_bind=True),                           # not the mov's value
    dict(kind='obj'),                             # not a tracked integer
    dict(text='9'),                               # printed literal != immediate
    dict(ret_generic=-1, method_generic=0),       # generic method
    dict(ret_generic=0),                          # generic return typedef
    dict(sret=True),                              # hidden sret buffer
    dict(ret_is_enum=True),                       # enum return (r24 family)
    dict(ret_override=NS()),                      # return tuple != method sig
    dict(field_static=True),                      # no instance field
    dict(field_kind='var'),                       # open field type
    dict(ctors=()),                               # no ctor
    dict(ctors=((3, 'i4'),)),                     # internal ctor
    dict(ctors=((6, 'i4'),), implicits=('i4',)),  # implicit conversion exists
])
def test_decline_metadata_native_provenance(kwargs):
    lift, rv, rty = _case(**kwargs)
    assert recover_mov_imm_struct_return(lift, _case_text(kwargs), rty, rv) is None


def _case_text(kwargs):
    return kwargs.get('text', '8')


# ---- 5. disjointness with r19/r23 ---------------------------------------
def test_r19_memory_operand_shape_declines():
    lift, rv, rty = _case(code=MOV_EAX_MEM)
    assert recover_mov_imm_struct_return(lift, '8', rty, rv) is None


def test_r23_signed_int_return_declines():
    lift, rv, rty = _case(code=MOV_EAX_8, ret_override=None,
                          ret_ty_override=None)
    # swap the return tuple to a plain signed int via rty override
    rty = lift.il.types[TY_I4]
    assert recover_mov_imm_struct_return(lift, '8', rty, rv) is None


# ---- 6. wiring at the real return-emission choke -------------------------
def test_wiring_at_return_emission():
    lift, rv, rty = _case(code=MOV_EAX_FFFD, text='65533',
                          ret_name='Unity.Collections.Unicode.Rune')
    assert _AnalyzeMixin._return_literal_text(None, lift, '65533', rty, rv) == \
        'new Unity.Collections.Unicode.Rune(65533)'
    lift, rv, rty = _case(code=MOV_EAX_8, text='8', field_kind='enum',
                          ctors=((6, 'enum'),),
                          ret_name='Cysharp.Threading.Tasks.YieldAwaitable',
                          enum_name='Cysharp.Threading.Tasks.PlayerLoopTiming')
    assert _AnalyzeMixin._return_literal_text(None, lift, '8', rty, rv) == \
        'new Cysharp.Threading.Tasks.YieldAwaitable((Cysharp.Threading.Tasks.PlayerLoopTiming)8)'
    # controls keep their exact text through the same choke
    lift, rv, rty = _case(code=MOV_EAX_8, text='8', ctors=((6, 'i4'), (6, 'char')),
                          implicits=('i4',))
    assert _AnalyzeMixin._return_literal_text(None, lift, '8', rty, rv) == '8'


def test_wiring_is_load_bearing(monkeypatch):
    """Genuine revert detector: neutralise the new call and the fire reverts."""
    lift, rv, rty = _case(code=MOV_EAX_FFFD, text='65533',
                          ret_name='Unity.Collections.Unicode.Rune')
    assert _AnalyzeMixin._return_literal_text(None, lift, '65533', rty, rv) == \
        'new Unity.Collections.Unicode.Rune(65533)'
    import il2cpp.dec.analyze as az
    monkeypatch.setattr(az, 'recover_mov_imm_struct_return',
                        lambda *a, **k: None)
    assert _AnalyzeMixin._return_literal_text(None, lift, '65533', rty, rv) == \
        '65533'


# ---- 7. real fixtures: 2 fires (incl enum cast) + all 9 controls ---------
META = {
    'unitask': ('447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de',
                'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836',
                'fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                'fixtures/unitask/build/GameAssembly.dll'),
    'survivors': ('10b2e9ef1fe0783e4a0bac6ebf8ebd1c94a194917e307d67ed78fd7c25094dc0',
                  '2a5cf4a8681497d9bd64aebc0bb0343268a212438a3a44344ea2305d7389482a',
                  'fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                  'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}
ROOT = Path(__file__).resolve().parents[1]
# Worktrees carry only tracked files; the licensed game data is local-only in
# the main checkout (the same fallback ab_ready.py uses), never distributed.
MAIN = Path(r"E:\desktop\work\LimbusDecompile\il2csharp")


@pytest.mark.game
def test_fixture_fires_and_nine_controls():
    """Both SHA-pinned fixtures: the 2 fires spell `new R(...)`, 9 unchanged."""
    import sys
    sys.path.insert(0, str(MAIN / 'tools'))
    from corpus_common import load, sha256
    from il2cpp import Lifter, Decompiler

    # MethodDef row indices are binary-local: each fixture lifts only its own.
    per_fixture = {
        'unitask': (20137, 23295),
        'survivors': (66793, 51647, 28763, 28768, 28771, 28774, 28777, 28973, 28982),
    }
    rows = {}
    for fid, (eh, eb, mp, bp) in META.items():
        meta, binary = str(ROOT / mp), str(ROOT / bp)
        if not (Path(meta).is_file() and Path(binary).is_file()):
            meta, binary = str(MAIN / mp), str(MAIN / bp)
        if not (Path(meta).is_file() and Path(binary).is_file()):
            pytest.skip('%s fixture is local-only and absent' % fid)
        if sha256(Path(meta)) != eh or sha256(Path(binary)) != eb:
            pytest.skip('%s fixture drift: MI rows are binary-local' % fid)
        il = load(str(ROOT), meta, binary)
        dec = Decompiler(Lifter(il))

        for mi in per_fixture[fid]:
            m = il.meta.methods[mi]
            rows[mi] = '\n'.join(
                dec.lift_method(m, il.meta.typedefs[m.declaring])).strip()

    # the two fires, exact full-statement equality (catches a doubled return)
    assert rows[20137] == ('return new Cysharp.Threading.Tasks.YieldAwaitable('
                           '(Cysharp.Threading.Tasks.PlayerLoopTiming)8);')
    assert rows[66793] == 'return new Unity.Collections.Unicode.Rune(65533);'
    # all nine byte-identical controls
    for mi, expect in ((23295, 'return 1;'), (51647, 'return 1;'),
                       (28763, 'return 1145852993;'), (28768, 'return 1145259591;'),
                       (28771, 'return 1146242381;'), (28774, 'return 1146245972;'),
                       (28777, 'return 1229800787;'), (28973, 'return 1398030676;'),
                       (28982, 'return 1413830740;')):
        assert rows[mi] == expect, 'control mi%d changed' % mi
