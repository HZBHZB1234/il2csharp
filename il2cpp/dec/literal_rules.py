"""One ordered registry for the post-render body-text repair rules.

History
-------
Each round used to add a wrapper method to ``dec/build.py`` and paste the
whole chain into all three ``lift_method`` return paths.  With 17 rules that
meant 17 wrapper definitions and 51 hand-maintained call sites, and the order
was load-bearing (every rule promises a byte-for-byte decline and disjointness
from the rules before it).  A missed insertion on one path changed that path's
output silently; combining two new rules could fail to apply at all and needed
an explicit permutation proof.

Now a rule is one row below.  The row owns its name, its proof module, its
sunset condition, and its position; ``apply_post_render_rules`` is the only
dispatcher.  Adding a rule is a table insertion, not a chain edit.  The
``decide``/native proofs stay in their own modules -- nothing about evidence
or admission changed here, only dispatch and ordering.

This layer is a shim layer by construction: every row states the Lifter-side
capability that would let it be deleted.  Sunset means deleting the row, not
widening the rule.
"""

import importlib
from typing import NamedTuple, Tuple

from il2cpp.metadata import MethodDef


class Rule(NamedTuple):
    name: str
    wrapper: str
    module: str
    function: str
    purpose: str
    sunset: str


# Inner-to-outer.  This is the historical nesting order, kept verbatim so
# existing body pins and the disjointness proofs still describe the same
# pipeline.  Do not reorder without a full output-equivalence gate.
POST_RENDER_RULES: Tuple[Rule, ...] = (
    Rule('r30', '_r30_zero_rax_body_pass', 'il2cpp.dec.refzero',
         'rewrite_zero_rax_reference_return',
         'zero-RAX reference return',
         'Lifter emits the declared return home for zero returns'),
    Rule('r40', '_r40_char_body_pass', 'il2cpp.dec.charnarrow',
         'rewrite_char_integer_literals',
         'char integer literal narrowing',
         'char homes are typed during render'),
    Rule('r41', '_r41_int_body_pass', 'il2cpp.dec.intsigned',
         'rewrite_int_uint_literals',
         'signed int literal in uint range',
         'signedness is carried on the typed value, not re-spelled at text'),
    Rule('r42-A', '_r42_uint_body_pass', 'il2cpp.dec.intunsigned',
         'rewrite_unsigned_integer_literals',
         'negative literal in unsigned home',
         'unsigned homes are typed during render'),
    Rule('r42-E', '_r42_enum_body_pass', 'il2cpp.dec.enumcast',
         'rewrite_enum_bare_int_casts',
         'explicit enum cast from unique metadata enum',
         'Lifter emits the enum cast from the typed home'),
    Rule('r42-B', '_r42B_bool_int_body_pass', 'il2cpp.dec.boolasint',
         'rewrite_bool_as_int',
         'proved bool home retyped to int',
         'bool/int home resolved before render'),
    Rule('r43-A', '_r43_refzero_body_pass', 'il2cpp.dec.refzeroassign',
         'rewrite_refzero_assignments',
         'zero literal into reference home becomes null',
         'null literal is emitted at render'),
    Rule('r43-B', '_r43_bool01_body_pass', 'il2cpp.dec.boolzeroone',
         'rewrite_bool_zero_one',
         '0/1 into bool home becomes false/true',
         'bool literal is emitted at render'),
    Rule('r45-A', '_r45_objbool_body_pass', 'il2cpp.dec.objbool',
         'rewrite_object_boolean_homes',
         'object byte-bool ternary home becomes bool',
         'byte-boolean receivers are typed by the Lifter'),
    Rule('r45-B', '_r45_B_objboolcall_body_pass', 'il2cpp.dec.objboolcall',
         'rewrite_obj_bool_call_homes',
         'object bool-return call home becomes bool',
         'bool-returning calls carry their return type into the home'),
    Rule('r46-A', '_r46_A_floatbits_body_pass', 'il2cpp.dec.floatbits',
         'rewrite_float_bit_pattern_literals',
         'binary32 bit pattern to shortest float literal',
         'float literals are typed at render'),
    Rule('r46-B', '_r46_B_bool_int_body_pass', 'il2cpp.dec.boolint',
         'rewrite_bool_int_homes',
         'bool home with out-of-domain integer retyped to int',
         'bool/int home resolved before render'),
    Rule('r48-U', '_r48_U_narrowuint_body_pass', 'il2cpp.dec.narrowuint',
         'rewrite_narrow_uint_literals',
         'uint-range literal into byte/ushort home',
         'narrow unsigned homes are typed during render'),
    Rule('r49-D1', '_r49_D1_zerofloat_body_pass', 'il2cpp.dec.zerofloat',
         'rewrite_zero_float_assignments',
         'zero float literal into integral home',
         'zero literal is typed by the home at render'),
    Rule('r49-A1', '_r49_A1_intwide_body_pass', 'il2cpp.dec.intwide',
         'rewrite_int_wide_literals',
         'above-UInt32 literal into int home (compile repair, NOT value-faithful)',
         'Lifter recovers the real 64-bit home (no low32 substitution)'),
    Rule('r50-B2', '_r50_B2_wideshift_body_pass', 'il2cpp.dec.wideshift',
         'rewrite_narrow_wide_shifts',
         'operand-local ulong cast for immediate wide left shift',
         'shift operand width is typed at render'),
    Rule('r51-C5', '_r51_C5_varshift_body_pass', 'il2cpp.dec.varshift',
         'rewrite_variable_count_shifts',
         'operand-local ulong cast for variable-count wide left shift',
         'shift operand width is typed at render'),
)

RULE_NAMES: Tuple[str, ...] = tuple(r.name for r in POST_RENDER_RULES)
_RULE_BY_NAME = {r.name: r for r in POST_RENDER_RULES}
_RULE_BY_WRAPPER = {r.wrapper: r for r in POST_RENDER_RULES}
_MODULE_CACHE = {}


def rule_named(name: str):
    """Return the Rule with this stable id, or None."""
    return _RULE_BY_NAME.get(name)


def rule_for_wrapper(wrapper: str):
    """Return the Rule whose historical wrapper method had this name."""
    return _RULE_BY_WRAPPER.get(wrapper)


def rule_callable(rule: Rule):
    """Resolve this rule's rewrite entry point.

    Cache the imported module, not the function: the per-round revert detectors
    monkeypatch ``<module>.rewrite_*`` to neutralise one rule and re-lift the
    same method.  Holding a function reference would make those detectors test
    the cached original instead of the patched module.
    """
    module = _MODULE_CACHE.get(rule.name)
    if module is None:
        module = importlib.import_module(rule.module)
        _MODULE_CACHE[rule.name] = module
    return getattr(module, rule.function)


def apply_post_render_rules(dec, m: MethodDef, lines):
    """Apply every registered rule once, in table order."""
    for rule in POST_RENDER_RULES:
        lines = rule_callable(rule)(dec, m, lines)
    return lines
