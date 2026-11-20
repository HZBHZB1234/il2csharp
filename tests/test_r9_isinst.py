"""t11: the residual inline `isinst` diamond folds only where the klass link
and the type identity are proved.

Every pin below lifts a REAL method from the unitask fixture. The eight pairs
at HEAD 24b0129 (`%TEMP%/t11_isinst_pre.json`, script
`%TEMP%/t11_isinst_pre.py`) live in five bodies:

  mi 20126 UniTask.<AsUniTask>d__3.MoveNext      0x180f48880  (4 pairs)
  mi 20158 UniTask.FromException                 0x180f55e50  (1 pair)
  mi 21726 UniTaskScheduler.PublishUnobservedTaskException 0x180f9d180 (1 pair)
  mi 22952 DiagnosticsExtensions.CleanupAsyncStackTrace 0x180f95e70 (1 pair)
  mi 32309 TextMeshProAsyncExtensions.<BindToCore>d__2.MoveNext 0x180f78e20 (1 pair)

survivors 0. The change folds the proved pairs in mi 20126 (3), 20158 (1) and
32309 (1) and declines the raw-local pair in mi 20126 plus the two
mixed/negated-polarity bodies.

No stub rows and no instruction doubles: the decline pins ARE the real bodies
that carry the missing obligation, and fail-if-reverted is shown by restoring
the identity fold on the real mixin with a fresh monkeypatch per method.
"""
import sys
from pathlib import Path

import pytest

from il2cpp import Decompiler, Lifter
from il2cpp.dec import sugar as sugar_mod

_ROOT = Path(__file__).resolve().parents[1]
_IL_CACHE = {}
MIS = (20126, 20158, 21726, 22952, 32309)


@pytest.fixture
def unitask_il(game_paths):
    key = tuple(game_paths)
    if key not in _IL_CACHE:
        sys.path.insert(0, str(_ROOT / 'tools'))
        from corpus_common import load
        _IL_CACHE[key] = load('.', *game_paths)
    return _IL_CACHE[key]


def _lift(il, mi):
    m = il.meta.methods[mi]
    td = il.meta.typedefs[m.declaring]
    return Decompiler(Lifter(il)).lift_method(m, td)


def _raw_lift(il, mi, mp):
    """The same real body with the new fold neutralised (identity), the
    pre-change predicate. This is the fail-if-reverted control."""
    mp.setattr(sugar_mod._SugarMixin, '_isinst_diamond_fold',
               lambda self, lines: lines)
    return _lift(il, mi)


def _sugar_input(il, mi):
    """The exact lines entering `_is_sugar` for a real fixture method.

    Captured from the fixture lift itself; no hand-written diamond, no stub
    row and no fabricated instruction. The largest captured body is the one
    the CFG structured before this pass rewrote it.
    """
    orig = sugar_mod._SugarMixin._is_sugar
    seen = []

    def capture(self, lines):
        seen.append(list(lines))
        return orig(self, lines)

    sugar_mod._SugarMixin._is_sugar = capture
    try:
        _lift(il, mi)
    finally:
        sugar_mod._SugarMixin._is_sugar = orig
    assert seen
    return max(seen, key=lambda b: sum('typeHierarchyDepth' in s for s in b))


@pytest.mark.game('unitask')
def test_population_is_the_eight_pairs_on_the_five_real_bodies(unitask_il,
                                                               monkeypatch):
    seen = {}
    for mi in MIS:
        with monkeypatch.context() as mp:
            body = _raw_lift(unitask_il, mi, mp)
        depth = [ln for ln in body if 'typeHierarchyDepth' in ln
                 and (' < typeof(' in ln or ' >= typeof(' in ln)]
        probe = [ln for ln in body if '*8' in ln and 'typeHierarchy' in ln]
        seen[mi] = (len(depth), len(probe))
    assert seen == {20126: (4, 4), 20158: (1, 1), 21726: (1, 1),
                    22952: (1, 1), 32309: (1, 1)}, seen


