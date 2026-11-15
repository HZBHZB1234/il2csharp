"""r7-1 delegate invocation through the object's own `invoke_impl` slot.

IL2CPP compiles a delegate invocation into an indirect call through the
delegate OBJECT's own invocation-entry field, with the runtime plumbing
spliced into the argument registers:

    mov rax,[rcx+18h]        ; rax = d   (delegate field / parameter / local)
    mov r8,[rax+28h]         ; plumbing: MethodInfo*  (field `method`)
    mov rdx,[rcx+20h]        ; real argument 0
    mov rcx,[rax+40h]        ; plumbing: invoke data (field `method_code`)
    call qword ptr [rax+18h] ; d.invoke_impl

Before this proof the site printed
`((byte*)d + 0x18)[0]()(d.method_code, a, d.method)`; after it the same site
prints `d.Invoke(a)` -- the same member C# writes, and the same one a direct
`recv.Invoke(...)` call for a same-method-constructed delegate already used.

Ground truth for the four proofs (unitask fixture, `System.Action` td=105):

    +0x18 invoke_impl   (the called cell -- located through
                         `instance_field_chain`, never a hardcoded 0x18)
    +0x28 method        (the trailing hidden MethodInfo*)
    +0x40 method_code   (the leading invoke data)

and the delegate TypeDef declares exactly one non-static `Invoke` row
(`Action`: `Invoke` pc=0; `Action<T>`: `Invoke` pc=1). Every one of the four
proofs is independently necessary, and each decline keeps today's output:

(a) RECEIVER: a closed class type (plain, or a GENERICINST whose every class
    argument already closes) whose TypeDef is not a value type / interface
    and whose base chain reaches `System.MulticastDelegate`, spelled as a
    value expression with no call provenance (so `Delegate.Combine(...)`
    results decline, and so do `_unk` entry seeds and untracked `object`s).
(b) SLOT: the called cell is that type's `invoke_impl` field, and the type
    declares exactly ONE non-static `Invoke` row.
(c) ARGUMENT ALIGNMENT: `method_code` first, `method` last, exactly the
    declared parameter list in between, no live XMM tail, no bound temp.
(d) ARITY: `len(args) == param_count + 2` exactly -- the list is never
    trimmed to fit and a trailing `0` the proof did not account for stays.

Hard refusals: the delegate class family's own bodies (`Action.Invoke`,
`Delegate.Combine`, `BeginInvoke`/`EndInvoke` are rows of that family, so
they never fold -- folding them would print a self-call), open generics,
value-type/interface/array receivers, and every indirect call whose cell is
not the receiver's own invocation entry.
"""
from types import SimpleNamespace as NS

import pytest

from il2cpp import Expr, Lifter

# IL2CPP type tuples: (TypeDef/generic index, packed word); the enum lives at
# bit 16, byref at bit 29.
VOID_TY = (0, 0x01 << 16)
INT_TY = (0, 0x08 << 16)
OBJECT_TY = (0, 0x1b << 16)

ACTION_TD = 105          # System.Action
ACTION_G_TD = 106        # System.Action`1
MULTICAST_TD = 377
DELEGATE_TD = 356
OBJECT_TD = 379
STRING_TD = 60

ACTION_TY = (ACTION_TD, 0x12 << 16)
ACTION_G_TY = (ACTION_G_TD, 0x15 << 16)     # closed genericinst
RECV_TY = (ACTION_TD, 0x12 << 16)

INVOKE_ACTION = 619     # System.Action.Invoke, pc=0
INVOKE_ACTION_G = 621   # System.Action`1.Invoke, pc=1
CTOR_ACTION = 618

# the real limbus/unitask delegate layout, read from metadata
FIELD_LAYOUT = {
    0x10: ('method_ptr', 0),
    0x18: ('invoke_impl', 0),
    0x20: ('m_target', 0),
    0x28: ('method', 0),
    0x30: ('delegate_trampoline', 0),
    0x38: ('extra_arg', 0),
    0x40: ('method_code', 0),
    0x48: ('interp_method', 0),
    0x50: ('interp_invoke_impl', 0),
    0x58: ('method_info', 0),
    0x60: ('original_method_info', 0),
    0x68: ('data', 0),
    0x70: ('method_is_virtual', 0),
    0x78: ('delegates', 0),
}

CURRENT_MI = 900          # the "body being lifted" row (a normal caller)


def _row(index, name, ret_ti, params, declaring, static=False, gc=-1):
    return NS(index=index, name=name, return_type=ret_ti, param_count=len(params),
              is_static=static, declaring=declaring, generic_container=gc,
              _params=[NS(name='p%d' % i, type=t) for i, t in enumerate(params)])


