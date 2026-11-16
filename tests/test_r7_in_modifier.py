"""Round 7: the `in` parameter modifier, proved per PARAMETER row.

`param_modifier` (il2cpp/csharp.py) reads only the Il2CppType flags: a
byref parameter with ParamAttributes Out-without-In is `out`, everything
else is `ref`. That is deliberately flag-only, because `[In]` does not
distinguish C# `ref` from C# `in` -- Roslyn sets `[In]` on both, and the two
spell differently at every call site.

The exact fact is `System.Runtime.CompilerServices.IsReadOnlyAttribute` on
the PARAMETER row (image-scoped: parameter tokens are image-local rids).
`param_csharp_modifier` consults it and emits `in ` only when all of:

  * the Il2CppType is a byref (bit 29), and
  * the parameter row carries that attribute ctor row (`has_custom_attr`
    returns True -- None, i.e. an unreadable blob, declines), and
  * the parameter is not `out` (C# forbids `out` + `in`; `out` wins and the
    malformed pair is recorded on the Il2Cpp instance).

Everything else keeps the pre-round-7 text byte-identically: an unproved
byref stays `ref`, a non-byref stays bare, `out` stays `out`.

These tests are portable: the metadata is a stub with the real shapes
(Il2CppType tuples, ParamDef rows with tokens, the attribute verdict).
"""
import os
import sys
from types import SimpleNamespace as NS

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import pytest

from il2cpp import csharp
from il2cpp.csharp import (PARAM_READONLY_ATTR, param_body_veto,
                           param_csharp_modifier, param_modifier)

EXTENSION_ATTR = 'System.Runtime.CompilerServices.ExtensionAttribute'
from il2cpp.emitter import Emitter

# --- Il2CppType tuples: (data, bits) ---------------------------------------
VOID = (0, 0x01 << 16)
INT = (0, 0x08 << 16)
BYREF = 1 << 29
REF_INT = (0, BYREF | (0x08 << 16))            # `ref int`  (no ParamAttributes)
IN_INT = (0, BYREF | (0x08 << 16) | 0x01)      # `in int`   (ParamAttributes In)
OUT_INT = (0, BYREF | (0x08 << 16) | 0x02)     # `out int`  (Out without In)
INOUT_INT = (0, BYREF | (0x08 << 16) | 0x03)   # [In, Out] byref -> still `ref`
IN_STRUCT = (77, BYREF | (0x11 << 16) | 0x01)  # `in SomeStruct`
REF_STRUCT = (77, BYREF | (0x11 << 16))

TYPE_NAMES = {VOID: 'void', INT: 'int', REF_INT: 'int', IN_INT: 'int',
              OUT_INT: 'int', INOUT_INT: 'int', IN_STRUCT: 'SomeStruct',
              REF_STRUCT: 'SomeStruct'}
I_VOID, I_INT, I_REF_INT, I_IN_INT, I_OUT_INT, I_INOUT_INT, I_IN_STRUCT, \
    I_REF_STRUCT = range(8)
TYPES = [VOID, INT, REF_INT, IN_INT, OUT_INT, INOUT_INT, IN_STRUCT, REF_STRUCT]

STATIC_CLASS = 0x80 | 0x100        # abstract + sealed == `static class`


# ---------------------------------------------------------------------------
# stub metadata / il
# ---------------------------------------------------------------------------
class _AttrIl:
    """Il2Cpp stand-in: type table plus the attribute verdict per token.

    `verdicts` maps a parameter token to True (marker present), False (no
    marker) or None (the blob cannot be decoded).
    """

    def __init__(self, verdicts=None, raise_on_attr=False, ext=()):
        self.types = list(TYPES)
        self.meta = NS(methods=[], typedefs=[])
        self._verdicts = dict(verdicts or {})
        self._raise = raise_on_attr
        self._ext = set(ext)        # tokens carrying the extension marker
        self.attr_calls = []

    def type_name(self, t):
        return TYPE_NAMES.get(t, 'object')

    def _type_enum(self, t):
        return (t[1] >> 16) & 0xFF if t else 0

    def _nested_owner(self, ti):
        return None

    def _type_param_names(self, td):
        return []

    def has_custom_attr(self, token, full_name, image=-1):
        self.attr_calls.append((token, full_name, image))
        if self._raise:
            raise RuntimeError('attribute blob unreadable')
        if full_name == EXTENSION_ATTR:
            return token in self._ext
        if full_name != PARAM_READONLY_ATTR:
            return False
        return self._verdicts.get(token, False)


