"""r8/t61: print the PROVED generic instantiation, not the `<object>` placeholder.

The defect (docs/audit-object-instantiation-r7.md): the `<object>` in
`GetOrAddComponent<object>(gameObject)` is not "nothing was proved" -- it is
a readable MethodSpec row that literally names `System.Object`, IL2CPP's
canonical SHARING placeholder, while the real instantiation travels in the
call's hidden instantiation argument.  The `GetOrAddComponent` witness owns
78 specs with 78 distinct arguments; the printer picked the canonical one.

The rule this file pins is the audit's ranked one, with each channel named
and each decline proved:

  C2  the call's own hidden instantiation argument (rank 1);
  C3  consumer-type narrowing at a TAIL (rank 3), behind the base-chain
      uniqueness gate;
  C1  the argument position is deliberately NOT used (measured: C# infers
      from the argument's own type, and a `Tween`-typed argument accepts
      every sibling argument that is `Tween` or a BASE of it, so the
      recorded sibling set cannot pick one).

A site with no proof keeps today's `<object>` text byte-identically -- no
blanket omission, which would turn the 154 provable UniTask sites into
CS0411 and can silently re-bind an overload.

Portable: the fake image inherits the REAL `_TypesMixin` helpers, so the
placeholder predicate, the sibling census, the base-chain gate and the
substitution are the production code.  The fixture measurements that
validate them against a real binary are the `game`-marked tests at the
bottom (skipped by `-m "not game"`).
"""
from types import SimpleNamespace as NS

import pytest

import il2cpp.lifter.calls as calls
from il2cpp import Lifter
from il2cpp.runtime.types import _TypesMixin

# --- type tuples: (data, flags); flags byte 2 is the Il2CppType enum.
OBJ_1C = (0, 0x1c << 16)           # IL2CPP_TYPE_OBJECT: the real placeholder
OBJ_CLS = (900, 0x12 << 16)        # the same thing spelled as a CLASS row
CLS_A = (11, 0x12 << 16)           # a closed sibling instantiation
CLS_B = (12, 0x12 << 16)
CLS_BASE = (10, 0x12 << 16)        # the common BASE of A and B
CLS_OBJ = (900, 0x12 << 16)        # System.Object itself
MVAR_T = (1254, 0x1e << 16)        # `T` of a generic METHOD
VAR_T = (2776, 0x13 << 16)         # `T` of a generic OWNER
BYREF_A = (11, (0x12 << 16) | (1 << 29))
VOID = (0, 0x01 << 16)

GENERIC_PARAMS = [None] * 3001
GENERIC_PARAMS[1254] = (994, 'T', 445, 1, 0)     # position 0
GENERIC_PARAMS[2776] = (2127, 'T', 0, 0, 0)      # position 0

BASES = {11: (11, 10, 900), 12: (12, 10, 900), 10: (10, 900), 900: (900,)}

# MethodDef rows: `GetOrAddComponent<T>(GameObject)` returns its own `T`.
MD_GEN = 100
MD_OTHER = 101


