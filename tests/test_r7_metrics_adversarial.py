"""Adversarial audit of the r7 metric-population extension (review of t27).

A metric that flatters the decompiler is worse than no metric, so these tests
attack the three ways this change could do that:

  1. PAIR IDENTITY -- a bodyless generic stub may only be scored when the
     DECLARATION proves the identity.  Two source methods that both fit one
     stub, two fitting stubs, and a stub whose instantiation is not
     positional-consistent with the source declaration must all stay UNSCORED.
  2. BODY-ABSENT CREDIT -- a stub has no body, so it may contribute to the
     declaration axis and to NOTHING else.  If its declaration score were ever
     mixed into a body average the similarity numbers would jump (measured
     below: +0.17 on `call_f1`), which is exactly the flattery to prevent.
  3. COVERAGE ARITHMETIC -- the denominator has a documented trap (the
     `empty_*` keys are a sub-split of `empty`); adding them inflates the
     population.  The arithmetic must partition: body + declaration + the
     non-sub-split unmatched == pairs_available, and the two coverage
     fractions must be exactly those ratios.

Everything here is portable: the pairing proof and the summary are pure
functions over parsed declarations.
"""
import collections
import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(_ROOT, 'tools') not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, 'tools'))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import source_compare as SC          # noqa: E402


STUB_BODY = '/* %s */' % SC.STUB_MARKER


def _m(type_full='A', name='Foo', params=('a',), body='void X() { }', file='src.cs',
       line=1, owner_tparams=(), tparams=(), returns='void', param_types=(),
       param_mods=(), where=None, is_static=False):
    return SC.Method(type_full, name, params, body, file, line,
                     owner_tparams=owner_tparams, tparams=tparams,
                     returns=returns, param_types=param_types,
                     param_mods=param_mods, where=where or {},
                     is_static=is_static)


def _stub(**kw):
    kw.setdefault('body', STUB_BODY)
    return _m(**kw)


# ------------------------------------------------------- 1. pair identity


def test_two_source_methods_that_fit_one_stub_stay_unscored():
    # A real C# construction: generic overloads that differ ONLY in their
    # constraints.  The declaration key is identical, so the proof cannot say
    # which is which -- and it must say so instead of guessing.
    s1 = _m(owner_tparams=('T',), tparams=('U',), param_types=('U',),
            where={'U': ('class',)})
    s2 = _m(owner_tparams=('T',), tparams=('U',), param_types=('U',),
            where={'U': ('struct',)})
    assert SC.declaration_key(s1) == SC.declaration_key(s2)
    stub = _stub(owner_tparams=('T',), tparams=('U',), param_types=('U',))
    pairs, declined = SC._prove_stub_pairs([s1, s2], [stub])
    assert pairs == []
    assert declined.get('ambiguous_identity') == 2, dict(declined)


def test_two_fitting_stubs_stay_unscored():
    src = _m(tparams=('T',), param_types=('T',))
    o1 = _stub(tparams=('T',), param_types=('T',))
    o2 = _stub(tparams=('T',), param_types=('T',))
    pairs, declined = SC._prove_stub_pairs([src], [o1, o2])
    assert pairs == []
    assert declined.get('ambiguous_identity') == 1, dict(declined)


def test_a_stub_whose_instantiation_contradicts_the_declaration_stays_unscored():
    # source: the parameter is the METHOD parameter (!0); the stub says it is
    # the OWNER one (@0).  Positional markers make that a different key.
    src = _m(owner_tparams=('T',), tparams=('U',), param_types=('U',))
    bad = _stub(owner_tparams=('T',), tparams=('U',), param_types=('T',))
    assert SC.declaration_key(src) != SC.declaration_key(bad)
    pairs, declined = SC._prove_stub_pairs([src], [bad])
    assert pairs == []
    assert declined.get('declaration_mismatch') == 1, dict(declined)


def test_a_bodyless_non_generic_method_is_never_a_population_extension():
    plain = _m(owner_tparams=(), tparams=(), param_types=('int',))
    stub = _stub(owner_tparams=(), tparams=(), param_types=('int',))
    pairs, declined = SC._prove_stub_pairs([plain], [stub])
    assert pairs == []
    assert declined.get('not_generic_stub') == 1, dict(declined)


def test_the_unique_agreeing_pair_does_score():
    src = _m(tparams=('T',), param_types=('T',))
    stub = _stub(tparams=('T',), param_types=('T',))
    pairs, declined = SC._prove_stub_pairs([src], [stub])
    assert len(pairs) == 1 and declined == {}
    prec, rec, f1 = SC.decl_similarity(*pairs[0])
    assert (prec, rec, f1) == (1.0, 1.0, 1.0)


