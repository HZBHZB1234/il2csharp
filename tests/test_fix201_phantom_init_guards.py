"""Fix 201: class-init guards whose body is only a PHANTOM allocation.

IL2CPP wraps any static access to a class in the runtime init guard

    if (typeof(X).initialized == 0) { <run the class initializer> }

and the class initializer's own tail is `il2cpp_object_new(typeof(X))`.
The lifter folds that allocator call into a `new X()` Expr
(`lifter/calls.py`), so such a guard renders as an ALLOCATION THE SOURCE
NEVER WROTE -- `new UnityEngine.Object()` is not even legal source:

    if (typeof(UnityEngine.Object).initialized == 0)
    {
        UnityEngine.Object object1 = new UnityEngine.Object();
    }

`drop_empty_init_guards` (fix 200) only closes the case where the body is
already EMPTY, so these survived: 5,421 guards plus 2,299 constructor
tails on the live Limbus build.  `drop_phantom_init_guards` closes them,
decline-by-default.  Every test below pins either a drop or a decline.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from il2cpp.dec.build import drop_phantom_init_guards  # noqa: E402


def run(lines):
    return drop_phantom_init_guards(list(lines))


# --------------------------------------------------------------------------
# the drop shapes
# --------------------------------------------------------------------------

def test_decl_new_phantom_body_is_dropped():
    """The measured live shape (mi 295, _2DC_ShaderLerpDemo.Update)."""
    src = [
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    UnityEngine.Object object1 = new UnityEngine.Object();',
        '}',
        'if (this.mat != null)',
        '{',
        '}',
    ]
    assert run(src) == ['if (this.mat != null)', '{', '}']


def test_assign_new_phantom_body_with_bare_decl_is_dropped():
    """Both the guard and the now-dead `T x;` declaration go."""
    src = [
        'UnityEngine.Object object1;',
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    object1 = new UnityEngine.Object();',
        '}',
        'if (this.mat != null)',
        '{',
        '}',
    ]
    assert run(src) == ['if (this.mat != null)', '{', '}']


def test_assign_new_phantom_keeps_bare_decl_when_still_used():
    """The declaration stays when the local has any other mention."""
    src = [
        'UnityEngine.Object object1;',
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    object1 = new UnityEngine.Object();',
        '}',
        'Use(object1);',
    ]
    assert run(src) == src


def test_il2cpp_object_new_phantom_body_is_dropped():
    src = [
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    il2cpp_object_new(typeof(UnityEngine.Object));',
        '}',
        'return;',
    ]
    assert run(src) == ['return;']


def test_combination_of_phantom_forms_is_dropped():
    src = [
        'UnityEngine.Object object1;',
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    UnityEngine.Object object2 = new UnityEngine.Object();',
        '    object1 = new UnityEngine.Object();',
        '    il2cpp_object_new(typeof(UnityEngine.Object));',
        '}',
        'return;',
    ]
    assert run(src) == ['return;']


def test_negated_spelling_is_dropped():
    src = [
        'if (!(typeof(Util).initialized != 0))',
        '{',
        '    Util util1 = new Util();',
        '}',
        'return;',
    ]
    assert run(src) == ['return;']


# --------------------------------------------------------------------------
# the constructor tail
# --------------------------------------------------------------------------

def test_ctor_tail_is_dropped():
    """The measured live shape (mi 38, EditValues..ctor)."""
    src = [
        'this.Mul = 1.0f;',
        'if (typeof(UnityEngine.Object).initialized != 0)',
        '{',
        '    return;',
        '}',
        'il2cpp_object_new(typeof(UnityEngine.Object)); return;',
    ]
    assert run(src) == ['this.Mul = 1.0f;']


def test_ctor_tail_with_bare_allocator_is_dropped():
    src = [
        'this.Mul = 1.0f;',
        'if (typeof(Object).initialized != 0)',
        '{',
        '    return;',
        '}',
        'il2cpp_object_new(typeof(Object));',
    ]
    assert run(src) == ['this.Mul = 1.0f;']


# --------------------------------------------------------------------------
# declines -- every one keeps today's output byte-for-byte
# --------------------------------------------------------------------------

def test_real_allocation_under_guard_is_kept():
    """The local IS read afterwards, so the guard body is real code."""
    src = [
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    UnityEngine.Object object1 = new UnityEngine.Object();',
        '}',
        'Use(object1);',
    ]
    assert run(src) == src


def test_local_written_again_later_is_kept():
    """A second write outside the block is a mention, so the block stays."""
    src = [
        'UnityEngine.Object object1;',
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    object1 = new UnityEngine.Object();',
        '}',
        'object1 = this.other;',
    ]
    assert run(src) == src


def test_assign_without_bare_declaration_is_kept():
    """No `T x;` anywhere: `x` could be an unqualified static field."""
    src = [
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    object1 = new UnityEngine.Object();',
        '}',
        'return;',
    ]
    assert run(src) == src


def test_type_mismatch_is_kept():
    """A real `new Other()` under a guard is source code, not the init tail."""
    src = [
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    Material material1 = new Material();',
        '}',
        'return;',
    ]
    assert run(src) == src


def test_body_with_a_real_call_is_kept():
    src = [
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    UnityEngine.Object object1 = new UnityEngine.Object();',
        '    Foo();',
        '}',
        'return;',
    ]
    assert run(src) == src


def test_body_with_a_store_is_kept():
    src = [
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    UnityEngine.Object object1 = new UnityEngine.Object();',
        '    this.field = object1;',
        '}',
        'return;',
    ]
    assert run(src) == src


def test_body_with_control_flow_is_kept():
    src = [
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    while (true)',
        '    {',
        '    }',
        '}',
        'return;',
    ]
    assert run(src) == src


def test_guard_with_else_is_kept():
    src = [
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    UnityEngine.Object object1 = new UnityEngine.Object();',
        '}',
        'else',
        '{',
        '    Foo();',
        '}',
    ]
    assert run(src) == src


def test_data_guard_is_never_touched():
    """The `data_NNN` spelling is the Boehm GC card flag (fix 200's pass).

    It guards real stores, and its owner is the card-marker passes, so this
    pass must decline it outright -- even with a phantom-looking body.
    """
    src = [
        'if (data_1895718c8 != 0)',
        '{',
        '    UnityEngine.Object object1 = new UnityEngine.Object();',
        '}',
        'return;',
    ]
    assert run(src) == src


def test_raw_class_pointer_spellings_are_declined():
    """The raw `0xe0` spellings are fix 200's; this pass does not claim them."""
    for head in ('if (((byte*)typeof(Util) + 0xe0)[0] == 0)',
                 'if (((int*)((byte*)obj72 + 0xe0))[0] == 0)'):
        src = [head, '{',
               '    Util util1 = new Util();', '}', 'return;']
        assert run(src) == src, head


def test_ctor_tail_with_more_statements_after_is_kept():
    src = [
        'if (typeof(UnityEngine.Object).initialized != 0)',
        '{',
        '    return;',
        '}',
        'il2cpp_object_new(typeof(UnityEngine.Object));',
        'this.x = 1;',
    ]
    assert run(src) == src


def test_ctor_tail_with_type_mismatch_is_kept():
    src = [
        'if (typeof(UnityEngine.Object).initialized != 0)',
        '{',
        '    return;',
        '}',
        'il2cpp_object_new(typeof(SomethingElse));',
    ]
    assert run(src) == src


def test_body_with_a_return_is_kept():
    """A `return;` inside the body is control flow, not an init tail."""
    src = [
        'if (typeof(UnityEngine.Object).initialized == 0)',
        '{',
        '    il2cpp_object_new(typeof(UnityEngine.Object)); return;',
        '}',
        'Foo();',
    ]
    assert run(src) == src


def test_ctor_tail_drops_at_method_top_level():
    """The pipeline hands this pass a method body, so depth 0 is the ctor."""
    src = [
        'this.Mul = 1.0f;',
        'if (typeof(UnityEngine.Object).initialized != 0)',
        '{',
        '    return;',
        '}',
        'il2cpp_object_new(typeof(UnityEngine.Object));',
    ]
    assert run(src) == ['this.Mul = 1.0f;']


def test_ctor_tail_kept_when_a_statement_follows_in_its_block():
    """Anything other than a closing brace after the allocator declines."""
    src = [
        'if (this.Ready)',
        '{',
        '    if (typeof(UnityEngine.Object).initialized != 0)',
        '    {',
        '        return;',
        '    }',
        '    il2cpp_object_new(typeof(UnityEngine.Object));',
        '    this.x = 1;',
        '}',
    ]
    assert run(src) == src


def test_ctor_tail_drops_in_a_nested_block_ending_the_method():
    """`return` here can only skip the no-op allocator, so both go."""
    src = [
        'if (this.Ready)',
        '{',
        '    if (typeof(UnityEngine.Object).initialized != 0)',
        '    {',
        '        return;',
        '    }',
        '    il2cpp_object_new(typeof(UnityEngine.Object));',
        '}',
    ]
    assert run(src) == ['if (this.Ready)', '{', '}']


def test_ctor_tail_kept_when_a_statement_follows():
    src = [
        'if (typeof(UnityEngine.Object).initialized != 0)',
        '{',
        '    return;',
        '}',
        'il2cpp_object_new(typeof(UnityEngine.Object));',
        '}',
        'this.x = 1;',
    ]
    assert run(src) == src


def test_ctor_tail_with_real_body_is_kept():
    src = [
        'if (typeof(UnityEngine.Object).initialized != 0)',
        '{',
        '    this.x = 1;',
        '    return;',
        '}',
        'il2cpp_object_new(typeof(UnityEngine.Object));',
    ]
    assert run(src) == src


# --------------------------------------------------------------------------
# shape invariants
# --------------------------------------------------------------------------

def test_idempotent():
    src = [
        'this.Mul = 1.0f;',
        'if (typeof(Util).initialized == 0)',
        '{',
        '    Util util1 = new Util();',
        '}',
        'this.x = 2;',
        'if (typeof(Object).initialized != 0)',
        '{',
        '    return;',
        '}',
        'il2cpp_object_new(typeof(Object));',
    ]
    once = run(src)
    assert once == ['this.Mul = 1.0f;', 'this.x = 2;']
    assert run(once) == once


def test_ctor_tail_must_be_last_to_drop():
    """The allocator followed by a real statement is not the method's tail."""
    src = [
        'if (typeof(Object).initialized != 0)',
        '{',
        '    return;',
        '}',
        'il2cpp_object_new(typeof(Object));',
        'if (typeof(Util).initialized == 0)',
        '{',
        '    Util util1 = new Util();',
        '}',
    ]
    # the guard-then-allocator pair is NOT at the method end, so the tail
    # rule declines; the separate phantom guard still drops.
    assert run(src) == [
        'if (typeof(Object).initialized != 0)',
        '{',
        '    return;',
        '}',
        'il2cpp_object_new(typeof(Object));',
    ]


def test_unrelated_lines_untouched():
    src = [
        'int a = 1;',
        'if (x == 0)',
        '{',
        '    int b = new int();',
        '}',
        'Foo();',
    ]
    assert run(src) == src


def test_nested_guard_inside_a_real_block_drops_alone():
    src = [
        'if (this.ActiveChange)',
        '{',
        '    Color color1;',
        '    if (typeof(UnityEngine.Object).initialized == 0)',
        '    {',
        '        obj44 = new UnityEngine.Object();',
        '    }',
        '    this.ShaderChange = 0;',
        '}',
    ]
    # `obj44` has no bare declaration in this method -> decline
    assert run(src) == src
    src[5] = '        UnityEngine.Object obj44 = new UnityEngine.Object();'
    assert run(src) == [
        'if (this.ActiveChange)',
        '{',
        '    Color color1;',
        '    this.ShaderChange = 0;',
        '}',
    ]
