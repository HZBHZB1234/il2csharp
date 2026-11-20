"""Round 8 (t81): the zero-peel order fix, and the clause-tail DEADNESS rule.

Two changes, in this order, because a wrong fold is worse than a declined one:

1. ORDER-AWARE ZERO PEEL (`_lock_resolve`). A zero literal in a lock capture's
   definitions is the compiler's own `objT = null;` DECLARATION, so it must
   come FIRST. The old peel matched it in either order, so

       object obj5 = this.b;  obj5 = 0;  Monitor.Enter(obj5, ref flag1);

   resolved through the zero to `this.b` and folded `lock (this.b)` while the
   native Enter consumed 0 -- a null monitor, which throws. The fix makes the
   order part of the proof, so the token stops as itself and the site keeps
   today's text. It can only REMOVE peels, never add one, and it is
   behaviour-neutral on both fixtures (0 changed bodies, measured in-process).

2. THE CLAUSE-TAIL DEADNESS RULE (`_lock_tail_dead`). A `finally` clause can
   append identical statements to BOTH guard arms -- the region's live-out phi
   copies (`string obj17 = obj3;`). They used to refuse the fold outright. The
   copies that follow the region (`string obj17 = key;`) are the SAME phi
   copies at a different naming stage, so no text equality can ever prove
   them; what can be proved is DEADNESS. The predicate, exactly:

       every tail statement must
       D1  be pure glue (`_lock_pure_stmt` names one token: no call, `new`,
           `throw`, increment or control transfer) AND DECLARE that token
           (`T t = rhs;`, never a bare `t = rhs;`);
       D2  not have its token mentioned above the `try` or inside the
           protected body;
       D3  have its FIRST surviving mention after the clause be a DECLARATION
           of that token (the fold keeps `st[fb+1:ts]` and `st[t_end+1:]`
           verbatim, so a read before it would read a deleted value, and no
           mention at all proves nothing).

   ROUND 9 CORRECTION, so the paragraph above reads as round-8 history and
   not as the current rule: "no mention at all proves nothing" was an
   over-decline. A token with NO surviving mention anywhere in the kept text
   is a proved dead store, and it is now admitted -- but only because the
   no-twin deletion needs a fact round 8 did not need: the deleted copy's
   right side must be OBSERVATION-FREE (`_lock_obs_free_rhs`: a bare
   identifier or a literal). Without a join twin to re-do the read, dropping
   `T t = a[i];` would delete the exception the native finally raises. The
   current rule therefore reads D3a (first mention is a declaration) and D3b
   (no mention at all, plus an observation-free right side).

   All-or-decline: one unproved statement keeps the whole clause, i.e.
   byte-identical old text.

3. A CALL-RESULT MONITOR IS REFUSED (`_LOCK_CALL_RX`). `_lock_resolve`
   follows a single-definition token to its right side, and a call result
   comes back as the call TEXT, so the fold would write `lock (sub_x(...))`
   and re-evaluate the call -- a second side effect the native code does not
   have. Both fixtures contain exactly one such body (survivors mi 39923
   TypeDescriptor.GetAssociation) and no fold produced one before the
   clause-tail rule let folds through, so refusing it costs no fold.

   Section 3b pins that fixture body, and the OTHER survivors body the guard
   touches, gate by gate: mi 39923 is where the guard is LOAD-BEARING (with
   it neutralised a `lock (sub_1802e0210(...))` fold APPEARS), and mi 5127
   Task.AddException is where it only moves a census bucket -- the guard
   refuses its call monitor before the head gate, so the body that used to be
   filed under `head` is now filed under `other`, with byte-identical output.

MEASURED (in-process A/B on a live tree, arms produced by neutralising only
the entry points above, over every `Monitor.Enter` caller with call sites
recovered from the binary):

    fixture     folds before -> after   changed bodies   lost   crashes
    unitask          9 -> 14                 5            0       0
    survivors       78 -> 126               48            0       0

   The zero-peel A/B is 0 changed bodies on both fixtures (the population is
   latent: 11 unitask bodies reach a two-definition peel, none of which moves).
   Per body, unitask gains mi 572 CachedData.CreateLocal, 5433/5434
   DynamicPropertyCollection.{Register,Unregister}DynamicProperty, 5598
   AsyncResult.get_AsyncWaitHandle and 6837 RuntimeResourceSet.
   ResolveResourceLocator; the survivors gains are listed in
   `%TEMP%/t81/ab81_survivors.json` (48 bodies, all admitted by D1-D3).
   Residual sets stay put by construction: a body the tail rule admits but a
   LATER gate refuses is byte-identical (16 such bodies on unitask, e.g. mi
   2760's field store and 6264's class-init guard).
"""
import re

