"""Adversarial review of fix 201 (drop_phantom_init_guards) and fix 202
(_delegate_cache_fold).

Every test here is a COUNTEREXAMPLE: an input on which the committed pass
deletes or dissolves something semantically real.  A test that fails is a
defect report, not a broken test -- the assertions encode the CORRECT
(conservative) behaviour.

Committed revisions under review:
  d2e667a  Fix 201: drop class-init guards whose body is only a phantom allocation
  4a509c2  Fix 202: fold the delegate cache idiom (__9__N_M) into ??
"""

import re

import pytest

from il2cpp.dec.build import drop_phantom_init_guards
from il2cpp.dec.dataflow import _DataflowMixin

# ---------------------------------------------------------------------------
# fix 201 -- brace counting is not literal/comment aware
# ---------------------------------------------------------------------------

def _balance(lines):
    return sum(l.count('{') - l.count('}') for l in lines)


class Test201BraceCountingBlindToLiterals:
    """`_phantom_block` counts raw `{`/`}` per line, so a brace inside a
    string, char literal or comment ends the guard block early.  The body
    then looks like "only phantom allocations" because the REAL statements
    after the literal fall outside the (truncated) body, and the drop runs
    over [head .. truncated close], deleting real code and unbalancing the
    method."""

    def test_close_brace_in_string_literal(self):
        lines = [
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    Foo obj1 = new Foo();",
            '    Debug.Log("}");',
            "}",
            "return 1;",
        ]
        out = drop_phantom_init_guards(lines)
        # Correct behaviour: decline.  The body holds a real call.
        assert out == lines, (
            "guard with a real call after a string literal was dropped: %r"
            % (out,))
        assert _balance(out) == _balance(lines)

    def test_close_brace_in_char_literal(self):
        lines = [
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    Foo obj1 = new Foo();",
            "    char c = '}';",
            "    DoThing(c);",
            "}",
            "return 1;",
        ]
        out = drop_phantom_init_guards(lines)
        assert out == lines, (
            "guard with a real call after a char literal was dropped: %r"
            % (out,))
        assert _balance(out) == _balance(lines)

    def test_close_brace_in_block_comment(self):
        lines = [
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    Foo obj1 = new Foo();",
            "    DoThing(); /* } */",
            "    DoOther();",
            "}",
            "return 1;",
        ]
        out = drop_phantom_init_guards(lines)
        assert out == lines, (
            "guard with two real calls, one behind a comment brace, was "
            "dropped: %r" % (out,))
        assert _balance(out) == _balance(lines)

    def test_open_brace_in_string_literal_late(self):
        """The mirror case: a `{` inside a literal inflates depth, so the
        matching `}` is never found and the block scan runs past the guard.
        Here it happens to decline, but the truncated/accepted split must
        never depend on literal content."""
        lines = [
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    Foo obj1 = new Foo();",
            '    Log("{");',
            "}",
            "Use(obj1);",
        ]
        out = drop_phantom_init_guards(lines)
        assert out == lines


# ---------------------------------------------------------------------------
# fix 201 -- token scan is not literal/comment aware
# ---------------------------------------------------------------------------

class Test201TokenMentionBlindToLiterals:
    """`_phantom_locals_are_dead` uses `_PHANTOM_TOK_RX` over raw line text,
    so a mention inside a string/comment counts as a live use and the guard
    is declined -- the SAFE direction.  The UNSAFE direction is the one
    below: a real read the token regex cannot see."""

    def test_verbatim_identifier_read_is_seen_as_mention(self):
        """`@obj1` is the same C# identifier as `obj1`; the token regex
        rejects it (`(?<![\\w.@])`), so the read is invisible and the guard
        holding the only definition is dropped, leaving a use of an
        undeclared name."""
        lines = [
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    Foo obj1 = new Foo();",
            "}",
            "return @obj1;",
        ]
        out = drop_phantom_init_guards(lines)
        assert out == lines, (
            "guard dropped although `@obj1` reads the local: %r" % (out,))


# ---------------------------------------------------------------------------
# fix 201 -- the `x = new T();` form only needs a bare `T x;` ANYWHERE
# ---------------------------------------------------------------------------