def P(type_index, name, token):
    return NS(type=type_index, name=name, token=token)


def M(name='Foo', static=True, ps=(), image=0, index=0, generic_container=-1,
      return_type=I_VOID):
    return NS(name=name, is_static=static, return_type=return_type,
              flags=0x16 if static else 0x06, declaring=10,
              generic_container=generic_container, parameter_start=0,
              ps=list(ps), token=0x06000000 | (index + 1), image=image,
              index=index, param_count=len(ps), addr=0, slot=0xFFFF)


def TD(flags=STATIC_CLASS, name='Ext', index=10):
    return NS(index=index, name=name, namespace='', flags=flags, parent=-1,
              generic_container=-1, declaring=-1, interfaces_count=0,
              nested_count=0, nested_start=0, method_start=0, method_count=0,
              vtable_count=0, is_valuetype=False, is_enum=False)


def make_emitter(il, methods, typedefs):
    e = Emitter.__new__(Emitter)
    base = il.meta
    for m in methods:
        m.index = len(base.methods)
        base.methods.append(m)
    for td in typedefs:
        while len(base.typedefs) <= td.index:
            base.typedefs.append(NS(index=len(base.typedefs), namespace='',
                                    name='', declaring=-1, generic_container=-1,
                                    is_valuetype=False, method_start=0,
                                    method_count=0))
        base.typedefs[td.index] = td
    e.il = il
    e.meta = NS(methods=base.methods, typedefs=base.typedefs, fields=[],
                generic_containers=[], generic_parameters=[], gp_constraints=[],
                param_default_values={},
                getstr=lambda i: 'P',
                method_params=lambda m: getattr(m, 'ps', []),
                type_methods=lambda td: [], type_fields=lambda td: [],
                generic_container_params=lambda gc: [],
                generic_param=lambda gi: None,
                generic_param_constraints=lambda gi: [])
    return e


def sig(il, m, td):
    e = make_emitter(il, [m], [td])
    return e.method_sig(m, td)


# ---------------------------------------------------------------------------
# 1. the proven modifier itself
# ---------------------------------------------------------------------------
def test_readonly_byref_row_renders_in():
    il = _AttrIl({0x08000001: True})
    p = P(I_IN_INT, 'value', 0x08000001)
    assert param_csharp_modifier(il, p, TYPES[I_IN_INT], 0) == 'in '
    # the flag-only function keeps its old answer for the same tuple
    assert param_modifier(TYPES[I_IN_INT]) == 'ref '


def test_byref_without_the_marker_keeps_ref():
    il = _AttrIl({0x08000001: False})
    p = P(I_REF_INT, 'value', 0x08000001)
    assert param_csharp_modifier(il, p, TYPES[I_REF_INT], 0) == 'ref '


def test_undecodable_attribute_blob_declines_to_ref():
    il = _AttrIl({0x08000001: None})
    p = P(I_REF_INT, 'value', 0x08000001)
    assert param_csharp_modifier(il, p, TYPES[I_REF_INT], 0) == 'ref '


def test_attribute_decoder_that_raises_declines_to_ref():
    il = _AttrIl({0x08000001: True}, raise_on_attr=True)
    p = P(I_REF_INT, 'value', 0x08000001)
    assert param_csharp_modifier(il, p, TYPES[I_REF_INT], 0) == 'ref '


def test_out_wins_over_the_marker_and_the_anomaly_is_recorded():
    il = _AttrIl({0x08000009: True})
    p = P(I_OUT_INT, 'value', 0x08000009)
    assert param_csharp_modifier(il, p, TYPES[I_OUT_INT], 0) == 'out '
    store = il.__dict__.get('_param_anomalies') or {}
    assert any('token=0x8000009' in k for k in store), store


