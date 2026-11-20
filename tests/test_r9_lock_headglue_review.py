"""Round 9 (t18) adversarial review of the class-init head glue admission.

Reviewer-written, independent of t17's pins. The single most important case is
the TEXTUAL PREFIX counterexample: a guard for `typeof(A.B)` whose resolved
Enter monitor is `A.B.C.d`, a static field of the NESTED type C. The emitted
`lock (A.B.C.d)` initializes C, not A.B, so dropping the guard is not
subsumption -- it deletes A.B's type initializer. This file constructs that
body from real unitask mi 1842 text; 52055be admitted it, and the fix now
declines it (the pin below was flipped from a bug-record to a decline proof).

The remaining cases exercise every stated fact (a)-(d), the completeness of
the `outside` set, and the two head regexes on comment/string/type noise.
"""
import inspect
import re

import pytest

from il2cpp import Decompiler, Lifter
import il2cpp.dec.highlevel as HL

M = HL._HighLevelMixin

TY = 'System.Random'
MON = 'System.Random.s_globalRandom'
GUARD = 'if (!(*(typeof(%s) + 0xe0) != 0))'
CALL = 'object obj8 = il2cpp_runtime_class_init(typeof(%s));'


def _region(guard=None, call=None, mon=MON, pre_head=(), post_head=(),
            above=(), body=(), gap=(), after=(), enter=None):
    guard = GUARD % TY if guard is None else guard
    call = CALL % TY if call is None else call
    enter = ('System.Threading.Monitor.Enter(%s, ref flag1);' % mon
             if enter is None else enter)
    head = [guard, '{', call, '}'] + list(pre_head) + [
        'obj4 = %s;' % mon, 'int num3 = 0;', 'object obj10 = &flag1;',
        'object obj11 = &obj4;'] + list(post_head)
    return (list(above) + ['object obj1 = obj2;', 'try', '{'] + head
            + [enter] + (list(body) or ['this.Body();'])
            + ['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else', '{',
               'System.Threading.Monitor.Exit(obj4);', '}', '}']
            + list(gap)
            + ['if (!(!flag1))', '{',
               'System.Threading.Monitor.Exit(%s);' % mon, '}']
            + list(after))


def _dec():
    return Decompiler.__new__(Decompiler)


def _pass(lines, patches=None):
    d = _dec()
    saved = {}
    for name, fn in (patches or {}).items():
        saved[name] = getattr(M, name)
        setattr(M, name, fn)
    try:
        return d._lock_try_pass(list(lines))
    finally:
        for name, fn in saved.items():
            setattr(M, name, fn)


def _off(*a, **k):
    return None


def _locks(lines):
    return [s.strip() for s in lines if s.strip().startswith('lock (')]


def _idx(lines):
    st = [s.strip() for s in lines]
    fi = st.index('finally')
    tb = fi - 1
    tri = max(k for k in range(tb - 1, 0, -1)
              if st[k] == '{' and st[k - 1] == 'try') - 1
    ei = next(i for i, s in enumerate(st) if 'Monitor.Enter(' in s) - (tri + 2)
    fb = M._match_brace(st, fi + 1)
    ts = fb + 1
    while ts < len(st) and not st[ts]:
        ts += 1
    d = _dec()
    gap = 0
    while ts < len(st) and M._lock_gap_ok(st[ts]) \
            and d._lock_guard(st, ts) is None and gap < 4:
        gap += 1
        ts += 1
    return st, tri, tb, ei, fb, ts, d._lock_guard(st, ts)[2]


def _classify(lines):
    st, tri, tb, ei, fb, ts, t_end = _idx(lines)
    enter = st[tri + 2 + ei]
    mon = enter.split('Monitor.Enter(', 1)[1].split(', ref ')[0]
    obj = _dec()._lock_resolve(st, mon, True)
    return _dec()._lock_clsinit_head(st, tri, tb, ei, fb, ts, t_end, obj, 0)


# ----------------------------------- 0. control: the real shape is admitted


def test_control_head_admits_and_folds():
    lines = _region()
    assert _classify(lines) == ('obj8', 4)
    assert _locks(_pass(lines)) == ['lock (%s)' % MON]
    assert _locks(_pass(lines, {'_lock_clsinit_head': _off})) == []


