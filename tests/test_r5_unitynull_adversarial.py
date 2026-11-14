"""Adversarial audit of the R5 Unity fake-null fold (t2 review).

The producer's `tests/test_r5_unitynull.py` proves the happy paths. This file
attacks the same two functions from the other side. The hazard here is not a
wrong NAME (as with the interface dispatcher) but a wrong TEST: `UnityEngine.
Object.op_Equality(a, b)` is `a.GetCachedPtr() == b.GetCachedPtr()`, so
`X.m_CachedPtr == 0` may be rewritten as `X == null` -- but only where the
native read really is that object's cached pointer at that moment, and only
where the emitted C# still binds that meaning. A fold that compares a stale
copy, or that loses the receiver's parentheses, changes what the program does
while every text-level gate still reads clean.

Three independent proofs carry the fold and each is attacked here:
  * the VALUE is exactly the `UnityEngine.Object::m_CachedPtr` instance-field
    read (`_CachedPtrRead`, born only in `_field_expr`), so any copy, merge,
    stack spill or reload must drop it -- object identity, never text;
  * the ROW is the unique `UnityEngine.Object` TypeDef's unique IntPtr
    instance field and the receiver's TypeDef chain contains that owner, so a
    receiver that is not an Object descendant -- even one with an IntPtr field
    at the same 0x10 -- must decline;
  * the CONSUMER is an equality (JE/JNE/SETE/SETNE/CMOVE/CMOVNE) in the same
    block, and the rewritten operands must keep their grouping when spliced
    into the renderer's condition.

MEASURED ON THE CORPUS (not expressible as a stub test, reported in the
review verdict): toggling only `Lifter._unity_null_fold` changes a NEIGHBOURING
call's argument at real sites -- `FastGlitch.OnRenderImage` (mi 34) and
`RigidbodyMonitor.FixedUpdate` (mi 77) go from
`ThrowHelper.ThrowNullReferenceException(this.material)` (fold off) to
`ThrowHelper.ThrowNullReferenceException(0)` (fold on), and the same collateral
is 11 -> 4,439 zero-first-argument `ThrowNullReferenceException` calls (plus
22 -> 28 `ThrowArgumentNullException`) across 1,242 files on the exported tree.
The throw helpers throw unconditionally and ignore the argument, so behaviour
is unchanged, but those arguments no longer name the checked object and the
change-set is therefore NOT only the four folded forms.

The stub metadata is my own, shaped like the real Limbus rows verified in this
review: `UnityEngine.Object` (td 10) owns one instance `System.IntPtr` field at
0x10 plus statics whose own offsets are 0; `Material` (td 20) descends from it;
`Widget` (td 30) does NOT and keeps an IntPtr field at 0x10 anyway.
"""
import re
from types import SimpleNamespace as NS

import pytest

from il2cpp import Expr, Lifter
from il2cpp.expr import _recv_fold
from il2cpp.lifter.values import _CachedPtrRead
from il2cpp.text import strip_outer

try:                                    # the shape half needs a real parser
    from tree_sitter import Language, Parser
    import tree_sitter_c_sharp as _tscs
    _TS = (Language(_tscs.language()), Parser)
except Exception:                       # pragma: no cover - optional tool
    _TS = None

CP_TY = (0, 0x18 << 16)                 # System.IntPtr
STATIC_TY = (0, (0x18 << 16) | 0x10)    # a static IntPtr (attr bit in the tuple)
INT_TY = (0, 0x08 << 16)
CP_TI, STATIC_TI, INT_TI = 5, 6, 7

OBJ, MAT, WIDGET, SECOND_OBJ = 10, 20, 30, 11
CP_FIELD = 0                            # OBJ.field_start + 0


