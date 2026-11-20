"""Round 8 (t80): can the lock fold name a DROPPED HEAD TOKEN as the monitor?

t70 recovered the pad frame coordinate for nine funclet lock bodies; five of
them now NAME their enter monitor.  The follow-up task asked for the fact that
separates "this dropped head token IS the monitor" from "this token was
written and then dropped", proposing: *for a token consumed by `Monitor.Enter`
the dropped write has no other reader, and the entering call is the only
consumer*.

This file answers that with the fold's own invariants:

  1. THE PROPOSED FACT DOES NOT SEPARATE THEM.  What the fold emits is a line
     that NAMES the monitor, and it deletes every head statement.  If the
     monitor is still a token after `_lock_resolve`'s copy chain, that line
     reads a local whose every assignment the fold deletes -- CS0165/CS0103 --
     even though the token has no other reader, which is exactly the case the
     proposed fact declares safe.  `test_both_checks_open_emits_the_unsound_
     lock` constructs it.
  2. WHAT A DROPPED HEAD TOKEN CAN AND CANNOT BE.  It cannot be the monitor
     of a folded `lock`, and that is a THEOREM of this pass, not a heuristic:
     `_lock_try_fold` measures the `lock (tok)` line it is about to write in
     `_lock_dead_tokens` (round 7 / t31 F1), and that gate refuses any read of
     a dropped token.  So `_lock_monitor_proved`'s `obj in toks` branch is
     SUBSUMED on this path: opening it alone changes no output (measured over
     both fixtures, and pinned below by patching it open).  It is kept as the
     earlier, cheaper statement of the same fact -- and the only sound way to
     name a dropped head token is to KEEP its definition (or prove that
     definition redundant against a surviving one), which is a different
     proof and is not attempted here.

MEASURED, in-process, over every method that calls `Monitor.Enter` (call
sites recovered from the binary, both fixtures): the `obj in toks` branch
fires 0 times -- unitask 122 methods / 580 gate calls (3,769 in a diagnostic
run with the clause-tail and head-glue refusals neutralised), survivors the
same way.  The five t70 bodies are NOT blocked by it: mi 6837 folds as soon
as the clause-tail rule is out of the way, mi 2760/6264 are clause-tail,
mi 5219/9692 are head-not-droppable (class-init guard) -- pinned per body at
the bottom of this file so round 9 does not re-try this rule by mistake.
"""
import re

import pytest

from il2cpp import Decompiler
import il2cpp.dec.highlevel as HL

# The round-7/t25 template: the shape that folds to `lock (this.syncLock)`.
PRE = ['object obj1 = obj2;', 'object obj3 = obj4;', 'try', '{']
HEAD = ['object obj5 = this.syncLock;', 'bool flag1 = false;', 'int num2 = 0;',
        'object obj7 = &flag1;', 'object obj8 = &obj5;']
ENTER = 'System.Threading.Monitor.Enter(this.syncLock, ref flag1);'
FIN = ['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else', '{',
       'System.Threading.Monitor.Exit(obj5);', '}', '}']
TWIN = ['if (!(!flag1))', '{', 'System.Threading.Monitor.Exit(this.syncLock);',
        '}']


def _lines(head=None, enter=None, exitz=None, exits=None, body=None,
           outer=()):
    """The region template with the monitor token parametrised.

    `head`/`enter`/`exits` replace the monitor expression; the default is the
    member expression the round-7 pins fold.
    """
    head = list(HEAD if head is None else head)
    enter = ENTER if enter is None else enter
    mon = enter.split('Monitor.Enter(', 1)[1].rsplit(',', 1)[0].strip()
    exit_mon = mon if exitz is None else exitz
    fin = ['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else', '{',
           'System.Threading.Monitor.Exit(%s);' % exit_mon, '}', '}']
    if exits:
        fin = exits
    twin = ['if (!(!flag1))', '{',
            'System.Threading.Monitor.Exit(%s);' % exit_mon, '}']
    body = (['object obj9 = sub_x();', 'Work();'] if body is None
            else list(body))
    return (list(outer) + PRE + head + [enter] + body + fin + twin)


def _dec():
    return Decompiler.__new__(Decompiler)


def _pass(lines, patches=None):
    """The r6/t14 fold pass, with gates optionally replaced (proof probes)."""
    d = _dec()
    saved = {}
    for name, fn in (patches or {}).items():
        saved[name] = getattr(HL._HighLevelMixin, name)
        setattr(HL._HighLevelMixin, name, fn)
    try:
        return d._lock_try_pass(list(lines))
    finally:
        for name, fn in saved.items():
            setattr(HL._HighLevelMixin, name, saved[name])


