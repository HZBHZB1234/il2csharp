"""Adversarial review of t25 (round 7): the two closed lock proof gaps and the
bare-declaration rule.

Round 6 gave the compiled `lock` its single-release fix and the `lock (obj)`
fold; its adversarial review pinned two PROOF GAPS as strict xfails. t25
(`84d6569`) closed both and, on the way, replaced the permissive
`_LOCK_DECL_RX` with the positive `_lock_decl_token` after captain review
found it read `return obj1;` as a declaration.

This file is the reviewer's, not the producer's: it attacks the CLOSED gates
from the outside and then looks for the shapes the new gate text still misses.
Order of attack (the contract's order):

1. THE GAP-STATEMENT GAP -- a statement the fold KEEPS that reads a token the
   fold DROPS (`post` now carries `st[fb+1:ts]`).  Every constructed read
   declines: the gate holds.
2. THE IN-BODY FLAG WRITE -- a `bool` written inside the protected body, where
   native `Enter(o, ref f); f = false; finally { if (f) Exit(o); }` releases
   nothing but `lock (o)` releases on every exit.  Every constructed mention
   declines: the gate holds.
3. THE DEAD-DECLARATION RULE -- the exemption t25 ADDED.  A bare `T tok;`
   reads nothing, so it is not a use; but a *write* (`tok = rhs;`) is not
   self-contained, and the fold deletes the head declaration.  Textual reads
   are all caught (the rule is sound for reads); the writes were not, and
   neither was the fold's OWN emitted monitor expression.  Findings F1/F2/F3
   below were strict xfails until t41 (`92a8faf`) and are PASSING decline
   pins now; the R2 findings at the end of the file were the same three
   proofs one step further out, strict xfails until t50, also passing pins
   (R2a: the monitor must be DEFINED at the lock; R2b: the write licence is
   scoped to one brace depth; R2c: the carrier set closes by textual
   mention, with an address-outside-the-prefix backstop).

Both findings were PRE-EXISTING in round 6 (`7c56bff`), not introduced by t25:
`test_reverting_the_t25_gates_reproduces_round_6_output` runs the round-6
`_lock_try_fold` verbatim and pins the same unsound output, so attribution is
measured, not asserted.

Everything that is not a fold assertion is a decline assertion: an unproved
shape keeps byte-identical old output (`tests/test_r6_lock_adversarial.py`
pins the rest of the stage).
"""
import re

import pytest

from il2cpp import Decompiler
import il2cpp.dec.highlevel as HL

ENTER = 'System.Threading.Monitor.Enter(this.syncLock, ref flag1);'
EXIT_CAP = 'System.Threading.Monitor.Exit(obj5);'
EXIT_ARG = 'System.Threading.Monitor.Exit(this.syncLock);'

# the real lifted text of Cysharp.Threading.Tasks.AsyncLazy.EnsureInitializedCore
# (unitask), captured before `_lock_sugar`; see tests/test_r6_lock_adversarial.py
HEAD = ['object obj5 = this.syncLock;', 'bool flag1 = false;', 'int num2 = 0;',
        'object obj7 = &flag1;', 'object obj8 = &obj5;']
FIN = ['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else', '{',
       EXIT_CAP, '}', '}']
TWIN = ['if (!(!flag1))', '{', EXIT_ARG, '}']

# the round-6 body glue that precedes the region
OUTER = ['object obj1 = obj2;']


def _lines(body=('object obj9 = sub_x();', 'Work();'), head=None, enter=ENTER,
           fin=None, twin=None, gap=(), tail=(), outer=None):
    return (list(OUTER if outer is None else outer) + ['try', '{']
            + list(HEAD if head is None else head) + [enter] + list(body)
            + list(FIN if fin is None else fin) + list(gap)
            + list(TWIN if twin is None else twin) + list(tail))


def _dec():
    """A `Decompiler` with no state: the pass is pure line-to-line text."""
    return Decompiler.__new__(Decompiler)


