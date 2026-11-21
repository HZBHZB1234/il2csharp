"""Round 10 / t4: recover an MSVC-rotated `for` without touching do-while.

Native ground truth (survivors fixture @ main c7b78b7, mi 70923,
VA 0x180401ea0, RGame.RoguelikeKit.PowerUpAttributeUpgrade.Start):

  xor r15d,r15d / mov r14d,eax / mov edi,r15d     ; i = 0, bound = eax
  test eax,eax / jle exit                          ; ENTRY skip test
  ...body...
  inc edi / cmp edi,r14d / jl body                 ; step on the back edge

The exported body was `if (n>0) { b=n; c=0; do { BODY; if (!(c+1<b)) break;
c=c+1; } while (c+1<b); }`. `_rotated_for_sugar` folds it to
`for (c = 0; c < b; c++) { BODY }` only with all of these proofs:

  1. an entry skip test `if (S > 0)` (a genuine do-while has none);
  2. a pure phi copy `B = S;` on the entry edge;
  3. a literal counter init `C = 0;`, never written in the body except the
     back-edge step `C = C + K;`;
  4. the bound never written in the body;
  5. the break test `!(C+K < B)` is the exact complement of the `while` tail;
  6. no continue/goto bypasses the step.

Every counterexample below is a shape the guard must decline.
"""
import os
import sys
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from il2cpp.dec.highlevel import _HighLevelMixin  # noqa: E402
from game_support import find_method, lift_text  # noqa: E402

# every helper the guard uses is a class attribute / module-level function,
# so the class object itself is a sufficient stand-in for a Decompiler
HL = _HighLevelMixin


def _rotated(counter='v48', bound='v42', src='t1002', step='1', op='<',
             guard='if (!(t1002 <= 0))', copy=True, init='0'):
    """The raw pre-rename line list of mi 70923, parameterised for mutants."""
    cond = '%s + %s %s %s' % (counter, step, op, bound)
    lines = [
        'var %s = this.Get();' % src,
        guard,
        '{',
    ]
    if copy:
        lines.append('%s = %s;' % (bound, src))
    lines += [
        '%s = %s;' % (counter, init),
        'do',
        '{',
        'var t1000 = this.items;',
        'this.Use(t1000);',
        'if (!(%s))' % cond,
        '{',
        'break;',
        '}',
        '%s = %s + %s;' % (counter, counter, step),
        '}',
        'while (%s);' % cond,
        '}',
        'return;',
    ]
    return lines


def _fold(lines):
    return '\n'.join(_HighLevelMixin._rotated_for_sugar(HL, list(lines)))


def test_native_rotated_shape_becomes_for():
    text = _fold(_rotated())
    assert 'for (v48 = 0; v48 < v42; v48++)' in text
    assert 'do' not in text
    assert 'break;' not in text
    # body calls survive exactly once
    assert text.count('this.Use(t1000);') == 1


def test_genuine_do_while_is_not_converted():
    """COUNTEREXAMPLE: no entry skip test means the loop executes at least
    once -- a true do-while must keep its do/while shape."""
    lines = _rotated(guard='if (v42 == 1)')  # not a positive skip guard
    text = _fold(lines)
    assert 'for (' not in text
    assert 'do' in text
    assert 'while (v48 + 1 < v42);' in text


def test_weak_entry_guard_declines():
    """COUNTEREXAMPLE: `n >= 0` / `n != 0` let a negative bound enter, while
    native `test/jle` skips -- must not be treated as an entry skip test."""
    for g in ('if (t1002 >= 0)', 'if (t1002 != 0)'):
        text = _fold(_rotated(guard=g))
        assert 'for (' not in text, g


def test_bound_written_in_body_declines():
    """COUNTEREXAMPLE: a bound reassigned inside the loop is not an invariant
    upper limit; folding to a single for bound changes semantics."""
    lines = _rotated()
    lines.insert(9, 'v42 = this.Other();')
    assert 'for (' not in _fold(lines)


def test_counter_written_in_body_declines():
    """COUNTEREXAMPLE: a second counter write in the body breaks the
    'counter only on the back edge' proof."""
    lines = _rotated()
    lines.insert(9, 'v48 = 7;')
    assert 'for (' not in _fold(lines)


def test_continue_declines():
    """COUNTEREXAMPLE: a continue skips the in-body step in the do-while but
    would run the for step -- different trip count."""
    lines = _rotated()
    lines.insert(9, 'continue;')
    assert 'for (' not in _fold(lines)


def test_non_complement_boundary_declines():
    """COUNTEREXAMPLE: if the break test is not the exact complement of the
    while tail, the two exits are not the same native condition."""
    lines = _rotated()
    lines = [s.replace('if (!(v48 + 1 < v42))', 'if (!(v48 + 2 < v42))')
             for s in lines]
    assert 'for (' not in _fold(lines)


def test_missing_phi_copy_declines():
    """COUNTEREXAMPLE: without `B = S`, the entry-tested S and the loop's B
    are unrelated values; folding would use an unproved bound."""
    assert 'for (' not in _fold(_rotated(copy=False))


def test_non_literal_init_declines():
    assert 'for (' not in _fold(_rotated(init='t999'))


@pytest.mark.game("survivors-roguelike-kit")
def test_powerup_start_is_for_not_do_while(raw_game_decompiler):
    il, dec = raw_game_decompiler
    mi, _m, _td = find_method(il, 'PowerUpAttributeUpgrade', 'Start', params=0)
    text = lift_text(il, dec, mi)
    assert 'for (num3 = 0; num3 < num1; num3++)' in text
    assert 'do' not in text
    assert 'num3 + 1 < num2' not in text
    # native body calls all survive
    assert 'ModifyValue' in text
    assert 'ShowChildren' in text
    assert 'mCurLevel' in text
