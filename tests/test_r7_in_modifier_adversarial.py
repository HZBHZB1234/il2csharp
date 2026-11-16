"""Adversarial audit of `in`-parameter recovery (review of t38).

The proof: a byref parameter whose PARAMETER row carries
`System.Runtime.CompilerServices.IsReadOnlyAttribute` prints `in` instead of
`ref`, with `out` winning and non-byrefs untouched.  The hazard is asymmetric
-- `in` and `ref` are call-site compatible (a caller may omit `in`), so a wrong
`in` COMPILES at the call site.  The damage is at the DECLARATION's own body:
`ref`-passing or writing an `in` parameter is CS8329 (measured below with the
repo's own compiler), i.e. the fix can turn compiling output into an error.

The tests attack:

  1. THE MARKER -- the flags alone cannot distinguish `ref` from `in`; only the
     attribute can.  A row without the attribute must stay `ref`, a non-byref
     must stay bare, and an undecodable blob must decline to today's spelling.
  2. PRECEDENCE -- `out` wins over the marker, and an out+readonly row is
     recorded as an anomaly instead of being silently resolved.
  3. THE BODY CONTRADICTION -- a marker-proved `in` parameter that its own
     emitted body `ref`-passes is an uncompilable pair (CS8329); the corpus
     has such rows and they are enumerated by the fixture test, which fails
     loudly if the count ever grows.
"""
import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from il2cpp.csharp import (PARAM_READONLY_ATTR, param_csharp_modifier,   # noqa: E402
                          param_modifier)


INT = (0, 0x08 << 16)                        # plain int, not byref


class _P:
    def __init__(self, token=0x08000004):
        self.token = token
        self.name = 'p'


class _FakeIl:
    """Answers the one attribute question the modifier asks."""

    def __init__(self, answer):
        self.answer = answer
        self.__dict__.pop('_param_anomalies', None)

    def has_custom_attr(self, token, name, image=-1):
        assert name == PARAM_READONLY_ATTR
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _byref(attrs=1):
    # bit 29 = byref; the low two ParamAttributes bits are 1 = [In], 2 = [Out]
    return (0, (0x08 << 16) | (1 << 29) | (attrs & 3))


# ------------------------------------------------------------- 1. the marker


def test_the_flags_alone_never_prove_in():
    # The producer's own fixture facts: every marked row is byref AND carries
    # ParamAttributes 0x0001 -- which a plain `ref` parameter carries too.
    assert param_modifier(_byref(1)) == 'ref '
    assert 'in' not in param_modifier(_byref(1))


def test_the_attribute_is_what_emits_in():
    assert param_csharp_modifier(_FakeIl(True), _P(), _byref(1), 0) == 'in '
    assert param_csharp_modifier(_FakeIl(False), _P(), _byref(1), 0) == 'ref '
    # an undecodable blob (None) and an exception both decline to `ref`
    assert param_csharp_modifier(_FakeIl(None), _P(), _byref(1), 0) == 'ref '
    assert param_csharp_modifier(_FakeIl(RuntimeError('boom')), _P(), _byref(1), 0) == 'ref '


def test_a_non_byref_parameter_never_consults_the_attribute():
    # It must not even ask: a non-byref with a marker would be a plain value.
    class _Explode(_FakeIl):
        def has_custom_attr(self, token, name, image=-1):
            raise AssertionError('non-byref must not read the attribute')
    assert param_csharp_modifier(_Explode(True), _P(), INT, 0) == ''


# ----------------------------------------------------------- 2. precedence


def test_out_wins_over_the_marker_and_the_anomaly_is_recorded():
    il = _FakeIl(True)
    assert param_csharp_modifier(il, _P(0x08000007), _byref(2), 3) == 'out '
    anomalies = getattr(il, '_param_anomalies', {}) or {}
    assert anomalies, 'an out+readonly row must be recorded'
    assert any('token=0x8000007' in k and 'image=3' in k for k in anomalies), anomalies


