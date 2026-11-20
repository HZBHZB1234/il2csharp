"""Round 9 (t22) review of the single-member monitor repair.

Independent of the implementer's and the t18 reviewer's pins. The t18 blocker
was a textual `startswith(ty + '.')` test that admitted a guard for A.B with a
monitor `A.B.C.d`; the emitted lock re-initialized C, not A.B. This file
rebuilds that body from the real mi 1842 lifted text, checks the decline, and
proves it comes from the NEW condition by neutering only that condition.
"""
import inspect

import pytest

from il2cpp import Decompiler, Lifter
import il2cpp.dec.highlevel as HL

M = HL._HighLevelMixin


def _dec():
    return Decompiler.__new__(Decompiler)


def _raw_region(il, mi=1842):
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
    return cap['raw']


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


def _facts(lines):
    st, tri, tb, ei, fb, ts, t_end = _idx(lines)
    enter = st[tri + 2 + ei]
    mon = enter.split('Monitor.Enter(', 1)[1].split(', ref ')[0]
    return st, tri, tb, ei, fb, ts, t_end, mon, _dec()._lock_resolve(st, mon, True)


def _classify(lines):
    st, tri, tb, ei, fb, ts, t_end, mon, obj = _facts(lines)
    return _dec()._lock_clsinit_head(st, tri, tb, ei, fb, ts, t_end, obj, 0)


def _locks(lines):
    return [s.strip() for s in lines if s.strip().startswith('lock (')]


def _outs(il, lines):
    return Decompiler(Lifter(il))._lock_try_pass(list(lines))


def _owner_old(ty, obj):
    """The exact pre-fix (t18-blocker) condition."""
    return obj.startswith(ty + '.')


@pytest.mark.game('unitask')
def test_counterexample_declines_and_the_new_condition_is_load_bearing(
        raw_game_decompiler):
    """Real mi 1842 with guard A.B and monitor A.B.C.d: decline now; neuter
    ONLY `_lock_clsinit_owner` and the unsound fold returns."""
    il, _ = raw_game_decompiler
    raw = _raw_region(il)
    assert _classify(raw) == ('obj8', 4)
    ce = [s.replace('typeof(System.Random)', 'typeof(A.B)')
          .replace('System.Random.s_globalRandom', 'A.B.C.d') for s in raw]
    st, tri, tb, ei, fb, ts, t_end, mon, obj = _facts(ce)
    assert st[tri + 2] == 'if (!(*(typeof(A.B) + 0xe0) != 0))'
    assert obj == 'A.B.C.d'
    assert M._lock_clsinit_owner('A.B', obj) is False
    assert _classify(ce) is None
    out = _outs(il, ce)
    assert _locks(out) == []
    assert any('Monitor.Enter(' in s and 'A.B.C.d' in s for s in out)
    assert 'object obj8 = il2cpp_runtime_class_init(typeof(A.B));' in out

    saved = inspect.getattr_static(M, '_lock_clsinit_owner')
    M._lock_clsinit_owner = staticmethod(_owner_old)
    try:
        assert M._lock_clsinit_owner('A.B', obj) is True
        assert _classify(ce) == ('obj8', 4)
        bad = _outs(il, ce)
        assert _locks(bad) == ['lock (A.B.C.d)']
        assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s
                       for s in bad)
    finally:
        setattr(M, '_lock_clsinit_owner', saved)


@pytest.mark.game('unitask')
def test_variant_shapes_are_decided_correctly(raw_game_decompiler):
    """T.field folds; T.arr[0] folds (reading the static field still triggers
    T); T.field.Sub declines; a local holding T.field folds and the check sees
    the RESOLVED text T.field, not the local name."""
    il, _ = raw_game_decompiler
    raw = _raw_region(il)

    one = [s.replace('System.Random.s_globalRandom', 'System.Random.d')
           for s in raw]
    assert _classify(one) == ('obj8', 4)
    assert _locks(_outs(il, one)) == ['lock (System.Random.d)']

    arr = [s.replace('System.Random.s_globalRandom', 'System.Random.arr[0]')
           for s in raw]
    _, _, _, _, _, _, _, _, obj_arr = _facts(arr)
    assert obj_arr == 'System.Random.arr[0]'
    assert M._lock_clsinit_owner('System.Random', obj_arr) is True
    assert _classify(arr) == ('obj8', 4)
    assert _locks(_outs(il, arr)) == ['lock (System.Random.arr[0])']

    nav = [s.replace('System.Random.s_globalRandom',
                     'System.Random.s_globalRandom.Sub') for s in raw]
    assert _classify(nav) is None
    assert _locks(_outs(il, nav)) == []

    local = [s.replace('Monitor.Enter(System.Random.s_globalRandom, ref flag1)',
                       'Monitor.Enter(obj4, ref flag1)') for s in raw]
    st, tri, tb, ei, fb, ts, t_end, mon, obj = _facts(local)
    assert mon == 'obj4' and obj == 'System.Random.s_globalRandom'
    assert M._lock_clsinit_owner('System.Random', obj) is True
    assert _classify(local) == ('obj8', 4)
    assert _locks(_outs(il, local)) == ['lock (System.Random.s_globalRandom)']


def test_docstring_fact_b_matches_the_enforced_rule():
    """The docstring must state exactly-one-member, not 'any dotted prefix'."""
    src = inspect.getsource(M._lock_clsinit_head)
    assert 'EXACTLY ONE MEMBER' in src
    assert 'A.B.C.d' in src
    assert 'no further' in src.lower()
    assert 'array' in src.lower() and 'suffix' in src.lower()
    owner = inspect.getsource(M._lock_clsinit_owner)
    assert "'.' not in obj[len(prefix):]" in owner
