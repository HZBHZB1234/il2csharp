"""r6/t14: one `Monitor.Enter` must yield exactly one `Monitor.Exit`.

Roslyn compiles `lock (x) { body }` to

    objT = x;  bool taken = false;
    try { Monitor.Enter(objT, ref taken); body }
    finally { if (taken) Monitor.Exit(objT); }

and MSVC inlines a copy of that small finally at the normal-exit point, so
the native code contains the release TWICE -- once in the EH funclet and
once in the fall-through continuation. Both copies lift, and the second one
runs after the finally already released the monitor: `Monitor.Exit` on a
monitor the thread no longer owns throws SynchronizationLockException, so
the body did not behave like its source (ground truth:
Cysharp.Threading.Tasks.AsyncLazy.EnsureInitializedCore, unitask fixture,
mi 19718 / VA 0x180f3c890, whose source is `lock (syncLock) { ... }`).

`_lock_sugar` now proves the fall-through guard is the finally's own
inlined twin and either folds the whole region to the source's `lock` or,
where the region does not admit the fold, drops only the twin so the
finally stays the single release. Every proof is all-or-nothing: an
unproven shape keeps byte-identical old output, which is what the decline
arms below pin.

Measured over all 24,643 unitask method bodies (harness: `_r6lock_census3.py`
at the repo root; numbers and the per-method outcome table in
`validation_reports/r6_lock_audit.json`): 47 method bodies changed -- 7 to a
real `lock`, 40 to a correct single-exit try/finally -- the whole-tree
`Monitor.Exit` count fell 271 -> 217, the number of methods with more Exits
than Enters fell 104 -> 57, and the methods still showing a release after a
`finally` fell 35 -> 9. Those nine are EH-funclet mis-lifts (the clause's
flag or monitor lifted to a token with no definition, a parameter, an int, or
a value defined after the release), which a textual pass cannot prove and
which belong to the lifter's funclet register recovery.
"""

from il2cpp import Decompiler


def lock_pass(lines):
    return Decompiler.__new__(Decompiler)._lock_sugar(list(lines))


def counts(lines):
    ent = sum(1 for s in lines if 'Monitor.Enter(' in s)
    exi = sum(1 for s in lines if 'Monitor.Exit(' in s)
    return ent, exi


# the reproducer's stage shape: two dead copies, the lock-taken flag init
# and its dead address-of aliases before the Enter, the inverted-orientation
# guard in the EH finally, and the MSVC inline twin right after it.
FOLD = [
    "object obj1 = obj2;",
    "try",
    "{",
    "object obj5 = this.syncLock;",
    "bool flag1 = false;",
    "int num2 = 0;",
    "object obj7 = &flag1;",
    "object obj8 = &obj5;",
    "System.Threading.Monitor.Enter(this.syncLock, ref flag1);",
    "this.Body();",
    "}",
    "finally",
    "{",
    "if (!flag1)",
    "{",
    "}",
    "else",
    "{",
    "System.Threading.Monitor.Exit(obj5);",
    "}",
    "}",
    "if (!(!flag1))",
    "{",
    "System.Threading.Monitor.Exit(this.syncLock);",
    "}",
    "return;",
]

FOLDED = [
    "object obj1 = obj2;",
    "lock (this.syncLock)",
    "{",
    "this.Body();",
    "}",
    "return;",
]


# the same region in the already-normalised orientation (`if (flag1)`),
# which is what the renderer ships
CANON = [
    "try",
    "{",
    "object obj5 = this.syncLock;",
    "bool flag1 = false;",
    "System.Threading.Monitor.Enter(this.syncLock, ref flag1);",
    "this.Body();",
    "}",
    "finally",
    "{",
    "if (flag1)",
    "{",
    "System.Threading.Monitor.Exit(obj5);",
    "}",
    "}",
    "if (flag1)",
    "{",
    "System.Threading.Monitor.Exit(this.syncLock);",
    "}",
]