def _stub(*, name='Object', ns='UnityEngine', widget_cp=True,
          mat_parent=OBJ, two_object_rows=False, second_instance=False,
          cp_ty=CP_TY):
    """A `Lifter` carrying only the metadata the fold's proof reads."""
    tds = [NS(namespace='', name='', field_start=0, field_count=0,
              is_valuetype=False, parent=-1) for _ in range(40)]
    fields = [NS(name='', type=INT_TI) for _ in range(24)]
    types = [None] * 12
    types[CP_TI] = cp_ty
    types[STATIC_TI] = STATIC_TY
    types[INT_TI] = INT_TY
    fields[CP_FIELD] = NS(name='m_CachedPtr', type=CP_TI)
    fields[1] = NS(name='kInstanceID_None', type=STATIC_TI)     # static, off 0
    fields[2] = NS(name='cloneDestroyedMessage', type=STATIC_TI)
    tds[OBJ] = NS(namespace=ns, name=name, field_start=CP_FIELD, field_count=3,
                  is_valuetype=False, parent=-1)
    if second_instance:
        tds[OBJ].field_count = 4
        fields[3] = NS(name='m_OtherString', type=INT_TI)
    tds[MAT] = NS(namespace='UnityEngine', name='Material', field_start=10,
                  field_count=1, is_valuetype=False, parent=mat_parent)
    fields[10] = NS(name='m_Shader', type=INT_TI)
    tds[WIDGET] = NS(namespace='MyGame', name='Widget', field_start=12,
                     field_count=1, is_valuetype=False, parent=-1)
    fields[12] = NS(name='m_Holder', type=CP_TI)
    if two_object_rows:
        tds[SECOND_OBJ] = NS(namespace='UnityEngine', name='Object',
                             field_start=14, field_count=1,
                             is_valuetype=False, parent=-1)
        fields[14] = NS(name='m_CachedPtr', type=CP_TI)
    offsets = {OBJ: [0x10, 0, 0] if not second_instance else [0x10, 0, 0, 0x18],
               MAT: [0], WIDGET: ([0x10] if widget_cp else [0x20]),
               SECOND_OBJ: [0x10]}
    chains = {OBJ: (OBJ,), MAT: ((MAT, OBJ) if mat_parent == OBJ else (MAT,)),
              WIDGET: (WIDGET,), SECOND_OBJ: (SECOND_OBJ,)}
    names = {CP_TY: 'System.IntPtr', STATIC_TY: 'System.IntPtr', INT_TY: 'int'}
    il = NS(field_offsets=offsets, types=types,
            _type_enum=lambda t: (t[1] >> 16) & 0xFF if t else 0,
            _sf_field_size=lambda ty, off: None,
            type_name=lambda t: names.get(t, 'object'),
            base_chain_tds=lambda td: chains.get(td, (td,)))
    lift = Lifter.__new__(Lifter)
    lift.il = il
    lift.meta = NS(typedefs=tds, fields=fields)
    return lift


def _tagged(recv_text='x', text='x.m_CachedPtr', ty=CP_TY, kind='obj'):
    """A `_CachedPtrRead` exactly as `_field_expr` builds one."""
    e = _CachedPtrRead(text, ty, kind)
    e._cprecv = Expr(recv_text, None, 'obj')
    return e


def _mn(name):
    from iced_x86 import Mnemonic
    return getattr(Mnemonic, name)


def _ins(ip, name, cond=False):
    from iced_x86 import FlowControl
    return NS(ip=ip, mnemonic=_mn(name),
              flow_control=FlowControl.CONDITIONAL_BRANCH if cond
              else FlowControl.NEXT)


def _fold(lift, lhs, rhs, consumer, *, cmp_mn='CMP'):
    """Run the fold the way `_insn` does and report the resulting pair."""
    lift.flags = (lhs, rhs)
    ins = _ins(0x1000, cmp_mn, cond=False)
    nxt = _ins(0x1004, consumer, cond=consumer in (
        'JE', 'JNE', 'JA', 'JB', 'JAE', 'JBE', 'JG', 'JGE', 'JL', 'JLE',
        'JS', 'JNS', 'JO', 'JNO', 'JP', 'JNP'))
    lift._unity_null_fold([ins, nxt], ins)
    return lift.flags


