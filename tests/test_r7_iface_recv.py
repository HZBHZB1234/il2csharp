"""r7-2: the interface-slot resolve path must prove its RECEIVER too.

`_iface_resolve_target` proves the MEMBER -- the slot literal indexes the
interface's own metadata method table, so slot S of `I` is I's S-th declared
method. Until this fix that proof was the ONLY one, so the name also landed on
values that are not managed references at all, and the emitted text

    (((byte*)obj5 + 0xf8)[0]).GetActivatedBuffTurn(...)

cannot compile (CS1061) -- unlike a `sub_` marker, it looks legitimate.

The gate is `_iface_slot_recv_class`, and it is deliberately a
CLASSIFICATION, not a text test: it decides from the tracking facts the
lifter actually holds (the Expr's `ty`, its `_unk` provenance, and the
loader's TypeDef / `base_chain_tds` tables) whether the receiver is a proved
managed object of a type compatible with the interface, and says WHY when it
is not. The declarations below mirror real rows: `SpringBoneLogic` (a class
implementing ISpringBoneLogic via its base chain), `ISpringBoneLogic` (an
interface), `IUniTaskSource`, a struct, and the two untracked shapes the
round-6 backlog measured.

Witnesses for each refusal class (unitask fixture, mi + VA):

    untracked     mi=348  VA 0x180d3e160  receiver `v134`  (no `ty`)
    contradiction mi=516  VA 0x180d56c00  receiver `v90`, typed as a different
                                          interface than the resolved one
    value-type    mi=1068 (see tests/test_r7_iface_recv evidence JSON)
    entry-seed    `_unk` value minted by the entry seed / a post-call clobber
    unspellable   proved type but `&x` / literal / `?` spelling

Every one of them keeps today's raw `il2cpp_interface_get_method(...)` +
`call [rax]` text byte for byte.
"""
from types import SimpleNamespace as NS

import pytest

from il2cpp import Expr, Lifter
from il2cpp.lifter.calls import _iface_slot_recv_class

# IL2CPP type tuples: (TypeDef index, packed word); enum at bit 16.
VOID_TY = (0, 0x01 << 16)
INT_TY = (0, 0x08 << 16)
OBJECT_TY = (0, 0x1b << 16)
OPEN_TY = (0, 0x13 << 16)

IFACE_TD = 40          # the interface the member was resolved from
CHILD_IFACE_TD = 41    # inherits IFACE_TD
OTHER_IFACE_TD = 42    # unrelated interface
IMPL_TD = 50           # a class whose base chain carries IFACE_TD
OTHER_CLASS_TD = 51    # a class unrelated to IFACE_TD
STRUCT_TD = 60
SHORT_TD = 44          # ifaces' slot space
SLOT = 2

IFACE_TY = (IFACE_TD, 0x12 << 16)
CHILD_IFACE_TY = (CHILD_IFACE_TD, 0x12 << 16)
OTHER_IFACE_TY = (OTHER_IFACE_TD, 0x12 << 16)
IMPL_TY = (IMPL_TD, 0x12 << 16)
OTHER_CLASS_TY = (OTHER_CLASS_TD, 0x12 << 16)
STRUCT_TY = (STRUCT_TD, 0x11 << 16)
GENERIC_IMPL_TY = (IMPL_TD, 0x15 << 16)

# t35 F1: interfaces/classes that reach the resolved interface only through
# the TypeDef `interfaces` table (never through the parent chain).
LISTING_IFACE_TD = 46      # lists IFACE_TD in its own `interfaces` row
NESTED_IFACE_TD = 47       # lists LISTING_IFACE_TD -> IFACE_TD is transitive
IMPL_LISTING_TD = 52       # a CLASS that lists IFACE_TD
BROKEN_LIST_TD = 48        # an interfaces row this metadata cannot read
LISTING_IFACE_TY = (LISTING_IFACE_TD, 0x12 << 16)
NESTED_IFACE_TY = (NESTED_IFACE_TD, 0x12 << 16)
IMPL_LISTING_TY = (IMPL_LISTING_TD, 0x12 << 16)
BROKEN_LIST_TY = (BROKEN_LIST_TD, 0x12 << 16)


def _row(index, name, ret_ti, params, declaring, static=False):
    return NS(index=index, name=name, return_type=ret_ti, param_count=len(params),
              is_static=static, declaring=declaring, generic_container=-1,
              _params=[NS(name='p%d' % i, type=t) for i, t in enumerate(params)])


