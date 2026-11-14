"""Adversarial audit of the R5 interface-dispatcher resolution (t3 review).

`tests/test_r5_iface.py` proves the producer's happy paths. This file attacks
the same two functions from the other side. The failure mode it hunts is the
one this repository shipped once before (`Guid.cs` rendering
`ReadOnlySpan<Obi.BurstCollisionMaterial>`): a confidently WRONG member name,
which is worse than the honest `sub_` marker. Every case below therefore
expects a DECLINE unless the member is provably the one the native helper
reaches, and the few positive cases pin the exact argument shape.

The stub mirrors the shape the real fixture's metadata has (limbus-live,
`Cysharp.Threading.Tasks.IUniTaskSource`, typedef 42530), not an idealized
interface: SEVEN rows whose declaration order is

    0 GetStatus(short)              -> UniTaskStatus
    1 OnCompleted(Action,object,short) -> void
    2 GetResult(short)              -> void
    3 UnsafeGetStatus()             -> UniTaskStatus
    4 System.Threading.Tasks.Sources.IValueTaskSource.GetStatus(short)
    5 ...IValueTaskSource.GetResult(short)
    6 ...IValueTaskSource.OnCompleted(...)

so slots 4..6 are the interface's OWN default-implementation rows carrying an
explicit-interface-QUALIFIED metadata name (verified in
`fixtures/unitask/src/.../Runtime/IUniTaskSource.cs`, whose three
`System.Threading.Tasks.Sources.IValueTaskSource.X` members are declared in
that order). Row 1 is multi-parameter and row 3 is nullary, so a slot whose
declared arity disagrees with the helper's forwarded arity is reachable here.

Scope of the audit: `Lifter._param_interface_dispatch`,
`Lifter._nullary_interface_dispatch`, and the `_call` seam they feed
(`_render_args` plus the three downstream helpers that index `arg_exprs` with
the `None` placeholder the r5-2 widening can now produce).

ROUND 2 (repair r5-3) — the three round-1 findings are now ENFORCED, not
xfail-pinned: `_iface_recv_ok` refuses a receiver spelling that cannot carry a
managed instance call (the live CS1061 class), and `_iface_member_name_ok`
refuses dotted explicit-interface-qualified and compiler-generated `<...>` row
names, in BOTH dispatchers. Tests that used to be strict xfails are ordinary
tests here; a regression in either gate turns this file red.
"""
from types import SimpleNamespace as NS

import pytest

from il2cpp import Expr, Il2Cpp, Lifter

# ------------------------------------------------------------------ stub world

# IL2CPP type tuples: (TypeDef index or 0, packed word). Enum at bit 16,
# byref at bit 29 -- the two facts every gate in the resolver reads.
VOID_TY = (0, 0x01 << 16)
BOOL_TY = (0, 0x02 << 16)
INT_TY = (0, 0x08 << 16)
LONG_TY = (0, 0x0a << 16)
SHORT_TY = (0, 0x06 << 16)
FLOAT_TY = (0, 0x0c << 16)
OPEN_TY = (0, 0x13 << 16)                    # open VAR/MVAR: unclosable here
BYREF_SHORT_TY = (0, (0x06 << 16) | (1 << 29))
BYREF_RET_TY = (0, (0x06 << 16) | (1 << 29))
STRUCT_TY = (91, 0x11 << 16)                 # a valuetype (sret candidate)

TYPES = [VOID_TY, BOOL_TY, INT_TY, LONG_TY, SHORT_TY, FLOAT_TY, OPEN_TY,
         BYREF_SHORT_TY, BYREF_RET_TY, STRUCT_TY]
(VOID_TI, BOOL_TI, INT_TI, LONG_TI, SHORT_TI, FLOAT_TI, OPEN_TI, BYREF_TI,
 BYREF_RET_TI, STRUCT_TI) = range(10)

IFACE_FLAGS = 0xa1            # 0x20 = TypeAttributes.Interface
CLASS_FLAGS = 0x81            # abstract class: no interface bit
ABSTRACT_FLAGS = 0x80         # abstract, NOT an interface
VALUETYPE_FLAGS = 0x101

