"""r49-A1: `int` home holding a plain decimal V > UInt32.MaxValue.

C# types a bare decimal literal in ``(2^32, 2^63]`` as ``long``; there is no
implicit ``long`` -> ``int`` conversion, so a fully rendered line
``int num1068 = 1099511628801;`` (or ``num3 = 4294977024;`` where that local
was declared ``int`` in its OWN body) is hard CS0266.  Shipped r41
(``intsigned.py``) repairs only ``2^31 < L <= 2^32`` by re-SPELLING the same
32-bit pattern as a signed literal.  This module extends that *one* mechanism
one range step: when the FULL 64-bit value V is an immediate of THIS
MethodDef's own decoded extent and that extent has no native ``imul``, spell
only the literal token as ``signed_low32(V)`` (``4294977024`` -> ``9728``,
``1099511628801`` -> ``1025``).

*** SCOPE AND HONESTY CAVEAT (read before touching this file) ***

This is a LINE-LOCAL COMPILE REPAIR OF THE ALREADY RENDERED INT HOME -- exactly
r41's mechanism (a post-render body-text re-spell).  It is NOT a recovery of
the original 64-bit mask type and NOT a claim that the emitted int value is
the native value.  The three fire bodies use the full-width mask as a native
``bt rdx,rax`` bit test, and one of that mask's upper bits lies inside the
tested range; native execution therefore uses the full 64 bits while the
rendered C# local remains an ``int``.  Two of the eight fire rows are dead
assignments immediately followed by ``goto``.  Do not describe this seam as
value-faithful recovery of the mask, or widen it to other homes/ranges on the
strength of the Roslyn check alone.

Decision discipline: the recognizer reads only this body's own declaration
homes + RHS tokens and this MethodDef's own decoded extent (64-bit immediates
and native ``imul`` presence).  No VA, MethodDef row, method/owner/field name,
source (original C#) text, sample constant, majority, candidate order, tree or
file identity, unrelated raw byte or other method's body reaches a decision;
those are witness identifiers only.  The full-width immediate gate is
load-bearing: unitask mi29375 ``num2 = 4294967297;`` has only a byte-store
immediate ``1`` in its own extent, so spelling ``1`` would invent a value the
native never materialized.  The ``imul`` gate declines the FNV widening family.

The recognizer and gates mirror ``validation_reports/r49_scout/expanded_rules.py``
(``classify_a1`` / ``decide_a1`` / ``signed_low32``) verbatim.  ``decide`` uses
the identical five-key exact contract: a missing or forbidden key is a hard
error, and every fact must hold.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from collections import defaultdict

# Exact decision-input key set (the scout's A1_KEYS, verbatim).
ALLOWED_KEYS = frozenset((
    "int_home",                 # this body's own declaration is `int`
    "decimal_above_uint32",     # RHS is a plain decimal in (UINT_MAX, LONG_MAX]
    "full_width_native_imm",    # V is a 64-bit immediate of THIS decoded extent
    "no_native_imul32",         # this extent has no `imul` (FNV widening family)
    "fresh",                    # one decision per freshly lifted MethodDef
))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "field_name",
    "sample_constant", "majority", "candidate_order", "literal_value_identity",
    "file_name", "tree_name", "body_text_outside_this_line", "fixture_name",
    "candidate_position", "raw_bytes_outside_own_extent",
))

# Own-body recognizers -- copied verbatim from the scout's rules_common.py.
_NAME = r"[A-Za-z_]\w*"
_MODS = (r"(?:(?:internal|public|private|protected|static|readonly|unsafe|"
         r"volatile|new|extern)\s+)*")
_CTRL = frozenset(("return if else while for foreach switch case default throw goto "
                   "break continue new using lock try catch finally do yield base this "
                   "sizeof typeof checked unchecked in out ref is as true false null var "
                   "const stackalloc await").split())
_DECL = re.compile(r"^\s*" + _MODS + r"(" + _NAME + r")\s+(" + _NAME +
                   r")\s*(=|;|\)|\[)(.*)$")
_ASSIGN = re.compile(r"^\s*(" + _NAME + r")\s*=\s*([^;]+?)\s*;\s*(?://.*)?$")
_INT = re.compile(r"^(\d+)$")   # plain unsigned decimal only: no sign/hex/suffix
# Surgical splice: same shapes, capturing the exact digit span.  The optional
# `int` prefix covers the declaration form; `_MODS` and the prefix are
# non-capturing, so group(2) is the name and group(4) is the literal.
_RAW_ASSIGN = re.compile(r"^(\s*)" + _MODS + r"(?:int\s+)?(" + _NAME +
                         r")(\s*=\s*)(\d+)(\s*;\s*(?://.*)?)$")

INT_MAX = 2 ** 31 - 1
UINT_MAX = 2 ** 32 - 1
LONG_MAX = 2 ** 63 - 1

# iced-x86 immediate operand kinds -- same set as every sibling module, built
# through getattr so an older iced-x86 cannot break import.
_IMM_KINDS = frozenset(
    getattr(OpKind, k) for k in (
        "IMMEDIATE8", "IMMEDIATE8_2ND", "IMMEDIATE16", "IMMEDIATE32",
        "IMMEDIATE32TO64", "IMMEDIATE64", "IMMEDIATE8TO16",
        "IMMEDIATE8TO32", "IMMEDIATE8TO64")
    if hasattr(OpKind, k)) if HAVE_ICED else frozenset()


def decide(facts):
    """Exact-key-checked conjunction of the five decision facts."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ ALLOWED_KEYS,))
    return bool(all(facts[k] for k in ALLOWED_KEYS))