def _pass(lines, **patches):
    """The shipped pass, optionally with one gate replaced."""
    d = _dec()
    saved = {}
    for name, fn in patches.items():
        saved[name] = getattr(HL._HighLevelMixin, name)
        setattr(HL._HighLevelMixin, name, fn)
    try:
        return d._lock_try_pass(list(lines))
    finally:
        for name, fn in saved.items():
            setattr(HL._HighLevelMixin, name, fn)


def _counts(lines):
    ent = sum(1 for s in lines if 'Monitor.Enter(' in s)
    exi = sum(1 for s in lines if 'Monitor.Exit(' in s)
    locks = [s.strip() for s in lines if s.strip().startswith('lock (')]
    return ent, exi, locks


def _mentions(lines, tok):
    rx = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(tok))
    return [s.strip() for s in lines if rx.search(s)]


_NOT_A_TYPE = frozenset((
    'return', 'throw', 'yield', 'goto', 'break', 'continue', 'if', 'else',
    'while', 'for', 'foreach', 'do', 'switch', 'case', 'try', 'catch',
    'finally', 'using', 'lock', 'new', 'await', 'ref', 'out', 'in', 'is',
    'as', 'default', 'this', 'base', 'null', 'true', 'false',
))


def _declared(lines, tok):
    """A declaration (`T tok;` / `T tok = ...;`) or a bare assignment --
    never a `return tok;` / `goto tok;` (the whole point of t25's fix)."""
    for s in (x.strip() for x in lines):
        first = re.match(r'^([A-Za-z_]\w*)\b', s)
        if first and first.group(1) in _NOT_A_TYPE:
            continue
        if re.match(r'^(?:[A-Za-z_@][\w@.,<>\[\]*? ]*?\s+)?%s(?: = |;)'
                    % re.escape(tok), s):
            return True
    return False


def _undeclared(lines, toks):
    return [t for t in toks if _mentions(lines, t) and not _declared(lines, t)]


# ===========================================================================
# 1. THE GAP-STATEMENT GAP  (closed by `post` gaining st[fb+1:ts])
# ===========================================================================


@pytest.mark.parametrize('gap', [
    ('Helper(ref flag1);',),        # byref read of the dropped flag
    ('Helper(obj5);',),             # plain read of the dropped capture
    ('obj9 = obj5;',),              # read of the dropped capture via a copy
    ('if (obj7 == 0)', '{', 'After();', '}'),   # read of the funclet alias
])
def test_a_kept_gap_statement_reading_a_dropped_token_blocks_the_fold(gap):
    """The gap (`st[fb+1:ts]`) is KEPT by the fold, so a read of a token the
    fold deletes leaves a reference to a local that no longer exists. Round 6
    measured the gap out of the unused-token check; the fix must decline."""
    lines = _lines(gap=gap, tail=('return;',))
    out = _pass(lines)
    assert not _counts(out)[2], out
    assert _undeclared(out, ('obj5', 'flag1', 'obj7', 'obj8')) == [], out
    for s in gap:
        assert s in [x.strip() for x in out], (s, out)


def test_a_prefix_statement_reading_the_capture_is_never_droppable_glue():
    """The other gap: between `try {` and the Enter, every line must be pure
    glue. `Helper(obj5);` is a call, so the fold declines (dropping it would
    drop an effect)."""
    head = ['object obj5 = this.syncLock;', 'bool flag1 = false;',
            'Helper(obj5);']
    lines = _lines(head=head)
    out = _pass(lines)
    assert not _counts(out)[2], out
    assert 'Helper(obj5);' in [s.strip() for s in out]


def test_a_kept_gap_reading_an_innocent_token_still_folds():
    """The gate is about the tokens the fold DROPS; `state` outlives the
    region, so the fold still fires and keeps the statement verbatim."""
    lines = _lines(gap=('Helper(state);',), tail=('return;',))
    out = _pass(lines)
    ent, exi, locks = _counts(out)
    assert locks and (ent, exi) == (0, 0), (locks, ent, exi)
    assert 'Helper(state);' in [s.strip() for s in out]


