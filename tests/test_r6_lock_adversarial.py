"""Adversarial audit of the compiled-`lock` single-release fix (t14 review).

The defect: MSVC inlines a copy of the `try`/`finally` release at the normal
exit point, so the native code really contains the release twice; both copies
lifted, and the emitted body released a monitor the thread no longer owned
(`SynchronizationLockException`). `_lock_try_pass` proves the pair is one
release of one monitor behind one flag, then drops the twin (single-exit
`try`/`finally`) or folds the region to the source's `lock (obj) { ... }`.

The bar is asymmetric: releasing WRONGLY is worse than the double release it
replaces, and this file attacks in that direction. A suppression/rewrite that
emits a release the native code does not perform, or drops one it owes, is a
BLOCKER; a shape that is merely not recognised must keep byte-identical old
output.

The templates below are the real lifted text of
`Cysharp.Threading.Tasks.AsyncLazy.EnsureInitializedCore` (unitask), captured
verbatim before `_lock_sugar`: the Roslyn capture `obj5 = this.syncLock;`, the
`bool flag1 = false;` flag, the funclet aliases `obj7 = &flag1;` /
`obj8 = &obj5;`, the `finally` guard in the lifted inverted orientation
(`if (!flag1) { } else { Exit(obj5); }`) and the inlined twin
(`if (!(!flag1)) { Exit(this.syncLock); }`, releasing the Enter's own argument
rather than the capture).
"""
import re

import pytest

from il2cpp import Decompiler

try:                                    # the shape half needs a real parser
    from tree_sitter import Language, Parser
    import tree_sitter_c_sharp as _tscs
    _TS = (Language(_tscs.language()), Parser)
except Exception:                       # pragma: no cover - optional tool
    _TS = None

ENTER = 'System.Threading.Monitor.Enter(this.syncLock, ref flag1);'
EXIT_CAP = 'System.Threading.Monitor.Exit(obj5);'
EXIT_ARG = 'System.Threading.Monitor.Exit(this.syncLock);'

PRE = ['object obj1 = obj2;', 'object obj3 = obj4;', 'try', '{',
       'object obj5 = this.syncLock;', 'bool flag1 = false;', 'int num2 = 0;',
       'object obj7 = &flag1;', 'object obj8 = &obj5;', ENTER]
FIN = ['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else', '{',
       EXIT_CAP, '}', '}']
TWIN = ['if (!(!flag1))', '{', EXIT_ARG, '}']


def _lines(body=('object obj9 = sub_x();', 'Work();'), fin=None, twin=None,
           gap=(), tail=(), pre=None):
    return (list(PRE if pre is None else pre) + list(body)
            + list(FIN if fin is None else fin) + list(gap)
            + list(TWIN if twin is None else twin) + list(tail))


def _dec():
    """A `Decompiler` with no state: the pass is pure line-to-line text."""
    return Decompiler.__new__(Decompiler)


def _pass(lines):
    return _dec()._lock_try_pass(list(lines))


def _sugar(lines, neutral=False):
    """The whole lock stage, optionally with only the r6/t14 pass neutralised
    (exactly the producer's A/B instrument: everything else is identical)."""
    import il2cpp.dec.highlevel as HL
    d = _dec()
    orig = HL._HighLevelMixin._lock_try_pass
    if neutral:
        HL._HighLevelMixin._lock_try_pass = lambda self, ls: ls
    try:
        return d._lock_sugar(list(lines))
    finally:
        HL._HighLevelMixin._lock_try_pass = orig


def _counts(lines):
    ent = sum(1 for s in lines if 'Monitor.Enter(' in s)
    exi = sum(1 for s in lines if 'Monitor.Exit(' in s)
    locks = [s.strip() for s in lines if s.strip().startswith('lock (')]
    return ent, exi, locks


def _body_of_lock(out):
    """The statements between the folded `lock (...)` `{` and its matching `}`."""
    try:
        i = next(k for k, s in enumerate(out) if s.strip().startswith('lock ('))
    except StopIteration:
        return None
    d, start = 0, None
    for k in range(i + 1, len(out)):
        s = out[k]
        d += s.count('{') - s.count('}')
        if s.strip() == '{' and start is None:
            start = k
        if start is not None and d <= 0:
            return [x.strip() for x in out[start + 1:k]]
    return None


def _reparses(lines):
    """None when no parser is available, else True when the block parses."""
    if _TS is None:
        return None
    language, parser_cls = _TS
    parser = parser_cls(language)
    src = ('class C { void M(object obj2, object obj4, bool c) { '
           + '\n'.join(lines) + '\n} }').encode()
    return not parser.parse(src).root_node.has_error