def _stub(*, chain=None, hooks=None):
    """A `Lifter` carrying only what the resolve path and the gate read."""
    types = [VOID_TY, INT_TY, OBJECT_TY, OPEN_TY, IFACE_TY, CHILD_IFACE_TY,
             OTHER_IFACE_TY, IMPL_TY, OTHER_CLASS_TY, STRUCT_TY, GENERIC_IMPL_TY,
             LISTING_IFACE_TY, NESTED_IFACE_TY, IMPL_LISTING_TY, BROKEN_LIST_TY]
    (VOID_TI, INT_TI, OBJECT_TI, OPEN_TI, IFACE_TI, CHILD_IFACE_TI,
     OTHER_IFACE_TI, IMPL_TI, OTHER_CLASS_TI, STRUCT_TI, GEN_IMPL_TI,
     LISTING_IFACE_TI, NESTED_IFACE_TI, IMPL_LISTING_TI,
     BROKEN_LIST_TI) = range(15)
    world = [NS(index=i, name='', return_type=VOID_TI, param_count=0,
                is_static=False, declaring=0, generic_container=-1, _params=[])
             for i in range(300)]
    world[SLOT] = _row(SLOT, 'Verify', INT_TI, [INT_TI], IFACE_TD)
    world[SLOT + 1] = _row(SLOT + 1, 'Reset', VOID_TI, [], IFACE_TD)

    def _mk(index, ns, name, flags, ms, mc, parent=-1, vt=False):
        return NS(index=index, namespace=ns, name=name, flags=flags,
                  method_start=ms, method_count=mc, parent=parent,
                  is_valuetype=vt)

    tds = [NS(index=i, namespace='', name='T%d' % i, flags=0x81, method_count=0,
              method_start=0, parent=-1, is_valuetype=False) for i in range(300)]
    tds[IFACE_TD] = _mk(IFACE_TD, 'RGame', 'ISpringBoneLogic', 0xa1, 0, SLOT + 1)
    tds[CHILD_IFACE_TD] = _mk(CHILD_IFACE_TD, 'RGame', 'IVerifiable',
                              0xa1, 0, 0, parent=IFACE_TD)
    tds[OTHER_IFACE_TD] = _mk(OTHER_IFACE_TD, 'System.Collections', 'IEnumerator',
                              0xa1, 0, 0)
    tds[IMPL_TD] = _mk(IMPL_TD, 'RGame', 'SpringBoneLogic', 0x81, 0, 0,
                       parent=IFACE_TD)
    tds[OTHER_CLASS_TD] = _mk(OTHER_CLASS_TD, 'RGame', 'OtherObject', 0x81, 0, 0)
    tds[STRUCT_TD] = _mk(STRUCT_TD, 'RGame', 'BoneState', 0x101, 0, 0, vt=True)
    # t35 F1: the TypeDef `interfaces` table is a second, independent way for
    # a receiver's type to reach the resolved interface. Each row is a
    # type-table index (as in real metadata).
    tds[LISTING_IFACE_TD] = _mk(LISTING_IFACE_TD, 'RGame', 'IVerifyingHolder',
                                0xa1, 0, 0, parent=OTHER_IFACE_TD)
    tds[LISTING_IFACE_TD].interfaces_start, tds[LISTING_IFACE_TD].interfaces_count = 0, 1
    tds[NESTED_IFACE_TD] = _mk(NESTED_IFACE_TD, 'RGame', 'IDeepHolder',
                               0xa1, 0, 0)
    tds[NESTED_IFACE_TD].interfaces_start, tds[NESTED_IFACE_TD].interfaces_count = 1, 1
    tds[IMPL_LISTING_TD] = _mk(IMPL_LISTING_TD, 'RGame', 'ListingImpl', 0x81, 0, 0,
                               parent=OTHER_CLASS_TD)
    tds[IMPL_LISTING_TD].interfaces_start, tds[IMPL_LISTING_TD].interfaces_count = 2, 1
    tds[BROKEN_LIST_TD] = _mk(BROKEN_LIST_TD, 'RGame', 'IUnreadable', 0xa1, 0, 0)
    tds[BROKEN_LIST_TD].interfaces_start, tds[BROKEN_LIST_TD].interfaces_count = 3, 1
    for i, td in enumerate(tds):
        if not hasattr(td, 'interfaces_start'):
            td.interfaces_start = 0
            td.interfaces_count = 0
    # rows: [IFACE_TI] for LISTING_IFACE, [LISTING_IFACE_TI] for NESTED,
    # [IFACE_TI] for IMPL_LISTING, [9999] (out of range: unreadable) for BROKEN
    interfaces = [IFACE_TI, LISTING_IFACE_TI, IFACE_TI, 9999]

    def _td_of(ty):
        if not isinstance(ty, tuple):
            return None
        return ty[0] if 0 <= ty[0] < len(tds) else None

    default_chain = {IFACE_TD: (IFACE_TD,),
                     CHILD_IFACE_TD: (CHILD_IFACE_TD, IFACE_TD),
                     OTHER_IFACE_TD: (OTHER_IFACE_TD,),
                     IMPL_TD: (IMPL_TD, IFACE_TD),
                     OTHER_CLASS_TD: (OTHER_CLASS_TD,),
                     STRUCT_TD: (STRUCT_TD,)}
    ch = dict(chain or default_chain)

    def _closed_key(ty):
        return None if ty is None else ('t', ty)

    def _abi_known(ty):
        return ty is not None

    il = NS(types=types,
            _type_enum=lambda t: (t[1] >> 16) & 0xFF if t else 0,
            _closed_type_key=_closed_key,
            _subst_closed=lambda ty, ca, mi: ty,
            _return_abi_is_known=_abi_known,
            returns_sret=lambda ty: False,
            base_chain_tds=lambda tdi: ch.get(tdi, (tdi,)),
            type_name=lambda ty: 'object')
    meta = NS(typedefs=tds, methods=world, interfaces=interfaces,
              method_params=lambda m: list(getattr(m, '_params', ())))
    lift = Lifter.__new__(Lifter)
    lift.il = il
    lift.meta = meta
    lift.dry = False
    lift._td_of = _td_of
    lift._generic_class_args = lambda ty: None
    lift._class_type_subst = lambda ty: ty
    lift._type_hints = {}
    for k, v in (hooks or {}).items():
        setattr(lift, k, v)
    return lift


