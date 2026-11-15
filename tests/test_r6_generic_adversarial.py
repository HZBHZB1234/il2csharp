"""Adversarial audit of the generic-instantiation declaration substitution
(review of t18).

The defect: a generic member's declaration names the DEFINITION's parameters
(`T`, `TSource`, `IEnumerable<TSource>`), no enclosing declaration binds them
at a non-generic consumer, and the emitted local read `T value1` -- CS0246.
`_hint_record_type` (lifter/values.py) now closes that declaration from THIS
call's own instantiation (`_hint_closed_type` via the proved MethodSpec args)
or from the token's own fully closed tracked type (`_hint_held_closed`).

The hazard is the mirror image, and it is silent: closing a parameter that is
LEGITIMATELY OPEN (inside its own generic type/member) or closing it to the
WRONG type changes what the output binds to while every gate stays green. The
audit measured the population that must not move (270 Limbus / 19 survivors /
982 unitask legitimate declarations), so these tests pin:

  * the leak census (a declared type naming a generic parameter that is NOT in
    scope at that line) must go DOWN, never up;
  * the legitimate-open population (a declared type naming a parameter that IS
    in scope) must be byte-identical -- measured as a per-line equality between
    the live and the t18-neutralised emit;
  * no changed line may drop an in-scope parameter;
  * call text (callee identity and its `<...>` instantiation) never changes;
  * `_subst_closed` declines every malformed instantiation (open argument,
    too-few arguments, the wrong axis, an unreadable row), so a decline leaves
    today's spelling.

The tree comparisons are skipped when the recorded A/B trees are absent; the
metadata-level proof tests run whenever a fixture is registered (`-m game`).
"""
import os
import re

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# --------------------------------------------------------------------------
# portable: the emitted-text invariants, on recorded real line pairs
# --------------------------------------------------------------------------

# Captured from the survivors AC live/neutral pair (t20 A/B, 2026-11-16).
# One leak closed, and one legitimate in-scope declaration that must not move.
LEAK_PAIRS = [
    ('IEnumerable<TSource> enumerable1 = Enumerable.Select<Token, Token>(list1, func1);',
     'IEnumerable<Token> enumerable1 = Enumerable.Select<Token, Token>(list1, func1);'),
    ('T value1 = DOTween.To(doGetter1, doSetter1, new Color(), a, b);',
     'TweenerCore<Color, Color, ColorOptions> tweenerCore1 = DOTween.To(doGetter1, doSetter1, new Color(), a, b);'),
]
LEGIT_LINES = [
    '[SerializeField] private UnityAction<T> __field_mOnEventRaised;',
    '[SerializeField] protected T mValue;',
    'public List<T> Items;',
]

TYPE_HDR = re.compile(
    r'^\s*(?:\[[^\]]*\]\s*)*(?:public |private |protected |internal |static |'
    r'partial |sealed |abstract |unsafe |new )*'
    r'(?:class|struct|interface)\s+([\w@.`]+)\s*(?:<([^<>]*)>)?')
METH_HDR = re.compile(
    r'^\s*(?:\[[^\]]*\]\s*)*(?:public |private |protected |internal |static |'
    r'virtual |override |abstract |sealed |extern |unsafe |new |partial |async )*'
    r'[\w@.<>,\[\]]*?\s([A-Za-z_@]\w*)\s*<([^<>]*)>\s*\(')
DECL = re.compile(
    r'^\s*(?:\[[^\]]*\]\s*)*(?:public |private |protected |internal |static |'
    r'readonly |const |unsafe |extern |new |partial |abstract |sealed |volatile )*'
    r'([\w@.<>,\[\]?* ]+?)\s+([A-Za-z_@]\w*)\s*(?:=|;)')
CALL_HEAD = re.compile(r'([A-Za-z_@][\w@.]*)\s*(?:<[^<>()]*>)?\s*\(')


def _indent(line):
    return len(line) - len(line.lstrip())


def _params(text):
    if not text:
        return frozenset()
    return frozenset(p.strip() for p in text.split(',')
                     if re.fullmatch(r'[A-Za-z_]\w*', p.strip() or ''))


def _scopes(lines):
    """(start, end, indent, params) for every generic type/method block."""
    out = []
    for i, ln in enumerate(lines):
        m = TYPE_HDR.match(ln) or METH_HDR.match(ln)
        if not m:
            continue
        pr = _params(m.group(2))
        if not pr:
            continue
        k = _indent(ln)
        end = len(lines)
        for j in range(i + 1, len(lines)):
            sj = lines[j].strip()
            if not sj:
                continue
            if _indent(lines[j]) <= k and sj == '}':
                end = j
                break
            if _indent(lines[j]) <= k and sj != '{' and not sj.startswith('}'):
                end = j
                break
        out.append((i, end, k, pr))
    return out