class FakeIl(_TypesMixin):
    """The real `_TypesMixin` predicates over a hand-built metadata table.

    Only the primitives the mixin consults are supplied here; every
    decision (placeholder test, sibling census, uniqueness gate, class-row
    agreement, assignability) is the production method.  `duplicate=True`
    adds a second spec naming `A`, which is what a uniqueness gate has to
    reject -- the default table keeps one spec per instantiation so the
    positive channels can be shown to fire.
    """

    def __init__(self, duplicate=False):
        # method_specs: (methodDefinitionIndex, classInst, methodInst)
        self.method_specs = [
            (MD_GEN, -1, 10),     # 0: the canonical row the printer picks
            (MD_GEN, -1, 11),     # 1: GetOrAddComponent<A>
            (MD_GEN, -1, 12),     # 2: GetOrAddComponent<B>
            (MD_OTHER, -1, 10),   # 3: another callee's canonical row
            (MD_GEN, -1, 14),     # 4: an OPEN row (proves nothing)
        ]
        if duplicate:
            self.method_specs.append((MD_GEN, -1, 11))   # 5: <A> again
        self._inst = {
            10: (OBJ_1C,),        # canonical: the placeholder
            11: (CLS_A,),
            12: (CLS_B,),
            13: (OBJ_CLS,),       # the placeholder spelled as a class row
            14: (VAR_T,),         # open
        }
        self._class = {}
        self.generic_parameters = GENERIC_PARAMS
        self.types = [MVAR_T, VAR_T, CLS_A, CLS_B, CLS_BASE, VOID]
        self.meta = NS(
            generic_parameters=GENERIC_PARAMS,
            methods={
                MD_GEN: NS(return_type=0, param_count=1, is_static=False,
                           name='GetOrAddComponent', declaring=5),
                MD_OTHER: NS(return_type=2, param_count=0, is_static=False,
                             name='AddComponent', declaring=5),
            },
            # required by base_chain_tds' Object edge; never consulted here
            typedefs=[])
        self._names = {
            0: 'Game.Triggers.GetOrAddComponent<object>',
            1: 'Game.Triggers.GetOrAddComponent<A>',
            2: 'Game.Triggers.GetOrAddComponent<B>',
            3: 'Game.TMP.AddComponent<object>',
            4: 'Game.Triggers.GetOrAddComponent<T>',
            5: 'Game.Triggers.GetOrAddComponent<A>',
        }

    # --- the primitives -----------------------------------------------
    def _method_spec_type_args(self, inst):
        return self._inst.get(inst)

    def _closed_type_key(self, ty):
        if ty is None:
            return None
        te = (ty[1] >> 16) & 0xFF
        if te in (0x13, 0x1e):
            return None
        return (te, ty[0])

    def _system_object_td(self):
        return 900

    def base_chain_tds(self, td_index):
        return BASES.get(td_index, ())

    def td_of_ty(self, ty):
        if not isinstance(ty, tuple):
            return None
        if ((ty[1] >> 16) & 0xFF) in (0x11, 0x12):
            return ty[0]
        return None

    def generic_method_name(self, si, short=True):
        return self._names.get(si, 'sub_%d' % si)


def make_lifter(il, current=None):
    lift = Lifter.__new__(Lifter)
    lift.il = il
    lift.meta = il.meta
    lift.slot_types = {}
    lift._var_types = {}
    lift._type_hints = {}
    lift._inst_proof = None
    if current is not None:
        lift._current_method = current
    return lift


def arg(text, usg=None):
    return NS(text=text, _usg_idx=usg, ty=None, _unk=False)


# ------------------------------------------------------------------ C2
def test_c2_hidden_argument_proves_the_instantiation():
    """The UniTask witness shape: the hidden argument names the real spec."""
    il = FakeIl()
    lift = make_lifter(il)
    got = lift._proved_inst_spec(
        0, MD_GEN, [arg('gameObject'),
                    arg('Game.Triggers.GetOrAddComponent<A>', usg=1)])
    assert got == (1, 'C2')
    # and the text the site prints becomes the source's own argument
    assert il.generic_method_name(got[0]) == \
        'Game.Triggers.GetOrAddComponent<A>'


def test_c2_requires_the_rendered_text_to_match_its_own_spec():
    """A `_usg_idx` whose text is a DIFFERENT name proves nothing."""
    il = FakeIl()
    lift = make_lifter(il)
    got = lift._proved_inst_spec(
        0, MD_GEN, [arg('Game.Triggers.GetOrAddComponent<B>', usg=1)])
    assert got is None


def test_c2_requires_the_same_method_definition():
    """A spec of another callee is not this call's instantiation."""
    il = FakeIl()
    lift = make_lifter(il)
    got = lift._proved_inst_spec(
        0, MD_GEN, [arg('Game.Triggers.GetOrAddComponent<A>', usg=3)])
    assert got is None