@pytest.mark.game('unitask')
def test_the_proved_pairs_fold_to_the_probed_type(unitask_il):
    """The `is` RHS is exactly the `typeof(T)` the hierarchy probe named.
    Note `is`, never `as`: the native check is a test, not a cast.
    """
    b = _lift(unitask_il, 20126)
    folded = [ln.strip() for ln in b
              if ' is System.Threading.Tasks.Task' in ln]
    assert folded == ['if (!(obj30 is System.Threading.Tasks.Task))',
                      'else if (!(obj30 is System.Threading.Tasks.Task))',
                      'if (!(obj53 is System.Threading.Tasks.Task))',
                      'else if (!(obj53 is System.Threading.Tasks.Task))',
                      'if (!(obj87 is System.Threading.Tasks.Task))',
                      'else if (!(obj87 is System.Threading.Tasks.Task))'], folded
    assert not any('obj30.getClass().typeHierarchyDepth' in ln for ln in b)
    assert not any('as System.Threading.Tasks.Task' in ln for ln in b)
    b = _lift(unitask_il, 20158)
    assert 'ex is System.OperationCanceledException' in '\n'.join(b)
    b = _lift(unitask_il, 32309)
    hits = [ln.strip() for ln in b if 'mem_30 is' in ln]
    assert len(hits) == 2 and all(
        'is System.OperationCanceledException)' in h for h in hits), hits


@pytest.mark.game('unitask')
def test_every_gain_fails_if_reverted(unitask_il, monkeypatch):
    gains = ((20126, 'obj30 is System.Threading.Tasks.Task'),
             (20158, 'ex is System.OperationCanceledException'),
             (32309, 'mem_30 is System.OperationCanceledException'))
    for mi, needle in gains:
        assert needle in '\n'.join(_lift(unitask_il, mi)), mi
    for mi, needle in gains:
        with monkeypatch.context() as mp:
            old = '\n'.join(_raw_lift(unitask_il, mi, mp))
        assert needle not in old, mi
        assert 'typeHierarchyDepth' in old, mi


@pytest.mark.game('unitask')
def test_decline_the_unlinked_raw_local_pair(unitask_il):
    """Obligation 1: `obj33` is a single local, but its definition is a raw
    header deref whose base is itself a deref -- no `getClass()` link and no
    provable reference receiver, so both lines stay byte-identical."""
    body = '\n'.join(_lift(unitask_il, 20126))
    assert '((byte*)obj33 + 0x130)[0] < ' \
           'typeof(System.Threading.Tasks.Task)' in body
    assert '((byte*)obj33 + 0xc8)[0]' in body
    assert 'obj33 is System.Threading.Tasks.Task' not in body


@pytest.mark.game('unitask')
def test_decline_mixed_polarity_and_nested_negated_depth(unitask_il):
    """Obligation 3: mi 21726's first arm `goto`s while its probe is `==`,
    and mi 22952 negates the depth and nests the probe. Neither has two
    mismatch arms converging on one fail outcome, so both stay as written."""
    for mi in (21726, 22952):
        body = '\n'.join(_lift(unitask_il, mi))
        assert 'typeHierarchyDepth' in body, mi
        assert ' is System.' not in body, mi
    body = '\n'.join(_lift(unitask_il, 21726))
    assert '!= typeof(System.OperationCanceledException))' in body


@pytest.mark.game('unitask')
def test_same_t_and_convergence_gates_on_a_real_body(unitask_il):
    """Feed the REAL mi 20158 diamond into the helper twice: (a) change the
    probe's T so the two reads name different types, (b) change one fail arm's
    statement so the outcomes differ. Both must decline; the untouched control
    must fold. The body is a lifted fixture body, not a stub."""
    dec = Decompiler(Lifter(unitask_il))
    orig = sugar_mod._SugarMixin._is_sugar

    def capture(self, lines):
        capture.input = list(lines)
        return orig(self, lines)

    sugar_mod._SugarMixin._is_sugar = capture
    try:
        _lift(unitask_il, 20158)
    finally:
        sugar_mod._SugarMixin._is_sugar = orig
    raw = capture.input
    assert any('ex.getClass().typeHierarchyDepth < ' in ln for ln in raw)
    got = dec._isinst_diamond_fold(list(raw))
    assert any('ex is System.OperationCanceledException' in ln for ln in got)

    bad_t = [ln.replace('!= typeof(System.OperationCanceledException)',
                        '!= typeof(System.Exception)') for ln in raw]
    got = dec._isinst_diamond_fold(bad_t)
    assert not any(' is System.' in ln for ln in got), got

    bad_arm = list(raw)
    k = next(k for k, ln in enumerate(bad_arm)
             if 'ex.getClass().typeHierarchyDepth < ' in ln)
    a = dec._isinst_arm(bad_arm, k)
    assert a and a[0] in bad_arm
    bad_arm.insert(bad_arm.index(a[0]) + 1, 'sideEffect();')
    got = dec._isinst_diamond_fold(bad_arm)
    assert not any(' is System.' in ln for ln in got), got


