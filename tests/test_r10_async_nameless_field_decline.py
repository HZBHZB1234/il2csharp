"""Portable pin for r10-a1's documented nameless-field-row decline (F2).

`_aggregate_load`'s docstring on main c7b78b7 states that "a row with no
metadata name has no claim and keeps the raw `_field_expr` deref".  Before
the t8 guards, rev-a forced an empty-name row and observed `this.` at
native 0x24 (unitask fixture, <FooAsync>d__6 layout): the enclosing-row
loop built `Expr(base.text + '.' + name)` from `name == ''` and returned
that fragment because its type was non-None.  No real row in the unitask
fixture has an empty name, so this is a malformed-metadata counterexample,
pinned here without a game fixture.

The synthetic metadata below is the minimal shape that reaches the two
`chain` consumers: a value-type receiver at native +0x24 (normalized
metadata displacement 0x34) and one nameless valuetype row at metadata
0x30 whose 8-byte range covers the 4-byte load.  With the guards the call
returns None; with either guard removed it renders `this.`.
"""
from types import SimpleNamespace

from iced_x86 import MemorySize, Register as IReg

from il2cpp import Lifter
from il2cpp.expr import Expr


class _TD:
    is_valuetype = True


class _IL:
    # type row 1 is a value type of size 8 (the nameless row's own type)
    types = [None, (1, 0x11 << 16)]

    def __init__(self, name):
        self._name = name

    def _sf_field_size(self, ty, _):
        return 8

    def _type_enum(self, ty):
        return (ty[1] >> 16) & 0xFF

    def instance_field_chain(self, td):
        if td == 0:
            return {0x30: (self._name, 1)}
        return {}


class _Meta:
    typedefs = [_TD(), _TD()]


def _load(name):
    L = object.__new__(Lifter)
    L.meta = _Meta()
    L.il = _IL(name)
    L.dry = False
    L._current_method = None
    L._aggregate_phi_sources = {}
    L.regs = {'RDI': Expr('this', (0, 0x12 << 16), 'obj')}
    ins = SimpleNamespace(memory_base=IReg.RDI, memory_index=IReg.NONE,
                          memory_displacement=0x24,
                          memory_size=MemorySize.UINT32, ip=0)
    return L._aggregate_load(ins)


def test_nameless_field_row_declines():
    """The documented decline: no metadata name -> no field claim."""
    assert _load('') is None


def test_named_field_row_still_claims():
    """The guard is narrow: the same row with a name keeps its old binding."""
    got = _load('value')
    assert got is not None
    assert got.text.startswith('this.value')