CHILD_TD = 42                 # the dispatched interface
PARENT_TD = 43                # an interface it does not redeclare
LATE_TD = 44                  # a two-row interface with a neighbour below it
CHILD_MS = 500                # td.method_start: slot S -> row 500 + S
PARENT_MS = 600
LATE_MS = 700

CHILD_TY = (CHILD_TD, 0x15 << 16)
PARENT_TY = (PARENT_TD, 0x15 << 16)
LATE_TY = (LATE_TD, 0x15 << 16)
RECV_TY = (77, 0x12 << 16)

# child slot indices, by name
GETSTATUS, ONCOMPLETED, GETRESULT, UNSAFE, QUALIFIED_GETSTATUS, \
    CLONE_ROW, STORE2 = 0, 1, 2, 3, 4, 5, 6


def _row(index, name, ret_ti, params, *, static=False, declaring=CHILD_TD):
    return NS(index=index, name=name, return_type=ret_ti,
              param_count=len(params), is_static=static, declaring=declaring,
              generic_container=-1,
              _params=[NS(name='p%d' % k, type=t) for k, t in enumerate(params)])


def _rows():
    return {
        CHILD_MS + GETSTATUS: _row(CHILD_MS + GETSTATUS, 'GetStatus', INT_TI, [SHORT_TI]),
        CHILD_MS + ONCOMPLETED: _row(CHILD_MS + ONCOMPLETED, 'OnCompleted', VOID_TI,
                                     [INT_TI, INT_TI, SHORT_TI]),
        CHILD_MS + GETRESULT: _row(CHILD_MS + GETRESULT, 'GetResult', VOID_TI, [SHORT_TI]),
        CHILD_MS + UNSAFE: _row(CHILD_MS + UNSAFE, 'UnsafeGetStatus', INT_TI, []),
        CHILD_MS + QUALIFIED_GETSTATUS: _row(
            CHILD_MS + QUALIFIED_GETSTATUS,
            'System.Threading.Tasks.Sources.IValueTaskSource.GetStatus', INT_TI,
            [SHORT_TI]),
        CHILD_MS + CLONE_ROW: _row(CHILD_MS + CLONE_ROW, '<Clone>$', INT_TI, []),
        CHILD_MS + STORE2: _row(CHILD_MS + STORE2, 'Store', VOID_TI, [INT_TI, INT_TI]),
        # the parent's own rows, and a neighbour that shares the row space
        PARENT_MS + 0: _row(PARENT_MS + 0, 'Init', VOID_TI, [], declaring=PARENT_TD),
        PARENT_MS + 1: _row(PARENT_MS + 1, 'Start', VOID_TI, [], declaring=PARENT_TD),
        LATE_MS + 0: _row(LATE_MS + 0, 'LateA', VOID_TI, [], declaring=LATE_TD),
        LATE_MS + 1: _row(LATE_MS + 1, 'LateB', VOID_TI, [], declaring=LATE_TD),
        # a perfectly good method immediately AFTER `LateB`, in another typedef:
        # a slot that indexes past `method_count` must never land on it.
        LATE_MS + 2: _row(LATE_MS + 2, 'Neighbour', VOID_TI, [], declaring=PARENT_TD),
    }