def test_out_without_the_marker_is_plain_out_and_records_nothing():
    il = _AttrIl({0x0800000a: False})
    p = P(I_OUT_INT, 'value', 0x0800000a)
    assert param_csharp_modifier(il, p, TYPES[I_OUT_INT], 0) == 'out '
    assert not il.__dict__.get('_param_anomalies')


def test_in_out_byref_flags_stay_ref_without_the_marker():
    """[In, Out] ParamAttributes alone are NOT `in` (that was the trap)."""
    il = _AttrIl({0x0800000b: False})
    p = P(I_INOUT_INT, 'value', 0x0800000b)
    assert param_csharp_modifier(il, p, TYPES[I_INOUT_INT], 0) == 'ref '


def test_non_byref_parameter_never_takes_a_modifier():
    il = _AttrIl({0x0800000c: True})
    p = P(I_INT, 'value', 0x0800000c)
    assert param_csharp_modifier(il, p, TYPES[I_INT], 0) == ''
    assert il.attr_calls == []       # not even consulted


def test_the_image_is_part_of_the_proof():
    """Parameter tokens are image-local rids: the image must reach the
    decoder unchanged (a wrong image is a wrong row)."""
    il = _AttrIl({0x0800000d: True})
    p = P(I_IN_INT, 'value', 0x0800000d)
    assert param_csharp_modifier(il, p, TYPES[I_IN_INT], 7) == 'in '
    assert il.attr_calls == [(0x0800000d, PARAM_READONLY_ATTR, 7)]


def test_flag_only_helper_is_unchanged_for_every_shape():
    assert param_modifier(None) == ''
    assert param_modifier(TYPES[I_INT]) == ''
    assert param_modifier(TYPES[I_REF_INT]) == 'ref '
    assert param_modifier(TYPES[I_IN_INT]) == 'ref '
    assert param_modifier(TYPES[I_OUT_INT]) == 'out '
    assert param_modifier(TYPES[I_INOUT_INT]) == 'ref '


# ---------------------------------------------------------------------------
# 2. declaration sites
# ---------------------------------------------------------------------------
def test_method_signature_renders_in():
    il = _AttrIl({0x08000001: True})
    m = M(name='Read', static=False, ps=[P(I_IN_STRUCT, 'value', 0x08000001)])
    assert sig(il, m, TD(flags=0)) == 'public void Read(in SomeStruct value)'


def test_method_signature_keeps_ref_for_the_same_row_without_the_marker():
    il = _AttrIl({0x08000001: False})
    m = M(name='Read', static=False, ps=[P(I_REF_STRUCT, 'value', 0x08000001)])
    assert sig(il, m, TD(flags=0)) == 'public void Read(ref SomeStruct value)'


def test_method_signature_keeps_out():
    il = _AttrIl({0x08000001: True})
    m = M(name='Read', static=False, ps=[P(I_OUT_INT, 'value', 0x08000001)])
    assert sig(il, m, TD(flags=0)) == 'public void Read(out int value)'


def test_mixed_parameter_list_edits_only_the_proved_row():
    il = _AttrIl({0x08000002: True})
    m = M(name='Mix', static=False,
          ps=[P(I_REF_INT, 'a', 0x08000001), P(I_IN_INT, 'b', 0x08000002),
              P(I_OUT_INT, 'c', 0x08000003), P(I_INT, 'd', 0x08000004)])
    assert sig(il, m, TD(flags=0)) == \
        'public void Mix(ref int a, in int b, out int c, int d)'


def test_constructor_parameters_use_the_same_proof():
    il = _AttrIl({0x08000001: True})
    ctor = M(name='.ctor', static=False, ps=[P(I_IN_STRUCT, 'value', 0x08000001)])
    td = TD(index=10, name='Bag')
    e = make_emitter(il, [ctor], [td])
    assert e.ctor_sig(ctor, td) == 'public Bag(in SomeStruct value)'


