"""`InitializeArray` payloads fold into `new T[n] { ... }`, declines keep text."""
from types import SimpleNamespace as NS

from il2cpp import Decompiler
from il2cpp.dec.build import _BuildMixin


def _fake_il(payload, rows, size):
    """Minimal `Il2Cpp` stand-in for the fold's two lookups.

    ``size`` is the ``__StaticArrayInitTypeSize=N`` the payload's field type
    names, exactly like the metadata row a real RVA field carries.
    """
    typedefs = [NS(name='__StaticArrayInitTypeSize=%d' % size,
                   field_start=0, field_count=0),
                NS(name='E', field_start=0, field_count=0)]
    meta = NS(fields=[NS(name='r%d' % i, token=0) for i in range(16)],
              field_default_values=dict(rows),
              dv_off=0, d=payload, typedefs=typedefs)
    return NS(meta=meta, types=[0, 1], td_of_ty=lambda t: t)


def _dec(il):
    dec = Decompiler.__new__(Decompiler)
    dec.L = NS(il=il)
    return dec


INT3 = b'\x04\x00\x00\x00\x05\x00\x00\x00\x06\x00\x00\x00'
FLOAT2 = b'\x00\x00\xc0\x3f\x00\x00\x00\xc0'


def test_inline_allocation_folds_with_values():
    il = _fake_il(INT3, {7: (0, 0)}, 12)
    out = _dec(il)._fold_static_array_inits([
        '\tRuntimeHelpers.InitializeArray(new int[3], /*fld:7*/ default);',
        '\tA.X = new int[3];',
    ])
    assert out == ['\tA.X = new int[3] { 4, 5, 6 };']


def test_bound_allocation_folds_and_drops_both_lines():
    il = _fake_il(FLOAT2, {8: (0, 0)}, 8)
    out = _dec(il)._fold_static_array_inits([
        '\tvar array1 = new float[2];',
        '\tRuntimeHelpers.InitializeArray(array1, /*fld:8*/ default);',
        '\tB.Y = array1;',
    ])
    assert len(out) == 1 and out[0].startswith('\tB.Y = new float[2] { 1.5')
    assert out[0].endswith('};')


def test_enum_element_declines_and_restores_the_old_marker():
    il = _fake_il(INT3, {7: (0, 0)}, 12)
    out = _dec(il)._fold_static_array_inits([
        '\tRuntimeHelpers.InitializeArray(new E[3], /*fld:7*/ default);',
        '\tA.X = new E[3];',
    ])
    assert out == ['\tRuntimeHelpers.InitializeArray(new E[3], '
                   '/*unknown*/ default);', '\tA.X = new E[3];']


def test_byte_count_mismatch_declines():
    il = _fake_il(INT3, {7: (0, 0)}, 12)
    out = _dec(il)._fold_static_array_inits([
        '\tRuntimeHelpers.InitializeArray(new int[4], /*fld:7*/ default);',
        '\tA.X = new int[4];',
    ])
    assert out[0].endswith('/*unknown*/ default);') and out[1] == '\tA.X = new int[4];'


def test_a_different_consumer_declines():
    il = _fake_il(INT3, {7: (0, 0)}, 12)
    out = _dec(il)._fold_static_array_inits([
        '\tRuntimeHelpers.InitializeArray(new int[3], /*fld:7*/ default);',
        '\tA.X = other;',
    ])
    assert out[0].endswith('/*unknown*/ default);') and out[1] == '\tA.X = other;'


def test_the_fold_runs_from_final_text():
    il = _fake_il(INT3, {7: (0, 0)}, 12)
    dec = _dec(il)
    raw = ['\tRuntimeHelpers.InitializeArray(new int[3], /*fld:7*/ default);',
           '\tA.X = new int[3];']
    assert dec._final_text(raw) == ['\tA.X = new int[3] { 4, 5, 6 };']


def test_build_mixin_owns_the_pass():
    assert hasattr(_BuildMixin, '_fold_static_array_inits')
