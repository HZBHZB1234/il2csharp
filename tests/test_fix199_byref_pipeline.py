"""Fix 199: the out/ref argument pipeline keeps its modifier and its write.

Two independent defects, one symptom -- `TryGetValue(id, &obj3)` followed by
`return 0;` (mi 119774/119776 PersonalityCompanionStaticDataList; the same
shape in BatonPassManager's three getters):

  B-1  `_class_type_subst` replaces a parameter's whole Il2CppType tuple
       with the call's closed class argument, so `out TValue`
       (1216, 0x20130002) becomes the bare pointee (22770, 0x120000). Every
       consumer that asked the SUBSTITUTED type "is this byref / is it out"
       then answered no and the raw `&` survived. The ABI facts belong to
       the DECLARED parameter row, so `_class_type_subst_param` re-attaches
       them after the substitution.

  B-2  `_kill_byref_slots` computed the written width from
       `_sf_field_size(pointee)`. For `out TValue` the pointee is the open
       VAR, whose width is only knowable through the call's own closed
       instantiation, so it returned None, `_stack_store` never ran, and the
       post-call `mov rax,[rsp+30h]` re-read the pre-call 0.

Decline-by-default is preserved throughout: an open generic (no closed
instantiation), an MVAR, or a parameter whose substitution is not provable
keeps today's exact behavior.
"""
from types import SimpleNamespace as NS

import pytest

from il2cpp import Expr, Lifter, MethodDef, ParamDef
from il2cpp.expr import _param_abi_keep
from il2cpp.runtime.fields import _FieldsMixin


# --- type tuples -------------------------------------------------------
# low 16 bits of an Il2CppType: ParamAttributes (2 = Out) on a param row
BYREF = 1 << 29
VAR = 0x13 << 16
MVAR = 0x1e << 16
INT = 0x08 << 16

VAR_KEY = (0, VAR)                       # TKey,   generic parameter 0
VAR_VALUE_OUT = (1, VAR | BYREF | 2)     # out TValue, generic parameter 1
VAR_VALUE_REF = (1, VAR | BYREF | 0)     # ref TValue
VAR_VALUE_IN = (1, VAR)                  # TValue by value
MVAR_VALUE = (1, MVAR | BYREF | 2)       # method-parameter MVAR: unprovable

CLOSED_INT = (0, INT)
CLOSED_STRING = (500, 0x12 << 16)


def _closed_width(il, ty, depth, args, sizes):
    """`_sf_field_size_closed` over the stub size table (test double)."""
    te = (ty[1] >> 16) & 0xFF if isinstance(ty, tuple) else 0
    if te in (0x13, 0x1E) and args:
        ordinal = 1 if ty[0] else 0
        if ordinal < len(args):
            closed = args[ordinal]
            if isinstance(closed, tuple) and ((closed[1] >> 16) & 0xFF) not in (
                    0x13, 0x1E):
                return sizes.get(closed)
        return None
    return sizes.get(ty)


def make_lifter(params, *, returns=(0, 0x01 << 16), class_args=None,
                static=False, stack_sizes=None):
    """A call-site lifter with one resolved callee and no native decoding.

    `stack_sizes` maps a type tuple to the width `_sf_field_size` reports;
    a tuple absent from it reports None, which is the decline case.
    """
    m = MethodDef(0, 'TryGetValue', 0, 0, 0, -1, 1,
                  0x10 if static else 0, 0, 0, len(params))
    meta = NS(
        methods=[m],
        typedefs=[NS(name='Dictionary', namespace='', is_valuetype=False,
                     generic_container=0)],
        # [gi] -> (index, name, constraint_start, constraint_count,
        #          ORDINAL, ...) -- only slot 4 is read by the subst
        generic_parameters=[(0, 'TKey', 0, 0, 0),
                            (1, 'TValue', 0, 0, 1)],
        # types[0] is the return; parameter i's row is types[i + 1]
        method_params=lambda method: [ParamDef('p%d' % i, i + 1, i + 1)
                                      for i in range(len(params))],
    )
    il = NS(
        meta=meta,
        types=[returns] + list(params),
        returns_sret=lambda ty: False,
        _type_enum=lambda ty: ((ty[1] >> 16) & 0xFF) if ty else 0,
        type_from_ptr=lambda ptr: None,
    )
    sizes = stack_sizes or {}
    il._sf_field_size = lambda ty, depth: sizes.get(ty)
    il._sf_field_size_closed = (
        lambda ty, depth, args: sizes.get(ty) if not args
        else _closed_width(il, ty, depth, args, sizes))
    lift = Lifter.__new__(Lifter)
    lift.il, lift.meta = il, meta
    lift.regs = {}
    lift.out = []
    lift._type_hints, lift._var_types = {}, {}
    lift.slot_types, lift.stack_map, lift.stack_values = {}, {}, {}
    lift._call_class_args = class_args
    lift._xmm_pending = []
    lift.dry = lift.asm_comments = False
    lift.flags = None
    lift.stack_store_calls = []
    lift._stack_store = lambda start, width, value: (
        lift.stack_store_calls.append((start, width, value)))
    lift._kill_stale = lambda lv: None
    return lift