def _undeclared(lines, toks):
    """Tokens referenced in `lines` with no declaration/assignment anywhere."""
    bad = []
    for t in toks:
        used = any(re.search(r'(?<![\w.])%s(?![\w])' % re.escape(t), s)
                   for s in lines)
        if not used:
            continue
        declared = any(re.match(r'^(?:.*?\s+)?%s = ' % re.escape(t), s.strip())
                       or re.match(r'^.*?\s%s;$' % re.escape(t), s.strip())
                       for s in lines)
        if not declared:
            bad.append(t)
    return bad


# ============================================ 1. the fold is a real lock


def test_the_fold_produces_one_real_lock_and_no_monitor_calls():
    out = _pass(_lines())
    ent, exi, locks = _counts(out)
    assert locks == ['lock (this.syncLock)'], locks
    assert (ent, exi) == (0, 0), (ent, exi)
    # the capture/flag/funclet-alias glue is gone with the region
    assert not any('obj5 = this.syncLock' in s for s in out)
    assert not any('&flag1' in s or '&obj5' in s for s in out)


def test_the_folded_body_is_the_original_body_line_for_line():
    body = ('object obj9 = sub_x();', 'if (!(this.initialized))', '{',
            'this.initialized = true;', '}')
    out = _pass(_lines(body))
    assert _body_of_lock(out) == [s.strip() for s in body]


def test_the_folded_block_reparses():
    ok = _reparses(_pass(_lines(tail=['return;'])))
    if ok is None:
        pytest.skip('tree-sitter unavailable')
    assert ok


@pytest.mark.parametrize('body', [
    ('if (c)', '{', 'return;', '}', 'Work();'),          # early return
    ('throw new System.Exception();',),                   # throw
    ('goto L_9;',),                                       # goto out
    ('if (c)', '{', 'return 5;', '}', 'Work();'),
])
def test_paths_out_of_the_body_are_kept_inside_the_lock(body):
    out = _pass(_lines(body))
    ent, exi, locks = _counts(out)
    assert locks and (ent, exi) == (0, 0)
    inside = _body_of_lock(out)
    for s in body:
        assert s.strip() in inside, s


# ================================= 2. the twin is dropped exactly once


def test_a_live_use_of_the_capture_blocks_the_fold_but_not_the_drop():
    # `Helper(obj5)` after the region keeps the capture live, so the fold must
    # decline; the twin drop must still happen -- one Enter, ONE Exit.
    out = _pass(_lines(tail=['Helper(obj5);']))
    ent, exi, locks = _counts(out)
    assert not locks, locks
    assert (ent, exi) == (1, 1), (ent, exi)
    assert any(s.strip() == 'finally' for s in out)


def test_the_inbody_twin_is_dropped_once():
    out = _pass(_lines(['Work();', 'if (!flag1)', '{', '}', 'else', '{',
                       EXIT_ARG, '}', 'return;']))
    ent, exi, locks = _counts(out)
    assert (ent, exi) == (0, 0), (ent, exi)
    assert locks == ['lock (this.syncLock)']


def test_an_inbody_release_inside_an_if_arm_declines():
    lines = _lines(['if (c)', '{', 'Work();', 'if (!flag1)', '{', '}', 'else', '{',
                    EXIT_ARG, '}', '}'])
    assert _pass(lines) == lines


def test_a_twin_that_carries_extra_work_declines():
    lines = _lines(twin=['if (!(!flag1))', '{', EXIT_ARG, 'flag2 = 1;', '}'])
    assert _pass(lines) == lines


# ==================================== 3. the proofs must decline (safety)


@pytest.mark.parametrize('shape', [
    # guard tests a DIFFERENT flag than the Enter took
    dict(fin=['}', 'finally', '{', 'if (!flag2)', '{', '}', 'else', '{',
              EXIT_CAP, '}', '}'],
         twin=['if (!(!flag2))', '{', EXIT_ARG, '}']),
    # the finally releases a DIFFERENT monitor
    dict(fin=['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else', '{',
              'System.Threading.Monitor.Exit(this.other);', '}', '}'],
         twin=['if (!(!flag1))', '{', 'System.Threading.Monitor.Exit(this.other);', '}']),
    # the twin releases a DIFFERENT monitor than the Enter took
    dict(twin=['if (!(!flag1))', '{', 'System.Threading.Monitor.Exit(this.other);', '}']),
    # a nested lock / second Enter inside the protected body
    dict(body=('try', '{', 'System.Threading.Monitor.Enter(this.other, ref flag2);',
               'Work();', '}', 'finally', '{', 'X();', '}')),
    # try/catch/finally: the clause is not the immediately enclosing finally
    dict(pre=['object obj1 = obj2;', 'try', '{', 'object obj5 = this.syncLock;',
              'bool flag1 = false;', ENTER, 'Work();', '}',
              'catch (System.Exception e)', '{', 'X();', '}'],
         fin=['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else', '{',
              EXIT_CAP, '}', '}']),
    # the monitor temp has two real definitions
    dict(pre=['object obj1 = obj2;', 'try', '{', 'object obj5 = this.other;',
              'object obj5 = this.syncLock;', 'bool flag1 = false;', ENTER]),
    # an impure statement before the Enter (a call) blocks the fold -- the
    # drop must still leave exactly one release
    dict(pre=['object obj1 = obj2;', 'try', '{', 'object obj5 = GetLock();',
              'bool flag1 = false;', ENTER]),
])
def test_unsound_shapes_decline(shape):
    # A decline must be BYTE-IDENTICAL (decline-by-default): the pass may not
    # rewrite a release story it cannot prove end to end. Note the honest
    # consequence: an unproven shape keeps the pre-existing double release
    # (that defect predates this pass); what it must never do is emit a
    # different, unproven release.
    lines = _lines(**shape)
    out = _pass(lines)
    assert out == lines
    locks = [s.strip() for s in out if s.strip().startswith('lock (')]
    assert not locks, locks