def test_c2_rejects_an_open_or_placeholder_candidate():
    il = FakeIl()
    lift = make_lifter(il)
    assert lift._proved_inst_spec(
        0, MD_GEN, [arg('Game.Triggers.GetOrAddComponent<T>', usg=4)]) is None
    # the printed spec is never its own proof
    assert lift._proved_inst_spec(
        0, MD_GEN, [arg('Game.Triggers.GetOrAddComponent<object>', usg=0)]) is None


def test_c2_accepts_a_multi_argument_list():
    """A 2-argument placeholder list is proved whole, never half."""
    il = FakeIl()
    il.method_specs = [(MD_GEN, -1, 20), (MD_GEN, -1, 21)]
    il._inst = {20: (OBJ_1C, OBJ_1C), 21: (CLS_A, CLS_B)}
    il._names = {0: 'M<object, object>', 1: 'M<A, B>'}
    lift = make_lifter(il)
    assert lift._proved_inst_spec(
        0, MD_GEN, [arg('M<A, B>', usg=1)]) == (1, 'C2')


# ------------------------------------------------------------------ C3
def test_c2_rejects_an_identity_with_written_arguments_after_it():
    """A `MethodRef` load in the middle of a written list is stale spray.

    `_tail_hidden_generic`'s trailing rule: the instantiation travels last
    (or in the ABI's own hidden slot), so an identity followed by a real
    argument would name a different instantiation than this call receives.
    """
    il = FakeIl()
    lift = make_lifter(il)
    ident = arg('Game.Triggers.GetOrAddComponent<A>', usg=1)
    written = arg('someRealValue')
    assert lift._proved_inst_spec(
        0, MD_GEN, [ident, written], tail=True,
        args=['Game.Triggers.GetOrAddComponent<A>', 'someRealValue']) is None


def test_c2_accepts_a_trailing_identity_after_stale_slots():
    """The UniTask shape: `(gameObject, <identity>, v8, v9)` -- trailing."""
    il = FakeIl()
    lift = make_lifter(il)
    ident = arg('Game.Triggers.GetOrAddComponent<A>', usg=1)
    unk = NS(text='v8', _usg_idx=None, ty=None, _unk=True)
    assert lift._proved_inst_spec(
        0, MD_GEN, [arg('gameObject'), ident, unk, unk], tail=True,
        args=['gameObject', 'Game.Triggers.GetOrAddComponent<A>', 'v8', 'v9']
    ) == (1, 'C2')


def test_c3_consumer_type_proves_a_tail_instantiation():
    """`return GetOrAddComponent<object>(go)` in `A GetX()`: `T` is `A`."""
    il = FakeIl()
    lift = make_lifter(il, current=NS(return_type=2))     # returns CLS_A
    assert lift._proved_inst_spec(0, MD_GEN, [], tail=True) == (1, 'C3')


def test_c3_declines_when_two_siblings_convert_to_the_consumer():
    """`TMP_Text` is the common base of two instantiations -- ambiguous.

    This is the real `TMP_ExampleScript_01.Awake` shape: the consumer is
    `TMPro.TMP_Text` and the source instantiates `TextMeshPro` on one path
    and `TextMeshProUGUI` on the other, so the consumer cannot pick one.
    """
    il = FakeIl()
    lift = make_lifter(il, current=NS(return_type=4))     # returns CLS_BASE
    assert lift._proved_inst_spec(0, MD_GEN, [], tail=True) is None


def test_c3_requires_the_callee_to_return_its_own_parameter():
    """`AddComponent<T>()` returns `T` -- proved; a non-`T` return declines."""
    il = FakeIl()
    lift = make_lifter(il, current=NS(return_type=2))
    assert lift._proved_inst_spec(3, MD_OTHER, [], tail=True) is None


def test_c3_is_tail_only():
    """A non-tail call has no consumer: the same evidence declines."""
    il = FakeIl()
    lift = make_lifter(il, current=NS(return_type=2))
    assert lift._proved_inst_spec(0, MD_GEN, []) is None


def test_c3_declines_for_a_void_caller():
    il = FakeIl()
    lift = make_lifter(il, current=NS(return_type=5))     # void
    assert lift._proved_inst_spec(0, MD_GEN, [], tail=True) is None


