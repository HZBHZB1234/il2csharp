"""r7/t27: the metric population rule for generic-shared stub pairs.

A generic method (or a member of a generic type) has `addr == 0` in metadata:
IL2CPP compiles instantiations, never the open definition, so the decompiler
emits a DECLARATION and a `Method body was not recovered` stub instead of a
body.  Those pairs used to be excluded from the similarity population
entirely (unitask: 2,289 of 4,471 source-accounted pairs), which meant no
generics work could show up in the metric at all.

This file pins the rule that makes them scoreable, and pins the two things
that make it safe:

  * the identity proof -- `declaration_key` equality (owner generic arity,
    method generic arity, staticness, return shape, every parameter type
    shape, type parameters POSITIONAL) plus a unique 1:1 candidate inside the
    (type, name, arity) group.  Name or arity similarity is never a proof;
  * the axis separation -- a bodyless pair is scored on the DECLARATION axis
    only (`decl_f1`).  It is never credited (or charged) on `call_f1` /
    `member_f1` / `shape_cos`, so the body-scored population's numbers are
    bit-identical with and without the extension.

Every helper below is the production function; nothing here re-implements the
rule.
"""
import collections

import source_compare as sc


# --------------------------------------------------------------- helpers
def mk(name, param_types, *, owner_tp=(), tparams=(), returns='void',
       mods=None, body='{ Call(); }', type_full='NS.T', arity_names=None,
       is_static=False, where=None, ret_mod=''):
    """A `Method` with the declaration surface the rule reads."""
    names = arity_names if arity_names is not None else [
        'p%d' % i for i in range(len(param_types))]
    return sc.Method(type_full, name, names, body, 'f.cs', 1,
                     owner_tparams=owner_tp, tparams=tparams,
                     returns=returns, param_types=param_types,
                     param_mods=mods if mods is not None else [''] * len(param_types),
                     where=where, is_static=is_static, ret_mod=ret_mod)


def stub(name, param_types, **kw):
    kw.setdefault('body',
                  '{ throw new global::System.NotImplementedException'
                  '("Method body was not recovered."); }')
    return mk(name, param_types, **kw)


def indexed(src, tree):
    """{type: {(name, arity): [Method...]}} from a flat method list."""
    def build(methods):
        out = {}
        for m in methods:
            out.setdefault(m.type_full, {}).setdefault(
                (m.name, m.arity), []).append(m)
        return out
    return build(src), build(tree)


# ------------------------------------------------------- the shape algebra
def test_tuple_spellings_are_the_same_type():
    """`(A, B)` and `ValueTuple<A, B>` normalize to one shape."""
    tmap = {'T': '!0'}
    assert (sc._type_shape('(bool, T)', tmap)
            == sc._type_shape('ValueTuple<bool, T>', tmap)
            == sc._type_shape('System.ValueTuple<bool, T>', tmap))


def test_tuple_element_names_are_dropped():
    a = sc._type_shape('(bool IsCanceled, T Result)', {'T': '!0'})
    b = sc._type_shape('(bool, T)', {'T': '!0'})
    assert a == b


def test_eight_element_tuple_rest_encoding_is_the_same_type():
    """C# compiles `(T1..T8)` to `ValueTuple<T1..T7, ValueTuple<T8>>`."""
    tmap = {'T%d' % i: '!%d' % (i - 1) for i in range(1, 9)}
    literal = sc._type_shape('(T1, T2, T3, T4, T5, T6, T7, T8)', tmap)
    rest = sc._type_shape(
        'ValueTuple<T1, T2, T3, T4, T5, T6, T7, ValueTuple<T8>>', tmap)
    assert literal == rest


def test_nested_tuple_element_is_not_flattened_when_first():
    a = sc._type_shape('((int, int), int)', {})
    b = sc._type_shape('ValueTuple<ValueTuple<int, int>, int>', {})
    assert a == b
    assert a != sc._type_shape('(int, int, int)', {})


def test_nested_type_qualification_is_dropped():
    """`UniTask<T>.Awaiter` (emitter) and `Awaiter` (source) are one type."""
    assert (sc._type_shape('Cysharp.Threading.Tasks.UniTask<T>.Awaiter',
                           {'T': '@0'})
            == sc._type_shape('Awaiter', {}))


