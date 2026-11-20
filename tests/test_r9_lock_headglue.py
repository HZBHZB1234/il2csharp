"""Round 9 (t12): the `*(typeof(T) + 0xe0)` class-init head-glue admission.

The lock fold used to refuse every try prefix holding MSVC's four-line cctor
guard, so the whole region stayed as `try/finally`. This file pins the narrow,
fact-based classifier that consumes those four lines as ONE droppable unit
when the emitted `lock (T.field)` re-triggers that same type's initialization.

WHY SOUND (the fact the rule states): `lock (T.s_field)` is a static member
access on T, and in C# reading a static member triggers T's class
initialization. The guard -- `if (!(*(typeof(T) + 0xe0) != 0)) { object t =
il2cpp_runtime_class_init(typeof(T)); }` -- is compiler bookkeeping for the
very access the fold emits; dropping it does not delete the init, the emitted
line re-performs it at the same point. Every other head statement must still
be droppable pure glue.

CENSUS (HEAD 38d6f0c, one fixed-seed run, `%TEMP%/r12_headglue_census.json`):
unitask 360 Enter callers -- 25 gate-time class-init heads, 14 folds, 21
post-change gained folds (0 lost); survivors 961 callers -- ZERO class-init
heads, 127 folds unchanged. The audit's 11 expected gains were drawn from
the 16 admitted-TAIL set; the census found 14 more heads in bodies with no
tail, of which 12 reach the fold. The 2 expected gains that do NOT fold are
named below with the gate that refuses them (mi 532: a second control head;
mi 5241: `_lock_flag_addressed_outside`).

No strict xfail is used: each admission pin has an explicit revert arm
(classifier patched to always return None), and each refusal pin pairs the
hazard with the unmodified real head that admits.
"""
import re

import pytest

from il2cpp import Decompiler, Lifter
import il2cpp.dec.highlevel as HL

M = HL._HighLevelMixin

# The 11 audit witnesses (docs/audit-headglue-r9.md §2.1).
AUDIT = (532, 1842, 5156, 5157, 5158, 5240, 5241, 5245, 6264, 7870, 29208)
GAINED = (1842, 5024, 5156, 5157, 5158, 5159, 5160, 5161, 5162, 5219,
          5237, 5240, 5244, 5245, 5478, 6264, 7870, 20078, 23678, 29105,
          29208)
FIVE_DECLINES = (2760, 2763, 5230, 5610, 24736)


def _dec():
    return Decompiler.__new__(Decompiler)


def _real_region(il, mi):
    """The pass INPUT of a real fixture body: lift with `_lock_sugar`
    neutralised. The whole try/finally and its head are the decompiler's real
    output, not a hand-written stand-in."""
    dec = Decompiler(Lifter(il))
    saved = M._lock_sugar
    cap = {}

    def noop(self, lines):
        cap['raw'] = list(lines)
        return lines

    M._lock_sugar = noop
    try:
        m = il.meta.methods[mi]
        dec.lift_method(m, il.meta.typedefs[m.declaring])
    finally:
        M._lock_sugar = saved
    return cap['raw']


def _idx(lines):
    """(st, tri, tb, ei, fb, ts, t_end, enter) as `_lock_try_once` finds it."""
    st = [s.strip() for s in lines]
    fi = st.index('finally')
    tb = fi - 1
    tri = None
    for k in range(tb - 1, 0, -1):
        if st[k] == '{' and st[k - 1] == 'try':
            tri = k - 1
            break
    assert tri is not None
    ei = next(i for i, s in enumerate(st) if 'Monitor.Enter(' in s) \
        - (tri + 2)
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
    t_end = d._lock_guard(st, ts)[2]
    return st, tri, tb, ei, fb, ts, t_end, st[tri + 2 + ei]


def _facts(raw):
    """The production classifier's inputs on a real lifted region."""
    st, tri, tb, ei, fb, ts, t_end, enter = _idx(raw)
    mon = enter.split('Monitor.Enter(', 1)[1].split(', ref ')[0]
    obj = _dec()._lock_resolve(st, mon, True)
    return st, tri, tb, ei, fb, ts, t_end, obj, enter


def _classify(raw):
    st, tri, tb, ei, fb, ts, t_end, obj, enter = _facts(raw)
    return _dec()._lock_clsinit_head(st, tri, tb, ei, fb, ts, t_end, obj, 0)


def _pass(il, lines, patches=None):
    dec = Decompiler(Lifter(il))
    saved = {}
    for name, fn in (patches or {}).items():
        saved[name] = getattr(M, name)
        setattr(M, name, fn)
    try:
        return dec._lock_try_pass(list(lines))
    finally:
        for name, fn in saved.items():
            setattr(M, name, fn)


def _off(*a, **k):
    """The revert arm: no class-init head is ever admitted."""
    return None


