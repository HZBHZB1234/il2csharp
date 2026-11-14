"""R5-2: interface-dispatcher calls resolve to the real interface member.

IL2CPP compiles every call through an interface into a helper that takes
``(RCX=slot, RDX=interface klass, R8=receiver, R9=forwarded argument)``,
searches the receiver class's interface table and tail-jumps into
``klass + 0x138 + (interfaceOffset + slot) * 16``. `Lifter._iface_dispatch_arity`
already proves such a helper by structure; `_nullary_interface_dispatch` and
`_param_interface_dispatch` turn the call back into a member call.

Ground truth for the slot -> MethodDef step is UniTask's own declaration
order (`fixtures/unitask/src/src/UniTask/Assets/Plugins/UniTask/Runtime/
IUniTaskSource.cs`):

    public interface IUniTaskSource
    {
        UniTaskStatus GetStatus(short token);                     // slot 0
        void OnCompleted(Action<object> continuation, ...);        // slot 1
        void GetResult(short token);                              // slot 2
        UniTaskStatus UnsafeGetStatus();                           // slot 3
    }

so ``sub_180013b50(2, typeof(IUniTaskSource), awaiter2, default)`` is
``awaiter2.GetResult(default)``. The dispatcher's arity (0 or 1) is a
structural fact of the helper body, never an address; the slot is a
literal; the interface and its MethodDef table come from metadata.

The forwarded argument's VALUE is a separate proof from the callee's
IDENTITY, and `_param_interface_dispatch` only needs the second one: the
packed-SIMD extraction these thunks are fed from (`pextrw r9d,xmm6,4`,
`psrldq xmm7,8; movq r9,xmm7`) has no Expr model, so R9 arrives as the
entry-seed unknown or as nothing at all. Those sites still name the
member and spell the lost value with the `_` placeholder -- exactly the
`default` the raw `sub_` call already printed there -- while any value
that has a name but fails its own type proof still declines, as does
every non-interface / out-of-range / static / unclosable-return shape.
"""
from types import SimpleNamespace as NS

import pytest

from il2cpp import Expr, Lifter

# IL2CPP type tuples: (TypeDef index or 0, packed word). The packed word
# carries the IL2CPP type enum at bit 16 and the byref flag at bit 29.
VOID_TY = (0, 0x01 << 16)
INT_TY = (0, 0x08 << 16)
SHORT_TY = (0, 0x06 << 16)
FLOAT_TY = (0, 0x0c << 16)
OPEN_TY = (0, 0x13 << 16)          # open VAR: unclosable here
BYREF_SHORT_TY = (0, (0x06 << 16) | (1 << 29))

VOID_TI, INT_TI, SHORT_TI, FLOAT_TI, OPEN_TI, BYREF_TI = 0, 1, 2, 3, 4, 5

IFACE_TD = 42
IFACE_FLAGS = 0xa1                 # 0x20 = TypeAttributes.Interface
CLASS_FLAGS = 0x81
METHOD_START = 500                 # td.method_start: slot S -> row 500+S
IFACE_TY = (IFACE_TD, 0x15 << 16)
RECV_TY = (77, 0x12 << 16)

# MethodDef rows, in `IUniTaskSource`'s own declaration order.
GETSTATUS, ONCOMPLETED, GETRESULT, UNSAFEGETSTATUS = 0, 1, 2, 3


def _row(index, name, ret_ti, params, static=False):
    return NS(index=index, name=name, return_type=ret_ti, param_count=len(params),
              is_static=static, declaring=IFACE_TD, generic_container=-1,
              _params=[NS(name='p%d' % i, type=ti) for i, ti in enumerate(params)])