@pytest.mark.parametrize('shape', [
    dict(fin=['}', 'finally', '{', 'if (!flag2)', '{', '}', 'else', '{',
              EXIT_CAP, '}', '}'], twin=['if (!(!flag2))', '{', EXIT_ARG, '}']),
    dict(twin=['if (!(!flag1))', '{', EXIT_ARG, 'flag2 = 1;', '}']),
    dict(pre=['object obj1 = obj2;', 'try', '{', 'object obj5 = this.other;',
              'object obj5 = this.syncLock;', 'bool flag1 = false;', ENTER]),
    dict(body=('try', '{', 'Work();', '}', 'finally', '{', 'X();', '}')),
])
def test_declines_are_byte_identical(shape):
    lines = _lines(**shape)
    assert _pass(lines) == lines


def test_a_goto_into_the_region_declines():
    lines = (['object obj1 = obj2;', 'goto L_1;'
              ] + list(PRE[2:]) + ['L_1:', 'Work();'] + list(FIN) + list(TWIN))
    assert _pass(lines) == lines


def test_no_finally_means_no_change():
    lines = [ENTER, 'Work();', EXIT_ARG]
    assert _pass(lines) == lines


# ============================================ 4. re-entrancy and nesting


def test_two_sequential_locks_on_the_same_monitor_each_fold():
    second = ['bool flag2 = false;', 'try', '{',
              'System.Threading.Monitor.Enter(this.syncLock, ref flag2);',
              'More();', '}', 'finally', '{', 'if (!flag2)', '{', '}', 'else', '{',
              'System.Threading.Monitor.Exit(this.syncLock);', '}', '}',
              'if (!(!flag2))', '{',
              'System.Threading.Monitor.Exit(this.syncLock);', '}']
    out = _pass(_lines() + second)
    ent, exi, locks = _counts(out)
    assert ent == 0 and exi == 0, (ent, exi)
    assert len(locks) == 2, locks


def test_two_sequential_locks_on_different_objects_each_fold():
    second = ['bool flag2 = false;', 'try', '{',
              'System.Threading.Monitor.Enter(this.otherLock, ref flag2);',
              'More();', '}', 'finally', '{', 'if (!flag2)', '{', '}', 'else', '{',
              'System.Threading.Monitor.Exit(this.otherLock);', '}', '}',
              'if (!(!flag2))', '{',
              'System.Threading.Monitor.Exit(this.otherLock);', '}']
    out = _pass(_lines() + second)
    locks = [s.strip() for s in out if s.strip().startswith('lock (')]
    assert locks == ['lock (this.syncLock)', 'lock (this.otherLock)'], locks


def test_a_nested_lock_inside_the_body_declines_the_outer_region():
    # the inner region is not a proved lock either (its release is `X()`), so
    # nothing is rewritten -- byte-identical, and crucially no `lock` claims
    # the outer monitor while an inner region still runs inside it.
    lines = _lines(['Work();', 'try', '{', 'More();', '}', 'finally', '{', 'X();', '}'])
    assert _pass(lines) == lines


# ============================== 5. statements kept between finally and twin


def test_a_pure_gap_copy_is_kept_and_the_fold_still_happens():
    # the gap statement reads no token the fold drops (`state` outlives the
    # region), so the fold fires and the statement is kept verbatim
    out = _pass(_lines(tail=['return;'], gap=['Helper(state);']))
    ent, exi, locks = _counts(out)
    assert locks and (ent, exi) == (0, 0)
    assert any(s.strip() == 'Helper(state);' for s in out)