def _locks(lines):
    return [s.strip() for s in lines if s.strip().startswith('lock (')]


@pytest.mark.game('unitask')
def test_the_classinit_head_is_a_four_line_unit(raw_game_decompiler):
    """Real mi 1842: the classifier consumes exactly four lines, the fold
    fires through `_lock_try_fold`, and no 0xe0/init residue survives. Revert
    the classifier and the region keeps its Enter/Exit."""
    il, _ = raw_game_decompiler
    raw = _real_region(il, 1842)
    st, tri, tb, ei, fb, ts, t_end, obj, enter = _facts(raw)
    head = st[tri + 2:tri + 2 + ei]
    assert head[:4] == [
        'if (!(*(typeof(System.Random) + 0xe0) != 0))',
        '{',
        'object obj8 = il2cpp_runtime_class_init(typeof(System.Random));',
        '}']
    assert _classify(raw) == ('obj8', 4)
    out = _pass(il, raw)
    assert _locks(out) == ['lock (System.Random.s_globalRandom)'], out
    assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s for s in out)
    # the pipeline's own post-render strip removes the body's other cctor
    # guards, so the FINAL lifted text (not just this pass) has no residue
    m = il.meta.methods[1842]
    full = Decompiler(Lifter(il)).lift_method(m, il.meta.typedefs[m.declaring])
    assert not any('0xe0' in s or 'il2cpp_runtime_class_init' in s
                   for s in full), full
    old = _pass(il, raw, {'_lock_clsinit_head': _off})
    assert _locks(old) == []
    assert any('Monitor.Enter(' in s for s in old)


@pytest.mark.game('unitask')
def test_the_guard_type_names_the_enters_static_owner(raw_game_decompiler):
    """All 11 audit witnesses: the real guard's typeof(T) owns the resolved
    Enter monitor (mi 532 through its one-copy peel), and the classifier fires
    on each gate-time head."""
    il, _ = raw_game_decompiler
    for mi in AUDIT:
        raw = _real_region(il, mi)
        st, tri, tb, ei, fb, ts, t_end, obj, enter = _facts(raw)
        head = st[tri + 2:tri + 2 + ei]
        m = re.search(r'typeof\(([^)]*)\)', head[0])
        assert m, (mi, head[:4])
        ty = m.group(1)
        assert obj.startswith(ty + '.'), (mi, ty, obj)
        assert _classify(raw) is not None, (mi, head[:4], obj)


@pytest.mark.game('unitask')
def test_the_init_temp_is_dead(raw_game_decompiler):
    """(c): a read of the init temp outside the block declines the whole
    region, while the unmodified real head admits."""
    il, _ = raw_game_decompiler
    raw = _real_region(il, 1842)
    assert _classify(raw) == ('obj8', 4)
    st, tri, tb, ei, fb, ts, t_end, obj, enter = _facts(raw)
    i = tri + 3 + ei                        # first line of protected body
    hazard = list(raw)
    hazard.insert(i, 'Use(obj8);')
    assert _classify(hazard) is None
    out = _pass(il, hazard)
    assert _locks(out) == [], out
    assert any('Monitor.Enter(' in s for s in out)


@pytest.mark.game('unitask')
def test_a_nonliteral_comparand_declines(raw_game_decompiler):
    """(a): mi 5230's real `!= hashtable1[text1]` comparand is a value test,
    not a cctor flag. Mutating the real guard to that shape declines."""
    il, _ = raw_game_decompiler
    raw = _real_region(il, 1842)
    assert _classify(raw) == ('obj8', 4)
    bad = ['if (!(*(typeof(System.Random) + 0xe0) != hashtable1[text1]))'
           if s.strip() == 'if (!(*(typeof(System.Random) + 0xe0) != 0))'
           else s for s in raw]
    assert bad != raw
    assert _classify(bad) is None
    assert _locks(_pass(il, bad)) == []


@pytest.mark.game('unitask')
def test_the_e0_byte_has_no_other_read_or_write(raw_game_decompiler):
    """(d): a value read of the guard's own typeof(T)+0xe0 byte, or a write
    to it, declines; another type's byte (mi 532's `T.<>c`) is fine."""
    il, _ = raw_game_decompiler
    raw = _real_region(il, 1842)
    assert _classify(raw) == ('obj8', 4)
    st, tri, tb, ei, fb, ts, t_end, obj, enter = _facts(raw)
    i = tri + 3 + ei
    for line in ('object t = *(typeof(System.Random) + 0xe0);',
                 '*(typeof(System.Random) + 0xe0) = 1;'):
        hazard = list(raw)
        hazard.insert(i, line)
        assert _classify(hazard) is None, line
        assert _locks(_pass(il, hazard)) == [], line
    # mi 532's other-type byte must not block its own guard
    raw532 = _real_region(il, 532)
    assert _classify(raw532) == ('obj3', 4)


