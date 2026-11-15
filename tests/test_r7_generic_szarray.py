"""r7/t32: `_subst_closed` closes a SZARRAY of a PROVED parameter.

Defect (docs/audit-generics-r7.md rank 1): `_subst_closed` had no branch for
SZARRAY-of-parameter, so an array whose element is a generic parameter passed
through CLOSED-UNSUBSTITUTED and printed `T[]` in a closed instantiation:

    T[] valueArray1 = this.GetComponentsInChildren<SkillCast>();   // CS0246

The fix rebuilds `T[]` through the binary row that carries the exact closed
element -- the same index rule the lifter already uses for a closed szarray
(`_closed_szarray_row`, `il2cpp/lifter/values.py`) -- and declines (None)
when the element stays open or no such row exists. It never substitutes
`object[]`: a `T[]` return of `object[]` is not assignable back to the
closed element type.

Everything below is portable: a real `Il2Cpp` instance built with `__new__`
plus a tiny binary double supplies `types`, `meta` and `type_from_ptr`; the
real `_closed_type_key`, `_szarray_row_for`, `_subst_closed` and `type_name`
run on it, so the asserted spelling is the tree's own.
"""
from types import SimpleNamespace as NS

from il2cpp import Il2Cpp

# --- type tuples: (data, flags); flags byte 2 is the Il2CppType enum ------
CLS_SKILLCAST = (42, 0x12 << 16)     # typedef row 42
CLS_WIDGET = (43, 0x12 << 16)        # a closed class with NO array row
I4 = (5, 0x08 << 16)                 # System.Int32
D = (6, 0x0d << 16)                  # System.Double
VAR_T = (7, 0x13 << 16)              # class VAR, ordinal 0
MVAR_T = (9, 0x1e << 16)             # method MVAR, ordinal 0
MVAR_U = (10, 0x1e << 16)            # method MVAR, ordinal 1

# element Il2CppType rows live at these VAs in the double
(VA_SK, VA_WID, VA_I4, VA_D, VA_VAR, VA_MVAR, VA_MVAR_U,
 VA_ASZ, VA_ARR_OPEN) = range(0x1000, 0x1009)
ELEM = {
    VA_SK: CLS_SKILLCAST,
    VA_WID: CLS_WIDGET,
    VA_I4: I4,
    VA_D: D,
    VA_VAR: VAR_T,
    VA_MVAR: MVAR_T,
    VA_MVAR_U: MVAR_U,
}

# --- the SZARRAY rows the binary carries ----------------------------------
SZ_SK = (VA_SK, 0x1d << 16)                  # SkillCast[]
SZ_I4 = (VA_I4, 0x1d << 16)                  # int[]
SZ_D = (VA_D, 0x1d << 16)                    # double[]
SZ_ASZ = (VA_ASZ, 0x1d << 16)                # SkillCast[][] (element = SZ_SK)
SZ_SK_BYREF = (VA_SK, (0x1d << 16) | (1 << 29))
SZ_OPEN_T = (VA_MVAR, 0x1d << 16)            # T[]  (open input shape, MVAR)
SZ_OPEN_CT = (VA_VAR, 0x1d << 16)            # T[]  (open input shape, class VAR)
# `T[][]` input: an SZARRAY whose element is `T[]`
SZ_OPEN_TT = (VA_ARR_OPEN, 0x1d << 16)
ELEM[VA_ASZ] = SZ_SK
ELEM[VA_ARR_OPEN] = SZ_OPEN_T


def make_il(rows):
    """Real Il2Cpp with a fake binary: only layout/type doubles are supplied."""
    il = Il2Cpp.__new__(Il2Cpp)
    il.__dict__['types'] = list(rows)
    typedefs = [None] * 46
    typedefs[42] = NS(namespace='RGame.RoguelikeKit', name='SkillCast',
                      nested_start=-1, nested_count=0)
    typedefs[43] = NS(namespace='RGame.RoguelikeKit', name='Widget',
                      nested_start=-1, nested_count=0)
    typedefs[44] = NS(namespace='System', name='Object',
                      nested_start=-1, nested_count=0)
    typedefs[45] = NS(namespace='', name='V2', is_valuetype=True,
                      nested_start=-1, nested_count=0)
    gp = [None] * 11
    gp[7] = (0, 'T', 0, 1, 0)          # VAR_T   -> argument ordinal 0
    gp[9] = (0, 'T', 0, 1, 0)          # MVAR_T  -> argument ordinal 0
    gp[10] = (0, 'U', 0, 1, 1)         # MVAR_U  -> argument ordinal 1
    il.__dict__['meta'] = NS(typedefs=typedefs, generic_parameters=gp)
    il.type_from_ptr = lambda ptr: ELEM.get(ptr)
    return il


OBJECT = (44, 0x1c << 16)              # System.Object
VAL_V2 = (45, 0x11 << 16)              # a closed VALUE type


def _object_array_rows():
    """object[] row + its element row (the shape the real binary has)."""
    ELEM[0x2000] = OBJECT
    return (0x2000, 0x1d << 16)


