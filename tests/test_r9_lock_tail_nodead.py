"""Round 9 (t1): the clause-tail D3b no-surviving-mention admission.

Round 8's `_lock_tail_dead` refused a clause copy whose token had NO surviving
mention (the inner `for ... else: return False`). That refusal is an
OVER-DECLINE, and this file pins the proof that removes it.

THE PROOF (what the fold deletes, and why nothing can read it)
-------------------------------------------------------------
A tail statement `T t = rhs;` is pure glue that DECLARES `t` inside the
finally's guard arm (D1). The fold keeps exactly four texts and writes one
more: `above = st[:tri]`, the protected `body`, `post = st[fb+1:ts] +
st[t_end+1:]`, and the emitted `lock (obj)` line.

  * D2 already proves no mention of `t` in `above` or `body`.
  * The new D3b arm proves no mention of `t` in `post` (the text after the
    clause that the fold keeps verbatim).
  * The emitted line cannot read `t`: `obj` is either a member/mixed
    expression (not a bare token, hence not `t`) or a bare token that
    `_lock_monitor_proved` required to be DEFINED at depth 0 above the try --
    which is a mention in `above` and would already have failed D2.

The mention regex `(?<![\\w.])t(?![\\w])` is a SUPERSET of genuine reads of
the local `t`: every read spells `t` as a standalone identifier (followed by
`.`, `[`, `(`, an operator or `;`), which it matches. It also matches string
and comment spellings -- a false mention, hence an extra DECLINE, never an
unsound admit -- and it deliberately misses `x.t`, where `t` is a MEMBER name,
not the local. So "no mention anywhere in kept text" implies "no read of `t`",
and dropping a pure declaration that nothing reads cannot change a value or an
effect. D1, D2, D3a and the all-or-decline contract are untouched.

MEASURED (census_lock_tail.py, HEAD c14786f, PYTHONHASHSEED=0, one run,
`--fixtures unitask survivors-roguelike-kit`): D3b has POPULATION ZERO on both
fixtures. unitask 360 Enter-caller candidates, 25 decisions
{D1=4, D2=0, D3a=0, D3b=0, OK=21}, A/B folds 14->14; survivors 961 candidates,
76 decisions {D1=11, D2=3, D3a=0, D3b=0, OK=62}, folds 127->127; changed=0,
gained=0, lost=0, crashes=0/0 in both arms. The backlog's "16 bodies blocked
today" was NOT a D3b count: those 16 unitask bodies are admitted by the clause
tail and refused by a LATER head gate.

Because there is no corpus witness, every firing pin below INDUCES the D3b
shape on the REAL lifted text of unitask mi 6837
(RuntimeResourceSet.ResolveResourceLocator, an `OK` body), and says so. Two
inductions are used: (A) delete the join re-declaration lines (and the later
lines that read those same tokens) from the fold's kept text; (B) rename only
the two clause-copy declarations to fresh token names that no kept line
mentions. The try/finally, guard, head, Enter, protected body and monitor are
byte-identical to the lifted fixture in both. Each pin also fails if the new
branch is reverted to `return False` (the `_PRE_R9_TAIL_DEAD` arm).
"""
import re

import pytest

from il2cpp import Decompiler
import il2cpp.dec.highlevel as HL

M = HL._HighLevelMixin

MI = 6837
ENTER = 'System.Threading.Monitor.Enter(this.Reader, ref flag1);'
MONITOR = 'this.Reader'
TAIL_DECLS = (
    'string obj17 = obj3;',
    'object obj18 = flag1;',
    'object obj19 = obj6;',
    'System.Resources.ResourceLocator obj20 = obj4;',
)
TAIL_TOKENS = ('obj17', 'obj18', 'obj19', 'obj20')
FRESH_DECLS = (
    'string obj97 = obj3;',
    'object obj98 = flag1;',
    'object obj99 = obj6;',
    'System.Resources.ResourceLocator obj100 = obj4;',
)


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
    """(st, tri, tb, ei, fb, ts, t_end) exactly as `_lock_try_once` finds.

    The `ts` walk must mirror the production gap scan: a pure statement
    inserted between the finally and the twin becomes part of the kept text,
    and only the twin guard's own index is the fold's `t_end`.
    """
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
    t_end = twin[2]
    return st, tri, tb, ei, fb, ts, t_end