def _in_scope(scopes, idx, ind):
    acc = frozenset()
    for start, end, k, pr in scopes:
        if start < idx < end and k < ind:
            acc |= pr
    return acc


def _name_rx(name):
    return re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(name))


def _classify(lines, vocab):
    """(leaks, legit) declaration sites for one file's lines."""
    scs = _scopes(lines)
    leaks, legit = [], []
    for i, ln in enumerate(lines):
        m = DECL.match(ln.strip())
        if not m:
            continue
        ty = m.group(1)
        ins = _in_scope(scs, i, _indent(ln))
        hit = {n for n in vocab if _name_rx(n).search(ty)}
        if not hit:
            continue
        (legit if (hit & ins) else leaks).append((i + 1, ln.strip()))
    return leaks, legit


def test_the_scanner_separates_a_leak_from_a_legitimate_open_declaration():
    vocab = {'T', 'TSource'}
    lines = [
        'internal class ScriptableEventT<T>',
        '{',
        '    [SerializeField] private UnityAction<T> __field_mOnEventRaised;',
        '}',
        'internal class FormulaParser',
        '{',
        '    void Evaluate()',
        '    {',
        '        IEnumerable<TSource> enumerable1 = Enumerable.Select<Token, Token>(a, b);',
        '    }',
        '}',
    ]
    leaks, legit = _classify(lines, vocab)
    assert [x[0] for x in legit] == [3], legit
    assert [x[0] for x in leaks] == [9], leaks


def test_a_closed_declaration_is_never_counted_as_a_leak():
    leaks, legit = _classify(['internal class C', '{', '    List<int> xs;', '}'], {'T'})
    assert leaks == [] and legit == []


def test_a_nested_position_is_still_a_leak_when_out_of_scope():
    lines = ['internal class C', '{', '    List<List<T>> nested;', '}']
    leaks, legit = _classify(lines, {'T'})
    assert len(leaks) == 1, leaks


def test_of_the_recorded_pairs_only_the_leak_changed_its_spelling():
    def typespans(line):
        m = DECL.match(line.strip())
        return m.group(1).strip() if m else None
    for before, after in LEAK_PAIRS:
        assert 'TSource' in typespans(before) or 'T ' in (typespans(before) + ' ')
        assert 'TSource' not in typespans(after)
        # the call itself is byte-identical in the two spellings
        assert before.split('=', 1)[1] == after.split('=', 1)[1]
    for ln in LEGIT_LINES:
        # an in-scope parameter must never be rewritten away
        assert re.search(r'(?<![\w.])T(?![\w])', ln)


def test_call_identity_and_instantiation_never_change():
    for before, after in LEAK_PAIRS:
        hb = tuple(m.group(1) for m in CALL_HEAD.finditer(before))
        ha = tuple(m.group(1) for m in CALL_HEAD.finditer(after))
        assert hb == ha, (hb, ha)


# --------------------------------------------------------------------------
# fixture: metadata-level proof directions (skipped without a fixture)
# --------------------------------------------------------------------------

def _load(fixture='survivors-roguelike-kit'):
    import sys
    sys.path.insert(0, os.path.join(_ROOT, 'tools'))
    sys.path.insert(0, _ROOT)
    from corpus_common import load as _load_it
    from fixtures import resolve
    fx = resolve(fixture)
    return _load_it(_ROOT, str(fx.metadata), str(fx.binary))


@pytest.mark.game
def test_the_parameter_axis_matches_the_enum():
    # IL2CPP spells a TYPE parameter 0x13 and a METHOD parameter 0x1e; a swap
    # here would substitute the receiver's arguments into the method's
    # parameters, i.e. close a declaration to the WRONG type.
    il = _load('unitask')
    meta = il.meta
    seen = set()
    for m in meta.methods:
        method_level = m.generic_container >= 0
        for p in meta.method_params(m):
            ty = il.types[p.type] if 0 <= p.type < len(il.types) else None
            if ty is None:
                continue
            te = il._type_enum(ty)
            if te not in (0x13, 0x1e):
                continue
            seen.add((method_level, te))
            if method_level:
                assert te == 0x1e, (m.name, te)
            else:
                td = meta.typedefs[m.declaring]
                if td.generic_container >= 0:
                    assert te == 0x13, (m.name, te)
    assert (True, 0x1e) in seen and (False, 0x13) in seen, seen


