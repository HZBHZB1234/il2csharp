"""rev-d adversarial review of t3 (24b0129): metadata-derived Type surface.

Every fact here is taken from a REAL fixture's own metadata and lifted body.
No stub row, no hard-coded answer, no synthetic instruction. Run with::

    PYTHONHASHSEED=0 python -m pytest -q tests/test_r9_store_surface_review.py \
        --game unitask --strict-games

The change under review replaces the public-only name deny with a per-row
fact. It admits a `typeof(X).f` READ only when (a) every `System.Type` row
named `f` is a non-public STATIC FIELD, (b) X declares one static field `f`,
(c) that field is readable from the emitting body's TypeDef, and (d) X's own
TypeDef is nameable there. These pins attack each clause.
"""
import sys
from pathlib import Path

import pytest

from il2cpp import Decompiler, Lifter
from il2cpp.csharp import FA_INITONLY, FA_STATIC, field_attrs
from il2cpp.dec.textpass import _TextPassMixin as TP

_IL_CACHE = {}


@pytest.fixture
def il_for(request):
    """Load the fixture named by this test's single `game` marker, once per
    process. No stub: the whole fixture is decoded from its own metadata.
    """
    game_paths = request.getfixturevalue('game_paths')
    key = tuple(game_paths)
    if key not in _IL_CACHE:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
        from corpus_common import load
        _IL_CACHE[key] = load('.', *game_paths)
    return _IL_CACHE[key]


def _type_td(il):
    dec = Decompiler(Lifter(il))
    td = dec._td_idx_unique_by_name('System.Type')
    assert td is not None
    return dec, td


def _field_row(dec, td, name):
    row = dec._static_field_row(td, name)
    assert row is not None, name
    return row


def _unrelated_td(il, td):
    return next(i for i, t in enumerate(il.meta.typedefs)
                if i != td and t.name and not t.name.startswith('<'))


# ---------------------------------------------------------------- attack 1
@pytest.mark.game('unitask')
def test_impl_first_is_a_private_INSTANCE_field_and_stays_declined(il_for):
    """`_impl` is round 7's marquee witness. Its row is a non-public field
    of System.Type but NOT static, so the row fact must still decline it.
    """
    il = il_for
    dec, td = _type_td(il)
    meta = il.meta
    rows = dec._sf_type_rows('_impl')
    assert rows, '_impl must have a real System.Type row'
    assert all(kind == 'field' for kind, _r, _b, _s in rows), rows
    assert all(not static for _k, _r, _b, static in rows), rows
    assert dec._sf_type_denies('_impl', (td, 861), td) is True
    # verify the row straight from the field table
    trow = meta.typedefs[td]
    fi = next(trow.field_start + k for k in range(trow.field_count)
              if meta.fields[trow.field_start + k].name == '_impl')
    attrs = field_attrs(il, meta.fields[fi])
    assert not attrs & FA_STATIC          # instance: cannot be `Type._impl`
    assert attrs & 7 != 6                 # and not public


@pytest.mark.game('unitask')
def test_witness_kind_filter_property_method_public_instance(il_for):
    """No name whose System.Type row is a property, a method, a public or an
    instance field may be admitted: the loop returns True for each such row.
    """
    dec, td = _type_td(il_for)
    for name in ('Delimiter', 'EmptyTypes', 'Missing', 'FilterName',
                 'IsValueType', 'FullName', 'DefaultBinder', 'GetField',
                 'op_Equality', '.ctor', '.cctor', '_impl'):
        rows = dec._sf_type_rows(name)
        assert rows, name
        assert any(kind != 'field' or static is False or bits in (6, 7)
                   for kind, _r, bits, static in rows), (name, rows)
        assert dec._sf_type_denies(name, (td, 861), td) is True, name
    # klass members are always declined (native klass field, no row)
    for name in ('static_fields', 'initialized', 'instance_size', 'parent'):
        assert dec._sf_type_denies(name, (td, 861), td) is True, name
    # a name not on the surface at all is simply not a Type member: the
    # deny predicate correctly returns False (the other clauses decide)
    assert dec._sf_type_denies('no_such_type_member', (td, 861), td) is False


