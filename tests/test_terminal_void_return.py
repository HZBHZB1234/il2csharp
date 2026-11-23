"""r16-t2 portable pins: a method-final bare `return;` is removed in a void body.

Native ground truth (unitask, hash-verified r14 fixture): the final exit of a
lifted void body is either one `ret` (rendered as a standalone final
`return;`) or one tail `jmp` (rendered by `_emit_tail` as `<call>; return;`).
In both shapes nothing follows the return in the final layout, so dropping it
changes only the emitted return-token shape, never observable control flow.
The backward scan skips closing braces, so a final return NESTED in a trailing
if/else arm is removed too (real witness: PlayerLoopHelper.AddAction
0x180f44d20); a guarded return with following code is never touched. Every
decline case pins one structural guard; reverting the pass in highlevel.py
makes the fire tests fail.
"""
from types import SimpleNamespace

from il2cpp import Decompiler


def _dec(is_void=True):
    dec = Decompiler.__new__(Decompiler)
    # _fence_caller_is_void reads rt[1] >> 16 & 0xFF == 0x01 (VOID).
    kind = 0x01 if is_void else 0x08
    il = SimpleNamespace(types=[(None, kind << 16)])
    dec.L = SimpleNamespace(il=il)
    return dec


_M = SimpleNamespace(return_type=0)


def _body(last, prefix=(), suffix=()):
    return list(prefix) + ['{', 'Foo.Bar();'] + list(suffix) + [last, '}']


def test_fire_standalone_final_bare_return():
    lines = _body('return;')
    out = _dec()._drop_terminal_void_return(lines, _M)
    assert out == lines[:-2] + ['}']
    assert 'return;' not in out


def test_fire_inline_tail_call_return():
    lines = ['{', 'unsafe', '{',
             '    PlayerLoopHelper.AddContinuation(timing, action); return;',
             '}', '}']
    out = _dec()._drop_terminal_void_return(lines, _M)
    assert out == ['{', 'unsafe', '{',
                   '    PlayerLoopHelper.AddContinuation(timing, action);',
                   '}', '}']


def test_fire_inside_unsafe_wrapper_keeps_layout():
    lines = ['{', 'unsafe', '{', 'Some.Call();', 'return;', '}', '}']
    out = _dec()._drop_terminal_void_return(lines, _M)
    assert out == ['{', 'unsafe', '{', 'Some.Call();', '}', '}']


def test_fire_bare_return_nested_in_trailing_if_else():
    # The t63 F1 shape: the last statement is a bare return inside the
    # trailing else arm; nothing follows the if/else in the method body.
    lines = ['unsafe', '{', 'if (flag1)', '{', 'Foo.A();', '}', 'else', '{',
             '    return;', '}', '}']
    out = _dec()._drop_terminal_void_return(lines, _M)
    assert out == ['unsafe', '{', 'if (flag1)', '{', 'Foo.A();', '}', 'else',
                   '{', '}', '}']
    assert 'return;' not in out


def test_fire_inline_tail_return_nested_in_trailing_if_else():
    # Same shape as the real AddAction 0x180f44d20 witness: a tail jmp is
    # rendered `<call>; return;` inside the trailing else arm.
    lines = ['unsafe', '{', 'if (flag1)', '{', 'Foo.A();', '}', 'else', '{',
             '    Bar.B(); return;', '}', '}']
    out = _dec()._drop_terminal_void_return(lines, _M)
    assert out == ['unsafe', '{', 'if (flag1)', '{', 'Foo.A();', '}', 'else',
                   '{', '    Bar.B();', '}', '}']
    assert 'return;' not in '\n'.join(out)


def test_fire_bare_return_nested_in_trailing_if_without_else():
    lines = ['{', 'if (flag1)', '{', 'Foo.A();', 'return;', '}', '}']
    out = _dec()._drop_terminal_void_return(lines, _M)
    assert out == ['{', 'if (flag1)', '{', 'Foo.A();', '}', '}']


def test_declines_non_void_caller():
    lines = _body('return;')
    assert _dec(is_void=False)._drop_terminal_void_return(lines, _M) == lines


def test_declines_value_return():
    lines = _body('return __ret;')
    assert _dec()._drop_terminal_void_return(lines, _M) == lines


def test_declines_guarded_return_that_is_not_final():
    lines = ['{', 'if (flag1)', '{', 'return;', '}', 'Some.Call();', '}']
    assert _dec()._drop_terminal_void_return(lines, _M) == lines


def test_declines_guarded_if_else_return_with_following_code():
    # A return inside an if/else arm IS guarded when code follows the if;
    # only the trailing shape (nothing after the construct) may be dropped.
    lines = ['{', 'if (flag1)', '{', 'return;', '}', 'else', '{',
             'Foo.A();', '}', 'Some.Call();', '}']
    assert _dec()._drop_terminal_void_return(lines, _M) == lines


def test_declines_eh_body():
    lines = ['{', 'try', '{', 'return;', '}', 'catch (Exception ex)', '{',
             'return;', '}', '}']
    assert _dec()._drop_terminal_void_return(lines, _M) == lines


def test_declines_loop_body():
    lines = ['{', 'while (true)', '{', 'Some.Call();', 'return;', '}', '}']
    assert _dec()._drop_terminal_void_return(lines, _M) == lines


def test_declines_switch_body():
    lines = ['{', 'switch (x)', '{', 'case 1:', 'return;', '}', '}']
    assert _dec()._drop_terminal_void_return(lines, _M) == lines


def test_declines_rendered_label():
    lines = ['{', 'L_180f1234:', 'return;', '}']
    assert _dec()._drop_terminal_void_return(lines, _M) == lines


def test_declines_no_final_return():
    lines = ['{', 'Some.Call();', '}']
    assert _dec()._drop_terminal_void_return(lines, _M) == lines


def test_declines_bad_method_never_raises():
    lines = _body('return;')
    assert _dec()._drop_terminal_void_return(lines, None) == lines