def test_reverting_gap_1_readmits_the_dangling_gap():
    """FAILING-IF-REVERTED: with the round-6 fold back (the kept gap is not
    measured) the fold fires and `flag1` survives undeclared."""
    lines = _lines(gap=('Helper(ref flag1);',), tail=('return;',))
    out = _pass(lines, _lock_try_fold=_round6_fold)
    assert _counts(out)[2], out                     # the fold fires ...
    assert _undeclared(out, ('flag1',)) == ['flag1'], out   # ... and dangles


def _round6_fold(self, lines, st, tri, tb, ei, fb, ts, t_end, tail):
    """`git show 7c56bff:il2cpp/dec/highlevel.py` `_lock_try_fold`, verbatim:
    the round-6 fold with neither the gap nor the flag gate."""
    if tail:
        return None
    ens = self._LOCK_ENTER_RX.match(st[tri + 2 + ei])
    if ens is None:
        return None
    obj = self._lock_resolve(st, ens.group(1), True)
    if not obj or obj.startswith('&') \
            or self._LOCK_LITERAL_RX.match(obj):
        return None
    head = st[tri + 2:tri + 2 + ei]
    toks = []
    for s in head:
        t = self._lock_pure_stmt(s)
        if t is None:
            return None
        toks.append(t)
    body = lines[tri + 3 + ei:tb]
    post = st[:tri] + [s.strip() for s in body] + st[t_end + 1:]
    for t in toks:
        rx = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(t))
        for s in post:
            if not rx.search(s):
                continue
            if self._lock_pure_stmt(s) == t and ' = ' in s \
                    and not rx.search(s.split(' = ', 1)[1]):
                continue
            return None
    return lines[:tri] + ['lock (%s)' % obj, '{'] + body + ['}'] \
        + lines[fb + 1:ts] + lines[t_end + 1:]


# ===========================================================================
# 2. THE IN-BODY FLAG WRITE  (closed by `_lock_flag_touched`)
# ===========================================================================


@pytest.mark.parametrize('body', [
    # the exact native shape the finding names: the flag the Enter took is
    # cleared inside the protected body, so the finally releases nothing
    ('flag1 = false;', 'Work();'),
    ('flag1 = false;',),
    # a nested block is the same write
    ('if (c)', '{', 'flag1 = 0;', 'Work();', '}'),
    # a store through the funclet's carried address writes the same flag
    ('*(obj7 + 0x0) = 0;', 'Work();'),
    # a ref argument to a helper names the flag
    ('Helper(ref flag1);', 'Work();'),
    # a mere read cannot appear either (a compiler lock flag is a local)
    ('if (flag1)', '{', 'Work();', '}'),
])
def test_a_body_that_mentions_the_enter_ref_flag_blocks_the_fold(body):
    lines = _lines(body)
    out = _pass(lines)
    assert not _counts(out)[2], out
    # the twin drop is a separate proof and still fires: one Enter, one Exit
    ent, exi, _ = _counts(out)
    assert (ent, exi) == (1, 1), (ent, exi)


def test_an_address_alias_defined_outside_the_region_is_still_gated():
    """`obj7 = &flag1` need not live in the region prefix: the gate scans the
    whole method for a token holding the flag's address."""
    outer = ['object obj7 = &flag1;', 'object obj1 = obj2;']
    head = ['object obj5 = this.syncLock;', 'bool flag1 = false;']
    out = _pass(_lines(head=head, outer=outer,
                       body=('*(obj7 + 0x0) = 0;', 'Work();')))
    assert not _counts(out)[2], out


def test_a_flag_write_after_the_release_does_not_block_the_fold():
    """The gate must not be a blanket "the flag is mentioned anywhere": a
    write in the gap runs AFTER the native finally released, so it is not a
    reason to decline ... unless the write dangles (finding F2)."""
    out = _pass(_lines(gap=('bool flag1 = true;',), tail=('return;',)))
    assert _counts(out)[2], out