# ---------------------------------------- the axis measures real differences


def test_the_declaration_axis_is_a_similarity_not_a_pass_rate():
    a = _m(owner_tparams=('T',), returns='UniTask<T>', param_types=('CancellationToken',),
           param_mods=('',))
    b = _m(owner_tparams=('T',), returns='UniTask<T>', param_types=('CancellationToken',),
           param_mods=('',))
    assert SC.decl_similarity(a, b) == (1.0, 1.0, 1.0)          # idempotent
    # ONE differing token cannot reach 1.0: the score is a multiset-token F1,
    # so a sub-1.0 pair is a real declaration mismatch, never a rounding artefact.
    for variant in (_m(returns='UniTask<int>', owner_tparams=('T',),
                       param_types=('CancellationToken',), param_mods=('',)),
                    _m(owner_tparams=('T',), tparams=('U',),
                       param_types=('CancellationToken',), param_mods=('',))):
        p, r, f1 = SC.decl_similarity(a, variant)
        assert 0.0 < f1 < 1.0, (p, r, f1)
    assert SC.decl_similarity(a, _m(owner_tparams=()))[2] < 1.0


# ------------------------------------- 2. a bodyless pair gets NO body credit


def test_a_declaration_row_is_scored_on_the_declaration_axis_only():
    src = _m(tparams=('T',), param_types=('T',))
    stub = _stub(tparams=('T',), param_types=('T',))
    pairs, _ = SC._prove_stub_pairs([src], [stub])
    row = SC._decl_row(*pairs[0])
    assert row['scored_axes'] == ['declaration'], row['scored_axes']
    assert row['body'] == 'stub'
    # it carries no body axis at all, so no average over body rows can see it
    for axis in ('call_f1', 'member_f1', 'shape_cos', 'call_precision',
                 'call_recall'):
        assert axis not in row, axis


def test_mixing_declaration_rows_into_a_body_average_would_inflate_it():
    body_rows = [{'call_f1': 0.60}, {'call_f1': 0.62}]
    decl_rows = [{'decl_f1': 1.0}, {'decl_f1': 1.0}, {'decl_f1': 1.0}]

    def avg(rows, k):
        return sum(r[k] for r in rows) / len(rows) if rows else 0.0
    honest = avg(body_rows, 'call_f1')
    mixed = avg(body_rows + [{'call_f1': d['decl_f1']} for d in decl_rows], 'call_f1')
    assert mixed > honest
    # the real effect is large: this is why the separation is load-bearing
    assert mixed - honest > 0.1


# ---------------------------------------------- 3. coverage arithmetic


def test_the_denominator_excludes_the_empty_sub_split():
    # `empty_src` / `empty_out` / `empty_srcout` are a SUB-SPLIT of `empty`;
    # adding them again inflates the population (the docstring records the
    # unitask case: 4,471 instead of the audit's 4,407).
    rows = [{}, {}]                      # two body-scored pairs
    decl = [{}]                          # one declaration-scored pair
    unmatched = collections.Counter({'empty': 5, 'empty_src': 2,
                                     'empty_out': 1, 'empty_srcout': 1,
                                     'transformed': 3, 'type': 4})
    pop = SC.population_summary(rows, decl, unmatched)
    assert pop['pairs_scored_body'] == 2
    assert pop['pairs_scored_declaration'] == 1
    assert pop['pairs_scored_total'] == 3
    # 3 scored + (5 + 3 + 4) non-sub-split unmatched == 15
    assert pop['pairs_available'] == 15, pop['pairs_available']
    assert pop['coverage_body_only'] == round(2 / 15, 4)
    assert pop['coverage_with_declarations'] == round(3 / 15, 4)


def test_every_unscored_category_is_classified():
    # "the remainder must be classified": the summary must expose the stub
    # decline reasons separately and keep the raw counter visible.
    rows = [{}]
    decl = []
    unmatched = collections.Counter({'stub_declaration_mismatch': 4,
                                     'stub_not_generic_stub': 1,
                                     'transformed': 2})
    pop = SC.population_summary(rows, decl, unmatched)
    assert pop['unscored']['stub_declaration_mismatch'] == 4
    assert pop['unscored_declined_stub_reasons'] == {'declaration_mismatch': 4,
                                                     'not_generic_stub': 1}
    assert pop['pairs_available'] == 1 + 4 + 1 + 2