# --------------- 1. the t18 blocker: nested-type prefix must now decline


@pytest.mark.game('unitask')
def test_prefix_counterexample_declines(raw_game_decompiler):
    """Guard for A.B, monitor A.B.C.d (a static field of the NESTED type C).

    52055be consumed the A.B cctor guard and emitted `lock (A.B.C.d)`, which
    initializes C instead -- a dropped initializer, not subsumption. The fix
    requires the monitor to be EXACTLY one member of T; this pin asserts the
    decline and proves the new condition is load-bearing by neutering ONLY
    `_lock_clsinit_owner` (the single-member check) and showing the old
    unsound fold returns."""
    il, _ = raw_game_decompiler
    saved = M._lock_sugar
    cap = {}

    def noop(self, lines):
        cap['raw'] = list(lines)
        return lines

    M._lock_sugar = noop
    try:
        m = il.meta.methods[1842]
        Decompiler(Lifter(il)).lift_method(m, il.meta.typedefs[m.declaring])
    finally:
        M._lock_sugar = saved
    raw = cap['raw']
    ce = [s.replace('typeof(System.Random)', 'typeof(A.B)')
           .replace('System.Random.s_globalRandom', 'A.B.C.d') for s in raw]
    st, tri, tb, ei, fb, ts, t_end = _idx(ce)
    assert st[tri + 2] == 'if (!(*(typeof(A.B) + 0xe0) != 0))'
    assert st[tri + 2 + 4] == 'obj4 = A.B.C.d;'
    assert 'A.B.C.d' in st[tri + 2 + ei]
    # with the fix: the guard is NOT droppable, so no fold is emitted
    assert _classify(ce) is None
    out = Decompiler(Lifter(il))._lock_try_pass(list(ce))
    assert _locks(out) == []
    assert any('Monitor.Enter(' in s for s in out)
    assert any('Monitor.Exit(' in s for s in out)
    # the guard lines and the real Enter/Exit survive verbatim in the text
    assert 'if (!(*(typeof(A.B) + 0xe0) != 0))' in out
    assert 'object obj8 = il2cpp_runtime_class_init(typeof(A.B));' in out

    # neuter ONLY the new single-member condition: the old unsound fold returns
    saved_owner = inspect.getattr_static(M, '_lock_clsinit_owner')
    M._lock_clsinit_owner = staticmethod(
        lambda ty, obj: obj.startswith(ty + '.'))
    try:
        assert _classify(ce) == ('obj8', 4)
        unsound = Decompiler(Lifter(il))._lock_try_pass(list(ce))
        assert _locks(unsound) == ['lock (A.B.C.d)']
        assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s
                       for s in unsound)
    finally:
        setattr(M, '_lock_clsinit_owner', saved_owner)


# ------------------------------------- 2. fact (a): exact guard spelling


@pytest.mark.parametrize('guard', (
    'if (!(*(typeof(System.Random) + 0xe0) != hashtable1[text1]))',
    'if (!(*(typeof(System.Random) + 0xe0) == 0))',
    'if (!(*(typeof(System.Random) + 0xe4) != 0))',
    'if (!(*(obj8 + 0xe4) != 0))',
    'if (!(*(obj8 + 0xe0) != 0))',
    'if (!(((byte*)System.Random + 0xe0)[0] != 0))',
    'if (!(*(typeof(System.Random) + 0xe0) != 0)) // trusted',
))
def test_fact_a_noncanonical_guard_declines(guard):
    lines = _region(guard=guard)
    assert _classify(lines) is None, guard
    assert _locks(_pass(lines)) == [], guard


# --------------------------- 3. fact (b): same T in call and monitor owner


def test_fact_b_call_type_mismatch_declines():
    lines = _region(call=CALL % 'System.Text.EncodingHelper')
    assert _classify(lines) is None
    assert _locks(_pass(lines)) == []


def test_fact_b_monitor_not_owned_by_guard_type_declines():
    lines = _region(mon='System.Text.EncodingHelper.UTF8')
    assert _classify(lines) is None
    assert _locks(_pass(lines)) == []


# ---------------------------- 4. fact (c): `outside` set completeness