# --- B-1: the declared parameter's modifier ----------------------------

def test_out_argument_keeps_its_modifier_through_the_closed_substitution():
    """Positive 1: `out TValue` renders `out`, not a raw `&`.

    The declared row says byref + Out; the closed argument (string) says
    nothing about passing convention, and must not erase the declaration.
    """
    lift = make_lifter([VAR_KEY, VAR_VALUE_OUT],
                       class_args=[CLOSED_INT, CLOSED_STRING])
    args = ['this._dict', 'id', '&s_30']
    exprs = [Expr('this._dict', None, 'obj'), Expr('id', CLOSED_INT, 'int'),
             Expr('&s_30', None, 'ptr')]
    lift._hint_arg_types(args, exprs, 0, None)
    assert args == ['this._dict', 'id', 'out s_30']


def test_ref_parameter_stays_ref_and_never_becomes_out():
    """Regression: a [In]-only byref keeps `ref`; out is not a default.

    ParamAttributes live in the same low bits on the declared row, so the
    same re-attachment must not launder a ref into an out.
    """
    lift = make_lifter([VAR_KEY, VAR_VALUE_REF],
                       class_args=[CLOSED_INT, CLOSED_STRING])
    args = ['this._dict', 'id', '&s_30']
    exprs = [Expr('this._dict', None, 'obj'), Expr('id', CLOSED_INT, 'int'),
             Expr('&s_30', None, 'ptr')]
    lift._hint_arg_types(args, exprs, 0, None)
    assert args == ['this._dict', 'id', 'ref s_30']


def test_open_generic_declaration_still_proves_its_own_modifier():
    """`out TValue` is a DECLARATION fact, so it needs no instantiation.

    Before the fix the modifier depended on the substituted type, which is
    why an unclosed call silently fell back to a raw `&`. The byref bit and
    ParamAttributes live on the parameter row itself; an open generic call
    proves them exactly as well as a closed one.
    """
    lift = make_lifter([VAR_KEY, VAR_VALUE_OUT], class_args=None)
    args = ['this._dict', 'id', '&s_30']
    exprs = [Expr('this._dict', None, 'obj'), Expr('id', VAR_KEY, 'int'),
             Expr('&s_30', None, 'ptr')]
    lift._hint_arg_types(args, exprs, 0, None)
    assert args == ['this._dict', 'id', 'out s_30']


def test_by_value_parameter_keeps_the_raw_ampersand():
    """Negative 1: a NON-byref parameter proves no address, so the `&` stays.

    This is the mapping-doubt case the byref renderer exists to protect: an
    `&` landing on a by-value parameter means the slot mapping is wrong for
    that call, and printing a confident `ref` there is the failure mode the
    shared-body rule forbids.
    """
    lift = make_lifter([VAR_KEY, VAR_VALUE_IN],
                       class_args=[CLOSED_INT, CLOSED_STRING])
    args = ['this._dict', 'id', '&s_30']
    exprs = [Expr('this._dict', None, 'obj'), Expr('id', CLOSED_INT, 'int'),
             Expr('&s_30', None, 'ptr')]
    lift._hint_arg_types(args, exprs, 0, None)
    assert args == ['this._dict', 'id', '&s_30']


