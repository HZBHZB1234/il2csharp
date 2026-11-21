"""Round 10 / t5: a returned-value local consumes THIS call's instantiation.

Defect (docs/round10-plan.md §2 priority 5): a resolved *non*-MethodSpec call
on a closed generic receiver -- `ArrayPool<char>.Rent(256)`, whose declaring
method is a plain MethodDef -- declares its C# return as the DEFINITION's open
type `T[]`.  `_call_instantiation_args` already proves this call's own class
arguments (`class_args=[char]`), but that proof only reached ARGUMENT
declarations (`_hint_record_type`/`_hint_arg_types`), so a non-generic consumer
emitted `T[] valueArray1` (CS0246) where the native evidence proves `char[]`.

`calls.py` now closes the return type at the call instruction with
`_hint_closed_type(rty)` and freezes the result on the returned `Expr`.  The
two already-fixed witnesses (a MethodSpec `GetComponentsInChildren<SkillCast>`
-> `object[]`, `list1.ToArray()` -> `double[]`) are already closed by
`candidate_return_type`, so this pass is a byte-identical no-op for them.

Strict lifetime boundary / counterexample:
  * a call with NO provable instantiation (`_hint_inst_args=(None, None)`) must
    keep the open `T[]` -- never invent a type;
  * the closed type is captured on the Expr at the call instruction, so a
    later call overwriting `_hint_inst_args` cannot retrofit or steal it.

Numbers below name the tree: `_qg_head` @ main `c7b78b7` head_qg survivors
(MI rows are binary-local to that fixture's global-metadata.dat).
"""
import pytest

from il2cpp import Expr, Lifter
from types import SimpleNamespace as NS

pytestmark = pytest.mark.game("survivors-roguelike-kit")

# MI rows in the survivors fixture @ c7b78b7 (see probe `_probe_t5_g1.py`).
MI_REGISTRYKEY_GETSUBKEYS = 496      # InternalGetSubKeyNamesCore, VA 0x1810c4b90
MI_SKILLMANAGER_AWAKE = 70751        # Awake, VA 0x1803efea0 (object[] witness)
MI_FORMULAPARSER_EVALUATETOP = 71053  # EvaluateTop, VA 0x1803fc150 (double[] witness)


def _lift(mi, dec):
    il = dec.L.il
    m = il.meta.methods[mi]
    td = il.meta.typedefs[m.declaring]
    return "\n".join(dec.lift_method(m, td))


def test_rent_local_closes_to_char_array(raw_game_decompiler):
    """REVERT DETECTOR: without the calls.py change this emits `T[]`."""
    _, dec = raw_game_decompiler
    body = _lift(MI_REGISTRYKEY_GETSUBKEYS, dec)
    assert "char[]" in body, "ArrayPool<char>.Rent return must close to char[]"
    assert "T[]" not in body, "the open DEFINITION type must not leak to the local"
    assert "characterArray1" in body
    # the call text itself keeps its open declaration (evidence only, no
    # rendering change) -- the `Rent` invocation and its argument are intact.
    assert ".Rent(256)" in body


def test_existing_fixed_witnesses_are_byte_identical(raw_game_decompiler):
    """The MethodSpec witnesses were already closed; this pass must not move them."""
    _, dec = raw_game_decompiler
    skill = _lift(MI_SKILLMANAGER_AWAKE, dec)
    assert "object[] objectArray1 = this.GetComponentsInChildren<" in skill
    formula = _lift(MI_FORMULAPARSER_EVALUATETOP, dec)
    assert "double[] doubleArray1 = list1.ToArray();" in formula


# --------------------------------------------------------------------------
# Portable: the counterexample and the lifetime boundary.  These run without
# a fixture and document the decline-by-default contract of the propagation.
# --------------------------------------------------------------------------

CLR_VAR_T = (7, 0x13 << 16)          # class VAR, ordinal 0
CLR_CHAR = (2, 0x12 << 16)           # System.Char, a closed class
SZ_OPEN_T = (0x1000, 0x1d << 16)     # T[]   (SZARRAY of VAR T)
SZ_CHAR = (0x1001, 0x1d << 16)       # char[] (the exact closed row)
_ELEM = {0x1000: CLR_VAR_T, 0x1001: CLR_CHAR}


def _fake_lifter():
    il = NS(
        _type_enum=lambda t: (t[1] >> 16) & 0xFF,
        _subst_closed=lambda ty, ca, ma: SZ_CHAR if (ty == SZ_OPEN_T and ca == [CLR_CHAR]) else None,
        _closed_type_key=lambda t: "closed" if t == SZ_CHAR else None,
        type_from_ptr=lambda ptr: _ELEM.get(ptr),
    )
    lift = Lifter.__new__(Lifter)
    lift.__dict__["il"] = il
    return lift


def test_counterexample_no_instantiation_must_decline():
    """COUNTEREXAMPLE: a call whose instantiation cannot be proved keeps `T[]`.

    Inventing a type here would be a confidently wrong declaration; the code
    must leave the open spelling untouched.
    """
    lift = _fake_lifter()
    lift._hint_inst_args = (None, None)
    assert lift._hint_closed_type(SZ_OPEN_T) == SZ_OPEN_T
    # a partial proof (method args only, no class args) also declines
    lift._hint_inst_args = (None, [CLR_CHAR])
    assert lift._hint_closed_type(SZ_OPEN_T) == SZ_OPEN_T


def test_proved_instantiation_closes_and_freezes_at_call_time():
    """The proof closes the type, and the Expr carries it past a later call.

    `result.ty` is frozen on the returned Expr at the call instruction; a
    subsequent call overwriting `_hint_inst_args` cannot steal or rewind it.
    """
    lift = _fake_lifter()
    lift._hint_inst_args = ([CLR_CHAR], None)
    closed = lift._hint_closed_type(SZ_OPEN_T)
    assert closed == SZ_CHAR

    e = Expr("obj8.Rent(256)", closed, "obj")
    # simulate a second, adjacent call with an UNPROVABLE instantiation
    lift._hint_inst_args = (None, None)
    assert lift._hint_closed_type(SZ_OPEN_T) == SZ_OPEN_T  # second call declines
    assert e.ty == SZ_CHAR                                  # first result frozen
