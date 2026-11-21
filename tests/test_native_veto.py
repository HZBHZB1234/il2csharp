"""The optional Rust veto kernel must never change a lift's decision.

`dec/highlevel.py::_hetero_vetoed` keeps its whole Python implementation as
the fallback; the kernel is a tri-state fast path (1 veto, 0 clean, -1 defer).
These tests pin the tri-state contract on a decision table and, with a real
fixture, compare complete bodies with the kernel on against the Python path.
"""
import pytest

from il2cpp.dec import highlevel

kernel = highlevel._VETO_KERNEL
pytestmark = pytest.mark.skipif(kernel is None,
                                reason='native/vetokernel is not built')


@pytest.mark.parametrize('lines,token,ret_ok,want', [
    (['int v1 = 1;', 'v1.ToString();'], 'v1', False, 0),
    (['int v1 = 1;', 'v1.GetHashCode();'], 'v1', False, 0),
    (['int v1 = 1;', 'Foo(v1);'], 'v1', False, 1),
    (['int v1 = 1;', 'v1.Length = 2;'], 'v1', False, 1),
    (['f(ref v1);'], 'v1', False, 1),
    (['v1[0] = 2;'], 'v1', False, 1),
    (['return v1;'], 'v1', False, 1),
    (['return v1;'], 'v1', True, 0),
    (['return (object)v1;'], 'v1', False, 0),
    (['f(&v1);'], 'v1', False, -1),
    # the caller hands in a MASKED shadow: literals/comments are NULs
    (['\x00' * 13, 'int v1 = 1;'], 'v1', False, 0),
    ([], 'v1', False, 0),
])
def test_tri_state_decision_table(lines, token, ret_ok, want):
    assert kernel.hetero_vetoed(lines, token, ret_ok) == want


def test_body_size_guard_matches_python():
    assert kernel.hetero_vetoed(['x'] * 4001, 'v1', False) == 1


@pytest.mark.game('limbus')
def test_bodies_match_the_python_fallback(raw_game_decompiler):
    il, dec = raw_game_decompiler
    pool = [m for m in il.meta.methods if m.addr][:120]

    def bodies():
        return [(m.index, dec.lift_method(m, il.meta.typedefs[m.declaring]))
                for m in pool]

    saved = highlevel._VETO_KERNEL
    highlevel._VETO_KERNEL = None
    try:
        python = bodies()
    finally:
        highlevel._VETO_KERNEL = saved
    assert bodies() == python