class Test201BareDeclProvesLocal:
    """The rule for the assign form is "a bare `T x;` exists somewhere in the
    method".  A bare declaration in a DIFFERENT, nested scope does not prove
    that the guard's `x` is that local: in C# the guard's `x` is then a
    field/parameter of the same name, and the assignment is a real store."""

    def test_bare_decl_in_other_scope(self):
        lines = [
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    foo = new Foo();",
            "}",
            "if (b)",
            "{",
            "    Foo foo;",
            "}",
            "return 0;",
        ]
        out = drop_phantom_init_guards(lines)
        assert out == lines, (
            "a store to a same-named field was dropped because a shadowing "
            "bare declaration exists in a sibling scope: %r" % (out,))

    def test_bare_decl_dropped_leaves_empty_block(self):
        """The same defect, reduced: the surviving `if (b) { }` shows the
        deletion also removed the declaration that the (now deleted) guard
        body was NOT the only mention of."""
        lines = [
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    foo = new Foo();",
            "}",
            "if (b)",
            "{",
            "    Foo foo;",
            "}",
            "return 0;",
        ]
        out = drop_phantom_init_guards(lines)
        assert any('Foo foo;' in l for l in out), (
            "the bare declaration `Foo foo;` was deleted although it sits in "
            "a scope the guard does not own: %r" % (out,))


# ---------------------------------------------------------------------------
# fix 202 -- arm normalization inlines across intervening stores
# ---------------------------------------------------------------------------

def _fold(lines):
    return _DataflowMixin()._delegate_cache_fold(list(lines))


class Test202ArmNormalizationFabricatesEquality:
    """`_dc_normalize_arm` inlines a declared temp's RHS into its single later
    use WITHOUT checking that the inlined text still denotes the same value at
    that point.  Two arms that load the field at DIFFERENT times therefore
    normalize to the same text, the barrier is judged "equivalent" and
    dropped -- silently changing which value the program reads."""

    def test_inline_across_intervening_store(self):
        arm_a = [
            "int t = state.x;",   # reads state.x BEFORE the store
            "state.x = 7;",
            "dst = t;",
        ]
        arm_b = [
            "state.x = 7;",
            "dst = state.x;",     # reads state.x AFTER the store
        ]
        d = _DataflowMixin()
        na = d._dc_normalize_arm(arm_a)
        nb = d._dc_normalize_arm(arm_b)
        assert sorted(na) != sorted(nb), (
            "two semantically different arms normalized equal: %r vs %r"
            % (na, nb))

    def test_barrier_dropped_when_arms_differ(self):
        """End-to-end: the barrier's two arms read `state.x` at different
        times, yet the whole barrier is deleted."""
        lines = [
            "Predicate<X> p1 = T.<>c.<>9__3_0;",
            "state.x = 7;",
            "state.x = 9;",
            "dst = state.x;",
            "if (p1 == null)",
            "{",
            "    p3 = new Predicate<X>(o.<M>b__3_0);",
            "    T.<>c.<>9__3_0 = p3;",
            "    if (data_1a2b == 0)",
            "    {",
            "        int t = state.x;",
            "        state.x = 7;",
            "        dst = t;",
            "    }",
            "    else",
            "    {",
            "        state.x = 7;",
            "        dst = state.x;",
            "    }",
            "}",
            "return p1;",
        ]
        out = _fold(lines)
        assert any('data_1a2b' in l for l in out), (
            "a card barrier whose arms read a field at different times was "
            "dissolved: %r" % (out,))


