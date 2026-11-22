"""r15-t1: state-machine `new T()` must carry IL2CPP's inlined-ctor state value.

Portable pin (no game binary): a compiler-generated `<Method>d__N` typedef with
one `.ctor(int <>1__state)` whose parameter is named after the `<>1__state`
field.  The pass completes a bare `new T()` from the straight-line state store
that follows it.  Each decline case pins one metadata/native guard; the
"long straight-line run" case proves the gate is structural, not a numeric
statement window.  Reverting the fix in highlevel.py makes the fire tests fail.
"""
from types import SimpleNamespace

from il2cpp import Decompiler


def _dec():
    ctor = SimpleNamespace(name='.ctor', param_count=1, declaring=1)
    move = SimpleNamespace(name='MoveNext', param_count=0, declaring=1)
    other = SimpleNamespace(name='Foo', param_count=0, declaring=2)
    methods = [ctor, move, other]
    params = [[SimpleNamespace(name='<>1__state', type=100)], [], []]
    tds = [SimpleNamespace(index=0, name='Outer', field_start=0, field_count=0),
           SimpleNamespace(index=1, name='<Start>d__4', field_start=0, field_count=2)]
    fields = [SimpleNamespace(name='<>1__state'),
              SimpleNamespace(name='<>2__current')]
    meta = SimpleNamespace(
        typedefs=tds, methods=methods, fields=fields,
        type_methods=lambda td: [0, 1] if td.index == 1 else [2],
        method_params=lambda m: params[methods.index(m)])
    il = SimpleNamespace(types=[None] * 101,
                         type_name=lambda t: 'int' if t == 'I4' else str(t))
    il.types[100] = 'I4'
    dec = Decompiler.__new__(Decompiler)
    dec.L = SimpleNamespace(il=il, meta=meta)
    dec.__dict__['_eq_tdmap'] = {'C.<Start>d__4': 1}
    return dec


def _lines(state='0', between=None):
    if between is None:
        between = ['((byte*)&enumerator1.<>4__this + 0x0)[0] = this;']
    return [
        'unsafe', '{',
        'System.Collections.IEnumerator enumerator1 = new C.<Start>d__4();',
    ] + between + [
        'enumerator1.<>1__state = %s;' % state,
        'enumerator1.<>4__this = this;',
        'return enumerator1;', '}']


def test_fire_completes_ctor_from_state_store():
    out = _dec()._state_machine_ctor_arg(_lines(), None)
    assert 'System.Collections.IEnumerator enumerator1 = new C.<Start>d__4(0);' in out
    # The explicit state store is deliberately kept: it is the same native
    # value (argument is read from it), never a contradicting second state.
    assert 'enumerator1.<>1__state = 0;' in out
    assert len(out) == len(_lines())


def test_fire_preserves_a_negative_state_literal():
    out = _dec()._state_machine_ctor_arg(_lines('-2'), None)
    assert 'new C.<Start>d__4(-2);' in '\n'.join(out)


def test_no_numeric_window_long_straight_line_still_fires():
    """Fourteen intervening field stores: a structural gate, not `<= 8`."""
    between = ['enumerator1.<>2__current = null;'] * 14
    out = _dec()._state_machine_ctor_arg(_lines(between=between), None)
    assert 'new C.<Start>d__4(0);' in '\n'.join(out)


def test_declines_without_a_state_store():
    lines = _lines()
    lines = [s for s in lines if '<>1__state' not in s]
    assert _dec()._state_machine_ctor_arg(lines, None) == lines


def test_declines_when_control_flow_splits_allocation_and_store():
    between = ['if (flag1) {', '}']
    lines = _lines(between=between)
    assert _dec()._state_machine_ctor_arg(lines, None) == lines


def test_declines_when_temp_is_reassigned_between():
    between = ['enumerator1 = null;']
    assert _dec()._state_machine_ctor_arg(_lines(between=between), None) == \
        _lines(between=between)


def test_declines_when_state_store_is_on_a_different_temp():
    lines = _lines()
    lines = [s.replace('enumerator1.<>1__state', 'other1.<>1__state') for s in lines]
    assert _dec()._state_machine_ctor_arg(lines, None) == lines


def test_declines_a_non_literal_state_store():
    lines = _lines()
    lines = [s.replace('= 0;', '= obj23;') if '<>1__state' in s else s for s in lines]
    assert _dec()._state_machine_ctor_arg(lines, None) == lines


def test_declines_unknown_type_spelling():
    dec = _dec()
    dec.__dict__['_eq_tdmap'] = {}
    lines = _lines()
    assert dec._state_machine_ctor_arg(lines, None) == lines


def test_declines_a_ctor_that_does_not_name_the_state_field():
    dec = _dec()
    dec.L.meta.methods[0] = SimpleNamespace(name='.ctor', param_count=1, declaring=7)
    dec.L.meta.method_params = lambda m: [
        SimpleNamespace(name='value', type=100)]
    lines = _lines()
    assert dec._state_machine_ctor_arg(lines, None) == lines