def _admits(lines, d=None, enter=ENTER):
    """The production predicate on the region's own indices and real tail."""
    st, tri, tb, ei, fb, ts, t_end = _idx(lines, enter)
    g = _dec()._lock_guard(st, st.index('finally') + 2)
    assert g is not None and g[3], g
    return (d or _dec())._lock_tail_dead(st, tri, tri + 3 + ei, tb, g[3],
                                         fb, ts, t_end)


def _real_region(raw_game_decompiler):
    """The pass INPUT of unitask mi 6837: lift with `_lock_sugar` neutralised.

    The whole try/finally is the decompiler's real output for a
    `__CxxFrameHandler4` region, not a hand-written stand-in.
    """
    il, dec = raw_game_decompiler
    saved = M._lock_sugar
    cap = {}

    def noop(self, lines):
        cap['raw'] = list(lines)
        return lines

    M._lock_sugar = noop
    try:
        m = il.meta.methods[MI]
        dec.lift_method(m, il.meta.typedefs[m.declaring])
    finally:
        M._lock_sugar = saved
    raw = cap['raw']
    assert [s.strip() for s in raw].count(ENTER) == 1
    assert [s.strip() for s in raw if s.strip() in TAIL_DECLS] \
        == list(TAIL_DECLS) * 2
    return raw


def _join_rx(tokens=TAIL_TOKENS):
    return re.compile(r'(?<![\w.])(?:%s)(?![\w])'
                      % '|'.join(re.escape(t) for t in tokens))


def _induction_drop_join(raw):
    """INDUCTION A: delete the join re-declaration of every clause-copy token
    and every later kept line that mentions it. Induced, not a corpus witness.
    The try/finally, guard, head, Enter and body are byte-identical to `raw`.
    """
    st, tri, tb, ei, fb, ts, t_end = _idx(raw)
    rx = _join_rx()
    out = list(raw[:fb + 1])                       # through the finally's `}`
    out += [raw[k] for k in range(fb + 1, t_end + 1)
            if not rx.search(raw[k])]              # gap + twin, if they mention
    out += [raw[k] for k in range(t_end + 1, len(raw))
            if not rx.search(raw[k])]              # join decls + their readers
    return out


def _induction_rename_tail(raw):
    """INDUCTION B: rename ONLY the two clause-copy declarations to fresh
    tokens that no kept line mentions. Every other line stays byte-identical.
    """
    back = dict(zip(TAIL_DECLS, FRESH_DECLS))
    out = []
    for s in raw:
        t = s.strip()
        if t in back:
            lead = s[:len(s) - len(s.lstrip())]
            out.append(lead + back[t])
        else:
            out.append(s)
    return out


def _insert_after_enter(lines, text):
    st, tri, tb, ei, fb, ts, t_end = _idx(lines)
    i = next(i for i, s in enumerate(lines) if s.strip() == ENTER)
    return lines[:i + 1] + [text] + lines[i + 1:]


def _insert_after_finally(lines, text):
    st, tri, tb, ei, fb, ts, t_end = _idx(lines)
    return lines[:fb + 1] + [text] + lines[fb + 1:]


def _insert_above(lines, text):
    return [text] + list(lines)


def _PRE_R9_TAIL_DEAD(self, st, tri, body_lo, body_hi, tail, fb, ts, t_end):
    """The exact pre-round-9 predicate (D3b is `return False`), used ONLY as
    the fail-if-reverted A/B arm, never as the pin's production path."""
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


# --------------------------------------------- 1. the branch FIRES on real text


