"""Adversarial audit of SZARRAY-of-parameter reconstruction (review of t32).

`_subst_closed` now closes a `T[]` whose element is a proved generic parameter:
the element closes through the call's own class/method instantiation, the
result is looked up in the binary's `0x1d` row index (`_szarray_row_for`, keyed
by `_closed_type_key` of the element), and when no exact row exists a proved
NON-BYREF REFERENCE element falls back to the binary's `object[]` row (fix
133b's covariance rule). Everything else returns None and keeps today's text.

That is type CONSTRUCTION, so the failure mode is a well-formed but WRONG type:
it compiles, it prints, and no gate sees it. The attacks below are the four a
reviewer can construct from the real metadata:

  1. WRONG INSTANTIATION -- wrong axis (class args feeding a method parameter
     and vice versa), a short/open/unreadable argument, and the caller gate
     that keeps ambiguous shared bodies from supplying arguments at all.
  2. MALFORMED ROW -- the rebuilt spelling must resolve through the tree's own
     readers (`type_from_ptr`, `_type_enum`, `type_name`) and must BE a binary
     row, never a synthetic packing.
  3. OVER-CLOSING -- a parameter that has no proved instantiation keeps
     printing `T[]`.
  4. COVARIANCE FALLBACK -- a struct / byref / open element must NEVER take the
     `object[]` path (that is not assignable), and an exact row always wins over
     it.

Tests marked `game` need a registered fixture; everything else is portable.
"""
import os

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SZARRAY = 0x1D
VAR = 0x13
MVAR = 0x1E


def _load(fixture):
    import sys
    sys.path.insert(0, os.path.join(_ROOT, 'tools'))
    sys.path.insert(0, _ROOT)
    from corpus_common import load as _load_it
    from fixtures import resolve
    fx = resolve(fixture)
    return _load_it(_ROOT, str(fx.metadata), str(fx.binary))


class _Rig:
    """The real `Il2Cpp` plus the row pickers these attacks need."""

    def __init__(self, fixture):
        self.il = il = _load(fixture)
        self.te = il._type_enum

    def name(self, t):
        return None if t is None else self.il.type_name(t)

    def byref(self, t):
        return bool((t[1] >> 29) & 1)

    def closed(self, t):
        return t is not None and self.il._closed_type_key(t) is not None

    def pick(self, enum, need_row=None, rows_only=False):
        for t in self.il.types:
            if not t or self.byref(t) or self.te(t) != enum:
                continue
            if not self.closed(t):
                continue
            has = self.il._szarray_row_for(t) is not None
            if need_row is True and not has:
                continue
            if need_row is False and has:
                continue
            if rows_only and not has:
                continue
            return t
        return None

    def open_szarray(self, enum):
        """A binary `T[]` row whose element is a generic parameter of `enum`."""
        for t in self.il.types:
            if not t or self.te(t) != SZARRAY:
                continue
            elem = self.il.type_from_ptr(t[0]) if t[0] else None
            if elem is None or self.te(elem) != enum:
                continue
            if self.il.meta.generic_parameters[elem[0]][4] is not None:
                return t, elem
        return None, None

    def ordinal(self, elem):
        return self.il.meta.generic_parameters[elem[0]][4]

    def subst(self, row, class_args=None, method_args=None):
        return self.il._subst_closed(row, class_args, method_args)


@pytest.fixture(scope='module')
def rig():
    try:
        return _Rig('survivors-roguelike-kit')
    except Exception as exc:                    # no fixture registered
        pytest.skip('survivors fixture unavailable: %r' % (exc,))


# ------------------------------------------- 3. over-closing (the simplest)


@pytest.mark.game
def test_an_unproved_parameter_stays_open(rig):
    for enum in (MVAR, VAR):
        row, _elem = rig.open_szarray(enum)
        assert row is not None, 'no T[] row for %#x' % enum
        assert rig.subst(row) is None, rig.name(row)
        assert rig.subst(row, None, None) is None
    # the parameter row on its own never closes without arguments
    row, elem = rig.open_szarray(VAR)
    if elem is not None:
        assert rig.subst(elem) is None