def test_mvar_pointee_never_gains_a_type_hint_from_class_arguments():
    """Negative 2: an MVAR pointee is never CLOSED by class arguments.

    The modifier is still provable (it is on the declaration row), but the
    pointee TYPE is not: class arguments cannot bind a method parameter, so
    no closed type may be invented for the slot.
    """
    lift = make_lifter([VAR_KEY, MVAR_VALUE],
                       class_args=[CLOSED_INT, CLOSED_STRING])
    args = ['this._dict', 'id', '&s_30']
    exprs = [Expr('this._dict', None, 'obj'), Expr('id', CLOSED_INT, 'int'),
             Expr('&s_30', None, 'ptr')]
    lift._hint_arg_types(args, exprs, 0, None)
    assert args == ['this._dict', 'id', 'out s_30']
    for hint in (lift._type_hints.get('s_30'), lift.slot_types.get('s_30')):
        assert hint != CLOSED_STRING, 'MVAR pointee was closed from class args'
        assert hint is None or (hint[1] >> 16) & 0xFF == 0x1E


def test_closed_pointee_still_records_its_type_hint():
    """...and a provable closed pointee still does, so the two differ."""
    lift = make_lifter([VAR_KEY, VAR_VALUE_OUT],
                       class_args=[CLOSED_INT, CLOSED_STRING])
    args = ['this._dict', 'id', '&s_30']
    exprs = [Expr('this._dict', None, 'obj'), Expr('id', CLOSED_INT, 'int'),
             Expr('&s_30', None, 'ptr')]
    lift._hint_arg_types(args, exprs, 0, None)
    assert lift.slot_types.get('s_30') == CLOSED_STRING
    assert lift._type_hints.get('s_30') == CLOSED_STRING


def test_non_parameter_row_substitution_is_unchanged():
    """The ABI re-attachment is opt-in: `_class_type_subst` itself is not
    touched, because on a field or return row the same bits mean
    FieldAttributes, not ParamAttributes."""
    lift = make_lifter([VAR_KEY, VAR_VALUE_OUT],
                       class_args=[CLOSED_INT, CLOSED_STRING])
    assert lift._class_type_subst(VAR_VALUE_OUT) == CLOSED_STRING
    assert _param_abi_keep(VAR_VALUE_OUT, CLOSED_STRING) == (
        CLOSED_STRING[0], CLOSED_STRING[1] | BYREF | 2)
    # a declaration with no ABI facts is passed through untouched
    assert _param_abi_keep(VAR_KEY, CLOSED_INT) == CLOSED_INT
    # ...and so is a non-tuple / identical substitution
    assert _param_abi_keep(None, CLOSED_INT) == CLOSED_INT
    assert _param_abi_keep(VAR_VALUE_OUT, VAR_VALUE_OUT) is VAR_VALUE_OUT


# --- B-2: the callee's written value ----------------------------------

def test_out_slot_is_invalidated_at_the_closed_pointee_width():
    """Positive 2: the out home is dropped, so the reload cannot see 0.

    `_sf_field_size` is given the call's own closed instantiation, so the
    VAR pointee resolves to the width of the closed type argument.
    """
    lift = make_lifter([VAR_KEY, VAR_VALUE_OUT],
                       class_args=[CLOSED_INT, CLOSED_STRING],
                       stack_sizes={CLOSED_STRING: 8})
    lift.stack_map = {0x30: 's_30'}
    lift.stack_values = {'s_30': Expr('0', None, 'int')}
    arg_exprs = [Expr('this._dict', None, 'obj'), Expr('id', None, 'int'),
                 _stack_expr('&s_30', 0x30)]
    lift._kill_byref_slots(0, None, arg_exprs)
    assert lift.stack_store_calls == [(0x30, 8, None)]
    assert 's_30' not in lift.stack_values