class _Stub:
    """A `Lifter` carrying only what the two resolvers and the seam read."""

    def __init__(self, *, arity=1, child_flags=IFACE_FLAGS, child_mc=7,
                 rows=None, close_returns=True, sret=(), byref_abi=False,
                 stack=None, chain=None):
        world = [NS(index=i, name='', return_type=VOID_TI, param_count=0,
                    is_static=False, declaring=0, generic_container=-1, _params=[])
                 for i in range(LATE_MS + 16)]
        for i, r in (rows if rows is not None else _rows()).items():
            world[i] = r
        self.row_count = len(world)
        self.world = world
        self.types = list(TYPES)

        def _mk_td(index, name, flags, ms, mc):
            return NS(index=index, namespace='', name=name, flags=flags,
                      method_start=ms, method_count=mc, is_valuetype=False,
                      parent=-1)

        tds = [NS(index=i, namespace='', name='T%d' % i, flags=0, method_count=0,
                  method_start=0, is_valuetype=False, parent=-1)
               for i in range(128)]
        tds[CHILD_TD] = _mk_td(CHILD_TD, 'IChild', child_flags, CHILD_MS, child_mc)
        tds[PARENT_TD] = _mk_td(PARENT_TD, 'IParent', IFACE_FLAGS, PARENT_MS, 2)
        tds[LATE_TD] = _mk_td(LATE_TD, 'ILate', IFACE_FLAGS, LATE_MS, 2)
        self.tds = tds
        self.child_mc = child_mc
        self.chain = dict(chain) if chain else {}

        def _closed_key(ty):
            if ty is None or ty is OPEN_TY:
                return None
            return ('t', ty)

        def _abi_known(ty):
            if ty is None:
                return False
            if (ty[1] >> 29) & 1:
                return byref_abi            # the real rule: byref returns decline
            return True

        self.il = NS(
            types=self.types,
            _type_enum=lambda t: (t[1] >> 16) & 0xFF if t else 0,
            _closed_type_key=_closed_key,
            _subst_closed=lambda ty, ca, mi: ty if close_returns else None,
            _return_abi_is_known=_abi_known,
            returns_sret=lambda ty: ty in tuple(sret),
            instance_field_chain=lambda tdi: self.chain,
            _sf_field_size=lambda ty, off: 8,
            type_name=lambda ty: 'System.IntPtr',
        )
        self.meta = NS(typedefs=tds, methods=world,
                       method_params=lambda m: list(getattr(m, '_params', ())))
        self.lift = Lifter.__new__(Lifter)
        self.lift.il = self.il
        self.lift.meta = self.meta
        self.lift._iface_arity = lambda target: arity
        self.lift._td_of = self._td_of
        self.lift._generic_class_args = lambda ty: None
        self.lift._type_hints = {}
        self.lift._aggregate_phi_types = {}
        self.lift._class_type_subst = lambda ty: ty
        self.lift._is_entry_byref = lambda e: False
        self.lift.rsp_delta = 0x20
        self.lift.stack_values = {}
        self.lift.stack_map = {}
        self.lift.slot_types = {}
        # the nullary resolver's byte-template arm reads the helper's body when
        # the structural arity is not 0; an unreadable body must decline.
        self.lift.bin = NS(read=lambda va, n: None)
        self.stack_calls = []
        stack = stack or {}

        def _stack_piece(addr, width, ty):
            self.stack_calls.append((addr, width, ty))
            return stack.get(addr)

        self.lift._stack_piece = _stack_piece

    def _td_of(self, ty):
        if isinstance(ty, tuple) and ty[0] in (CHILD_TD, PARENT_TD, LATE_TD):
            return ty[0]
        return None

    # ---- the two resolvers under audit
    def param(self, arg_exprs, arity=1, target=0x180013b50):
        self.lift._iface_arity = lambda t: arity
        return self.lift._param_interface_dispatch(target, arg_exprs)

    def nullary(self, arg_exprs, arity=0, target=0x1800031d0):
        self.lift._iface_arity = lambda t: arity
        return self.lift._nullary_interface_dispatch(target, arg_exprs)


def _slot(text):
    return Expr(str(text), None, 'int')


def _iface(ty=CHILD_TY, text='typeof(IChild)'):
    return Expr(text, ty, 'klass')


def _recv():
    return Expr('awaiter2', RECV_TY, 'obj')


def _args(slot, r9=None, ty=CHILD_TY, text='typeof(IChild)'):
    return [_slot(slot), _iface(ty, text), _recv(), r9]


def _lost():
    """R9 as the unmodelled packed-lane extraction leaves it: no value at all."""
    return None


def _seed_unknown():
    """R9 still holding the entry/post-clobber seed (`_fresh_unknowns`)."""
    e = Expr('v99', None, '?')
    e._unk = True
    return e


def _merged_local(ty=None):
    """A merged `default`-poisoned local: a real name, kind '?'."""
    return Expr('action1', ty, '?')


# ============================================================== 1. slot bounds


def test_slot_zero_resolves_the_first_row():
    st = _Stub()
    got = st.param(_args(0, Expr('num3', SHORT_TY, 'int')))
    assert got is not None
    assert got[0] == CHILD_MS + GETSTATUS
    assert st.meta.methods[got[0]].name == 'GetStatus'


def test_slot_literal_may_be_hex_and_still_names_the_row():
    st = _Stub()
    got = st.param([_slot('0x2'), _iface(), _recv(), Expr('num3', SHORT_TY, 'int')])
    assert got is not None and got[0] == CHILD_MS + GETRESULT


