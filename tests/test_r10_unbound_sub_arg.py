"""Round 10 blocker (rev-b): a stale GPR must not become an undeclared temp.

mi 20031 @ c7b78b7 restored the post-loop throw, but the reconstructed call
printed a fourth argument the native code never writes:

  0x180f45221 mov ecx,19h
  0x180f45226 mov rdx,rbp
  0x180f45229 call 0x1800040f0     ; RCX/RDX set; R9 NOT set anywhere
  -> sub_1800040f0(25, systemType, num1, obj10)

`obj10` was an unbound local (CS0103, invisible to the parse gate). The fix
drops a trailing GPR position whose register no native instruction in the
whole method writes. It never invents a declaration or a `default` value,
and it declines when the method cannot be decoded.
"""
import os
import re
import sys
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from il2cpp.lifter.calls import _CallsMixin  # noqa: E402
from game_support import find_method, lift_text  # noqa: E402


def _fake(written_positions):
    ids = set()
    for i in written_positions:
        ids |= _CallsMixin._ARG_GPR_IDS[i]
    return NS(_ARG_GPR_IDS=_CallsMixin._ARG_GPR_IDS,
              _native_written_argregs=lambda: frozenset(ids))


def test_trailing_unwritten_gpr_is_trimmed():
    # RCX/RDX/R8 written somewhere in the method; R9 never written
    dec = _fake((0, 1, 2))
    assert _CallsMixin._trim_unproven_trailing_gpr(
        dec, ['25', 'systemType', 'num1', 'obj10']) == [
            '25', 'systemType', 'num1']


def test_proven_fourth_gpr_is_kept():
    dec = _fake((0, 1, 2, 3))
    assert _CallsMixin._trim_unproven_trailing_gpr(
        dec, ['a', 'b', 'c', 'd']) == ['a', 'b', 'c', 'd']


def test_no_decode_declines():
    dec = NS(_ARG_GPR_IDS=_CallsMixin._ARG_GPR_IDS,
             _native_written_argregs=lambda: None)
    args = ['a', 'b', 'c', 'd']
    assert _CallsMixin._trim_unproven_trailing_gpr(dec, args) is args


def test_interior_unwritten_with_later_write_keeps_prefix():
    dec = _fake((0, 2, 3))  # RDX unwritten but R8/R9 are -> no trailing trim
    assert _CallsMixin._trim_unproven_trailing_gpr(
        dec, ['a', 'b', 'c', 'd']) == ['a', 'b', 'c', 'd']


def test_only_first_two_proven_declines_to_two():
    dec = _fake((0, 1))
    assert _CallsMixin._trim_unproven_trailing_gpr(
        dec, ['a', 'b', 'c', 'd']) == ['a', 'b']


@pytest.mark.game("unitask")
def test_find_loop_system_index_has_no_unbound_temp(raw_game_decompiler):
    il, dec = raw_game_decompiler
    mi, _m, _td = find_method(il, 'PlayerLoopHelper', 'FindLoopSystemIndex', params=2)
    text = lift_text(il, dec, mi)
    # the stale fourth argument is gone; the three proved arguments remain
    assert 'sub_1800040f0(25, systemType, num1)' in text
    assert 'obj10' not in text and 'obj11' not in text
    # every objN that IS printed has a declaration in this body
    declared = set(re.findall(r'\bobject\s+(obj\d+)\s*=', text))
    for tok in set(re.findall(r'\bobj\d+\b', text)):
        assert tok in declared, 'undeclared local %s in %s' % (tok, text)