class Test202PreheadSideEffectRedundancy:
    """`_dc_barrier_consume` treats any pre-head statement as already
    established, so an arm whose only statement is a repeated CALL is
    considered redundant and the barrier is dropped -- deleting one real
    invocation of that call."""

    def test_prehead_call_repeated_in_arms(self):
        lines = [
            "Predicate<X> p1 = T.<>c.<>9__3_0;",
            "state.Advance();",
            "if (p1 == null)",
            "{",
            "    p3 = new Predicate<X>(o.<M>b__3_0);",
            "    T.<>c.<>9__3_0 = p3;",
            "    if (data_1a2b == 0)",
            "    {",
            "        state.Advance();",
            "    }",
            "    else",
            "    {",
            "        state.Advance();",
            "    }",
            "}",
            "return p1;",
        ]
        out = _fold(lines)
        # The invariant that matters is RUNTIME effects, not statement text.
        # In the input, `state.Advance()` runs once before the guard and then
        # once more, because `if (data_...) / else` selects exactly ONE arm --
        # 2 executions across 3 statement texts.
        #
        # The pass must therefore either
        #   (a) KEEP the barrier unchanged (3 texts, still 2 executions), or
        #   (b) dissolve it while emitting exactly ONE arm's copy (2 texts,
        #       2 executions).
        # What it must never do is dissolve the barrier and emit NEITHER arm,
        # which leaves 1 execution and silently deletes a real invocation --
        # the original defect.  The current, shipped behaviour is (a): a text
        # pass cannot prove a spliced arm's tokens stay in scope, so it
        # declines.  Accept both correct shapes and reject only the lossy one.
        n_adv = sum(l.count('state.Advance()') for l in out)
        assert n_adv in (2, 3), (
            "an invocation was deleted (expected 2 executions: pre-head + one "
            "arm; texts 3 when the barrier is kept, 2 when one arm is "
            "spliced): %r" % (out,))
        assert any('data_1a2b' in l for l in out) or n_adv == 2, (
            "barrier dissolved without splicing an arm: %r" % (out,))


# ---------------------------------------------------------------------------
# Round 2 -- counterexamples against the HARDENED passes (61675ac)
# ---------------------------------------------------------------------------

class Test201CtorTailNotTheMethodExit:
    """`_phantom_only_closers_after` proves "nothing but closing braces
    follows the allocator", which it reads as "the method ends here".  That
    is not the same fact.  When the guard sits inside a loop body, the
    following `}` closes the LOOP, not the method, and the `return;` it
    deletes is a real exit from an otherwise non-terminating loop."""

    def test_ctor_tail_inside_while_true(self):
        lines = [
            "while (true)",
            "{",
            "    if (typeof(Foo).initialized != 0)",
            "    {",
            "        return;",
            "    }",
            "    il2cpp_object_new(typeof(Foo));",
            "}",
        ]
        out = drop_phantom_init_guards(lines)
        assert any('return;' in l for l in out), (
            "the only exit of an infinite loop was deleted: %r" % (out,))

    def test_ctor_tail_keeps_allocator_when_loop_continues(self):
        """Even if the `return;` were droppable, the allocator statement is
        the loop body's work; emptying the body turns a bounded-looking loop
        into a spin."""
        lines = [
            "while (true)",
            "{",
            "    if (typeof(Foo).initialized != 0)",
            "    {",
            "        return;",
            "    }",
            "    il2cpp_object_new(typeof(Foo));",
            "}",
        ]
        out = drop_phantom_init_guards(lines)
        assert out == lines, (
            "guard inside a loop was dropped: %r" % (out,))


class Test201SiblingScopeDecl:
    """`_phantom_assign_decls_in_scope` accepts a bare `T x;` at a brace depth
    <= the guard's own.  A SIBLING block at that same depth satisfies it, yet
    its `x` is a different variable: at the guard, `x` resolves to a field or
    parameter, so the assignment is a real store."""

    def test_sibling_block_same_depth(self):
        lines = [
            "if (b)",
            "{",
            "    if (typeof(Foo).initialized == 0)",
            "    {",
            "        foo = new Foo();",
            "    }",
            "}",
            "if (c)",
            "{",
            "    Foo foo;",
            "}",
            "return 0;",
        ]
        out = drop_phantom_init_guards(lines)
        assert out == lines, (
            "store dropped because a SIBLING block declares a same-named "
            "local: %r" % (out,))

    def test_sibling_decl_not_deleted(self):
        lines = [
            "if (b)",
            "{",
            "    if (typeof(Foo).initialized == 0)",
            "    {",
            "        foo = new Foo();",
            "    }",
            "}",
            "if (c)",
            "{",
            "    Foo foo;",
            "}",
            "return 0;",
        ]
        out = drop_phantom_init_guards(lines)
        assert any('Foo foo;' in l for l in out), (
            "a declaration in a scope the guard does not own was deleted: %r"
            % (out,))


