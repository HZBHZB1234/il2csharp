"""t63 F2 pin: ambiguous printed type names decline in `_eq_typedef_map`.

The map is used as printed-name -> exactly-one-TypeDef proof. Before this
pin a second typedef with the same printed full name silently overwrote the
first (144 such duplicate names in the survivors fixture), so a caller could
be handed an arbitrary owner. Now every ambiguous name -- full or short -- is
absent from the map, never last-wins. Reverting to `full[nm] = td.index`
makes `test_duplicate_full_name_declines_instead_of_last_wins` fail.
"""
from types import SimpleNamespace

from il2cpp import Decompiler


def _map(printed_names):
    """Build a bare Decompiler whose typedef rows print `printed_names`."""
    tds = [SimpleNamespace(index=i) for i in range(len(printed_names))]
    il = SimpleNamespace(type_name=lambda ty: printed_names[ty[0]])
    meta = SimpleNamespace(typedefs=tds)
    dec = Decompiler.__new__(Decompiler)
    dec.L = SimpleNamespace(il=il, meta=meta)
    return dec._eq_typedef_map()


def test_duplicate_full_name_declines_instead_of_last_wins():
    mp = _map(['NS.Shared', 'NS.Shared', 'NS.Unique'])
    assert 'NS.Shared' not in mp
    assert mp['NS.Unique'] == 2
    assert mp['Unique'] == 2


def test_ambiguous_full_name_short_also_declines():
    # The declined full name's short spelling must not alias a survivor.
    mp = _map(['A.Foo', 'A.Foo', 'B.Bar'])
    assert 'A.Foo' not in mp
    assert 'Foo' not in mp
    assert mp['B.Bar'] == 2
    assert mp['Bar'] == 2


def test_two_unique_fulls_sharing_short_decline_short_only():
    # Pre-existing all-candidates short-name rule is preserved.
    mp = _map(['A.Foo', 'B.Foo'])
    assert mp == {'A.Foo': 0, 'B.Foo': 1}


def test_unique_names_keep_full_and_short():
    mp = _map(['NS.Foo', 'Other.Bar', 'object'])
    assert mp == {'NS.Foo': 0, 'Other.Bar': 1, 'Foo': 0, 'Bar': 1}


def test_three_same_full_name_still_declines():
    mp = _map(['X.Dup', 'X.Dup', 'X.Dup', 'X.Ok'])
    assert 'X.Dup' not in mp
    assert 'Dup' not in mp
    assert mp['X.Ok'] == 3