CANON_OUT = [
    "lock (this.syncLock)",
    "{",
    "this.Body();",
    "}",
]


# ---------------------------------------------------------------- the fold
def test_fold_produces_real_lock():
    assert lock_pass(FOLD) == FOLDED


def test_fold_single_exit():
    out = lock_pass(FOLD)
    assert counts(out) == (0, 0)
    assert out.count("lock (this.syncLock)") == 1


def test_fold_canonical_orientation():
    assert lock_pass(CANON) == CANON_OUT


def test_fold_deref_receiver_round_trips():
    """`*(&x + 0x0)` is the same object as `x` for the guard only."""
    lines = [
        "try",
        "{",
        "object obj5 = this.syncLock;",
        "bool flag1 = false;",
        "System.Threading.Monitor.Enter(this.syncLock, ref flag1);",
        "this.Body();",
        "}",
        "finally",
        "{",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(*(&obj5 + 0x0));",
        "}",
        "}",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(this.syncLock);",
        "}",
    ]
    assert lock_pass(lines) == CANON_OUT


# ------------------------------------------------- the single-exit drop
# a live prefix temp blocks the `lock` fold (the body still reads the
# captured monitor), so only the inlined twin is dropped and the finally
# stays as the single release
DROP_ONLY = [
    "try",
    "{",
    "object obj5 = this.syncLock;",
    "bool flag1 = false;",
    "int num2 = 0;",
    "System.Threading.Monitor.Enter(this.syncLock, ref flag1);",
    "this.Use(num2);",
    "this.AlsoUse(obj5);",
    "}",
    "finally",
    "{",
    "if (flag1)",
    "{",
    "System.Threading.Monitor.Exit(obj5);",
    "}",
    "}",
    "if (flag1)",
    "{",
    "System.Threading.Monitor.Exit(this.syncLock);",
    "}",
    "return;",
]

DROP_ONLY_OUT = [
    "try",
    "{",
    "object obj5 = this.syncLock;",
    "bool flag1 = false;",
    "int num2 = 0;",
    "System.Threading.Monitor.Enter(this.syncLock, ref flag1);",
    "this.Use(num2);",
    "this.AlsoUse(obj5);",
    "}",
    "finally",
    "{",
    "if (flag1)",
    "{",
    "System.Threading.Monitor.Exit(obj5);",
    "}",
    "}",
    "return;",
]


def test_twin_dropped_keeps_one_exit():
    assert lock_pass(DROP_ONLY) == DROP_ONLY_OUT
    assert counts(lock_pass(DROP_ONLY)) == (1, 1)


def test_live_flag_blocks_fold_not_the_drop():
    lines = list(DROP_ONLY)
    lines[8:8] = ["this.Saw(flag1);"]
    out = lock_pass(lines)
    assert out[0] == "try"
    assert counts(out) == (1, 1)


# the EH funclet reads both the flag and the monitor through the lifter's
# carried addresses (`obj8 = &flag1`, `obj9 = &obj6`), the clause carries
# the region's live-out phi copies in BOTH arms, and the join's own copies
# sit between the finally and the twin -- the real shape at
# UnityEngine.BeforeRenderHelper.Invoke (unitask mi 23678 / VA 0x181012930)
ALIASED = [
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
    "if (!(!flag1))",
    "{",
    "System.Threading.Monitor.Exit(obj6);",
    "}",
    "this.Use(obj15);",
]

# Round 9: obj17 has no surviving mention and its right side is a bare
# identifier, so `_lock_tail_dead`'s D3b admission drops both copies and the
# whole region folds. The emitted argument is the native Enter's static field.
ALIASED_OUT = [
    "lock (UnityEngine.BeforeRenderHelper.s_OrderBlocks)",
    "{",
    "this.Body();",
    "}",
    "object obj15 = UnityEngine.BeforeRenderHelper.s_OrderBlocks;",
    "this.Use(obj15);",
]