def test_reverting_gap_2_readmits_the_unsound_lock():
    """FAILING-IF-REVERTED: the round-6 fold (`_round6_fold`) has no flag
    gate, so a body that clears its own lock flag folds to a `lock` that
    releases where the native finally does not."""
    lines = _lines(('flag1 = false;', 'Work();'))
    out = _pass(lines, _lock_try_fold=_round6_fold)
    assert _counts(out)[2] == ['lock (this.syncLock)'], out


# ===========================================================================
# 3. THE DEAD-DECLARATION RULE  (t25's new exemption)
# ===========================================================================


def _hoisted(body=('Work();',), tail=(), outer=None):
    """The capture's first assignment is inside the region, so it is
    DECLARED before the try (`object obj5;`): the shape t25's item B lets the
    fold fire on, with the declaration left behind."""
    return _lines(
        body=body,
        head=('obj5 = this.syncLock;', 'bool flag1 = false;',
              'object obj7 = &flag1;', 'object obj8 = &obj5;'),
        outer=('object obj5;',) if outer is None else outer,
        tail=tail)


def test_a_bare_declaration_is_not_a_use_and_the_fold_fires():
    out = _pass(_hoisted())
    assert _counts(out)[2] == ['lock (this.syncLock)'], out
    # the capture's declaration survives and nothing reads it on any path
    assert 'object obj5;' in [s.strip() for s in out]
    assert _mentions(out, 'obj5') == ['object obj5;'], _mentions(out, 'obj5')
    # the flag was only the region's own (its declaration lives in the head)
    assert _mentions(out, 'flag1') == [], _mentions(out, 'flag1')


@pytest.mark.parametrize('body,tail', [
    # written in a nested block, read after a loop back edge
    (('while (c)', '{', 'Work();', '}'), ('Helper(obj5);',)),
    # declared in one arm, read in the other
    (('if (c)', '{', 'object obj5;', '}', 'else', '{', 'Helper(obj5);', '}'),
     ()),
    # shadowed and read in a nested block
    (('if (c)', '{', 'object obj5 = state;', 'Helper(obj5);', '}'), ()),
    # a read through the flag's own name after the region
    (('Work();',), ('Helper(ref flag1);',)),
])
def test_one_textual_read_keeps_todays_text(body, tail):
    """The rule is sound for READS: any surviving mention that is not a
    declaration declines the fold, whatever the control flow says."""
    out = _pass(_hoisted(body=body, tail=tail))
    assert not _counts(out)[2], out
    assert 'object obj5;' in [s.strip() for s in out]


def test_reverting_item_b_reproduces_the_refusal():
    """FAILING-IF-REVERTED: with the bare-declaration exemption removed the
    same shape refuses to fold (round 6's rule: a bare declaration counted as
    a use of the token it declares, so `object obj5;` blocked the fold)."""
    lines = _hoisted()

    def strict(self, post, toks):
        for t in toks:
            rx = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(t))
            for _i, _d, s in post:
                if not rx.search(s):
                    continue
                if self._lock_pure_stmt(s) == t and ' = ' in s \
                        and not rx.search(s.split(' = ', 1)[1]):
                    continue
                return False
        return True

    out = _pass(lines, _lock_dead_tokens=strict)
    assert not _counts(out)[2], out


@pytest.mark.parametrize('stmt,tok', [
    # the captain's witnesses: a statement is never a declaration
    ('return obj1;', None),
    ('throw obj1;', None),
    ('yield return obj1;', None),
    ('goto label1;', None),
    ('break;', None),
    ('continue;', None),
    ('return;', None),
    # real bare declarations still count (the positive test)
    ('object obj5;', 'obj5'),
    ('bool flag1;', 'flag1'),
    ('object[] obj5;', 'obj5'),
    ('int* num1;', 'num1'),
    ('int? num1;', 'num1'),
    ('System.Collections.Generic.Dictionary<System.Type, System.Func<int>> d;',
     'd'),
])
def test_the_declaration_test_is_positive(stmt, tok):
    assert _dec()._lock_decl_token(stmt) == tok, stmt
    assert _dec()._lock_pure_stmt(stmt) == tok, stmt


