"""Round 9 (t23): the no-twin single-release lock region.

`_lock_try_once` used to `continue` when no inlined twin followed the finally,
so a compiler-generated `try { Enter } finally { Exit }` with no second release
stayed in the output. This file pins the minimal admission: every fact the pass
already gathers before the twin search is proved, then the SAME `_lock_try_fold`
is called with `t_end = ts - 1` -- a no-op twin boundary, because with no twin
there is nothing to drop and the finally's Exit is the only release the native
code performs.

`t_end = ts - 1` is mechanical but LOAD-BEARING: `_lock_try_fold` keeps
`lines[fb+1:ts]` (the bookkeeping gap) and `lines[t_end+1:]`. With `ts - 1` the
second slice is `lines[ts:]`, i.e. every remaining line. With `ts` instead,
line `ts` is silently deleted -- on the real mi 4891 body that line is the
method's `return;` (measured, pinned below).

CENSUS (current HEAD 7e670996, highlevel sha256 161df0aa..., one fixed-seed
run, `PYTHONHASHSEED=0 python %TEMP%\\r23_shape_a_census.py`): unitask 360
callers -> 30 no-twin members, folds 35 -> 35 (0 gained). survivors 961
callers -> 76 no-twin members, folds 127 -> 133 (6 gained, 0 lost). The six
are the prototype's six; no body-by-body difference at this tree.

No strict xfail is used: each pin's revert arm neuters only the no-twin
admission (a fold wrapper that refuses calls whose `t_end + 1 == ts`).
"""
import inspect

import pytest

from il2cpp import Decompiler, Lifter
import il2cpp.dec.highlevel as HL

M = HL._HighLevelMixin
SURV = 'survivors-roguelike-kit'
GAINS = (4891, 37298, 39759, 40606, 41458, 62179)
MONITORS = {
    4891: 'this',
    37298: 'this.locker',
    39759: 'this.lockCookie',
    40606: 'this._syncObject',
    41458: 'this',
    62179: 'index',
}


def _dec(il):
    return Decompiler(Lifter(il))


def _real_region(il, mi):
    """The pass INPUT of a real fixture body, with `_lock_sugar` neutralised."""
    saved = M._lock_sugar
    cap = {}

    def noop(self, lines, cap=cap):
        cap['raw'] = list(lines)
        return lines

    M._lock_sugar = noop
    try:
        m = il.meta.methods[mi]
        _dec(il).lift_method(m, il.meta.typedefs[m.declaring])
    finally:
        M._lock_sugar = saved
    return cap['raw']


def _idx(lines):
    """The no-twin region's (tri, tb, ei, fb, ts) at the fold call."""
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
    return st, tri, tb, ei, fb, ts


def _monitor(lines):
    st = [s.strip() for s in lines]
    ent = [s for s in st if 'Monitor.Enter(' in s][0]
    mon = ent.split('Monitor.Enter(')[1].split(', ref ')[0]
    return Decompiler.__new__(Decompiler)._lock_resolve(st, mon, True)


def _locks(lines):
    return [s.strip() for s in lines if s.strip().startswith('lock (')]


def _pass(il, lines, fold_patch=None):
    saved = M._lock_try_fold
    if fold_patch is not None:
        M._lock_try_fold = fold_patch(saved)
    try:
        return _dec(il)._lock_try_pass(list(lines))
    finally:
        M._lock_try_fold = saved


def _no_twin_only(orig):
    """Revert arm: refuse exactly the no-twin fold calls, leave twins alone."""
    def f(self, lines, st, tri, tb, ei, fb, ts, t_end, tail):
        if t_end + 1 == ts:            # the no-twin boundary
            return None
        return orig(self, lines, st, tri, tb, ei, fb, ts, t_end, tail)
    return f


def _shift_t_end(orig):
    """Off-by-one mechanical control: t_end = ts instead of ts - 1."""
    def f(self, lines, st, tri, tb, ei, fb, ts, t_end, tail):
        if t_end + 1 == ts:
            return orig(self, lines, st, tri, tb, ei, fb, ts, ts, tail)
        return orig(self, lines, st, tri, tb, ei, fb, ts, t_end, tail)
    return f


def _template(guard='if (!flag1)', enters=None, body=(), extra_head=()):
    """A compiler-shaped try/Enter/finally/Exit with NO trailing twin."""
    enters = list(enters or [
        'System.Threading.Monitor.Enter(this.locker, ref flag1);'])
    # the compiler's head glue lives INSIDE the try, before the Enter, just
    # as the lifter emits it -- the flag-address gate reads exactly that slice
    return ['try', '{'] + list(extra_head) + [
        'object obj1 = this.locker;',
        'bool flag1 = false;',
        'int num1 = 0;',
        'object obj2 = &flag1;'] + enters + ['this.Work();'] \
        + list(body) + [
        '}', 'finally', '{', guard, '{', '}', 'else', '{',
        'System.Threading.Monitor.Exit(obj1);', '}', '}',
        'this.After();']


