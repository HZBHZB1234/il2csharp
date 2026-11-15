"""r7/t40: `Nullable<T>` is spelled `X?` by ONE rule, in every position.

The source spells `int?`, `double?`, `TimeSpan?`.  The emitted tree used to spell
the same type `Nullable<int>`, `Nullable<double>`,
`System.Nullable<System.TimeSpan>` -- the same TYPE, a different SPELLING.  The
dangerous position is the generic ARGUMENT: `Func<TSource, int?>` and
`Func<TSource, int>` are different types, so a nullability that is merely
"spelled differently" there is a silent contract error.

The rule lives in `Il2Cpp._generic_inst_name` (`_nullable_inst_name`) -- the one
choke point every type reference goes through -- so a Nullable rendered at top
level (a declaration) and the same metadata row rendered as a generic argument
(through `_argv_names` -> `type_name`) take the identical branch and cannot
disagree again.

Decline-by-default: only `System.Nullable`1<X>` with X a CLOSED value type (a
non-byref VALUE type row, a primitive, or a closed struct instantiation) becomes
`X?`.  An open `T` argument (`T?` would mean a nullable *reference* type under
C# 8), a class argument, an array/pointer/byref argument, a wrong arity and an
unreadable row keep today's `Nullable<X>` byte-identically.

Nothing here needs a game fixture: the binary rows are laid out in memory
(Il2CppType = {u64 data, u32 bits, u32 pad},
 Il2CppGenericClass = {u64 base_type, u64 class_inst},
 Il2CppGenericInst = {u32 argc, u32 pad, u64 argv}) and the metadata table is a
namespace of a few rows.
"""
import struct
from types import SimpleNamespace

import pytest

from il2cpp import Il2Cpp

BASE = 0x400000                      # fake VA base for the laid-out rows
T_NULLABLE = 5                       # typedef indices
T_STRUCT = 6
T_CLASS = 8
T_FUNC = 9
T_DICT = 10
T_ENUM = 11
GP_T = 0                             # generic_parameters row for an open `T`

TE_I4 = 0x08
TE_VALUETYPE = 0x11
TE_CLASS = 0x12
TE_VAR = 0x13
TE_GENERICINST = 0x15
TE_SZARRAY = 0x1d

TD_NAMES = {                        # typedef index -> (namespace, name)
    T_NULLABLE: ('System', 'Nullable`1'),
    T_STRUCT: ('My', 'Struct'),
    T_CLASS: ('My', 'Class'),
    T_FUNC: ('System', 'Func`2'),
    T_DICT: ('System.Collections.Generic', 'Dictionary`2'),
    T_ENUM: ('My', 'Enum'),
}


def td_full(idx):
    ns, nm = TD_NAMES.get(idx, ('', 'T%d' % idx))
    return (ns + '.' + nm) if ns else nm


class FakeBin:
    """Enough of the PE byte surface for `type_from_ptr` / `_argv_names`."""

    def __init__(self, size=8192):
        self.d = bytearray(size)
        self._next = 0

    def alloc(self, n):
        off = self._next
        self._next += (n + 7) & ~7
        return off

    def va2off(self, va):
        if not va:
            return None
        off = va - BASE
        return off if 0 <= off < len(self.d) else None

    def qword(self, va):
        """Read a qword at a VA (the real `Binary.qword` takes a VA too)."""
        off = self.va2off(va)
        if off is None:
            return None
        return struct.unpack_from('<Q', self.d, off)[0]

    def write_u32(self, off, v):
        struct.pack_into('<I', self.d, off, v)

    def write_qword(self, off, v):
        struct.pack_into('<Q', self.d, off, v)


class Layout:
    """Lays Il2CppType / Il2CppGenericClass / Il2CppGenericInst rows down."""

    def __init__(self, bin_):
        self.bin = bin_

    def type_row(self, data, bits):
        """Il2CppType {u64 data, u32 bits} -> its fake VA."""
        off = self.bin.alloc(16)
        self.bin.write_qword(off, data)
        self.bin.write_u32(off + 8, bits)
        return BASE + off

    def typedef_va(self, td, te):
        return self.type_row(td, te << 16)

    def generic_class(self, base_td, arg_vas, base_te=TE_VALUETYPE):
        """GENERICINST tuple for `base_td<args...>` (writes all its rows)."""
        argv = self.bin.alloc(8 * len(arg_vas))
        for k, va in enumerate(arg_vas):
            self.bin.write_qword(argv + 8 * k, va)
        inst = self.bin.alloc(16)
        self.bin.write_u32(inst, len(arg_vas))          # argc (+pad)
        self.bin.write_qword(inst + 8, BASE + argv)      # argv
        gc = self.bin.alloc(16)
        self.bin.write_qword(gc, self.typedef_va(base_td, base_te))
        self.bin.write_qword(gc + 8, BASE + inst)        # class_inst
        return (BASE + gc, TE_GENERICINST << 16)

    def nullable(self, arg_vas):
        return self.generic_class(T_NULLABLE, arg_vas)

    def var(self, gp_index=GP_T):
        return self.type_row(gp_index, TE_VAR << 16)

    def szarray(self, elem_ty):
        """`X[]`: the SZARRAY row's data points at a copy of X's type row."""
        return (self.type_row(elem_ty[0], elem_ty[1]), TE_SZARRAY << 16)