def test_namespace_qualification_is_not_identity():
    src = sc._type_shape('UniTask<T[]>', {'T': '!0'})
    out = sc._type_shape('Cysharp.Threading.Tasks.UniTask<T[]>', {'T': '!0'})
    assert src == out


def test_type_parameters_are_positional():
    src = sc._type_shape('Func<T, U>', {'T': '!0', 'U': '!1'})
    swapped = sc._type_shape('Func<U, T>', {'T': '!0', 'U': '!1'})
    assert src != swapped
    assert sc._type_shape('Func<int, int>', {'T': '!0', 'U': '!1'}) != src


def test_return_and_parameter_suffixes_are_kept():
    assert sc._type_shape('T[]', {'T': '!0'}) != sc._type_shape('T', {'T': '!0'})
    assert sc._type_shape('T?', {'T': '!0'}) != sc._type_shape('T', {'T': '!0'})
    assert sc._type_shape('T*', {'T': '!0'}) != sc._type_shape('T', {'T': '!0'})


# ------------------------------------------------------- the identity proof
def test_declaration_key_agrees_across_spelling():
    a = mk('WhenAll', ['UniTask<T>[]'], tparams=('T',),
           returns='UniTask<T[]>')
    b = mk('WhenAll', ['Cysharp.Threading.Tasks.UniTask<T>[]'], tparams=('T',),
           returns='Cysharp.Threading.Tasks.UniTask<T[]>')
    assert sc.declaration_key(a) == sc.declaration_key(b)


def test_declaration_key_separates_generic_arity():
    one = mk('F', ['T'], tparams=('T',))
    two = mk('F', ['T'], tparams=('T', 'U'))
    assert sc.declaration_key(one) != sc.declaration_key(two)


def test_declaration_key_separates_argument_positions():
    """The reviewer's 'instantiation argues against the declaration' case."""
    src = mk('F', ['T', 'U'], tparams=('T', 'U'))
    other = mk('F', ['U', 'T'], tparams=('T', 'U'))
    assert sc.declaration_key(src) != sc.declaration_key(other)


def test_declaration_key_separates_owner_scope_and_staticness():
    plain = mk('F', ['T'], tparams=('T',))
    in_generic_owner = mk('F', ['T'], owner_tp=('T',))
    static = mk('F', ['T'], tparams=('T',), is_static=True)
    keys = {sc.declaration_key(plain), sc.declaration_key(in_generic_owner),
            sc.declaration_key(static)}
    assert len(keys) == 3


# --------------------------------------------------- the pairing rule itself
def test_proven_pair_is_scored():
    s = mk('Map', ['T'], tparams=('T',), returns='T')
    o = stub('Map', ['T'], tparams=('T',), returns='T')
    pairs, declined = sc._prove_stub_pairs([s], [o])
    assert pairs == [(s, o)] and not declined


def test_two_source_candidates_both_decline():
    """Two source methods that both fit one stub: no proof, no pair."""
    s1 = mk('Map', ['T'], tparams=('T',), returns='T')
    s2 = mk('Map', ['T'], tparams=('T',), returns='T')
    o = stub('Map', ['T'], tparams=('T',), returns='T')
    pairs, declined = sc._prove_stub_pairs([s1, s2], [o])
    assert pairs == []
    assert declined['ambiguous_identity'] == 2


def test_two_fitting_stubs_both_decline():
    s = mk('Map', ['T'], tparams=('T',), returns='T')
    o1 = stub('Map', ['T'], tparams=('T',), returns='T')
    o2 = stub('Map', ['T'], tparams=('T',), returns='T')
    pairs, declined = sc._prove_stub_pairs([s], [o1, o2])
    assert pairs == [] and declined['ambiguous_identity'] == 1


def test_declaration_mismatch_declines():
    s = mk('Map', ['T'], tparams=('T',), returns='T')
    o = stub('Map', ['T'], tparams=('T',), returns='int')
    pairs, declined = sc._prove_stub_pairs([s], [o])
    assert pairs == [] and declined['declaration_mismatch'] == 1