def _stub(arity=1, flags=IFACE_FLAGS, method_count=4, methods=None,
          close_returns=True):
    """A `Lifter` with only the metadata the dispatch gate reads."""
    types = [VOID_TY, INT_TY, SHORT_TY, FLOAT_TY, OPEN_TY, BYREF_SHORT_TY]
    rows = dict(methods) if methods else {}
    if not rows:
        rows = {
            METHOD_START + GETSTATUS: _row(METHOD_START + GETSTATUS, 'GetStatus',
                                           INT_TI, [SHORT_TI]),
            METHOD_START + ONCOMPLETED: _row(METHOD_START + ONCOMPLETED, 'OnCompleted',
                                             VOID_TI, [INT_TI, INT_TI, SHORT_TI]),
            METHOD_START + GETRESULT: _row(METHOD_START + GETRESULT, 'GetResult',
                                           VOID_TI, [SHORT_TI]),
            METHOD_START + UNSAFEGETSTATUS: _row(METHOD_START + UNSAFEGETSTATUS,
                                                 'UnsafeGetStatus', INT_TI, []),
        }
    world = [NS(index=i, name='', return_type=VOID_TI, param_count=0,
                is_static=False, declaring=0, generic_container=-1, _params=[])
             for i in range(METHOD_START + 16)]
    for i, r in rows.items():
        world[i] = r

    td = NS(namespace='Cysharp.Threading.Tasks', name='IUniTaskSource',
            flags=flags, method_count=method_count, method_start=METHOD_START,
            is_valuetype=False, parent=-1)
    tds = [td] + [NS(namespace='', name='T%d' % i, flags=0, method_count=0,
                     method_start=0, is_valuetype=False, parent=-1)
                  for i in range(1, 128)]
    tds[IFACE_TD] = td

    def _method_params(m):
        return list(getattr(m, '_params', ()))

    def _closed_key(ty):
        if ty is None or ty is OPEN_TY:
            return None
        return ('t', ty)

    il = NS(types=types,
            _type_enum=lambda t: (t[1] >> 16) & 0xFF if t else 0,
            _closed_type_key=_closed_key,
            _subst_closed=lambda ty, ca, mi: None if not close_returns else ty,
            _return_abi_is_known=lambda ty: ty is not None,
            returns_sret=lambda ty: False,
            instance_field_chain=lambda tdi: {})
    meta = NS(typedefs=tds, methods=world, method_params=_method_params)

    lift = Lifter.__new__(Lifter)
    lift.il = il
    lift.meta = meta
    lift._iface_arity = lambda target: arity
    lift._td_of = lambda ty: IFACE_TD if isinstance(ty, tuple) and ty[0] == IFACE_TD else None
    lift._generic_class_args = lambda ty: None
    return lift


def _slot(n):
    return Expr(str(n), None, 'int')


def _iface_expr():
    return Expr('typeof(Cysharp.Threading.Tasks.IUniTaskSource)', IFACE_TY, 'klass')


def _recv():
    return Expr('awaiter2', RECV_TY, 'obj')


def _args(r9):
    return [_slot(2), _iface_expr(), _recv(), r9]


def _lost_unknown():
    """An R9 still holding the entry seed: written natively, unmodelled."""
    e = Expr('v99', None, '?')
    e._unk = True
    return e


def _unspellable(text):
    """A value the lifter produced but could not spell -- still declines."""
    return Expr(text, None, 'obj')


# ------------------------------------------------ the resolved shapes


def test_arity_one_named_argument_resolves():
    lift = _stub()
    want = Expr('num2', SHORT_TY, 'int')
    got = lift._param_interface_dispatch(0x180013b50, _args(want))
    assert got is not None
    mi, recv, rty, r9 = got
    assert mi == METHOD_START + GETRESULT          # slot 2 -> GetResult
    assert recv.text == 'awaiter2'
    assert rty == VOID_TY
    assert r9 is want                              # the given value, untouched


def test_slot_zero_resolves_get_status():
    lift = _stub()
    got = lift._param_interface_dispatch(0x180013b50,
                                        [_slot(0), _iface_expr(), _recv(),
                                         Expr('num2', SHORT_TY, 'int')])
    assert got is not None and got[0] == METHOD_START + GETSTATUS
    assert lift.meta.methods[got[0]].name == 'GetStatus'


def test_arity_zero_target_drops_the_argument():
    lift = _stub()
    got = lift._param_interface_dispatch(
        0x1800031d0, [_slot(3), _iface_expr(), _recv(), _lost_unknown()])
    assert got is not None
    assert len(got) == 3                           # (mi, recv, rty): no argument
    assert got[0] == METHOD_START + UNSAFEGETSTATUS


def test_multi_parameter_target_keeps_the_forwarded_first():
    lift = _stub()
    # `_stack_piece` is unavailable on this stub, so a 3-parameter target
    # must decline rather than invent params 1.. from nothing.
    assert lift._param_interface_dispatch(
        0x180018050, [_slot(1), _iface_expr(), _recv(), _lost_unknown()]) is None


# --------------------------------- the lost-value arm (fix r5-2 itself)


def test_lost_r9_still_names_the_member():
    lift = _stub()
    got = lift._param_interface_dispatch(0x180013b50, _args(None))
    assert got == (METHOD_START + GETRESULT, got[1], VOID_TY, None)
    assert got[1].text == 'awaiter2'


def test_entry_seed_r9_is_lost_not_named():
    lift = _stub()
    got = lift._param_interface_dispatch(0x180013b50, _args(_lost_unknown()))
    assert got is not None and got[3] is None      # placeholder, not `v99`