def base_rows():
    # byref rows are listed FIRST on purpose: they must never be rebuild
    # targets (`_closed_szarray_row` skips them too).
    return [SZ_SK_BYREF, SZ_SK, SZ_I4, SZ_D, SZ_ASZ, SZ_OPEN_T]


def test_method_argument_closes_szarray():
    il = make_il(base_rows())
    got = il._subst_closed(SZ_OPEN_T, None, (CLS_SKILLCAST,))
    assert got == SZ_SK, 'MVAR must close to the exact closed array row'
    assert il._type_enum(got) == 0x1d
    assert il.type_from_ptr(got[0]) == CLS_SKILLCAST, \
        'well-formed row: element index in the data half'
    assert il._closed_type_key(got) == (0x1d, (0x12, 42, 0), 0)
    assert il.type_name(got) == 'RGame.RoguelikeKit.SkillCast[]'


def test_class_argument_closes_szarray():
    il = make_il(base_rows())
    got = il._subst_closed(SZ_OPEN_CT, (I4,), None)
    assert got == SZ_I4
    assert il.type_name(got) == 'int[]'


def test_open_element_keeps_todays_none():
    il = make_il(base_rows())
    assert il._subst_closed(SZ_OPEN_T, None, None) is None
    assert il._subst_closed(SZ_OPEN_T, (VAR_T,), ()) is None


def test_reference_element_without_row_uses_object_array_fallback():
    # Widget is a class and the binary has no Widget[] row: fix 133b's
    # covariance rule spells the proved reference element as object[].
    il = make_il(base_rows() + [_object_array_rows()])
    assert il._szarray_row_for(CLS_WIDGET) is None
    got = il._subst_closed(SZ_OPEN_T, None, (CLS_WIDGET,))
    assert got is not None
    assert il._type_enum(got) == 0x1d
    assert il.type_from_ptr(got[0]) == OBJECT
    assert il.type_name(got) == 'object[]'


def test_value_element_without_row_declines_never_object_array():
    # a value type does NOT convert covariantly: keep today's T[]
    il = make_il(base_rows() + [_object_array_rows()])
    assert il._subst_closed(SZ_OPEN_T, None, (VAL_V2,)) is None


def test_exact_row_is_preferred_over_the_object_array_row():
    il = make_il(base_rows() + [_object_array_rows()])
    got = il._subst_closed(SZ_OPEN_T, None, (CLS_SKILLCAST,))
    assert got == SZ_SK, 'the exact SkillCast[] row must win'
    assert il.type_name(got) == 'RGame.RoguelikeKit.SkillCast[]'


def test_reference_element_without_any_row_declines():
    # no exact row AND no object[] row in this binary -> unchanged text
    il = make_il(base_rows())
    assert il._subst_closed(SZ_OPEN_T, None, (CLS_WIDGET,)) is None


def test_already_closed_szarray_is_byte_identical_passthrough():
    il = make_il(base_rows())
    assert il._subst_closed(SZ_SK, None, None) is SZ_SK
    assert il._subst_closed(SZ_SK, (I4,), (CLS_SKILLCAST,)) is SZ_SK


def test_byref_bit_survives_the_rebuild():
    il = make_il(base_rows())
    got = il._subst_closed((VA_MVAR, (0x1d << 16) | (1 << 29)), None,
                           (CLS_SKILLCAST,))
    assert got is not None
    assert il._type_enum(got) == 0x1d
    assert (got[1] >> 29) & 1, 'signature byref must be preserved'
    assert il.type_from_ptr(got[0]) == CLS_SKILLCAST


def test_nested_t_array_closes():
    il = make_il(base_rows())
    got = il._subst_closed(SZ_OPEN_TT, None, (CLS_SKILLCAST,))
    assert got == SZ_ASZ
    assert il.type_name(got) == 'RGame.RoguelikeKit.SkillCast[][]'


def test_mvar_ordinal_selects_the_right_argument():
    il = make_il(base_rows())
    got = il._subst_closed((VA_MVAR_U, 0x1d << 16), None,
                           (CLS_SKILLCAST, I4))
    assert got == SZ_I4, 'MVAR ordinal 1 must pick the second argument'


def test_unreadable_element_declines():
    il = make_il(base_rows())
    # element VA absent from the fake binary
    assert il._subst_closed((0x9999, 0x1d << 16), None,
                            (CLS_SKILLCAST,)) is None


def test_szarray_index_is_per_instance():
    a = make_il(base_rows())
    assert a._szarray_row_for(CLS_SKILLCAST) == SZ_SK
    b = make_il([SZ_I4])                    # different binary, no SkillCast[]
    assert b._szarray_row_for(CLS_SKILLCAST) is None
    assert a._szarray_row_for(CLS_SKILLCAST) == SZ_SK, \
        'instance B must not poison instance A'


def test_byref_row_is_never_the_rebuild_target():
    il = make_il([SZ_SK_BYREF, SZ_SK])
    row = il._szarray_row_for(CLS_SKILLCAST)
    assert row == SZ_SK
    assert not (row[1] >> 29) & 1
