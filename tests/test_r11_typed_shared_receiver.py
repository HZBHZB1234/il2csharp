"""Round 11 / t2: resolve a shared struct getter from a typed array receiver.

Witness (survivors @ main 5461a83, `out/survivors-roguelike-kit/r11_head`):
`SkewTextExample.cs:173` / `WarpTextExample.cs:174` and 10 sibling sites printed
`sub_181d3e710/*shared body, 8 candidates*/((keyframeArray1 + 0x3c))`.
The address has eight MethodDef owners on DISTINCT structs with one identical
native getter (`nop ; movss xmm0,[rcx+4] ; ret`).  `_call` now resolves it only
when all three proven facts agree:

  (a) the receiver base has a live SZARRAY type -> one exact element TypeDef;
  (b) the callee's single float load at native `disp` maps through the r10-t1
      value-type +0x10 rule to metadata `disp+0x10`, and the 0x3c address lands
      on an element boundary of that element's size;
  (c) exactly one closed, parameterless instance MethodDef is owned by that
      element type and owns a float field at that metadata offset.

No source text, candidate order, printed type-name similarity, pinned VA or
owner name is evidence. Every negative case keeps the `sub_` marker byte for
byte. MI rows are binary-local to the survivors fixture @ 5461a83.
"""
import pytest

from il2cpp import Expr, Lifter
from types import SimpleNamespace as NS

# The 12 call sites live in exactly these two async state-machine MoveNext
# bodies; the 13th `181d3e710` occurrence in the tree is the shared stub
# declaration, which this proof never touches.
MI_SKEW_MOVENEXT = 69708      # <WarpText>d__7.MoveNext, VA 0x1803c37a0
MI_WARP_MOVENEXT = 69874      # <WarpText>d__8.MoveNext, VA 0x1803df8f0
GETTER_VA = 0x181d3e710

GETTER_BYTES = '6690f30f104104c3'         # nop ; movss xmm0,[rcx+4] ; ret
FLOAT_TY = (300, 0x800c0001)
KEY_TD, BONE_TD = 1, 2
KEY_TY = (KEY_TD, 0x11 << 16)
KEY_ARR = (0x1000, 0x1d << 16)            # Keyframe[] (fake SZARRAY row)
BONE_ARR = (0x1001, 0x1d << 16)           # BoneWeight[] (fake SZARRAY row)
KEY_CHAIN = {0x10: ('m_Time', 0), 0x14: ('m_Value', 0)}
BONE_CHAIN = {0x10: ('m_Weight0', 0), 0x14: ('m_Weight1', 0)}


def _method(name, owner, generic=False):
    return NS(name=name, declaring=owner, is_static=False, param_count=0,
              generic_container=(0 if generic else -1), return_type=0)


def _fake_lifter(code_hex=GETTER_BYTES, cands=None, recv_text='(base + 0x3c)',
                 elem_ty=KEY_ARR, extra_regs=(), disp=0x3c):
    """Minimal real Lifter instance with fake metadata; no fixture required."""
    cands = [('method', 0), ('method', 1)] if cands is None else cands
    lift = Lifter.__new__(Lifter)
    lift.__dict__['il'] = NS(
        _type_enum=lambda t: (t[1] >> 16) & 0xFF,
        type_from_ptr=lambda p: (
            KEY_TY if p == KEY_ARR[0] else
            (BONE_TD, 0x11 << 16) if p == BONE_ARR[0] else None),
        value_type_size=lambda td: 28 if td == KEY_TD else 32,
        instance_field_chain=lambda td: (
            KEY_CHAIN if td == KEY_TD else
            BONE_CHAIN if td == BONE_TD else {}),
        types=[FLOAT_TY],
    )
    lift.__dict__['meta'] = NS(
        typedefs=[None,
                  NS(is_valuetype=True, generic_container=-1),
                  NS(is_valuetype=True, generic_container=-1)],
        methods=[_method('get_value', KEY_TD),
                 _method('get_weight1', BONE_TD),
                 _method('get_value', BONE_TD)],
    )
    lift.__dict__['bin'] = NS(is_exec_va=lambda va: True,
                              read=lambda va, n: bytes.fromhex(code_hex))
    lift.__dict__['regs'] = {'RAX': Expr('base', elem_ty, 'obj')}
    for reg, ty in extra_regs:
        lift.regs[reg] = Expr('base', ty, 'obj')
    lift.__dict__['_var_types'] = {'base': elem_ty}
    recv = Expr(recv_text, None, 'ptr')
    return lift, cands, [recv]


