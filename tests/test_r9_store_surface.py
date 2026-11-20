"""t3 pins: the `System.Type` READ deny is a per-(TypeDef, name) ROW fact.

Round 7 built the deny side as a NAME SET and round 8 recorded its cost:
11 real static-field names on the archived limbus (including `_impl`, a
PRIVATE field of System.Type) keep the `typeof(X).f` spelling.  The row is
the fact: public-only filtering a name list throws away exactly the
private/static distinction that decides whether `typeof(X).f` can be a
genuine C# Type member access.  These pins feed that row from the fixtures'
OWN metadata, never from a stub that hard-codes the answer.

The four round-8 trap forms are avoided here:
  * no stub row is writable where production `System.Type.Delimiter` is
    initonly (the r8 stub's `Delimiter` is `static readonly`);
  * no receipt is taken from a stub row -- the live-site receipt is read
    from unitask's own metadata and lifted body;
  * there is no instruction double at all, so no synthetic iced opcode;
  * no fact is hard-coded in a stub: `_sf_type_rows` reads the row from
    `meta.fields` + the Il2Cpp type's attrs, and the pin asserts it against
    the field row read by hand.
"""
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from il2cpp import Decompiler, Lifter
from il2cpp.csharp import FA_INITONLY, FA_STATIC, field_attrs
from il2cpp.dec.textpass import _TextPassMixin as TP  # noqa: F401

# Reuse round 8's PRODUCTION-shaped stub: decoded `str` field/method names,
# int-indexed property rows (getstr rejects a str), TypeDef.index, a real
# owner table.  A friendlier stub is how an inert gate stayed green in r7.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_r8_store_rewrite import (  # noqa: E402
    WIDGET, _read, _stub,
)


def _old_name_list_denies(self, member, row, body):
    """Today's predicate, for the fail-if-reverted half of each pin."""
    return member is not None and member in self._sf_type_surface()


_IL_CACHE = {}


@pytest.fixture
def unitask_il(game_paths):
    """One load per process, cached by path: a full fixture boot is ~4 s."""
    key = tuple(game_paths)
    if key not in _IL_CACHE:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
        from corpus_common import load
        _IL_CACHE[key] = load('.', *game_paths)
    return _IL_CACHE[key]


# ---------------------------------------------------------------- the fact
@pytest.mark.game('unitask')
def test_surface_fact_is_taken_from_the_fixtures_real_field_row(unitask_il):
    """The row, not the name list: unitask's `System.Type.s_defaultBinder`
    is FieldDef 861 on TypeDef 263 with access=private, static, NOT initonly.
    A public-only name list cannot say any of that.
    """
    il = unitask_il
    meta = il.meta
    dec = Decompiler(Lifter(il))
    td = dec._td_idx_unique_by_name('System.Type')
    assert td is not None
    trow = meta.typedefs[td]
    row = next(fi for k in range(trow.field_count)
               for fi in [trow.field_start + k]
               if meta.fields[fi].name == 's_defaultBinder')
    assert (td, row) == (263, 861)       # read by hand from the fixture
    attrs = field_attrs(il, meta.fields[row])
    assert attrs & FA_STATIC and not attrs & FA_INITONLY and attrs & 7 == 1
    fact = dec._sf_type_rows('s_defaultBinder')
    assert fact == [('field', row, 1, True)], fact
    # and the deny helper answers from that fact, not from the set alone
    assert 's_defaultBinder' in dec._sf_type_surface()
    assert dec._sf_type_denies('s_defaultBinder', (td, row), td) is False
    assert dec._sf_type_denies('s_defaultBinder', (td, row), WIDGET) is True


@pytest.mark.game('unitask')
def test_public_static_and_fallback_names_keep_declining(unitask_il):
    """The provable subset is narrow: a public static field row, a property
    row and a fallback-only name are not disproved by the metadata, so they
    keep the round-8 decline even from a body that could read them."""
    il = unitask_il
    dec = Decompiler(Lifter(il))
    meta = il.meta
    td = dec._td_idx_unique_by_name('System.Type')
    for name in ('Delimiter', 'EmptyTypes', 'Missing', 'FilterName', '_impl',
                 'IsValueType', 'FullName'):
        rows = dec._sf_type_rows(name)
        assert rows, name
        assert dec._sf_type_denies(name, (td, 861), td) is True, name
    for name in ('Name', 'initialized'):
        # no System.Type row behind the fallback / klass name
        assert not dec._sf_type_rows(name), name
        assert dec._sf_type_denies(name, (td, 861), td) is True, name
    del meta