def test_reverting_the_declaration_test_readmits_a_return():
    """FAILING-IF-REVERTED: the permissive `(?:<word>\\s+)?` prefix the
    captain reproduced reads `return obj5;` as a declaration, the fold fires,
    and the emitted body references a local it deleted.

    `_lock_declares` delegates to `_lock_decl_token` for the bare form, so
    patching that one positive test reverts the whole rule."""
    permissive = re.compile(r'^(?:[A-Za-z_@][\w@.<>,\[\]*? ]*?\s+)?'
                            r'([A-Za-z_]\w*);$')

    def loose(cls, s):
        m = permissive.match(s.strip())
        return m.group(1) if m else None

    out = _pass(_lines(tail=('return obj5;',)),
                _lock_decl_token=classmethod(loose))
    assert _counts(out)[2], out
    assert _undeclared(out, ('obj5',)) == ['obj5'], out


# ===========================================================================
# FINDINGS -- CLOSED in the t41 repair round (were strict xfail here)
#
# Each of F1/F1b/F2/F3 reproduced under t25 (`84d6569`), had 0 sites in both
# fixtures, and is now a passing DECLINE pin: the gate named in the finding
# exists, and the shape keeps today's text. The comments name the gate.
# ===========================================================================


def test_f1_the_emitted_monitor_expression_must_be_proved():
    """F1 (t31 review, PRE-EXISTING in round 6) -- CLOSED by
    `_lock_monitor_proved`: the fold's own `lock (obj)` is now measured as a
    surviving mention. When `_lock_resolve` cannot get through the dropped
    captures (two real definitions here), `obj` stays the plain token `obj5`,
    which IS one of the tokens the fold drops, so the fold declines instead
    of emitting `lock (obj5)` with no declaration left (CS0103)."""
    lines = _lines(
        outer=('object obj1 = obj2;',),
        head=('object obj5 = this.other;', 'object obj5 = this.syncLock;',
              'bool flag1 = false;'),
        enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
        twin=('if (!(!flag1))', '{',
              'System.Threading.Monitor.Exit(obj5);', '}'),
        body=('Work();',))
    out = _pass(lines)
    assert not _counts(out)[2], out
    # the fold declined, so the token's own text is untouched
    assert _undeclared(out, ('obj5',)) == [], out


def test_f1b_a_bare_declaration_must_not_license_the_monitor_it_undefines():
    """F1b (t31 review, OPENED BY t25 item B) -- CLOSED by the identifier arm
    of `_lock_monitor_proved`: every definition of the monitor token must sit
    OUTSIDE the dropped range `st[tri:fb+1]`. Here both definitions are head
    lines, so the surviving `object obj5;` would be the only text of the
    token and `lock (obj5)` would read an unassigned local (CS0165); the fold
    declines."""
    lines = _lines(
        outer=('object obj5;', 'object obj1 = obj2;'),
        head=('obj5 = this.other;', 'obj5 = this.syncLock;',
              'bool flag1 = false;'),
        enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
        twin=('if (!(!flag1))', '{',
              'System.Threading.Monitor.Exit(obj5);', '}'),
        body=('Work();',))
    out = _pass(lines)
    assert not _counts(out)[2], out
    assert _undeclared(out, ('obj5',)) == [], out


def test_f2_a_surviving_write_to_a_dropped_token_must_decline():
    """F2 (t31 review) -- CLOSED by `_lock_declares` inside
    `_lock_dead_tokens`: a bare write (`flag1 = flag2;`) is not
    self-contained. It is exempt only when it is a DECLARATION
    (`bool flag1 = ...;`) or when some surviving line declares the token;
    here the only declaration is the head line the fold deletes, so the fold
    declines (previously the write survived as an assignment to an undeclared
    local, CS0103)."""
    out = _pass(_lines(gap=('flag1 = flag2;',), tail=('return;',)))
    assert not _counts(out)[2], out
    assert _undeclared(out, ('flag1',)) == [], out


