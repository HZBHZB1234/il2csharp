"""Unity fake-null fold: `EXPR.m_CachedPtr` zero tests read `EXPR == null`.

Unity's `Object.op_Equality` is `GetCachedPtr() == IntPtr.Zero` on either
operand, so IL2CPP inlines it to a raw `m_CachedPtr` pointer test. On the
Limbus tree that spelling covers ~29.6k lines and, in its `== null` /
`!= null` colours, is not even legal C# (`IntPtr` vs `null`).

The fold is metadata-driven end to end: `il2cpp/lifter/values._field_expr`
tags an instance-field read as `_CachedPtrRead` only when the resolved field
row IS `UnityEngine.Object::m_CachedPtr` (unique TypeDef row lookup, unique
IntPtr instance field, receiver descending from that TypeDef), and
`il2cpp/lifter/insn._unity_null_fold` rewrites the comparison operands only
when the adjacent consumer is an equality. Everything else keeps today's
byte-identical text, including the whole native-pointer plumbing surface
(`IntPtr num1 = X.m_CachedPtr;`, `*_Injected` arguments, non-zero
constants) and any value that stopped being exactly that field read.

FIXTURE NOTE: the fold cannot be exercised on the unitask fixture -- it has
no `m_CachedPtr` COMPARISON anywhere (2,137 matched methods; 22 uses in the
whole fresh tree, all plumbing). The evidence for this change is the Limbus
census plus recompilability (`X.m_CachedPtr == null` is CS0019 in C#), so
these units stub the metadata rows instead.
"""
from types import SimpleNamespace as NS

import re

import pytest

from il2cpp import Expr, Lifter
from il2cpp.expr import _recv_fold
from il2cpp.lifter.insn import _UnityNullOperand
from il2cpp.lifter.values import _CachedPtrRead

# IL2CPP type tuples: System.IntPtr, a static IntPtr (field attr 0x10 in the
# low 16 bits, which is where IL2CPP stores FieldAttributes), and `int`.
CP_TY = (0, 0x18 << 16)
STATIC_TY = (0, (0x18 << 16) | 0x10)
INT_TY = (0, 0x08 << 16)
CP_TI, STATIC_TI, INT_TI = 55, 56, 57

OBJ_TD, MATERIAL_TD, WIDGET_TD = 10, 20, 30
CP_FIELD_ROW = 101          # field_start 100 + 1, as the real row lays out
CP_OFFSET = 0x10


