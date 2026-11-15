"""r6/t18: a proved generic instantiation reaches the CONSUMER's declaration.

The defect (round-6 generics audit, class #1): a call site prints the
MethodSpec it resolved (`Pause<Sequence>`, `Select<Token, Token>`,
`CreateInstance<RuntimeStageConfigSO>`) while the local that receives the
value is declared with the generic DEFINITION's parameter --

    T value1 = UnityEngine.ScriptableObject.CreateInstance<RuntimeStageConfigSO>();

`T` names no type in a non-generic method, so the line is CS0246 (48 of
survivors' CS0246 diagnostics were this class). The evidence was never
missing: `_hint_arg_types` records a resolved callee's DECLARED parameter
types as type evidence for bare tokens and for the homes their addresses
name, and on a generic member that declaration is the DEFINITION's `T`.
So the recorded evidence is now closed through the call's own
instantiation (`_call_instantiation_args`) or replaced by the token's own
already-proved closed type (`_hint_held_closed`); both are `_closed_type_key`
proofs, and anything unproved keeps today's `T` byte-identically.

Everything below is portable: a `Lifter` is built with `__new__` and a small
type double supplies `_type_enum`, `_closed_type_key` and the real
all-or-nothing `_subst_closed` rule. `tests/test_game_generics_r6.py`-style
fixture measurements are reported in the task record, not here.
"""

from types import SimpleNamespace as NS

from il2cpp import Decompiler, Lifter

# --- type tuples: (data, flags). flags byte 2 is the Il2CppType enum.
CLS_SO = (8004, 0x12 << 16)        # a closed class row (RuntimeStageConfigSO)
CLS_TWEENER = (5965, 0x12 << 16)   # a closed class row (Sequence / Tweener)
I4 = (5, 0x08 << 16)               # System.Int32
VAR_T = (2776, 0x13 << 16)         # `T` of a generic OWNER (class VAR)
MVAR_T = (1254, 0x1e << 16)        # `T` of a generic METHOD (method MVAR)
GEN_OPEN = (0x9000, 0x15 << 16)    # GENERICINST whose args are unreadable

GP = {2776: (2127, 'T', 0, 0, 0), 1254: (994, 'T', 445, 1, 0)}


class FakeIl:
    """The exact rules the real Il2Cpp instance applies, nothing more."""

    def __init__(self, specs=None, spec_args=None, spec_names=None):
        self.types = [CLS_SO, CLS_TWEENER, I4, VAR_T, MVAR_T, GEN_OPEN]
        self.method_specs = specs or {}
        self._spec_args = spec_args or {}
        self._spec_names = spec_names or {}
        self.generic_parameters = [None] * 3000
        for idx, row in GP.items():
            self.generic_parameters[idx] = row
        self.meta = NS(methods={}, typedefs={})

    def _type_enum(self, t):
        return (t[1] >> 16) & 0xFF if t else 0

    def _closed_type_key(self, ty):
        if ty is None:
            return None
        te = self._type_enum(ty)
        if te in (0x13, 0x1e):
            return None
        if te in (0x15, 0x1d, 0x14, 0x0f, 0x10):
            return None            # unreadable inner in this double: no key
        return (te, ty[0])

    def _argv_type_tuples(self, args):
        return tuple(args) if args else None

    def _method_spec_type_args(self, inst):
        return self._spec_args.get(inst)

    def generic_method_name(self, si):
        return self._spec_names.get(si, 'sub_%d' % si)

    def _subst_closed(self, ty, class_args, method_args, depth=0):
        """Mirror of Il2Cpp._subst_closed: single-level VAR/MVAR, no guess."""
        if ty is None or not isinstance(ty, tuple) or len(ty) != 2:
            return None
        te = self._type_enum(ty)
        if te in (0x13, 0x1e):
            args = class_args if te == 0x13 else method_args
            if not args:
                return None
            if not (0 <= ty[0] < len(self.generic_parameters)):
                return None
            row = self.generic_parameters[ty[0]]
            if row is None:
                return None
            ordinal = row[4]
            actual = args[ordinal] if 0 <= ordinal < len(args) else None
            if actual is None or not isinstance(actual, tuple) or len(actual) != 2:
                return None
            if self._closed_type_key(actual) is None:
                return None
            return (actual[0], (actual[1] & ~(1 << 29)) | (ty[1] & (1 << 29)))
        if self._closed_type_key(ty) is None:
            return None
        return ty


def make_lifter(il):
    lift = Lifter.__new__(Lifter)
    lift.il = il
    lift.meta = il.meta
    lift.slot_types = {}
    lift._var_types = {}
    lift._type_hints = {}
    lift._hint_inst_args = None
    return lift


