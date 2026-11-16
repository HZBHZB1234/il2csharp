"""Round 8: the stale-tile guard argument (`docs/audit-binder-m1-r8.md`).

The compiler zero-initialises an `out` local, `TryGetComponent<T>(out local)`
receives `&local`, and `_kill_byref_slots` could not prove the pointee width
for the open `T`, so it dropped nothing. The pre-call zero-init tile then
survived and `aggregates._stack_piece` forwarded it: the guard rendered a
fabricated dereference of literal address 16 (`((byte*)16)[0]`) and its
argument was the literal `0`. The fix records the escaped address and makes
`_stack_piece` decline a read that covers it, so the guard names the slot's
temp instead.

Two witnesses on the archived `limbus` build (the one this suite is pinned to):

  mi 57  CustomGrabPassFeature.ShouldRenderBeforeTransparentDepth
         VA 0x18090d8c0 -- the ACCEPTANCE WITNESS: three changed lines, the
         fabricated address gone, nothing else in the body moves.
  mi 19  DrawTransparentDepthRendererFeature.AddRenderPasses
         VA 0x1809092d0 -- the COMPOSITE witness: its stale tile also feeds a
         `Dictionary.TryGetValue` KEY, so restoring the value re-materializes
         that call. The duplicate is asserted on purpose below; see
         `test_mi19_composite_pin_the_restored_value_and_the_named_duplicate`.
"""
import hashlib
import re

import pytest

GUARD = 'UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException'

# mi -> (declaring type name, method name, VA on the archived build)
WITNESSES = {
    57: ('CustomGrabPassFeature', 'ShouldRenderBeforeTransparentDepth', 0x18090d8c0),
    19: ('DrawTransparentDepthRendererFeature', 'AddRenderPasses', 0x1809092d0),
}

# mi 57 after the fix, on top of `d0ed93e` (the call-instantiation round moved
# every body's hash: the spec recorded `aa70392e7b38` against `e07cfcd`, and
# the pre-fix body was `290022c330c2` there / `885857847b0a` here). A mismatch
# means this body moved -- re-derive the pin deliberately, do not paste a new
# hash over a red assertion.
MI57_ACCEPTED = '1194fde3349477e235b360e0c52d69ca727e34d5009cc79f2db1267710943d06'


def _lift(il, dec, mi):
    """Lift one witness, or skip when the fixture is a different build."""
    owner, name, va = WITNESSES[mi]
    method = il.meta.methods[mi]
    td = il.meta.typedefs[method.declaring]
    if td.name != owner or method.name != name or method.addr != va:
        pytest.skip('this fixture build has no %s.%s at %#x'
                    % (owner, name, va))
    return dec.lift_method(method, td)


def _guard_shape(text):
    """The guard's null test and its argument, as (test value, argument)."""
    m = re.search(
        r'if \(\(\(byte\*\)(\w+) \+ 0x10\)\[0\] == null\)\n\{\n\s*'
        + re.escape(GUARD) + r'\((\w+)\);', text)
    return None if m is None else (m.group(1), m.group(2))


def test_the_guard_names_the_slot_and_not_a_fabricated_address(
        baseline_game_decompiler):
    """The defect itself, at both witnesses.

    A `ThrowNullReferenceException(0)` here means a guard argument lost its
    value again; `((byte*)16)[0]` / `((byte*)32)[0]` are the fabricated
    dereferences of literal addresses 16 / 32 (the stale zero plus 0x10 /
    0x20), which is what a forwarded pre-call tile prints.
    """
    il, dec = baseline_game_decompiler
    for mi in (57, 19):
        text = '\n'.join(_lift(il, dec, mi))
        assert GUARD + '(0);' not in text
        assert '((byte*)16)[0]' not in text
        assert '((byte*)32)[0]' not in text
        shape = _guard_shape(text)
        assert shape is not None, text
        tested, argument = shape
        assert tested == argument


def test_mi57_is_the_clean_acceptance_witness(baseline_game_decompiler):
    """Three changed lines, and the rest of the body is byte-identical.

    The before/after pair (same build, in-process A/B):
      - `if (((byte*)16)[0] == null)`            -> `if (((byte*)obj1 + 0x10)[0] == null)`
      - `ThrowNullReferenceException(0);`        -> `ThrowNullReferenceException(obj1);`
      - `get_isActiveAndEnabled_Injected(((byte*)16)[0])`
                                                 -> `...(((byte*)obj1 + 0x10)[0])`
    The line count and the body hash pin the "nothing else moved" half.
    """
    il, dec = baseline_game_decompiler
    lines = _lift(il, dec, 57)
    text = '\n'.join(lines)
    assert 'if (((byte*)obj1 + 0x10)[0] == null)' in text
    assert '    ' + GUARD + '(obj1);' in text
    assert ('    return UnityEngine.Behaviour.get_isActiveAndEnabled_Injected'
            '(((byte*)obj1 + 0x10)[0]);') in text
    assert text.count(GUARD) == 1          # one guard call, no twins
    assert len(lines) == 36
    digest = hashlib.sha256(('\n'.join(lines) + '\n').encode('utf-8')).hexdigest()
    assert digest == MI57_ACCEPTED, (
        'the mi 57 body moved: expected %s, got %s' % (MI57_ACCEPTED, digest))


def test_mi19_composite_pin_the_restored_value_and_the_named_duplicate(
        baseline_game_decompiler):
    """mi 19 is a COMPOSITE site and this pin asserts BOTH halves.

    The same stale tile feeds two consumers in this method: the guard's
    argument *and* the key of `Dictionary.TryGetValue`. Restoring the value
    therefore also restores the key, which makes the key a bindable
    expression; `_note_use` materializes it (`state.py:2205-2223`) and the
    call's argument text then differs between two renderings, so `_bind`
    (`state.py:2265`) materializes the call itself while the condition keeps
    the full text. That is a SEPARATE `_bind`/`_call` materialization defect,
    not something this patch introduced -- every shape that restores the value
    produces it (round 8 measured four: read-decline with the escape recorded
    for every byref argument, with it recorded only where the width is
    unprovable, a faithful walk replication, and a tile-drop variant).

    The pin exists so the duplicate cannot spread silently: it is asserted
    here, with its exact current text, and it must be UPDATED DELIBERATELY
    when the materialization defect is fixed (the `TryGetValue` count then
    drops from 2 to 1). It is never an `xfail` and never a comment.
    """
    il, dec = baseline_game_decompiler
    lines = _lift(il, dec, 19)
    text = '\n'.join(lines)
    # half 1: the restored guard
    assert 'if (((byte*)obj1 + 0x10)[0] == null)' in text
    assert '    ' + GUARD + '(obj1);' in text
    assert ('    if (!(UnityEngine.Behaviour.get_isActiveAndEnabled_Injected'
            '(((byte*)obj1 + 0x10)[0])))') in text
    # half 2: the duplicate, exactly as it renders today
    assert '    int num1 = ((int*)((byte*)obj1 + 0x20))[0];' in text
    assert ('    bool flag8 = dictionary1.TryGetValue('
            '((int*)((byte*)obj1 + 0x20))[0], out renderObjectsPass1);') in text
    assert ('    if (!(dictionary1.TryGetValue(num1, '
            'out renderObjectsPass1)))') in text
    assert text.count('TryGetValue(') == 2
    # ...and the key is the same value both times (one expression, one temp)
    assert text.count('((int*)((byte*)obj1 + 0x20))[0]') == 2