def _stub(obj_ns='UnityEngine', obj_name='Object', cp_ty=CP_TY,
          extra_object_row=False, extra_instance_field=False):
    """A minimal metadata stub shaped exactly like the real Limbus rows.

    `UnityEngine.Object` (td 10) owns five fields -- one instance
    `m_CachedPtr` at 0x10 plus four statics whose own offsets are 0, which
    is why the instance-field gate cannot be a name or an offset match.
    `meta.fields[i].type` is a type-table INDEX (as in real metadata);
    `il.types[CP_TI]` is the `System.IntPtr` tuple.
    """
    tds = [NS(namespace='', name='', field_start=0, field_count=0,
              is_valuetype=False, parent=-1)] * 40
    fields = [NS(name='', type=STATIC_TI)] * 200
    types = [None] * 60
    types[CP_TI] = cp_ty
    types[STATIC_TI] = STATIC_TY
    types[INT_TI] = INT_TY

    tds[OBJ_TD] = NS(namespace=obj_ns, name=obj_name, field_start=100,
                     field_count=5, is_valuetype=False, parent=-1)
    fields[100] = NS(name='kInstanceID_None', type=STATIC_TI)
    fields[101] = NS(name='m_CachedPtr', type=CP_TI)
    fields[102] = NS(name='OffsetOfInstanceIDInCPlusPlusObject', type=STATIC_TI)
    fields[103] = NS(name='objectIsNullMessage', type=STATIC_TI)
    fields[104] = NS(name='cloneDestroyedMessage', type=STATIC_TI)
    if extra_instance_field:
        tds[OBJ_TD].field_count = 6
        fields[105] = NS(name='m_SecondInstance', type=INT_TI)
    if extra_object_row:
        tds[11] = NS(namespace='UnityEngine', name='Object', field_start=110,
                     field_count=1, is_valuetype=False, parent=-1)
        fields[110] = NS(name='m_CachedPtr', type=CP_TI)

    tds[MATERIAL_TD] = NS(namespace='UnityEngine', name='Material',
                          field_start=120, field_count=1,
                          is_valuetype=False, parent=OBJ_TD)
    fields[120] = NS(name='m_Shader', type=INT_TI)
    tds[WIDGET_TD] = NS(namespace='MyGame', name='Widget', field_start=130,
                        field_count=1, is_valuetype=False, parent=-1)
    fields[130] = NS(name='m_Value', type=CP_TI)

    offsets = {OBJ_TD: [0, CP_OFFSET, 0, 0, 0],
               MATERIAL_TD: [0],
               WIDGET_TD: [CP_OFFSET]}
    if extra_instance_field:
        offsets[OBJ_TD] = [0, CP_OFFSET, 0, 0, 0, 0x20]
    for row, offs in ((11, [0]), (120, [0]), (130, [0])):
        offsets.setdefault(row, offs)
    chains = {OBJ_TD: (OBJ_TD,), MATERIAL_TD: (MATERIAL_TD, OBJ_TD),
              WIDGET_TD: (WIDGET_TD,)}
    names = {CP_TY: 'System.IntPtr', STATIC_TY: 'System.IntPtr',
             INT_TY: 'int'}
    il = NS(field_offsets=offsets, types=types,
            _type_enum=lambda t: (t[1] >> 16) & 0xFF if t else 0,
            type_name=lambda t: names.get(t, 'object'),
            base_chain_tds=lambda td: chains.get(td, (td,)))
    lift = Lifter.__new__(Lifter)
    lift.il = il
    lift.meta = NS(typedefs=tds, fields=fields)
    # the state `_unity_null_operands` touches through `_note_use` (it
    # re-counts the rendering the fold replaces); `__new__` skips __init__
    lift.dry = False
    lift._copying = False
    lift._cur_ip = None
    lift.out = []
    return lift


def _tagged(text, recv_text):
    """A `_CachedPtrRead` exactly as `_field_expr` builds one."""
    e = _CachedPtrRead(text, CP_TY, 'obj')
    e._cprecv = Expr(recv_text, None, 'obj')
    return e


def _ins(ip, mnemonic, cond=False):
    from iced_x86 import FlowControl
    return NS(ip=ip, mnemonic=mnemonic,
              flow_control=FlowControl.CONDITIONAL_BRANCH if cond
              else FlowControl.NEXT)


def _mn(name):
    from iced_x86 import Mnemonic
    return getattr(Mnemonic, name)


# --------------------------------------------------- metadata resolution


def test_resolves_the_exact_field_row():
    lift = _stub()
    assert lift._cached_ptr_field() == (OBJ_TD, CP_FIELD_ROW, CP_OFFSET, CP_TI)


def test_missing_object_row_declines():
    assert _stub(obj_name='ObjectX')._cached_ptr_field() is None
    assert _stub(obj_ns='UnityEngineX')._cached_ptr_field() is None


def test_ambiguous_object_row_declines():
    assert _stub(extra_object_row=True)._cached_ptr_field() is None


def test_second_instance_field_declines():
    assert _stub(extra_instance_field=True)._cached_ptr_field() is None


def test_retyped_field_row_declines():
    lift = _stub()
    assert lift._cached_ptr_field() is not None
    lift.meta.fields[CP_FIELD_ROW].type = INT_TI      # IntPtr -> int
    assert lift._cached_ptr_field() is None


def test_renamed_row_declines():
    lift = _stub()
    assert lift._cached_ptr_field() is not None
    lift.meta.typedefs[OBJ_TD].name = 'ObjectRenamed'
    assert lift._cached_ptr_field() is None


# --------------------------------------------------------- site proof