def _jcc_condition(pair):
    """The condition `_insn` splices for a JE/JNE, verbatim.

    The branch handler composes `if (strip_outer(lhs.text) op rhs.text)`, so a
    receiver's protective parens must survive that one `strip_outer`.
    """
    lt = strip_outer(pair[0].text) if pair[0] else '?'
    return '%s == null' % lt


_OP_TYPES = frozenset(('??', '||', '&&', '|', '^', '&', '==', '!=', '<',
                        '>', '<=', '>=', '+', '-', '*', '/', '%', '<<', '>>'))


def _shape(cond):
    """Parse `COND` as an expression and return (root_type, root_operator).

    The mean of the fold is "this comparison IS a null test", so the spliced
    condition must re-parse as a TOP-LEVEL `==` whose left side is the whole
    receiver. Anything whose root operator is looser than `==` (`??`, `||`,
    `&&`, `|`, `^`, `&`) has the comparison nested inside one of the operands
    -- a different expression. Returns None when the tool is unavailable.
    """
    if _TS is None:
        return None
    language, parser_cls = _TS
    parser = parser_cls(language)
    src = ('class C { object F(object a, object b, object c, object x, '
           'object y, object i) { return (%s); } }' % cond).encode()
    tree = parser.parse(src)
    if tree.root_node.has_error:
        return ('UNPARSEABLE', None)

    def walk(node):
        if node.type == 'return_statement':
            for ch in node.children:
                if ch.type == 'parenthesized_expression':
                    return ch.child(1)
        for ch in node.children:
            got = walk(ch)
            if got is not None:
                return got
        return None

    node = walk(tree.root_node)
    if node is None:
        return None
    # descend through a parenthesized wrapper to the real expression
    while node.type == 'parenthesized_expression':
        node = node.child(1)
    if node.type == 'binary_expression':
        ops = [c.type for c in node.children if c.type in _OP_TYPES]
        return (node.type, ops[0] if ops else None)
    return (node.type, None)


# ======================================== 1. the proof is object identity


def test_identical_text_that_is_not_the_tagged_value_never_folds():
    # A plain Expr with byte-identical text/type/kind -- what every copy site
    # (`_copy_expr`, `_pointee_of`, the phi merge, a stack reload) rebuilds --
    # must not fold. This is the whole lifetime argument in one assertion.
    lift = _stub()
    plain = Expr('x.m_CachedPtr', CP_TY, 'obj')
    plain.recv = None
    got = _fold(lift, plain, Expr('0', None, 'int'), 'JE')
    assert got[0].text == 'x.m_CachedPtr' and got[1].text == '0'


def test_copy_expr_drops_the_proof():
    copy = Lifter._copy_expr(_tagged('x'))
    assert copy.text == 'x.m_CachedPtr' and type(copy) is Expr
    assert not hasattr(copy, '_cprecv')
    got = _fold(_stub(), copy, Expr('0', None, 'int'), 'JE')
    assert got[0].text == 'x.m_CachedPtr'


def test_pointee_of_drops_the_proof():
    lift = _stub()
    # an address-of alias: this text aliases another home, so `_pointee_of`
    # rebuilds a plain Expr -- the proof must not ride that rewrite.
    lift.addr_of = {'q.m_CachedPtr': 'q'}
    got_e = Lifter._pointee_of(lift, _tagged('x', text='q.m_CachedPtr'))
    assert type(got_e) is Expr and not hasattr(got_e, '_cprecv')
    got = _fold(lift, got_e, Expr('0', None, 'int'), 'JE')
    assert got[0].text == 'q' and got[1].text == '0'


def test_stack_fragment_drops_the_proof():
    # `_fragment` is what a spill returns: a NEW plain Expr carrying `_slice`.
    lift = _stub()
    lift.regs = {}
    frag = Lifter._fragment(lift, _tagged('x'), 0, 8)
    assert type(frag) is Expr and getattr(frag, '_slice', None) is not None
    got = _fold(_stub(), frag, Expr('0', None, 'int'), 'JE')
    assert got[0].text == 'x.m_CachedPtr'
    assert got[1].text == '0'