# The round-6 capability, kept: the SAME region with an unprovable tail copy
# (a division, which `_lock_obs_free_rhs` refuses) cannot fold, so the pass
# must fall back to dropping only the inlined twin. One Enter, one release
# still lives in the finally; no `lock` line may appear.
ALIASED_UNPROVABLE_TAIL = [
    ("object obj17 = num2 / 2;" if s.strip() == "object obj17 = obj6;" else s)
    for s in ALIASED
]
ALIASED_UNPROVABLE_TAIL_OUT = [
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
    "object obj17 = num2 / 2;",
    "}",
    "else",
    "{",
    "System.Threading.Monitor.Exit(*(obj9 + 0x0));",
    "object obj17 = num2 / 2;",
    "}",
    "}",
    "object obj15 = UnityEngine.BeforeRenderHelper.s_OrderBlocks;",
    "this.Use(obj15);",
]


def test_aliased_folds_to_one_lock():
    """Round 9 re-base: the alias chain proves the finally's Exit names the
    Enter monitor, and the clause copies are observation-free with no live
    reader, so the region now FOLDS instead of only dropping the twin.

    Measured soundness facts (all load-bearing):
      * the emitted `lock (...)` argument is the Enter argument
        `UnityEngine.BeforeRenderHelper.s_OrderBlocks`;
      * both Exits on the pass input -- `*(obj9 + 0x0)` and `obj6` -- resolve
        through `obj6 = s_OrderBlocks; obj9 = &obj6;` to that same monitor;
      * each dropped `object obj17 = obj6;` declares a token with NO surviving
        mention and a bare-identifier RHS (`_lock_obs_free_rhs` True).
    Reverting the round-9 hunk (`_lock_tail_dead`'s D3b call to
    `_lock_obs_free_rhs`) restores the exact old twin-drop-only text below.
    """
    import inspect
    import re

    import il2cpp.dec.highlevel as HL

    out = lock_pass(ALIASED)
    assert out == ALIASED_OUT

    locks = [s.strip() for s in out if s.strip().startswith("lock (")]
    assert locks == ["lock (UnityEngine.BeforeRenderHelper.s_OrderBlocks)"], out
    # one lock owns the single implicit release: no textual Enter/Exit and
    # certainly no SECOND Exit survives the fold
    assert counts(out) == (0, 0), out
    assert not any("Monitor.Enter(" in s or "Monitor.Exit(" in s for s in out)

    st = [s.strip() for s in ALIASED]
    d = Decompiler.__new__(Decompiler)
    enter = [s for s in st if "Monitor.Enter(" in s][0]
    mon = enter.split("Monitor.Enter(")[1].split(", ref ")[0]
    assert mon == locks[0][len("lock ("):-1]
    for exit_line in [s for s in st if "Monitor.Exit(" in s]:
        ex = exit_line.split("Monitor.Exit(")[1].rsplit(");", 1)[0]
        assert d._lock_alias(st, ex, mon), (exit_line, mon)
        assert d._lock_resolve(st, ex, True) == \
            d._lock_resolve(st, mon, True) == mon
    tails = [s for s in st if "obj17" in s]
    assert len(tails) == 2
    for s in tails:
        tok = HL._HighLevelMixin._lock_pure_stmt(s)
        assert tok == "obj17" and HL._HighLevelMixin._lock_declares(s, tok)
        assert HL._HighLevelMixin._lock_obs_free_rhs(s) is True
    rx = re.compile(r"(?<![\w.])obj17(?![\w])")
    assert not any(rx.search(s) for s in out)

    saved = inspect.getattr_static(HL._HighLevelMixin, "_lock_obs_free_rhs")
    HL._HighLevelMixin._lock_obs_free_rhs = lambda *a, **k: False
    try:
        old = lock_pass(ALIASED)
    finally:
        setattr(HL._HighLevelMixin, "_lock_obs_free_rhs", saved)
    assert old != ALIASED_OUT and "try" in old
    assert counts(old) == (1, 1)
    assert not any(s.strip().startswith("lock (") for s in old)