def homes_of(body):
    """name -> unique declared type from ONE rendered body (scout mirror)."""
    h = defaultdict(set)
    for raw in body:
        m = _DECL.match(str(raw).strip())
        if m and m.group(1) not in _CTRL:
            h[m.group(2)].add(m.group(1))
    return {k: next(iter(v)) for k, v in h.items() if len(v) == 1}


def classify(body, imms64, imul):
    """(fires, declines) from ONE body's tokens + own full-width facts.

    Mirrors ``expanded_rules.classify_a1``: only an ``int`` home with a bare
    decimal ``UINT_MAX < V <= LONG_MAX`` produces a decision row.  The native
    facts are already computed from this MethodDef's own extent by
    ``native_imms64``; no VA/name/MI/sample constant is consulted.
    """
    homes = homes_of(body)
    fires, declines = [], []
    for li, raw in enumerate(body):
        s = str(raw).strip()
        if not s or s.startswith(('//', '/*', '*', '*/')):
            continue
        ty, name, rhs, shape = None, None, None, None
        m = _DECL.match(s)
        if m and m.group(1) == 'int' and m.group(3) == '=':
            r = m.group(4).strip()
            if r.endswith(';'):
                r = r[:-1].strip()
            mi = _INT.match(r)
            if mi:
                ty, name, rhs, shape = 'int', m.group(2), int(mi.group(1)), 'decl'
        if shape is None:
            ma = _ASSIGN.match(str(raw))
            if ma and ma.group(1) in homes and homes[ma.group(1)] == 'int':
                mi = _INT.match(ma.group(2).strip())
                if mi:
                    ty, name, rhs, shape = 'int', ma.group(1), int(mi.group(1)), 'assign'
        if ty is None or not (UINT_MAX < rhs <= LONG_MAX):
            continue
        full = rhs in imms64
        facts = dict(int_home=True, decimal_above_uint32=True,
                     full_width_native_imm=full,
                     no_native_imul32=not imul, fresh=True)
        if decide(facts):
            fires.append(dict(line=li, name=name, v=rhs, shape=shape,
                              new=signed_low32(rhs), text=s))
        else:
            declines.append(dict(line=li, name=name, v=rhs, shape=shape,
                                 reason=("no_full_width_imm" if not full
                                         else "native_imul"), text=s))
    return fires, declines


def native_imms64(insns):
    """(64-bit immediate set, native `imul` present) for THIS decoded extent.

    The 64-bit mask is kept unsigned (``& 0xFFFFFFFFFFFFFFFF``), so the full
    value of a ``mov rdx,100002600h`` immediate compares equal to the rendered
    decimal.  Only this method's decoded instructions are read.
    """
    out = set()
    imul = False
    if not HAVE_ICED:
        return out, imul
    for ins in insns or ():
        try:
            t = str(ins).lower()
            if t.startswith("imul ") or " imul " in t:
                imul = True
            for k in range(ins.op_count):
                if ins.op_kind(k) in _IMM_KINDS:
                    out.add(int(ins.immediate(k)) & 0xFFFFFFFFFFFFFFFF)
        except Exception:
            pass
    return out, imul


def signed_low32(v):
    """r41's same-bit-pattern spelling for a 64-bit immediate in an int home.

    NOTE: this is a compile repair of the rendered int home, NOT the original
    64-bit value (see the module docstring's caveat).
    """
    assert UINT_MAX < v <= LONG_MAX
    lo = v & 0xFFFFFFFF
    return lo - (1 << 32) if lo > INT_MAX else lo


def rewrite_int_wide_literals(decompiler, m, body):
    """Re-spell only the proved above-uint32 int-home literal token.

    `decompiler` supplies the exact extent decoded for `m` through the shared
    `_r30_extent` choke; nothing else about the method (VA, owner, name, MI,
    fixture, other methods' bytes) is read.  The input list is never mutated:
    a decline returns the original object; a fire returns a new list differing
    only in the literal token of the proved lines.
    """
    out = list(body)
    if not HAVE_ICED or not out or m is None:
        return body
    extent = getattr(decompiler, "_r30_extent", None)
    if not extent or extent[0] is not m:
        return body
    insns = extent[1]
    if not insns:
        return body
    imms64, imul = native_imms64(insns)
    fires, _declines = classify(out, imms64, imul)
    if not fires:
        return body
    changed = 0
    for f in fires:
        raw = str(out[f["line"]])
        cm = _RAW_ASSIGN.match(raw)
        if cm is None or cm.group(2) != f["name"]:
            continue
        if not _INT.match(cm.group(4)) or int(cm.group(4)) != f["v"]:
            continue
        # Splice by SPAN: never `line.replace(str(V), ...)`, so a digit run
        # inside an identifier, a comment or another token cannot be touched.
        new = raw[:cm.start(4)] + str(signed_low32(f["v"])) + raw[cm.end(4):]
        if new != raw:
            out[f["line"]] = new
            changed += 1
    return out if changed else body