# ------------------------------------------------ 1. wrong instantiation


@pytest.mark.game
def test_the_element_feeds_only_its_own_axis(rig):
    s = rig.pick(0x0E, need_row=None) or rig.pick(0x12)
    assert s is not None
    row_m, elem_m = rig.open_szarray(MVAR)
    row_v, elem_v = rig.open_szarray(VAR)
    if row_m is not None:
        om = rig.ordinal(elem_m)
        assert rig.name(rig.subst(row_m, None, [s] * (om + 1))) is not None
        assert rig.subst(row_m, [s] * 4, None) is None       # wrong axis
    if row_v is not None:
        ov = rig.ordinal(elem_v)
        assert rig.name(rig.subst(row_v, [s] * (ov + 1), None)) is not None
        assert rig.subst(row_v, None, [s] * 4) is None       # wrong axis


@pytest.mark.game
def test_short_open_or_unreadable_arguments_decline(rig):
    row, elem = rig.open_szarray(MVAR)
    assert row is not None
    assert rig.subst(row, None, []) is None                  # ordinal out of range
    assert rig.subst(row, None, [elem]) is None              # still open
    assert rig.subst(row, None, [None]) is None              # unreadable
    # an open generic instantiation as the argument is not a proof either
    open_gi = next((t for t in rig.il.types
                    if t and not rig.byref(t) and rig.te(t) == 0x15
                    and rig.il._closed_type_key(t) is None), None)
    if open_gi is not None:
        assert rig.subst(row, None, [open_gi]) is None


@pytest.mark.game
def test_a_shared_body_supplies_no_arguments_at_all(rig):
    # The element type can only be built from a PROVED instantiation, and the
    # caller proof declines when the callee identity is ambiguous: an address
    # with several candidate owners and a receiver whose static type is not
    # exactly the declaring typedef yields no arguments, hence no closure.
    from il2cpp import Lifter
    from il2cpp.expr import Expr
    L = Lifter.__new__(Lifter)
    L.il = rig.il
    L.meta = rig.il.meta
    shown = 0
    for va, c in list(rig.il.addr_to_method.items()):
        cands = rig.il.addr_candidates[va]
        if not cands or len(cands) < 2:
            continue
        mi = c[1] if isinstance(c, tuple) and isinstance(c[1], int) else None
        if mi is None or not (0 <= mi < len(rig.il.meta.methods)):
            continue
        m = rig.il.meta.methods[mi]
        other = next((t for t in rig.il.types
                      if t and not rig.byref(t) and rig.te(t) == 0x12
                      and rig.il.td_of_ty(t) is not None
                      and rig.il.td_of_ty(t) != m.declaring), None)
        if other is None:
            continue
        assert L._call_instantiation_args(None, mi, Expr('this', other), None) == (None, None)
        assert L._call_instantiation_args(None, mi, None, None) == (None, None)
        shown += 1
        if shown >= 3:
            break
    assert shown >= 1, 'no shared-body address to attack'


# ------------------------------------------------------ 2. malformed row


@pytest.mark.game
def test_a_closed_szarray_is_a_binary_row_the_tree_can_read_back(rig):
    elem = rig.pick(0x0E, need_row=True) or rig.pick(0x12, need_row=True)
    assert elem is not None, 'no element row to rebuild'
    row = rig.il._szarray_row_for(elem)
    assert row is not None
    # 1. it IS one of the binary's own type rows (never a synthetic packing)
    assert row in rig.il.types, row
    # 2. the reader recovers the element from the same row
    back = rig.il.type_from_ptr(row[0])
    assert back is not None
    assert rig.il._closed_type_key(back) == rig.il._closed_type_key(elem)
    # 3. tag and element are separate: the enum is 0x1d, the element is not
    assert rig.te(row) == SZARRAY
    assert rig.te(back) != SZARRAY
    # 4. it prints a closed, nameable array type
    name = rig.name(row)
    assert name.endswith('[]'), name
    assert name == rig.name(elem) + '[]', (name, rig.name(elem))
    # 5. and the substitution returns exactly that row's spelling
    row_t, elem_t = rig.open_szarray(MVAR)
    out = rig.subst(row_t, None, [elem] * (rig.ordinal(elem_t) + 1))
    assert rig.name(out) == name, (rig.name(out), name)