@pytest.fixture
def surv(raw_game_decompiler):
    """Load the survivors fixture once; the shared fixture is unitask."""
    from corpus_common import load
    from fixtures import resolve
    import os
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    fx = resolve(SURV)
    return load(repo, str(fx.metadata), str(fx.binary))


@pytest.mark.game('survivors-roguelike-kit')
def test_no_twin_body_folds_with_the_native_monitor(surv):
    """Real mi 4891: no twin after the finally, one release in the finally,
    the fold emits one `lock` naming the resolved Enter argument. Refusing
    only the no-twin fold call restores the old text."""
    raw = _real_region(surv, 4891)
    st, tri, tb, ei, fb, ts = _idx(raw)
    assert Decompiler.__new__(Decompiler)._lock_guard(st, ts) is None
    assert st[ts] == 'return;'                 # the line `t_end` must not eat
    mon = _monitor(raw)
    out = _dec(surv)._lock_try_pass(list(raw))
    assert _locks(out) == ['lock (%s)' % mon], out
    assert mon == 'this'
    assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s for s in out)
    assert 'return;' in out                    # every later line survives
    old = _pass(surv, raw, _no_twin_only)
    assert _locks(old) == [], old
    assert any('Monitor.Enter(' in s for s in old)
    assert any('Monitor.Exit(' in s for s in old)


@pytest.mark.game('survivors-roguelike-kit')
def test_all_six_gains_name_the_resolved_enter_monitor(surv):
    """All six gained bodies: the emitted argument is the native Enter's
    resolved argument, and the no-twin gate is load-bearing on each."""
    for mi, want in MONITORS.items():
        raw = _real_region(surv, mi)
        mon = _monitor(raw)
        assert mon == want, (mi, mon)
        m = surv.meta.methods[mi]
        td = surv.meta.typedefs[m.declaring]
        out = _dec(surv).lift_method(m, td)   # the real full pipeline
        assert _locks(out) == ['lock (%s)' % want], (mi, _locks(out))
        # some bodies hold a SECOND, unrelated release elsewhere (mi 40606
        # keeps a native `Monitor.Exit(this._syncObject)` outside this region);
        # the region's own fold is proved by its single lock line above
        old = _pass(surv, raw, _no_twin_only)
        assert not any(s.strip().startswith('lock (%s)' % want)
                       for s in old), (mi, _locks(old))


@pytest.mark.game('survivors-roguelike-kit')
def test_t_end_ts_minus_one_is_load_bearing(surv):
    """With `t_end = ts` (off by one) the fold deletes the first kept line
    after the finally -- on mi 4891 the method's `return;`. `ts - 1` keeps it."""
    raw = _real_region(surv, 4891)
    good = '\n'.join(_dec(surv)._lock_try_pass(list(raw)))
    shifted = '\n'.join(_pass(surv, raw, _shift_t_end))
    assert 'return;' in good
    assert 'return;' not in shifted
    assert len(good.splitlines()) == len(shifted.splitlines()) + 1


def test_a_real_source_condition_guard_declines():
    """A `finally { if (condition) Exit(obj1); }` is a SOURCE condition, not
    the compiler's taken-flag: no fold, even with no twin present. Positive
    control: the same template with the flag guard folds."""
    good = _template()
    # synthetic template needs no fixture: the lock passes are pure text
    d = Decompiler.__new__(Decompiler)
    assert _locks(d._lock_try_pass(good)) == ['lock (this.locker)']
    bad = _template(guard='if (condition)',
                    extra_head=('bool condition = true;',))
    out = d._lock_try_pass(bad)
    assert _locks(out) == [], out
    assert any('Monitor.Enter(' in s for s in out)
    assert any('Monitor.Exit(' in s for s in out)


def test_a_flag_with_another_definition_or_use_declines():
    """The Enter's `ref` flag must be the flag the finally tests and nothing
    else may touch it. A second write or a read inside the body declines."""
    d = Decompiler.__new__(Decompiler)
    assert _locks(d._lock_try_pass(_template())) == ['lock (this.locker)']
    for body in (['flag1 = false;'], ['Use(flag1);']):
        out = d._lock_try_pass(_template(body=body))
        assert _locks(out) == [], (body, out)
        assert any('Monitor.Enter(' in s for s in out), body


def test_two_enters_in_the_try_decline():
    """Exactly one Enter is required by the facts before the twin search;
    a second Enter (nested lock) declines the whole region."""
    d = Decompiler.__new__(Decompiler)
    assert _locks(d._lock_try_pass(_template())) == ['lock (this.locker)']
    two = _template(enters=[
        'System.Threading.Monitor.Enter(this.locker, ref flag1);',
        'System.Threading.Monitor.Enter(this.locker, ref flag1);'])
    out = d._lock_try_pass(two)
    assert _locks(out) == [], out
    assert sum(1 for s in out if 'Monitor.Enter(' in s) == 2
