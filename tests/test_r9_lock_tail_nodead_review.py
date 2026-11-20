"""Round 9 (t8) adversarial review of the D3b no-twin tail admission.

Written by the reviewer, independent of the implementer's pins. The t7 change
is behaviour-neutral on both fixtures, so output counts cannot validate it;
these tests attack the PROOF:

  * the deleted clause copy is the ONLY copy, so its RHS must be observation
    free (an index, a division or a member dereference can throw);
  * every spelling of the deleted token that a kept line could read must be
    seen by the mention gate, or proved not to be a read of that local;
  * an empty `post` must still be gated by `above` and `body`, and a second
    try region must not lend evidence to the first;
  * the emitted `lock (...)` must name the argument the native Enter passed,
    measured here from the real lifted mi-6837 body, not quoted from a pin.

Every region below is the round-8 production EH/guard/Enter template (the
shape the structurer actually emits), not a stub that hard-codes the answer.
"""
import re

import pytest

from il2cpp import Decompiler
import il2cpp.dec.highlevel as HL

M = HL._HighLevelMixin

PRE = ['object obj1 = obj2;', 'object obj3 = obj4;', 'try', '{']
HEAD = ['object obj5 = this.syncLock;', 'bool flag1 = false;', 'int num2 = 0;',
        'object obj7 = &flag1;', 'object obj8 = &obj5;']
ENTER = 'System.Threading.Monitor.Enter(this.syncLock, ref flag1);'
EXIT_CAP = 'System.Threading.Monitor.Exit(obj5);'
EXIT_ARG = 'System.Threading.Monitor.Exit(this.syncLock);'


def _region(tail=(), post=(), above=(), body=(), enter=ENTER, head=None):
    """The real try/finally shape: `tail` is appended to BOTH guard arms."""
    head = list(HEAD if head is None else head)
    fin = ['}', 'finally', '{', 'if (!flag1)', '{']
    fin += list(tail)
    fin += ['}', 'else', '{', EXIT_CAP]
    fin += list(tail)
    fin += ['}', '}']
    twin = ['if (!(!flag1))', '{', EXIT_ARG, '}']
    body = list(body) or ['object obj9 = sub_x();', 'Work();']
    return (list(above) + PRE + head + [enter] + body + fin + twin
            + list(post))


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


def _locks(lines):
    return [s.strip() for s in lines if s.strip().startswith('lock (')]


def _idx(lines, enter=ENTER):
    st = [s.strip() for s in lines]
    fi = st.index('finally')
    tb = fi - 1
    tri = None
    for k in range(tb - 1, 0, -1):
        if st[k] == '{' and st[k - 1] == 'try':
            tri = k - 1
            break
    assert tri is not None
    ei = st.index(enter, tri) - (tri + 2)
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
    twin = d._lock_guard(st, ts)
    assert twin is not None, st[ts:ts + 4]
    return st, tri, tb, ei, fb, ts, twin[2]


def _admits(lines, enter=ENTER, d=None):
    st, tri, tb, ei, fb, ts, t_end = _idx(lines, enter)
    g = _dec()._lock_guard(st, st.index('finally') + 2)
    assert g is not None and g[3], g
    return (d or _dec())._lock_tail_dead(st, tri, tri + 3 + ei, tb, g[3],
                                         fb, ts, t_end)


def _PRE_R9(self, st, tri, body_lo, body_hi, tail, fb, ts, t_end):
    """The exact pre-change predicate (D3b declines); revert control only."""
    above = st[:tri]
    body = st[body_lo:body_hi]
    post = st[fb + 1:ts] + st[t_end + 1:]
    for s in tail:
        t = self._lock_pure_stmt(s)
        if t is None or not self._lock_declares(s, t):
            return False
        rx = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(t))
        if any(rx.search(x) for x in above) \
                or any(rx.search(x) for x in body):
            return False
        for x in post:
            if not rx.search(x):
                continue
            if not self._lock_declares(x, t):
                return False
            break
        else:
            return False
    return True


# ------------------------------------------- 1. the observation-free RHS fact


def test_implemented_predicate_is_bare_identifier_or_literal_only():
    """Pin the predicate by observation: which RHS spellings it admits."""
    admit = ('obj3', 'this', 'flag1', 'key2', '@obj3',
             'null', 'true', 'false', 'default', '0', '0x10', '-3',
             '2.5f', '1L')
    decline = ('arr[num1]', 'num1 / num2', 'obj3.Field', 'obj3.Field.Depth',
               '-num1', '!flag1', 'obj3 as Thing', 'a == b', 'num1 % num2',
               'obj3.Length', 'arr[num1 + 1]', 'obj3 ?? obj4')
    for rhs in admit:
        assert M._lock_obs_free_rhs('object t = %s;' % rhs) is True, rhs
    for rhs in decline:
        assert M._lock_obs_free_rhs('object t = %s;' % rhs) is False, rhs