@pytest.mark.parametrize('where', (
    'above', 'head_before', 'head_after', 'body', 'gap', 'after',
))
def test_fact_c_temp_read_anywhere_outside_declines(where):
    kw = {'above': {'above': ['Use(obj8);']},
          'head_before': {'pre_head': ['Use(obj8);']},
          'head_after': {'post_head': ['Use(obj8);']},
          'body': {'body': ['Use(obj8);']},
          'gap': {'gap': ['Use(obj8);']},
          'after': {'after': ['Use(obj8);']}}[where]
    lines = _region(**kw)
    assert _classify(lines) is None, where
    assert _locks(_pass(lines)) == [], where


def test_fact_c_temp_read_on_the_enter_line_declines():
    """The Enter line itself is the last element of `outside`."""
    lines = _region()
    st, tri, tb, ei, fb, ts, t_end = _idx(lines)
    st[tri + 2 + ei] = 'Use(obj8); ' + st[tri + 2 + ei]
    assert _dec()._lock_clsinit_head(st, tri, tb, ei, fb, ts, t_end,
                                     MON, 0) is None


# ----------------------------- 5. fact (d): the same 0xe0 byte is untouched


def test_fact_d_read_or_write_of_the_same_e0_byte_declines():
    for line in ('object t = *(typeof(System.Random) + 0xe0);',
                 '*(typeof(System.Random) + 0xe0) = 1;'):
        lines = _region(body=[line])
        assert _classify(lines) is None, line
        assert _locks(_pass(lines)) == [], line


def test_fact_d_a_different_types_e0_byte_is_not_evidence():
    lines = _region(body=['object t = *(typeof(Other.T) + 0xe0);'])
    assert _classify(lines) == ('obj8', 4)
    assert _locks(_pass(lines)) == ['lock (%s)' % MON]


def test_fact_d_second_control_head_declines():
    """mi 532's second head guard is not pure glue, so the whole head declines."""
    lines = _region(post_head=[
        'if (!(obj4._readOnlySystemTimeZones != 0))', '{', 'Work();', '}'])
    assert _locks(_pass(lines)) == []
    assert any('Monitor.Enter(' in s for s in _pass(lines))


# -------------------------------- 6. regex noise and temp type


def test_head_regexes_reject_string_and_comment_spellings():
    lines = _region(guard='string g = "%s";' % (GUARD % TY))
    assert _locks(_pass(lines)) == []
    lines = _region(call='string c = "%s";' % (CALL % TY))
    assert _locks(_pass(lines)) == []


def test_a_differently_typed_init_temp_declines():
    lines = _region(call='System.Object obj8 = '
                         'il2cpp_runtime_class_init(typeof(System.Random));')
    assert M._LOCK_CLSINIT_CALL_RX.match(lines[5]) is None
    assert _locks(_pass(lines)) == []


# --------------------------- 7. independent gain/monitor verification


@pytest.mark.game('unitask')
def test_five_gained_monitors_match_the_native_enter_argument(
        raw_game_decompiler):
    """Lift each body with sugar off, quote its OWN Enter argument, and require
    the emitted lock to name exactly that resolved argument."""
    il, _ = raw_game_decompiler
    for mi in (1842, 29208, 5024, 5156, 5157):
        saved = M._lock_sugar
        cap = {}

        def noop(self, lines):
            cap['raw'] = list(lines)
            return lines

        M._lock_sugar = noop
        try:
            m = il.meta.methods[mi]
            Decompiler(Lifter(il)).lift_method(
                m, il.meta.typedefs[m.declaring])
        finally:
            M._lock_sugar = saved
        raw = cap['raw']
        st, tri, tb, ei, fb, ts, t_end = _idx(raw)
        enter = st[tri + 2 + ei]
        native = enter.split('Monitor.Enter(', 1)[1].rsplit(', ref ', 1)[0]
        obj = _dec()._lock_resolve(st, native, True)
        assert native == obj, (mi, native, obj)
        out = Decompiler(Lifter(il))._lock_try_pass(list(raw))
        locks = _locks(out)
        assert locks == ['lock (%s)' % obj], (mi, obj, locks)
        assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s
                       for s in out), mi
