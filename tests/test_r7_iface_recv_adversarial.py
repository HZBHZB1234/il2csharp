"""r7/t46 adversarial twin for the REPAIRED interface-slot receiver gate.

t45 repaired the t35 findings. This file pins the repaired contract with
doubles only (no game fixture):

  F1 fixed  an INTERFACE receiver reaches the resolved interface through the
            TypeDef `interfaces` closure (`_iface_td_ifaces`), not only the
            parent chain.
  F2 fixed  the slot path does NOT use the display-only text guard
            (`_iface_recv_ok`); `_iface_recv_object` decides by STRUCTURE
            (balanced groups / trailing index / leading cast / call head) plus
            the Expr's provenance kind. `GetArray()[0]` and `arr[i * 2]` are
            admitted when the value's kind is a managed one.
  F4 fixed  arithmetic, pointer, address, deref and literal spellings are
            refused REGARDLESS of a tracked class `ty` (`(t1040 + 0x18)` with
            a class ty is 'unspellable').

Round-2 findings, encoded as xfail(strict) so a fix flips them deliberately:
  R1  a generic-method call result (`GetFoo<Bar>()`) is 'opaque': the call
      head grammar has no `<...>` form, though the result is a managed object.
  R2  `(obj5 as Foo)` is 'opaque' (the `as` expression is a managed object).
  R3  `((Foo)obj5).field1` (cast-then-member chain) is 'opaque'.
Recorded but NOT an xfail: a bare token whose `ty` is a class is 'proven'
even when its `kind` is 'ptr' -- `kind` is documented as stale/coarse (a
perfectly good receiver carries a stale XMM kind), so the gate admits on the
tracked type and this remains an unproved-provenance ambiguity.
"""
import pytest
from types import SimpleNamespace as NS

from il2cpp.lifter.calls import (_iface_recv_ok, _iface_slot_recv_class,
                                 _iface_td_ifaces)

IF_FOO = (0, 0x12 << 16)          # interface typedef 0
IF_CHILD = (5, 0x12 << 16)        # interface typedef 5; interfaces = [0]
CLS_IMPL = (1, 0x12 << 16)        # class typedef 1, parent 2 (chain [1, 2])
CLS_PLAIN = (2, 0x12 << 16)       # class typedef 2
VAL_STRUCT = (3, 0x11 << 16)      # value type typedef 3
VAR_OPEN = (4, 0x13 << 16)        # open type parameter
PTR_TUP = (6, 0x0f << 16)         # pointer tuple


class _Expr:
    def __init__(self, text, ty=None, kind='obj', unk=False):
        self.text = text
        self.ty = ty
        self.kind = kind
        self._unk = unk


class _Meta:
    def __init__(self):
        self.typedefs = [
            NS(namespace='N', name='IFoo', flags=0x20, is_valuetype=False,
               interfaces_start=0, interfaces_count=0, parent=-1),
            NS(namespace='N', name='Impl', flags=0x0, is_valuetype=False,
               interfaces_start=0, interfaces_count=0, parent=2),
            NS(namespace='N', name='Plain', flags=0x0, is_valuetype=False,
               interfaces_start=0, interfaces_count=0, parent=-1),
            NS(namespace='N', name='V', flags=0x0, is_valuetype=True,
               interfaces_start=0, interfaces_count=0, parent=-1),
            NS(namespace='N', name='IOther', flags=0x20, is_valuetype=False,
               interfaces_start=0, interfaces_count=0, parent=-1),
            NS(namespace='N', name='IChild', flags=0x20, is_valuetype=False,
               interfaces_start=0, interfaces_count=1, parent=-1),
        ]
        # one interface row: IChild lists IFoo (this double's row is a td index)
        self.interfaces = [0]


class _Il:
    types = None            # unit double: no type table, rows are td indices

    def _type_enum(self, t):
        return (t[1] >> 16) & 0xFF if t else 0

    def _closed_type_key(self, ty):
        if ty is None:
            return None
        te = (ty[1] >> 16) & 0xFF
        if te in (0x13, 0x1e):
            return None
        return (te, ty[0], (ty[1] >> 29) & 1)

    def base_chain_tds(self, tdi):
        return {1: (1, 2), 2: (2,), 0: (0,)}.get(tdi, (tdi,))


class _Lift:
    def __init__(self):
        self.il = _Il()
        self.meta = _Meta()

    def _td_of(self, ty):
        if not isinstance(ty, tuple):
            return None
        return ty[0] if (ty[1] >> 16) & 0xFF in (0x12, 0x15) else None


def verdict(recv, iface=IF_FOO):
    return _iface_slot_recv_class(_Lift(), recv,
                                  iface[0] if iface is not None else None)