# ------------------------------------------------------- the placeholder test
def test_placeholder_predicate_names_both_spellings_only():
    il = FakeIl()
    assert il._inst_is_placeholder(OBJ_1C)
    assert il._inst_is_placeholder(OBJ_CLS)
    assert not il._inst_is_placeholder(CLS_A)
    assert not il._inst_is_placeholder(BYREF_A)     # byref is not an argument
    assert not il._inst_is_placeholder(None)


def test_closed_instantiations_are_left_alone():
    """Already the metadata's own answer: no placeholder -> no channel."""
    il = FakeIl()
    assert il.placeholder_ordinals(1) == ()
    assert il.placeholder_ordinals(0) == (0,)
    lift = make_lifter(il)
    assert lift._proved_inst_spec(1, MD_GEN, []) is None


def test_sibling_census_sees_every_spec_of_one_definition():
    il = FakeIl()
    assert sorted(il.method_spec_siblings(MD_GEN)) == [0, 1, 2, 4]
    assert il.method_spec_siblings(MD_OTHER) == [3]


def test_uniqueness_gate_rejects_two_identical_arguments():
    """Two specs naming `A` cannot be told apart by any consumer."""
    il = FakeIl()
    assert il.unique_inst_sibling(0, 0, CLS_A) == 1
    dup = FakeIl(duplicate=True)
    # specs 1 and 5 both name `A`: the gate must see the duplicate
    hits = [s for s in dup.method_spec_siblings(MD_GEN)
            if s != 0 and dup.spec_inst_proved(s)
            and dup._method_spec_type_args(dup.method_specs[s][2])[0] == CLS_A]
    assert len(hits) == 2
    assert dup.unique_inst_sibling(0, 0, CLS_A) is None
    assert dup.unique_inst_sibling(0, 0, CLS_A, exact=True) is None


def test_assignability_walks_the_base_chain_not_just_identity():
    il = FakeIl()
    assert il.type_assignable_to(CLS_A, CLS_A)
    assert il.type_assignable_to(CLS_A, CLS_BASE)
    assert not il.type_assignable_to(CLS_A, CLS_B)
    assert not il.type_assignable_to(CLS_BASE, CLS_A)


# ---------------------------------------------------- the result-type leak
def test_result_type_leak_is_closed_through_the_proved_spec():
    """`_tail_subst_closed(<MVAR T>, canonical)` must not yield `object`.

    The audit's CS0266/CS1503 half: substituting the canonical row turns
    the callee's own `T` into `object`.  With the site's proof recorded,
    the same signature substitutes through the PROVEN rows.
    """
    il = FakeIl()
    lift = make_lifter(il)
    canonical = il.method_specs[0]
    assert lift._tail_subst_closed(MVAR_T, canonical) == OBJ_1C   # today
    lift._inst_proof = ('C2', 1, 0)
    assert lift._tail_subst_closed(MVAR_T, canonical) == CLS_A    # proved
    # a spec that is not this site's printed row is untouched
    lift._inst_proof = ('C2', 1, 0)
    assert lift._tail_subst_closed(MVAR_T, il.method_specs[1]) == CLS_A


def test_result_type_declines_without_a_proof():
    il = FakeIl()
    lift = make_lifter(il)
    lift._inst_proof = None
    assert lift._tail_subst_closed(MVAR_T, il.method_specs[0]) == OBJ_1C