def test_unknown_pointee_width_declines_the_store():
    """Decline-by-default: no provable width, no store -- today's behavior.

    A blanket pointer-sized fallback was tried and REVERTED: at a site whose
    real pointee is narrower (or whose home is not the one the callee
    writes) the extra `!mem:` fact makes the post-call reload materialize a
    SECOND copy of the call --
      `bool f = d.TryGetValue(k, out x); if (!(d.TryGetValue(k, out x)))`
    (mi 19/20 DrawTransparentDepthRendererFeature). The slot-cache
    invalidation below still runs, so a stale *name* never survives.
    """
    lift = make_lifter([VAR_KEY, VAR_VALUE_OUT],
                       class_args=[CLOSED_INT, CLOSED_STRING],
                       stack_sizes={})
    lift.stack_map = {0x30: 's_30'}
    lift.stack_values = {'s_30': Expr('0', None, 'int')}
    arg_exprs = [Expr('this._dict', None, 'obj'), Expr('id', None, 'int'),
                 _stack_expr('&s_30', 0x30)]
    lift._kill_byref_slots(0, None, arg_exprs)
    assert lift.stack_store_calls == []
    assert 's_30' not in lift.stack_values


def test_by_value_parameter_writes_nothing():
    """A non-byref parameter proves no write through an address."""
    lift = make_lifter([VAR_KEY, VAR_VALUE_IN],
                       class_args=[CLOSED_INT, CLOSED_STRING],
                       stack_sizes={CLOSED_STRING: 8})
    lift.stack_map = {0x30: 's_30'}
    lift.stack_values = {'s_30': Expr('0', None, 'int')}
    arg_exprs = [Expr('this._dict', None, 'obj'), Expr('id', None, 'int'),
                 _stack_expr('&s_30', 0x30)]
    lift._kill_byref_slots(0, None, arg_exprs)
    assert lift.stack_store_calls == []
    assert 's_30' in lift.stack_values


def _stack_expr(text, offset):
    e = Expr(text, None, 'ptr')
    e._stack_offset = offset
    return e


# --- B-3: the escape record (round 8, docs/audit-binder-m1-r8.md §2.1-2.3) ---
#
# The unprovable-width branch used to leave only the by-NAME invalidation
# (`stack_values.pop` + `_kill_stale`), which cannot touch a `!mem:` tile: the
# compiler's pre-call zero-init tile then survived and `_stack_piece`
# forwarded it into a guard argument as a fabricated `((byte*)16)[0]`
# (mi 19/57). The fix RECORDS the slot's address and `_stack_piece` refuses a
# read that covers it -- record only, so nothing is emitted and no tile is
# dropped where the width resolves.

def _tile(address, width):
    """A `!mem:` tile carrying the `_slice` provenance `_stack_piece` needs."""
    t = Expr('0', None, 'bits')
    t._slice = (t, 0, width)
    return t


def test_unprovable_width_records_the_escape_without_a_store():
    """Record-only: the escape is remembered, the store still declines.

    Fails if the record is dropped (the witness regresses) AND fails if the
    record ever becomes a store (that is the reverted pointer-sized fallback,
    pinned by `test_unknown_pointee_width_declines_the_store` above).
    """
    lift = make_lifter([VAR_KEY, VAR_VALUE_OUT],
                       class_args=[CLOSED_INT, CLOSED_STRING],
                       stack_sizes={})
    lift.stack_map = {0x30: 's_30'}
    lift.stack_values = {'s_30': Expr('0', None, 'int')}
    lift.regs['!mem:48:8'] = _tile(48, 8)
    lift._kill_byref_slots(0, None, [Expr('d', None, 'obj'), Expr('k', None, 'int'),
                                     _stack_expr('&s_30', 0x30)])
    assert lift.stack_store_calls == []          # no store, no width claim
    assert lift._slot_escapes() == {0x30}        # ...but the address is recorded
    assert 's_30' not in lift.stack_values       # fix 199's name invalidation
    assert '!mem:48:8' in lift.regs              # record only: no tile dropped