def test_last_slot_admits_a_multi_parameter_member():
    # slot 6 (`Store(int,int)`) is the last row: it may only resolve once the
    # stack homes for params 1.. are proved, never with a fabricated list.
    st = _Stub()
    assert st.param(_args(6, _lost())) is None
    st2 = _Stub(stack={0x40: Expr('s_28', INT_TY, 'local')})
    got = st2.param(_args(6, _lost()))
    assert got is not None and got[0] == CHILD_MS + STORE2
    assert len(got) == 5, 'receiver + forwarded arg + one stack argument'
    assert got[3] is None and got[4].text == 's_28'


def test_slot_equal_to_method_count_declines():
    st = _Stub()
    for resolver in (st.param, st.nullary):
        assert resolver(_args(st.child_mc, _lost())) is None


def test_slot_beyond_method_count_declines():
    st = _Stub()
    for bad in (7, 8, 9, 100):
        assert st.param(_args(bad, _lost())) is None, bad
        assert st.nullary(_args(bad)[:3]) is None, bad


def test_slot_past_the_16_bit_ceiling_declines():
    st = _Stub()
    for bad in (0x10000, 0x10001, 0x7FFFFFFFFFFF):
        assert st.param(_args(bad, _lost())) is None, bad
    # 0xffff is inside the literal's own bound but far outside method_count
    assert st.param(_args(0xffff, _lost())) is None


def test_negative_slot_declines():
    st = _Stub()
    for bad in ('-1', '-0x4', '- 2'):
        assert st.param(_args(bad, _lost())) is None, bad


def test_slot_beyond_a_small_interface_never_walks_into_the_next_row():
    # `ILate` has two rows; row 702 belongs to another typedef and is a valid
    # method. Slot 2 of ILate must decline, not read the neighbour.
    st = _Stub()
    got = st.param(_args(0, _lost(), ty=LATE_TY, text='typeof(ILate)'))
    assert got is not None and got[0] == LATE_MS
    st.lift._td_of = lambda ty: LATE_TD if isinstance(ty, tuple) else None
    for bad in (2, 3):
        assert st.param(_args(bad, _lost(), ty=LATE_TY, text='typeof(ILate)')) is None, bad


# ============================================== 2. rows that are not callable


def test_abstract_class_row_declines():
    for flags in (ABSTRACT_FLAGS, CLASS_FLAGS, 0x101, 0x01):
        st = _Stub(child_flags=flags)
        assert st.param(_args(2, _lost())) is None, hex(flags)
        assert st.nullary(_args(3)[:3]) is None, hex(flags)


def test_interface_bit_alone_is_the_gate():
    # 0x21 = interface + a flag bit: still an interface, still resolvable.
    st = _Stub(child_flags=0x21)
    assert st.param(_args(2, _lost())) is not None


def test_static_member_at_the_slot_declines():
    rows = dict(_rows())
    rows[CHILD_MS + GETRESULT] = _row(CHILD_MS + GETRESULT, 'GetResult', VOID_TI,
                                      [SHORT_TI], static=True)
    st = _Stub(rows=rows)
    assert st.param(_args(2, _lost())) is None
    rows[CHILD_MS + UNSAFE] = _row(CHILD_MS + UNSAFE, 'UnsafeGetStatus', INT_TI, [],
                                   static=True)
    st = _Stub(rows=rows)
    assert st.nullary(_args(3)[:3]) is None


def test_unreadable_return_row_declines():
    rows = dict(_rows())
    rows[CHILD_MS + GETRESULT] = _row(CHILD_MS + GETRESULT, 'GetResult', 999, [SHORT_TI])
    st = _Stub(rows=rows)
    assert st.param(_args(2, _lost())) is None


def test_non_literal_and_opaque_inputs_decline():
    st = _Stub()
    # slot in a register: the helper's own index is not a literal
    non_lit = [Expr('v1641', None, 'int'), _iface(), _recv(), _lost()]
    assert st.param(non_lit) is None
    # interface klass arrived in a local instead of an inline `typeof(...)`
    opaque = Expr('obj43', (9, 0x0f << 16), 'ptr')
    assert st.param([_slot(2), opaque, _recv(), _lost()]) is None
    # a class handle is not the interface proof either
    notype = Expr('0', None, 'int')
    assert st.param([_slot(2), notype, _recv(), _lost()]) is None
    # too few argument registers to hold the triple
    assert st.param([_slot(2), _iface(), _recv()]) is None