def test_an_observing_rhs_declines_and_the_gate_is_load_bearing():
    """`a[i]`, `a / b`, `a.Field` pass D1 but can throw. D3b must refuse;
    neutering the new gate produces a fold that DELETES the native read."""
    for rhs in ('arr[num1]', 'num1 / num2', 'obj3.Field'):
        stmt = 'object obj17 = %s;' % rhs
        lines = _region(tail=[stmt], post=[])
        assert M._lock_pure_stmt(stmt) == 'obj17', rhs     # D1 still admits
        assert M._lock_declares(stmt, 'obj17'), rhs
        assert M._lock_obs_free_rhs(stmt) is False, rhs
        out = _pass(lines)
        assert _admits(lines) is False, rhs
        assert _locks(out) == [], rhs
        assert stmt in [s.strip() for s in out], rhs      # nothing deleted
        wrong = _pass(lines,
                      {'_lock_obs_free_rhs': classmethod(lambda cls, s: True)})
        assert _locks(wrong) == ['lock (this.syncLock)'], (rhs, wrong)
        assert stmt not in [s.strip() for s in wrong], rhs  # wrong deletion


def test_a_call_or_a_cast_is_refused_one_gate_earlier():
    for stmt in ('object obj17 = sub_1801234();',
                 'object obj17 = (object)obj3;'):
        assert M._lock_pure_stmt(stmt) is None, stmt
        lines = _region(tail=[stmt], post=[])
        assert _admits(lines) is False
        assert _locks(_pass(lines)) == []


def test_bare_identifier_and_literal_rhs_admit_and_fold():
    for stmt in ('object obj17 = obj3;', 'object obj17 = this;',
                 'int num3 = 0;', 'bool flag9 = true;', 'object obj17;'):
        lines = _region(tail=[stmt], post=[])
        assert M._lock_obs_free_rhs(stmt) is True, stmt
        assert _admits(lines) is True, stmt
        assert _locks(_pass(lines)) == ['lock (this.syncLock)'], stmt
        assert _locks(_pass(lines, {'_lock_tail_dead': _PRE_R9})) == [], stmt


# ----------------------------------------------------- 2. scoping / spellings


def test_same_spelling_above_in_body_and_after_the_clause_all_decline():
    stmt = 'string obj17 = obj3;'
    for where in ('above', 'body', 'post'):
        lines = _region(tail=[stmt], **{where: ['Use(obj17);']})
        assert _admits(lines) is False, where
        assert _locks(_pass(lines)) == [], where
    # a field/parameter spelling is still a spelling the gate must see
    for where in ('above', 'post'):
        lines = _region(tail=[stmt], **{where: ['obj17 = 1;']})
        assert _admits(lines) is False, where
        assert _locks(_pass(lines)) == [], where


def test_a_string_literal_spelling_declines_by_over_approximation():
    lines = _region(tail=['string obj17 = obj3;'], post=['Use("obj17");'])
    assert _admits(lines) is False
    assert _locks(_pass(lines)) == []


def test_longer_identifier_and_member_name_are_not_reads_of_the_local():
    tail = ['string obj17 = obj3;']
    for post in ('Use(obj17x);', 'Use(_obj17);', 'x.obj17 = 1;'):
        lines = _region(tail=tail, post=[post])
        assert _admits(lines) is True, post
        assert _locks(_pass(lines)) == ['lock (this.syncLock)'], post
    # the token as the RECEIVER is a read of the local and must still decline
    for post in ('obj17.Field = 1;', 'obj17[0] = 1;', 'obj17.Do();'):
        lines = _region(tail=tail, post=[post])
        assert _admits(lines) is False, post
        assert _locks(_pass(lines)) == [], post


# ----------------------------- 3. empty kept text and multiple try regions


def test_empty_post_is_still_gated_by_above_and_body():
    tail = ['string obj17 = obj3;']
    base = _region(tail=tail, post=[])
    assert _admits(base) is True
    assert _locks(_pass(base)) == ['lock (this.syncLock)']
    for where in ('above', 'body'):
        lines = _region(tail=tail, post=[], **{where: ['Use(obj17);']})
        assert _admits(lines) is False, where
        assert _locks(_pass(lines)) == [], where