def test_the_escape_declines_the_covering_read_and_keeps_the_ones_below():
    """The predicate is the COVERING test, `start <= E < start + width`.

    All four reads come out of one 32-byte tile spanning 0x20..0x40 so the
    tile exists for every case: declining the below/above reads as well would
    be the rejected `start + width > E` predicate (`docs/audit-binder-m1-r8.md`
    §3.3), which every read above an escaped home would hit.
    """
    lift = make_lifter([VAR_KEY, VAR_VALUE_OUT],
                       class_args=[CLOSED_INT, CLOSED_STRING],
                       stack_sizes={})
    lift.stack_map = {0x30: 's_30'}
    lift.regs['!mem:32:32'] = _tile(32, 32)      # covers 0x20..0x40
    assert lift._stack_piece(0x30, 8) is not None      # baseline: no escape yet
    lift._kill_byref_slots(0, None, [Expr('d', None, 'obj'), Expr('k', None, 'int'),
                                     _stack_expr('&s_30', 0x30)])
    assert lift._stack_piece(0x30, 8) is None          # the read covers 0x30
    assert lift._stack_piece(0x28, 16) is None         # straddles it
    assert lift._stack_piece(0x20, 16) is not None     # ends exactly AT it
    assert lift._stack_piece(0x38, 8) is not None      # entirely above it


def test_provable_width_and_a_by_value_argument_record_no_escape():
    """Only the unprovable byref branch records: the provable width already
    dropped the tile at the right size, and a by-value parameter is no write
    through an address at all."""
    provable = make_lifter([VAR_KEY, VAR_VALUE_OUT],
                           class_args=[CLOSED_INT, CLOSED_STRING],
                           stack_sizes={CLOSED_STRING: 8})
    provable.stack_map = {0x30: 's_30'}
    provable._kill_byref_slots(0, None, [Expr('d', None, 'obj'),
                                         Expr('k', None, 'int'),
                                         _stack_expr('&s_30', 0x30)])
    assert provable.stack_store_calls == [(0x30, 8, None)]
    assert provable._slot_escapes() == set()

    by_value = make_lifter([VAR_KEY, VAR_VALUE_IN],
                           class_args=[CLOSED_INT, CLOSED_STRING],
                           stack_sizes={CLOSED_STRING: 8})
    by_value.stack_map = {0x30: 's_30'}
    by_value._kill_byref_slots(0, None, [Expr('d', None, 'obj'),
                                         Expr('k', None, 'int'),
                                         _stack_expr('&s_30', 0x30)])
    assert by_value._slot_escapes() == set()


def test_a_new_method_or_pass_starts_with_no_escapes():
    """The escape set is per (method, analyze pass), not per Lifter.

    One Lifter/Decompiler serves every method of a build and `regs` is
    replaced wholesale per pass, so a never-reset set would carry the dry
    pass's escapes into the real pass -- declining reads that PRECEDE the
    escape -- and leak into the next method.
    """
    lift = make_lifter([VAR_KEY, VAR_VALUE_OUT],
                       class_args=[CLOSED_INT, CLOSED_STRING],
                       stack_sizes={})
    lift.stack_map = {0x30: 's_30'}
    lift.regs['!mem:32:32'] = _tile(32, 32)
    lift._kill_byref_slots(0, None, [Expr('d', None, 'obj'), Expr('k', None, 'int'),
                                     _stack_expr('&s_30', 0x30)])
    assert lift._slot_escapes() == {0x30}
    assert lift._stack_piece(0x30, 8) is None
    lift.dry = True                              # the other analyze pass
    assert lift._slot_escapes() == set()
    assert lift._stack_piece(0x30, 8) is not None
    lift.dry = False
    assert lift._slot_escapes() == set()        # the map keeps only the current key
    lift._kill_byref_slots(0, None, [Expr('d', None, 'obj'), Expr('k', None, 'int'),
                                     _stack_expr('&s_30', 0x30)])
    assert lift._slot_escapes() == {0x30}        # the walk re-records it here
    lift._current_method = object()               # the next method
    assert lift._slot_escapes() == set()
    assert lift._stack_piece(0x30, 8) is not None


# --- _sf_field_size_closed's VAR branch -------------------------------

class _Sizes(_FieldsMixin):
    """Minimal host for `_sf_field_size` / `_sf_field_size_closed`."""

    def __init__(self, sizes):
        self.meta = NS(generic_parameters=[(0, 'TKey', 0, 0, 0),
                                           (1, 'TValue', 0, 0, 1)],
                       typedefs=[])
        self.type_sizes = []
        self._sizes = sizes

    def _type_enum(self, t):
        return (t[1] >> 16) & 0xFF