def _args(recv, iface=None, slot=SLOT):
    return [recv, iface if iface is not None else Expr('typeof(ISpringBoneLogic)',
                                                      IFACE_TY, 'klass'),
            Expr(str(slot), None, 'int')]


def _recv(text='this.logic', ty=IMPL_TY, unk=False):
    e = Expr(text, ty, 'obj') if ty is not None else Expr(text, None, 'obj')
    if unk:
        e._unk = True
    return e


# ------------------------------------------------ the classification itself


def test_interface_typed_receiver_is_proven():
    lift = _stub()
    assert _iface_slot_recv_class(lift, _recv('logic1', IFACE_TY), IFACE_TD) == 'proven'


def test_class_receiver_in_the_base_chain_is_proven():
    lift = _stub()
    assert _iface_slot_recv_class(lift, _recv('logic1', IMPL_TY), IFACE_TD) == 'proven'


def test_child_interface_receiver_is_proven():
    lift = _stub()
    assert _iface_slot_recv_class(lift, _recv('v1', CHILD_IFACE_TY),
                                  IFACE_TD) == 'proven'


def test_unrelated_class_receiver_is_proven_only_through_the_shape():
    # a class receiver: the implemented-interface set is not exposed by
    # runtime/types.py, so this is the documented seam. The shape still has to
    # be callable, which `unspellable` refuses.
    lift = _stub()
    assert _iface_slot_recv_class(lift, _recv('o1', OTHER_CLASS_TY), IFACE_TD) == 'proven'


@pytest.mark.parametrize('text,ty', [
    ('v134', None),                     # the round-6 measured class: no type
    ('((byte*)obj5 + 0xf8)[0]', None),
    ('*(t1040 + 0x0)', None),
])
def test_untracked_receiver_is_refused(text, ty):
    lift = _stub()
    assert _iface_slot_recv_class(lift, _recv(text, ty), IFACE_TD) == 'untracked'


def test_entry_seed_receiver_is_refused():
    lift = _stub()
    assert _iface_slot_recv_class(lift, _recv('v9', IMPL_TY, unk=True),
                                  IFACE_TD) == 'entry-seed'


def test_unrelated_interface_receiver_contradicts():
    lift = _stub()
    assert _iface_slot_recv_class(lift, _recv('v90', OTHER_IFACE_TY),
                                  IFACE_TD) == 'contradiction'


def test_value_type_receiver_is_refused():
    lift = _stub()
    assert _iface_slot_recv_class(lift, _recv('s1', STRUCT_TY), IFACE_TD) == 'value-type'


def test_open_and_unreadable_types_are_refused():
    lift = _stub()
    assert _iface_slot_recv_class(lift, _recv('t1', OPEN_TY), IFACE_TD) == 'open'
    lift = _stub()
    lift.il._closed_type_key = lambda ty: None        # nothing closes
    assert _iface_slot_recv_class(lift, _recv('g1', GENERIC_IMPL_TY),
                                  IFACE_TD) == 'open'