def _stub(*, recv_ty=RECV_TY, current_declaring=STRING_TD, layout=None,
          invoke_rows=1, chain=None, sret=()):
    """A `Lifter` carrying only what the delegate proof reads."""
    types = [VOID_TY, INT_TY, OBJECT_TY, ACTION_TY, ACTION_G_TY,
             (MULTICAST_TD, 0x12 << 16), (DELEGATE_TD, 0x12 << 16),
             (OBJECT_TD, 0x12 << 16)]
    world = [NS(index=i, name='', return_type=0, param_count=0, is_static=False,
                declaring=0, generic_container=-1, _params=[])
             for i in range(1000)]
    world[INVOKE_ACTION] = _row(INVOKE_ACTION, 'Invoke', 0, [], ACTION_TD)
    world[INVOKE_ACTION_G] = _row(INVOKE_ACTION_G, 'Invoke', 0, [2], ACTION_G_TD)
    world[CTOR_ACTION] = _row(CTOR_ACTION, '.ctor', 0, [2, 2], ACTION_TD)
    if invoke_rows > 1:
        world[INVOKE_ACTION + 1] = _row(INVOKE_ACTION + 1, 'Invoke', 0, [2], ACTION_TD)
    world[CURRENT_MI] = _row(CURRENT_MI, 'MoveNext', 0, [], current_declaring)

    def _mk_td(index, ns, name, flags, ms, mc, parent=-1, vt=False):
        return NS(index=index, namespace=ns, name=name, flags=flags,
                  method_start=ms, method_count=mc, parent=parent,
                  is_valuetype=vt)

    tds = [NS(index=i, namespace='', name='T%d' % i, flags=0, method_count=0,
              method_start=0, parent=-1, is_valuetype=False) for i in range(400)]
    tds[ACTION_TD] = _mk_td(ACTION_TD, 'System', 'Action', 0x101, 618,
                            3 if invoke_rows > 1 else 2, parent=MULTICAST_TD)
    tds[ACTION_G_TD] = _mk_td(ACTION_G_TD, 'System', 'Action`1', 0x101, 620, 2,
                              parent=MULTICAST_TD)
    tds[MULTICAST_TD] = _mk_td(MULTICAST_TD, 'System', 'MulticastDelegate',
                               0x102089, 0, 0, parent=DELEGATE_TD)
    tds[DELEGATE_TD] = _mk_td(DELEGATE_TD, 'System', 'Delegate', 0x102089, 0, 0,
                              parent=OBJECT_TD)
    tds[OBJECT_TD] = _mk_td(OBJECT_TD, 'System', 'Object', 0x81, 0, 0)
    tds[STRING_TD] = _mk_td(STRING_TD, 'System', 'String', 0x81, CURRENT_MI, 1)

    def _td_of(ty):
        if not isinstance(ty, tuple):
            return None
        for i in (ACTION_TD, ACTION_G_TD, MULTICAST_TD, DELEGATE_TD, OBJECT_TD,
                  STRING_TD):
            if ty[0] == i:
                return i
        return None

    def _closed_key(ty):
        return None if ty is None else ('t', ty)

    def _generic_class_args(ty):
        return [INT_TY] if ty == ACTION_G_TY else None

    lay = FIELD_LAYOUT if layout is None else layout

    def _field_chain(tdi):
        return dict(lay) if tdi in (ACTION_TD, ACTION_G_TD, MULTICAST_TD,
                                    DELEGATE_TD) else {}

    ch = chain or {ACTION_TD: (ACTION_TD, MULTICAST_TD, DELEGATE_TD, OBJECT_TD),
                   ACTION_G_TD: (ACTION_G_TD, MULTICAST_TD, DELEGATE_TD, OBJECT_TD),
                   STRING_TD: (STRING_TD, OBJECT_TD)}

    il = NS(types=types,
            _type_enum=lambda t: (t[1] >> 16) & 0xFF if t else 0,
            _closed_type_key=_closed_key,
            _subst_closed=lambda ty, ca, mi: ty,
            _return_abi_is_known=lambda ty: ty is not None,
            returns_sret=lambda ty: ty in tuple(sret),
            instance_field_chain=_field_chain,
            base_chain_tds=lambda tdi: ch.get(tdi, (tdi,)),
            type_name=lambda ty: 'System.IntPtr')
    meta = NS(typedefs=tds, methods=world,
              method_params=lambda m: list(getattr(m, '_params', ())))
    lift = Lifter.__new__(Lifter)
    lift.il = il
    lift.meta = meta
    lift.dry = False
    lift._td_of = _td_of
    lift._generic_class_args = _generic_class_args
    lift._class_type_subst = lambda ty: ty
    lift._current_method = world[CURRENT_MI]
    lift._xmm_pending = []
    return lift


def _recv(text='this.timerCallback', ty=RECV_TY, kind='obj', unk=False):
    e = Expr(text, ty, kind)
    if unk:
        e._unk = True
    return e