import pytest

from il2cpp import Decompiler
import il2cpp.dec.highlevel as HL

PRE = ['object obj1 = obj2;', 'object obj3 = obj4;', 'try', '{']
HEAD = ['object obj5 = this.syncLock;', 'bool flag1 = false;', 'int num2 = 0;',
        'object obj7 = &flag1;', 'object obj8 = &obj5;']
ENTER = 'System.Threading.Monitor.Enter(this.syncLock, ref flag1);'
EXIT_CAP = 'System.Threading.Monitor.Exit(obj5);'
EXIT_ARG = 'System.Threading.Monitor.Exit(this.syncLock);'


def _region(tail=(), post=(), above=(), body=(), enter=ENTER, head=None,
            exit_cap=EXIT_CAP, exit_arg=EXIT_ARG):
    """The round-7 region template plus an in-clause live-out `tail`.

    `tail` is appended to BOTH guard arms (the EH clause's shape), `post` is
    the text kept after the inlined twin, `above` precedes the `try`."""
    head = list(HEAD if head is None else head)
    fin = ['}', 'finally', '{', 'if (!flag1)', '{']
    fin += list(tail)
    fin += ['}', 'else', '{', exit_cap]
    fin += list(tail)
    fin += ['}', '}']
    twin = ['if (!(!flag1))', '{', exit_arg, '}']
    body = list(body) or ['object obj9 = sub_x();', 'Work();']
    return (list(above) + PRE + head + [enter] + body + fin + twin
            + list(post))


def _dec():
    return Decompiler.__new__(Decompiler)


def _pass(lines, patches=None):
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


def _no_tail(*a, **k):
    """The pre-t81 refusal: any clause tail declines."""
    return False


def _OLD_RESOLVE(self, st, expr, through_copies, depth=0):
    """The pre-t81 `_lock_resolve`, verbatim: the zero peel is order-blind."""
    e = self._lock_mon(expr)
    if depth > 4 or not self._LOCK_TOK_RX.match(e):
        return e
    defs = self._lock_defs(st, e)
    if len(defs) == 2 and through_copies:
        zero = [d for d in defs if self._LOCK_ZERO_RX.match(d)]
        rest = [d for d in defs if not self._LOCK_ZERO_RX.match(d)]
        if len(zero) == 1 and len(rest) == 1:
            defs = rest
    if len(defs) != 1:
        return e
    rhs = defs[0]
    if rhs.startswith('&') and self._LOCK_TOK_RX.match(rhs[1:]):
        return self._lock_resolve(st, rhs[1:], through_copies, depth + 1)
    if not through_copies:
        return e
    return self._lock_resolve(st, rhs, through_copies, depth + 1)


def _locks(lines):
    return [s.strip() for s in lines if s.strip().startswith('lock (')]


def _idx(lines):
    """(st, tri, tb, ei, fb, ts, t_end) exactly as `_lock_try_once` finds."""
    st = [s.strip() for s in lines]
    fi = st.index('finally')
    tb = fi - 1
    tri = None
    for k in range(tb - 1, 0, -1):
        if st[k] == '{' and st[k - 1] == 'try':
            tri = k - 1
            break
    assert tri is not None
    ei = st.index(ENTER, tri) - (tri + 2)
    mb = HL._HighLevelMixin._match_brace
    fb = mb(st, fi + 1)
    ts = fb + 1
    t_end = mb(st, ts + 1)
    return st, tri, tb, ei, fb, ts, t_end


