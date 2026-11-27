"""r50-B2: native-proven wide LEFT shift held by a narrow integral home.

C# masks an ``int`` shift count to five bits and the result stays ``int``, so
the already-rendered line ``kind << 62`` means ``kind << 30`` -- value-wrong
(and CS0019 when the other operand is ``ulong``).  When THIS MethodDef's own
decoded extent contains a genuine 64-bit ``shl r64, N`` whose immediate count
is the same N, the native operation is a full-width shift.  The value-faithful
repair is an explicit ``(ulong)`` cast on the narrow *operand*::

    kind << 62            ->    ((ulong)kind) << 62

NEVER cast the whole expression (``unchecked((ulong)(kind << 62))``) -- the
narrow shift has already lost the high bits, so that spelling is CS0020 and
wrong-valued (see validation_reports/r50_scout/compilecheck/).  Right shifts
(``x >> 63`` sign-extension idioms) and homes that are already ``ulong`` are
legal and decline by construction.

Decision discipline: only this body's own declaration homes + the rendered
shift token, plus THIS MethodDef's own decoded extent (a 64-bit-register SHL
with an immediate count, and that count in the extent's own immediates), reach
``decide()``.  No VA, MI, owner/method/field name, source text, sample constant,
majority, candidate order, unrelated byte, tree/fixture/file identity or other
method's evidence is consulted.  ``decide`` enforces the scout's exact five-key
contract; a missing or forbidden key is a hard error.  The recognizer mirrors
``validation_reports/r50_scout/rules_b2.py`` + ``rules_mask64.homes_of``.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.text import mask_spans
from collections import defaultdict

# Exact decision-input key set (scout rules_b2.ALLOWED_KEYS, verbatim).
ALLOWED_KEYS = frozenset((
    "narrow_integral_home",   # the shift's operand has one narrow declared home
    "left_shift_ge32",        # body token `IDENT << N`, 32 <= N <= 63
    "native_shl_op",          # own extent has `shl r64, N`
    "shift_count_own_imm",    # N is an immediate of this same extent
    "fresh",                  # one decision per freshly lifted MethodDef
))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name",
    "field_name", "sample_constant", "majority", "candidate_order",
    "file_name", "tree_name", "fixture_name", "candidate_position",
    "raw_bytes_outside_own_extent", "name_of_this_method",
    "literal_value_identity",
))

# Own-body recognizers -- the scout's rules_b2/rules_mask64 shapes, verbatim
# for the census.  A member token (`obj.field << N`) is COUNTED as a decline
# (no declared home), never spliced: `_local_token` checks the preceding token
# character before a fire or rewrite is allowed.
_NAME = r"[A-Za-z_]\w*"
_MODS = (r"(?:(?:internal|public|private|protected|static|readonly|unsafe|"
         r"volatile|new|extern)\s+)*")
_CTRL = frozenset(("return if else while for foreach switch case default throw goto "
                   "break continue new using lock try catch finally do yield base this "
                   "sizeof typeof checked unchecked in out ref is as true false null var "
                   "const stackalloc await").split())
_DECL = re.compile(r"^\s*" + _MODS + r"(" + _NAME + r")\s+(" + _NAME +
                   r")\s*(=|;|\)|\[)(.*)$")
_LEFT = re.compile(r"\b(" + _NAME + r")\s*<<\s*(\d{1,2})\b")
NARROW = frozenset(("int", "uint", "short", "ushort", "byte", "sbyte", "char"))

# iced-x86 immediate operand kinds -- same set as every sibling module.
_IMM_KINDS = frozenset(
    getattr(OpKind, k) for k in (
        "IMMEDIATE8", "IMMEDIATE8_2ND", "IMMEDIATE16", "IMMEDIATE32",
        "IMMEDIATE32TO64", "IMMEDIATE64", "IMMEDIATE8TO16",
        "IMMEDIATE8TO32", "IMMEDIATE8TO64")
    if HAVE_ICED and hasattr(OpKind, k)) if HAVE_ICED else frozenset()
# The full-width general registers; `reg_name()` canonicalizes EAX->RAX, so use
# the raw iced register identity rather than a printed name for the width gate.
_R64 = frozenset(
    getattr(IReg, n) for n in (
        ("RAX", "RCX", "RDX", "RBX", "RSP", "RBP", "RSI", "RDI") +
        tuple("R%d" % i for i in range(8, 16)))
    if HAVE_ICED and hasattr(IReg, n)) if HAVE_ICED else frozenset()


def decide(facts):
    """Exact-key-checked conjunction of the scout's five decision facts."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("B2 facts have forbidden/missing keys: %r" %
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


