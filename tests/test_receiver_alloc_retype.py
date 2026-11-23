"""r16-t1 portable pins: receiver retyping from one metadata-proven allocation.

The narrow family: `T0 tok = new T(...)` is repointed to `T tok` only when T is
a unique concrete reference typedef, the temp has one dominating write, no
by-ref/address escape, every other use is a member access or `return tok;`, and
each accessed member is metadata-declared on T (or its base chain). Decline
pins cover each guard. Reverting `_receiver_alloc_retype` in highlevel.py makes
every `test_fire_*` fail.
"""
from types import SimpleNamespace

from il2cpp import Decompiler


def _td(index, name, flags=0x100103, fs=0, fc=0, value=False, enum=False):
    return SimpleNamespace(index=index, name=name, flags=flags,
                           field_start=fs, field_count=fc,
                           is_valuetype=value, is_enum=enum)


def _dec():
    tds = [
        _td(0, 'Outer'),
        _td(1, '<Start>d__4', fs=0, fc=2),
        _td(2, '<>c__DisplayClass3_0', fs=2, fc=2),
        _td(3, 'Scene', flags=0x102109, fs=4, fc=1, value=True),  # valuetype
        _td(4, 'AbstractThing', flags=0x1001A3),           # abstract class
    ]
    fields = [SimpleNamespace(name=n) for n in
              ('<>1__state', '<>4__this', 'variables', 'parameters', 'm_Handle')]
    methods = [SimpleNamespace(name=n) for n in
               ('.ctor', 'MoveNext', '<ReplaceVariables>b__0', 'get_isLoaded')]
    mids = {1: [0, 1], 2: [0, 2], 3: [3], 4: [0]}
    meta = SimpleNamespace(
        typedefs=tds, fields=fields, methods=methods,
        type_methods=lambda td: mids.get(td.index, []))
    il = SimpleNamespace(meta=meta, base_chain_tds=lambda ti: (ti,))
    dec = Decompiler.__new__(Decompiler)
    dec.L = SimpleNamespace(il=il, meta=meta)
    dec.__dict__['_eq_tdmap'] = {
        'C.<Start>d__4': 1,
        'C.<>c__DisplayClass3_0': 2,
        'UnityEngine.SceneManagement.Scene': 3,
        'C.AbstractThing': 4,
    }
    return dec


def _sm_lines():
    return [
        'unsafe', '{',
        'System.Collections.IEnumerator enumerator1 = new C.<Start>d__4(0);',
        '((byte*)&enumerator1.<>4__this + 0x0)[0] = this;',
        'enumerator1.<>1__state = 0;',
        'enumerator1.<>4__this = this;',
        'return enumerator1;', '}']


def _display_lines():
    return [
        '{',
        'object obj12 = new C.<>c__DisplayClass3_0();',
        'obj12.variables = variables;',
        'obj12.parameters = dictionary1;',
        'Func<T, T> f = new Func<T, T>(obj12.<ReplaceVariables>b__0);', '}']


def test_fire_state_machine_receiver():
    out = _dec()._receiver_alloc_retype(_sm_lines())
    assert 'C.<Start>d__4 enumerator1 = new C.<Start>d__4(0);' in out
    assert 'System.Collections.IEnumerator enumerator1 =' not in '\n'.join(out)
    # member address `&enumerator1.<>4__this` is a beneficiary, not an escape
    assert '&enumerator1.<>4__this' in '\n'.join(out)


def test_fire_display_class_receiver():
    out = _dec()._receiver_alloc_retype(_display_lines())
    assert 'C.<>c__DisplayClass3_0 obj12 = new C.<>c__DisplayClass3_0();' in out
    assert '\nobject obj12 =' not in '\n' + '\n'.join(out)


def test_fire_preserves_return_use():
    out = _dec()._receiver_alloc_retype(_sm_lines())
    assert 'return enumerator1;' in out


def test_declines_value_type_allocation():
    lines = ['{', 'object obj1 = new UnityEngine.SceneManagement.Scene();',
             'if (!obj1.get_isLoaded) { }', '}']
    assert _dec()._receiver_alloc_retype(lines) == lines


def test_declines_unknown_type_spelling():
    lines = ['{', 'object obj1 = new Unknown.Type();', 'obj1.foo = 1;', '}']
    assert _dec()._receiver_alloc_retype(lines) == lines


def test_declines_second_write():
    lines = _sm_lines()[:-1] + ['enumerator1 = null;', '}']
    assert _dec()._receiver_alloc_retype(lines) == lines


def test_declines_byref_escape():
    lines = _sm_lines()
    lines[3] = 'Foo(ref enumerator1);'
    assert _dec()._receiver_alloc_retype(lines) == lines


def test_declines_address_escape_of_temp_itself():
    lines = _sm_lines()
    lines[3] = 'object p = &enumerator1;'
    assert _dec()._receiver_alloc_retype(lines) == lines


def test_declines_undeclared_member():
    lines = ['{', 'object obj12 = new C.<>c__DisplayClass3_0();',
             'obj12.notDeclared = 1;', '}']
    assert _dec()._receiver_alloc_retype(lines) == lines


def test_declines_argument_use():
    lines = ['{', 'object obj12 = new C.<>c__DisplayClass3_0();',
             'Foo(obj12);', 'obj12.variables = variables;', '}']
    assert _dec()._receiver_alloc_retype(lines) == lines


def test_declines_abstract_type():
    lines = ['{', 'object obj1 = new C.AbstractThing();', 'obj1.foo = 1;', '}']
    assert _dec()._receiver_alloc_retype(lines) == lines


def test_declines_already_concrete():
    lines = ['{', 'C.<Start>d__4 e = new C.<Start>d__4(0);',
             'e.<>1__state = 0;', '}']
    assert _dec()._receiver_alloc_retype(lines) == lines