def _admits(lines, d=None):
    """`_lock_tail_dead` on the region's own indices and its real tail."""
    st, tri, tb, ei, fb, ts, t_end = _idx(lines)
    g = _dec()._lock_guard(st, st.index('finally') + 2)
    assert g is not None and g[3], g
    return (d or _dec())._lock_tail_dead(st, tri, tri + 3 + ei, tb, g[3],
                                        fb, ts, t_end)


# ================================================= 1. the zero-peel ORDER fix


def test_a_zero_before_the_capture_still_resolves_and_folds():
    """The legitimate compiler shape: `objT = null;` above the try, the real
    capture in the region prefix.  Resolution and the fold both survive."""
    st = ['object obj5 = 0;', 'obj5 = this.syncLock;', 'Monitor.Enter(obj5);']
    assert _dec()._lock_resolve(st, 'obj5', True) == 'this.syncLock'
    lines = _region(enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
                    above=['object obj5 = 0;'],
                    head=['obj5 = this.syncLock;', 'bool flag1 = false;',
                          'object obj7 = &flag1;', 'object obj8 = &obj5;'])
    out = _pass(lines)
    assert _locks(out) == ['lock (this.syncLock)'], out


def test_a_zero_after_the_capture_declines():
    """`objT = m; objT = 0;` -- the Enter consumed 0, so the token stops as
    itself and the whole region stays in the text (pre-t81 this folded
    `lock (this.syncLock)`; see the revert receipt below)."""
    st = ['object obj5 = this.b;', 'obj5 = 0;', 'Monitor.Enter(obj5);']
    assert _dec()._lock_resolve(st, 'obj5', True) == 'obj5'
    lines = _region(enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
                    above=['object obj5 = this.syncLock;'],
                    head=['obj5 = 0;', 'bool flag1 = false;',
                          'object obj7 = &flag1;', 'object obj8 = &obj5;'])
    out = _pass(lines)
    text = [s.strip() for s in out]
    assert _locks(out) == [], out
    assert 'system.threading.monitor.enter(obj5, ref flag1);' \
        in [s.lower() for s in text]
    assert 'finally' in text and 'try' in text
    assert 'obj5 = 0;' in text


def test_the_old_order_blind_peel_folds_the_wrong_monitor():
    """FAILING-IF-REVERTED: with the pre-fix `_lock_resolve` restored the same
    lines resolve to `this.m` -- the wrong-value fold t81 closed."""
    st = ['object obj5 = this.m;', 'obj5 = 0;', 'Monitor.Enter(obj5);']
    d = _dec()
    saved = HL._HighLevelMixin._lock_resolve
    HL._HighLevelMixin._lock_resolve = _OLD_RESOLVE
    try:
        assert d._lock_resolve(st, 'obj5', True) == 'this.m'
    finally:
        HL._HighLevelMixin._lock_resolve = saved
    assert d._lock_resolve(st, 'obj5', True) == 'obj5'


def test_the_peel_still_needs_exactly_one_real_definition():
    d = _dec()
    assert d._lock_resolve(['object obj5 = 0;', 'obj5 = this.a;',
                            'obj5 = this.b;'], 'obj5', True) == 'obj5'
    assert d._lock_resolve(['object obj5 = 0;', 'obj5 = 0;'], 'obj5',
                           True) == 'obj5'
    assert d._lock_resolve(['object obj5 = this.a;'], 'obj5',
                           True) == 'this.a'


# ==================================== 2. the clause-tail DEADNESS predicate


DEAD_TAIL = ['string obj17 = obj3;', 'object obj18 = flag1;']
DEAD_POST = ['string obj17 = key;', 'object obj18 = copyOfCache;']


def test_a_dead_tail_is_admitted():
    """D1-D3 hold for both copies: each is re-declared before any read."""
    lines = _region(tail=DEAD_TAIL, post=DEAD_POST)
    assert _admits(lines) is True
    assert _no_tail() is False