def record(il, tok, pt, inst_args=None, maps=None):
    """`_hint_arg_types`' single decision for one bare-token argument."""
    lift = make_lifter(il)
    lift._hint_inst_args = inst_args
    for key, value in (maps or {}).items():
        getattr(lift, key)[tok] = value
    return lift._hint_record_type(tok, pt)


def decl_text(il, tok, pt, inst_args=None, maps=None):
    """The declaration text this hint produces, through the real renderer."""
    lift = make_lifter(il)

    def type_name(t):
        return 'T' if il._type_enum(t) in (0x13, 0x1e) else {
            CLS_SO: 'RuntimeStageConfigSO',
            CLS_TWEENER: 'Sequence',
            I4: 'int',
        }.get(t, 'object')

    lift.il.type_name = type_name
    lift._hint_inst_args = inst_args
    for key, value in (maps or {}).items():
        getattr(lift, key)[tok] = value
    lift._type_hints[tok] = lift._hint_record_type(tok, pt)
    dec = Decompiler.__new__(Decompiler)
    dec.L = lift
    dec._var_types = {}
    dec._type_has_var = lambda t: il._type_enum(t) in (0x13, 0x1e, 0x15)
    return dec._decl_type_of(tok)


# ---------------------------------------------------------------- the fix
def test_method_spec_argument_closes_the_declared_parameter():
    """`TweenSettingsExtensions.Pause<Sequence>(value1)`: MVAR `T` closes."""
    il = FakeIl()
    got = record(il, 't1018', MVAR_T, (None, (CLS_TWEENER,)))
    assert got == CLS_TWEENER
    assert decl_text(il, 't1018', MVAR_T, (None, (CLS_TWEENER,))) == 'Sequence'


def test_class_spec_argument_closes_the_declared_parameter():
    """`ScriptableEventT<RuntimeStageConfigSO>.RaiseEvent(T _value)`."""
    il = FakeIl()
    got = record(il, 't1018', VAR_T, ((CLS_SO,), None))
    assert got == CLS_SO
    assert decl_text(il, 't1018', VAR_T, ((CLS_SO,), None)) == \
        'RuntimeStageConfigSO'


def test_tokens_own_closed_type_wins_when_the_callee_stays_unproved():
    """A `sub_`-shared callee names no spec; the value's own type proves it."""
    il = FakeIl()
    got = record(il, 't1018', VAR_T, None, maps={'_var_types': CLS_SO})
    assert got == CLS_SO
    # and the declaration now reads the closed type instead of the leak
    assert decl_text(il, 't1018', VAR_T, None,
                     maps={'_var_types': CLS_SO}) == 'RuntimeStageConfigSO'


def test_slot_home_is_closed_too():
    """`TryGet<object>(k, out value)`: the home is what `out T` instantiates."""
    il = FakeIl()
    lift = make_lifter(il)
    lift._hint_inst_args = (None, (I4,))
    assert lift._hint_record_type('s_30', MVAR_T) == I4
    lift.slot_types['s_30'] = lift._hint_record_type('s_30', MVAR_T)
    dec = Decompiler.__new__(Decompiler)
    dec.L = lift
    dec._var_types = {}
    lift.il.type_name = lambda t: 'T' if il._type_enum(t) in (0x13, 0x1e) else 'int'
    dec._type_has_var = lambda t: il._type_enum(t) in (0x13, 0x1e, 0x15)
    assert dec._decl_type_of('s_30') == 'int'


# ----------------------------------------------- the legit-open preservation
def test_genuine_generic_member_keeps_its_own_parameter():
    """`public IEnumerable<TSource> Where<TSource>(...)` is NOT a leak.

    Nothing is proved here: a generic definition's body carries no
    MethodSpec (no `_call_instantiation_args`), and the parameter belongs
    to the enclosing declaration, so the recorded spelling stays `T` and
    the declaration it produces is byte-identical. The distinguishing proof
    is scope, not text: an open parameter is only a defect when the
    consumer's enclosing declaration does not introduce it -- which the
    audit measured with a brace/header scope stack (270 Limbus / 19
    survivors / 982 unitask rows in generic scope, unchanged after this
    change).
    """
    il = FakeIl()
    assert record(il, 't7', VAR_T, None) == VAR_T
    assert decl_text(il, 't7', VAR_T, None) == 'T'


def test_canonical_shared_spec_agrees_with_the_printed_call():
    """IL2CPP shares one body, and its canonical spec can name `object`.

    The call itself prints that instantiation
    (`renderGraph.AddRasterRenderPass<object>(...)`), so the consumer's
    declaration takes it too: `T value = default` becomes `object obj = 0`
    and the line compiles. This is a *faithfulness* limit of the printed
    call, not of this substitution -- two Limbus sites whose metadata
    parameter is coincidentally named like an in-scope type (`PassData`)
    lose that coincidence, and `tests/*` pins the compiler-clean direction.
    """
    il = FakeIl()
    OBJ = (0x1c, 0x1c << 16)         # System.Object, the sharing spelling
    lift = make_lifter(il)
    lift._hint_inst_args = (None, (OBJ,))
    assert lift._hint_record_type('s_80', MVAR_T) == OBJ


