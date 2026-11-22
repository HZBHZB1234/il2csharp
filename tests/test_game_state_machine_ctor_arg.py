"""r15-t1 game pin: real IL2CPP state-machine kickoffs get their ctor argument.

Two named witnesses on the survivors fixture (EnvMapAnimator.Start and
WarpTextExample.Start/WarpText).  The argument is metadata+native proven: the
type is a MoveNext state machine with a single int `<>1__state` ctor, and the
value is read from the inlined ctor's own `<>1__state` store.  Reverting the
fix in highlevel.py leaves the bare `new T()` and fails these tests.
"""
import pytest

pytestmark = pytest.mark.game('survivors-roguelike-kit')


def _lift(il, dec, type_name, method_name):
    for m in il.meta.methods:
        if m.name != method_name or not m.addr:
            continue
        td = il.meta.typedefs[m.declaring]
        if td.name == type_name:
            return '\n'.join(dec.lift_method(m, td))
    raise AssertionError('method not found: %s.%s' % (type_name, method_name))


def _assert_state_ctor(text, sm_short):
    # The argument is present and equals the state store that follows.
    assert 'new ' + sm_short + '(0);' in text, text
    assert 'new ' + sm_short + '();' not in text, text
    assert '<>1__state = 0;' in text, text


def test_envmap_animator_start_state_ctor(raw_game_decompiler):
    il, dec = raw_game_decompiler
    text = _lift(il, dec, 'EnvMapAnimator', 'Start')
    _assert_state_ctor(text, 'EnvMapAnimator.<Start>d__4')


def test_warptext_kickoffs_state_ctor(raw_game_decompiler):
    il, dec = raw_game_decompiler
    sm = 'TMPro.Examples.WarpTextExample.<WarpText>d__8'
    text = _lift(il, dec, 'WarpTextExample', 'Start')
    _assert_state_ctor(text, sm)
    text2 = _lift(il, dec, 'WarpTextExample', 'WarpText')
    _assert_state_ctor(text2, sm)