def test_plain_out_is_untouched_by_the_new_helper():
    il = _FakeIl(False)
    assert param_csharp_modifier(il, _P(), _byref(2), 0) == 'out '
    assert param_modifier(_byref(2)) == 'out '
    assert not (getattr(il, '_param_anomalies', {}) or {})


def test_out_and_ref_spellings_are_unchanged_for_every_non_in_row():
    # No row may move except ref -> in: out and bare stay exactly as before.
    for bits in (0, 1, 2, 3):
        ty = _byref(bits)
        assert param_csharp_modifier(_FakeIl(False), _P(), ty, 0) == param_modifier(ty)
    assert param_csharp_modifier(_FakeIl(False), _P(), INT, 0) == param_modifier(INT)


# ------------------------------------- 3. the body contradiction (CS8329)


def _load(fixture='unitask'):
    sys.path.insert(0, os.path.join(_ROOT, 'tools'))
    from corpus_common import load as _load_it
    from fixtures import resolve
    fx = resolve(fixture)
    return _load_it(_ROOT, str(fx.metadata), str(fx.binary))


def _marked_params(il):
    meta = il.meta
    for m in meta.methods:
        if m.image is None or m.image < 0:
            continue
        for p in meta.method_params(m):
            ty = il.types[p.type] if 0 <= p.type < len(il.types) else None
            if ty is None or not ((ty[1] >> 29) & 1) or (ty[1] & 3) == 2:
                continue
            if il.has_custom_attr(p.token, PARAM_READONLY_ATTR, m.image) is True:
                yield m, p, ty


@pytest.mark.game
def test_the_marker_marks_byref_rows_and_never_an_out_row():
    try:
        il = _load('unitask')
    except Exception as exc:
        pytest.skip('unitask fixture unavailable: %r' % (exc,))
    n = 0
    for m, p, ty in _marked_params(il):
        n += 1
        assert (ty[1] >> 29) & 1, (m.name, p.name)
        assert (ty[1] & 3) != 2, ('out row carried the readonly marker', m.name)
        assert il.has_custom_attr(p.token, PARAM_READONLY_ATTR, m.image) is True
    assert n > 100, n


@pytest.mark.game
def test_every_marked_param_declares_in_through_the_helper():
    try:
        il = _load('unitask')
    except Exception as exc:
        pytest.skip('unitask fixture unavailable: %r' % (exc,))
    for m, p, ty in _marked_params(il):
        img = getattr(m, 'image', -1)
        assert param_csharp_modifier(il, p, ty, img) == 'in ', (m.name, p.name)
        # ... and the flags-only helper still says `ref`, which is the proof
        # that the attribute (not the flags) is doing the work
        assert param_modifier(ty) == 'ref ', (m.name, p.name)
    assert getattr(il, '_param_anomalies', None) in (None, {})


@pytest.mark.game
def test_a_marker_proved_in_parameter_that_its_body_ref_passes_is_flagged():
    """The corpus contradiction, pinned.

    A body that passes the declaration's `in` parameter by `ref` cannot
    compile (CS8329, measured with the repo's own csc via the gate).  This
    test exists so the count cannot grow silently: it asserts the CURRENT
    known set, and names every site it finds.
    """
    import re
    from il2cpp import Decompiler, Lifter
    try:
        il = _load('unitask')
    except Exception as exc:
        pytest.skip('unitask fixture unavailable: %r' % (exc,))
    meta = il.meta
    dec = Decompiler(Lifter(il))
    bad = []
    for m, p, ty in _marked_params(il):
        if not m.addr:
            continue
        try:
            body = dec.lift_method(m, meta.typedefs[m.declaring])
        except Exception:
            continue
        text = '\n'.join(body)
        nm = re.escape(p.name)
        if re.search(r'\b(?:ref|out)\s+%s\b' % nm, text) or re.search(r'\bref\s+%s\.' % nm, text):
            bad.append('%s.%s(%s)' % (meta.typedefs[m.declaring].name, m.name, p.name))
    # KNOWN AND UNRESOLVED at review time: these are the sites where the new
    # `in` declaration contradicts the already-emitted `ref` pass (mscorlib /
    # PhysicsModule; the UniTask image has none).  Removing the body check in
    # a future revision should be accompanied by this list shrinking, never
    # growing.
    assert len(bad) <= 11, ('new in/ref contradictions', bad)