def test_delegate_parameters_use_the_same_proof():
    il = _AttrIl({0x08000001: True})
    inv = M(name='Invoke', static=False, return_type=I_VOID,
            ps=[P(I_IN_STRUCT, 'value', 0x08000001)])
    td = NS(index=30, name='Handler', namespace='', flags=0, parent=-1,
            generic_container=-1, declaring=-1, interfaces_count=0,
            nested_count=0, nested_start=0, method_start=0, method_count=1,
            vtable_count=0, is_valuetype=False, is_enum=False, mis=[0])
    e = make_emitter(il, [inv], [NS(index=10), td])
    e._is_delegate_td = lambda t: t is td
    e._delegate_viable = lambda t: True
    e._delegate_invoke = lambda t: inv
    out = []
    assert e.emit_delegate(td, out, '')
    assert out[-1].endswith('delegate void Handler(in SomeStruct value);')


def test_conversion_operator_keeps_the_in_marker():
    """The operator path strips `ref `/`out ` (operators cannot take them);
    `in` is legal there and must survive -- it is what the source wrote
    (`implicit operator ValueTask(in UniTask self)`)."""
    il = _AttrIl({0x08000001: True})
    m = M(name='op_Implicit', static=True,
          ps=[P(I_IN_STRUCT, 'value', 0x08000001)], return_type=I_INT)
    e = make_emitter(il, [m], [TD(index=10)])
    e.il.op_collision_conv = lambda *a: 'implicit'
    out = e.method_sig(m, TD(index=10))
    assert 'operator' in out and '(in SomeStruct value)' in out


# ---------------------------------------------------------------------------
# 3. the byref extension receiver (`this in T`)
# ---------------------------------------------------------------------------
def test_in_receiver_takes_this():
    """`this in T x` is the exact C# spelling of a readonly-ref receiver,
    and `in ` only exists when the parameter row carries the marker."""
    il = _AttrIl(ext=(0x06000001,), verdicts={0x08000001: True})
    m = M(name='AsValueTask', ps=[P(I_IN_STRUCT, 'value', 0x08000001)])
    assert sig(il, m, TD()) == 'public static void AsValueTask(this in SomeStruct value)'


def test_ref_receiver_still_declines_this():
    il = _AttrIl(ext=(0x06000001,), verdicts={0x08000001: False})
    m = M(name='AsValueTask', ps=[P(I_REF_STRUCT, 'value', 0x08000001)])
    assert sig(il, m, TD()) == 'public static void AsValueTask(ref SomeStruct value)'


def test_out_receiver_declines_this():
    il = _AttrIl(ext=(0x06000001,), verdicts={0x08000001: True})
    m = M(name='AsValueTask', ps=[P(I_OUT_INT, 'value', 0x08000001)])
    out = sig(il, m, TD())
    assert 'this ' not in out and '(out int value)' in out


def test_this_prefix_rule_is_keyed_on_the_proved_modifier():
    e = make_emitter(_AttrIl(), [], [])
    p = P(I_IN_STRUCT, 'value', 0x08000001)
    assert e._sig_param_prefix(None, 0, p, TYPES[I_IN_STRUCT], 'in ',
                               ext_recv=True) == 'this '
    assert e._sig_param_prefix(None, 0, p, TYPES[I_REF_STRUCT], 'ref ',
                               ext_recv=True) == ''
    assert e._sig_param_prefix(None, 0, p, TYPES[I_OUT_INT], 'out ',
                               ext_recv=True) == ''
    assert e._sig_param_prefix(None, 0, p, TYPES[I_IN_STRUCT], 'in ',
                               ext_recv=False) == ''

# ---------------------------------------------------------------------------
# 4. the BODY-SIDE veto (repair round 2): the attribute alone is not enough
# ---------------------------------------------------------------------------
BODY_CLEAN = [
    "System.IntPtr num1 = this.cam.transform.m_CachedPtr;",
    "this.timemult = 1.0f;",
    "UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException(waiter);",
    "return DecCalc.VarDecCmpSub(d1);",          # reads only
    'Debug.Log("ref waiter");',                  # a literal, not a use
    "// ref waiter",                             # a comment, not a use
]