def test_twin_drop_only_when_the_tail_is_unprovable():
    """Keep round 6's own capability: `object obj17 = num2 / 2;` is pure glue
    but its dividing RHS can throw, so `_lock_obs_free_rhs` refuses D3b and
    the fold cannot proceed. The pass must then drop ONLY the inlined twin:
    one Enter, one release in the finally, no `lock` line."""
    import inspect

    import il2cpp.dec.highlevel as HL

    out = lock_pass(ALIASED_UNPROVABLE_TAIL)
    assert out == ALIASED_UNPROVABLE_TAIL_OUT, out
    assert counts(out) == (1, 1), out
    assert not any(s.strip().startswith("lock (") for s in out)
    assert any("finally" in s for s in out)
    assert sum(1 for s in out if "Monitor.Exit(" in s) == 1

    # the round-9 gate is load-bearing: without it the unprovable RHS would
    # be admitted and the region would fold, breaking this round-6 pin
    saved = inspect.getattr_static(HL._HighLevelMixin, "_lock_obs_free_rhs")
    HL._HighLevelMixin._lock_obs_free_rhs = lambda *a, **k: True
    try:
        broad = lock_pass(ALIASED_UNPROVABLE_TAIL)
    finally:
        setattr(HL._HighLevelMixin, "_lock_obs_free_rhs", saved)
    assert [s.strip() for s in broad
            if s.strip().startswith("lock (")] == [
        "lock (UnityEngine.BeforeRenderHelper.s_OrderBlocks)"], broad


def test_roslyn_zero_init_capture_alias():
    """`object obj4 = 0;` (Roslyn's declaration) then `obj4 = x;` (the
    capture) then Enter(x): the finally's Exit(obj4) is proved to name the
    entered monitor, so the region folds (System.Globalization.CultureInfo.
    get_TextInfo, unitask mi 8404)."""
    lines = [
        "object obj4 = 0;",
        "try",
        "{",
        "obj4 = System.Globalization.CultureInfo._parent;",
        "int num1 = 0;",
        "object obj9 = &flag1;",
        "object obj10 = &obj4;",
        "bool flag1 = false;",
        "System.Threading.Monitor.Enter(System.Globalization.CultureInfo._parent, ref flag1);",
        "this.Body();",
        "}",
        "finally",
        "{",
        "if (!flag1)",
        "{",
        "}",
        "else",
        "{",
        "System.Threading.Monitor.Exit(obj4);",
        "}",
        "}",
        "if (!(!flag1))",
        "{",
        "System.Threading.Monitor.Exit(System.Globalization.CultureInfo._parent);",
        "}",
    ]
    out = lock_pass(lines)
    assert counts(out) == (0, 0)
    assert out == ["object obj4 = 0;", "lock (System.Globalization.CultureInfo._parent)",
                   "{", "this.Body();", "}"]


def test_clause_tail_copies_block_the_fold_only():
    """A clause whose arms BOTH carry the region's live-out phi copies can
    still lose its twin (the copies belong to the region), but it must not
    fold to `lock`: the copies would vanish with the finally."""
    lines = [
        "try",
        "{",
        "object obj5 = this.syncLock;",
        "bool flag1 = false;",
        "System.Threading.Monitor.Enter(this.syncLock, ref flag1);",
        "this.Body();",
        "}",
        "finally",
        "{",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(obj5);",
        "object obj9 = obj5;",
        "}",
        "else",
        "{",
        "object obj9 = obj5;",
        "}",
        "}",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(this.syncLock);",
        "}",
        "this.Use(obj9);",
    ]
    out = lock_pass(lines)
    assert counts(out) == (1, 1)
    assert out[0] == "try"
    assert out.count("object obj9 = obj5;") == 2
    assert out[-1] == "this.Use(obj9);"