def test_the_fold_fires_and_the_tail_copies_are_gone():
    lines = _region(tail=DEAD_TAIL, post=DEAD_POST)
    out = _pass(lines)
    assert _locks(out) == ['lock (this.syncLock)'], out
    text = [s.strip() for s in out]
    assert 'string obj17 = obj3;' not in text
    assert 'object obj18 = flag1;' not in text
    # the JOIN copies stay exactly where they were
    assert 'string obj17 = key;' in text
    assert 'object obj18 = copyOfCache;' in text


def test_a_tail_token_read_before_its_redecl_declines():
    """D3, the load-bearing half: the kept gap reads obj17 first."""
    lines = _region(tail=DEAD_TAIL, post=['Use(obj17);'] + DEAD_POST)
    assert _admits(lines) is False
    out = _pass(lines)
    assert _locks(out) == []
    assert out == _pass(lines, {'_lock_tail_dead': _no_tail})


def test_a_tail_token_with_no_redecl_is_proved_dead():
    """Round 9 D3b: obj18's token has NO surviving mention in kept text, and
    its right side (`flag1`) is a bare identifier, so deleting the only copy
    is observation-free. The branch is reached, the fold fires, and the
    emitted `lock (...)` names the monitor the native Enter passes (here the
    template's Enter argument, `this.syncLock`). FAIL-IF-REVERTED: with the
    D3b refusal restored the whole region stays."""
    lines = _region(tail=DEAD_TAIL, post=['string obj17 = key;'])
    assert _admits(lines) is True
    out = _pass(lines)
    native_arg = [s.strip() for s in lines if 'Monitor.Enter(' in s][0] \
        .split('Monitor.Enter(')[1].split(', ref ')[0]
    assert native_arg == 'this.syncLock'
    assert _locks(out) == ['lock (%s)' % native_arg], out
    old = _pass(lines, {'_lock_tail_dead': lambda *a, **k: False})
    assert _locks(old) == []


def test_a_tail_token_mentioned_above_the_try_declines():
    """D2: the clause's declaration is scoped to the guard arm, so a mention
    above is another variable -- and one the dropped statement would sit in."""
    lines = _region(tail=DEAD_TAIL, post=DEAD_POST,
                    above=['Use(obj17);'])
    assert _admits(lines) is False


def test_a_tail_token_mentioned_in_the_body_declines():
    lines = _region(tail=DEAD_TAIL, post=DEAD_POST,
                    body=['object obj9 = sub_x();', 'Use(obj18);'])
    assert _admits(lines) is False


def test_a_bare_write_tail_statement_declines():
    """D1: a write without a declaration would leave a token the fold does
    not re-declare (the F2 / CS0103 hazard)."""
    lines = _region(tail=['obj17 = obj3;'], post=DEAD_POST)
    assert _admits(lines) is False


def test_an_impure_tail_statement_declines():
    """D1: a call in the copy could have an effect the fold would drop."""
    lines = _region(tail=['object obj17 = sub_1801234();'], post=DEAD_POST)
    assert _admits(lines) is False


def test_one_unproved_copy_keeps_the_whole_clause():
    """All-or-decline SURVIVES round 9: the witness is now a GENUINELY
    unproved copy -- obj18's first surviving mention is a READ, so D3a
    refuses -- not the old no-mention case. A second assertion records that
    a no-mention copy alone (obj18 absent from the post) is now admitted."""
    lines = _region(tail=DEAD_TAIL,
                    post=['Use(obj18);', 'string obj17 = key;',
                          'object obj18 = copyOfCache;'])
    assert _admits(lines) is False
    assert _locks(_pass(lines)) == []
    alone = _region(tail=DEAD_TAIL, post=['string obj17 = key;'])
    assert _admits(alone) is True
    assert _locks(_pass(alone)) == ['lock (this.syncLock)']