@pytest.mark.parametrize('line', [
    "DecCalc.VarDecCmpSub(ref waiter, ref d2);",          # A: byref pass
    "System.TimeZoneInfo.TryCreate(ref waiter);",          # A
    "TryGet(out waiter);",                                 # A: out pass
    "((byte*)&waiter)[0] = 1;",                            # B: address-of
    "waiter = default;",                                   # C: writes the param
    "waiter.field = 1;",                                   # D: writes through it
    "waiter[0] = 1;",                                      # D: index write
    "((byte*)waiter + 0x10)[0] = 1;",                      # E: raw write
    "*(waiter) = 1;",                                      # E
])
def test_a_body_that_uses_the_parameter_by_writable_reference_vetoes_in(line):
    assert param_body_veto([line], 'waiter') is True


@pytest.mark.parametrize('line', BODY_CLEAN)
def test_a_read_only_body_does_not_veto_in(line):
    assert param_body_veto([line], 'waiter') is False


def test_the_veto_ignores_a_lookalike_name_and_a_field_of_the_same_name():
    body = ["this.waiter2 = 1;", "obj.waiter = 2;", "waiterCount = 3;"]
    assert param_body_veto(body, 'waiter') is False


def test_the_veto_declines_when_there_is_no_body():
    assert param_body_veto(None, 'waiter') is False
    assert param_body_veto([], 'waiter') is False
    assert param_body_veto(['int x = 0;'], '') is False


def test_a_vetoing_body_keeps_the_modifier_at_ref():
    il = _AttrIl({0x08000001: True})
    p = P(I_IN_STRUCT, 'value', 0x08000001)
    assert param_csharp_modifier(il, p, TYPES[I_IN_STRUCT], 0,
                                 body_veto=True) == 'ref '
    assert param_csharp_modifier(il, p, TYPES[I_IN_STRUCT], 0,
                                 body_veto=False) == 'in '


def test_the_veto_never_touches_out_or_a_non_byref():
    il = _AttrIl({0x08000009: True, 0x0800000a: True})
    assert param_csharp_modifier(il, P(I_OUT_INT, 'v', 0x08000009),
                                 TYPES[I_OUT_INT], 0, body_veto=True) == 'out '
    assert param_csharp_modifier(il, P(I_INT, 'v', 0x0800000a),
                                 TYPES[I_INT], 0, body_veto=True) == ''


def test_method_signature_vetoes_from_the_lifted_body():
    il = _AttrIl({0x08000001: True})
    m = M(name='Cmp', static=False, ps=[P(I_IN_STRUCT, 'value', 0x08000001)])
    td = TD(flags=0)
    clean = ["return DecCalc.VarDecCmpSub(value);"]
    dirty = ["return DecCalc.VarDecCmpSub(ref value);"]
    e = make_emitter(il, [m], [td])
    assert 'in SomeStruct value' in e.method_sig(m, td, clean)
    assert '(ref SomeStruct value)' in e.method_sig(m, td, dirty)


def test_constructor_signature_vetoes_from_the_lifted_body():
    il = _AttrIl({0x08000001: True})
    ctor = M(name='.ctor', static=False, ps=[P(I_IN_STRUCT, 'value', 0x08000001)])
    td = TD(index=10, name='Bag')
    e = make_emitter(il, [ctor], [td])
    assert e.ctor_sig(ctor, td, ["this.value = value;"]) == \
        'public Bag(in SomeStruct value)'
    assert e.ctor_sig(ctor, td, ["System.TimeZoneInfo.Init(ref value);"]) == \
        'public Bag(ref SomeStruct value)'


def test_a_vetoed_receiver_loses_this_too():
    il = _AttrIl({0x08000001: True}, ext=(0x06000001,))
    m = M(name='AsValueTask', ps=[P(I_IN_STRUCT, 'value', 0x08000001)])
    td = TD()
    e = make_emitter(il, [m], [td])
    assert 'this in SomeStruct value' in e.method_sig(
        m, td, ["return MyTask.FromResult(value);"])
    vetoed = e.method_sig(m, td, ["return MyTask.FromResult(ref value);"])
    assert 'this ' not in vetoed and '(ref SomeStruct value)' in vetoed