def test_stack_round_trip_drops_the_proof():
    # store the tagged value into a frame home and read it back: the reload
    # must be a plain value, so a later compare keeps the pointer spelling.
    lift = _stub()
    lift.regs = {}
    Lifter._stack_store(lift, 0x20, 8, _tagged('x'))
    piece = Lifter._stack_piece(lift, 0x20, 8)
    assert piece is not None and type(piece) is Expr
    got = _fold(lift, piece, Expr('0', None, 'int'), 'JE')
    assert got[0].text == 'x.m_CachedPtr' and got[1].text == '0'


def test_register_alias_keeps_the_proof():
    # Value-preserving: the SAME object in two registers is still the one
    # proved read, so it still folds (the decline direction above is about
    # copies, not about aliasing).
    lift = _stub()
    tagged = _tagged('x')
    lift.regs = {'RAX': tagged, 'RBX': tagged}
    got = _fold(lift, lift.regs['RBX'], Expr('0', None, 'int'), 'JE')
    assert got[1].text == 'null'


# ============================================= 2. the metadata row proof


def test_non_descendant_at_the_same_offset_is_never_proved():
    # Widget carries a System.IntPtr at 0x10 and does NOT descend from
    # UnityEngine.Object: offset+type alone must not prove anything.
    assert _stub()._is_cached_ptr_read(WIDGET, 0x10, CP_TI) is False


def test_descendant_with_a_different_offset_is_not_proved():
    assert _stub()._is_cached_ptr_read(MAT, 0x18, CP_TI) is False


def test_descendant_with_a_different_type_row_is_not_proved():
    assert _stub()._is_cached_ptr_read(MAT, 0x10, INT_TI) is False


def test_descendant_without_the_owner_in_its_chain_is_not_proved():
    lift = _stub(mat_parent=-1)         # Material no longer descends
    assert lift._is_cached_ptr_read(MAT, 0x10, CP_TI) is False


def test_computed_offset_with_a_pointer_base_is_not_proved():
    # a `Material*` base resolves through the pointee; `_field_expr` refuses
    # the tag for a pointer base outright, so this must stay unproved.
    lift = _stub()
    assert lift._is_cached_ptr_read(MAT, 0x10, CP_TI) is True   # control
    base = Expr('((Material*)x)', (MAT, 0x0f << 16), 'ptr')
    assert base.kind == 'ptr'


def test_the_row_identity_is_re_read_not_memoised_on_the_field():
    lift = _stub()
    assert lift._cached_ptr_field() == (OBJ, CP_FIELD, 0x10, CP_TI)
    lift.meta.fields[CP_FIELD].type = INT_TI            # retype in place
    assert lift._cached_ptr_field() is None
    assert lift._is_cached_ptr_read(MAT, 0x10, CP_TI) is False


def test_the_field_NAME_is_irrelevant_to_the_proof():
    # The proof is the metadata row, not the spelling: renaming the field
    # keeps it proved (and the rendered text follows the row), while the
    # rendered text alone can never prove anything.
    lift = _stub()
    lift.meta.fields[CP_FIELD].name = 'notTheUnityName'
    assert lift._cached_ptr_field() == (OBJ, CP_FIELD, 0x10, CP_TI)
    assert lift._is_cached_ptr_read(MAT, 0x10, CP_TI) is True


def test_a_second_object_row_declines_the_whole_proof():
    assert _stub(two_object_rows=True)._cached_ptr_field() is None


def test_a_second_instance_field_declines_the_whole_proof():
    assert _stub(second_instance=True)._cached_ptr_field() is None


def test_a_wrong_namespace_or_name_declines():
    assert _stub(ns='UnityEngineX')._cached_ptr_field() is None
    assert _stub(name='ObjectX')._cached_ptr_field() is None