@pytest.mark.game('unitask')
def test_the_fullmatch_guard_cannot_invert_a_negated_depth(unitask_il):
    """The late `fullmatch` guard at sugar.py:145 is load-bearing.

    MUTATION: replacing `self._IDEEP_RX.fullmatch(cond)` with `.search(cond)`
    finds the `<` INSIDE `!(ex.getClass().typeHierarchyDepth < typeof(T)...
    )`, so the whole negated condition is rewritten as `!(ex is T)` -- the
    OPPOSITE of the native `>=` arm. The observed inverted output under that
    mutation is TWO lines `if (!(ex is System.OperationCanceledException))`,
    although the native `!(depth < T)` + `!=` diamond says MATCH on that path.
    With the guard intact the negated body is left byte-identical (no `is`
    line at all). This pin fails on the mutation for exactly that reason.

    POLARITY on the mi 20158 family this file already owns: the native
    `<`+`!=` diamond emits `!(ex is T)` at _is_sugar time and the final
    lifted body shows the native-inverted `ex is T`; neither shape ever emits
    `!(ex is T)` where the native says match.
    """
    dec = Decompiler(Lifter(unitask_il))
    raw = _sugar_input(unitask_il, 20158)
    # control: the real `<`+`!=` diamond folds with the MISMATCH spelling
    base = dec._isinst_diamond_fold(list(raw))
    assert [s.strip() for s in base if 'ex is ' in s] == [
        'if (!(ex is System.OperationCanceledException))',
        'if (!(ex is System.OperationCanceledException))']
    # and the final rendered polarity is the native-inverted MATCH spelling
    assert 'ex is System.OperationCanceledException' in \
        '\n'.join(_lift(unitask_il, 20158))

    # Negate ONLY the depth condition of that same real body. `!(depth < T)`
    # is the match arm, so no `is` spelling may appear; fullmatch declines.
    neg = []
    for s in raw:
        if 'ex.getClass().typeHierarchyDepth <' in s:
            s = s.replace('ex.getClass().typeHierarchyDepth <',
                          '!(ex.getClass().typeHierarchyDepth <')
            s = s.replace('){', ')){')
        neg.append(s)
    assert any('!(ex.getClass().typeHierarchyDepth <' in s for s in neg)
    out = dec._isinst_diamond_fold(neg)
    assert not [s for s in out if 'ex is ' in s], out
    assert [s.strip() for s in out if 'typeHierarchyDepth' in s] == \
        [s.strip() for s in neg if 'typeHierarchyDepth' in s]


@pytest.mark.game('unitask')
def test_declarations_are_dropped_only_when_their_mention_is_the_declaration(
        unitask_il):
    """Obligation 4, on real bodies: mi 20158's two guard decls lose their
    only mention when the pair folds, so they are gone; mi 20126's `obj31`
    decl is reused by a later sibling decl, so it must SURVIVE."""
    b = '\n'.join(_lift(unitask_il, 20158))
    assert 'System.Type obj5 = ex.getClass();' not in b
    assert 'typeof(System.OperationCanceledException).typeHierarchyDepth;' \
           not in b
    b = '\n'.join(_lift(unitask_il, 20126))
    assert b.count('obj31 =') >= 2       # not a sole-mention guard decl
    assert 'obj34 != null' in b                  # real arm effect survives