def test_receiver_is_required():
    st = _Stub()
    assert st.param([_slot(2), _iface(), None, _lost()]) is None
    assert st.nullary([_slot(3), _iface(), None]) is None


def test_arity_two_helper_is_not_a_forwarder():
    # Only 0 and 1 are admissible structural arities; anything else declines.
    st = _Stub()
    assert st.param(_args(2, _lost()), arity=2) is None
    assert st.nullary(_args(3)[:3], arity=2) is None


# ======================================================== 3. return ABI shapes


def test_open_generic_return_declines():
    rows = dict(_rows())
    rows[CHILD_MS + GETRESULT] = _row(CHILD_MS + GETRESULT, 'GetResult', OPEN_TI,
                                      [SHORT_TI])
    assert _Stub(rows=rows, close_returns=False).param(_args(2, _lost())) is None


def test_sret_return_declines():
    rows = dict(_rows())
    rows[CHILD_MS + GETRESULT] = _row(CHILD_MS + GETRESULT, 'GetResult', STRUCT_TI,
                                      [SHORT_TI])
    assert _Stub(rows=rows, sret=(STRUCT_TY,)).param(_args(2, _lost())) is None
    assert _Stub(rows=rows).nullary(_args(3)[:3]) is not None   # control: void ok


def test_byref_return_declines():
    rows = dict(_rows())
    rows[CHILD_MS + GETRESULT] = _row(CHILD_MS + GETRESULT, 'GetResult', BYREF_RET_TI,
                                      [SHORT_TI])
    assert _Stub(rows=rows).param(_args(2, _lost())) is None


def test_byref_parameter_declines():
    rows = dict(_rows())
    rows[CHILD_MS + GETRESULT] = _row(CHILD_MS + GETRESULT, 'GetResult', VOID_TI,
                                      [BYREF_TI])
    assert _Stub(rows=rows).param(_args(2, _lost())) is None


def test_void_nullary_member_resolves_through_the_nullary_helper():
    st = _Stub()
    got = st.nullary([_slot(3), _iface(), _recv()])
    assert got is not None and got[0] == CHILD_MS + UNSAFE
    assert len(got) == 3


def test_nullary_helper_never_admits_a_parameterized_member():
    # The arity-0 helper does not read R9, so a member that declares a
    # parameter can never be reached through it -- even slot 0 / slot 2.
    st = _Stub()
    for slot in (0, 1, 2, 4, 6):
        assert st.nullary([_slot(slot), _iface(), _recv()]) is None, slot


# ==================================================== 4. argument fidelity


def test_lost_r9_keeps_exactly_one_argument():
    st = _Stub()
    got = st.param(_args(2, _lost()))
    assert got is not None
    assert len(got) == 4 and got[3] is None


def test_zero_parameter_slot_drops_the_spray_at_both_arities():
    # Slot 3 declares no parameter. The arity-1 helper forwards R9 anyway (it
    # always does), so the two resolutions must agree: no argument, same row.
    st1, st0 = _Stub(), _Stub()
    a = st1.param(_args(3, _lost()))
    b = st0.nullary([_slot(3), _iface(), _recv()])
    assert a is not None and b is not None
    assert a[0] == b[0] == CHILD_MS + UNSAFE
    assert len(a) == len(b) == 3


def test_argument_count_matches_the_declared_parameter_count():
    # The off-by-one attack, generalized: one rendered argument per declared
    # parameter, no more (a stale register) and no fewer (a dropped one).
    # Only rows the name gate admits belong here: the qualified
    # default-implementation row and the `<Clone>$` row are required to
    # DECLINE by the two spelling tests below, so asserting a resolution for
    # them here would make this file contradict itself.
    st = _Stub(stack={0x40: Expr('s_28', INT_TY, 'local')})
    for slot, want_params in ((GETSTATUS, 1), (GETRESULT, 1), (UNSAFE, 0),
                              (STORE2, 2)):
        got = st.param(_args(slot, _lost()))
        assert got is not None, slot
        rendered = len(got) - 3          # mi, recv, rty are not arguments
        assert got[0] == CHILD_MS + slot
        assert rendered == want_params, (slot, rendered, want_params)
        assert st.meta.methods[got[0]].param_count == want_params