@pytest.mark.parametrize('text', ['&s_30', '0', '?', '_', ''])
def test_proved_type_but_unspellable_receiver_is_refused(text):
    lift = _stub()
    assert _iface_slot_recv_class(lift, _recv(text, IMPL_TY), IFACE_TD) == 'unspellable'


def test_missing_receiver_is_refused():
    assert _iface_slot_recv_class(_stub(), None, IFACE_TD) == 'missing'


# -------------------------------- the resolve path itself is gated


def test_resolve_target_accepts_a_proven_receiver():
    lift = _stub()
    got = lift._iface_resolve_target(_args(_recv('this.logic', IMPL_TY)))
    assert got is not None
    mi, class_args, name, rty = got
    assert mi == SLOT and name == 'RGame.ISpringBoneLogic.Verify'
    assert rty == INT_TY


def test_resolve_target_refuses_an_untracked_receiver():
    # THE fix: the member would have been named on a raw deref receiver.
    lift = _stub()
    assert lift._iface_resolve_target(_args(_recv('((byte*)obj5 + 0xf8)[0]', None))) is None
    assert lift._iface_resolve_target(_args(_recv('v134', None))) is None


def test_resolve_target_refuses_an_entry_seed_receiver():
    lift = _stub()
    assert lift._iface_resolve_target(_args(_recv('v9', IMPL_TY, unk=True))) is None


def test_resolve_target_refuses_a_contradicting_interface():
    lift = _stub()
    assert lift._iface_resolve_target(_args(_recv('v90', OTHER_IFACE_TY))) is None


def test_resolve_target_refuses_a_value_type_receiver():
    lift = _stub()
    assert lift._iface_resolve_target(_args(_recv('s1', STRUCT_TY))) is None


def test_resolve_target_still_declines_everything_it_did_before():
    lift = _stub()
    recv = _recv('logic1', IMPL_TY)
    # a non-interface klass argument
    assert lift._iface_resolve_target(
        [recv, Expr('obj43', (9, 0x0f << 16), 'ptr'), Expr('2', None, 'int')]) is None
    # an out-of-range slot
    assert lift._iface_resolve_target(_args(recv, slot=99)) is None
    # a non-literal slot
    assert lift._iface_resolve_target(
        [recv, Expr('typeof(ISpringBoneLogic)', IFACE_TY, 'klass'),
         Expr('v1641', None, 'int')]) is None
    # too few argument registers
    assert lift._iface_resolve_target([recv]) is None


def test_static_and_dotted_member_rows_still_decline():
    lift = _stub()
    lift.meta.methods[SLOT].is_static = True
    assert lift._iface_resolve_target(_args(_recv('logic1', IMPL_TY))) is None
    lift = _stub()
    lift.meta.methods[SLOT].name = 'System.Threading.Tasks.Sources.IValueTaskSource.GetStatus'
    assert lift._iface_resolve_target(_args(_recv('logic1', IMPL_TY))) is None


def test_the_gate_is_what_refuses_them():
    # Removing the gate would accept every refused site above: that is the
    # regression these tests exist to prevent.
    lift = _stub()
    bad = _args(_recv('((byte*)obj5 + 0xf8)[0]', None))
    assert lift._iface_resolve_target(bad) is None
    import il2cpp.lifter.calls as callsmod
    live = callsmod._iface_slot_recv_class
    try:
        callsmod._iface_slot_recv_class = lambda lift_, recv, tdi: 'proven'
        assert lift._iface_resolve_target(bad) is not None
    finally:
        callsmod._iface_slot_recv_class = live

# ============ t35 repair: F1 interface closure, F2 shape, F3 seam, F4 provenance


def test_interface_listing_the_resolved_iface_is_admitted_F1():
    """F1: a receiver interface whose `interfaces` table lists the resolved
    interface is proven, even though `base_chain_tds` (the parent chain) never
    reaches it -- the Limbus `IRasterRenderGraphBuilder` case."""
    lift = _stub()
    recv = _recv('holder1', LISTING_IFACE_TY)
    assert _iface_slot_recv_class(lift, recv, IFACE_TD) == 'proven'
    assert IFACE_TD not in chain_of(lift, LISTING_IFACE_TD)


def test_transitive_interface_closure_is_admitted_F1():
    """the closure is transitive: NESTED -> LISTING -> IFACE."""
    lift = _stub()
    recv = _recv('deep1', NESTED_IFACE_TY)
    assert _iface_slot_recv_class(lift, recv, IFACE_TD) == 'proven'


