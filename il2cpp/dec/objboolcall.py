"""r45-B: an ``object`` home assigned a proved bool-returning CALL -> ``bool``.

A fully rendered body can hold ``object obj13 = this.changed.WaitOne(n);`` where
the producing expression is a DIRECT CALL and the method's OWN metadata says
EVERY same-named MethodDef returns ``System.Boolean``; the method's OWN decoded
extent materializes that call with the byte-wide ABI (``call ...; test al,al;
jcc``), and every other use of the local in that OWN body is Boolean.  C# cannot
assign such a call result to ``object`` when the consumer wants ``bool``
(CS0266), yet the native value is one byte.  The value-faithful repair changes
ONLY the declaration's type token (``object`` -> ``bool``); the RHS, every use
line and all controls stay byte-for-byte.

This is a BODY-TEXT rewrite on the last, fully rendered method lines, reached
through a sibling choke of the r30/r40/r41/r42/r43 body-text passes.  It is a
DIFFERENT proof mechanism from r45-A's setcc ternary (those RHS contain ``?``
and are never candidates here), from r42-B/r43-B (bool homes, not object homes)
and from r33--r37 comparisons and r40--r44 literal/cast families (no comparison,
literal or cast token is ever touched).

The decision mirrors ``validation_reports/r45_scout/candidate_B/rule.py``
exactly: all six ALLOWED_KEYS must hold.  The call name is ONLY a metadata lookup
key -- never an identity input; ambiguous (mixed returns), indirect/ternary RHS,
multiple declarations, non-Boolean consumers and missing native byte ABI all
decline.  No VA, mi, method/owner/fixture name, source text, sample, majority,
candidate order, or any other method's body is read.
"""
from il2cpp.prelude import *  # noqa: F401,F403

# Exact decision-input key set (candidate_B/rule.py contract).
ALLOWED_KEYS = frozenset((
    "object_call_home", "all_boolean_uses", "single_decl",
    "metadata_bool_return", "native_byte_call", "no_ternary_rhs",
))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "sample_constant",
    "majority", "candidate_order", "literal_value_identity", "file_name",
    "tree_name", "body_text_outside_this_body", "fixture_name",
))

_NAME = r"[A-Za-z_]\w*"
# Own-body recognizers, copied from candidate_B/rule.py and census.py.
DECL_OBJ = re.compile(r"^\s*object\s+(" + _NAME + r")\s*=\s*(.*?)\s*;\s*$")
HEAD_TRUE = re.compile(r"^\s*(?:if|while)\s*\(\s*" + _NAME + r"\s*\)\s*$")
HEAD_NEG = re.compile(r"^\s*(?:if|while)\s*\(\s*!\s*" + _NAME + r"\s*\)\s*$")
_WORD = re.compile(r"\b[A-Za-z_]\w*\b")
_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_BYTE_TEST = re.compile(
    r"^test\s+(al|bl|cl|dl|sil|dil|r8b|r9b|r10b|r11b|eax|ebx|ecx|edx)"
    r"\s*,\s*\1\s*$")
# Raw counterpart for the exact span replacement; keeps indentation byte-for-byte.
_RETYPE_DECL = re.compile(r"^(\s*)object\b")


def decide(facts):
    """candidate_B/rule.py, verbatim: a bool of exactly six keys."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ ALLOWED_KEYS,))
    return all(bool(facts[k]) for k in ALLOWED_KEYS)


def call_name(rhs):
    """First call name in this body's own RHS; ternary/indirect RHS declines."""
    if "?" in rhs or "/*indirect*/" in rhs:
        return None
    m = _CALL.search(rhs)
    return m.group(1) if m else None


def native_byte_call(insns):
    """Own decoded extent: a CALL within three instructions of a byte TEST."""
    ins = list(insns or ())
    for i, x in enumerate(ins):
        if not _BYTE_TEST.match(str(x).strip().lower()):
            continue
        if any(str(y).strip().lower().startswith("call ")
               for y in ins[max(0, i - 3):i]):
            return True
    return False


