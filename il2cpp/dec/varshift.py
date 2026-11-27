"""r51-C5: native-proven variable-count wide LEFT shift on a narrow home.

Disjoint from r50-B2 (literal ``IDENT << N``) and r51-C1 (immediate loaded
into the count register): C5 covers the already-rendered computed shape::

    IDENT << (expr & 63)

``& 63`` is the x86-64 six-bit SHL count mask.  When THIS MethodDef's own
decoded extent proves a 64-bit ``shl r64, cl``, the native operation shifts a
full-width value, while C# would mask a narrow operand's count to five bits and
leave the >=32-th bit unreachable (value-wrong; CS0020 under the const probe).
The value-faithful repair is an operand-local ``(ulong)`` cast::

    num3 << (num4 & 63)     ->    ((ulong)num3) << (num4 & 63)

NEVER cast the whole expression (``unchecked((ulong)(num3 << (num4 & 63)))``):
the narrow shift has already discarded the high bits.  Never widen right
shifts (``>>`` sign-extension needs ``(long)`` and a wider sink, r51-C6), and
never change the count expression.

Decision discipline: only this body's own declaration homes + the rendered
mask-63 shift token, plus THIS MethodDef's own decoded extent (a 64-bit-register
SHL whose count comes from the CL register family), reach ``decide()``.  No VA,
MI, owner/method/field name, source text, sample constant, majority, candidate
order, unrelated byte, tree/fixture/file identity or other method's evidence is
consulted.  ``decide`` enforces the scout's exact four-key contract; a missing
or forbidden key is a hard error.  The body recognizers mirror
``validation_reports/r51_scout/rules_r51.py`` (C5_KEYS / homes_of / mask_lines /
local_token) and ``validation_reports/r51_scout/run_c5.py`` (C5 regex).
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.text import mask_spans
from collections import defaultdict

# Exact decision-input key set (scout rules_r51.C5_KEYS, verbatim).
ALLOWED_KEYS = frozenset((
    "narrow_integral_home",           # operand has one narrow declared home
    "variable_count_mask63_rendered",  # body token `IDENT << (expr & 63)`
    "native_shl64_reg_count",         # own extent has `shl r64, cl`
    "fresh",                          # one decision per freshly lifted MethodDef
))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name",
    "field_name", "sample_constant", "majority", "candidate_order",
    "file_name", "tree_name", "fixture_name", "candidate_position",
    "raw_bytes_outside_own_extent", "name_of_this_method",
    "literal_value_identity",
))

# Own-body recognizers -- the scout's C5 shapes, verbatim.
_NAME = r"[A-Za-z_]\w*"
_MODS = (r"(?:(?:internal|public|private|protected|static|readonly|unsafe|"
         r"volatile|new|extern)\s+)*")
_CTRL = frozenset(("return if else while for foreach switch case default throw goto "
                   "break continue new using lock try catch finally do yield base this "
                   "sizeof typeof checked unchecked in out ref is as true false null var "
                   "const stackalloc await").split())
_DECL = re.compile(r"^\s*" + _MODS + r"(" + _NAME + r")\s+(" + _NAME +
                   r")\s*(=|;|\)|\[)(.*)$")
# Literal counts are B2; C1's immediate-loaded counts are a separate disproof.
# The non-greedy `[^;]*?` span is the scout's exact count-shape recognizer.
_C5 = re.compile(r"\b(" + _NAME + r")\s*<<\s+([^;]*?&\s*63\b)")
NARROW = frozenset(("int", "uint", "short", "ushort", "byte", "sbyte", "char"))

# Destination width must use the RAW iced register identity (R10D is not R10).
_R64 = frozenset(
    getattr(IReg, n) for n in (
        ("RAX", "RCX", "RDX", "RBX", "RSP", "RBP", "RSI", "RDI") +
        tuple("R%d" % i for i in range(8, 16)))
    if HAVE_ICED and hasattr(IReg, n)) if HAVE_ICED else frozenset()
# x86-64 encodes the variable shift count in CL; the raw iced register covers
# every alias the decoder may report for that register family.
_CL = frozenset(
    getattr(IReg, n) for n in ("CL", "CH", "CX", "ECX", "RCX")
    if HAVE_ICED and hasattr(IReg, n)) if HAVE_ICED else frozenset()


def decide(facts):
    """Exact-key-checked conjunction of the scout's four C5 decision facts."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("C5 facts have forbidden/missing keys: %r" %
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