def native_shift_facts(insns):
    """(64-bit-register SHL immediate counts, all immediates) of THIS extent.

    Only instructions from the MethodDef's own decoded extent are read.  The
    first set is the load-bearing native proof: ``shl rax,20h`` / ``shl
    rdi,20h`` count, ``shl eax,20h`` does not.  The second set is the scout's
    ``imms64`` gate: the shift count must also be an immediate of this extent.
    """
    counts = set()
    imms = set()
    if not HAVE_ICED:
        return counts, imms
    for ins in insns or ():
        try:
            for k in range(ins.op_count):
                if ins.op_kind(k) in _IMM_KINDS:
                    imms.add(int(ins.immediate(k)) & 0xFFFFFFFFFFFFFFFF)
            if (ins.mnemonic == Mnemonic.SHL
                    and ins.op0_kind == OpKind.REGISTER
                    and ins.op0_register in _R64
                    and ins.op_count >= 2
                    and ins.op_kind(1) in _IMM_KINDS):
                counts.add(int(ins.immediate(1)) & 0xFFFFFFFFFFFFFFFF)
        except Exception:
            pass
    return counts, imms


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


def classify(body, shl64_counts, imms64):
    """(fires, declines) from ONE body's tokens + this extent's native facts.

    Each fire carries the exact identifier SPAN in the masked line so the
    rewrite can splice only that operand, never the whole expression or another
    token.  No identity, source or sample value enters this function.
    """
    homes = homes_of(body)
    fires, declines = [], []
    for li, raw, masked in masked_lines(body):
        for m in _LEFT.finditer(masked):
            ident, txt = m.group(1), m.group(2)
            n = int(txt)
            if n < 32 or n > 63:
                continue
            ty = homes.get(ident)
            local = _local_token(masked, m.start(1))
            facts = dict(
                narrow_integral_home=local and ty in NARROW,
                left_shift_ge32=True,
                native_shl_op=n in shl64_counts,
                shift_count_own_imm=n in imms64,
                fresh=True,
            )
            row = dict(line=li, ident=ident, home_type=ty, shift=n,
                       text=raw.strip(), span=(m.start(1), m.end(1)))
            if decide(facts):
                fires.append(row)
            else:
                if not local or ty not in NARROW:
                    reason = "no_declared_home" if ty is None else "home:%s" % ty
                elif n not in shl64_counts:
                    reason = "no_native_shl64"
                else:
                    reason = "count_not_own_imm"
                declines.append(dict(row, reason=reason))
    return fires, declines


def rewrite_narrow_wide_shifts(decompiler, m, body):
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
    if not insns:
        return body
    shl64, imms = native_shift_facts(insns)
    if not shl64:
        return body
    fires, _declines = classify(out, shl64, imms)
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
                    or not _LEFT.match(masked, a):
                continue
            mt = _LEFT.match(masked, a)
            if mt is None or mt.group(1) != f["ident"] \
                    or int(mt.group(2)) != f["shift"]:
                continue
            new = raw[:a] + "((ulong)" + raw[a:b] + ")" + raw[b:]
            if new != raw:
                raw = new
                out[li] = new
                changed += 1
    return out if changed else body