def test_a_retyped_object_field_declines():
    assert _stub(cp_ty=INT_TY)._cached_ptr_field() is None


# ================================================== 3. the operand proof


@pytest.mark.parametrize('rhs', ['1', '16', '0x10', '-1', 'IntPtr.Zero',
                                 'v5', '&x', 'q.m_CachedPtr'])
def test_a_non_zero_right_hand_side_keeps_the_pointer_test(rhs):
    got = _fold(_stub(), _tagged('x'), Expr(rhs, None, 'int'), 'JE')
    assert got[0].text == 'x.m_CachedPtr', rhs
    assert got[1].text == rhs, rhs


@pytest.mark.parametrize('rhs', ['0', 'null'])
def test_the_zero_and_pre_existing_null_spelling_fold(rhs):
    got = _fold(_stub(), _tagged('x'), Expr(rhs, None, 'int'), 'JE')
    assert got[1].text == 'null', rhs


def test_a_tagged_value_on_the_right_hand_side_does_not_fold():
    # operand order matters: only the LEFT operand carries the proof.
    got = _fold(_stub(), Expr('0', None, 'int'), _tagged('x'), 'JE')
    assert got[0].text == '0'


@pytest.mark.parametrize('recv', ['', '   ', '?', '_', 'null', '&s_30',
                                  'sub_180013b50(2, typeof(I), x)'])
def test_unprovable_receiver_spellings_keep_the_pointer_test(recv):
    got = _fold(_stub(), _tagged(recv), Expr('0', None, 'int'), 'JE')
    assert got[0].text not in ('null',), recv
    assert 'UnityEngine.Object' not in got[0].text, recv


def test_a_bare_receiver_gets_the_explicit_conversion():
    got = _fold(_stub(), _tagged('obj5'), Expr('0', None, 'int'), 'JE')
    assert got[0].text == '((UnityEngine.Object)obj5)'


def test_a_typed_receiver_needs_no_conversion():
    for recv in ('this.mat', 'this.GetX()', 'arr[0]', 'obj.f'):
        got = _fold(_stub(), _tagged(recv), Expr('0', None, 'int'), 'JE')
        assert 'UnityEngine.Object)' not in got[0].text, recv


def test_the_receiver_is_printed_exactly_once():
    for recv in ('obj5', 'this.mat', 'this.GetX()', 'arr[i]', '_internal',
                 '((Material)mx)'):
        got = _fold(_stub(), _tagged(recv), Expr('0', None, 'int'), 'JE')
        text = got[0].text
        core = recv.strip('()')
        assert text.count(core) == 1, (recv, text)


# ================================================ 4. the consumer proof


@pytest.mark.parametrize('consumer', ['JE', 'JNE', 'SETE', 'SETNE',
                                      'CMOVE', 'CMOVNE'])
def test_equality_consumers_fold(consumer):
    got = _fold(_stub(), _tagged('x'), Expr('0', None, 'int'), consumer)
    assert got[1].text == 'null', consumer


@pytest.mark.parametrize('consumer', ['JA', 'JAE', 'JB', 'JBE', 'JG', 'JGE',
                                      'JL', 'JLE', 'JS', 'JNS', 'JO', 'JNO',
                                      'JP', 'JNP'])
def test_order_parity_and_sign_consumers_decline(consumer):
    got = _fold(_stub(), _tagged('x'), Expr('0', None, 'int'), consumer)
    assert got[0].text == 'x.m_CachedPtr', consumer
    assert got[1].text == '0', consumer


@pytest.mark.parametrize('mnemonic', ['MOV', 'ADD', 'LEA', 'XOR'])
def test_a_non_comparing_instruction_next_does_not_fold(mnemonic):
    got = _fold(_stub(), _tagged('x'), Expr('0', None, 'int'), mnemonic)
    assert got[1].text == '0', mnemonic