def test_call_inside_a_generic_member_cannot_invent_a_concrete_type():
    """The spec's own argument is the member's VAR: the spelling stays `T`."""
    il = FakeIl()
    got = record(il, 't7', MVAR_T, (None, (VAR_T,)))
    assert got == MVAR_T
    assert decl_text(il, 't7', MVAR_T, (None, (VAR_T,))) == 'T'


# ------------------------------------------------------- the decline arms
def test_decline_closed_declaration_is_untouched():
    """A CLOSED declaration never changes: that is not this defect."""
    il = FakeIl()
    assert record(il, 't1', CLS_TWEENER, (None, (CLS_SO,))) is CLS_TWEENER
    assert record(il, 't1', I4, ((CLS_SO,), (CLS_SO,))) is I4


def test_decline_open_instantiation_argument():
    """An argument that is itself open proves nothing (all-or-nothing)."""
    il = FakeIl()
    assert record(il, 't1', MVAR_T, (None, (VAR_T,))) == MVAR_T
    assert decl_text(il, 't1', MVAR_T, (None, (VAR_T,))) == 'T'


def test_decline_missing_instantiation_row():
    il = FakeIl()
    assert record(il, 't1', MVAR_T, (None, None)) == MVAR_T
    assert record(il, 't1', VAR_T, ((), ())) == VAR_T


def test_decline_no_evidence_at_all():
    il = FakeIl()
    assert record(il, 't1', MVAR_T) == MVAR_T
    assert record(il, 't1', VAR_T, None) == VAR_T


def test_decline_open_held_type():
    """A held type that is itself open is no better than the declaration."""
    il = FakeIl()
    assert record(il, 't1', MVAR_T, None, maps={'_var_types': VAR_T}) == MVAR_T
    assert record(il, 't1', MVAR_T, None,
                  maps={'_type_hints': GEN_OPEN}) == MVAR_T


def test_decline_unknown_tokens_and_partial_arrays():
    il = FakeIl()
    assert record(il, '', MVAR_T) == MVAR_T
    lift = make_lifter(il)
    lift.slot_types['s_30'] = (0x1d, 0x1d << 16)   # an unreadable SZARRAY
    assert lift._hint_held_closed('s_30') is None
    assert lift._hint_record_type('s_30', MVAR_T) == MVAR_T


# ------------------------------------------ _call_instantiation_args itself
def spec_il():
    """One generic MethodSpec: `Pause<Sequence>` on a non-generic owner."""
    il = FakeIl()
    il.method_specs = [None] * 13
    il.method_specs[11] = (700, -1, 22)
    il._spec_args = {-1: None, 22: (CLS_TWEENER,)}
    il._spec_names = {11: 'DG.Tweening.TweenSettingsExtensions.Pause<Sequence>'}
    il.meta.methods = {700: NS(declaring=7, name='Pause')}
    il.meta.typedefs = {7: NS(name='TweenSettingsExtensions', generic_container=-1),
                        9: NS(name='Sequence', generic_container=-1)}
    return il


def calls_double(il):
    lift = make_lifter(il)
    lift._td_of = lambda ty: (ty[0] if isinstance(ty, tuple)
                              and il._type_enum(ty) == 0x12 else None)
    lift._generic_class_args = lambda ty: None
    return lift


def run_inst(il, info, mi, recv, name):
    return calls_double(il)._call_instantiation_args(info, mi, recv, name)


def test_instantiation_args_from_the_printed_methodspec():
    il = spec_il()
    assert run_inst(il, ('generic', 11), 700, None,
                    'DG.Tweening.TweenSettingsExtensions.Pause<Sequence>') == \
        (None, (CLS_TWEENER,))


def test_instantiation_args_decline_shared_body():
    """A shared body whose printed name is not the spec's name proves nothing."""
    il = spec_il()
    assert run_inst(il, ('generic', 11), 700, None,
                    'sub_18009dc80/*shared body, 42 candidates*/') == (None, None)


def test_instantiation_args_decline_foreign_receiver():
    """Only the receiver's OWN generic definition can close its parameters."""
    il = spec_il()
    recv = NS(text='unrelated', ty=CLS_TWEENER)
    assert run_inst(il, None, 700, recv, 'X.Pause') == (None, None)


def test_instantiation_args_decline_closed_owner():
    """A non-generic declaring type has no `T` to substitute."""
    il = spec_il()
    il.meta.methods[701] = NS(declaring=9, name='Kill')
    recv = NS(text='seq', ty=CLS_TWEENER)
    assert run_inst(il, None, 701, recv, 'Sequence.Kill') == (None, None)