# --- what the repair fixed -------------------------------------------------

def test_f1_interface_closure_is_admitted():
    assert verdict(_Expr('child1', ty=IF_CHILD), iface=IF_FOO) == 'proven'


def test_f2_call_result_index_is_admitted_with_provenance():
    assert verdict(_Expr('GetArray()[0]', ty=CLS_IMPL)) == 'proven'
    assert verdict(_Expr('arr1[i * 2]', ty=CLS_IMPL)) == 'proven'


def test_composite_without_provenance_is_refused():
    assert verdict(_Expr('GetArray()[0]', ty=CLS_IMPL, kind=None)) == \
        'unspellable'
    assert verdict(_Expr('arr1[i * 2]', ty=CLS_IMPL, kind='ptr')) == \
        'unspellable'


def test_f4_arithmetic_is_refused_even_with_class_ty():
    assert verdict(_Expr('(t1040 + 0x18)', ty=CLS_IMPL)) == 'unspellable'


def test_f4_pointer_and_deref_spellings_are_refused():
    assert verdict(_Expr('(((byte*)obj5 + 0xf8)[0])', ty=CLS_IMPL)) == \
        'unspellable'
    assert verdict(_Expr('((Foo*)obj5)[0]', ty=CLS_IMPL)) == 'unspellable'
    assert verdict(_Expr('*t1040', ty=CLS_IMPL)) == 'unspellable'
    assert verdict(_Expr('&obj5', ty=CLS_IMPL)) == 'unspellable'


def test_display_guard_is_no_longer_the_slot_proof():
    """F2: `_iface_recv_ok` is display-only and the slot path does not call it."""
    import inspect
    from il2cpp.lifter.calls import _CallsMixin
    assert 'DISPLAY-ONLY' in (_iface_recv_ok.__doc__ or '')
    slot_src = inspect.getsource(_iface_slot_recv_class)
    assert '_iface_recv_object(recv)' in slot_src
    assert '_iface_recv_ok' not in slot_src
    # the resolver must still consult the classifier (fails if gate removed)
    res_src = inspect.getsource(_CallsMixin._iface_resolve_target)
    assert '_iface_slot_recv_class(self, recv, td_index)' in res_src
    assert "!= 'proven'" in res_src


def test_raw_untracked_receiver_still_declined():
    assert verdict(_Expr('(((byte*)obj5 + 0xf8)[0])', ty=None)) == 'untracked'
    assert verdict(_Expr('obj5', ty=None)) == 'untracked'


def test_open_value_type_and_interface_checks():
    assert verdict(_Expr('t1', ty=VAR_OPEN)) == 'open'
    assert verdict(_Expr('v1', ty=VAL_STRUCT)) == 'value-type'
    assert verdict(_Expr('p1', ty=PTR_TUP)) == 'unreadable'
    # a readable CLASS receiver is the documented F3 admit
    assert verdict(_Expr('o1', ty=CLS_PLAIN), iface=IF_FOO) == 'proven'
    # an interface that cannot reach the resolved one is a contradiction
    assert verdict(_Expr('c1', ty=(5, 0x12 << 16)),
                   iface=(4, 0x12 << 16)) == 'contradiction'


def test_interface_closure_is_cached_per_instance():
    a = _Lift()
    assert _iface_td_ifaces(a, 5) == frozenset({0})
    cache = a.il.__dict__.get('_iface_td_ifaces_cache')
    assert cache is not None and 5 in cache
    b = _Lift()
    assert b.il.__dict__.get('_iface_td_ifaces_cache') is None
    assert _iface_td_ifaces(b, 5) == frozenset({0})


# --- round-2 findings (xfail until the grammar covers them) ----------------

@pytest.mark.xfail(strict=True, reason='t46 R1: a generic-method call result '
                   '(GetFoo<Bar>()) is a managed object but the call-head '
                   'grammar has no <...> form')
def test_generic_call_result_receiver_is_admitted():
    assert verdict(_Expr('GetFoo<Bar>()', ty=CLS_IMPL)) == 'proven'


@pytest.mark.xfail(strict=True, reason='t46 R2: `(obj5 as Foo)` is a managed '
                   'object expression but the shape classifier returns opaque')
def test_as_expression_receiver_is_admitted():
    assert verdict(_Expr('(obj5 as Foo)', ty=CLS_IMPL)) == 'proven'


@pytest.mark.xfail(strict=True, reason='t46 R3: `((Foo)obj5).field1` is a '
                   'cast-then-member chain; the classifier returns opaque')
def test_cast_then_member_receiver_is_admitted():
    assert verdict(_Expr('((Foo)obj5).field1', ty=CLS_IMPL)) == 'proven'