def test_f2b_a_surviving_declaration_still_licenses_the_write():
    """F2's other side (kept deliberately): `bool flag1 = true;` in the gap
    is a DECLARATION, which reads nothing and keeps the token declared, so it
    does not block the fold."""
    out = _pass(_lines(gap=('bool flag1 = true;',), tail=('return;',)))
    assert _counts(out)[2], out


def test_f3_a_two_hop_alias_write_of_the_flag_must_decline():
    """F3 (t31 review) -- CLOSED by the transitive fixpoint in
    `_lock_flag_touched`: `obj7 = &flag1` and `obj9 = obj7` are both carriers
    of the flag's address, so a store through `*(obj9 + 0x0)` is a write of
    the flag and declines the fold (one hop was not enough)."""
    outer = ('bool flag1 = false;', 'object obj7 = &flag1;',
             'object obj9 = obj7;', 'object obj1 = obj2;')
    head = ('object obj5 = this.syncLock;',)
    out = _pass(_lines(head=head, outer=outer,
                       body=('*(obj9 + 0x0) = 0;', 'Work();')))
    assert not _counts(out)[2], out


# ===========================================================================
# the stage is untouched on a decline (the producer's own A/B instrument)
# ===========================================================================


@pytest.mark.parametrize('lines', [
    _lines(gap=('Helper(ref flag1);',), tail=('return;',)),
    _lines(('flag1 = false;', 'Work();')),
    _hoisted(tail=('Helper(obj5);',)),
])
def test_a_declined_fold_moves_nothing_else(lines):
    assert _pass(lines, _lock_try_pass=lambda self, ls: ls) == lines
    out = _pass(lines)
    # the only change a decline may make is the twin drop (4 lines)
    assert len(lines) - len(out) in (0, 4, 7), (len(out), len(lines))


# ===========================================================================
# ROUND 2 (t42 review of the t41 repair): residual holes of the same classes
#
# The t41 repair closed the four round-1 findings (F1/F1b monitor, F2 write
# exemption, F3 carrier hop) -- the pins above are passing on HEAD 92a8faf.
# These three shapes were the same proofs taken one step further and they
# then folded, so each was a STRICT xfail naming the gate that had to grow.
# CLOSED in t50: all three are PASSING decline pins now, and the comments
# below name the gate that closed each one. All three were constructed-only
# (0 live sites in unitask and survivors, measured with _r7r2_probe.py);
# none was introduced by the t41 repair -- the pre-repair pass folded them
# too (verified by running these shapes against il2cpp/dec/highlevel.py at
# 84d6569).
# ===========================================================================


# CLOSED in t50: `_lock_monitor_proved` now requires a surviving
# DEFINITION of the monitor token in `st[:tri]` (`_lock_defines`: `T tok =
# rhs;` or `tok = rhs;`, never a bare `T tok;`), and exempts only `this`,
# `base` and the current method's metadata parameters
# (`_lock_monitor_params`, read from the Lifter's `_current_method`).
def test_r2a_the_monitor_must_be_defined_before_the_lock():
    lines = _lines(outer=('object obj5;', 'object obj1 = obj2;'),
                   head=('bool flag1 = false;',),
                   enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
                   fin=['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else',
                        '{', 'System.Threading.Monitor.Exit(obj5);', '}', '}'],
                   twin=['if (!(!flag1))', '{',
                         'System.Threading.Monitor.Exit(obj5);', '}'],
                   tail=('obj5 = state;', 'obj5 = other;'))
    out = _pass(lines)
    assert not _counts(out)[2], out


# CLOSED in t50: `_lock_surviving` carries each surviving line's brace
# depth, and `_lock_dead_tokens` accepts a declaration as the licence for
# a bare write only at the SAME depth and EARLIER in the surviving text.
def test_r2b_a_nested_block_declaration_does_not_license_a_later_write():
    lines = _lines(gap=('if (c)', '{', 'bool flag1 = false;', '}'),
                   tail=('flag1 = true;',))
    out = _pass(lines)
    assert not _counts(out)[2], out