# ------------------------------------------------------ decline-by-default
def test_the_whole_attribute_set_can_be_emptied(monkeypatch):
    """Decline-by-default: no arm enabled -> every site keeps today's text.

    The A/B in the t61 task record empties the whole set
    and rebuilds; this pins the gate itself, so a future arm cannot be
    added without also being reachable from the switch.
    """
    il = FakeIl()
    lift = make_lifter(il, current=NS(return_type=2))
    hidden = [arg('Game.Triggers.GetOrAddComponent<A>', usg=1)]
    assert lift._proved_inst_spec(0, MD_GEN, hidden, tail=True) == (1, 'C2')
    monkeypatch.setattr(calls, 'INST_PROOF_ARMS', frozenset())
    assert lift._proved_inst_spec(0, MD_GEN, hidden, tail=True) is None
    monkeypatch.setattr(calls, 'INST_PROOF_ARMS', frozenset({'C2'}))
    assert lift._proved_inst_spec(0, MD_GEN, hidden, tail=True) == (1, 'C2')
    monkeypatch.setattr(calls, 'INST_PROOF_ARMS', frozenset({'C3'}))
    assert lift._proved_inst_spec(0, MD_GEN, hidden, tail=True) == (1, 'C3')


def test_channel_census_records_the_site():
    """The channel is recorded per site, so a measurement can count it."""
    il = FakeIl()
    lift = make_lifter(il)
    lift._note_inst_channel('C2', 1)
    lift._note_inst_channel('C2', 2)
    lift._note_inst_channel('C3', 3)
    assert il._inst_channels == {'C2': 2, 'C3': 1}


def test_printed_spec_is_recovered_from_the_rendered_name():
    il = FakeIl()
    lift = make_lifter(il)
    assert lift._spec_for_rendered_name(MD_GEN, 'Game.Triggers.GetOrAddComponent<object>') == 0
    assert lift._spec_for_rendered_name(
        MD_GEN, 'Game.Triggers.GetOrAddComponent<A>') == 1
    # two specs naming `A`: the rendered name no longer identifies one row
    dup = make_lifter(FakeIl(duplicate=True))
    assert dup._spec_for_rendered_name(
        MD_GEN, 'Game.Triggers.GetOrAddComponent<A>') is None
    assert lift._spec_for_rendered_name(MD_GEN, 'Game.Triggers.GetOrAddComponent<B>') == 2
    assert lift._spec_for_rendered_name(MD_GEN, 'nope') is None


# ------------------------------------------------------- real fixtures
@pytest.mark.game('unitask')
def test_unitask_get_or_add_component_prints_the_source_type(raw_game_decompiler):
    """The 154-site witness, end to end on the real image.

    Source: `MonoBehaviourMessagesTriggers.cs` -- `GetAsyncAwakeTrigger`
    returns `GetOrAddComponent<AsyncAwakeTrigger>(gameObject)`.
    """
    from game_support import find_type, lift_text, method_rows
    il, dec = raw_game_decompiler
    td = find_type(il, 'AsyncTriggerExtensions')
    rows = [mi for mi in method_rows(il, td)
            if il.meta.methods[mi].name == 'GetAsyncAwakeTrigger']
    # the fixture declares the GameObject and the Component overload
    assert len(rows) == 2, rows
    il.__dict__.pop('_inst_channels', None)
    texts = [lift_text(il, dec, mi) for mi in rows]
    assert all(_UNI_AWAKE in t for t in texts), texts
    assert not any('GetOrAddComponent<object>(' in t for t in texts), texts
    assert il.__dict__.get('_inst_channels', {}).get('C2'), il.__dict__


_UNI_AWAKE = ('GetOrAddComponent<Cysharp.Threading.Tasks.Triggers.'
              'AsyncAwakeTrigger>(')


@pytest.mark.game('survivors-roguelike-kit')
def test_survivors_awake_keeps_object_because_nothing_proves_it(
        raw_game_decompiler):
    """`TMP_ExampleScript_01.Awake` declines: the evidence is genuinely absent.

    Its call site is shared by two native paths, so the hidden
    instantiation argument is a MERGED value (`v65`), and the consumer is
    `TMPro.TMP_Text`, the common base of both instantiations.  C2 has
    nothing to read and C3 is ambiguous, so the text must stay exactly what
    it was -- the decline-by-default half of the rule.
    """
    from game_support import find_method, lift_text
    il, dec = raw_game_decompiler
    mi, _m, _td = find_method(il, 'TMP_ExampleScript_01', 'Awake')
    text = lift_text(il, dec, mi)
    assert text.count('this.gameObject.AddComponent<object>()') == 2