# ---------------------------------------------------------------------------
# 5. population pin (game): the vetoed set is exactly the 11 body
#    contradictions; every other marked row keeps `in`.
# ---------------------------------------------------------------------------
def _load_unitask():
    sys.path.insert(0, os.path.join(_ROOT, 'tools'))
    from corpus_common import load as _load_it
    from fixtures import resolve
    fx = resolve('unitask')
    return _load_it(_ROOT, str(fx.metadata), str(fx.binary))


@pytest.mark.game
def test_vetoed_rows_are_exactly_the_body_contradictions():
    from il2cpp import Decompiler, Lifter
    try:
        il = _load_unitask()
    except Exception as exc:                      # noqa: BLE001
        pytest.skip('unitask fixture unavailable: %r' % (exc,))
    md = il.meta
    dec = Decompiler(Lifter(il))
    marked = vetoed = 0
    names = []
    for m in md.methods:
        if m.image is None or m.image < 0 or not (0 <= m.declaring < len(md.typedefs)):
            continue
        td = md.typedefs[m.declaring]
        body = None
        if m.addr:
            try:
                body = dec.lift_method(m, td)
            except Exception:                     # noqa: BLE001
                body = None
        for p in md.method_params(m):
            ty = il.types[p.type] if 0 <= p.type < len(il.types) else None
            if ty is None or not ((ty[1] >> 29) & 1) or (ty[1] & 3) == 2:
                continue
            if il.has_custom_attr(p.token, PARAM_READONLY_ATTR, m.image) is not True:
                continue
            marked += 1
            if param_body_veto(body, p.name):
                vetoed += 1
                names.append('%s.%s(%s)' % (td.name, m.name, p.name))
    assert marked == 282, marked
    assert vetoed == 11, (vetoed, names)
    assert il.__dict__.get('_param_anomalies') in (None, {})
    # the vetoed rows are the mscorlib TimeZoneInfo/DecCalc pair and one
    # PhysicsModule call; no UniTask row is vetoed
    assert sum(1 for n in names if n.startswith('TimeZoneInfo')) == 7, names
    assert sum(1 for n in names if n.startswith('DecCalc')) == 3, names
    assert sum(1 for n in names if n.startswith('Physics.')) == 1, names

# ---------------------------------------------------------------------------
# 6. the CALLER-side half (repair round 3): an `in` parameter's argument
#    omits the `ref` keyword -- always legal C#, purely textual, and it is
#    what keeps a declaration and its call sites from disagreeing (CS1615).
# ---------------------------------------------------------------------------
from il2cpp.emitter import Emitter, _split_arg_spans          # noqa: E402


def _pass(buf, table):
    e = Emitter.__new__(Emitter)
    e.__dict__['_in_decl_map'] = table
    return e._drop_ref_for_in(buf)


def test_the_argument_splitter_respects_nesting_literals_and_unclosed_calls():
    assert _split_arg_spans('M(ref a, b, c)', 1)[0] == ['ref a', ' b', ' c']
    assert _split_arg_spans('M(a, (b, c), g(h))', 1)[0] == ['a', ' (b, c)', ' g(h)']
    assert _split_arg_spans('M("a,b", c)', 1)[0] == ['"a,b"', ' c']
    assert _split_arg_spans('M()', 1)[0] == ['']
    assert _split_arg_spans('M(a, b', 1) is None


@pytest.mark.parametrize('table,line,expected', [
    ({('', 'M', 2): {0: True}}, 'obj.M(ref x, y);', 'obj.M(x, y);'),
    ({('', 'M', 2): {0: False}}, 'obj.M(ref x, y);', 'obj.M(ref x, y);'),
    ({('', 'M', 3): {0: True}}, 'obj.M(a, ref b, ref c);', 'obj.M(a, ref b, ref c);'),
    ({('', 'M', 3): {0: False, 1: True}}, 'obj.M(a, ref b, ref c);',
     'obj.M(a, b, ref c);'),
    # arity-aware: the 1-arg `in` overload and the 2-arg `object` overload
    # of the same name are different call shapes
    ({('', 'M', 1): {0: True}, ('', 'M', 2): {0: False}}, 'obj.M(ref x);',
     'obj.M(x);'),
    ({('', 'M', 2): {0: True}}, 'obj.M(ref x);', 'obj.M(ref x);'),
    ({('', 'M', 1): {0: True}}, 'obj.M(out x);', 'obj.M(out x);'),
    ({('', 'Other', 1): {0: True}}, 'obj.M(ref x);', 'obj.M(ref x);'),
    ({('', 'N', 1): {0: True}}, 'M(outer(ref q), N(ref p));',
     'M(outer(ref q), N(p));'),
    ({('', 'M', 1): {0: True}}, 'Debug.Log("M(ref x)");', 'Debug.Log("M(ref x)");'),
    ({('', 'M', 1): {0: True}}, '// M(ref x)', '// M(ref x)'),
    ({('', 'M', 2): {0: True}}, 'obj.M(ref x,', 'obj.M(ref x,'),
])
def test_the_caller_side_pass_drops_only_the_proved_keyword(table, line, expected):
    assert _pass([line], table) == [expected]