# ------------------------------------------------------- the decline arms
def _decline(lines):
    """Every decline arm must keep BYTE-IDENTICAL old output."""
    out = lock_pass(lines)
    assert out == lines, out
    return out


def test_decline_guard_tests_a_different_flag():
    lines = list(CANON)
    lines[12] = "if (flag2)"
    _decline(lines)


def test_decline_enter_flag_differs_from_guard_flag():
    lines = list(CANON)
    lines[4] = "System.Threading.Monitor.Enter(this.syncLock, ref flag2);"
    _decline(lines)


def test_decline_aliased_flag():
    """`obj9 = &flag1` then a guard on the alias: the `ref` flag the Enter
    took is not the token the guard tests, so nothing is proved."""
    lines = list(CANON)
    lines[12] = "if (*(obj9 + 0x0) != 0)"
    _decline(lines)


def test_decline_guard_exits_a_different_monitor():
    lines = list(CANON)
    lines[12] = "System.Threading.Monitor.Exit(this.otherLock)"
    _decline(lines)


def test_decline_twin_exits_a_different_monitor():
    lines = list(CANON)
    lines[16] = "System.Threading.Monitor.Exit(this.otherLock)"
    _decline(lines)


def test_decline_monitor_temp_is_not_a_plain_copy():
    lines = list(CANON)
    lines[2] = "object obj5 = this.GetSyncLock();"
    _decline(lines)


def test_decline_monitor_temp_written_twice():
    lines = list(CANON)
    lines.insert(4, "obj5 = this.syncLock;")
    _decline(lines)


def test_decline_statement_between_finally_and_twin():
    """An early `return` between the finally and the guard: the trailing
    guard is not the fall-through twin any more."""
    lines = list(CANON)
    lines.insert(14, "return;")
    _decline(lines)


def test_decline_nested_lock_in_the_body():
    lines = list(CANON)
    lines[6:6] = [
        "System.Threading.Monitor.Enter(this.inner, ref flag2);",
    ]
    _decline(lines)


def test_decline_exit_inside_the_protected_body():
    lines = list(CANON)
    lines[6:6] = ["System.Threading.Monitor.Exit(obj5);"]
    _decline(lines)


def test_decline_finally_carries_more_work():
    lines = list(CANON)
    lines[11:11] = ["this.Cleanup();"]
    _decline(lines)


def test_decline_guard_without_exit():
    lines = list(CANON)
    lines[12] = "this.Other();"
    _decline(lines)


def test_decline_try_catch_finally():
    """try/catch + finally: the `}` before `finally` closes the CATCH, so
    the try's own braces never pair with it and the region declines."""
    lines = [
        "try",
        "{",
        "bool flag1 = false;",
        "object obj5 = this.syncLock;",
        "System.Threading.Monitor.Enter(this.syncLock, ref flag1);",
        "this.Body();",
        "}",
        "catch (System.Exception obj6)",
        "{",
        "this.Log(obj6);",
        "}",
        "finally",
        "{",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(obj5);",
        "}",
        "}",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(this.syncLock);",
        "}",
    ]
    _decline(lines)


def test_decline_enter_outside_the_try():
    lines = [
        "object obj5 = this.syncLock;",
        "bool flag1 = false;",
        "System.Threading.Monitor.Enter(this.syncLock, ref flag1);",
        "try",
        "{",
        "this.Body();",
        "}",
        "finally",
        "{",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(obj5);",
        "}",
        "}",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(this.syncLock);",
        "}",
    ]
    _decline(lines)


def test_decline_goto_into_the_region():
    """A `goto` from outside into a label inside the protected body: the
    lock fold would let that path skip Monitor.Enter, so it declines."""
    lines = list(CANON)
    lines.insert(6, "L_180f3c8c0:")
    lines[:0] = ["if (this.Skip)", "{", "goto L_180f3c8c0;", "}"]
    _decline(lines)


