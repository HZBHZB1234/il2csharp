"""r18-t1 portable pins: decline-by-default nested-guard / shared-false-tail fold.

Native ground truth (r17_if_shape/b2_fold.json, two unitask MoveNext witnesses):
the two guard jccs branch to ONE `xor al,al; ret` block, so the emitted trailing
nested guard + single `return false;` tail is one short-circuit OR.  The fold
inverts both guards, joins them with `||` in the original order, moves the tail
into the new guard and dedents the terminal body.  Every shape deviation below
declines byte-identically.  Reverting `_nested_guard_or_fold` in highlevel.py
makes every `test_fire_*` fail; the game pins additionally exercise the wiring
in `_structure`.
"""
import pytest

from il2cpp import Decompiler


def _fold(lines):
    return Decompiler.__new__(Decompiler)._nested_guard_or_fold(list(lines))


def _shape_body(indent='', cond_a='!(gA)', cond_b='gB != 0', tail='return false;',
                extra_inner=(), outer_else=(), inner_else=(),
                last_body='return true;'):
    """A nested guard with one terminal statement, built from generic tokens."""
    p = indent
    body = [p + 'if (' + cond_a + ')', p + '{',
            p + '    if (' + cond_b + ')', p + '    {',
            p + '        Some.Call();']
    if last_body is not None:
        body.append(p + '        ' + last_body)
    body.append(p + '    }')                 # inner close
    body += list(inner_else)
    body += list(extra_inner)
    body.append(p + '}')                     # outer close
    body += list(outer_else)
    body.append(p + tail)
    return body


_BODY = [
    'if (!(gA))',
    '{',
    '    if (gB != 0)',
    '    {',
    '        Some.Call();',
    '        return true;',
    '    }',
    '}',
    'return false;',
]
_EXPECTED = [
    'if (gA || gB == 0)',
    '{',
    '    return false;',
    '}',
    '    Some.Call();',
    '    return true;',
]


def test_fire_exact_b2_shape():
    assert _fold(_BODY) == _EXPECTED


def test_fire_preserves_short_circuit_order():
    out = _fold(_BODY)
    assert out[0] == 'if (gA || gB == 0)'      # neg(A) first, then neg(B)
    assert sum('if (' in ln for ln in out) == 1


def test_fire_dedents_body_and_keeps_padding():
    out = _fold(_shape_body(indent='    '))
    assert out[:4] == ['    if (gA || gB == 0)', '    {',
                       '        return false;', '    }']
    assert out[4:] == ['        Some.Call();', '        return true;']


def test_fire_equal_zero_guard_inverts_to_not_equal_zero():
    assert _fold(_shape_body(cond_b='gB == 0'))[0] == 'if (gA || gB != 0)'


def test_fire_throw_terminal_body_is_admitted():
    assert _fold(_shape_body(last_body='throw MakeException();'))[-1] == \
        '    throw MakeException();'


def test_declines_outer_else():
    body = _shape_body(outer_else=['else', '{', '    Other.Call();', '}'])
    assert _fold(body) == body


def test_declines_inner_else():
    body = _shape_body(inner_else=['    else', '    {',
                                   '        Other.Call();', '    }'])
    assert _fold(body) == body


def test_declines_inner_not_only_statement():
    body = _shape_body(extra_inner=['    Post.Call();'])
    assert _fold(body) == body


def test_declines_tail_not_a_return():
    assert _fold(_shape_body(tail='Some.Call();')) == _shape_body(tail='Some.Call();')


def test_declines_tail_not_at_outer_indent():
    body = _shape_body(tail='    return false;')
    assert _fold(body) == body


def test_declines_non_final_tail():
    body = _shape_body() + ['    After.Call();']
    assert _fold(body) == body


def test_declines_impure_guard_call():
    assert _fold(_shape_body(cond_a='!(Foo())')) == _shape_body(cond_a='!(Foo())')


def test_declines_impure_guard_assignment():
    body = _shape_body(cond_b='(gC = 1) != 0')
    assert _fold(body) == body


def test_declines_non_invertible_guard():
    assert _fold(_shape_body(cond_b='gB > 2')) == _shape_body(cond_b='gB > 2')