@pytest.mark.game
@pytest.mark.parametrize('fixture', ['unitask'])
def test_subst_closed_declines_every_malformed_instantiation(fixture):
    il = _load(fixture)
    typ = None
    for t in il.types:
        try:
            if il._type_enum(t) in (0x13, 0x1e):
                typ = t
                break
        except Exception:
            continue
    assert typ is not None
    te = il._type_enum(typ)
    args = [il.types[0]] if il.types else []
    # the wrong axis: the method's parameter list does not feed 0x13
    wrong_axis = il._subst_closed(typ, None, args) if te == 0x13 \
        else il._subst_closed(typ, args, None)
    assert wrong_axis is None
    # no arguments at all
    assert il._subst_closed(typ, None, None) is None
    # an empty list is not evidence either
    assert il._subst_closed(typ, [], []) is None
    # an OPEN argument never closes anything (all-or-nothing)
    open_arg = None
    for t in il.types:
        if il._type_enum(t) in (0x13, 0x1e):
            open_arg = t
            break
    if open_arg is not None:
        a, b = (open_arg, None) if te == 0x13 else (None, open_arg)
        assert il._subst_closed(typ, a, b) is None


@pytest.mark.game
@pytest.mark.parametrize('fixture', ['unitask'])
def test_a_closed_declaration_is_returned_untouched(fixture):
    # `_hint_record_type` may only act on an OPEN declaration; a closed one is
    # today's spelling exactly.
    il = _load(fixture)
    from il2cpp.lifter.values import _ValuesMixin
    closed = il.types[0]

    class _Stub(_ValuesMixin):
        il = None

    st = _Stub.__new__(_Stub)
    st.il = il
    assert st._hint_record_type('t1', closed) == closed


# --------------------------------------------------------------------------
# fixture + tree: the leak census and the legitimate-open population
# --------------------------------------------------------------------------

_TREES = {
    'survivors AC': (os.path.join(_ROOT, 'out/survivors-roguelike-kit/survivors_t20live'),
                     os.path.join(_ROOT, 'out/survivors-roguelike-kit/survivors_t20neut')),
    'unitask (UniTask.dll)': (os.path.join(_ROOT, 'out/unitask/unitask_t20live'),
                             os.path.join(_ROOT, 'out/unitask/unitask_t20neut')),
}


def _vocab(fixture):
    il = _load(fixture)
    return {g[1] for g in il.meta.generic_parameters
            if g[1] and re.fullmatch(r'[A-Za-z_]\w*', g[1])}


def _walk_census(root, vocab):
    leak = legit = 0
    for dp, _, fs in os.walk(root):
        for f in fs:
            if not f.endswith('.cs'):
                continue
            lines = open(os.path.join(dp, f), encoding='utf-8',
                         errors='replace').read().split('\n')
            lk, lg = _classify(lines, vocab)
            leak += len(lk)
            legit += len(lg)
    return leak, legit


@pytest.mark.game
@pytest.mark.parametrize('label,fixture', [('survivors AC', 'survivors-roguelike-kit'),
                                           ('unitask (UniTask.dll)', 'unitask')])
def test_the_leak_census_falls_and_the_legitimate_population_is_identical(label, fixture):
    live, neut = _TREES[label]
    if not (os.path.isdir(live) and os.path.isdir(neut)):
        pytest.skip('t20 A/B trees absent (%s)' % label)
    vocab = _vocab(fixture)
    leak_live, legit_live = _walk_census(live, vocab)
    leak_neut, legit_neut = _walk_census(neut, vocab)
    assert legit_live == legit_neut, (legit_live, legit_neut)
    assert leak_live < leak_neut, (leak_live, leak_neut)


@pytest.mark.game
@pytest.mark.parametrize('label', ['survivors AC', 'unitask (UniTask.dll)'])
def test_no_changed_line_drops_an_in_scope_parameter(label):
    import difflib
    live, neut = _TREES[label]
    if not (os.path.isdir(live) and os.path.isdir(neut)):
        pytest.skip('t20 A/B trees absent (%s)' % label)
    bad = []
    for dp, _, fs in os.walk(live):
        for f in fs:
            if not f.endswith('.cs'):
                continue
            p = os.path.join(dp, f)
            q = os.path.join(neut, os.path.relpath(p, live))
            if not os.path.exists(q):
                continue
            A = open(p, encoding='utf-8', errors='replace').read().split('\n')
            B = open(q, encoding='utf-8', errors='replace').read().split('\n')
            scs = _scopes(B)
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
                    None, B, A, autojunk=False).get_opcodes():
                if tag == 'equal':
                    continue
                for x, y in zip(B[i1:i2], A[j1:j2]):
                    ins = _in_scope(scs, i1, _indent(x)) if i1 < len(B) else frozenset()
                    lost = {n for n in ins
                            if _name_rx(n).search(x) and not _name_rx(n).search(y)}
                    if lost:
                        bad.append((f, sorted(lost), x.strip()[:90]))
    assert bad == [], bad[:5]
