"""rev-d / t20 review: the round-6 ALIASED rebase is a PROOF, not a relaxation.

Reviewed commit 91054a5 (`Re-base the round-6 ALIASED pin ...`), parent 330e645.
The source hunk under test is 38d6f0c's D3b observation-free gate in
`_HighLevelMixin._lock_tail_dead` (hunk @@ -844,7 +898,14 @@):

        else:
            if not self._lock_obs_free_rhs(s):
                return False
        return True

That hunk ADMITS the dead tail copy (and thus the fold). Forcing it to reject
must restore the exact pre-t13 twin-drop-only text; forcing it to accept must
make an unprovable tail fold. Both directions are pinned here with the
fixture's own stage lines -- no instruction double, no hard-coded fold result.
The source-level (non-monkeypatch) revert receipt is recorded in the review
report: arms built with `git archive` under %TEMP% and highlevel.py edited there.
"""
import sys
from pathlib import Path

import pytest

import il2cpp.dec.highlevel as HL
from il2cpp import Decompiler

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_r6_lock import (  # noqa: E402
    ALIASED, ALIASED_OUT, ALIASED_UNPROVABLE_TAIL,
    ALIASED_UNPROVABLE_TAIL_OUT, counts, lock_pass,
)

# The EXACT pre-t13 expected text (parent 330e645's ALIASED_OUT), transcribed
# from the reviewed diff. The fold must come back to these 24 lines when the
# round-9 gate is reverted -- not merely "some try/finally".
OLD_ALIASED_OUT = [
    "try",
    "{",
    "object obj6 = UnityEngine.BeforeRenderHelper.s_OrderBlocks;",
    "bool flag1 = false;",
    "int num2 = 0;",
    "object obj8 = &flag1;",
    "object obj9 = &obj6;",
    "System.Threading.Monitor.Enter(UnityEngine.BeforeRenderHelper.s_OrderBlocks, ref flag1);",
    "this.Body();",
    "}",
    "finally",
    "{",
    "if (*(obj8 + 0x0) == 0)",
    "{",
    "object obj17 = obj6;",
    "}",
    "else",
    "{",
    "System.Threading.Monitor.Exit(*(obj9 + 0x0));",
    "object obj17 = obj6;",
    "}",
    "}",
    "object obj15 = UnityEngine.BeforeRenderHelper.s_OrderBlocks;",
    "this.Use(obj15);",
]

MON = "UnityEngine.BeforeRenderHelper.s_OrderBlocks"


def _gate(monkeypatch, value):
    monkeypatch.setattr(HL._HighLevelMixin, '_lock_obs_free_rhs',
                        lambda *a, **k: value)


def _enter_monitor(lines):
    enter = [s.strip() for s in lines if 'Monitor.Enter(' in s]
    assert len(enter) == 1
    return enter[0].split('Monitor.Enter(')[1].split(', ref ')[0]


# --------------------------------------------------------- the fold is proved
def test_emitted_lock_argument_is_the_native_enter_argument():
    out = lock_pass(ALIASED)
    assert out == ALIASED_OUT
    locks = [s.strip() for s in out if s.strip().startswith('lock (')]
    assert len(locks) == 1, out
    assert locks[0] == 'lock (%s)' % MON, out
    assert _enter_monitor(ALIASED) == MON
    assert locks[0][len('lock ('):-1] == _enter_monitor(ALIASED)


def test_both_inlined_exits_resolve_to_the_enter_monitor():
    dec = Decompiler.__new__(Decompiler)
    st = [s.strip() for s in ALIASED]
    mon = _enter_monitor(st)
    exits = [s for s in st if 'Monitor.Exit(' in s]
    assert len(exits) == 2, exits
    # the alias chain the resolution must travel through is present verbatim
    assert 'object obj6 = %s;' % MON in st
    assert 'object obj9 = &obj6;' in st
    for line in exits:
        arg = line.split('Monitor.Exit(')[1].rsplit(');', 1)[0]
        assert dec._lock_alias(st, arg, mon), (line, mon)
        assert dec._lock_resolve(st, arg, True) == \
            dec._lock_resolve(st, mon, True) == mon


def test_counts_zero_is_a_consequence_not_a_fudge():
    out = lock_pass(ALIASED)
    # The folded text contains no Enter/Exit at all, so (0, 0) follows from
    # the text rather than being a separately asserted convenience.
    assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s for s in out), out
    assert counts(out) == (0, 0), out
    assert sum(1 for s in out if s.strip().startswith('lock (')) == 1
    # no second exit can survive: the whole try/finally is gone
    assert not any('finally' in s for s in out)


def test_dropped_tail_copies_are_observation_free_and_unmentioned():
    st = [s.strip() for s in ALIASED]
    tails = [s for s in st if 'obj17' in s]
    assert len(tails) == 2, tails
    for s in tails:
        assert HL._HighLevelMixin._lock_pure_stmt(s) == 'obj17'
        assert HL._HighLevelMixin._lock_declares(s, 'obj17')
        assert HL._HighLevelMixin._lock_obs_free_rhs(s) is True
    out = lock_pass(ALIASED)
    import re
    rx = re.compile(r'(?<![\w.])obj17(?![\w])')
    assert not any(rx.search(s) for s in out), out


# -------------------------------------------------------- the revert direction
def test_gate_reject_restores_exact_pre_t13_text(monkeypatch):
    """Source-neutering the round-9 hunk is the authoritative receipt (arms);
    this pin demands the SAME exact 18-line text under a gate forced to reject.
    """
    _gate(monkeypatch, False)
    old = lock_pass(ALIASED)
    assert old == OLD_ALIASED_OUT, old
    assert counts(old) == (1, 1)
    assert not any(s.strip().startswith('lock (') for s in old)
    assert sum(1 for s in old if 'Monitor.Exit(' in s) == 1


# ------------------------------------------------- twin-drop-only still pinned
def test_unprovable_tail_declines_at_the_observation_free_gate(monkeypatch):
    # First pin the CAPABILITY on the untouched source: twin dropped, the
    # try/finally and its single release kept, no lock at all.
    out = lock_pass(ALIASED_UNPROVABLE_TAIL)
    assert out == ALIASED_UNPROVABLE_TAIL_OUT, out
    assert counts(out) == (1, 1), out
    assert not any(s.strip().startswith('lock (') for s in out), out
    assert any('finally' in s for s in out), out
    assert sum(1 for s in out if 'Monitor.Exit(' in s) == 1

    # It is the OBSERVATION-FREE gate that refuses, not an earlier gate:
    # forcing exactly that one fact to accept makes the SAME input fold.
    _gate(monkeypatch, True)
    broad = lock_pass(ALIASED_UNPROVABLE_TAIL)
    assert broad == ALIASED_OUT, broad
    assert counts(broad) == (0, 0)

    # The gate fact itself distinguishes the two tails.
    monkeypatch.undo()
    assert HL._HighLevelMixin._lock_obs_free_rhs(
        'object obj17 = obj6;') is True
    assert HL._HighLevelMixin._lock_obs_free_rhs(
        'object obj17 = num2 / 2;') is False