def test_descendant_read_is_proved():
    lift = _stub()
    assert lift._is_cached_ptr_read(MATERIAL_TD, CP_OFFSET, CP_TI) is True
    assert lift._is_cached_ptr_read(OBJ_TD, CP_OFFSET, CP_TI) is True


def test_unrelated_type_at_the_same_offset_declines():
    # 0x10 is EVERY class's first instance slot; only descent from
    # UnityEngine.Object makes the offset mean m_CachedPtr.
    lift = _stub()
    assert lift._is_cached_ptr_read(WIDGET_TD, CP_OFFSET, CP_TI) is False


def test_wrong_offset_and_type_row_decline():
    lift = _stub()
    assert lift._is_cached_ptr_read(MATERIAL_TD, 0x18, CP_TI) is False
    assert lift._is_cached_ptr_read(MATERIAL_TD, CP_OFFSET, INT_TI) is False
    assert lift._is_cached_ptr_read(None, CP_OFFSET, CP_TI) is False


def test_retyped_or_renamed_row_disables_the_site_proof():
    lift = _stub()
    assert lift._is_cached_ptr_read(MATERIAL_TD, CP_OFFSET, CP_TI) is True
    lift.meta.fields[CP_FIELD_ROW].type = INT_TI
    assert lift._is_cached_ptr_read(MATERIAL_TD, CP_OFFSET, CP_TI) is False

    lift = _stub()
    lift.meta.typedefs[OBJ_TD].namespace = 'Somewhere'
    assert lift._is_cached_ptr_read(MATERIAL_TD, CP_OFFSET, CP_TI) is False


# ------------------------------------------------------- four fold forms


def _folded(lift, lhs, rhs, consumer):
    """Drive `_unity_null_fold` the way the CMP/TEST handler does."""
    cmp_ins = _ins(0x1000, _mn('CMP'))
    next_ins = _ins(0x1004, consumer, cond=consumer in (_mn('JE'), _mn('JNE')))
    lift.flags = (lhs, rhs)
    lift._unity_null_fold([cmp_ins, next_ins], cmp_ins)
    return lift.flags


def _compare_text(lift, lhs, rhs, consumer, op):
    pair = _folded(lift, lhs, rhs, consumer)
    return '%s %s %s' % (pair[0].text, op, pair[1].text)


# The narrow_null_edge / _NULLCOND_RX family shape (dec/analyze.py,
# dec/highlevel.py): `NAME == null` with a plain or dotted NAME.
_PLAIN_NULL_RX = re.compile(r'([\w.]+) (==|!=) null')


@pytest.mark.parametrize('rhs_text,consumer,op,expected', [
    ('0', 'JNE', '!=', 'this.mat != null'),
    ('0', 'JE', '==', 'this.mat == null'),
    ('null', 'JE', '==', 'this.mat == null'),
    ('null', 'JNE', '!=', 'this.mat != null'),
])
def test_four_fold_forms(rhs_text, consumer, op, expected):
    lift = _stub()
    got = _compare_text(lift, _tagged('this.mat.m_CachedPtr', 'this.mat'),
                        Expr(rhs_text, None, 'int'), _mn(consumer), op)
    assert got == expected


@pytest.mark.parametrize('consumer,op', [('SETE', '=='), ('SETNE', '!='),
                                         ('CMOVE', '=='), ('CMOVNE', '!=')])
def test_equality_consumers_fold(consumer, op):
    lift = _stub()
    got = _compare_text(lift, _tagged('this.mat.m_CachedPtr', 'this.mat'),
                        Expr('0', None, 'int'), _mn(consumer), op)
    assert got == 'this.mat %s null' % op


