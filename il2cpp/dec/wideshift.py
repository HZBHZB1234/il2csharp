"""r50-B2 + r51-C3: native-proven wide LEFT shift operand casts.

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

r51-C3 extends the SAME outermost choke to a member-token left operand.  B2
declines ``X.Y << N`` because no declared narrow home exists; C3 instead proves
narrowness from THIS MethodDef's own decoded extent: a 32/16/8-bit memory load
into a general register family, followed in that same extent by a genuine
64-bit ``shl r64, N`` of the SAME register family with the same immediate N.
Only the exact ``X.Y`` token span receives the operand-local cast::

    value.hi << 32        ->    ((ulong)value.hi) << 32

The C3 decision uses the scout's exact four-key contract
(``validation_reports/r51_scout/rules_r51.py: decide_c3``); parenthesized
operands, unlinked member rows, B2-covered declared homes, right shifts,
literals/comments and every forbidden identity/name/VA/sample input decline.

CAVEAT (shared with the shipped B2 rows): the cast is OPERAND-LOCAL only.  An
``int`` sink after the splice is still CS0034 (Roslyn
``c3_member_splice_only``); a ulong-compatible sink is clean.  We never cast
the whole expression (CS0020 / wrong value) and never claim that every int sink
recompiles.  See validation_reports/r51_scout/compilecheck/ and
validation_reports/r51_C3/report.md.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.text import mask_spans, REG_CANON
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

# r51-C3: exact decision-input keys of rules_r51.decide_c3 (scout).  A member
# token has no declared home; its narrowness is supplied by a native 32-bit
# memory load into the same register family the 64-bit SHL shifts.
C3_ALLOWED_KEYS = frozenset((
    "member_left_shift_ge32", "native_shl64_from_32bit_load",
    "shift_count_own_imm", "fresh",
))
# `rules_r51.MEMBER_LEFT` / `census.MEMBER_LEFT`, verbatim spelling.  Only a
# dotted member chain matches, so a bare identifier stays with B2 and a
# parenthesized composite is never spliced.
_MEMBER_LEFT = re.compile(
    r"\b(" + _NAME + r"(?:\s*\.\s*" + _NAME + r")+)\s*<<\s*(\d{1,2})\b")
# iced memory operand kinds; same construction as the scout's nf.py.
_MEM_KINDS = frozenset(
    getattr(OpKind, k) for k in dir(OpKind)
    if k.startswith("MEMORY") and isinstance(getattr(OpKind, k), int)
) if HAVE_ICED else frozenset()
_MOV_KINDS = frozenset(
    getattr(Mnemonic, k) for k in ("MOV", "MOVZX", "MOVSX")
    if HAVE_ICED and hasattr(Mnemonic, k)) if HAVE_ICED else frozenset()


def decide_c3(facts):
    """Exact-key-checked conjunction of the scout's four C3 decision facts."""
    if set(facts) != C3_ALLOWED_KEYS:
        raise ValueError("C3 facts have forbidden/missing keys: %r" %
                         (set(facts) ^ C3_ALLOWED_KEYS,))
    return bool(all(facts[k] for k in C3_ALLOWED_KEYS))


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


def native_c3_facts(insns):
    """Counts N where THIS extent proves a 32-bit load -> 64-bit SHL link.

    A narrow memory load (`mov r8d,[rbx+4]`, `movzx ecx,[...]`) into a register
    family is recorded in extent order; a later `shl r8,N` (raw iced 64-bit
    register identity, same canonical family, immediate count) turns that link
    into a proved narrow-operand witness for N.  The register-family map is a
    pure encoding fact; no VA, MI, name, source byte or other method is read.
    """
    loaded = set()
    links = set()
    if not HAVE_ICED:
        return links
    for ins in insns or ():
        try:
            mn = ins.mnemonic
            if mn in _MOV_KINDS and ins.op_count == 2 \
                    and ins.op0_kind == OpKind.REGISTER:
                # The scout's `mov_imm` branch does not record a narrow load.
                if ins.op_kind(1) in _IMM_KINDS:
                    continue
                if ins.op_register(0) in _R64:
                    continue
                fam = REG_CANON.get(ins.op_register(0))
                if fam is not None and ins.op_kind(1) in _MEM_KINDS:
                    loaded.add(fam)
            elif (mn == Mnemonic.SHL and ins.op_count >= 2
                  and ins.op0_kind == OpKind.REGISTER
                  and ins.op0_register in _R64
                  and ins.op_kind(1) in _IMM_KINDS):
                fam = REG_CANON.get(ins.op_register(0))
                if fam in loaded:
                    links.add(int(ins.immediate(1)) & 0xFFFFFFFFFFFFFFFF)
        except Exception:
            pass
    return links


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


