"""r13-t1 pins: the BARE declaration branch must pass a real MethodDef to
`_rhs_ref_type`, not the `decl_rx` Match (`m`, which is None in that branch).

The var branch (highlevel.py:3710) is the sibling t28 fix; this file pins only
the bare-branch wiring and the metadata-proof declines shared by both.

Every type comes from metadata proof.  The portable fakes below mirror the real
witness (unitask mi 5435 / VA 0x180D72B80: `object obj5 = this._properties;`
where `DynamicPropertyCollection._properties : System.Collections.ArrayList`);
the game-backed pin re-lifts that exact MethodDef.  Counterexamples pin the
existing declines: a wrong context object, a value type, an open generic, an
ambiguous TypeDef suffix, an address-shaped RHS, and a non-spellable primitive.
"""
import re
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from il2cpp.dec.highlevel import _HighLevelMixin  # noqa: E402

# Type tuples: (typedef index, type byte in the high word).
T_LIST = (1, 0x12 << 16)        # System.Collections.ArrayList (reference)
T_INT = (8, 0x08 << 16)         # int
T_VAR = (9, 0x13 << 16)         # open generic parameter
T_STRUCT = (2, 0x11 << 16)      # user struct (box risk -> decline)
T_OBJECT = (10, 0x12 << 16)     # System.Object (no narrower type)
TYPES = [T_LIST, T_INT, T_VAR, T_STRUCT, T_OBJECT]

NAMES = {
    T_LIST: 'System.Collections.ArrayList',
    T_INT: 'int', T_VAR: 'T', T_STRUCT: 'Demo.Payload',
    T_OBJECT: 'object',
}


def _typedef(index, name, namespace, value=False, fields=0):
    return NS(index=index, name=name, namespace=namespace,
              is_valuetype=value, is_enum=False, field_start=0,
              field_count=fields, property_start=0, property_count=0,
              method_start=0, method_count=0)


def _fake(field_types, *, owner_fields=None, suffix_map=None):
    """One owning type with `_properties` plus the referenced typedefs."""
    owner = _typedef(0, 'DynamicPropertyCollection',
                     'System.Runtime.Remoting.Contexts',
                     fields=len(owner_fields if owner_fields is not None
                                else field_types))
    list_td = _typedef(1, 'ArrayList', 'System.Collections')
    struct_td = _typedef(2, 'Payload', 'Demo', value=True)
    obj_td = _typedef(10, 'Object', 'System')
    tds = [owner, list_td, struct_td,
           _typedef(3, 'Unused', 'Demo'), _typedef(4, 'Unused', 'Demo'),
           _typedef(5, 'Unused', 'Demo'), _typedef(6, 'Unused', 'Demo'),
           _typedef(7, 'Unused', 'Demo'), _typedef(8, 'Unused', 'Demo'),
           _typedef(9, 'Unused', 'Demo'), obj_td]
    fields = [NS(name='_properties', type=TYPES.index(t))
              for t in (owner_fields if owner_fields is not None
                        else field_types)]
    meta = NS(typedefs=tds, fields=fields, properties=[], methods=[],
              generic_parameters=[], getstr=lambda s: s)
    meta.type_fields = lambda td: list(range(td.field_start,
                                             td.field_start + td.field_count))
    meta.type_methods = lambda td: []
    meta.method_params = lambda method: []
    il = NS(types=TYPES, meta=meta, slot_types={}, _var_types={},
            _type_hints={}, _type_enum=lambda t: (t[1] >> 16) & 0xFF,
            type_name=lambda t, depth=0: NAMES.get((t[0], t[1]), '?'),
            base_chain_tds=lambda td: (td,),
            typedef_full=lambda i: (tds[i].namespace + '.' + tds[i].name))
    dec = _HighLevelMixin.__new__(_HighLevelMixin)
    dec.L = NS(il=il, meta=meta, slot_types={}, _var_types={}, _type_hints={})
    dec._var_types = {}
    dec._eq_typedef_map = lambda: (suffix_map or {})
    return dec, NS(declaring=0, name='NotifyMessage', return_type=1,
                   param_count=0)


def _bare(dec, method, rhs='this._properties'):
    """Run the exact BARE declaration branch with a lifter token."""
    return dec._rename_locals(['v1 = %s;' % rhs], method)