def test_a_region_without_a_tail_is_untouched():
    """The rule is only consulted when the clause HAS live-out copies."""
    lines = _region()
    assert _locks(_pass(lines)) == ['lock (this.syncLock)']
    assert _pass(lines) == _pass(lines, {'_lock_tail_dead': _no_tail})


# ============================== 3. a CALL-RESULT monitor is not re-evaluated


def _call_monitor_region():
    """The mi-39923 shape: the monitor token's only definition is a CALL."""
    return _region(above=['object obj10 = sub_1801234(this.syncLock);'],
                   enter='System.Threading.Monitor.Enter(obj10, ref flag1);',
                   head=['bool flag1 = false;', 'object obj7 = &flag1;'],
                   exit_cap='System.Threading.Monitor.Exit(obj10);',
                   exit_arg='System.Threading.Monitor.Exit(obj10);')


def test_a_call_result_monitor_is_refused():
    """`_lock_resolve` returns a call's TEXT for a single-definition token, so
    `lock (sub_x(...))` would run the call a second time.  The fold declines
    and the region keeps its bytes."""
    lines = _call_monitor_region()
    out = _pass(lines)
    text = [s.strip() for s in out]
    assert _locks(out) == [], out
    # the region keeps its shape (only the inlined twin is dropped)
    assert 'try' in text and 'finally' in text
    assert [s for s in text if 'Monitor.Enter(' in s]


def test_the_call_monitor_guard_is_what_stops_it():
    """FAILING-IF-REVERTED: with `_LOCK_CALL_RX` neutralised the same lines
    fold to `lock (sub_1801234(this.syncLock))`."""
    lines = _call_monitor_region()
    saved = HL._HighLevelMixin._LOCK_CALL_RX
    HL._HighLevelMixin._LOCK_CALL_RX = re.compile(r'(?!)')
    try:
        out = _pass(lines)
    finally:
        HL._HighLevelMixin._LOCK_CALL_RX = saved
    assert _locks(out) == ['lock (sub_1801234(this.syncLock))'], out


# ============ 3b. the two SURVIVORS bodies, measured gate by gate (t87)
#
# t82 reported the call guard as "no fold lost" and explained the survivors
# census bucket move by the guard running before the head gate -- asserted,
# never shown. These two pins show it, and they pin the ONE fixture body where
# the guard is load-bearing (neutralising it makes a fold APPEAR).


def _spy(name, record):
    """`HL._HighLevelMixin.<name>`, wrapped to call `record(bound, result,
    args)` around the original while keeping its binding kind."""
    import inspect
    raw = inspect.getattr_static(HL._HighLevelMixin, name)
    if isinstance(raw, classmethod):
        base = raw.__func__

        def w(cls, *a, **k):
            r = base(cls, *a, **k)
            record(cls, r, a)
            return r
        return classmethod(w)
    if isinstance(raw, staticmethod):
        base = raw.__func__

        def w(*a, **k):
            r = base(*a, **k)
            record(None, r, a)
            return r
        return staticmethod(w)

    def w(self, *a, **k):
        r = raw(self, *a, **k)
        record(self, r, a)
        return r
    return w


def _lift_spied(il, mi, spies):
    """Lift `mi` on a FRESH decompiler with `spies` installed (an A/B arm must
    not inherit the other arm's lifter state), restoring every attr after."""
    import inspect
    saved = {n: inspect.getattr_static(HL._HighLevelMixin, n) for n in spies}
    for n, fn in spies.items():
        setattr(HL._HighLevelMixin, n, fn)
    try:
        from il2cpp import Decompiler as _Dec, Lifter
        dec = _Dec(Lifter(il))
        m = il.meta.methods[mi]
        return dec.lift_method(m, il.meta.typedefs[m.declaring])
    finally:
        for n, raw in saved.items():
            setattr(HL._HighLevelMixin, n, raw)