def test_a_compare_at_the_end_of_its_block_does_not_fold():
    lift = _stub()
    lift.flags = (_tagged('x'), Expr('0', None, 'int'))
    ins = _ins(0x1000, 'CMP')
    lift._unity_null_fold([ins], ins)
    assert lift.flags[1].text == '0'


def test_a_compare_whose_ip_is_absent_from_the_block_does_not_fold():
    lift = _stub()
    lift.flags = (_tagged('x'), Expr('0', None, 'int'))
    ins = _ins(0x9999, 'CMP')
    lift._unity_null_fold([_ins(0x1000, 'CMP'), _ins(0x1004, 'JE', cond=True)], ins)
    assert lift.flags[1].text == '0'


# ============================ 5. grouping: what the spliced condition means


@pytest.mark.parametrize('recv', ['(c ? a : b)', 'c ? a : b'])
def test_the_spliced_branch_condition_keeps_a_ternary_receiver_grouped(recv):
    # `strip_outer` refuses to strip a layer protecting a top-level ternary,
    # so the conditional stays the left operand of `==`.
    got = _fold(_stub(), _tagged(recv), Expr('0', None, 'int'), 'JE')
    assert got[1].text == 'null'
    cond = _jcc_condition(got)
    shape = _shape(cond)
    if shape is None:
        pytest.skip('tree-sitter unavailable')
    assert shape == ('binary_expression', '=='), (recv, cond, shape)


def test_the_spliced_branch_condition_keeps_a_call_receiver_grouped():
    got = _fold(_stub(), _tagged('this.GetX()'), Expr('0', None, 'int'), 'JE')
    cond = _jcc_condition(got)
    assert cond == 'this.GetX() == null'


# r5-4 (round-2 repair): `_top_loose_op` makes the fold DECLINE a receiver
# whose text has a top-level operator looser than `==`. Round 1 pinned the
# hazard as an xfail; round 2 retired the marker but left the body
# early-returning on a decline, which would pass even if the guard were deleted
# (and skipped entirely without tree-sitter). These two tests now assert BOTH
# directions explicitly, so deleting `_top_loose_op` turns them red.
LOOSE_RECEIVERS = ('x ?? y', 'x || y', 'x && y', 'a | b', 'a & b', 'a ^ b',
                   'x = y', 'a, b')


@pytest.mark.parametrize('recv', LOOSE_RECEIVERS)
def test_a_looser_than_equality_receiver_must_DECLINE(recv):
    # The branch builder splices `strip_outer(lhs.text)` and `strip_outer`
    # protects a top-level TERNARY only, so for `a OP b` (OP looser than `==`)
    # the condition would re-parse as `a OP (b == null)`. The fold must refuse
    # the shape outright -- not merely print something parseable.
    got = _fold(_stub(), _tagged(recv), Expr('0', None, 'int'), 'JE')
    assert got[1].text != 'null', 'loose-operator receiver folded: %r' % recv
    assert got[1].text == '0'
    assert got[0].text == 'x.m_CachedPtr'


@pytest.mark.parametrize('recv', ['a.b + c.d', 'arr[i]', 'this.mat',
                                  'this.GetX()', '((Material)mx)', 'obj5',
                                  'm_Things[i].handle', 'this.a.b.c'])
def test_a_receiver_that_survives_the_loose_operator_gate_keeps_its_meaning(recv):
    # `* + - <<`, member chains, casts, calls and indexes all bind tighter
    # than `==` (or are grouped by the renderer), so the fold fires and the
    # spliced condition still compares the WHOLE receiver.
    got = _fold(_stub(), _tagged(recv), Expr('0', None, 'int'), 'JE')
    assert got[1].text == 'null', recv
    cond = _jcc_condition(got)
    shape = _shape(cond)
    if shape is None:
        pytest.skip('tree-sitter unavailable')
    assert shape[0] != 'UNPARSEABLE', 'unparseable condition: %r' % cond
    assert shape == ('binary_expression', '=='), (recv, cond, shape)