def test_class_listing_the_resolved_iface_is_admitted_F1():
    lift = _stub()
    recv = _recv('impl1', IMPL_LISTING_TY)
    assert _iface_slot_recv_class(lift, recv, IFACE_TD) == 'proven'


def test_unreadable_interfaces_row_keeps_the_conservative_contradiction_F1():
    lift = _stub()
    recv = _recv('bad1', BROKEN_LIST_TY)
    assert _iface_slot_recv_class(lift, recv, IFACE_TD) == 'contradiction'


def test_interface_closure_is_cached_per_il_instance_F1():
    """the closure cache must hang off the Il2Cpp instance, never a module."""
    from il2cpp.lifter.calls import _iface_td_ifaces
    lift = _stub()
    first = _iface_td_ifaces(lift, LISTING_IFACE_TD)
    assert first and IFACE_TD in first
    assert '_iface_td_ifaces_cache' in lift.il.__dict__
    other = _stub()
    assert '_iface_td_ifaces_cache' not in other.il.__dict__
    assert _iface_td_ifaces(other, LISTING_IFACE_TD) == first


def chain_of(lift, tdi):
    return tuple(lift.il.base_chain_tds(tdi))


@pytest.mark.parametrize('text,kind,ok', [
    ('obj5', 'obj', True),                       # bare identifier
    ('this', 'obj', True),
    ('this.logic', 'obj', True),                 # dotted chain
    ('this.Pattern.IPatternScript_8278.state', 'obj', True),
    ('GetArray()[0]', 'obj', True),              # F2: a managed element
    ('arr[i * 2]', 'obj', True),                 # F2b: index arithmetic is C#
    ('((System.Object)obj7)', 'obj', True),      # a reference cast
    ('__accget(this.logic)', 'obj', True),       # accessor sugar unwrap
    ('obj30?.GetValueOrDefault()', 'obj', True),
])
def test_object_expressions_are_admitted_F2(text, kind, ok):
    from il2cpp.lifter.calls import _iface_recv_object
    recv = Expr(text, IMPL_TY, kind)
    assert _iface_recv_object(recv)[0] is ok


@pytest.mark.parametrize('text,kind', [
    ('GetArray()[0]', None),                     # composite, no provenance
    ('arr[i * 2]', None),
    ('((byte*)obj43 + 0x0)[0]', 'obj'),          # byte-pointer deref
    ('*(obj5 + 0x8)', 'obj'),
    ('(t1040 + 0x18)', 'obj'),                   # F4: pointer arithmetic
    ('t1040 + 0x18', 'obj'),
    ('&s_30', 'obj'),
    ('0', 'obj'),
    ('?', 'obj'),
    ('typeof(ISpringBoneLogic)', 'klass'),
    ('(System.IntPtr)obj5', 'obj'),               # a scalar cast
])
def test_non_object_expressions_are_refused_F2_F4(text, kind):
    from il2cpp.lifter.calls import _iface_recv_object
    recv = Expr(text, IMPL_TY, kind)
    assert _iface_recv_object(recv)[0] is False


def test_pointer_arithmetic_with_a_class_type_is_refused_F4():
    """F4: a tracked `ty` is evidence of the value's TYPE, not of the value
    being a C# object expression. `(t1040 + 0x18)` carries a class `ty` and
    must still decline."""
    lift = _stub()
    recv = Expr('(t1040 + 0x18)', IMPL_TY, 'obj')
    assert _iface_slot_recv_class(lift, recv, IFACE_TD) != 'proven'
    assert lift._iface_resolve_target(_args(recv)) is None


def test_managed_element_with_provenance_resolves():
    """the F2 shapes are admitted on the real path when provenance is known."""
    lift = _stub()
    recv = Expr('GetArray()[0]', IMPL_TY, 'obj')
    assert _iface_slot_recv_class(lift, recv, IFACE_TD) == 'proven'
    assert lift._iface_resolve_target(_args(recv)) is not None


def test_unrelated_class_admit_is_the_documented_seam_F3():
    """F3: an unrelated CLASS receiver is admitted, and the docstring of
    `_iface_slot_recv_class` names that unproved leg (no CS1061 proof for a
    class that may not implement the interface)."""
    from il2cpp.lifter.calls import _iface_slot_recv_class as fn
    assert fn(_stub(), _recv('obj9', OTHER_CLASS_TY), IFACE_TD) == 'proven'
    doc = fn.__doc__ or ''
    assert 'CS1061' in doc and 'not fully proved' in doc.lower()