@pytest.mark.game('unitask')
def test_d3b_fires_and_folds_on_real_region_drop_join(raw_game_decompiler):
    """INDUCTION A: D3b is reached, the fold fires, and the emitted lock names
    the Enter's own monitor. Reverting the branch to `return False` makes the
    predicate decline and the fold vanish (the A/B half)."""
    raw = _real_region(raw_game_decompiler)
    induced = _induction_drop_join(raw)
    # (a) the branch is reached: the live predicate admits, the reverted one
    # does not, on the SAME real region.
    assert _admits(induced) is True
    assert _admits(induced, _dec_for_pre()) is False
    # (b) the full pass fires through `_lock_try_fold`.
    out = _pass(induced)
    assert _locks(out) == ['lock (%s)' % MONITOR], out
    assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s for s in out)
    assert not any(_join_rx().search(s) for s in out), out
    # (c) the emitted monitor is the native Enter's argument, quoted from the
    # pass input lifted off the binary.
    assert [s.strip() for s in induced].count(ENTER) == 1
    assert _locks(out)[0] == 'lock (%s)' % ENTER.split('Enter(')[1].split(
        ', ref ')[0]
    # revert receipt at unit level: no fold, byte-identical to pre-change path
    old = _pass(induced, {'_lock_tail_dead': _PRE_R9_TAIL_DEAD})
    assert _locks(old) == [], old
    assert any(ENTER in s for s in old)


def _dec_for_pre():
    """A decompiler whose `_lock_tail_dead` is the pre-change predicate."""
    d = _dec()
    d._lock_tail_dead = _PRE_R9_TAIL_DEAD.__get__(d, Decompiler)
    return d


@pytest.mark.game('unitask')
def test_d3b_fires_on_rename_induction_too(raw_game_decompiler):
    """INDUCTION B: with every original line intact, renaming only the two
    clause-copy declarations makes D3b fire and the fold appear. Revert it and
    the region keeps its Enter/Exit."""
    raw = _real_region(raw_game_decompiler)
    induced = _induction_rename_tail(raw)
    assert _admits(induced) is True
    assert _admits(induced, _dec_for_pre()) is False
    out = _pass(induced)
    assert _locks(out) == ['lock (%s)' % MONITOR], out
    assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s for s in out)
    assert not any(_join_rx(('obj97', 'obj98', 'obj99', 'obj100')).search(s)
                   for s in out)
    assert _locks(_pass(induced, {'_lock_tail_dead': _PRE_R9_TAIL_DEAD})) == []


# ------------------------------------- 2. the mention-based hazard list survives


@pytest.mark.game('unitask')
def test_a_read_after_the_clause_still_declines(raw_game_decompiler):
    base = _induction_drop_join(_real_region(raw_game_decompiler))
    assert _locks(_pass(base)) == ['lock (%s)' % MONITOR]  # fail-if-reverted
    hazard = _insert_after_finally(base, 'Use(obj17);')
    assert _admits(hazard) is False
    out = _pass(hazard)
    assert _locks(out) == []
    assert any(ENTER in s for s in out)


@pytest.mark.game('unitask')
def test_a_mention_above_the_try_still_declines(raw_game_decompiler):
    base = _induction_drop_join(_real_region(raw_game_decompiler))
    assert _locks(_pass(base)) == ['lock (%s)' % MONITOR]
    hazard = _insert_above(base, 'Use(obj17);')
    assert _admits(hazard) is False
    assert _locks(_pass(hazard)) == []


@pytest.mark.game('unitask')
def test_a_mention_in_the_protected_body_still_declines(raw_game_decompiler):
    base = _induction_drop_join(_real_region(raw_game_decompiler))
    assert _locks(_pass(base)) == ['lock (%s)' % MONITOR]
    hazard = _insert_after_enter(base, 'Use(obj17);')
    assert _admits(hazard) is False
    assert _locks(_pass(hazard)) == []


@pytest.mark.game('unitask')
def test_a_member_access_and_a_string_literal_still_decline(raw_game_decompiler):
    """Spellings that name the token as a READ, or that the regex sees by
    over-approximation (a literal), both keep the whole clause."""
    base = _induction_drop_join(_real_region(raw_game_decompiler))
    assert _locks(_pass(base)) == ['lock (%s)' % MONITOR]
    for hazard in ('obj17.Field = 1;', 'Use("obj17");'):
        lines = _insert_after_finally(base, hazard)
        assert _join_rx().search(hazard) is not None  # the regex sees it
        assert _admits(lines) is False, hazard
        assert _locks(_pass(lines)) == [], hazard