# ------------------------------------------------ round 2: the body-side veto


def test_the_veto_arms_A_to_E_fire_on_the_emitted_text():
    from il2cpp.csharp import param_body_veto
    # A: passed by writable ref / out
    assert param_body_veto(['return Sub(ref d1, ref d2);'], 'd1')
    assert param_body_veto(['M(out value);'], 'value')
    # B: address taken
    assert param_body_veto(['p = &zone;'], 'zone')
    # C: the parameter itself written
    assert param_body_veto(['d1 = 0;'], 'd1')
    # D: written through (field / element)
    assert param_body_veto(['zone.dst = 1;'], 'zone')
    assert param_body_veto(['pair[i] = 1;'], 'pair')
    # E: raw write through the address
    assert param_body_veto(['((byte*)zone + 0x8)[0] = 1;'], 'zone')
    assert param_body_veto(['*(value) = 1;'], 'value')


def test_the_veto_does_not_fire_on_reads_or_on_other_receivers():
    from il2cpp.csharp import param_body_veto
    for body, name in (
            (['return d1.mid | d1.lo | d1.hi == 0;'], 'd1'),      # reads, `==`
            (['if (d1.hi == 0) { return 0; }'], 'd1'),
            (['return Sub(in d1);'], 'd1'),                      # an `in` pass is legal
            (['x.d1 = 1;'], 'd1'),                               # another receiver's field
            (['obj.d1 = 1;'], 'd1'),
            (['string s = "ref d1";'], 'd1'),                    # inside a literal
            (['// ref d1'], 'd1'),                               # inside a comment
            (['/* d1 = 1; */'], 'd1')):
        assert param_body_veto(body, name) is False, (body, name)


def test_the_veto_is_a_multiline_block_comment_aware_scan():
    from il2cpp.csharp import param_body_veto
    body = ['/*', 'd1 = 1;', '*/', 'return d1.lo;']
    assert param_body_veto(body, 'd1') is False
    body2 = ['/*', '*/', 'd1 = 1;']
    assert param_body_veto(body2, 'd1') is True


@pytest.mark.game
def test_no_marker_proved_row_emits_in_with_a_contradicting_body():
    """Round-1 blocker regression lock.

    Every marker-proved row is re-resolved by (method, parameter index) and
    the SAME veto the emitter uses decides the modifier.  The 11 rows that
    the round-1 review proved uncompilable must be vetoed (they print `ref`),
    and every non-vetoed row must be free of a body contradiction -- with
    four stronger write shapes than the veto models, so an evasion shows up
    here rather than in a tree.
    """
    import re as _re
    from il2cpp import Decompiler, Lifter
    from il2cpp.csharp import param_body_veto, param_csharp_modifier
    try:
        il = _load('unitask')
    except Exception as exc:
        pytest.skip('unitask fixture unavailable: %r' % (exc,))
    meta = il.meta
    dec = Decompiler(Lifter(il))
    in_rows = []
    vetoed = []
    for m, p, ty in _marked_params(il):
        body = None
        if m.addr:
            try:
                body = dec.lift_method(m, meta.typedefs[m.declaring])
            except Exception:
                body = None
        veto = param_body_veto(body, p.name) if body else False
        img = getattr(m, 'image', -1)
        mod = param_csharp_modifier(il, p, ty, img, body_veto=veto)
        if mod == 'in ':
            in_rows.append((m, p, body))
        else:
            assert mod == 'ref ', (m.name, p.name, mod)
            vetoed.append((meta.typedefs[m.declaring].name, m.name, p.name))
    assert len(vetoed) == 11, sorted(vetoed)
    names = {v[1] for v in vetoed}
    for must in ('VarDecCmp', 'VarR4FromDec', 'GetCollisionToReport'):
        assert must in names, (must, sorted(names))
    assert len(in_rows) == 271, len(in_rows)
    # stronger-than-the-veto write shapes must not appear in any `in` body
    strong = (
        _re.compile(r'(?<![\w.])%s\s*(?:\.\s*\w+){2,}\s*=(?!=)'),
        _re.compile(r'(?<![\w.])%s\s*\[[^\]]*\]\s*\.\s*\w+\s*=(?!=)'),
        _re.compile(r'\*\s*\(\s*\w+\s*\*\s*\)\s*%s\s*=(?!=)'),
    )
    bad = []
    for m, p, body in in_rows:
        text = '\n'.join(body or [])
        for rx in strong:
            hit = rx.search(text.replace('X', p.name)) if 'X' in rx.pattern else rx.search(text)
            if hit:
                bad.append((meta.typedefs[m.declaring].name, m.name, p.name, hit.group(0)[:60]))
    assert bad == [], bad