def test_two_sequential_regions_do_not_borrow_evidence():
    tail1 = ['string obj17 = obj3;']
    tail2 = ['string obj18 = obj3;']
    clean_second = _region(tail=tail2, post=['string obj18 = key;'])
    first = _region(tail=tail1, post=clean_second)
    assert _admits(first) is True
    # a later mention of the FIRST token blocks it even when the later region
    # never declared that token: the decision uses this region's own window
    dirty_second = _region(tail=tail2,
                           post=['Use(obj17);', 'string obj18 = key;'])
    first_dirty = _region(tail=tail1, post=dirty_second)
    assert _admits(first_dirty) is False
    assert _locks(_pass(first_dirty)) == []


def test_a_nested_clauses_mention_is_body_evidence_for_the_outer_tail():
    """With an inner try/finally inside the outer protected body, a mention
    of the outer tail token inside the nested region is a BODY mention (D2),
    not evidence the outer can admit on."""
    inner = _region(tail=['string obj18 = obj3;'],
                    post=['string obj18 = key;'],
                    body=['Use(obj17);', 'Work();'])
    lines = _region(tail=['string obj17 = obj3;'], post=[], body=inner)
    st = [s.strip() for s in lines]
    fi_outer = max(k for k, s in enumerate(st) if s == 'finally')
    fb = M._match_brace(st, fi_outer + 1)
    tb = fi_outer - 1
    tri = min(k for k in range(tb) if st[k] == 'try')
    ent = 'System.Threading.Monitor.Enter(this.syncLock, ref flag1);'
    ei = next(k for k in range(tri, tb) if st[k] == ent) - (tri + 2)
    d = _dec()
    gfin = d._lock_guard(st, fi_outer + 2)
    assert gfin is not None and gfin[3], gfin
    ts = fb + 1
    while not st[ts]:
        ts += 1
    g = d._lock_guard(st, ts)
    assert g is not None
    assert d._lock_tail_dead(st, tri, tri + 3 + ei, tb, gfin[3],
                             fb, ts, g[2]) is False


# --------------------------- 4. mi 6837: the native Monitor.Enter argument


@pytest.mark.game('unitask')
def test_mi6837_emitted_lock_matches_the_native_enter_argument(
        raw_game_decompiler):
    """Lift the real body with lock sugar off, quote its own Enter argument,
    induce D3b, and require the emitted lock to name exactly that argument."""
    il, dec = raw_game_decompiler
    saved = M._lock_sugar
    cap = {}

    def noop(self, lines):
        cap['raw'] = list(lines)
        return lines

    M._lock_sugar = noop
    try:
        m = il.meta.methods[6837]
        dec.lift_method(m, il.meta.typedefs[m.declaring])
    finally:
        M._lock_sugar = saved
    raw = cap['raw']
    ent = [s.strip() for s in raw if 'Monitor.Enter(' in s]
    assert len(ent) == 1, ent
    native = ent[0].split('Monitor.Enter(', 1)[1].rsplit(', ref ', 1)[0].strip()
    # measured shape, not quoted: a member expression, not a bare local,
    # literal or call
    assert native and '(' not in native and '[' not in native and '.' in native

    st, tri, tb, ei, fb, ts, t_end = _idx(raw, ent[0])
    tail = _dec()._lock_guard(st, st.index('finally') + 2)[3]
    toks = [_dec()._lock_pure_stmt(s) for s in tail]
    assert tail and all(toks), tail
    rx = re.compile(r'(?<![\w.])(?:%s)(?![\w])'
                    % '|'.join(re.escape(t) for t in toks))
    # induction: delete the join declarations and every later line that reads
    # those exact tokens; try/finally, guard, head, Enter and body are intact
    induced = list(raw[:fb + 1])
    induced += [raw[k] for k in range(fb + 1, len(raw))
                if not rx.search(raw[k])]
    assert _admits(induced, ent[0]) is True
    assert _admits(induced, ent[0], _dec_for_pre()) is False
    out = _pass(induced)
    assert _locks(out) == ['lock (%s)' % native], (_locks(out), native)
    assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s for s in out)
    old = _pass(induced, {'_lock_tail_dead': _PRE_R9})
    assert _locks(old) == []
    assert any(ent[0] in s for s in old)


def _dec_for_pre():
    d = _dec()
    d._lock_tail_dead = _PRE_R9.__get__(d, Decompiler)
    return d