def _proof(lift, cands, args):
    return lift._shared_typed_array_getter_target(cands, args, GETTER_VA)


# --------------------------------------------------------------------------
# Portable decline-by-default contract (no fixture). Each counterexample is
# a hypothetical wrong owner the fix must NOT invent.
# --------------------------------------------------------------------------

def test_typed_evidence_selects_the_single_owner():
    lift, cands, args = _fake_lifter()
    assert _proof(lift, cands, args) == ('method', 0)
    # Candidate order is metadata registration order, never evidence: reversing
    # it must not change the answer. Rebuild the argument Expr because a
    # successful proof respells the consumed receiver as `base[1]`.
    lift2, cands2, args2 = _fake_lifter()
    assert _proof(lift2, list(reversed(cands2)), args2) == ('method', 0)


def test_untyped_or_source_shaped_receiver_declines():
    """COUNTEREXAMPLE: a name that merely looks source-like is not evidence."""
    for text in ('keyframeArray1 + 0x3c', '(keyframeArray1.value + 0x3c)',
                 '(obj9 + 0x3c)', '*(obj9 + 0x3c)', '&s_30'):
        lift, cands, args = _fake_lifter(recv_text=text)
        assert _proof(lift, cands, args) is None, text


def test_wrong_element_type_or_disagreement_declines():
    """COUNTEREXAMPLE: another struct's array must not borrow this getter.

    The rule is owner-agnostic, not a pinned Keyframe: with a BoneWeight[]
    receiver AND a registered BoneWeight getter, that getter is the answer.
    With only Keyframe getters registered, the same receiver must decline.
    """
    # 0x40 is one 32-byte BoneWeight element past the 0x20 array vector.
    lift, cands, args = _fake_lifter(elem_ty=BONE_ARR,
                                     recv_text='(base + 0x40)')
    assert _proof(lift, cands, args) == ('method', 1)
    lift, cands, args = _fake_lifter(elem_ty=BONE_ARR,
                                     recv_text='(base + 0x40)',
                                     cands=[('method', 0), ('method', 0)])
    assert _proof(lift, cands, args) is None
    # Two live Exprs with the same text but different SZARRAY types: no proof.
    lift, cands, args = _fake_lifter(extra_regs=[('RCX', BONE_ARR)])
    assert _proof(lift, cands, args) is None
    # A non-array typed witness at the same text also blocks the proof.
    lift, cands, args = _fake_lifter(extra_regs=[('RCX', KEY_TY)])
    assert _proof(lift, cands, args) is None


def test_wrong_array_displacement_declines():
    """COUNTEREXAMPLE: 0x3d is not an element boundary for a 28-byte struct."""
    lift, cands, args = _fake_lifter(recv_text='(base + 0x3d)')
    assert _proof(lift, cands, args) is None
    lift, cands, args = _fake_lifter(recv_text='(base + 0x4)')
    assert _proof(lift, cands, args) is None


def test_getter_shape_must_be_one_float_load():
    """COUNTEREXAMPLE: any second load / narrower load / other ABI declines."""
    for code in (
        '6690f30f104104f30f104804c3',  # two loads
        '0fb64104c3',                   # byte load
        'f30f104204c3',                 # [rdx+4]
        'f30f104104',                   # no ret
        '6690f30f10410490c3',           # extra instruction
        'f20f104104c3',                 # double load
    ):
        lift, cands, args = _fake_lifter(code_hex=code)
        assert lift._shared_getter_field_offset(GETTER_VA) is None, code
        assert _proof(lift, cands, args) is None, code
    lift, _, _ = _fake_lifter()
    assert lift._shared_getter_field_offset(GETTER_VA) == 4