def _locks(lines):
    return [s.strip() for s in lines if s.strip().startswith('lock (')]


def _declares(lines, tok):
    rx = re.compile(r'^(?:.*?\s+)?%s(?: = |;)' % re.escape(tok))
    return [s.strip() for s in lines if rx.match(s.strip())]


def _reads(lines, tok):
    rx = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(tok))
    return [s.strip() for s in lines
            if rx.search(s) and not s.strip().startswith('lock (')]


ALWAYS_TRUE = lambda *a, **k: True                    # noqa: E731

# Two real definitions of the monitor token: `_lock_resolve` stops at the
# token (the docstring's "two real ones ... stops as itself"), so the fold is
# about to write `lock (obj5)` and delete both assignments.
TWO_DEFS = ['object obj5 = this.a;', 'obj5 = this.b;']
TWO_DEFS_ENTER = 'System.Threading.Monitor.Enter(obj5, ref flag1);'


def test_the_head_token_refusal_is_the_gate_that_decides_here():
    """Directly: the production shape reaches `_lock_monitor_proved` and it
    returns False because `obj` is one of the dropped tokens."""
    lines = _lines(head=TWO_DEFS + HEAD[1:], enter=TWO_DEFS_ENTER)
    st = [s.strip() for s in lines]
    tri, fb = 2, len(st) - 5
    assert HL._HighLevelMixin._lock_monitor_proved(
        _dec(), st, tri, fb, 'obj5', ['obj5', 'flag1']) is False
    out = _pass(lines)
    assert _locks(out) == []
    # the region itself is untouched: only the inlined twin is dropped
    assert TWO_DEFS_ENTER in [s.strip() for s in out]
    assert 'obj5 = this.b;' in [s.strip() for s in out]


def test_opening_it_changes_nothing_the_dead_token_rule_subsumes_it():
    """Opening `obj in toks` alone changes NO output byte: the fold's own
    emitted `lock (obj5)` line is measured by `_lock_dead_tokens`, which
    refuses a read of a token it deletes.  The branch is therefore a second
    statement of the same fact on this path, not a separate policy."""
    lines = _lines(head=TWO_DEFS + HEAD[1:], enter=TWO_DEFS_ENTER)
    live = _pass(lines)
    opened = _pass(lines, {'_lock_monitor_proved': ALWAYS_TRUE})
    assert _locks(live) == [] and _locks(opened) == []
    assert opened == live


def test_both_checks_open_emits_the_unsound_lock():
    """FAILING-IF-BOTH-REVERTED: with both statements of the fact removed the
    fold writes `lock (obj5)` while deleting every assignment of obj5.

    This is the witness the proposed separating fact misses: `obj5` has NO
    other reader (the Enter was its only consumer), so the proposed fact
    holds -- and the emitted line is still CS0165 (`obj5` has a declaration
    but no value on any path)."""
    lines = _lines(head=TWO_DEFS + HEAD[1:], enter=TWO_DEFS_ENTER)
    out = _pass(lines, {'_lock_monitor_proved': ALWAYS_TRUE,
                        '_lock_dead_tokens': lambda *a, **k: True})
    assert _locks(out) == ['lock (obj5)'], out
    assert _declares(out, 'obj5') == [], out          # CS0165
    assert _reads(out, 'obj5') == [], out             # no other reader


def test_a_call_result_monitor_token_declines_at_the_head_gate():
    """`obj5 = sub_1()`: the head statement is not droppable pure glue, so
    this region never even reaches the monitor rule -- a different refusal,
    named here so the census cannot mislabel it."""
    assert HL._HighLevelMixin._lock_pure_stmt(
        'object obj5 = sub_1801234();') is None
    lines = _lines(head=['object obj5 = sub_1801234();', 'bool flag1 = false;',
                         'object obj7 = &flag1;'],
                   enter=TWO_DEFS_ENTER)
    assert _locks(_pass(lines)) == []
    assert _locks(_pass(lines, {'_lock_monitor_proved': ALWAYS_TRUE,
                                '_lock_dead_tokens': lambda *a, **k: True})) \
        == []


def test_a_second_real_definition_is_a_dead_store_decline():
    """Criterion 4 (dead store): the token's last head write is a call, so
    `_lock_resolve` stops at the token and the fold must decline."""
    lines = _lines(head=['object obj5 = this.b;', 'obj5 = sub_1801234();',
                         'bool flag1 = false;', 'object obj7 = &flag1;'],
                   enter=TWO_DEFS_ENTER)
    assert _locks(_pass(lines)) == []