def test_unnameable_rows_carry_no_arguments_because_they_carry_no_call():
    # The two rows slot 4 / slot 5 name are unnameable (F2/F3), so the
    # argument-shape question never arises for them: the site keeps its
    # byte-identical `sub_` form, whose argument list is the raw register
    # spray. Pin the decline at the arity level too -- a lost R9 must not
    # turn an unnameable row into a resolution with or without arguments.
    st = _Stub()
    for slot in (QUALIFIED_GETSTATUS, CLONE_ROW):
        assert st.param(_args(slot, _lost())) is None, slot
        assert st.param(_args(slot, Expr('num3', SHORT_TY, 'int'))) is None, slot
        # the same rows through the nullary twin, where no R9 exists at all
        st0 = _Stub()
        assert st0.nullary([_slot(slot), _iface(), _recv()]) is None, slot


def test_real_r9_value_is_preserved_verbatim():
    st = _Stub()
    arg = Expr('num3', SHORT_TY, 'int')
    got = st.param(_args(2, arg))
    assert got is not None and got[3] is arg


def test_merged_default_local_with_matching_type_is_preserved():
    st = _Stub()
    arg = _merged_local(SHORT_TY)
    got = st.param(_args(2, arg))
    assert got is not None and got[3] is arg


def test_merged_local_whose_type_does_not_close_declines():
    st = _Stub()
    assert st.param(_args(2, _merged_local(None))) is None
    assert st.param(_args(2, _merged_local(INT_TY))) is None


def test_unspellable_r9_declines():
    # 'the lifter produced a value and could not spell it' is NOT the lost
    # case: those keep the landed decline.
    for text in ('?', '_', '', '   '):
        st = _Stub()
        assert st.param(_args(2, Expr(text, None, 'obj'))) is None, repr(text)


def test_lost_r9_cannot_claim_a_float_parameter():
    rows = dict(_rows())
    rows[CHILD_MS + GETRESULT] = _row(CHILD_MS + GETRESULT, 'GetResult', VOID_TI,
                                      [FLOAT_TI])
    assert _Stub(rows=rows).param(_args(2, _lost())) is None


def test_lost_r9_cannot_claim_a_struct_parameter():
    rows = dict(_rows())
    rows[CHILD_MS + GETRESULT] = _row(CHILD_MS + GETRESULT, 'GetResult', VOID_TI,
                                      [STRUCT_TI])
    assert _Stub(rows=rows).param(_args(2, _lost())) is None


def test_gpr_class_gate_reads_parameter_zero_not_one():
    # A float FIRST parameter cannot travel in R9, so the placeholder is not
    # that argument. The gate must fire before the stack walk ever runs.
    rows = dict(_rows())
    rows[CHILD_MS + STORE2] = _row(CHILD_MS + STORE2, 'Store', VOID_TI,
                                   [FLOAT_TI, INT_TI])
    st = _Stub(rows=rows, stack={0x40: Expr('s_28', INT_TY, 'local')})
    assert st.param(_args(STORE2, _lost())) is None
    assert st.stack_calls == [], 'the parameter-0 class gate must decide first'
    # and with an INT first parameter the stack walk IS what decides
    st2 = _Stub(stack={0x40: Expr('s_28', INT_TY, 'local')})
    assert st2.param(_args(STORE2, _lost())) is not None
    assert len(st2.stack_calls) == 1


def test_floats_in_stack_homes_decline():
    # params 1.. travel in stack homes; a float one is not a GPR word there.
    rows = dict(_rows())
    rows[CHILD_MS + STORE2] = _row(CHILD_MS + STORE2, 'Store', VOID_TI,
                                   [INT_TI, FLOAT_TI])
    st = _Stub(rows=rows, stack={0x40: Expr('s_28', FLOAT_TY, 'float')})
    assert st.param(_args(STORE2, _lost())) is None


# ======================================================== 5. member spelling