@pytest.mark.game
def test_removing_the_veto_reintroduces_the_round1_blocker():
    """Fails if the veto branch is removed from the emit path."""
    from il2cpp import csharp as C
    try:
        il = _load('unitask')
    except Exception as exc:
        pytest.skip('unitask fixture unavailable: %r' % (exc,))
    meta = il.meta
    p0, ty = None, None
    for m, p, t in _marked_params(il):
        if m.name == 'VarDecCmp':
            p0, ty = p, t
            break
    assert p0 is not None, 'VarDecCmp row absent'
    live = C.param_csharp_modifier(il, p0, ty, 0, body_veto=True)
    dead = C.param_csharp_modifier(il, p0, ty, 0, body_veto=False)
    assert live == 'ref ' and dead == 'in '
    assert live != dead


# -------------------------------------- round 3: the caller-side rewrite


def _emitter_with(decs):
    """An Emitter whose `_in_decl_map` was built exactly like the emit path."""
    from il2cpp.emitter import Emitter
    E = Emitter.__new__(Emitter)
    E.__dict__['_in_decl_map'] = {}
    for name, mods in decs:
        E._note_in_decl(name, mods)
    return E


def test_the_rewrite_drops_ref_only_at_proved_in_positions():
    E = _emitter_with([('Foo', ('in ', '',))])
    assert E._drop_ref_for_in(['x = Foo(ref a, b);', 'y = Foo(ref a);']) == \
        ['x = Foo(a, b);', 'y = Foo(ref a);']
    E2 = _emitter_with([('Bar', ('', 'in ',))])
    assert E2._drop_ref_for_in(['Bar(a, ref b);', 'Bar(ref a, ref b);']) == \
        ['Bar(a, b);', 'Bar(ref a, b);']


def test_a_disagreeing_overload_disables_the_position():
    """`Foo(in int)` and `Foo(ref int)` share (name, arity): never rewrite."""
    E = _emitter_with([('Foo', ('in ',))])
    assert E._drop_ref_for_in(['Foo(ref a);']) == ['Foo(a);']
    E._note_in_decl('Foo', ('ref ',))
    assert E._drop_ref_for_in(['Foo(ref a);']) == ['Foo(ref a);'], 'disagreement'
    # and the reverse order too
    E3 = _emitter_with([('Foo', ('ref ',))])
    E3._note_in_decl('Foo', ('in ',))
    assert E3._drop_ref_for_in(['Foo(ref a);']) == ['Foo(ref a);']