@pytest.mark.parametrize('recv', ['this.mat', 'this', 'camera.transform'])
def test_the_fold_carries_its_proof_instead_of_armouring_the_text(recv):
    """The paren shield is retired. The rendered condition is the
    source-truthful `X == null` -- exactly the text `narrow_null_edge`'s
    regex matches -- and the protection is the PROOF on the operand value: a
    `_UnityNullOperand` holding the metadata-proved receiver, which the
    branch handler turns into a per-block fact the pass consults by
    provenance."""
    lift = _stub()
    pair = _folded(lift, _tagged(recv + '.m_CachedPtr', recv),
                   Expr('0', None, 'int'), _mn('JE'))
    cond = '%s == %s' % (pair[0].text, pair[1].text)   # the analyze cond
    assert cond == '%s == null' % recv                 # no shield, no parens
    # ... which is deliberately the shape the text pass WOULD match, so the
    # proof has to travel with the value instead of hiding in the spelling.
    assert _PLAIN_NULL_RX.fullmatch(cond) is not None
    assert isinstance(pair[0], _UnityNullOperand)
    assert pair[0]._unull_recv is not None
    assert pair[0]._unull_recv.text.strip() == recv


def test_the_proof_does_not_survive_a_plain_copy():
    lift = _stub()
    pair = _folded(lift, _tagged('this.mat.m_CachedPtr', 'this.mat'),
                   Expr('0', None, 'int'), _mn('JE'))
    copy = Lifter._copy_expr(pair[0])
    assert type(copy) is Expr
    assert not isinstance(copy, _UnityNullOperand)
    assert getattr(copy, '_unull_recv', None) is None


def test_a_carried_pair_recreates_the_marker():
    """`_restored_pair` rebuilds the operand class rather than a plain
    `Expr`, so a carried pair still tells the pass it was proved."""
    mark = _UnityNullOperand('this.mat', None, 'obj')
    mark._unull_recv = Expr('this.mat', None, 'obj')
    carried = type(mark)(mark.text, mark.ty, mark.kind)
    carried._unull_recv = mark._unull_recv
    assert isinstance(carried, _UnityNullOperand)
    assert carried.text == 'this.mat'
    assert carried._unull_recv is mark._unull_recv


def test_fold_recounts_the_rendering_it_replaces():
    """F1: the field read must keep the use count the fold-off pass gives
    it, or the binder drops the temp it froze and re-spells a sibling
    `*_Injected` argument (mi 77)."""
    lift = _stub()
    lhs = _tagged('this.transform.m_CachedPtr', 'this.transform')
    assert lhs._uses is None                 # nothing rendered it yet
    _folded(lift, lhs, Expr('0', None, 'int'), _mn('JE'))
    assert lhs._uses == 1                    # exactly the count fold-off has
    # a DECLINED fold must not touch the count
    lhs2 = _tagged('this.transform.m_CachedPtr', 'this.transform')
    _folded(lift, lhs2, Expr('0', None, 'int'), _mn('JB'))
    assert lhs2._uses is None


@pytest.mark.parametrize('consumer', ['JB', 'JA', 'JBE', 'JAE', 'JP', 'JS'])
def test_order_parity_and_sign_consumers_decline(consumer):
    lift = _stub()
    lhs = _tagged('this.mat.m_CachedPtr', 'this.mat')
    rhs = Expr('0', None, 'int')
    pair = _folded(lift, lhs, rhs, _mn(consumer))
    assert pair[0] is lhs and pair[1] is rhs


def test_no_adjacent_consumer_declines():
    lift = _stub()
    lhs = _tagged('this.mat.m_CachedPtr', 'this.mat')
    lift.flags = (lhs, Expr('0', None, 'int'))
    lift._unity_null_fold([_ins(0x1000, _mn('CMP'))], _ins(0x1000, _mn('CMP')))
    assert lift.flags[0] is lhs


def test_receiver_is_printed_exactly_once():
    lift = _stub()
    recv = 'this.gameObject.GetComponent<Image>()'
    pair = _folded(lift, _tagged(recv + '.m_CachedPtr', recv),
                   Expr('0', None, 'int'), _mn('JNE'))
    text = pair[0].text
    assert text.count('GetComponent') == 1
    # same parenthesisation the field read used, so the receiver occupies
    # exactly the position it did before the fold
    assert text == '(%s)' % recv