# CLOSED in round 7 (t25, gap 1): the fold's unused-token check now includes
# the statements kept between the finally and the twin (`post` gained
# `st[fb+1:ts]`), so a gap that reads a dropped prefix token can no longer
# survive as a reference to a local that no longer exists. Proof test:
# tests/test_r7_lock_gaps.py::test_gap_reading_a_dropped_capture_blocks_the_fold.
# Round 1 pinned this as a strict xfail; the gate it asked for is the gate
# that now exists, so the finding is closed and the test asserts the honest
# output instead.
def test_a_gap_that_mentions_a_dropped_prefix_token_must_block_the_fold():
    lines = _lines(tail=['return;'], gap=['Helper(ref flag1);'])
    out = _pass(lines)
    locks = [s.strip() for s in out if s.strip().startswith('lock (')]
    assert not locks, out
    # the fold declined, so every dropped token is still declared: the gap
    # line is a live reference, not an undeclared one
    assert _undeclared(out, ('flag1', 'obj5', 'obj7', 'obj8')) == [], out
    assert any(s.strip() == 'Helper(ref flag1);' for s in out)
    ent, exi, _ = _counts(out)
    assert (ent, exi) == (1, 1), (ent, exi)


# CLOSED in round 7 (t25, gap 2): `_lock_flag_touched` now declines the fold
# when the Enter's own `ref` flag -- or a token holding its address -- is
# mentioned inside the protected body. Proof test:
# tests/test_r7_lock_gaps.py::test_a_flag_written_inside_the_body_blocks_the_fold.
def test_a_flag_written_inside_the_body_must_not_fold():
    lines = _lines(['flag1 = false;', 'Work();'])
    out = _pass(lines)
    locks = [s.strip() for s in out if s.strip().startswith('lock (')]
    assert not locks, locks
    # the twin drop is a separate proof and still fires: one Enter, one Exit
    ent, exi, _ = _counts(out)
    assert (ent, exi) == (1, 1), (ent, exi)
    assert any(s.strip() == 'finally' for s in out)


# ================================== 6. decline-by-default, end to end


@pytest.mark.parametrize('shape', [
    dict(fin=['}', 'finally', '{', 'if (!flag2)', '{', '}', 'else', '{',
              EXIT_CAP, '}', '}'], twin=['if (!(!flag2))', '{', EXIT_ARG, '}']),
    dict(twin=['if (!(!flag1))', '{', EXIT_ARG, 'flag2 = 1;', '}']),
    dict(body=('try', '{', 'Work();', '}', 'finally', '{', 'X();', '}')),
])
def test_the_rest_of_the_lock_stage_is_unchanged_when_the_new_pass_declines(shape):
    # the producer's A/B instrument: everything else identical, only the new
    # pass neutralised. A decline must be byte-identical end to end.
    lines = _lines(**shape)
    assert _sugar(lines) == _sugar(lines, neutral=True)


# ======================= 7. shapes that must never become a `lock`


def test_a_try_enter_conditional_lock_is_not_a_lock():
    # `Monitor.TryEnter` returns whether the monitor was taken, so the
    # finally's release runs only when it was -- folding that to `lock`
    # would release a monitor the body may never have held.
    lines = ['object obj5 = this.syncLock;', 'bool flag1 = false;', 'try', '{',
             'flag1 = System.Threading.Monitor.TryEnter(this.syncLock);', 'Work();',
             '}', 'finally', '{', 'if (!flag1)', '{', '}', 'else', '{',
             EXIT_CAP, '}', '}']
    assert _pass(lines) == lines


def test_a_plain_enter_without_the_ref_flag_is_not_recognised():
    lines = ['object obj5 = this.syncLock;', 'bool flag1 = false;', 'try', '{',
             'System.Threading.Monitor.Enter(this.syncLock);', 'Work();',
             '}', 'finally', '{', 'if (!flag1)', '{', '}', 'else', '{',
             EXIT_CAP, '}', '}']
    assert _pass(lines) == lines


def test_a_body_that_uses_the_capture_blocks_the_fold_but_not_the_drop():
    # the capture stays live inside the protected body, so it may not be
    # dropped with the region glue; the twin drop is a separate proof.
    lines = _lines(['Helper(obj5);', 'Work();'])
    out = _pass(lines)
    ent, exi, locks = _counts(out)
    assert not locks, locks
    assert (ent, exi) == (1, 1), (ent, exi)


def test_gap_statements_are_kept_verbatim_and_in_order():
    gap = ['if (c)', '{', 'After();', '}']
    out = _pass(_lines(tail=['return;'], gap=gap))
    idx = [k for k, s in enumerate(out) if s.strip() == 'After();']
    assert len(idx) == 1, out
    # the kept statements stay AFTER the folded block, in their own order
    lock_at = next(k for k, s in enumerate(out) if s.strip().startswith('lock ('))
    assert idx[0] > lock_at, out
    for g in gap:
        assert g in [s.strip() for s in out], g