@pytest.mark.game('unitask')
def test_a_different_init_type_or_numbered_receiver_declines(
        raw_game_decompiler):
    """(b)/(a): an init call naming another type, or the sugar strip's
    numbered `*(objN + 0xe4)` spelling, is not this guard."""
    il, _ = raw_game_decompiler
    raw = _real_region(il, 1842)
    assert _classify(raw) == ('obj8', 4)
    bad_type = ['object obj8 = il2cpp_runtime_class_init('
                'typeof(System.Text.EncodingHelper));'
                if s.strip() ==
                'object obj8 = il2cpp_runtime_class_init(typeof(System.Random));'
                else s for s in raw]
    assert bad_type != raw
    assert _classify(bad_type) is None
    assert _locks(_pass(il, bad_type)) == []
    bad_num = ['if (!(*(obj8 + 0xe4) != 0))'
               if s.strip() == 'if (!(*(typeof(System.Random) + 0xe0) != 0))'
               else s for s in raw]
    assert bad_num != raw
    assert _classify(bad_num) is None
    assert _locks(_pass(il, bad_num)) == []


@pytest.mark.game('unitask')
def test_the_monitor_is_exactly_one_member_of_the_guard_type(
        raw_game_decompiler):
    """t18 regression: the single-member remainder check, positive and
    negative, on the real mi 1842 guard. A nested type (`A.B.C.d`) or a
    member navigation (`T.field.Sub`) must decline; one field and an array
    suffix (`T.arr[0]`) still admit, since reading `T.arr` re-triggers T."""
    il, _ = raw_game_decompiler
    raw = _real_region(il, 1842)
    assert _classify(raw) == ('obj8', 4)
    assert _locks(_pass(il, raw)) == ['lock (System.Random.s_globalRandom)']

    nested = [s.replace('typeof(System.Random)', 'typeof(A.B)')
              .replace('System.Random.s_globalRandom', 'A.B.C.d')
              for s in raw]
    assert _classify(nested) is None
    nested_out = _pass(il, nested)
    assert _locks(nested_out) == []
    assert any('Monitor.Enter(' in s for s in nested_out)
    assert 'object obj8 = il2cpp_runtime_class_init(typeof(A.B));' \
        in nested_out

    nav = [s.replace('System.Random.s_globalRandom',
                     'System.Random.s_globalRandom.Sub') for s in raw]
    assert _classify(nav) is None
    assert _locks(_pass(il, nav)) == []

    arr = [s.replace('System.Random.s_globalRandom',
                     'System.Random.arr[0]') for s in raw]
    assert _classify(arr) == ('obj8', 4)
    assert _locks(_pass(il, arr)) == ['lock (System.Random.arr[0])']


@pytest.mark.game('unitask')
def test_the_five_audit_declines_stay(raw_game_decompiler):
    """mi 2760/2763/5230/5610/24736 keep their exact bytes with the
    classifier live and neutered: the head rule does not touch them."""
    il, _ = raw_game_decompiler
    for mi in FIVE_DECLINES:
        raw = _real_region(il, mi)
        live = _pass(il, raw)
        neutered = _pass(il, raw, {'_lock_clsinit_head': _off})
        assert live == neutered, mi
        assert _locks(live) == [], mi


@pytest.mark.game('unitask')
def test_shape_d_is_untouched(raw_game_decompiler):
    """The D pattern `((byte*)obj + 0x0)[0]` is absent from every class-init
    head, so no D-shaped change may ride along on this rule."""
    il, _ = raw_game_decompiler
    for mi in AUDIT:
        raw = _real_region(il, mi)
        st, tri, tb, ei, fb, ts, t_end, obj, enter = _facts(raw)
        head = st[tri + 2:tri + 2 + ei]
        assert not any('+ 0x0)[0]' in s for s in head), (mi, head)
    for mi in (2762, 2766):
        raw = _real_region(il, mi)
        assert _pass(il, raw) == _pass(
            il, raw, {'_lock_clsinit_head': _off}), mi


@pytest.mark.game('unitask')
def test_every_gained_body_names_the_enter_monitor(raw_game_decompiler):
    """All 21 gained bodies: the emitted `lock (...)` equals the resolved
    pass-input Enter argument (which comes from the native call), 0
    mismatches."""
    il, _ = raw_game_decompiler
    for mi in GAINED:
        raw = _real_region(il, mi)
        st, tri, tb, ei, fb, ts, t_end, obj, enter = _facts(raw)
        out = _pass(il, raw)
        assert _locks(out) == ['lock (%s)' % obj], (mi, obj, _locks(out))
        assert not any('Monitor.Enter(' in s or 'Monitor.Exit(' in s
                       for s in out), mi
        # classifier is load-bearing on every gained body
        assert _locks(_pass(il, raw, {'_lock_clsinit_head': _off})) == [], mi