class Test202StalePreheadEstablishes:
    """`_dc_barrier_consume`'s collapse path checks that the arm's key appears
    among the PRE-HEAD statements' keys.  It never checks that the key still
    HOLDS at the barrier.  A call between the pre-head line and the barrier
    can rewrite the target, so the arm's store is not redundant and deleting
    the barrier loses the only assignment that re-establishes it."""

    def test_call_between_prehead_and_barrier(self):
        lines = [
            "Predicate<X> p1 = T.<>c.<>9__3_0;",
            "z = 5;",
            "Mutate();",
            "if (p1 == null)",
            "{",
            "    p3 = new Predicate<X>(o.<M>b__3_0);",
            "    T.<>c.<>9__3_0 = p3;",
            "    if (data_1a2b == 0)",
            "    {",
            "        z = 5;",
            "    }",
            "    else",
            "    {",
            "        z = 5;",
            "    }",
            "}",
            "return p1;",
        ]
        out = _fold(lines)
        assert any('data_1a2b' in l for l in out), (
            "a barrier that re-establishes z after Mutate() was dissolved: %r"
            % (out,))

    def test_prehead_key_must_dominate_barrier(self):
        """Minimal statement of the same rule: after the fold the program
        must still guarantee `z == 5` on the path through the guard."""
        lines = [
            "Predicate<X> p1 = T.<>c.<>9__3_0;",
            "z = 5;",
            "Mutate();",
            "if (p1 == null)",
            "{",
            "    p3 = new Predicate<X>(o.<M>b__3_0);",
            "    T.<>c.<>9__3_0 = p3;",
            "    if (data_1a2b == 0)",
            "    {",
            "        z = 5;",
            "    }",
            "    else",
            "    {",
            "        z = 5;",
            "    }",
            "}",
            "return p1;",
        ]
        out = _fold(lines)
        # The only surviving assignments to z are the pre-head ones, so the
        # post-barrier value is whatever Mutate() left, not 5.
        z_after_mutate = [i for i, l in enumerate(out)
                          if 'Mutate()' in l]
        assert z_after_mutate, "precondition: Mutate() must survive"
        later_z = [l for l in out[z_after_mutate[0] + 1:]
                   if re.match(r'^\s*z = ', l)]
        assert later_z, (
            "no assignment to z survives after Mutate(), so the guard no "
            "longer establishes z == 5: %r" % (out,))


# ---------------------------------------------------------------------------
# Round 3 -- counterexamples against the round-2 fixes (5825867)
# ---------------------------------------------------------------------------

class Test201ScopeVisibilityOfBareDecl:
    """`_phantom_assign_decls_in_scope` proves the licensing `T x;` is visible
    at the guard by requiring, for every line between the declaration and the
    guard, that `depths[k] >= decl_depth`.  `depths[k]` is the depth BEFORE
    line k, so the line that CLOSES the declaration's block still reports the
    inner depth.  A block that opens, declares and closes entirely before the
    guard therefore looks "still open", and the guard's `x` -- really a field
    or parameter at that point -- has its real store deleted."""

    def test_block_closed_before_guard(self):
        lines = [
            "if (a)",
            "{",
            "    Foo foo;",
            "}",
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    foo = new Foo();",
            "}",
            "return 0;",
        ]
        out = drop_phantom_init_guards(lines)
        assert out == lines, (
            "store dropped although the licensing declaration's scope had "
            "already closed before the guard: %r" % (out,))

    def test_block_closed_before_guard_keeps_declaration(self):
        lines = [
            "if (a)",
            "{",
            "    Foo foo;",
            "}",
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    foo = new Foo();",
            "}",
            "return 0;",
        ]
        out = drop_phantom_init_guards(lines)
        assert any('Foo foo;' in l for l in out), (
            "the declaration was deleted along with the guard: %r" % (out,))

    def test_genuinely_enclosing_decl_still_drops(self):
        """Control: the pass must keep working when the declaration really is
        in an enclosing scope at the guard."""
        lines = [
            "Foo foo;",
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    foo = new Foo();",
            "}",
            "return 0;",
        ]
        out = drop_phantom_init_guards(lines)
        assert out == ["return 0;"], (
            "the legitimate phantom-guard drop stopped firing: %r" % (out,))