def test_non_generic_stub_is_never_scored():
    """A bodyless NON-generic method is a lift defect, not a population."""
    s = mk('Foo', ['int'], returns='void')
    o = stub('Foo', ['int'], returns='void')
    pairs, declined = sc._prove_stub_pairs([s], [o])
    assert pairs == [] and declined['not_generic_stub'] == 1


def test_generic_owner_is_enough_to_qualify():
    """A member of a generic type is generic-shared even with no own params."""
    s = mk('Bar', ['T'], owner_tp=('T',), returns='void')
    o = stub('Bar', ['T'], owner_tp=('T',), returns='void')
    pairs, declined = sc._prove_stub_pairs([s], [o])
    assert pairs == [(s, o)] and not declined


def test_unprovable_declaration_declines(monkeypatch):
    """`declaration_key` returning None (unreadable row) is never a pair."""
    s = mk('Map', ['T'], tparams=('T',), returns='T')
    o = stub('Map', ['T'], tparams=('T',), returns='T')
    monkeypatch.setattr(sc, 'declaration_key', lambda m: None)
    pairs, declined = sc._prove_stub_pairs([s], [o])
    assert pairs == [] and declined['unprovable_declaration'] == 1


# --------------------------------------------- the axis separation (no mix)
def test_compare_scores_the_stub_pair_on_the_declaration_axis_only():
    s_body = mk('Real', ['int'], body='{ A(); B(); }')
    o_body = mk('Real', ['int'], body='{ A(); B(); }')
    s_stub = mk('Map', ['T'], tparams=('T',), returns='T')
    o_stub = stub('Map', ['T'], tparams=('T',), returns='T')
    src, tree = indexed([s_body, s_stub], [o_body, o_stub])
    rows, unmatched, _s, extra = sc.compare(src, tree)
    assert [r['method'] for r in rows] == ['Real']
    decl = extra['decl_rows']
    assert [r['method'] for r in decl] == ['Map']
    assert decl[0]['scored_axes'] == ['declaration']
    assert decl[0]['body'] == 'stub'
    # the body axes are NOT invented for it
    for key in ('call_f1', 'member_f1', 'shape_cos'):
        assert key not in decl[0]
    assert unmatched['stub_not_generic_stub'] == 0
    assert not unmatched.get('stub')


def test_body_scored_subset_is_identical_with_and_without_the_extension():
    """The whole safety property, at unit level: the extension cannot move
    an existing row.  Same in-memory indexes, both populations."""
    s_body = mk('Real', ['int'], body='{ A(); B(); C(); }')
    o_body = mk('Real', ['int'], body='{ A(); }')
    s_stub = mk('Map', ['T'], tparams=('T',), returns='T')
    o_stub = stub('Map', ['T'], tparams=('T',), returns='T')
    s_amb = mk('Amb', ['T'], tparams=('T',), returns='T')
    o_amb = stub('Amb', ['T'], tparams=('T',), returns='int')   # mismatch
    src, tree = indexed([s_body, s_stub, s_amb], [o_body, o_stub, o_amb])

    off, unm_off, _s, _d = sc.compare(src, tree, stub_declarations=False)
    on, unm_on, _s2, extra = sc.compare(src, tree, stub_declarations=True)
    assert off == on                       # row-for-row identical
    assert [r['call_f1'] for r in off] == [r['call_f1'] for r in on]
    # and the stub bucket explains exactly where the extension moved pairs
    assert unm_off['stub'] == 2
    assert 'stub' not in unm_on
    assert unm_on['stub_declaration_mismatch'] == 1
    assert len(extra['decl_rows']) == 1


def test_declaration_mismatch_never_becomes_a_row():
    s = mk('Amb', ['T'], tparams=('T',), returns='T')
    o = stub('Amb', ['T'], tparams=('T',), returns='int')
    src, tree = indexed([s], [o])
    rows, unmatched, _s, extra = sc.compare(src, tree)
    assert rows == [] and extra['decl_rows'] == []
    assert unmatched['stub_declaration_mismatch'] == 1