# --------------------------------------------------------------- live site
@pytest.mark.game('unitask')
def test_the_live_site_gains_only_with_the_metadata_row(unitask_il,
                                                        monkeypatch):
    """unitask `System.Type.get_DefaultBinder` (mi 2190) reads its own
    private static field at 0x...; with the row fact the emitted `typeof`
    becomes `System.Type.s_defaultBinder`.  With today's name-list predicate
    it stays declined -- the intended fail-if-reverted reason.
    """
    il = unitask_il
    meta = il.meta
    td = meta.typedefs[263]
    m = next(mm for mm in meta.methods
             if mm.name == 'get_DefaultBinder' and mm.declaring == 263)
    assert m.index == 2190
    dec = Decompiler(Lifter(il))
    body = dec.lift_method(m, td)
    hits = [ln for ln in body if 's_defaultBinder' in ln]
    assert hits
    assert any('System.Type.s_defaultBinder' in ln for ln in hits), hits
    assert not any('typeof(System.Type).s_defaultBinder' in ln
                   for ln in hits), hits
    monkeypatch.setattr(TP, '_sf_type_denies', _old_name_list_denies)
    old = Decompiler(Lifter(il)).lift_method(m, td)
    assert any('typeof(System.Type).s_defaultBinder' in ln
               for ln in old), old
    assert not any(ln.strip().startswith('System.Type.s_defaultBinder')
                   for ln in old), old


# ------------------------------------------------- symmetric accessibility
def _holder_stub(flags):
    """Round-8 stub plus ONE extra type whose public static field carries a
    name that is a PRIVATE static field of System.Type.  Only the target
    type's visibility changes between the two pins below.
    """
    dec = _stub(current_td=WIDGET)
    meta, il = dec.L.meta, dec.L.il
    tds, fields = meta.typedefs, meta.fields
    idx, fi = 71, 190
    td = NS(namespace='MyGame', name='BinderHolder', field_start=fi,
            field_count=1, parent=-1, is_valuetype=False, property_count=0,
            event_count=0, nested_count=0, nested_start=0, method_start=0,
            method_count=0, flags=flags, index=idx)
    tds[idx] = td
    fields[fi] = NS(name='s_defaultBinder', type=1)   # stub types[1] = public static
    il.field_offsets[idx] = [0x10]
    return dec


def test_a_private_type_row_on_another_type_is_unswallowed(monkeypatch):
    """The fact proves `typeof(X).s_defaultBinder` cannot be a Type member
    read from WIDGET, and X's own field is public: the rewrite is safe."""
    dec = _holder_stub(flags=1)                     # public TypeDef
    line = _read('s_defaultBinder', 'MyGame.BinderHolder')
    assert dec._spell_static_fields([line]) == \
        ['x = MyGame.BinderHolder.s_defaultBinder;']
    monkeypatch.setattr(TP, '_sf_type_denies', _old_name_list_denies)
    assert dec._spell_static_fields([line]) == [line]


def test_the_declaring_types_own_accessibility_still_declines(monkeypatch):
    """Item 8's body-side twin: the same FieldDef, but a NotPublic TypeDef
    named from another image, keeps the byte-identical `typeof` spelling.
    """
    dec = _holder_stub(flags=0)                     # internal TypeDef
    line = _read('s_defaultBinder', 'MyGame.BinderHolder')
    assert dec._spell_static_fields([line]) == [line]
    # the field-level proof alone would have admitted it; it is the type's
    # own visibility that refuses (fail-if-reverted on that clause only).
    monkeypatch.setattr(TP, '_sf_type_visible', lambda self, td, body,
                        depth=0: True)
    assert dec._spell_static_fields([line]) == \
        ['x = MyGame.BinderHolder.s_defaultBinder;']
