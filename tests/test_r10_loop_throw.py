"""Round 10 / t3: a loop's real throw arm must survive as post-loop code.

Native ground truth (unitask fixture @ main c7b78b7, mi 20031,
VA 0x180f45170, Cysharp.Threading.Tasks.PlayerLoopHelper.FindLoopSystemIndex):

  0x180f451b3 cmp r8d,eax            ; i vs playerLoopList.Length
  0x180f451b6 jge 0x180f45219        ; loop-condition false -> THROW block
  0x180f451ed jne 0x180f451f6        ; match -> return i
  0x180f451f4 jmp 0x180f451b0        ; back edge
  0x180f45219..0x180f4528a           ; build "Target PlayerLoopSystem ..." +
                                     ; System.Exception..ctor + raise + int3

Before the fix the jge arm was pruned as if it were an IL2CPP null-guard stub:
the header became a bare `jmp`, the loop rendered `do { ... break; } while
(true); return i;`, and BOTH `i < Length` and the exception construction were
gone. Two guards now carry the proof:

  1. `_abort_carries_managed_throw` also keeps an abort block that contains a
     metadata-unique System.Exception..ctor plus a second call (a source-level
     `throw new Exception(...)`), while a lone unregistered raise call + int3
     (a real compiler guard stub) stays pruned.
  2. `_loop_throw_continuation` makes that kept throw arm the loop's after-
     continuation and `_leave_loop` inlines the sibling pure `ret` at its
     branch, instead of picking the `ret` and dropping the throw.

Counterexamples pinned below: a lone-call guard stub must NOT be kept; a
header without a jcc, an abort that is not a managed throw, a non-pure ret,
and a throw target that is not a loop exit must NOT trigger the restructuring.
"""
import os
import sys
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from iced_x86 import Mnemonic  # noqa: E402

from il2cpp.dec.analyze import _AnalyzeMixin  # noqa: E402
from il2cpp.dec.emit import _EmitMixin  # noqa: E402
from game_support import find_method, lift_text  # noqa: E402


# ---------------------------------------------------------------------------
# portable: the managed-exception-construction proof and its counterexample
# ---------------------------------------------------------------------------

class _Call:
    def __init__(self, target):
        self.mnemonic = Mnemonic.CALL
        self.near_branch_target = target


def _throw_dec():
    """One unique method per call target; 0x200 is System.Exception..ctor."""
    def td(ns, name):
        return NS(namespace=ns, name=name)
    meta = NS(
        typedefs=[td('System', 'Exception'), td('Game', 'Logic')],
        methods=[NS(declaring=0, name='.ctor'), NS(declaring=1, name='ThrowX')],
    )
    il = NS(meta=meta, addr_candidates={
        0x100: [('method', 1)],   # a managed helper
        0x200: [('method', 0)],   # System.Exception..ctor
    })
    return NS(il=il, L=NS(il=il))


def _block(targets):
    return NS(insns=[_Call(t) for t in targets], bid=0, preds=[])


def test_exception_construction_block_is_kept():
    """`new System.Exception(...)` + an unregistered raise call is real flow.

    The ctor is deliberately the LAST call: the pre-fix rule looked only at
    that call, saw the System namespace, and pruned the block. Keeping it
    now is what makes this pin fail on a source revert.
    """
    dec = _throw_dec()
    assert _AnalyzeMixin._abort_carries_managed_throw(
        dec, _block([0x999, 0x200])) is True


def test_lone_guard_stub_is_still_pruned():
    """COUNTEREXAMPLE: one unregistered raise call + int3 has no managed
    .ctor, so the exit-block guard must not keep compiler scaffolding."""
    dec = _throw_dec()
    stub = _block([0x999])  # no metadata candidate at all
    assert _AnalyzeMixin._abort_carries_managed_throw(dec, stub) is False
    # a single call, even when it is the Exception ctor, is not a construction
    assert _AnalyzeMixin._abort_carries_managed_throw(
        dec, _block([0x200])) is False