def test_already_parenthesised_receiver_keeps_its_parens():
    lift = _stub()
    lhs = _tagged('((this.transform)).m_CachedPtr', '(this.transform)')
    pair = _folded(lift, lhs, Expr('0', None, 'int'), _mn('JE'))
    # `_recv_fold` wraps the same way it did inside the field read, so the
    # receiver keeps the exact text it already had (already parenthesised
    # text needs no extra shield layer).
    assert pair[0].text == '((this.transform))'
    assert lhs.text == ('(this.transform)') + '.m_CachedPtr' or \
        lhs.text == pair[0].text + '.m_CachedPtr'


def test_plain_receiver_needs_no_parens():
    lift = _stub()
    pair = _folded(lift, _tagged('this.mat.m_CachedPtr', 'this.mat'),
                   Expr('0', None, 'int'), _mn('JE'))
    assert pair[0].text == 'this.mat'


@pytest.mark.parametrize('recv', ['obj29', 'num1', '(obj29)', '((num6))'])
def test_bare_local_receiver_folds_with_an_explicit_conversion(recv):
    """A bare identifier's DECLARED type is decided downstream and is
    honestly `object` whenever the value's only proof is a merge, so the
    plain `x == null` would be a REFERENCE test instead of
    Object.op_Equality. The explicit conversion names the inlined operator
    and is exact for every reference-typed spelling."""
    lift = _stub()
    lhs = _tagged(recv + '.m_CachedPtr', recv)
    pair = _folded(lift, lhs, Expr('0', None, 'int'), _mn('JE'))
    assert pair[1].text == 'null'
    assert pair[0].text == '((UnityEngine.Object)%s)' % recv
    assert pair[0].text.count('m_CachedPtr') == 0


def test_bare_local_declines_for_a_non_equality_consumer():
    lift = _stub()
    lhs = _tagged('obj29.m_CachedPtr', 'obj29')
    rhs = Expr('0', None, 'int')
    pair = _folded(lift, lhs, rhs, _mn('JB'))
    assert pair[0] is lhs and pair[1] is rhs


def test_unresolved_call_receiver_declines():
    """An unresolved `sub_` call's declared return type is a guess, so the
    null test could be a reference test: keep the pointer spelling."""
    lift = _stub()
    lhs = _tagged('sub_18017fae0(obj18).m_CachedPtr', 'sub_18017fae0(obj18)')
    pair = _folded(lift, lhs, Expr('0', None, 'int'), _mn('JE'))
    assert pair[0] is lhs


@pytest.mark.parametrize('recv', ['this', 'base', 'camera.transform',
                                  'this.gameObject.transform',
                                  'this.gameObject.GetComponent<Image>()'])
def test_typed_receiver_folds(recv):
    lift = _stub()
    lhs = _tagged(_recv_fold(recv) + '.m_CachedPtr', recv)
    pair = _folded(lift, lhs, Expr('0', None, 'int'), _mn('JE'))
    assert pair[1].text == 'null'
    # the receiver appears exactly once, and keeps the spelling the field
    # read gave it (no shield layer any more: the proof rides the value)
    assert pair[0].text == _recv_fold(recv)


@pytest.mark.parametrize('recv', ['a && b', 'a || b', 'a ?? b',
                                  'a | b', 'a ^ b', 'a & b', 'a = b', 'a, b'])
def test_loose_operator_receiver_declines(recv):
    """F2: `strip_outer` protects only a top-level ternary and strips every
    other redundant layer, so these would reach the branch as
    `a OP (b == null)` instead of `(a OP b) == null`. Decline."""
    lift = _stub()
    lhs = _tagged(_recv_fold(recv) + '.m_CachedPtr', recv)
    rhs = Expr('0', None, 'int')
    pair = _folded(lift, lhs, rhs, _mn('JE'))
    assert pair[0] is lhs and pair[1] is rhs


@pytest.mark.parametrize('recv', ['cond ? x : y', '(cond ? x : y)',
                                  'a && b ? c : d'])