@pytest.mark.game('survivors-roguelike-kit')
def test_5127_is_decided_by_the_call_guard_before_the_head_gate(
        raw_game_decompiler):
    """WHICH gate decides mi 5127 `Task.AddException`, measured clause by
    clause (round-8/t87; t82 asserted the same thing and never showed it).

    `_lock_try_fold` IS reached, with an EMPTY tail, so no clause-tail rule is
    involved. Its monitor resolves to
    `this.EnsureContingentPropertiesInitialized(true)` -- a CALL -- so
    `_LOCK_CALL_RX` refuses the region before any head statement is even
    classified. That is exactly why the survivors census moved this body from
    the `head` bucket to `other`: the old instrumentation recorded the
    `_lock_pure_stmt` refusal on `if (!(obj10 != null))`, and the guard now
    returns first, so the head check never runs. With the guard neutralised
    the same region proceeds to that head-glue refusal, and the output is
    byte-identical either way -- the bucket move is ATTRIBUTION, not
    behaviour.
    """
    import hashlib
    il, _dec = raw_game_decompiler

    def sha(lines):
        return hashlib.sha256('\n'.join(lines).encode('utf-8')).hexdigest()[:16]

    def arm(neutralise):
        ev = {'folds': [], 'pure': [], 'monitor': [], 'dead': []}

        def on_fold(self, r, a):
            ev['folds'].append((len(a[-1]), r))

        def on_pure(cls, r, a):
            if r is None:
                ev['pure'].append(a[0])

        def on_mon(self, r, a):
            ev['monitor'].append(r)

        spies = {'_lock_try_fold': _spy('_lock_try_fold', on_fold),
                 '_lock_pure_stmt': _spy('_lock_pure_stmt', on_pure),
                 '_lock_monitor_proved': _spy('_lock_monitor_proved', on_mon)}
        saved = HL._HighLevelMixin._LOCK_CALL_RX
        if neutralise:
            HL._HighLevelMixin._LOCK_CALL_RX = re.compile(r'(?!)')
        try:
            return _lift_spied(il, 5127, spies), ev
        finally:
            HL._HighLevelMixin._LOCK_CALL_RX = saved

    live, ev_live = arm(False)
    off, ev_off = arm(True)

    # the region IS reached, with no clause tail to blame
    assert [(n, r) for n, r in ev_live['folds']] == [(0, None)], ev_live
    assert _locks(live) == [], live
    # the guard refused it before the head gate ran at all
    assert ev_live['pure'] == [], ev_live
    assert ev_live['monitor'] == [], ev_live
    # ... and the monitor really is a call
    assert HL._HighLevelMixin._LOCK_CALL_RX.search(
        'this.EnsureContingentPropertiesInitialized(true)')
    # guard OFF: the head gate is what refuses, on the measured statement
    assert ev_off['pure'] == ['if (!(obj10 != null))'], ev_off
    assert _locks(off) == [], off
    # the bucket move changed NOTHING about the output
    assert sha(live) == sha(off), (sha(live), sha(off))