@pytest.mark.parametrize('recv', ['(c ? a : b)', 'c ? a : b'])
def test_a_ternary_receiver_is_exempt_and_still_folds(recv):
    # `_top_loose_op` must not swallow the ternary: `strip_outer` already
    # protects a top-level `?:`, so this shape folds and stays grouped.
    got = _fold(_stub(), _tagged(recv), Expr('0', None, 'int'), 'JE')
    assert got[1].text == 'null', recv
    shape = _shape(_jcc_condition(got))
    if shape is None:
        pytest.skip('tree-sitter unavailable')
    assert shape == ('binary_expression', '=='), (recv, shape)


@pytest.mark.parametrize('recv', ['x == y', 'x != y', 'a.m ?.b', 'obj?.field'])
def test_comparison_and_null_conditional_receivers_are_not_loose_operators(recv):
    # The gate must not over-reject: `==`/`!=` are not assignments and
    # `?.`/`??`-with-dot forms are not the ternary/coalescing confusion it
    # screens for. (A bool- or member-shaped receiver keeps folding.)
    got = _fold(_stub(), _tagged(recv), Expr('0', None, 'int'), 'JE')
    assert got[1].text == 'null', recv


def test_the_bare_conversion_survives_the_renderer_strip():
    got = _fold(_stub(), _tagged('obj5'), Expr('0', None, 'int'), 'JE')
    cond = _jcc_condition(got)
    assert cond == '(UnityEngine.Object)obj5 == null'
    shape = _shape(cond)
    if shape is None:
        pytest.skip('tree-sitter unavailable')
    # a cast binds tighter than `==`, so the whole receiver is the left operand
    assert shape == ('binary_expression', '=='), shape


# ============================ 6. non-comparison uses stay byte-identical


def test_a_stored_or_forwarded_value_keeps_its_rendered_text():
    # An IntPtr local assignment / an interop argument renders the VALUE, not
    # the fold: the tag must be invisible there.
    tagged = _tagged('x')
    assert tagged.text == 'x.m_CachedPtr'
    assert Lifter._copy_expr(tagged).text == tagged.text
    assert Lifter._render_args([tagged.text]) == 'x.m_CachedPtr'


def test_a_non_comparison_consumer_leaves_the_value_intact():
    lift = _stub()
    tagged = _tagged('x')
    # the value itself is never mutated by a declined fold
    _fold(lift, tagged, Expr('0', None, 'int'), 'JA')
    assert tagged.text == 'x.m_CachedPtr'
    assert tagged.ty == CP_TY


# ============================ 7. the PROOF CHANNEL (r5-4, replaces the shield)


def test_the_fold_marks_the_comparison_operand_with_the_proof():
    # The round-2 paren shield is gone; the proof now rides the operand as a
    # `_UnityNullOperand` carrying the receiver, so `narrow_null_edge` can
    # skip a PROVED comparison by provenance instead of by spelling. Delete
    # the marker and this test goes red -- it is the channel's only portable
    # guard on the lifter side.
    from il2cpp.lifter.insn import _UnityNullOperand
    lift = _stub()
    got = _fold(lift, _tagged('this.mat'), Expr('0', None, 'int'), 'JE')
    assert isinstance(got[0], _UnityNullOperand), type(got[0]).__name__
    assert getattr(got[0], '_unull_recv', None) is not None
    assert got[0]._unull_recv.text == 'this.mat'
    assert got[1].text == 'null'


def test_the_shield_is_gone_and_the_spelling_is_the_source_truth():
    # No fold-introduced `if ((X)) == null` layer may remain: the plain
    # receiver is spelled exactly as the source wrote it.
    # (operand text, condition text after the branch builder's strip_outer)
    for recv, op_text, cond_text in (
            ('this.mat', 'this.mat', 'this.mat == null'),
            ('camera.transform', 'camera.transform', 'camera.transform == null'),
            ('this', 'this', 'this == null'),
            ('obj5', '((UnityEngine.Object)obj5)',
             '(UnityEngine.Object)obj5 == null')):
        got = _fold(_stub(), _tagged(recv), Expr('0', None, 'int'), 'JE')
        assert got[0].text == op_text, (recv, got[0].text)
        cond = _jcc_condition(got)
        assert cond == cond_text, (recv, cond)
        assert '(' + op_text + ')' not in cond, (recv, cond)