def _spray(recv, params, *, method_code=None, method=None, extra=None):
    mc = method_code if method_code is not None else recv.text + '.method_code'
    m = method if method is not None else recv.text + '.method'
    args = [mc] + list(params) + [m]
    if extra:
        args = args + list(extra)
    return args


def _exprs(args):
    return [Expr(a, INT_TY, 'int') for a in args]


# ------------------------------------------------------ (a) the receiver


def test_field_read_delegate_resolves():
    lift = _stub()
    r = _recv()
    got = lift._delegate_slot_invoke(r, 0x18, None)
    assert got is not None
    mi, recv, mc, mm, generic = got
    assert mi == INVOKE_ACTION and recv is r and not generic
    assert mc == 'this.timerCallback.method_code'
    assert mm == 'this.timerCallback.method'


def test_closed_generic_delegate_resolves():
    lift = _stub(recv_ty=ACTION_G_TY)
    r = Expr('action1', ACTION_G_TY, 'obj')
    got = lift._delegate_slot_invoke(r, 0x18, None)
    assert got is not None and got[0] == INVOKE_ACTION_G and got[4] is True


@pytest.mark.parametrize('ty,why', [
    (None, 'untracked object (no il2cpp type)'),
    ((ACTION_TD, 0x13 << 16), 'open type parameter'),
    ((ACTION_TD, 0x11 << 16), 'value type'),
    ((ACTION_TD, 0x1d << 16), 'array'),
    ((ACTION_TD, 0x0f << 16), 'pointer'),
])
def test_receiver_without_a_closed_class_type_declines(ty, why):
    lift = _stub()
    assert lift._delegate_slot_invoke(Expr('d', ty, 'obj'), 0x18, None) is None, why


def test_non_delegate_class_receiver_declines():
    lift = _stub()
    # a readable class whose chain never reaches MulticastDelegate
    assert lift._delegate_slot_invoke(Expr('s', (STRING_TD, 0x12 << 16), 'obj'),
                                      0x18, None) is None


def test_entry_seed_and_call_provenance_receivers_decline():
    lift = _stub()
    assert lift._delegate_slot_invoke(_recv(unk=True), 0x18, None) is None
    # a Combine/Remove result is a call expression: never a proved delegate
    comb = Expr('Delegate.Combine(a, b)', RECV_TY, 'obj')
    assert lift._delegate_slot_invoke(comb, 0x18, None) is None
    assert lift._delegate_slot_invoke(Expr('', RECV_TY, 'obj'), 0x18, None) is None
    assert lift._delegate_slot_invoke(Expr('?', None, '?'), 0x18, None) is None


def test_interface_receiver_declines():
    lift = _stub()
    tds = lift.meta.typedefs
    tds[ACTION_TD].flags = 0x161          # interface bit 0x20 set
    assert lift._delegate_slot_invoke(_recv(), 0x18, None) is None


# --------------------------------------------------------- (b) the slot


def test_slot_that_is_not_the_invoke_entry_declines():
    lift = _stub()
    for disp in (0x10, 0x20, 0x28, 0x40, 0x198):
        assert lift._delegate_slot_invoke(_recv(), disp, None) is None, hex(disp)


def test_the_entry_offset_comes_from_metadata_not_a_constant():
    # move `invoke_impl` to 0x20 in the field chain: the same 0x18 site must
    # now decline, and the 0x20 site must resolve. Nothing is hardcoded.
    lay = dict(FIELD_LAYOUT)
    lay[0x18], lay[0x20] = ('m_target', 0), ('invoke_impl', 0)
    lift = _stub(layout=lay)
    assert lift._delegate_slot_invoke(_recv(), 0x18, None) is None
    assert lift._delegate_slot_invoke(_recv(), 0x20, None) is not None


def test_ambiguous_invoke_impl_field_declines():
    lay = dict(FIELD_LAYOUT)
    lay[0x140] = ('invoke_impl', 0)
    assert _stub(layout=lay)._delegate_slot_invoke(_recv(), 0x18, None) is None


def test_indexed_memory_cell_declines():
    assert _stub()._delegate_slot_invoke(_recv(), 0x18, 'RAX') is None


# ------------------------------------------------- (c)/(d) alignment


def _align(lift, recv, params, **kw):
    proof = lift._delegate_slot_invoke(recv, 0x18, None)
    assert proof is not None
    args = _spray(recv, params, **kw)
    return lift._delegate_slot_align(proof, args, _exprs(args))


def test_one_argument_delegate_folds_to_receiver_plus_parameter():
    lift = _stub(recv_ty=ACTION_G_TY)
    recv = Expr('this.timerCallback', ACTION_G_TY, 'obj')
    got = _align(lift, recv, ['this.state'])
    assert got is not None
    mi, rty, args, arg_exprs = got
    assert mi == INVOKE_ACTION_G and rty == VOID_TY
    assert args == ['this.timerCallback', 'this.state']
    assert arg_exprs[0] is recv


