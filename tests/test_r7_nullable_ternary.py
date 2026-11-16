"""r7/t56: the `?` of a nullable TYPE is never a ternary mark.

Round 7's nullable spelling (`int?`, `Foo<int?>`) exposed a disagreement
between the two text-pass helpers that ask "is this `?` a select arm?":

  * `_fix_select` APPENDS ` : default` to the lifter's no-false-arm select
    `(c ? Y)`.  It only skipped `??`, `?.` and `?[`, so it read the `?` of
    `typeof(int?)` as a select mark and produced `typeof(int? : default)`
    (40 mscorlib syntax errors at CultureNotFoundException.cs:140,143,145,170
    and RuntimeParameterInfo.cs:38,44: CS1026/CS1002/CS1503/CS1001/CS1003/
    CS1525).
  * `_strip_dangling_default` (inside `_render`) REMOVES a `: default` that no
    live `?` governs, and already excluded a nullable suffix by its follower.

Both now ask ONE predicate, `_closes_nullable_type`: a nullable suffix is
followed by the token that closes its type (`)`, `>`, `]`, `,`, `;`, `=`,
`.`, `:`, `[`, or end of line), while a ternary's `?` is followed by the first
token of its true arm (an identifier, literal, `(`, `!`, `-`, `~`).
"""
import inspect

import pytest

import il2cpp.dec.textpass as tp
from il2cpp import Decompiler


def renderer():
    """The line renderer both passes live in, on a bare instance."""
    return Decompiler.__new__(Decompiler)


def render(line):
    return renderer()._render([line])[0]


def render_body(line):
    """The whole rendered body, joined -- `_render` wraps pointer lines in
    its own `unsafe { }` block, so a single-line slice is not enough."""
    return '\n'.join(renderer()._render([line]))


def fix_select(line):
    return renderer()._fix_select(line)


# ------------------------------------------------------- the shared predicate
@pytest.mark.parametrize('text,idx,expected', [
    ('typeof(int?)', 10, True),           # ')'
    ('(int?)v', 4, True),                 # ')'
    ('Foo<int?>(x)', 7, True),            # '>'
    ('Foo<Bar<int?>>', 11, True),         # '>' (nested generic argument)
    ('int?[] a;', 3, True),               # '['
    ('x is int?;', 8, True),              # ';'
    ('int? : default', 3, True),          # ':' -- the broken shape itself
    ('int?', 3, True),                    # end of line
    ('(c ? y)', 3, False),                # a real select: follower 'y'
    ('(c ? (a + b))', 3, False),          # follower '('
    ('(c ? -1)', 3, False),               # follower '-'
    ('(c ? !f)', 3, False),               # follower '!'
    ('a?[0]', 1, True),                   # `?[` -- the follower rule sees
])                                         # '[' and calls it a type suffix;
                                           # `_fix_select` keeps its own
                                           # explicit `?[`/`?.` guard FIRST, so
                                           # the null-indexer stays safe.
def test_closes_nullable_type(text, idx, expected):
    assert tp._closes_nullable_type(text, idx) is expected


def test_null_indexer_and_member_stay_out_of_the_predicate():
    """`?[`/`?.` are handled by their own guard, not by the type rule."""
    assert tp._closes_nullable_type('a?[0]', 1) is True     # follower '['
    assert fix_select('o = a?[0];') == 'o = a?[0];'
    assert fix_select('o = a?.B;') == 'o = a?.B;'


# --------------------------------------------- the defect, at every nesting
@pytest.mark.parametrize('line', [
    'System.Type type1 = System.Type.GetTypeFromHandle(typeof(int?));',
    'System.Type type1 = System.Type.GetTypeFromHandle(typeof(System.Decimal?));',
    'System.Type type1 = System.Type.GetTypeFromHandle(typeof(System.DateTime?));',
    'object o = sub_1801c0880(a, typeof(int?), &s_20);',
    'object o = (int?)v;',
    'bool b = v is int?;',
    'int?[] a = b;',
    'object o = Foo<int?>(x);',
    'object o = Foo<Bar<int?>>(x);',
    'object o = (cond ? typeof(int?) : default);',
])
def test_nullable_spelling_never_gets_a_false_arm(line):
    """The rendered line is byte-identical: no ` : default` appears."""
    out = render(line)
    assert '? : default' not in out
    assert out == line


def test_pointer_deref_keeps_the_nullable_typeof():
    """`_unsafify` may reshape the deref, but the type must stay `int?`."""
    out = render_body('object o = ((byte*)typeof(int?) + 0x40)[0];')
    assert '? : default' not in out
    assert 'typeof(int?)' in out


# ------------------------------- and the select pass still does its own job
@pytest.mark.parametrize('line,expected', [
    ('if ((flag ? obj5))', 'if ((flag ? obj5 : default))'),
    ('o = (c ? A.B(x) : default);', 'o = (c ? A.B(x) : default);'),
    ('o = (c ? A.B(x));', 'o = (c ? A.B(x) : default);'),
    ('o = (c ? -1);', 'o = (c ? -1 : default);'),
    # a REAL select whose true arm is a nullable `typeof`: the outer mark is
    # still a mark, only the inner type suffix is skipped
    ('o = (flag ? typeof(int?));', 'o = (flag ? typeof(int?) : default);'),
])
def test_real_selects_still_receive_the_false_arm(line, expected):
    out = render(line)
    assert ': default' in out
    assert out == expected


def test_completed_ternary_with_nullable_arms_untouched():
    line = ('string s = ((t.getClass() == typeof(string)) ? t : 0);'
            ' object u = flag ? (int?)v : default;')
    out = render(line)
    assert '? : default' not in out


# ------------------------------------------------- one predicate, both passes
def test_fix_select_and_strip_share_the_predicate():
    """Source-level pin: the same helper answers the question in both."""
    assert '_closes_nullable_type' in inspect.getsource(
        tp._TextPassMixin._fix_select)
    # `_strip_dangling_default` is nested inside `_render`
    assert '_closes_nullable_type' in inspect.getsource(
        tp._TextPassMixin._render)


@pytest.mark.parametrize('line', [
    'System.Type type1 = System.Type.GetTypeFromHandle(typeof(int?));',
    'object o = (int?)v;',
    'object o = Foo<int?>(x);',
    'o = (flag ? obj5);',
    'o = (c ? A.B(x));',
    'int?[] a = b;',
])
def test_the_two_passes_agree(line):
    """What `_fix_select` adds, `_strip_dangling_default` must not remove."""
    out = render(line)
    assert out.count('?') == line.count('?')
    if '? : default' not in line:
        assert '? : default' not in out
    # the raw select still gets exactly one false arm
    if line == 'o = (flag ? obj5);':
        assert out.count(': default') == 1


# ----------------------------------------------------------- revert pin
def test_neutralising_the_predicate_reproduces_the_defect(monkeypatch):
    """Reverting the fix IS this patch -- and the tests above fail."""
    line = 'System.Type type1 = System.Type.GetTypeFromHandle(typeof(int?));'
    assert render(line) == line
    monkeypatch.setattr(tp, '_closes_nullable_type', lambda s, i: False)
    assert render(line) == (
        'System.Type type1 = System.Type.GetTypeFromHandle'
        '(typeof(int? : default));')