@pytest.mark.game('unitask')
def test_only_provable_field_rows_survive(il_for):
    """The admitted subset is exactly the non-public STATIC FIELD names of
    System.Type; every one is a real field-table row with its own flags.
    """
    il = il_for
    dec, td = _type_td(il)
    meta = il.meta
    admitted = []
    for name in sorted(dec._sf_type_surface()):
        rows = dec._sf_type_rows(name)
        if (rows and all(k == 'field' and s and b not in (6, 7)
                         for k, _r, b, s in rows)):
            admitted.append(name)
            for kind, fi, bits, static in rows:
                trow = meta.typedefs[td]
                assert trow.field_start <= fi < trow.field_start + trow.field_count
                assert meta.fields[fi].name == name
                a = field_attrs(il, meta.fields[fi])
                assert (a & 7) == bits
                assert bool(a & FA_STATIC) == static
    assert set(admitted) >= {'s_defaultBinder', 'DefaultLookup',
                             'DefaultTypeNameWhenMissingMetadata'}, admitted


# ------------------------------------------------------------- legality
def _check_live_site(il, mi, row_expected):
    dec, td = _type_td(il)
    meta = il.meta
    m = next(mm for mm in meta.methods if mm.index == mi)
    assert m.name == 'get_DefaultBinder' and m.declaring == td
    row = _field_row(dec, td, 's_defaultBinder')
    assert row == (td, row_expected)
    attrs = field_attrs(il, meta.fields[row[1]])
    assert attrs & FA_STATIC and attrs & 7 == 1 and not attrs & FA_INITONLY
    body = dec.lift_method(m, meta.typedefs[td])
    hits = [ln for ln in body if 's_defaultBinder' in ln]
    assert hits
    assert all('typeof(System.Type).s_defaultBinder' not in ln for ln in hits), hits
    assert any('System.Type.s_defaultBinder' in ln for ln in hits), hits
    assert dec._current_td_index() == td
    assert dec._sf_type_visible(td, td) is True


@pytest.mark.game('unitask')
def test_unitask_live_site_is_inside_the_declaring_type(il_for):
    _check_live_site(il_for, 2190, 861)


@pytest.mark.game('survivors-roguelike-kit')
def test_survivors_live_site_is_inside_the_declaring_type(il_for):
    _check_live_site(il_for, 2814, 1113)


@pytest.mark.game('unitask')
def test_private_type_field_declined_from_unrelated_body(il_for, monkeypatch):
    """The whole risk: a PRIVATE static field of System.Type must not be
    readable/spellable from an unrelated TypeDef. Construct that case with
    the fixture's OWN unrelated TypeDef and show every gate declines.
    """
    il = il_for
    dec, td = _type_td(il)
    other = _unrelated_td(il, td)
    row = _field_row(dec, td, 's_defaultBinder')
    assert dec._sf_readable_field(row, td) is True       # control: inside Type
    assert dec._sf_readable_field(row, other) is False   # attack: unrelated
    assert dec._sf_type_denies('s_defaultBinder', row, td) is False
    assert dec._sf_type_denies('s_defaultBinder', row, other) is True
    # the proof itself declines, and it is the deny clause that does it
    assert dec._sf_proof('System.Type', 's_defaultBinder', 0,
                         set(), (frozenset(), {})) is None
    monkeypatch.setattr(TP, '_sf_type_denies',
                        lambda self, member, row, body: False)
    assert dec._sf_proof('System.Type', 's_defaultBinder', 0,
                         set(), (frozenset(), {})) == ('System.Type', 's_defaultBinder')


@pytest.mark.game('unitask')
def test_store_legality_not_reopened(il_for, monkeypatch):
    """Read admit must not reopen a write the compiler rejects. A public
    static readonly (`Delimiter`) and a private field read from another type
    both stay unwritable; a private field inside its own type is writable.
    """
    il = il_for
    dec, td = _type_td(il)
    delim = _field_row(dec, td, 'Delimiter')
    binder = _field_row(dec, td, 's_defaultBinder')
    assert dec._sf_unwritable(delim) is True             # CS0198
    other = _unrelated_td(il, td)
    monkeypatch.setattr(dec, '_current_td_index', lambda: other)
    assert dec._sf_unwritable(binder) is True           # CS0122 from outside
    monkeypatch.setattr(dec, '_current_td_index', lambda: td)
    assert dec._sf_unwritable(binder) is False          # legal inside Type