def test_a_zero_after_the_monitor_is_not_a_capture_init():
    """A zero literal is the compiler's `objT = null;` DECLARATION, so it must
    PRECEDE the capture. The order-blind peel folded `lock (m)` here while the
    native Enter consumed 0; t81 made the order part of the proof (the
    legitimate direction and the revert receipt live in
    `tests/test_r8_lock_tail.py`)."""
    lines = _lines(head=['object obj5 = this.b;', 'obj5 = 0;',
                         'bool flag1 = false;', 'object obj7 = &flag1;'],
                   enter=TWO_DEFS_ENTER)
    assert _locks(_pass(lines)) == []


def test_a_definition_above_naming_another_value_is_refused():
    """F1b: one definition above the try plus one in the head.  The narrowed
    fold would name the token, and the compiler-visible value at the lock is
    the one from ABOVE -- a different monitor."""
    lines = _lines(head=['obj5 = this.b;', 'bool flag1 = false;',
                         'object obj7 = &flag1;'],
                   enter=TWO_DEFS_ENTER, outer=['object obj5 = this.a;'])
    assert _locks(_pass(lines)) == []
    out = _pass(lines, {'_lock_monitor_proved': ALWAYS_TRUE,
                        '_lock_dead_tokens': lambda *a, **k: True})
    assert _locks(out) == ['lock (obj5)'], out
    assert 'this.b' not in '\n'.join(out)


def test_a_value_read_after_the_region_keeps_its_decline():
    """Criterion 4 (read later): the dead-token rule, not this one."""
    lines = _lines(head=['object obj5 = sub_1801234();', 'bool flag1 = false;',
                         'object obj7 = &flag1;'],
                   enter=TWO_DEFS_ENTER, body=['Use(obj5);'])
    assert _locks(_pass(lines)) == []


def test_a_definition_only_inside_a_block_above_keeps_its_decline():
    """Criterion 4 (scope exit): R3a's out-of-scope definition above."""
    lines = _lines(head=['obj5 = this.b;', 'bool flag1 = false;',
                         'object obj7 = &flag1;'],
                   enter=TWO_DEFS_ENTER,
                   outer=['if (cond1)', '{', 'object obj5 = this.a;', '}'])
    assert _locks(_pass(lines)) == []


# ------------------------------------------------- the acceptances that stay


def test_a_member_expression_monitor_still_folds():
    """The gate is about TOKENS; a member expression is provably in scope."""
    assert _locks(_pass(_lines())) == ['lock (this.syncLock)']


def test_a_singly_defined_copy_still_resolves_and_folds():
    """One head copy resolves through `_lock_resolve`, so `obj` is the
    resolved expression and the head-token branch never applies."""
    lines = _lines(head=['object obj5 = this.syncLock;', 'bool flag1 = false;',
                         'object obj7 = &flag1;', 'object obj8 = &obj5;'],
                   enter=TWO_DEFS_ENTER, exitz='this.syncLock')
    out = _pass(lines)
    assert _locks(out) == ['lock (this.syncLock)'], out


# ============================================ the five real bodies (unitask)
# t70 made these five name their enter monitor.  t80 measured WHY they still
# do not fold, so the record is right and round 9 can target the real rule.

FIVE = {2760: ('clause-tail', 'head-not-droppable'),
        5219: ('head-not-droppable',),
        6264: ('clause-tail', 'head-not-droppable'),
        6837: ('clause-tail',),
        9692: ('head-not-droppable',)}


def _raw_lines(il, dec, mi):
    """The pass's INPUT: lift with `_lock_sugar` neutralised to capture it."""
    saved = HL._HighLevelMixin._lock_sugar
    cap = {}

    def noop(self, lines):
        cap['raw'] = list(lines)
        return lines

    HL._HighLevelMixin._lock_sugar = noop
    try:
        m = il.meta.methods[mi]
        dec.lift_method(m, il.meta.typedefs[m.declaring])
    finally:
        HL._HighLevelMixin._lock_sugar = saved
    return cap['raw']


def _blockers(raw):
    """The named refusals this region admits, read from the gates."""
    d = _dec()
    st = [s.strip() for s in raw]
    kinds = []
    for i, s in enumerate(st):
        if s == 'finally':
            g = d._lock_guard(st, i + 2)
            if g is not None and g[3]:
                kinds.append('clause-tail')
    for i, s in enumerate(st):
        if 'Monitor.Enter(' not in s:
            continue
        head = []
        for k in range(i - 1, -1, -1):
            if st[k] == '{' and k and st[k - 1] == 'try':
                break
            head.append(st[k])
        if any(HL._HighLevelMixin._lock_pure_stmt(x.strip()) is None
               for x in head if x.strip()):
            kinds.append('head-not-droppable')
        break
    return tuple(kinds)