def boolean_uses_only(lines, var, decl_line):
    """Every use of ``var`` in THIS body is Boolean (census.scan_body verbatim).

    A declaration line is not a use; ``if/while (X)``, ``if/while (!X)`` and
    ``bool Y = X;`` are.  Any other occurrence (argument, arithmetic,
    comparison, second declaration, string/comment token) makes the whole name
    decline.  ``(ok, n_uses)`` is returned for diagnosis; no use is also valid
    (the all-uses gate is vacuously satisfied) and matches the census.
    """
    name = re.escape(var)
    head = re.compile(r"^\s*(?:if|while)\s*\(\s*" + name + r"\s*\)\s*$")
    neg = re.compile(r"^\s*(?:if|while)\s*\(\s*!\s*" + name + r"\s*\)\s*$")
    copy = re.compile(r"^\s*bool\s+" + _NAME + r"\s*=\s*" + name + r"\s*;\s*$")
    words = re.compile(r"\b" + name + r"\b")
    uses = 0
    for s in lines:
        if words.search(s) is None:
            continue
        if s == decl_line:
            continue
        if head.match(s) or neg.match(s) or copy.match(s):
            uses += 1
            continue
        return False, uses
    return True, uses


def _metadata_return_map(il):
    """THIS fixture's own {call name -> set of return type names}, once per Il2Cpp.

    Every same-named MethodDef must be readable and return ``bool``; an unknown
    row contributes ``?`` and therefore declines the name.  The map is cached
    on the instance (TypeDef/type indices are binary-local, never class-level).
    """
    cached = il.__dict__.get('_r45B_bool_return_map')
    if cached is not None:
        return cached
    table = {}
    for m in il.meta.methods:
        try:
            name = il.type_name(il.types[int(m.return_type)])
        except Exception:
            name = "?"
        table.setdefault(m.name, set()).add(name)
    il.__dict__['_r45B_bool_return_map'] = table
    return table


def rewrite_obj_bool_call_homes(decompiler, m, body):
    """Retype proved ``object NAME = call;`` declarations to ``bool NAME = call;``.

    `decompiler` supplies THIS fixture's Il2Cpp and the exact extent decoded for
    `m`; nothing else about the method (VA, MI, owner, name, fixture, source
    tree) is read.  The input list is never mutated: a decline returns the
    ORIGINAL object; a fire returns a new list differing only by the declaration
    type token of the proved lines.
    """
    out = list(body)
    if not HAVE_ICED or not out or m is None:
        return body
    # Cheap prefilter: no `object ... = ...` line means no possible candidate.
    if not any('object' in str(ln) and '=' in str(ln) for ln in out):
        return body
    extent = getattr(decompiler, '_r30_extent', None)
    if not extent or extent[0] is not m or not extent[1]:
        return body
    if not native_byte_call(extent[1]):
        return body
    il = getattr(getattr(decompiler, 'L', None), 'il', None)
    if il is None:
        return body
    meta = _metadata_return_map(il)

    lines = [str(x).strip() for x in out]
    decls = {}
    for s in lines:
        mo = DECL_OBJ.match(s)
        if mo is not None:
            decls.setdefault(mo.group(1), []).append((s, mo.group(2)))
    changed = 0
    for name, ds in decls.items():
        if len(ds) != 1:          # single_decl
            continue
        decl_line, rhs = ds[0]
        cn = call_name(rhs)       # None => no_ternary_rhs / indirect declines
        if cn is None:
            continue
        ok, _n = boolean_uses_only(lines, name, decl_line)
        facts = dict(
            object_call_home=True,
            all_boolean_uses=ok,
            single_decl=True,
            metadata_bool_return=(meta.get(cn, set()) == {"bool"}),
            native_byte_call=True,
            no_ternary_rhs=True,
        )
        if not decide(facts):
            continue
        idx = [i for i, s in enumerate(lines) if s == decl_line]
        if len(idx) != 1:
            continue
        raw = str(out[idx[0]])
        mm = _RETYPE_DECL.match(raw)
        if mm is None:
            continue
        new = mm.group(1) + 'bool' + raw[mm.end():]
        if new == raw:
            continue
        out[idx[0]] = new
        changed += 1
    return out if changed else body