@pytest.mark.game('survivors-roguelike-kit')
def test_the_call_guard_is_load_bearing_on_39923(raw_game_decompiler):
    """The one fixture body where `_LOCK_CALL_RX` DECIDES (round-8/t87).

    mi 39923 `TypeDescriptor.GetAssociation` is the 54th tail candidate: its
    three-copy clause tail is ADMITTED, and with the guard neutralised every
    remaining gate passes, so a fold APPEARS whose monitor is a CALL --
    `lock (sub_1802e0210(weakHashtable1[primary], typeof(IList)))` -- a lock
    line that would evaluate the call a second time. That is what makes the
    guard load-bearing: its refusal keeps the body at its pre-t81 bytes.
    """
    import hashlib
    il, _dec = raw_game_decompiler
    m = il.meta.methods[39923]
    td = il.meta.typedefs[m.declaring]

    def sha(lines):
        return hashlib.sha256('\n'.join(lines).encode('utf-8')).hexdigest()[:16]

    live = _lift_spied(il, 39923, {})
    text = '\n'.join(live)
    assert sha(live) == 'ce620081e55d47dc', sha(live)
    assert _locks(live) == [], live
    assert 'Monitor.Enter(' in text

    ev = {'tail_dead': [], 'monitor': [], 'dead': []}
    saved = HL._HighLevelMixin._LOCK_CALL_RX
    HL._HighLevelMixin._LOCK_CALL_RX = re.compile(r'(?!)')
    try:
        off = _lift_spied(il, 39923, {
            '_lock_tail_dead': _spy('_lock_tail_dead',
                                    lambda s, r, a: ev['tail_dead'].append(r)),
            '_lock_monitor_proved': _spy(
                '_lock_monitor_proved', lambda s, r, a: ev['monitor'].append(r)),
            '_lock_dead_tokens': _spy(
                '_lock_dead_tokens', lambda s, r, a: ev['dead'].append(r)),
        })
    finally:
        HL._HighLevelMixin._LOCK_CALL_RX = saved

    locks = _locks(off)
    assert len(locks) == 1, off
    assert 'sub_1802e0210(' in locks[0] and 'typeof(' in locks[0], locks
    # nothing but the guard stood in the way: the tail was proved dead and
    # both post-monitor gates pass in the guard-off arm
    assert ev['tail_dead'] == [True], ev
    assert ev['monitor'] and all(ev['monitor']), ev
    assert ev['dead'] and all(ev['dead']), ev
    assert sha(off) != sha(live)



# ============================================ 3. the real acceptance witness


@pytest.mark.game('unitask')
def test_6837_folds_to_lock_this_Reader(raw_game_decompiler):
    """RuntimeResourceSet.ResolveResourceLocator: the four in-clause copies
    (obj17, obj18, obj19, obj20) are each re-declared at the join, so the
    clause is dead and the body folds."""
    il, dec = raw_game_decompiler
    m = il.meta.methods[6837]
    td = il.meta.typedefs[m.declaring]
    lines = dec.lift_method(m, td)
    text = [s.strip() for s in lines]
    assert [s for s in text if s.startswith('lock (')] \
        == ['lock (this.Reader)']
    assert 'Monitor.Enter(' not in '\n'.join(lines)
    assert 'Monitor.Exit(' not in '\n'.join(lines)
    # the four live-out values survive exactly once, at the join
    assert any(s.startswith('string ') and s.endswith(' = key;') for s in text)
    assert any(s.endswith(' = copyOfCache;') for s in text)
    assert any(s.endswith(' = resLocation;') for s in text)


@pytest.mark.game('unitask')
def test_6837_tail_admission_is_the_predicate_not_a_shape_guess(
        raw_game_decompiler):
    """The four statements and their tokens, quoted: each must pass D1-D3 as
    the rule computes them from the pass's own input."""
    il, dec = raw_game_decompiler
    saved = HL._HighLevelMixin._lock_sugar
    cap = {}

    def noop(self, lines):
        cap['raw'] = list(lines)
        return lines

    HL._HighLevelMixin._lock_sugar = noop
    try:
        m = il.meta.methods[6837]
        dec.lift_method(m, il.meta.typedefs[m.declaring])
    finally:
        HL._HighLevelMixin._lock_sugar = saved
    raw = cap['raw']
    st = [s.strip() for s in raw]
    g = None
    for i, s in enumerate(st):
        if s == 'finally':
            g = _dec()._lock_guard(st, i + 2)
            break
    assert g is not None and g[3], g
    assert g[3] == ['string obj17 = obj3;', 'object obj18 = flag1;',
                    'object obj19 = obj6;',
                    'System.Resources.ResourceLocator obj20 = obj4;'], g[3]
    # every one of the four tokens is re-declared at the join
    tokens = ['obj17', 'obj18', 'obj19', 'obj20']
    for t in tokens:
        assert any(HL._HighLevelMixin._lock_declares(x, t) for x in st
                   if x != 'finally'), t


