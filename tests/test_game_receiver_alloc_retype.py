"""r16-t1 game pins: receiver retyping on real IL2CPP cross-owner witnesses.

Two positive witnesses (state-machine allocation, closure allocation) on the
survivors fixture, plus one negative field-origin witness that must keep its
honest `object` spelling because the value is a boxed value type with no
allocation proof. Reverting `_receiver_alloc_retype` leaves `object`/`IEnumerator`
declarations and fails the two positive tests.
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


def test_state_machine_allocation_receiver_retyped(raw_game_decompiler):
    il, dec = raw_game_decompiler
    text = _lift(il, dec, 'EnvMapAnimator', 'Start')
    sm = 'EnvMapAnimator.<Start>d__4'
    assert sm + ' ' in text and '= new ' + sm + '(' in text, text
    assert 'System.Collections.IEnumerator enumerator' not in text, text
    assert '<>4__this' in text and '<>1__state' in text, text


def test_display_class_allocation_receiver_retyped(raw_game_decompiler):
    il, dec = raw_game_decompiler
    text = _lift(il, dec, 'FormulaParser', 'Evaluate')
    dc = 'RGame.CommonStat.FormulaParser.<>c__DisplayClass3_0'
    assert dc + ' ' in text and '= new ' + dc + '()' in text, text
    assert 'object obj12 = new ' not in text, text
    assert 'obj12.variables' in text and 'obj12.<ReplaceVariables>b__0' in text, text


def test_value_type_field_receiver_declined(raw_game_decompiler):
    il, dec = raw_game_decompiler
    text = _lift(il, dec, 'SceneLoader', 'HandleLevelLoadRequest')
    assert 'object obj1 = this.gameplayManagerSceneInstance.m_Scene;' in text, text
    assert 'obj1.isLoaded' in text, text