def test_a_disagreeing_overload_set_never_rewrites():
    e = Emitter.__new__(Emitter)
    e.__dict__['_in_decl_map'] = {}
    e._note_in_decl('M', ['in ', 'ref '])       # arity 2: 0 in, 1 ref
    e._note_in_decl('M', ['ref ', 'in '])       # same arity, disagrees on 0
    assert e.__dict__['_in_decl_map'][('', 'M', 2)][0] is False
    e.__dict__['_in_decl_map'] = {}
    e._note_in_decl('M', ['in '])               # arity 1
    e._note_in_decl('M', ['ref ', 'ref '])      # arity 2: different shape
    assert e.__dict__['_in_decl_map'] == {('', 'M', 1): {0: True},
                                          ('', 'M', 2): {0: False, 1: False}}


@pytest.mark.game
def test_the_proved_in_declarations_have_no_ref_argument_left():
    """Every call site of an emitted `in` declaration must drop the
    keyword; this pins the mechanism on the real fixture."""
    from il2cpp.emitter import Emitter as _E
    try:
        il = _load_unitask()
    except Exception as exc:                   # noqa: BLE001
        pytest.skip('unitask fixture unavailable: %r' % (exc,))
    md = il.meta
    em = _E(il, '', with_bodies=False)
    in_decls = 0
    for td in md.typedefs:
        for mi in range(td.method_start, td.method_start + td.method_count):
            if not (0 <= mi < len(md.methods)):
                continue
            m = md.methods[mi]
            try:
                sig = (em.ctor_sig(m, td) if m.name in ('.ctor', '.cctor')
                       else em.method_sig(m, td))
            except Exception:                  # noqa: BLE001
                continue
            if ' in ' in sig:
                in_decls += 1
    assert in_decls >= 240, in_decls           # 250 recorded at t38, veto-free
    # the pass itself: a declaration-shaped call with `ref` at the in slot
    e = _E.__new__(_E)
    e.__dict__['_in_decl_map'] = {}
    e._note_in_decl('M', ['in ', 'ref '])
    assert e._drop_ref_for_in(['M(ref a, ref b);']) == ['M(a, ref b);']

# ---------------------------------------------------------------------------
# 7. both sides at once (repair round 4): the (declaring type, name, arity)
#    key, and the declaring-side group veto that closes the asymmetry -- a
#    same-(name, arity) overload without `in` must not leave the OTHER
#    declaration spelled `in` while its call site keeps `ref`.
# ---------------------------------------------------------------------------
def _slots(table, line):
    e = Emitter.__new__(Emitter)
    e.__dict__['_in_decl_map'] = table
    from il2cpp.emitter import _CALL_NAME_RX
    for hit in _CALL_NAME_RX.finditer(line):
        split = _split_arg_spans(line, hit.end() - 1)
        if split is None:
            continue
        return e._in_slots(table, line, hit, len(split[0]))
    return None


def test_a_qualified_call_resolves_against_its_own_declaring_type():
    table = {('System.TimeZoneInfo', 'M', 3): {0: True},
             ('', 'M', 3): {0: False}}
    assert _slots(table, 'System.TimeZoneInfo.M(ref x, out y, true)') == {0: True}