def classify_member_wide_shifts(body, shl64_from_32load, imms64):
    """C3 fires/declines from ONE body's member tokens + THIS extent's links.

    Each fire carries the exact dotted-token SPAN in the masked line so the
    rewrite splices only ``X.Y``, never the enclosing expression, a sibling
    token, a parenthesized composite or a literal/comment occurrence.
    """
    loads = set(shl64_from_32load or ())
    imms = set(imms64 or ())
    fires, declines = [], []
    for li, raw, masked in masked_lines(body):
        for m in _MEMBER_LEFT.finditer(masked):
            operand, txt = m.group(1), m.group(2)
            n = int(txt)
            if n < 32 or n > 63:
                continue
            pos = m.start(1)
            start_ok = not (pos and masked[pos - 1] in '._)')
            facts = dict(
                member_left_shift_ge32=True,
                native_shl64_from_32bit_load=n in loads,
                shift_count_own_imm=n in imms,
                fresh=True,
            )
            row = dict(line=li, operand=operand, shift=n, text=raw.strip(),
                       span=(pos, m.end(1)))
            if start_ok and decide_c3(facts):
                fires.append(row)
            else:
                reason = ("not_member_start" if not start_ok else
                          "no_32load_link" if not facts["native_shl64_from_32bit_load"]
                          else "count_not_own_imm")
                declines.append(dict(row, reason=reason))
    return fires, declines


def _rewrite_declared_home_wide_shifts(decompiler, m, body):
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


def rewrite_member_wide_shifts(decompiler, m, body):
    """C3 branch of the same outermost choke: splice only a proved ``X.Y`` span.

    The only native evidence is ``decompiler._r30_extent`` for THIS MethodDef;
    a wrong owner, a missing extent, a narrow register SHL, a missing
    32-bit-load -> 64-bit-SHL family link or a non-own count is a byte-for-byte
    decline.  Input is never mutated; every non-fire line is unchanged.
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
    links = native_c3_facts(insns)
    if not links:
        return body
    _shl64, imms = native_shift_facts(insns)
    fires, _declines = classify_member_wide_shifts(out, links, imms)
    if not fires:
        return body
    masked_by_line = dict((j, mk) for j, _s, mk in masked_lines(out))
    byline = defaultdict(list)
    for f in fires:
        byline[f["line"]].append(f)
    changed = 0
    seen = set()
    for li, rows in byline.items():
        raw = str(out[li])
        masked = masked_by_line[li]
        for f in sorted(rows, key=lambda r: r["span"][0], reverse=True):
            a, b = f["span"]
            if (li, a) in seen or masked[a:b] != f["operand"] \
                    or masked[a - 1:a] in '._)':
                continue
            mt = _MEMBER_LEFT.match(masked, a)
            if mt is None or mt.group(1) != f["operand"] \
                    or int(mt.group(2)) != f["shift"]:
                continue
            new = raw[:a] + "((ulong)" + raw[a:b] + ")" + raw[b:]
            if new != raw:
                raw = new
                out[li] = new
                seen.add((li, a))
                changed += 1
    return out if changed else body


def rewrite_narrow_wide_shifts(decompiler, m, body):
    """Outermost B2 + C3 body-text repair, one call from the existing choke.

    B2 splices declared narrow homes exactly as shipped; C3 then handles the
    member-token rows that B2 declines.  Both branches read the same verified
    extent and splice only operand-local spans.  A decline returns the input
    object; no whole-expression cast is ever emitted.
    """
    out = _rewrite_declared_home_wide_shifts(decompiler, m, body)
    return rewrite_member_wide_shifts(decompiler, m, out)
