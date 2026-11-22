"""r13-t2 pins: sibling wrong-context audit of `_rhs_ref_type`.

`_rhs_ref_type(self, rhs, decl, method)` (il2cpp/dec/highlevel.py) forwards its
`method` argument to `_call_rhs_type` / `_member_rhs_type`, which read
`method.declaring` for `this.<Member>` and receiver-less `<Call>()` RHS shapes.
In `_rename_locals(self, lines, method=None)` the `var`-declaration branch
(highlighted here) used to pass the `decl_rx.match(st)` regex Match as that
argument; a Match has no `.declaring`, so the outer `except Exception: return
None` swallowed the AttributeError and the recovery silently declined.  The
bare-declaration branch (highlevel.py:3754) had the same typo and is owned by
r13-t1; these pins cover ONLY the `var` branch (highlevel.py:3706), which t28
fixed by passing the enclosing MethodDef.

The positive pins below fail on the pre-fix source (`_rhs_ref_type(rhs, decl,
m)`): the declaration stays `object obj1` instead of taking the metadata type.
The negative pins prove the decline rules (value type, ambiguous member, and a
regex-Match/None context) are unchanged, so the fix cannot invent a type.

Audit result: 3706 and 3750 were the only production call sites passing a
regex Match/None to this helper family; every other MethodDef-context call in
il2cpp/dec/ was traced to a real MethodDef (`_structure`'s `m` or
`meta.methods[mi]`/`L._current_method`) and left untouched.
"""
import os
import re
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from il2cpp.dec import Decompiler  # noqa: E402

T_INT = (0, 0x08 << 16)
T_ARRAYLIST = (1, 0x12 << 16)       # System.Collections.ArrayList (class)
T_STRUCT = (2, 0x11 << 16)          # NS.Struct (value type)
T_BOOL = (3, 0x02 << 16)
TYPES = [T_INT, T_ARRAYLIST, T_STRUCT, T_BOOL]
TYPE_NAMES = {
    T_INT: 'int',
    T_ARRAYLIST: 'System.Collections.ArrayList',
    T_STRUCT: 'NS.Struct',
    T_BOOL: 'bool',
}
ARRAYLIST = 'System.Collections.ArrayList'


def _method(name='self', declaring=0, ret=T_INT):
    return NS(name=name, declaring=declaring, param_count=0,
              return_type=TYPES.index(ret))


def _dec(fields=None, methods=None):
    """Minimal L/meta/il surface for `_rename_locals` + `_rhs_ref_type`."""
    fields = list(fields) if fields is not None else [
        NS(name='_properties', type=TYPES.index(T_ARRAYLIST))]
    callees = list(methods or [])
    all_methods = [_method()] + callees
    typedefs = [
        NS(index=0, name='Holder', namespace='NS', flags=0, is_valuetype=False,
           is_enum=False, parent=-1, method_start=0,
           method_count=len(all_methods), field_start=0,
           field_count=len(fields), property_start=0, property_count=0),
        NS(index=1, name='ArrayList', namespace='System.Collections', flags=0,
           is_valuetype=False, is_enum=False, parent=-1, method_start=0,
           method_count=0, field_start=0, field_count=0,
           property_start=0, property_count=0),
    ]
    spans = {}
    for i, m in enumerate(all_methods):
        spans.setdefault(m.declaring, []).append(i)
    meta = NS(
        typedefs=typedefs, methods=all_methods, fields=fields, properties=[],
        generic_parameters=[], generic_parameter=lambda gi: None,
        getstr=lambda s: s, method_params=lambda method: [])
    meta.type_methods = lambda td: spans.get(td.index, [])
    meta.type_fields = lambda td: list(
        range(td.field_start, td.field_start + td.field_count))

    il = NS(
        types=TYPES, meta=meta,
        _type_enum=lambda t: (t[1] >> 16) & 0xFF,
        type_name=lambda t, depth=0: TYPE_NAMES.get(t, '?'),
        base_chain_tds=lambda td: (td,) if td == 0 else (td, 0),
        typedef_full=lambda i: (('NS.' if i == 0 else 'System.Collections.')
                                + meta.typedefs[i].name
                                if 0 <= i < len(meta.typedefs) else ''))
    dec = Decompiler.__new__(Decompiler)
    dec.L = NS(meta=meta, il=il, slot_types={}, _var_types={},
               _type_hints={}, _gp_blocked=())
    dec._var_types = {}
    dec._eq_typedef_map = lambda: {'NS.Holder': 0, ARRAYLIST: 1}
    return dec


# ---------------------------------------------------------------- positives
def test_var_branch_this_member_uses_the_enclosing_methoddef():
    """The real wiring bug: `var v = this._properties;` gets ArrayList."""
    out = _dec()._rename_locals(['var v1 = this._properties;'], _method())
    assert out == ['%s obj1 = this._properties;' % ARRAYLIST]


def test_var_branch_receiverless_call_uses_the_enclosing_methoddef():
    """The other method.declaring path: a bare `GetFoo()` call RHS."""
    dec = _dec(methods=[_method('GetFoo', ret=T_ARRAYLIST)])
    out = dec._rename_locals(['var v1 = GetFoo();'], _method())
    assert out == ['%s obj1 = GetFoo();' % ARRAYLIST]


# ------------------------------------------------------------- counterexamples
def test_regex_match_context_still_declines():
    """A regex Match (the old `m`) is not a MethodDef and must decline."""
    dec = _dec()
    fake_match = re.match(r'var (\w+) = (.*)', 'var v1 = this._properties;')
    assert dec._rhs_ref_type('this._properties;', {}, fake_match) is None


def test_none_context_still_declines():
    dec = _dec()
    assert dec._rhs_ref_type('this._properties;', {}, None) is None


def test_var_branch_value_type_member_still_declines():
    """A struct field could have been boxed; object is the honest type."""
    dec = _dec(fields=[NS(name='_properties', type=TYPES.index(T_STRUCT))])
    out = dec._rename_locals(['var v1 = this._properties;'], _method())
    assert out == ['object obj1 = this._properties;']


def test_var_branch_ambiguous_member_still_declines():
    """Two same-named fields: no unique owner, keep object."""
    dec = _dec(fields=[NS(name='_properties', type=TYPES.index(T_ARRAYLIST)),
                       NS(name='_properties', type=TYPES.index(T_ARRAYLIST))])
    out = dec._rename_locals(['var v1 = this._properties;'], _method())
    assert out == ['object obj1 = this._properties;']


def test_var_branch_without_method_argument_stays_object():
    """method=None is a graceful decline, not an exception."""
    out = _dec()._rename_locals(['var v1 = this._properties;'])
    assert out == ['object obj1 = this._properties;']