def test_resolved_member_is_spelled_by_method_simple_name():
    # `_call` names the member with `Il2Cpp.method_simple_name(mi)`, the same
    # function a direct call uses -- so the recovered member can never be
    # spelled differently from the identical direct call.
    st = _Stub()
    got = st.param(_args(0, Expr('num3', SHORT_TY, 'int')))
    fake_il = NS(meta=NS(typedefs=st.tds, methods=st.world))
    assert Il2Cpp.method_simple_name(fake_il, got[0]) == 'IChild.GetStatus'


def test_qualified_default_implementation_row_must_not_name_a_member():
    # ENFORCED (was round-1 finding F2). Slot 4 of the real IUniTaskSource is
    # its own default implementation declared with an explicit-interface-
    # qualified metadata name; `method_simple_name` would spell
    # `recv.System.Threading.Tasks.Sources.IValueTaskSource.GetStatus(x)`, a
    # member chain the receiver has no member for. `_iface_resolve_target`
    # always refused these rows; `_iface_member_name_ok` now refuses them in
    # both dispatchers.
    st = _Stub()
    assert st.param(_args(QUALIFIED_GETSTATUS, _lost())) is None
    assert st.param(_args(QUALIFIED_GETSTATUS,
                          Expr('num3', SHORT_TY, 'int'))) is None
    # the nullary twin is gated too: give it the dotted row at a nullary slot
    rows = dict(_rows())
    rows[CHILD_MS + UNSAFE] = _row(
        CHILD_MS + UNSAFE,
        'System.Threading.Tasks.Sources.IValueTaskSource.GetStatus', INT_TI, [])
    st1 = _Stub(rows=rows)
    assert st1.nullary([_slot(UNSAFE), _iface(), _recv()]) is None
    # a plain row at the same slot still resolves: the gate rejects the shape,
    # not the slot.
    assert _Stub().nullary([_slot(UNSAFE), _iface(), _recv()]) is not None


def test_compiler_generated_row_name_must_not_name_a_member():
    # ENFORCED (was round-1 finding F3): `recv.<Clone>$(...)` is not even a
    # legal identifier.
    st = _Stub()
    assert st.param(_args(CLONE_ROW, _lost())) is None
    rows = dict(_rows())
    for bad in ('<Clone>$', '<>n__FabricatedMethod', '<get_X>b__0_0'):
        rows[CHILD_MS + UNSAFE] = _row(CHILD_MS + UNSAFE, bad, INT_TI, [])
        st1 = _Stub(rows=rows)
        assert st1.nullary([_slot(UNSAFE), _iface(), _recv()]) is None, bad
    # leading-dot metadata spellings (`.ctor` style) are NOT compiler-generated
    # member names; the gate must not reject them on shape alone.
    rows[CHILD_MS + UNSAFE] = _row(CHILD_MS + UNSAFE, '.Weird', INT_TI, [])
    assert _Stub(rows=rows).nullary(
        [_slot(UNSAFE), _iface(), _recv()]) is not None


def test_a_receiver_that_is_not_a_managed_value_must_decline():
    # ENFORCED (was round-1 finding F1, the live CS1061 class): the dispatcher
    # proves R8 IS the receiver, never that its spelling can carry a managed
    # instance call. `(((byte*)objN + 0x0)[0]).GetStatus(default)` is a call on
    # a `byte`; the pre-fix `sub_` form printed the same expression as a legal
    # ARGUMENT, so declining keeps both honesty and recompilability.
    bad_receivers = (
        Expr('((byte*)obj43 + 0x0)[0]', None, 'obj'),   # the measured F1 shape
        Expr('((byte*)obj43)[8]', None, 'obj'),         # same, other index
        Expr('*(obj5 + 0x8)', None, 'ptr'),             # explicit deref
        Expr('&s_30', None, 'ptr'),                     # an address
        Expr('0', None, 'int'),                         # bare literal
        Expr('16', None, 'int'),                        # folded pointer constant
        Expr('0x20', None, 'int'),
        Expr('-1', None, 'int'),
        Expr('.5', None, 'float'),
        Expr('?', None, '?'),                           # unspellable
        Expr('_', None, 'obj'),                         # lost-value placeholder
        Expr('', None, 'obj'),
        Expr('   ', None, 'obj'),
        Expr('null', None, 'null'),
        Expr('true', None, 'int'),
        Expr('false', None, 'int'),
        Expr('typeof(IChild)', None, 'klass'),
        Expr('"a string"', None, 'str'),
        Expr("'c'", None, 'int'),
    )
    for recv in bad_receivers:
        st = _Stub()
        assert st.param([_slot(2), _iface(), recv, _lost()]) is None, recv.text
        st = _Stub()
        assert st.nullary([_slot(3), _iface(), recv]) is None, recv.text
    # an entry seed is a never-written register: same decline, both twins
    seed = Expr('v103', None, 'float')
    seed._unk = True
    assert _Stub().param([_slot(2), _iface(), seed, _lost()]) is None
    st = _Stub()
    assert st.nullary([_slot(3), _iface(), seed]) is None