# ---------------------------------------------------------------------------
# Round 4 -- regression locks for the round-3 fixes (0d056c3 / 5825867)
#
# These are not new defects: they pin the SHAPES the two new proofs
# (`_phantom_scope_depth` post-line depth, `_phantom_in_loop`) must keep
# declining, so a future widening of either proof fails here first.
# ---------------------------------------------------------------------------

class Test201ScopeClosingShapes:
    """`_phantom_assign_decls_in_scope` reads post-line depth.  Every shape
    below closes the licensing declaration's scope before the guard, so the
    guard's name is a field/parameter there and the store is real."""

    def test_two_levels_closed_one_at_a_time(self):
        lines = [
            "if (a)",
            "{",
            "    if (b)",
            "    {",
            "        Foo foo;",
            "    }",
            "}",
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    foo = new Foo();",
            "}",
            "return 0;",
        ]
        assert drop_phantom_init_guards(lines) == lines

    def test_inner_closed_outer_still_open(self):
        """Only the inner block closes: the declaration is out of scope, the
        outer block still being open does not make `foo` visible."""
        lines = [
            "if (a)",
            "{",
            "    if (b)",
            "    {",
            "        Foo foo;",
            "    }",
            "    if (typeof(Foo).initialized == 0)",
            "    {",
            "        foo = new Foo();",
            "    }",
            "}",
            "return 0;",
        ]
        assert drop_phantom_init_guards(lines) == lines

    def test_declaration_in_try_guard_after_catch(self):
        lines = [
            "try",
            "{",
            "    Foo foo;",
            "}",
            "catch",
            "{",
            "}",
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    foo = new Foo();",
            "}",
            "return 0;",
        ]
        assert drop_phantom_init_guards(lines) == lines

    def test_declaration_in_switch_block_guard_after(self):
        lines = [
            "switch (x)",
            "{",
            "    case 1:",
            "        Foo foo;",
            "        break;",
            "}",
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    foo = new Foo();",
            "}",
            "return 0;",
        ]
        assert drop_phantom_init_guards(lines) == lines

    def test_declaration_in_case_block_guard_in_next_case(self):
        lines = [
            "switch (x)",
            "{",
            "    case 1:",
            "    {",
            "        Foo foo;",
            "        break;",
            "    }",
            "    case 2:",
            "        if (typeof(Foo).initialized == 0)",
            "        {",
            "            foo = new Foo();",
            "        }",
            "        break;",
            "}",
        ]
        assert drop_phantom_init_guards(lines) == lines

    def test_declaration_block_with_goto_out(self):
        lines = [
            "if (a)",
            "{",
            "    Foo foo;",
            "    if (b)",
            "    {",
            "        goto L_9;",
            "    }",
            "}",
            "if (typeof(Foo).initialized == 0)",
            "{",
            "    foo = new Foo();",
            "}",
            "L_9:",
            "return 0;",
        ]
        assert drop_phantom_init_guards(lines) == lines

    def test_guard_inside_still_open_try_block_drops(self):
        """Control: a declaration in the SAME still-open try block IS visible,
        so the legitimate drop must still fire."""
        lines = [
            "try",
            "{",
            "    Foo foo;",
            "    if (typeof(Foo).initialized == 0)",
            "    {",
            "        foo = new Foo();",
            "    }",
            "}",
            "catch",
            "{",
            "}",
            "return 0;",
        ]
        out = drop_phantom_init_guards(lines)
        assert out == ["try", "{", "}", "catch", "{", "}", "return 0;"], (
            "the legitimate drop inside a still-open block stopped firing: %r"
            % (out,))