@pytest.mark.game('unitask')
def test_a_member_NAME_is_not_a_read_and_does_not_block(raw_game_decompiler):
    """`x.obj17` reads a MEMBER named obj17, not the local the tail declared:
    the negative lookbehind deliberately misses it, and admitting it is sound.
    This is the only spelling the regex cannot see; it is not a read."""
    base = _induction_drop_join(_real_region(raw_game_decompiler))
    lines = _insert_after_finally(base, 'x.obj17 = 1;')
    assert _join_rx().search('x.obj17 = 1;') is None
    assert _admits(lines) is True
    assert _locks(_pass(lines)) == ['lock (%s)' % MONITOR]


@pytest.mark.game('unitask')
def test_a_bare_write_tail_statement_still_declines(raw_game_decompiler):
    """D1: a write without a declaration leaves a token the fold does not
    re-declare (the F2 / CS0103 hazard)."""
    raw = _real_region(raw_game_decompiler)
    induced = _induction_drop_join(raw)
    assert _locks(_pass(induced)) == ['lock (%s)' % MONITOR]
    bare = ['obj17 = obj3;' if s.strip() == TAIL_DECLS[0] else s
            for s in induced]
    assert bare != induced
    assert _admits(bare) is False
    assert _locks(_pass(bare)) == []


@pytest.mark.game('unitask')
def test_empty_kept_text_is_still_gated_by_above_and_body(raw_game_decompiler):
    """With `post` literally empty, D3b fires only when above AND body are
    clean: a mention in either still declines the whole clause."""
    raw = _real_region(raw_game_decompiler)
    st, tri, tb, ei, fb, ts, t_end = _idx(raw)
    post_real = st[fb + 1:ts] + st[t_end + 1:]
    assert post_real and _join_rx().search(' '.join(post_real))  # a real post
    empty = raw[:t_end + 1]                 # no join decls, no readers at all
    e_st = [s.strip() for s in empty]
    assert e_st[:t_end + 1] == st[:t_end + 1]   # untouched through the twin
    assert _admits(empty) is True
    assert _locks(_pass(empty)) == ['lock (%s)' % MONITOR]
    assert _admits(_insert_above(empty, 'Use(obj17);')) is False
    assert _admits(_insert_after_enter(empty, 'Use(obj17);')) is False
    assert _locks(_pass(_insert_above(empty, 'Use(obj17);'))) == []
    assert _locks(_pass(_insert_after_enter(empty, 'Use(obj17);'))) == []


# ------------------------- 3. the untouched D1/D2/D3a regression floor (fast)


def test_d3a_first_mention_a_read_still_declines_on_template():
    """A non-declaring first surviving mention is D3a, not D3b."""
    PRE = ['object obj1 = obj2;', 'try', '{']
    HEAD = ['object obj5 = this.syncLock;', 'bool flag1 = false;',
            'object obj7 = &flag1;']
    ENT = 'System.Threading.Monitor.Enter(this.syncLock, ref flag1);'
    fin = ['}', 'finally', '{', 'if (!flag1)', '{',
           'string obj17 = obj3;', '}', 'else', '{',
           'System.Threading.Monitor.Exit(obj5);',
           'string obj17 = obj3;', '}', '}']
    twin = ['if (!(!flag1))', '{',
            'System.Threading.Monitor.Exit(this.syncLock);', '}']
    base = PRE + HEAD + [ENT, 'Work();'] + fin + twin + ['Use("obj17");']
    # the string literal is a mention the regex sees before any declaration
    assert _admits(base, enter=ENT) is False
    assert _locks(_pass(base)) == []


TEMPLATE_ENTER = 'System.Threading.Monitor.Enter(this.syncLock, ref flag1);'


def _template_region(tail, post):
    """The r8 production-shaped template, with one real clause tail (`tail`
    appended to BOTH guard arms) and the text the fold keeps after it."""
    PRE = ['object obj1 = obj2;', 'object obj3 = obj4;', 'try', '{']
    HEAD = ['object obj5 = this.syncLock;', 'bool flag1 = false;',
            'int num2 = 0;', 'object obj7 = &flag1;', 'object obj8 = &obj5;']
    ENT = TEMPLATE_ENTER
    fin = ['}', 'finally', '{', 'if (!flag1)', '{'] + list(tail) \
        + ['}', 'else', '{', 'System.Threading.Monitor.Exit(obj5);'] \
        + list(tail) + ['}', '}']
    twin = ['if (!(!flag1))', '{',
            'System.Threading.Monitor.Exit(this.syncLock);', '}']
    return PRE + HEAD + [ENT, 'object obj9 = sub_x();', 'Work();'] \
        + fin + twin + list(post)