def test_decline_no_finally_at_all():
    lines = [
        "bool flag1 = false;",
        "System.Threading.Monitor.Enter(this.syncLock, ref flag1);",
        "this.Body();",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(this.syncLock);",
        "}",
    ]
    _decline(lines)


def test_decline_second_monitor_between_finally_and_twin():
    """A bare `Monitor.Exit` between the finally and the guard: the release
    structure is not the compiler's two-copy form, so nothing is proved."""
    lines = list(CANON)
    lines.insert(14, "System.Threading.Monitor.Exit(this.syncLock);")
    _decline(lines)


def test_inbody_twin_dropped():
    """The real shape at Cysharp.Threading.Tasks.Internal.
    SingleAssignmentDisposable.get_IsDisposed (unitask mi 23108): MSVC put
    the inlined copy of the finally INSIDE the protected range (the
    source's `lock (gate) { return disposed; }` releases before its
    return), so the copy lifted as the try body's own release and the
    reconstructed finally then released again."""
    lines = [
        "try",
        "{",
        "object obj1 = 0;",
        "object obj2 = this.gate;",
        "bool flag1 = false;",
        "System.Threading.Monitor.Enter(this.gate, ref flag1);",
        "obj1 = this.disposed;",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(this.gate);",
        "}",
        "}",
        "finally",
        "{",
        "if (!flag1)",
        "{",
        "bool flag2 = obj1;",
        "}",
        "else",
        "{",
        "System.Threading.Monitor.Exit(obj2);",
        "bool flag2 = obj1;",
        "}",
        "}",
        "flag2 = this.disposed;",
        "return flag2;",
    ]
    out = lock_pass(lines)
    assert counts(out) == (1, 1)
    assert out == [
        "try",
        "{",
        "object obj1 = 0;",
        "object obj2 = this.gate;",
        "bool flag1 = false;",
        "System.Threading.Monitor.Enter(this.gate, ref flag1);",
        "obj1 = this.disposed;",
        "}",
        "finally",
        "{",
        "if (!flag1)",
        "{",
        "bool flag2 = obj1;",
        "}",
        "else",
        "{",
        "System.Threading.Monitor.Exit(obj2);",
        "bool flag2 = obj1;",
        "}",
        "}",
        "flag2 = this.disposed;",
        "return flag2;",
    ]


def test_decline_inbody_release_that_clears_the_flag():
    """`Monitor.Exit` inside the body followed by `flag1 = false;` is the
    one legitimate in-body release (the source really did hand the monitor
    back and disarm the finally): keep today's output."""
    lines = [
        "try",
        "{",
        "object obj2 = this.gate;",
        "bool flag1 = false;",
        "System.Threading.Monitor.Enter(this.gate, ref flag1);",
        "obj1 = this.disposed;",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(this.gate);",
        "}",
        "flag1 = false;",
        "}",
        "finally",
        "{",
        "if (!flag1)",
        "{",
        "}",
        "else",
        "{",
        "System.Threading.Monitor.Exit(obj2);",
        "}",
        "}",
    ]
    _decline(lines)


def test_decline_inbody_release_of_a_different_monitor():
    lines = [
        "try",
        "{",
        "object obj2 = this.gate;",
        "bool flag1 = false;",
        "System.Threading.Monitor.Enter(this.gate, ref flag1);",
        "obj1 = this.disposed;",
        "if (flag1)",
        "{",
        "System.Threading.Monitor.Exit(this.otherGate);",
        "}",
        "}",
        "finally",
        "{",
        "if (!flag1)",
        "{",
        "}",
        "else",
        "{",
        "System.Threading.Monitor.Exit(obj2);",
        "}",
        "}",
    ]
    _decline(lines)