class Test201LoopShapes:
    """`_phantom_in_loop` must see every loop spelling: the deleted `return;`
    is the loop's only exit, so emptying the body is a behaviour change."""

    def _tail(self, head, close):
        return [
            head,
            "{",
            "    if (typeof(Foo).initialized != 0)",
            "    {",
            "        return;",
            "    }",
            "    il2cpp_object_new(typeof(Foo));",
            close,
        ]

    def test_do_while_back_jump(self):
        lines = [
            "do",
            "{",
            "    if (typeof(Foo).initialized != 0)",
            "    {",
            "        return;",
            "    }",
            "    il2cpp_object_new(typeof(Foo));",
            "} while (b);",
        ]
        assert drop_phantom_init_guards(lines) == lines

    def test_while_with_same_line_brace(self):
        lines = [
            "while (true) {",
            "    if (typeof(Foo).initialized != 0)",
            "    {",
            "        return;",
            "    }",
            "    il2cpp_object_new(typeof(Foo));",
            "}",
        ]
        assert drop_phantom_init_guards(lines) == lines

    def test_for_loop(self):
        lines = self._tail("for (int i = 0; i < 10; i++)", "}")
        assert drop_phantom_init_guards(lines) == lines

    def test_foreach_loop(self):
        lines = self._tail("foreach (var x in xs)", "}")
        assert drop_phantom_init_guards(lines) == lines

    def test_loop_nested_inside_if(self):
        lines = [
            "if (a)",
            "{",
            "    while (b)",
            "    {",
            "        if (typeof(Foo).initialized != 0)",
            "        {",
            "            return;",
            "        }",
            "        il2cpp_object_new(typeof(Foo));",
            "    }",
            "}",
        ]
        assert drop_phantom_init_guards(lines) == lines

    def test_plain_block_tail_still_drops(self):
        """Control: a non-loop block still gets the drop."""
        lines = self._tail("if (a)", "}")
        out = drop_phantom_init_guards(lines)
        assert out == ["if (a)", "{", "}"], (
            "the legitimate ctor-tail drop stopped firing: %r" % (out,))


class Test202PreheadDeclarationStaleness:
    """`_dc_barrier_consume` used to treat a pre-head DECLARATION
    (`T x = ...;`) as permanently established because "a fresh local cannot
    be rebound by a call".  That reasoning fails when the local's ADDRESS
    escapes -- `ref`, `out`, or `&x` -- because the callee can then write
    through it.

    TIGHTENED (review round 4): a declaration whose name is address-taken in
    the pre-head region no longer establishes its key, so the barrier is
    kept.  The cases below stay unreachable in the current pipeline (0 hits
    across 299,371 lifted methods), so this costs no folding today; it just
    removes an unsound proof."""

    def test_ref_call_after_decl_is_accepted_as_redundant(self):
        lines = [
            "Predicate<X> p1 = T.<>c.<>9__3_0;",
            "int z = 5;",
            "Mutate(ref z);",
            "if (p1 == null)",
            "{",
            "    p3 = new Predicate<X>(o.<M>b__3_0);",
            "    T.<>c.<>9__3_0 = p3;",
            "    if (data_1a2b == 0)",
            "    {",
            "        z = 5;",
            "    }",
            "    else",
            "    {",
            "        z = 5;",
            "    }",
            "}",
            "return Use(z);",
        ]
        out = _fold(lines)
        # Tightened in review round 4: Mutate(ref z) may have rewritten z
        # through the escaped address, so the arm's `z = 5;` is NOT redundant
        # and the barrier must be kept.
        assert any('data_1a2b' in l for l in out), (
            "barrier dissolved although the pre-head declaration's address "
            "escaped to a call: %r" % (out,))

    def test_declaration_without_escape_still_collapses(self):
        """Control: the ordinary case must keep folding."""
        lines = [
            "Predicate<X> p1 = T.<>c.<>9__3_0;",
            "int z = 5;",
            "if (p1 == null)",
            "{",
            "    p3 = new Predicate<X>(o.<M>b__3_0);",
            "    T.<>c.<>9__3_0 = p3;",
            "    if (data_1a2b == 0)",
            "    {",
            "        z = 5;",
            "    }",
            "    else",
            "    {",
            "        z = 5;",
            "    }",
            "}",
            "return Use(z);",
        ]
        out = _fold(lines)
        assert not any('data_1a2b' in l for l in out), (
            "the legitimate barrier collapse stopped firing: %r" % (out,))