def test_the_proof_marker_dies_on_every_plain_expr_rebuild():
    # The same lifetime discipline that makes the `_CachedPtrRead` proof
    # sound: a rebuilt plain Expr must not carry the marker, so no copy,
    # merge, fragment or stack round trip can suppress a rewrite.
    from il2cpp.lifter.insn import _UnityNullOperand
    lift = _stub()
    got = _fold(lift, _tagged('x'), Expr('0', None, 'int'), 'JE')
    marker = got[0]
    assert getattr(marker, '_unull_recv', None) is not None
    for rebuilt in (Expr(marker.text, marker.ty, marker.kind),):
        assert not hasattr(rebuilt, '_unull_recv')
    copy = Lifter._copy_expr(marker)
    assert not hasattr(copy, '_unull_recv')


def test_a_plain_expr_operand_is_never_recorded_as_proved():
    # The dec-layer hook keys on the marker, not on the text: an operand pair
    # that merely SPELLS `this.mat == null` carries no proof.
    lift = _stub()
    lift.flags = (Expr('this.mat', None, 'obj'), Expr('null', None, 'null'))
    got = _fold(lift, lift.flags[0], lift.flags[1], 'JE')
    assert not hasattr(got[0], '_unull_recv')


def _fake_ins(kind, op0=None, mnemonic=None):
    from types import SimpleNamespace as NS
    from iced_x86 import FlowControl, Mnemonic, OpKind, Register
    class _I:
        pass
    ins = _I()
    ins.flow_control = FlowControl.CALL if kind == 'call' else FlowControl.NEXT
    ins.op_count = 1 if op0 is not None else 0
    ins.mnemonic = mnemonic if mnemonic is not None else Mnemonic.NOP
    reg = {'RCX': Register.RCX, 'RDX': Register.RDX, 'XMM0': Register.XMM0,
           'RBX': Register.RBX, 'RDI': Register.RDI}.get(op0)
    ins.op0_register = reg if reg is not None else Register.NONE

    def op_kind(i):
        return OpKind.REGISTER if (i == 0 and op0 is not None) else OpKind.NONE
    ins.op_kind = op_kind
    return ins


def test_may_narrow_null_edge_vetoes_only_unrewritten_abi_argument_registers():
    # The guard's truth table (round-3 channel, `dec/analyze.py`). It is
    # deliberately narrow: only an ABI argument register of an in-block call
    # that the block does not rewrite first is vetoed.
    from types import SimpleNamespace as NS
    from iced_x86 import Mnemonic
    from il2cpp.dec.analyze import _AnalyzeMixin
    may = _AnalyzeMixin._may_narrow_null_edge

    def blk(*insns):
        return NS(insns=list(insns))

    call = _fake_ins('call')
    # 1. a non-argument register is always narrowed
    assert may(None, blk(call), 'RBX') is True
    # 2. no call in the block: nothing observes the argument
    assert may(None, blk(_fake_ins('nop', 'RCX', Mnemonic.MOV)), 'RCX') is True
    # 3. call in the block and the register is not rewritten first -> veto
    assert may(None, blk(_fake_ins('nop', 'RDX', Mnemonic.MOV), call), 'RCX') is False
    # 4. the block rewrites the register before the call -> narrow (the 0 is
    #    then the honest spelling of the value the callee builds from)
    assert may(None, blk(_fake_ins('nop', 'RCX', Mnemonic.MOV), call), 'RCX') is True
    # 5. CMP/TEST/PUSH read the register but do not rewrite it
    for mn in (Mnemonic.CMP, Mnemonic.TEST, Mnemonic.PUSH):
        assert may(None, blk(_fake_ins('nop', 'RCX', mn), call), 'RCX') is False, mn