@pytest.mark.game
def test_an_element_with_no_binary_row_never_mints_an_index(rig):
    # a reference element with no exact row must take the BINARY object[] row,
    # never a hand-built index; a struct with no row must decline outright
    cls = rig.pick(0x12, need_row=False)
    if cls is not None and rig.il._type_is_ref_elem(cls):
        row_t, elem_t = rig.open_szarray(MVAR)
        out = rig.subst(row_t, None, [cls] * (rig.ordinal(elem_t) + 1))
        assert out is not None
        assert out in rig.il.types
        assert rig.name(out).endswith('[]')
        assert rig.name(out) == 'object[]', rig.name(out)


# ------------------------------------------------- 4. covariance fallback


@pytest.mark.game
def test_a_struct_element_never_takes_the_object_array_path(rig):
    struct = rig.pick(0x11, need_row=False)
    if struct is None:
        pytest.skip('no row-less struct element in this fixture')
    assert rig.il._type_is_ref_elem(struct) is False
    row_t, elem_t = rig.open_szarray(MVAR)
    out = rig.subst(row_t, None, [struct] * (rig.ordinal(elem_t) + 1))
    assert out is None, rig.name(out)


@pytest.mark.game
def test_byref_and_open_elements_never_take_the_object_array_path(rig):
    row_t, elem_t = rig.open_szarray(MVAR)
    byref = next((t for t in rig.il.types if t and rig.byref(t)), None)
    assert byref is not None
    assert rig.il._type_is_ref_elem(byref) is False
    # a byref argument is not a valid type argument at all: the substitution
    # clears the byref bit, so the element can still close -- but the OPEN
    # parameter itself must not.
    assert rig.il._type_is_ref_elem(elem_t) is False
    out = rig.subst(row_t, None, [elem_t])
    assert out is None


@pytest.mark.game
def test_an_exact_row_beats_the_covariance_fallback(rig):
    elem = rig.pick(0x0E, need_row=True)
    if elem is None:
        pytest.skip('no row-bearing reference element in this fixture')
    row_t, elem_t = rig.open_szarray(MVAR)
    out = rig.subst(row_t, None, [elem] * (rig.ordinal(elem_t) + 1))
    assert out is not None
    assert rig.name(out) == rig.name(elem) + '[]', rig.name(out)
    assert rig.name(out) != 'object[]'


# -------------------------------------- the branch is what makes this work


@pytest.mark.game
def test_the_branch_is_load_bearing_for_the_two_survivors_witnesses(rig):
    # Revert detector: with the szarray branch neutralised (an open element
    # returns None, the pre-t32 behaviour) these two sites print `T[]`.
    import il2cpp.runtime.types as T
    row_t, elem_t = rig.open_szarray(MVAR)
    s = rig.pick(0x0E, need_row=True) or rig.pick(0x12)
    args = [s] * (rig.ordinal(elem_t) + 1)
    live = rig.subst(row_t, None, args)
    assert live is not None
    orig = T._TypesMixin._subst_closed

    def neutral(self, ty, class_args, method_args, depth=0):
        if ty is not None and isinstance(ty, tuple) and len(ty) == 2 \
                and ((ty[1] >> 16) & 0xFF) == SZARRAY:
            inner = self.type_from_ptr(ty[0]) if ty[0] else None
            if inner is not None and self._closed_type_key(inner) is None:
                return None
        return orig(self, ty, class_args, method_args, depth)

    T._TypesMixin._subst_closed = neutral
    try:
        dead = rig.il._subst_closed(row_t, None, args)
    finally:
        T._TypesMixin._subst_closed = orig
    assert dead is None, rig.name(dead)
    assert dead != live