def native_shl64_reg_count(insns):
    """True iff THIS extent has a 64-bit SHL with a CL-family count register.

    Only instructions from the MethodDef's own decoded extent are read.  An
    immediate-count SHL (r50-B2) and a 32-bit destination SHL decline; so do
    SHR/SAR (r51-C6) and a count register outside the CL family.
    """
    if not HAVE_ICED:
        return False
    for ins in insns or ():
        try:
            if (ins.mnemonic == Mnemonic.SHL
                    and ins.op0_kind == OpKind.REGISTER
                    and ins.op0_register in _R64
                    and ins.op_count >= 2
                    and ins.op_kind(1) == OpKind.REGISTER
                    and ins.op_register(1) in _CL):
                return True
        except Exception:
            pass
    return False


def masked_lines(body):
    """Yield (index, raw, masked) with literals/comments NUL-blanked."""
    inbc = False
    for li, raw in enumerate(body):
        s = str(raw)
        masked, inbc = mask_spans(s, inbc)
        yield li, s, masked


def _local_token(masked, pos):
    """A lone identifier token (not `obj.field`, not a digit/word suffix)."""
    if pos and (masked[pos - 1].isalnum() or masked[pos - 1] in '._'):
        return False
    return True


def classify(body, has_native_cl):
    """(fires, declines) from ONE body's tokens + this extent's native fact.

    Each fire carries the exact identifier SPAN in the masked line so the
    rewrite can splice only that operand, never the whole expression, the count
    expression or another token.  No identity, source or sample value enters.
    """
    homes = homes_of(body)
    fires, declines = [], []
    for li, raw, masked in masked_lines(body):
        for m in _C5.finditer(masked):
            ident, expr = m.group(1), m.group(2)
            ty = homes.get(ident)
            local = _local_token(masked, m.start(1))
            facts = dict(
                narrow_integral_home=local and ty in NARROW,
                variable_count_mask63_rendered=True,
                native_shl64_reg_count=bool(has_native_cl),
                fresh=True,
            )
            row = dict(line=li, ident=ident, expr=expr, home_type=ty,
                       text=raw.strip(), span=(m.start(1), m.end(1)))
            if decide(facts):
                fires.append(row)
            else:
                if not local or ty not in NARROW:
                    reason = "no_declared_home" if ty is None else "home:%s" % ty
                else:
                    reason = "no_native_shl64_reg"
                declines.append(dict(row, reason=reason))
    return fires, declines


def rewrite_variable_count_shifts(decompiler, m, body):
    """Splice an explicit ``(ulong)`` cast on each proved narrow operand.

    `decompiler` supplies the exact extent decoded for `m` through the shared
    `_r30_extent` choke; nothing else about the method (VA, owner, name, MI,
    fixture, other methods' bytes) is read.  The input list is never mutated:
    a decline returns the original object; a fire returns a new list differing
    only in the proved operand spans.
    """
    out = list(body)
    if not HAVE_ICED or not out or m is None:
        return body
    extent = getattr(decompiler, "_r30_extent", None)
    if not extent or extent[0] is not m:
        return body
    insns = extent[1]
    if not insns or not native_shl64_reg_count(insns):
        return body
    fires, _declines = classify(out, True)
    if not fires:
        return body
    byline = defaultdict(list)
    for f in fires:
        byline[f["line"]].append(f)
    changed = 0
    for li, rows in byline.items():
        raw = str(out[li])
        masked = dict((j, mk) for j, _s, mk in masked_lines(out))[li]
        for f in sorted(rows, key=lambda r: r["span"][0], reverse=True):
            a, b = f["span"]
            if not _local_token(masked, a) or masked[a:b] != f["ident"] \
                    or not _C5.match(masked, a):
                continue
            mt = _C5.match(masked, a)
            if mt is None or mt.group(1) != f["ident"] or mt.group(2) != f["expr"]:
                continue
            new = raw[:a] + "((ulong)" + raw[a:b] + ")" + raw[b:]
            if new != raw:
                raw = new
                out[li] = new
                changed += 1
    return out if changed else body