def test_a_mixed_d3a_and_d3b_clause_admits():
    """The two r8 assertions that encoded the old decline, restated as the new
    proof: obj17's first post mention is its re-declaration (D3a) while obj18
    has NO post mention (D3b). Both copies are dead, so the whole clause folds.
    Fail-if-reverted: with `_PRE_R9_TAIL_DEAD` the predicate declines."""
    lines = _template_region(['string obj17 = obj3;',
                              'object obj18 = flag1;'],
                             ['string obj17 = key;'])
    assert _admits(lines, enter=TEMPLATE_ENTER) is True
    assert _locks(_pass(lines)) == ['lock (this.syncLock)']
    old = _pass(lines, {'_lock_tail_dead': _PRE_R9_TAIL_DEAD})
    assert _locks(old) == []
    assert any('Monitor.Enter(' in s for s in old)


def test_one_unproved_copy_still_keeps_the_whole_clause():
    """All-or-decline survives: obj17 is proved by D3b but obj18's first post
    mention is a READ, so D3a refuses the whole clause byte-identically."""
    lines = _template_region(['string obj17 = obj3;',
                              'object obj18 = flag1;'],
                             ['Use(obj18);', 'string obj17 = key;'])
    assert _admits(lines, enter=TEMPLATE_ENTER) is False
    out = _pass(lines)
    assert _locks(out) == []
    assert any('Monitor.Enter(' in s for s in out)


# --------------------------------- 4. the no-twin deletion must be observation-free


def test_d3b_refuses_an_observing_rhs():
    """D1 alone is NOT enough when the only copy is deleted: `a[i]`, `a / b`
    and `obj.Field` pass `_lock_pure_stmt` (no `(`, `new`, `throw`, `++`,
    `--`) but can throw. With no join twin to re-do the read, the fold must
    keep the whole clause. Fail-if-reverted: the bare-RHS control admits."""
    control = 'object obj17 = obj3;'
    ctrl_lines = _template_region([control], [])
    assert M._lock_pure_stmt(control) == 'obj17'
    assert _admits(ctrl_lines, enter=TEMPLATE_ENTER) is True
    assert _locks(_pass(ctrl_lines)) == ['lock (this.syncLock)']
    for rhs in ('arr[num1]', 'num1 / num2', 'obj3.Field', '-num1', '!flag1'):
        stmt = 'object obj17 = %s;' % rhs
        assert M._lock_pure_stmt(stmt) == 'obj17', stmt  # D1 still accepts
        assert M._lock_declares(stmt, 'obj17'), stmt
        lines = _template_region([stmt], [])
        assert M._lock_obs_free_rhs(stmt) is False, stmt
        assert _admits(lines, enter=TEMPLATE_ENTER) is False, stmt
        out = _pass(lines)
        assert _locks(out) == [], (stmt, out)
        assert any('Monitor.Enter(' in s for s in out), stmt
    # a cast/call is already refused one gate earlier, by D1's `_RX_18`
    assert M._lock_pure_stmt('object obj17 = (object)obj3;') is None
    assert M._lock_pure_stmt('object obj17 = sub_1801234();') is None


def test_d3b_admits_only_bare_identifiers_and_literals():
    """The positive half of the same predicate: the compiler's phi copies are
    bare locals/`this` or literals, none of which can throw when deleted."""
    for stmt in ('object obj17 = obj3;', 'object obj17 = this;',
                 'object obj17 = null;', 'int num3 = 0;', 'bool flag9 = true;',
                 'object obj17;'):
        assert M._lock_obs_free_rhs(stmt) is True, stmt
        lines = _template_region([stmt], [])
        assert _admits(lines, enter=TEMPLATE_ENTER) is True, stmt
        assert _locks(_pass(lines)) == ['lock (this.syncLock)'], stmt