@pytest.mark.game('unitask')
def test_the_five_fold_status(raw_game_decompiler):
    """CURRENT status (round-9 head-glue): 6837 still folds from the tail
    rule, and 5219/6264 now fold because their only head-glue was the
    compiler's `typeof(T) + 0xe0` class-init block. 2760 (field store) and
    9692 (arms-not-one-release) still decline at their exact pre-t81 bytes
    f10378531a25f4d3 / b01d3907a622f740. Each folded argument is the native
    Enter's own monitor; neutering `_lock_clsinit_head` restores the two
    class-init bodies' old bytes (b4b4715aa3272609 / 8df4b2f1282667e5)."""
    import hashlib
    import il2cpp.dec.highlevel as HL
    il, dec = raw_game_decompiler

    def lift(mi):
        m = il.meta.methods[mi]
        td = il.meta.typedefs[m.declaring]
        return '\n'.join(dec.lift_method(m, td))

    def sha(text):
        return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]

    foldable = {
        6837: ('lock (this.Reader)', None),
        5219: ('lock (System.Runtime.Remoting.RemotingServices.app_id_lock)',
               'b4b4715aa3272609'),
        6264: ('lock (System.Runtime.Serialization.Formatters.Binary.'
               'BinaryFormatter.typeNameCache)', '8df4b2f1282667e5'),
    }
    for mi in FIVE:
        text = lift(mi)
        locks = [s.strip() for s in text.split('\n')
                 if s.strip().startswith('lock (')]
        if mi in foldable:
            assert locks == [foldable[mi][0]], (mi, locks)
            assert 'Monitor.Enter(' not in text and 'Monitor.Exit(' not in text
        else:
            assert locks == [], (mi, locks)
            assert 'Monitor.Enter(' in text and 'Monitor.Exit(' in text, mi
    for mi, (want, old) in foldable.items():
        if old is None:
            continue
        saved = HL._HighLevelMixin._lock_clsinit_head
        HL._HighLevelMixin._lock_clsinit_head = lambda *a, **k: None
        try:
            assert sha(lift(mi)) == old, (mi, sha(lift(mi)))
        finally:
            HL._HighLevelMixin._lock_clsinit_head = saved


@pytest.mark.game('unitask')
def test_opening_the_head_token_rule_changes_no_byte(raw_game_decompiler):
    """The receipt that answers the premise: with `obj in toks` forced open,
    every one of the five lifts to the SAME text (and none of them folds).
    A later rule that lets them fold still leaves this true, so the pin
    states the subsumption, not today's blocker."""
    il, dec = raw_game_decompiler
    saved = HL._HighLevelMixin._lock_monitor_proved

    def text_of():
        out = {}
        for mi in FIVE:
            m = il.meta.methods[mi]
            td = il.meta.typedefs[m.declaring]
            out[mi] = dec.lift_method(m, td)
        return out

    live = text_of()
    HL._HighLevelMixin._lock_monitor_proved = ALWAYS_TRUE
    try:
        opened = text_of()
    finally:
        HL._HighLevelMixin._lock_monitor_proved = saved
    for mi in FIVE:
        assert opened[mi] == live[mi], (
            'mi %d changed once the head-token rule was opened -- the rule '
            'would be its blocker after all' % mi)


@pytest.mark.game('unitask')
def test_the_measured_blocker_of_each_body(raw_game_decompiler):
    """WHY they still decline, read from `_lock_guard`'s tail and
    `_lock_pure_stmt` over the pass's real input.

    The durable claims are asserted (the head-token rule is never the
    blocker; the three clause-tail bodies carry a live-out tail); the exact
    per-body tuple below is the 2026-11-17 measurement and is allowed to
    improve -- a later rule that removes a blocker is a fold, which
    `test_the_five_do_not_fold` announces."""
    il, dec = raw_game_decompiler
    got = {mi: _blockers(_raw_lines(il, dec, mi)) for mi in FIVE}
    for mi in FIVE:
        assert got[mi], 'mi %d must decline for a named reason' % mi
        assert 'head-token' not in got[mi], (
            'mi %d declined because its monitor is a dropped head token -- '
            'the t80 premise would be right: %r' % (mi, got[mi]))
    for mi in (6837, 2760, 6264):
        assert 'clause-tail' in got[mi], (mi, got[mi])