def test_a_qualified_call_falls_back_to_an_AGREEING_aggregate():
    # safe fallback: the aggregate holds a position True only when every
    # same-(name, arity) declaration in the file agrees, so no target of that
    # shape can be `ref` there -- this is what keeps `obj.M(...)` and
    # `this.M(...)` (receiver qualifiers, not type names) rewritable
    table = {('', 'M', 3): {0: True}}
    assert _slots(table, 'System.TimeZoneInfo.M(ref x, out y, true)') == {0: True}


def test_a_bare_call_uses_the_aggregate():
    table = {('System.TimeZoneInfo', 'M', 3): {0: True},
             ('', 'M', 3): {0: False}}
    assert _slots(table, 'M(ref x, out y, true)') == {0: False}


def test_the_short_owner_spelling_matches_too():
    table = {('TimeZoneInfo', 'M', 3): {0: True}}
    assert _slots(table, 'System.TimeZoneInfo.M(ref x, out y, true)') == {0: True}


def test_a_disagreeing_group_declines_the_in_spelling():
    from types import SimpleNamespace as _NS

    class _Il:
        types = [(0, 0x120000)]                       # a plain byref-int tuple
        def __init__(self):
            self.verdict = True
        def has_custom_attr(self, tok, name, image=-1):
            return self.verdict

    e = Emitter.__new__(Emitter)
    e.__dict__['_in_group_declined'] = {('M', 3, 0)}
    assert e._in_group_declines('M', 3, 0) is True
    assert e._in_group_declines('M', 3, 1) is False
    assert e._in_group_declines('N', 3, 0) is False
    assert e._in_group_declines('System.X.M', 3, 0) is True    # last segment


def test_the_group_veto_is_empty_when_no_group_disagrees():
    e = Emitter.__new__(Emitter)
    e.__dict__['_in_group_declined'] = set()
    assert e._in_group_declines('M', 3, 0) is False


@pytest.mark.game
def test_no_in_declaration_keeps_a_ref_call_site():
    """THE both-sides pin: rendering the types that declare `in` must never
    leave a `ref` argument at a position this run spelled `in`."""
    from il2cpp.emitter import Emitter as _E, _CALL_NAME_RX
    try:
        il = _load_unitask()
    except Exception as exc:                       # noqa: BLE001
        pytest.skip('unitask fixture unavailable: %r' % (exc,))
    md = il.meta
    em = _E(il, '', with_bodies=True)
    owners = set()
    for mi, m in enumerate(md.methods):
        if m.image is None or m.image < 0 or not (0 <= m.declaring < len(md.typedefs)):
            continue
        for p in md.method_params(m):
            ty = il.types[p.type] if 0 <= p.type < len(il.types) else None
            if ty is None or not ((ty[1] >> 29) & 1):
                continue
            if param_csharp_modifier(il, p, ty, m.image) == 'in ':
                owners.add(md.typedefs[m.declaring].index)
    assert owners, 'no `in` declarations found'
    checked = 0
    problems = []
    for ti in sorted(owners):
        td = md.typedefs[ti]
        if getattr(td, 'declaring', -1) >= 0:
            continue                                # rendered by its owner
        em.__dict__['_in_decl_map'] = {}
        em.__dict__['_in_group_declined'] = em._precompute_in_groups(td)
        buf = []
        try:
            em.emit_type(td, buf, '')
        except Exception:                           # noqa: BLE001
            continue
        table = em.__dict__['_in_decl_map']
        if not table:
            continue
        buf = em._drop_ref_for_in(buf)
        for ln in buf:
            if 'ref ' not in ln:
                continue
            for hit in _CALL_NAME_RX.finditer(ln):
                split = _split_arg_spans(ln, hit.end() - 1)
                if split is None:
                    continue
                args, spans = split
                slots = em._in_slots(table, ln, hit, len(args))
                if not slots:
                    continue
                for k, (a, b) in enumerate(spans):
                    checked += 1
                    if slots.get(k) and ln[a:b].lstrip().startswith('ref '):
                        problems.append('%s :: %s' % (td.name, ln.strip()[:110]))
    assert checked > 0, 'no argument was checked against a proved `in`'
    assert not problems, problems