def test_ambiguous_exception_ctor_declines():
    dec = _throw_dec()
    dec.il.addr_candidates[0x200] = [('method', 0), ('method', 1)]
    # the only other call is unregistered, so the pre-existing "unique
    # non-System helper" rule cannot keep this block either
    assert _AnalyzeMixin._abort_carries_managed_throw(
        dec, _block([0x200, 0x999])) is False


# ---------------------------------------------------------------------------
# portable: the exit-block structuring decision, without a binary
# ---------------------------------------------------------------------------

def _loop_dec(keep_throw=True):
    return NS(_abort_carries_managed_throw=lambda b: keep_throw)


def _loop_blocks(hdr_term, throw_term=('abort',), ret_term=('ret',),
                 ret_stmts=(), throw_in_exits=True):
    # bid 0 header, 1 in-loop body, 2 throw exit, 3 pure ret exit
    blocks = [
        NS(term=hdr_term),
        NS(term=('jmp', 0)),
        NS(term=throw_term),
        NS(term=ret_term, stmts=list(ret_stmts)),
    ]
    exits = {2, 3} if throw_in_exits else {3}
    return blocks, exits


def test_header_throw_exit_swaps_with_sibling_return():
    """mi 20031's shape: header jcc -> throw, body jcc -> pure ret."""
    dec = _loop_dec()
    blocks, exits = _loop_blocks(('jcc', 2, 1))
    got = _EmitMixin._loop_throw_continuation(dec, blocks, 0, {0, 1}, exits)
    assert got == (2, 3)


def test_guard_stub_exit_is_not_a_continuation():
    """COUNTEREXAMPLE: an abort that is only a compiler guard stub must not
    steal the after-loop slot from the real return."""
    dec = _loop_dec(keep_throw=False)
    blocks, exits = _loop_blocks(('jcc', 2, 1))
    assert _EmitMixin._loop_throw_continuation(
        dec, blocks, 0, {0, 1}, exits) is None


def test_non_jcc_header_declines():
    """COUNTEREXAMPLE: a genuine do-while (condition at the latch, header
    falls through) has no header jcc and must not be restructured."""
    dec = _loop_dec()
    blocks, exits = _loop_blocks(('fall', 1))
    assert _EmitMixin._loop_throw_continuation(
        dec, blocks, 0, {0, 1}, exits) is None
    blocks, exits = _loop_blocks(('jmp', 1))
    assert _EmitMixin._loop_throw_continuation(
        dec, blocks, 0, {0, 1}, exits) is None


def test_non_pure_return_declines():
    """COUNTEREXAMPLE: a return arm with its own statements cannot be
    inlined at the branch, so the structuring must decline."""
    dec = _loop_dec()
    blocks, exits = _loop_blocks(('jcc', 2, 1), ret_stmts=['x = 1;'])
    assert _EmitMixin._loop_throw_continuation(
        dec, blocks, 0, {0, 1}, exits) is None


def test_throw_not_an_exit_declines():
    dec = _loop_dec()
    blocks, exits = _loop_blocks(('jcc', 2, 1), throw_in_exits=False)
    assert _EmitMixin._loop_throw_continuation(
        dec, blocks, 0, {0, 1}, exits) is None


# ---------------------------------------------------------------------------
# fixture-backed: the whole body, end to end
# ---------------------------------------------------------------------------

@pytest.mark.game("unitask")
def test_find_loop_system_index_keeps_bound_and_throw(raw_game_decompiler):
    il, dec = raw_game_decompiler
    mi, _m, _td = find_method(il, 'PlayerLoopHelper', 'FindLoopSystemIndex', params=2)
    text = lift_text(il, dec, mi)
    # the native `cmp r8d,eax; jge throw` is the loop bound again
    assert 'num1 < playerLoopList.Length' in text
    assert 'while (true)' not in text
    # the match arm returns from inside the loop (not a swallowed break)
    assert 'return num1;' in text
    # the jge target is structured AFTER the loop as the exception construction
    exit_at = text.find('new System.Exception(string.Concat(')
    assert exit_at > 0
    assert 'Target PlayerLoopSystem does not found. Type:' in text
    assert text.index('return num1;') < exit_at
    # the guard stubs (bare int3 raise helpers) are still pruned
    assert 'NullReferenceException' not in text