def test_a_managed_receiver_still_resolves_whatever_its_stale_kind():
    # The gate is deliberately NOT keyed on `Expr.kind`: R8 is seated by
    # `movq r8,xmm6`, so a perfectly good managed receiver carries the stale
    # XMM kind `float` on real sites, and a `byte`-deref receiver can carry any
    # kind at all. Text is the discriminator; kind is not. This test pins both
    # halves of that argument.
    clean = ('awaiter2', 'uniTask1', 'this.task', 'obj22[num2]',
             '((System.Object)obj7)', 'obj30?.GetValueOrDefault()',
             'obj30?.GetResult(num2)', '__field_source', 's_40')
    for text in clean:
        for kind in ('obj', 'float', 'int', '?', 'local'):
            st = _Stub()
            got = st.param([_slot(2), _iface(), Expr(text, RECV_TY, kind),
                            _lost()])
            assert got is not None, (text, kind)
            assert got[1].text == text
    for kind in ('obj', 'float', 'int', 'ptr'):
        st = _Stub()
        deref = Expr('((byte*)obj43 + 0x0)[0]', None, kind)
        assert st.param([_slot(2), _iface(), deref, _lost()]) is None, kind


def test_receiver_gate_cost_is_only_unspellable_shapes():
    # The decline must never cost a spellable managed receiver: the two shapes
    # a real site actually produces (`awaiter2` from the movq extraction, and a
    # dotted member or call result) all still resolve, so the F1 fix is a
    # narrow decline rather than a blanket one.
    for text in ('awaiter2', 'this.task', 'obj30?.GetResult(num2)',
                 'obj22[num2]'):
        st = _Stub()
        assert st.param([_slot(2), _iface(), Expr(text, RECV_TY, 'obj'),
                         Expr('num3', SHORT_TY, 'int')]) is not None, text


# ============================== 6. the `None` placeholder at the _call seam


def test_placeholder_renders_default_and_arity_zero_renders_nothing():
    assert Lifter._render_args(['awaiter2', '_']) == 'awaiter2, default'
    assert Lifter._render_args(['awaiter2']) == 'awaiter2'


def test_placeholder_survives_arg_type_hinting():
    # `_call` hands `[recv, None]` to `_hint_arg_types` for a resolved
    # dispatcher. A None there must not raise and must not invent a hint for
    # an identifier (only the inert `_` sentinel key).
    st = _Stub()
    mi = CHILD_MS + GETSTATUS
    args = ['awaiter2', '_']
    st.lift._hint_arg_types(args, [_recv(), None], mi, INT_TY)
    assert args == ['awaiter2', '_']
    assert 'awaiter2' not in st.lift._type_hints
    assert '_' not in st.lift._type_hints, 'a placeholder is not a local to type'


def test_placeholder_survives_float_lane_materialization():
    st = _Stub()
    mi = CHILD_MS + GETSTATUS
    out = ['awaiter2', '_']
    assert st.lift._materialize_float_lanes(
        out, [_recv(), None], st.meta.methods[mi], INT_TY) == ['awaiter2', '_']


def test_placeholder_survives_byref_slot_kill():
    st = _Stub()
    mi = CHILD_MS + GETSTATUS
    st.lift._kill_byref_slots(mi, INT_TY, [_recv(), None])   # must not raise


def test_placeholder_survives_a_whole_argument_render():
    st = _Stub()
    got = st.param(_args(2, _lost()))
    args = [got[1].text] + [('_' if a is None else a.text) for a in got[3:]]
    assert Lifter._render_args(args) == 'awaiter2, default'