def test_field_offset_rule_is_plus_0x10():
    """COUNTEREXAMPLE: a load at +0x24 maps to metadata 0x34, which is no row."""
    lift, cands, args = _fake_lifter(code_hex='f30f104124c3')
    assert lift._shared_getter_field_offset(GETTER_VA) == 0x24
    assert _proof(lift, cands, args) is None


def test_duplicate_or_generic_candidate_declines():
    """COUNTEREXAMPLE: two getters on the SAME owner stay ambiguous.

    A different owner (BoneWeight) is not ambiguity: the typed element rules
    it out. Two MethodDefs on the typed element are, so the marker must stay.
    """
    lift, cands, args = _fake_lifter(
        cands=[('method', 0), ('method', 0)])   # two Keyframe getters
    assert _proof(lift, cands, args) is None
    # A generic spec beside the MethodDef blocks the closed-identity proof.
    lift, cands, args = _fake_lifter(
        cands=[('method', 0), ('generic', 0)])
    assert _proof(lift, cands, args) is None


# --------------------------------------------------------------------------
# Real fixture: all 12 witness sites, plus the same-VA untyped decline.
# --------------------------------------------------------------------------

@pytest.mark.game('survivors-roguelike-kit')
def test_all_witness_sites_resolve(raw_game_decompiler):
    """REVERT DETECTOR: with calls.py reverted these are 12 `sub_` markers."""
    _, dec = raw_game_decompiler
    expected = {
        MI_SKEW_MOVENEXT: [
            'keyframeArray1[1].value',
            'animationCurve3.keys[1].value',
            'keyframeArray2[1].value',
            'animationCurve5.keys[1].value',
            'keyframeArray3[1].value',
            'animationCurve7.keys[1].value',
        ],
        MI_WARP_MOVENEXT: [
            'keyframeArray1[1].value',
            'warpTextExample1.VertexCurve.keys[1].value',
            'keyframeArray2[1].value',
            'warpTextExample1.VertexCurve.keys[1].value',
            'keyframeArray3[1].value',
            'warpTextExample1.VertexCurve.keys[1].value',
        ],
    }
    for mi, fragments in expected.items():
        m = dec.L.il.meta.methods[mi]
        td = dec.L.il.meta.typedefs[m.declaring]
        body = '\n'.join(dec.lift_method(m, td))
        assert 'sub_181d3e710' not in body, mi
        for frag in fragments:
            assert frag in body, (mi, frag)
        # 6 call sites per method. In WarpTextExample, the three property
        # results are also inlined into the following `if (a == b)` by the
        # ordinary post-lift copy propagation, so 9 spellings are expected
        # there; the extra uses are pure field reads with no write between.
        assert ' + 0x3c)).value' not in body  # no raw pointer receiver remains
        # The now-pure field read is also inlined into the following conditions
        # by ordinary copy propagation; the count varies by method, so only
        # require that every proved site is present at least once.


@pytest.mark.game('survivors-roguelike-kit')
def test_real_candidates_decline_without_typed_receiver(raw_game_decompiler):
    """The eight registered owners alone never select one; the marker stays."""
    _, dec = raw_game_decompiler
    lift = dec.L
    cands = lift.il.addr_candidates[GETTER_VA]
    assert len(cands) == 8
    for text in ('(obj9 + 0x3c)', '(keyframeArray1 + 0x3c)'):
        args = [Expr(text, None, 'ptr')]
        assert lift._shared_typed_array_getter_target(cands, args, GETTER_VA) is None
    # The real getter body has the one-load shape; the element evidence is
    # what decides, never the candidate list or the VA.
    assert lift._shared_getter_field_offset(GETTER_VA) == 4