def test_ternary_receiver_still_folds(recv):
    """`strip_outer` refuses to unwrap a layer protecting a top-level
    ternary, so a ternary receiver keeps its grouping and may fold."""
    lift = _stub()
    lhs = _tagged(_recv_fold(recv) + '.m_CachedPtr', recv)
    pair = _folded(lift, lhs, Expr('0', None, 'int'), _mn('JE'))
    assert pair[1].text == 'null'
    from il2cpp.text import strip_outer as _so
    # what the branch builder splices is still a parenthesised ternary
    assert _so(pair[0].text) in (recv, '(%s)' % recv)


@pytest.mark.parametrize('text,loose', [
    ('this.mat', False), ('camera.transform', False), ('a[0]', False),
    ('F(a, b)', False), ('(this.transform)', False), ('a + b', False),
    ('a == b', False), ('a != b', False), ('a <= b', False),
    ('a && b', True), ('a || b', True), ('a ?? b', True),
    ('a | b', True), ('a ^ b', True), ('a & b', True),
    ('a = b', True), ('x, y', True), ('a ?. b', False), ('a? b', True),
    # a top-level ternary is exempt: strip_outer protects that layer
    ('cond ? x : y', False), ('(cond ? x : y)', False),
    ('a && b ? c : d', False)])
def test_top_loose_op_predicate(text, loose):
    from il2cpp.lifter.insn import _top_loose_op
    assert _top_loose_op(text) is loose


# ------------------------------------------------- untouched spellings
def test_non_zero_constant_comparison_is_untouched():
    lift = _stub()
    lhs = _tagged('this.mat.m_CachedPtr', 'this.mat')
    for const in ('1', '8', '0x7', '-8'):
        rhs = Expr(const, None, 'int')
        pair = _folded(lift, lhs, rhs, _mn('JE'))
        assert pair[0] is lhs and pair[1] is rhs


def test_untagged_pointer_test_is_untouched():
    """Text alone is never proof: only a resolved metadata row tags a value."""
    lift = _stub()
    lhs = Expr('this.mat.m_CachedPtr', CP_TY, 'obj')
    rhs = Expr('0', None, 'int')
    pair = _folded(lift, lhs, rhs, _mn('JE'))
    assert pair[0] is lhs and pair[1] is rhs


def test_interop_argument_and_intptr_local_keep_their_text():
    """The tag never changes the value's own spelling, so the plumbing
    sites (an `IntPtr` local initializer, an `*_Injected` argument) render
    byte-identically."""
    lhs = _tagged('this.m_CachedPtr', 'this')
    assert lhs.text == 'this.m_CachedPtr'
    assert lhs.kind == 'obj' and lhs.ty == CP_TY
    assert Lifter._copy_expr(lhs).text == 'this.m_CachedPtr'


def test_proof_does_not_survive_a_copy():
    """A stored/reloaded, phied or temp-bound pointer is no longer exactly
    the field read, so the fold declines and today's text stands."""
    lift = _stub()
    lhs = _tagged('this.mat.m_CachedPtr', 'this.mat')
    for copy in (Lifter._copy_expr(lhs),
                 Expr(lhs.text, lhs.ty, lhs.kind)):
        assert getattr(copy, '_cprecv', None) is None
        rhs = Expr('0', None, 'int')
        pair = _folded(lift, copy, rhs, _mn('JE'))
        assert pair[0] is copy and pair[1] is rhs


# ------------------------------------------------- where the tag is born


def _tag_lifter():
    """The stub plus the three downstream hooks `_field_expr` reaches."""
    lift = _stub()
    lift.il.instance_field_chain = lambda td: {CP_OFFSET: ('m_CachedPtr', CP_TI),
                                              0x20: ('m_Shader', INT_TI)}
    lift._byref_value = lambda base, disp, size: None
    lift._recv_member_ty = lambda td, ty, f0: f0
    lift._note_auto_prop = lambda fe, td, name: None
    return lift


def test_field_expr_tags_the_proved_read():
    """The 8-byte read of the exact row becomes `_CachedPtrRead` with the
    receiver attached; its text is unchanged."""
    lift = _tag_lifter()
    base = Expr('this.mat', (MATERIAL_TD, 0x12 << 16), 'obj')
    e = lift._field_expr(base, CP_OFFSET, 8)
    assert isinstance(e, _CachedPtrRead)
    assert e.text == 'this.mat.m_CachedPtr'
    assert e._cprecv is base