def test_declines_body_that_may_fall_through():
    assert _fold(_shape_body(last_body=None)) == _shape_body(last_body=None)


def test_declines_eh_loop_switch_label():
    for extra in (['try', '{', '}', 'catch (Exception ex)', '{', '}', '}'],
                  ['while (true)', '{', 'Other.Call();', '}'],
                  ['switch (x)', '{', 'case 1:', '}', '}'],
                  ['L_180f1234:', 'Other.Call();', '}']):
        body = _shape_body() + extra
        assert _fold(body) == body


def test_declines_empty_and_bad_shapes_without_raising():
    for body in ([], ['if (gA)', '}'], ['if (gA)', '{', '}', 'return false;'],
                 ['Foo.Call();', 'return false;']):
        assert _fold(body) == body


# r18-t88 F1/F2. The fold emits an unparenthesised `negA || negB`, so a guard
# whose top level binds looser than `||` must decline byte-identically; a
# shift-assignment is impure and must decline too. Tight/nested spellings keep
# folding with no added parentheses (the 6 native witnesses need that shape).

def test_declines_loose_binding_guards():
    negate = Decompiler.__new__(Decompiler)._or_fold_negate
    for guard in ('!(c ? a : b)', '!(x ?? true)'):
        body = _shape_body(cond_a=guard)
        assert _fold(body) == body
        assert negate(guard) is None
    for guard in ('c ? a : b != 0', 'x ?? y == 0'):
        body = _shape_body(cond_b=guard)
        assert _fold(body) == body
        assert negate(guard) is None


def test_tight_guards_still_fold_without_adding_parentheses():
    for guard, expected in (
            ('!(x?.Flag)', 'if (x?.Flag || gB == 0)'),
            ('!(a && b)', 'if (a && b || gB == 0)'),
            ('!((c ? a : b))', 'if ((c ? a : b) || gB == 0)')):
        assert _fold(_shape_body(cond_a=guard))[0] == expected


def test_loose_guard_soundness_counterexample_is_not_folded():
    """c=true, a=false, gB=0 used to flip the answer (r18-t88 F1).

    Original: `if (!(c ? a : b)) { if (gB != 0) return true; } return false;`
    enters the outer arm, fails the inner one, so it returns false. The naive
    head `c ? a : b || gB == 0` parses as `c ? a : (b || gB == 0)`, so the same
    assignment skips the guard and returns true. The shipped rule declines.
    """
    c, a, b, gB = True, False, False, 0
    enters_outer = not (a if c else b)
    enters_inner = gB != 0
    assert enters_outer and not enters_inner       # original -> return false
    naive_folded_condition = a if c else (b or gB == 0)
    assert naive_folded_condition is False         # folded -> return true
    body = _shape_body(cond_a='!(c ? a : b)')
    assert _fold(body) == body                     # decline preserves answer

    ts = pytest.importorskip('tree_sitter')
    tsc = pytest.importorskip('tree_sitter_c_sharp')
    parser = ts.Parser(ts.Language(tsc.language()))
    tree = parser.parse(
        b'class C{bool F(){if (c ? a : b || gB == 0) return false; return true;}}')
    stack, cond = [tree.root_node], None
    while stack:
        node = stack.pop()
        if node.type == 'if_statement':
            cond = node.child_by_field_name('condition')
            break
        stack.extend(node.children)
    assert cond is not None and cond.type == 'conditional_expression'
    assert cond.child_by_field_name('alternative').type == 'binary_expression'


def test_declines_impure_shift_assignment_guards():
    for guard in ('(gC <<= 1) != 0', '(gC >>= 1) != 0',
                  '!(gC <<= 1)', '!(gC >>= 1)'):
        body = (_shape_body(cond_a=guard) if guard.startswith('!(')
                else _shape_body(cond_b=guard))
        assert _fold(body) == body
    # Pure shifts/comparisons are still invertible; the decline is narrow.
    assert _fold(_shape_body(cond_b='(gC << 1) != 0'))[0] == \
        'if (gA || (gC << 1) == 0)'