def test_var_width_resolves_through_a_provable_closed_instantiation():
    host = _Sizes({})
    # VAR ordinal 1 -> args[1]; the closed type is a primitive, so the
    # recursion resolves its width with no table entry at all. The pointee
    # tuple is what `_kill_byref_slots` asks about (byref bit already
    # stripped), so that is what this exercises.
    pointee = (1, VAR)
    assert host._sf_field_size_closed(pointee, 0,
                                      (CLOSED_INT, CLOSED_STRING)) == 8
    assert host._sf_field_size_closed(pointee, 0,
                                      (CLOSED_INT, CLOSED_INT)) == 4


def test_var_width_declines_without_a_provable_instantiation():
    host = _Sizes({})
    pointee = (1, VAR)
    # no args at all: the pre-fix answer, unchanged
    assert host._sf_field_size_closed(pointee, 0, None) is None
    assert host._sf_field_size_closed(pointee, 0, ()) is None
    # an empty / short argument list proves nothing
    assert host._sf_field_size_closed(pointee, 0, (CLOSED_INT,)) is None
    # an argument that is itself still open declines rather than guessing
    assert host._sf_field_size_closed(pointee, 0,
                                      (CLOSED_INT, (1, VAR))) is None
    # MVAR is never closeable from class arguments
    assert host._sf_field_size_closed((1, MVAR), 0,
                                      (CLOSED_INT, CLOSED_STRING)) is None
    # a byref tuple is a pointer cell, and says so before any VAR question
    assert host._sf_field_size_closed((1, VAR | BYREF), 0, None) == 8


def test_two_positional_span_authority_is_untouched():
    """`_sf_field_size` itself keeps its exact two-positional contract: it
    is the span authority for ~30 call sites, and none of them may see a
    changed answer or a changed signature."""
    import inspect
    host = _Sizes({})
    assert list(inspect.signature(host._sf_field_size).parameters) == [
        'fty', 'depth']
    for ty in ((1, VAR), (1, MVAR)):
        # an open VAR/MVAR pointee still declines at the span authority...
        assert host._sf_field_size(ty, 0) is None
    # ...and the byref/primitive answers are the pre-fix ones
    assert host._sf_field_size(VAR_VALUE_OUT, 0) == 8   # byref = pointer cell
    assert host._sf_field_size((0, BYREF | INT), 0) == 8
    assert host._sf_field_size(CLOSED_INT, 0) == 4


# --- end-to-end: the real methods -------------------------------------

@pytest.mark.game('limbus')
def test_personality_companion_getters_return_the_out_value(
        raw_game_decompiler):
    """The reported artifact, end to end: `out` argument + a real return.

    mi 119774 GetData / mi 119776 GetDataByPersonalityId both used to lift
    to `object obj3 = 0; this._dict.TryGetValue(id, &obj3); return 0;`.
    """
    import re
    il, dec = raw_game_decompiler
    for mi, field in ((119774, '_dict'), (119776, '_companionMap')):
        method = il.meta.methods[mi]
        td = il.meta.typedefs[method.declaring]
        if td.name != 'PersonalityCompanionStaticDataList':
            pytest.skip('this fixture build has no PersonalityCompanion code')
        text = '\n'.join(dec.lift_method(method, td))
        assert re.search(r'this\.%s\.TryGetValue\(\w+, out \w+\);' % field, text)
        assert '&' not in text
        assert not re.search(r'^\s*return 0;', text, re.M)
        # the returned name is the out home, not a fresh literal
        assert re.search(r'return \w+;', text)


@pytest.mark.game('limbus')
def test_baton_pass_getters_return_the_out_value(raw_game_decompiler):
    """The third collapse variant: the out value survives a ternary arm."""
    import re
    il, dec = raw_game_decompiler
    hits = 0
    for method in il.meta.methods:
        if not method.addr or not method.name.startswith(
                'GetNewBattleUnitInstanceIDs'):
            continue
        td = il.meta.typedefs[method.declaring]
        if td.name != 'BatonPassManager':
            continue
        text = '\n'.join(dec.lift_method(method, td))
        assert re.search(r'TryGetValue\(\w+, out \w+\)', text)
        assert '&' not in text
        # both ternary arms are real values, never the dropped `0 : 0`
        assert not re.search(r'\? 0 : 0\)', text)
        hits += 1
    if not hits:
        pytest.skip('this fixture build has no BatonPassManager getter')