def test_zero_argument_delegate_folds_to_the_bare_receiver():
    lift = _stub()
    got = _align(lift, _recv(), [])
    assert got is not None and got[2] == ['this.timerCallback']


def test_missing_plumbing_argument_declines():
    lift = _stub(recv_ty=ACTION_G_TY)
    recv = Expr('d', ACTION_G_TY, 'obj')
    proof = lift._delegate_slot_invoke(recv, 0x18, None)
    # no trailing MethodInfo*: the arity proof must not trim to fit
    args = ['d.method_code', 'd.p0']
    assert lift._delegate_slot_align(proof, args, _exprs(args)) is None
    # no leading method_code either
    args = ['d.p0', 'd.method']
    assert lift._delegate_slot_align(proof, args, _exprs(args)) is None


def test_extra_argument_declines():
    lift = _stub(recv_ty=ACTION_G_TY)
    recv = Expr('d', ACTION_G_TY, 'obj')
    proof = lift._delegate_slot_invoke(recv, 0x18, None)
    args = ['d.method_code', 'd.p0', 'd.method', '0']
    assert lift._delegate_slot_align(proof, args, _exprs(args)) is None


def test_plumbing_from_another_receiver_declines():
    lift = _stub(recv_ty=ACTION_G_TY)
    recv = Expr('d', ACTION_G_TY, 'obj')
    proof = lift._delegate_slot_invoke(recv, 0x18, None)
    args = ['other.method_code', 'd.p0', 'other.method']
    assert lift._delegate_slot_align(proof, args, _exprs(args)) is None


def test_live_xmm_tail_declines():
    lift = _stub(recv_ty=ACTION_G_TY)
    lift._xmm_pending = [(0, Expr('0f', None, 'float'))]
    recv = Expr('d', ACTION_G_TY, 'obj')
    proof = lift._delegate_slot_invoke(recv, 0x18, None)
    args = _spray(recv, ['d.p0'])
    assert lift._delegate_slot_align(proof, args, _exprs(args)) is None


def test_sret_and_unknowable_return_decline():
    lift = _stub(recv_ty=ACTION_G_TY, sret=(VOID_TY,))
    recv = Expr('d', ACTION_G_TY, 'obj')
    proof = lift._delegate_slot_invoke(recv, 0x18, None)
    args = _spray(recv, ['d.p0'])
    assert lift._delegate_slot_align(proof, args, _exprs(args)) is None


# ------------------------------- the delegate class family never folds


def test_the_delegate_types_own_invoke_body_declines():
    # `Action.Invoke` (mi 619) itself calls through `this.invoke_impl`; folding
    # it would print the self-recursive `this.Invoke()`. The body's declaring
    # TypeDef is inside the delegate's base chain, so the proof refuses.
    lift = _stub(current_declaring=ACTION_TD)
    assert lift._delegate_slot_invoke(Expr('this', ACTION_TY, 'obj'), 0x18, None) is None
    lift = _stub(current_declaring=DELEGATE_TD)
    assert lift._delegate_slot_invoke(Expr('this', ACTION_TY, 'obj'), 0x18, None) is None


def test_a_normal_caller_outside_the_family_still_folds():
    lift = _stub(current_declaring=STRING_TD)
    assert lift._delegate_slot_invoke(_recv(), 0x18, None) is not None


def test_ambiguous_or_static_invoke_row_declines():
    lift = _stub(invoke_rows=2)
    assert lift._delegate_slot_invoke(_recv(), 0x18, None) is None
    lift = _stub()
    lift.meta.methods[INVOKE_ACTION].is_static = True
    assert lift._delegate_slot_invoke(_recv(), 0x18, None) is None


def test_open_generic_class_argument_declines():
    lift = _stub(recv_ty=ACTION_G_TY)
    lift.il._closed_type_key = lambda ty: None      # nothing closes
    r = Expr('action1', ACTION_G_TY, 'obj')
    assert lift._delegate_slot_invoke(r, 0x18, None) is None


# ------------------------------------------------- the renderer contract


def test_the_fold_renders_the_member_call_spelling():
    # `_call` names the folded site `Invoke` and hands `[recv] + params` to
    # the ordinary resolved-call renderer, so the emitted text is the member
    # invocation -- the same spelling a direct delegate call already uses.
    lift = _stub(recv_ty=ACTION_G_TY)
    recv = Expr('this.timerCallback', ACTION_G_TY, 'obj')
    got = _align(lift, recv, ['this.state'])
    args = got[2]
    assert Lifter._render_args(args) == 'this.timerCallback, this.state'