# CLOSED in t50, two ways: the carrier fixpoint now follows a TEXTUAL
# mention of a carrier in any `tok = <rhs>`, and
# `_lock_flag_addressed_outside` declines the fold outright when the
# flag's address is taken outside the region prefix (the reviewer's
# cheaper option, taken as the backstop).
def test_r2c_the_alias_carrier_chain_must_survive_a_cast():
    outer = ('bool flag1 = false;', 'object obj7 = &flag1;',
             'object obj9 = (object)obj7;', 'object obj1 = obj2;')
    head = ('object obj5 = this.syncLock;',)
    out = _pass(_lines(head=head, outer=outer,
                       body=('*(obj9 + 0x0) = 0;', 'Work();')))
    assert not _counts(out)[2], out


# ===========================================================================
# ROUND 3 (t51 review of the t50 repair): two residual holes of the same class
#
# The t50 repair closed the round-2 findings (R2a/R2b/R2c pins above are
# passing). Two shapes one step further out still folded, each a constructed
# witness with 0 live sites on unitask and survivors (measured with
# _r7r3_probe.py) and each pre-existing (they fold on the pre-repair pass too).
# CLOSED in t52: both are PASSING decline pins now; the comments above each
# def name the gate that closed it, and the two `*_control_*` tests below them
# keep the shapes that must still fold.
# ===========================================================================


# CLOSED in t52: `_lock_monitor_proved` now measures `st[:tri]` with
# `_lock_surviving` and requires the definition at brace depth 0, so a
# token whose only values sit inside a braced block above the try is out
# of scope at the lock and the fold declines.
def test_r3a_the_monitor_definition_must_be_in_scope_at_the_lock():
    lines = _lines(outer=('if (c)', '{', 'object obj5 = this.a;',
                          'obj5 = this.b;', '}', 'object obj1 = obj2;'),
                   head=('bool flag1 = false;',),
                   enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
                   fin=['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else',
                        '{', 'System.Threading.Monitor.Exit(obj5);', '}', '}'],
                   twin=['if (!(!flag1))', '{',
                         'System.Threading.Monitor.Exit(obj5);', '}'],
                   )
    out = _pass(lines)
    assert not _counts(out)[2], out


def test_r3a_control_the_same_definitions_at_top_level_still_fold():
    lines = _lines(outer=('object obj5 = this.a;', 'obj5 = this.b;',
                          'object obj1 = obj2;'),
                   head=('bool flag1 = false;',),
                   enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
                   fin=['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else',
                        '{', 'System.Threading.Monitor.Exit(obj5);', '}', '}'],
                   twin=['if (!(!flag1))', '{',
                         'System.Threading.Monitor.Exit(obj5);', '}'],
                   )
    assert _counts(_pass(lines))[2], lines


# CLOSED in t52: ONE depth coordinate system -- `_lock_dead_tokens`
# licenses a bare write only at depth 0, by a declaration also at depth
# 0 and earlier, so a declaration in one braced block can no longer
# license a write in a sibling block.
def test_r3b_a_declaration_in_another_block_must_not_license_the_write():
    lines = _lines(outer=('if (a)', '{', 'int num2 = 0;', '}',
                          'object obj1 = obj2;'),
                   head=('object obj5 = this.syncLock;',
                         'bool flag1 = false;', 'int num2 = 0;'),
                   enter='System.Threading.Monitor.Enter(this.syncLock, ref flag1);',
                   body=('if (b)', '{', 'num2 = 1;', '}'))
    out = _pass(lines)
    assert not _counts(out)[2], out


def test_r3b_control_declaration_and_write_in_the_same_block_fold():
    lines = _lines(outer=('int num2 = 0;', 'object obj1 = obj2;'),
                   head=('object obj5 = this.syncLock;',
                         'bool flag1 = false;', 'int num2 = 0;'),
                   enter='System.Threading.Monitor.Enter(this.syncLock, ref flag1);',
                   body=('num2 = 1;',))
    assert _counts(_pass(lines))[2], lines