# ----------------------------------------------------- the declaration axis
def test_declaration_similarity_is_sensitive_to_this_and_params():
    """The axis the round-6 signature work moves: modifiers and arity."""
    s = mk('Ext', ['T'], tparams=('T',), returns='void',
           mods=['this'], is_static=True)
    o_missing_this = stub('Ext', ['T'], tparams=('T',), returns='void',
                          mods=[''], is_static=True)
    o_same = stub('Ext', ['T'], tparams=('T',), returns='void',
                  mods=['this'], is_static=True)
    assert sc.decl_similarity(s, o_missing_this)[2] < 1.0
    assert sc.decl_similarity(s, o_same)[2] == 1.0
    # ... while the identity proof still pairs them: a modifier is a
    # MEASUREMENT, not a pairing criterion
    pairs, _declined = sc._prove_stub_pairs([s], [o_missing_this])
    assert pairs == [(s, o_missing_this)]


def test_declaration_similarity_params_modifier():
    s = mk('F', ['T[]'], tparams=('T',), returns='void', mods=['params'])
    o = stub('F', ['T[]'], tparams=('T',), returns='void', mods=[''])
    assert sc.decl_similarity(s, o)[2] < 1.0


def test_declaration_similarity_where_constraints():
    s = mk('F', ['T'], tparams=('T',), returns='void',
           where={'T': ('class',)})
    o = stub('F', ['T'], tparams=('T',), returns='void', where={})
    assert sc.decl_similarity(s, o)[2] < 1.0


def test_ref_return_is_measured_not_rejected():
    """A `ref` return is a declaration fact, not a type-identity difference."""
    s = mk('get_Node', [], owner_tp=('T',), returns='Ref<T>', ret_mod='ref')
    o = stub('get_Node', [], owner_tp=('T',), returns='Ref<T>')
    assert sc.declaration_key(s) == sc.declaration_key(o)
    assert sc.decl_similarity(s, o)[2] < 1.0
    pairs, _declined = sc._prove_stub_pairs([s], [o])
    assert pairs == [(s, o)]


def test_clr_keyword_aliases_are_one_type():
    """`UniTask<Boolean>` (metadata spelling) == `UniTask<bool>`."""
    assert (sc._type_shape('UniTask<Boolean>', {})
            == sc._type_shape('UniTask<bool>', {}))
    assert (sc._type_shape('System.Int32[]', {})
            == sc._type_shape('int[]', {}))


# --------------------------------------------------- the coverage arithmetic
def test_population_summary_arithmetic():
    rows = [{'call_f1': 1.0}, {'call_f1': 0.0}]
    decl = [{'decl_f1': 1.0}] * 3
    unmatched = collections.Counter({'stub_declaration_mismatch': 2,
                                     'transformed': 1, 'type': 4})
    pop = sc.population_summary(rows, decl, unmatched)
    assert pop['pairs_available'] == 2 + 3 + 2 + 1 + 4
    assert pop['pairs_scored_body'] == 2
    assert pop['pairs_scored_declaration'] == 3
    assert pop['pairs_scored_total'] == 5
    assert pop['coverage_body_only'] == round(2 / 12, 4)
    assert pop['coverage_with_declarations'] == round(5 / 12, 4)
    assert pop['unscored_declined_stub_reasons'] == {
        'declaration_mismatch': 2}


def test_population_summary_does_not_double_count_the_empty_split():
    """`empty_*` is a sub-split of `empty`: counting both inflated the
    denominator by 64 on unitask (4,471 vs the audit's 4,407)."""
    unmatched = collections.Counter({'empty': 64, 'empty_src': 28,
                                     'empty_out': 4, 'empty_srcout': 32,
                                     'stub': 2283})
    pop = sc.population_summary([{}] * 1327, [], unmatched)
    assert pop['pairs_available'] == 1327 + 64 + 2283


def test_stub_marker_detection():
    assert stub('F', ['T'], tparams=('T',)).is_stub
    assert not mk('F', ['T'], tparams=('T',)).is_stub


def test_declaration_row_carries_the_hand_checkable_proof():
    s = mk('Map', ['T'], tparams=('T',), returns='T')
    o = stub('Map', ['T'], tparams=('T',), returns='T')
    row = sc._decl_row(s, o)
    assert row['scored_axes'] == ['declaration']
    assert row['tparams'] == 1 and row['owner_tparams'] == 0
    assert 'Map' in row['src_decl'] and 'Map' in row['out_decl']
    assert row['decl_f1'] == 1.0
