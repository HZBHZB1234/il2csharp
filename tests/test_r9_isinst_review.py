"""rev-d / t16 adversarial review of 65bbfb1 (the inline-isinst fold).

Answered first, with a fact: the change does NOT materialize one klass link.
`_isinst_diamond_fold` rewrites EACH condition in place (`edits[i]` and
`edits[probed]` are emitted at their own indices), so the two
`recv.getClass()` calls become two separate `recv is T` evaluations at the
same two program points. It never assumes they are one value: my counterexample
inserts `ex = other;` between them and the write survives while both `is`
tests remain, so the second test reads the new `ex` exactly as the original
probe did. No purity/no-write fact is owed.

The pins below take their body from a REAL fixture lift (mi 20158), mutate only
that body's text, and assert the decline/fold. No stub metadata, no synthetic
instruction. The full-match-guard pin is the load-bearing one the member added
late: removing `fullmatch` makes it fold a `!(depth < T)` gate with inverted
polarity, and t11's own 7 tests stay green under that mutation.
"""
import sys
from pathlib import Path

import pytest

from il2cpp import Decompiler, Lifter
from il2cpp.dec import sugar as sugar_mod

pytestmark = pytest.mark.game('unitask')

_ROOT = Path(__file__).resolve().parents[1]
_IL_CACHE = {}
_DIAMOND_CACHE = {}


@pytest.fixture
def diamond(unitask_il):
    """The exact lines the pass sees for mi 20158, captured from a real lift."""
    key = 20158
    if key not in _DIAMOND_CACHE:
        orig = sugar_mod._SugarMixin._is_sugar
        seen = []

        def capture(self, lines):
            seen.append(list(lines))
            return orig(self, lines)

        sugar_mod._SugarMixin._is_sugar = capture
        try:
            m = unitask_il.meta.methods[20158]
            Decompiler(Lifter(unitask_il)).lift_method(
                m, unitask_il.meta.typedefs[m.declaring])
        finally:
            sugar_mod._SugarMixin._is_sugar = orig
        _DIAMOND_CACHE[key] = max(
            seen, key=lambda b: sum('typeHierarchyDepth' in s for s in b))
    return _DIAMOND_CACHE[key]


@pytest.fixture
def unitask_il(game_paths):
    key = tuple(game_paths)
    if key not in _IL_CACHE:
        sys.path.insert(0, str(_ROOT / 'tools'))
        from corpus_common import load
        _IL_CACHE[key] = load('.', *game_paths)
    return _IL_CACHE[key]


def _fold(lines):
    return Decompiler.__new__(Decompiler)._isinst_diamond_fold(list(lines))


def _is_lines(out):
    return [s.strip() for s in out if ' is System.' in s or ' is ' in s]


# ------------------------------------------------- the double getClass answer
def test_two_getclass_calls_remain_two_in_place_is_tests(diamond):
    base = _fold(diamond)
    assert _is_lines(base) == [
        'if (!(ex is System.OperationCanceledException))',
        'if (!(ex is System.OperationCanceledException))']

    depth = next(k for k, s in enumerate(diamond)
                 if 'ex.getClass().typeHierarchyDepth <' in s)
    probe = next(k for k, s in enumerate(diamond)
                 if 'ex.getClass().typeHierarchy' in s and '*8' in s)
    bad = list(diamond)
    bad.insert(probe, 'ex = other;')          # write between the two reads
    out = _fold(bad)
    # The fold does NOT merge: both tests are still at their own positions and
    # the write survives between them, so the second `is` re-reads `ex`.
    assert _is_lines(out) == _is_lines(base)
    assert 'ex = other;' in out
    assert out.index('ex = other;') > out.index(_is_lines(out)[0])


def test_one_klass_same_receiver_and_same_t(diamond):
    base = _fold(diamond)
    assert len(_is_lines(base)) == 2
    # change ONLY the probe receiver; the depth line keeps `ex`
    other_recv = [s.replace('ex.getClass().typeHierarchy',
                            'other.getClass().typeHierarchy')
                  if '*8' in s else s for s in diamond]
    assert not _is_lines(_fold(other_recv))
    other_t = [s.replace('!= typeof(System.OperationCanceledException)',
                         '!= typeof(System.Exception)') for s in diamond]
    assert not _is_lines(_fold(other_t))
    generic = [s.replace('typeof(System.OperationCanceledException)',
                         'typeof(System.Collections.Generic.List<T>)')
               for s in diamond]
    assert not _is_lines(_fold(generic))
    bare = [s.replace('typeof(System.OperationCanceledException)',
                      'sharedT') for s in diamond]
    assert not _is_lines(_fold(bare))


def test_fail_arms_must_converge(diamond):
    bad = list(diamond)
    k = next(k for k, s in enumerate(bad)
             if 'ex.getClass().typeHierarchyDepth <' in s)
    arm = Decompiler.__new__(Decompiler)._isinst_arm(bad, k)
    assert arm
    bad.insert(bad.index(arm[0]) + 1, 'sideEffect();')
    assert not _is_lines(_fold(bad))


def test_fullmatch_guard_pinned_against_negated_depth(diamond):
    """A `!(depth < T)` is the OPPOSITE (the `is` arm), not a fail check.
    With `search()` instead of `fullmatch()` this constructed body folds to
    two `!(ex is T)` lines and inverts the test; t11's own suite stays green.
    """
    neg = []
    for s in diamond:
        if 'ex.getClass().typeHierarchyDepth <' in s:
            s = s.replace('ex.getClass().typeHierarchyDepth <',
                          '!(ex.getClass().typeHierarchyDepth <')
            s = s + ')'
            # the closing paren must land before the trailing `{`
            s = s.replace('){', ')){').replace(') ){', ')){')
        neg.append(s)
    assert any('!(ex.getClass().typeHierarchyDepth <' in s for s in neg)
    assert not _is_lines(_fold(neg)), neg


def test_null_guard_survives_the_fold(diamond):
    out = _fold(diamond)
    assert any('ex == null' in s for s in out)
    assert len(_is_lines(out)) == 2


def test_is_never_as_for_interface_value_and_array_targets(diamond):
    for ty in ('System.IDisposable', 'System.Int32', 'System.Object[]'):
        body = [s.replace('System.OperationCanceledException', ty)
                for s in diamond]
        out = [s.strip() for s in _fold(body) if ' is ' in s or ' as ' in s]
        assert out, ty
        assert all(' is %s)' % ty in s for s in out), (ty, out)
        assert not any(' as ' in s for s in out), (ty, out)