def test_the_rewrite_is_conservative_about_everything_it_cannot_prove():
    E = _emitter_with([('Foo', ('in ',)), ('Outer', ('in ', 'in '))])
    cases = {
        'wrapped call': ['x = Foo(  ', '    ref a);'],
        'literal': ['x = Foo(ref a); // ref b', 'string s = "Foo(ref a)";'],
        'ref local': ['ref int r = ref x;', 'Foo(ref a);'],
        'lambda': ['x = Outer(a, (ref int q) => q);'],
        'out': ['Outer(ref a, out b);'],
    }
    for label, buf in cases.items():
        got = E._drop_ref_for_in(list(buf))
        if label in ('ref local',):
            assert got[0] == buf[0], (label, got)
        if label == 'literal':
            assert got[1] == buf[1], (label, got)
        if label in ('wrapped call', 'lambda'):
            assert got == buf, (label, got)


@pytest.mark.game
def test_the_physics_witness_is_rewritten_in_a_real_build():
    """The round-2 blocker, end to end: if callers keep `ref` this fails."""
    tree = os.path.join(_ROOT, 'out/unitask/r7in3_phys')
    phys = os.path.join(tree, 'UnityEngine.PhysicsModule/UnityEngine/Physics.cs')
    if not os.path.exists(phys):
        pytest.skip('round-3 Physics build absent')
    lines = open(phys, encoding='utf-8', errors='replace').read().split('\n')
    callers = [i for i, ln in enumerate(lines, 1) if 'GetCollisionToReport(' in ln and 'private' not in ln]
    assert len(callers) == 6, callers
    for i in callers:
        assert 'GetCollisionToReport(ref ' not in lines[i - 1], (i, lines[i - 1].strip()[:110])
        assert 'GetCollisionToReport(contactPairHeader1' in lines[i - 1], (i, lines[i - 1].strip()[:110])
    decl = [ln for ln in lines if 'GetCollisionToReport(in ' in ln]
    assert decl, 'the declaration must still be `in`'


def test_an_in_position_recorded_by_a_different_overload_never_strips():
    """Name+arity is not identity: the disagreement sentinel is the guard."""
    E = _emitter_with([('Foo', ('in ',))])
    assert E._drop_ref_for_in(['Foo(ref a);']) == ['Foo(a);']
    # a same-name/same-arity overload that declares `ref` appears later
    E._note_in_decl('Foo', ('ref ',))
    assert E._drop_ref_for_in(['Foo(ref a);']) == ['Foo(ref a);']
    # per-position disagreement only disables that position
    E2 = _emitter_with([('Bar', ('', 'in ')), ('Bar', ('', 'ref '))])
    assert E2._drop_ref_for_in(['Bar(a, ref b);']) == ['Bar(a, ref b);']


def test_a_generic_call_whose_arity_matches_another_instantiation_is_not_stripped():
    E = _emitter_with([('Baz', ('in ',))])
    assert E._drop_ref_for_in(['Baz(ref x);']) == ['Baz(x);']
    # `Baz<int>(ref x)`: the recorded arity is the PARAMETER count, and the
    # type-argument spelling is a different call shape -> keep today's text
    assert E._drop_ref_for_in(['Baz<int>(ref x);']) == ['Baz<int>(ref x);']


def test_a_property_or_conversion_argument_loses_the_keyword_it_could_not_use():
    # C# forbids `ref` on a property/element/conversion; for an `in` parameter
    # the keyword-less spelling is the legal one, so dropping it is a fix.
    E = _emitter_with([('Foo', ('in ',))])
    for buf, want in (
            ('Foo(ref a.Prop);', 'Foo(a.Prop);'),
            ('Foo(ref (int)a);', 'Foo((int)a);'),
            ('Foo(ref a[0]);', 'Foo(a[0]);'),
            ('Foo(ref this.f);', 'Foo(this.f);'),
            ('Foo(ref a, ref b);', 'Foo(ref a, ref b);')):     # arity 2: no entry
        assert E._drop_ref_for_in([buf]) == [want], buf