# ---------------------------------------------------------------- positive
def test_bare_this_member_takes_the_metadata_reference_type():
    """The real witness shape: `this._properties` proves ArrayList."""
    dec, method = _fake([T_LIST])
    assert _bare(dec, method) == [
        'System.Collections.ArrayList obj1 = this._properties;']


def test_bare_no_receiver_call_takes_the_declaring_type_return():
    """The other method-dependent path: `Method()` resolves on `this`."""
    dec, method = _fake([])
    rows = [NS(name='GetList', param_count=0, return_type=TYPES.index(T_LIST),
               declaring=0)]
    dec.L.meta.methods = rows
    dec.L.meta.type_methods = lambda td: [0] if td.index == 0 else []
    assert _bare(dec, method, 'GetList()') == [
        'System.Collections.ArrayList obj1 = GetList();']


# ------------------------------------------------------- wrong-context declines
def test_wrong_context_objects_decline_the_real_witness():
    """None (old bare branch) and a regex Match (old var branch) prove nothing."""
    dec, method = _fake([T_LIST])
    rhs = 'this._properties;'
    assert dec._rhs_ref_type(rhs, {}, None) is None
    assert dec._rhs_ref_type(rhs, {}, re.match(r'v1', 'v1')) is None
    # And a bare declaration under the wrong wiring keeps the honest object.
    old = dec._rename_locals(['v1 = this._properties;'], None)
    assert old == ['object obj1 = this._properties;']


# ----------------------------------------------------------------- declines
def test_value_type_member_declines():
    dec, method = _fake([T_STRUCT])
    assert _bare(dec, method) == ['object obj1 = this._properties;']


def test_open_generic_member_declines():
    dec, method = _fake([T_VAR])
    assert _bare(dec, method) == ['object obj1 = this._properties;']


def test_object_typed_member_stays_object():
    """A System.Object field proves no narrower spelling."""
    dec, method = _fake([T_OBJECT])
    assert _bare(dec, method) == ['object obj1 = this._properties;']


def test_ambiguous_typedef_suffix_declines_copy_and_allocation():
    """`_td_by_suffix` ambiguity is unchanged on the context-free paths."""
    dec, method = _fake([T_LIST])
    dec._td_by_suffix = lambda il, spelling: None
    assert dec._rhs_ref_type('source1;', {'source1': ('ArrayList', 0)},
                             method) is None
    assert dec._rhs_ref_type('new ArrayList();', {}, method) is None


def test_address_shaped_rhs_declines():
    dec, method = _fake([T_LIST])
    for rhs in ('&this._properties', 'this._properties[0]',
                'this._properties.GetEnumerator()'):
        assert dec._rhs_ref_type(rhs, {}, method) is None, rhs


def test_non_spellable_primitive_declines():
    """A type whose spelling is not in the primitive allowlist stays object."""
    dec, method = _fake([T_LIST])
    assert dec._field_ty_spelling(dec.L.il, dec.L, T_OBJECT) is None
    assert dec._field_ty_spelling(dec.L.il, dec.L, (99, 0x7f << 16)) is None


def test_primitive_literal_rhs_is_not_a_type_proof():
    """`object o = 42;` has no receiver/member shape and must stay object."""
    dec, method = _fake([T_LIST])
    assert dec._rhs_ref_type('42;', {}, method) is None
    # The remaining retype comes from the pre-existing numeric-literal pass
    # (fix 135), not from this metadata channel.
    assert _bare(dec, method, '42') == ['int num1 = 42;']


# ------------------------------------------------------------- real metadata
@pytest.mark.game('unitask')
def test_real_properties_field_proves_arraylist(raw_game_decompiler):
    """unitask mi 5435 / VA 0x180D72B80 / NotifyMessage (6cda46f-era build)."""
    il, dec = raw_game_decompiler
    rows = [m for m in il.meta.methods if m.addr == 0x180D72B80]
    assert rows, 'fixture has no method at 0x180D72B80'
    m = rows[0]
    assert dec._rhs_ref_type('this._properties;', {}, m) == \
        'System.Collections.ArrayList'
    assert dec._rhs_ref_type('this._properties;', {}, None) is None
    body = dec.lift_method(m, il.meta.typedefs[m.declaring])
    lines = body if isinstance(body, list) else body.splitlines()
    assert any('System.Collections.ArrayList' in line and
               '= this._properties;' in line for line in lines), \
        [l for l in lines if '_properties' in l][:6]