def test_unspellable_argument_still_declines():
    # A value the lifter DID produce but rendered to nothing ('?', '_',
    # empty) is not the lost-value case: those keep the landed decline.
    for text in ('?', '_', ''):
        lift = _stub()
        assert lift._param_interface_dispatch(
            0x180013b50, _args(_unspellable(text))) is None, text


def test_placeholder_renders_default():
    # `_call` maps the `None` extra to `_`, and `_render_args` is the one
    # choke point that spells it: the raw call printed `default` there.
    assert Lifter._render_args(['awaiter2', '_']) == 'awaiter2, default'


def test_lost_r9_cannot_claim_a_float_parameter():
    # A float travels in XMM, so an unprovable R9 value there is not this
    # argument at all -- the class proof is what keeps the placeholder honest.
    rows = {METHOD_START + 4: _row(METHOD_START + 4, 'SetValue', VOID_TI, [FLOAT_TI])}
    lift = _stub(methods=rows, method_count=5)
    assert lift._param_interface_dispatch(
        0x180013b50, [_slot(4), _iface_expr(), _recv(), None]) is None


def test_named_r9_without_type_proof_still_declines():
    # kind '?' with a real name: the value's type must close to the
    # parameter's own type, exactly as before this fix.
    lift = _stub()
    named = Expr('v99', None, '?')
    assert not named._unk
    assert lift._param_interface_dispatch(0x180013b50, _args(named)) is None


def test_named_r9_with_matching_type_still_resolves():
    lift = _stub()
    named = Expr('v99', SHORT_TY, '?')
    got = lift._param_interface_dispatch(0x180013b50, _args(named))
    assert got is not None and got[3] is named


# ------------------------------------------------ decline-by-default


def test_slot_out_of_range_declines():
    lift = _stub()
    for bad in (4, 5, 0xffff):
        assert lift._param_interface_dispatch(
            0x180013b50, [_slot(bad), _iface_expr(), _recv(), None]) is None


def test_non_interface_typedef_declines():
    lift = _stub(flags=CLASS_FLAGS)                # a class, not an interface
    assert lift._param_interface_dispatch(0x180013b50, _args(None)) is None


def test_static_slot_declines():
    rows = {METHOD_START + 2: _row(METHOD_START + 2, 'GetResult', VOID_TI,
                                   [SHORT_TI], static=True)}
    lift = _stub(methods=rows)
    assert lift._param_interface_dispatch(0x180013b50, _args(None)) is None


def test_unclosable_generic_return_declines():
    rows = {METHOD_START + 2: _row(METHOD_START + 2, 'GetResult', OPEN_TI,
                                   [SHORT_TI])}
    lift = _stub(methods=rows, close_returns=False)
    # `_closed_type_key` refuses the open return and `_subst_closed` cannot
    # close it without a class instantiation to substitute.
    assert lift._param_interface_dispatch(0x180013b50, _args(None)) is None


def test_byref_parameter_declines():
    rows = {METHOD_START + 2: _row(METHOD_START + 2, 'GetResult', VOID_TI,
                                   [BYREF_TI])}
    lift = _stub(methods=rows)
    assert lift._param_interface_dispatch(0x180013b50, _args(None)) is None


def test_helper_that_is_not_a_forwarder_declines():
    lift = _stub(arity=0)                          # reads no R9: no argument
    assert lift._param_interface_dispatch(0x180013b50, _args(None)) is None
    lift = _stub(arity=None)                       # not a dispatcher at all
    assert lift._param_interface_dispatch(0x180013b50, _args(None)) is None


def test_opaque_interface_argument_declines():
    lift = _stub()
    opaque = Expr('obj43', (9, 0x0f << 16), 'ptr')  # klass lives in a local
    assert lift._param_interface_dispatch(
        0x180013b50, [_slot(2), opaque, _recv(), None]) is None
    # an unreadable klass expression is not a proof either
    assert lift._param_interface_dispatch(
        0x180013b50, [_slot(2), Expr('0', None, 'int'), _recv(), None]) is None


def test_non_literal_slot_declines():
    lift = _stub()
    assert lift._param_interface_dispatch(
        0x180013b50, [Expr('v1641', None, 'int'), _iface_expr(), _recv(), None]) is None


def test_short_argument_list_declines():
    lift = _stub()
    assert lift._param_interface_dispatch(
        0x180013b50, [_slot(2), _iface_expr(), _recv()]) is None
    assert lift._param_interface_dispatch(0x180013b50, [None, _iface_expr(),
                                                        _recv(), None]) is None