@pytest.mark.game('unitask')
def test_the_gained_bodies_fold_and_leave_no_dangling_temp(
        raw_game_decompiler):
    """The five unitask gains: exactly one `lock`, no Monitor remnants, and no
    lifter temp mentioned without a declaration."""
    il, dec = raw_game_decompiler
    gained = {572: 'lock (this)', 5433: 'lock (this)', 5434: 'lock (this)',
              5598: 'lock (this)', 6837: 'lock (this.Reader)'}
    temp = re.compile(r'^(?:obj|flag|num|text|resourceLocator|resourceTypeCode'
                      r')\w*\d+$')
    decl = re.compile(r'^(?:.*?\s+)?([A-Za-z_]\w*)(?: = |;)')
    for mi, want in gained.items():
        m = il.meta.methods[mi]
        td = il.meta.typedefs[m.declaring]
        lines = dec.lift_method(m, td)
        text = [s.strip() for s in lines]
        assert [s for s in text if s.startswith('lock (')] == [want], mi
        assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s
                       for s in lines), mi
        assert 'finally' not in text, mi
        named = set()
        for s in text:
            mt = decl.match(s)
            if mt:
                named.add(mt.group(1))
            for mn in re.finditer(r'\b(?:out|ref|in)\s+([A-Za-z_]\w*)', s):
                named.add(mn.group(1))
        bad = sorted({t for s in text
                      for t in re.findall(r'(?<![\w.$])([A-Za-z_]\w*)', s)
                      if temp.match(t) and t not in named})
        assert bad == [], (mi, bad)


@pytest.mark.game('unitask')
def test_the_residual_two_decline_and_two_now_fold(raw_game_decompiler):
    """Round 9 head-glue, restated against the CURRENT rule.

    2760 (head field store + unknown shared-body call) and 9692 (finally
    arms not one release) still decline, with their exact pre-t81 bytes.
    5219 and 6264 were head-glue declines only because of the compiler's
    `typeof(T) + 0xe0` class-init block; the new classifier admits that block
    and they fold to `lock (T.field)`. For each, the emitted argument is the
    native Enter's own static field (read off the classifier-free arm), and
    neutering the classifier restores the exact old text.
    """
    import hashlib
    import il2cpp.dec.highlevel as HL
    il, dec = raw_game_decompiler

    def lift(mi):
        m = il.meta.methods[mi]
        return dec.lift_method(m, il.meta.typedefs[m.declaring])

    def sha(lines):
        return hashlib.sha256('\n'.join(lines).encode('utf-8')).hexdigest()[:16]

    for mi, old in ((2760, 'f10378531a25f4d3'),
                    (9692, 'b01d3907a622f740')):
        lines = lift(mi)
        assert 'lock (' not in '\n'.join(lines), mi
        assert any('Monitor.Enter(' in s for s in lines), mi
        assert any('Monitor.Exit(' in s for s in lines), mi
        assert sha(lines) == old, (mi, sha(lines))

    want = {
        5219: ('lock (System.Runtime.Remoting.RemotingServices.app_id_lock)',
               'b4b4715aa3272609'),
        6264: ('lock (System.Runtime.Serialization.Formatters.Binary.'
               'BinaryFormatter.typeNameCache)', '8df4b2f1282667e5'),
    }
    saved = HL._HighLevelMixin._lock_clsinit_head
    HL._HighLevelMixin._lock_clsinit_head = lambda *a, **k: None
    try:
        off = {mi: lift(mi) for mi in want}       # revert receipt
    finally:
        HL._HighLevelMixin._lock_clsinit_head = saved
    assert {mi: sha(off[mi]) for mi in want} == {
        mi: old for mi, (_lock, old) in want.items()}
    for mi, (lock_line, _old) in want.items():
        enter = [s.strip() for s in off[mi] if 'Monitor.Enter(' in s][0]
        native_arg = enter.split('Monitor.Enter(')[1].split(', ref ')[0]
        assert lock_line == 'lock (%s)' % native_arg, (mi, lock_line,
                                                       native_arg)
        assert [s.strip() for s in lift(mi)
                if s.strip().startswith('lock (')] == [lock_line], mi