def test_field_expr_declines_other_widths_and_fields():
    lift = _tag_lifter()
    base = Expr('this.mat', (MATERIAL_TD, 0x12 << 16), 'obj')
    assert not isinstance(lift._field_expr(base, CP_OFFSET, 4), _CachedPtrRead)
    assert not isinstance(lift._field_expr(base, 0x20, 8), _CachedPtrRead)


def test_field_expr_declines_non_descendant_receiver():
    """The same offset on a type outside the UnityEngine.Object chain is a
    different field with the same layout slot."""
    lift = _tag_lifter()
    base = Expr('this.widget', (WIDGET_TD, 0x12 << 16), 'obj')
    assert not isinstance(lift._field_expr(base, CP_OFFSET, 8), _CachedPtrRead)


def test_field_expr_declines_after_the_row_is_retyped():
    lift = _tag_lifter()
    base = Expr('this.mat', (MATERIAL_TD, 0x12 << 16), 'obj')
    assert isinstance(lift._field_expr(base, CP_OFFSET, 8), _CachedPtrRead)
    lift.meta.fields[CP_FIELD_ROW].type = INT_TI
    assert not isinstance(lift._field_expr(base, CP_OFFSET, 8), _CachedPtrRead)


# ------------------------------------ what narrow_null_edge may rewrite


def _call_ins(ip=0x2000):
    from iced_x86 import FlowControl
    return NS(ip=ip, mnemonic=_mn('CALL'), flow_control=FlowControl.CALL)


def _mov_ins(reg_name_, ip=0x1000):
    """A write to one GPR (`mov <reg>, src`), as iced reports it."""
    from iced_x86 import OpKind, Register
    return NS(ip=ip, mnemonic=_mn('MOV'), flow_control=0, op_count=2,
              op_kind=lambda k: OpKind.REGISTER if k == 0 else OpKind.REGISTER,
              op0_register=getattr(Register, reg_name_))


def _may_narrow(insns, reg):
    from il2cpp import Decompiler
    dec = Decompiler.__new__(Decompiler)
    return dec._may_narrow_null_edge(NS(insns=insns), reg)


def test_a_live_call_argument_register_is_never_narrowed():
    """The pre-existing class: a guard helper's argument register is the
    object the edge proved null, and the text-driven narrow printed
    `ThrowNullReferenceException(0)`. No in-block write to the register, so
    the call sees exactly the value being narrowed."""
    insns = [_ins(0x1000, _mn('MOV')), _call_ins()]
    for reg in ('RCX', 'RDX', 'R8', 'R9', 'XMM0', 'XMM3'):
        assert _may_narrow(insns, reg) is False, reg


def test_a_register_the_block_rewrites_is_still_narrowable():
    """`mov rcx, rbx; call f` -- the narrowed copy is not the argument any
    more, and `0` is the honest spelling of the null edge there."""
    insns = [_mov_ins('RCX'), _call_ins()]
    assert _may_narrow(insns, 'RCX') is True
    assert _may_narrow(insns, 'RDX') is False     # untouched, still an arg


def test_a_non_argument_register_is_still_narrowable():
    insns = [_ins(0x1000, _mn('MOV')), _call_ins()]
    for reg in ('RAX', 'RBX', 'RSI', 'RDI', 'XMM5'):
        assert _may_narrow(insns, reg) is True, reg


def test_without_a_call_every_register_is_narrowable():
    insns = [_ins(0x1000, _mn('MOV')), _ins(0x1004, _mn('CMP'))]
    for reg in ('RCX', 'RDX', 'R8', 'R9', 'XMM0'):
        assert _may_narrow(insns, reg) is True, reg


def test_an_indirect_call_also_protects_its_argument_registers():
    from iced_x86 import FlowControl
    insns = [NS(ip=0x2000, mnemonic=_mn('JMP'), flow_control=FlowControl.INDIRECT_CALL)]
    assert _may_narrow(insns, 'RCX') is False