def make_il():
    """A minimal `Il2Cpp` with just the rows the Nullable rule reads."""
    il = Il2Cpp.__new__(Il2Cpp)
    il.bin = FakeBin()
    il._type_by_ptr = {}
    il.types = []
    il.meta = SimpleNamespace(
        typedefs=[SimpleNamespace(
            index=i, name=TD_NAMES.get(i, ('', 'T%d' % i))[1],
            namespace=TD_NAMES.get(i, ('', ''))[0],
            is_valuetype=i in (T_STRUCT, T_ENUM), is_enum=i == T_ENUM,
            generic_container=-1)
            for i in range(max(TD_NAMES) + 1)],
        generic_parameters=[(100, 'T', 0, 0, 0)],
        generic_containers=[],
    )
    il.typedef_full = td_full
    il._distribute_nested_args = lambda *a, **k: None      # no nested owners
    il.layout = Layout(il.bin)
    return il


@pytest.fixture()
def il():
    return make_il()


# --------------------------------------------------------------- the rule
def test_declaration_position_spells_the_nullable_suffix(il):
    """Top level: `Nullable<MyStruct>` is the C# `MyStruct?`."""
    ty = il.layout.nullable([il.layout.typedef_va(T_STRUCT, TE_VALUETYPE)])
    assert il.type_name(ty) == 'My.Struct?'


def test_primitive_argument(il):
    ty = il.layout.nullable([il.layout.type_row(0, TE_I4 << 16)])
    assert il.type_name(ty) == 'int?'


def test_enum_argument(il):
    ty = il.layout.nullable([il.layout.typedef_va(T_ENUM, TE_VALUETYPE)])
    assert il.type_name(ty) == 'My.Enum?'


def test_generic_argument_position_uses_the_same_rule(il):
    """The SAME metadata row, both positions: one rule, one spelling."""
    lay = il.layout
    nul = lay.nullable([lay.typedef_va(T_STRUCT, TE_VALUETYPE)])
    # a generic ARGUMENT is an Il2CppType row pointing at the same instantiation
    nul_as_arg = lay.type_row(nul[0], nul[1])
    fn = lay.generic_class(T_FUNC, [nul_as_arg,
                                    lay.typedef_va(T_STRUCT, TE_VALUETYPE)],
                           base_te=TE_CLASS)
    assert il.type_name(fn) == 'System.Func<My.Struct?, My.Struct>'
    # ... and the declaration spelling of that row is the same token
    assert il.type_name(nul) == 'My.Struct?'
    assert 'My.Struct?' in il.type_name(fn)


def test_szarray_of_nullable(il):
    """`Nullable<int>[]` -> `int?[]` (the array path appends its suffix)."""
    lay = il.layout
    nul = lay.nullable([lay.type_row(0, TE_I4 << 16)])
    assert il.type_name(lay.szarray(nul)) == 'int?[]'


# ------------------------------------------------------- the decline arms
def test_open_type_parameter_argument_declines(il):
    """`T?` would be a nullable REFERENCE type under C# 8: keep `Nullable<T>`."""
    ty = il.layout.nullable([il.layout.var()])
    assert il.type_name(ty) == 'System.Nullable<T>'


def test_class_argument_declines(il):
    """`Nullable<MyClass>` is not legal C#, so no `?` may be invented."""
    ty = il.layout.nullable([il.layout.typedef_va(T_CLASS, TE_CLASS)])
    assert il.type_name(ty) == 'System.Nullable<My.Class>'


def test_byref_argument_declines(il):
    lay = il.layout
    inner = lay.type_row(0, TE_I4 << 16)
    byref = lay.type_row(inner, (TE_I4 << 16) | (1 << 29))
    ty = lay.nullable([byref])
    out = il.type_name(ty)
    assert '?' not in out.replace('Nullable', '')
    assert out.startswith('System.Nullable<')


def test_wrong_arity_and_foreign_definition_decline(il):
    """Only `Nullable<X>` (arity 1) is a `?`; other generics are untouched."""
    lay = il.layout
    two = lay.generic_class(T_DICT, [lay.typedef_va(T_STRUCT, TE_VALUETYPE),
                                     lay.type_row(0, TE_I4 << 16)],
                            base_te=TE_CLASS)
    assert il.type_name(two) == ('System.Collections.Generic.Dictionary'
                                 '<My.Struct, int>')
    assert '?' not in il.type_name(two)


def test_non_nullable_generics_are_byte_identical(il):
    lay = il.layout
    fn = lay.generic_class(T_FUNC, [lay.type_row(0, TE_I4 << 16),
                                    lay.typedef_va(T_STRUCT, TE_VALUETYPE)],
                           base_te=TE_CLASS)
    assert il.type_name(fn) == 'System.Func<int, My.Struct>'


def test_unreadable_instantiation_declines(il):
    """A NULL/garbage generic-inst pointer degrades exactly as before."""
    assert il.type_name((0xdeadbeef, TE_GENERICINST << 16)) == 'object'


# ------------------------------------------------- the fail-if-reverted pin
def test_neutralising_the_rule_restores_the_bracket_spelling(il, monkeypatch):
    """Reverting the branch is exactly this patch -- and the tests fail.

    `_nullable_inst_name` returning None IS the pre-fix behaviour, so every
    assertion above is a regression test for the rule.
    """
    ty = il.layout.nullable([il.layout.typedef_va(T_STRUCT, TE_VALUETYPE)])
    assert il.type_name(ty) == 'My.Struct?'
    monkeypatch.setattr(Il2Cpp, '_nullable_inst_name',
                        lambda self, *a, **k: None)
    il.__dict__.pop('_tn_cache', None)
    assert il.type_name(ty) == 'System.Nullable<My.Struct>'
