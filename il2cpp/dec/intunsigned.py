"""r42-A: uint/ulong-typed home assigned a bare negative literal -> unsigned hex.

C# has no implicit conversion from a negative ``int``/``long`` constant to an
unsigned integral home, so a fully rendered line ``ulong num2 = -1;`` (or
``num3 = -2401053088876216593;`` where that local was declared ``ulong`` in
its OWN body, or a bare negative ternary arm) is hard CS0029/CS0031.  The
native extent materializes the exact 32/64-bit pattern as an integer
immediate, so the value-faithful spelling is the unsigned hex form of that
SAME pattern: ``-1`` -> ``0xFFFFFFFFFFFFFFFFUL`` for a ulong home, and
``-2401053088876216593`` -> ``0xDEADBEEFDEADBEEFUL``.  A 32-bit uint home
uses the 32-bit pattern with a ``U`` suffix (``-1`` -> ``0xFFFFFFFFU``);
``UL`` there would be an invalid ulong -> uint conversion.

This is a BODY-TEXT re-spell on the last, fully rendered method lines, reached
through a sibling choke of r30's ``refzero``, r40's ``charnarrow`` and r41's
``intsigned`` passes.  It never inserts a cast, never touches a return-literal
emitter, and never touches a char-declared line or a positive uint-range
``int`` line: r40 and r41 stay byte-identical, as do all r19--r39 products.

The decision mirrors ``validation_reports/r42_scout/candidate_A/rule.py``
exactly.  Its only inputs are the three ALLOWED_KEYS: this body's own unsigned
declaration + bare negative literal shape, this body's own freshness (the
line came from this body), and THIS MethodDef's own decoded immediate match.
No VA, MethodDef row, method/owner name, source text, sample constant,
majority or candidate order is available to the decision.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.text import mask_spans as _mask_spans

# Exact decision-input key set (candidate_A/rule.py contract).
ALLOWED_KEYS = frozenset(("body_sig", "fresh", "native_imm_matches"))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "sample_constant",
    "majority", "candidate_order", "literal_value_identity", "file_name",
    "tree_name", "body_text_outside_this_line",
))

_UINT_WIDTH = {'uint': 32, 'ulong': 64}

# Own-body recognizers over the length-preserving masked line.  A declaration
# is `uint/ulong X = ...` or `uint/ulong X;`; a candidate is a whole-statement
# `X = -L;` / `uint/ulong X = -L;`, or an unsigned home's bare negative ternary
# arm `X = cond ? -L : expr;`.  Group 3 is exactly the `-L` token span; masked
# spans share indices with the raw line, so the replacement is a span splice,
# never a `line.replace`.  A char/int/long/object declaration has a different
# leading token, or its name is absent from the own-body unsigned name map, so
# r40/r41 lines can never be candidates.
_DECL_U = re.compile(r'\b(uint|ulong)\s+([A-Za-z_]\w*)\s*(?:=|;)')
_ASSIGN_MASKED = re.compile(
    r'^\s*(?:(uint|ulong)\s+)?([A-Za-z_]\w*)\s*=\s*(-\s*\d+)\s*;[\s\x00]*$')
_TERN_MASKED = re.compile(
    r'^\s*(?:(uint|ulong)\s+)?([A-Za-z_]\w*)\s*=.*?\?\s*(-\s*\d+)\s*:')
_TOKEN = re.compile(r'-\s*(\d+)')

# iced-x86 immediate operand kinds, exactly the scout's facts_common.py set.
# Built through getattr so a missing kind in an older iced-x86 cannot break
# import.
_IMM_KINDS = frozenset(
    getattr(OpKind, k) for k in (
        'IMMEDIATE8', 'IMMEDIATE8_2ND', 'IMMEDIATE16', 'IMMEDIATE32',
        'IMMEDIATE32TO64', 'IMMEDIATE64', 'IMMEDIATE8TO16',
        'IMMEDIATE8TO32', 'IMMEDIATE8TO64')
    if hasattr(OpKind, k)) if HAVE_ICED else frozenset()


def decide(facts):
    """The scout's rule, verbatim: bool, not a spelling or a line number."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ ALLOWED_KEYS,))
    return bool(facts["body_sig"] and facts["fresh"]
                and facts["native_imm_matches"])


def _masked(line):
    """Mask literals/comments length-preservingly for recognizer scanning."""
    try:
        return _mask_spans(str(line), False)[0]
    except Exception:
        return str(line)


def body_facts(lines):
    """`(uint_names, candidates)` from ONE rendered body only.

    `uint_names` maps a name declared `uint`/`ulong` in THIS body to its width.
    Each candidate is
    `(index, name, width, literal, span_start, span_end, kind)`; the span
    addresses the exact `-L` token on the original (unmasked) line.  The
    negative-literal predicate is a language fact, never a sample constant.
    """
    names = {}
    spans = []
    for i, raw in enumerate(lines):
        s = str(raw)
        st = s.strip()
        if not st or st.startswith(('//', '/*', '*', '*/')):
            continue
        mk = _masked(s)
        for mm in _DECL_U.finditer(mk):
            names[mm.group(2)] = _UINT_WIDTH[mm.group(1)]
        spans.append((i, s, mk))

    cands = []
    for i, s, mk in spans:
        if '-' not in mk or '=' not in mk:
            continue
        found = None
        cm = _ASSIGN_MASKED.match(mk)
        if cm:
            width = _UINT_WIDTH[cm.group(1)] if cm.group(1) else names.get(cm.group(2))
            if width is not None:
                found = (cm.group(2), width, cm.span(3), 'bare_assign')
        if found is None:
            tm = _TERN_MASKED.match(mk)
            if tm:
                width = _UINT_WIDTH[tm.group(1)] if tm.group(1) else names.get(tm.group(2))
                if width is not None:
                    found = (tm.group(2), width, tm.span(3), 'ternary_arm')
        if found is None:
            continue
        name, width, (a, b), kind = found
        tk = _TOKEN.match(mk[a:b])
        if tk is None:
            continue
        cands.append((i, name, width, int(tk.group(1)), a, b, kind))
    return names, cands


def imm_values(ins):
    """All structured immediates of one decoded instruction (scout mirror)."""
    out = []
    if not HAVE_ICED:
        return out
    try:
        for k in range(ins.op_count):
            if ins.op_kind(k) in _IMM_KINDS:
                out.append(int(ins.immediate(k)))
    except Exception:
        pass
    return out


def native_facts(insns):
    """The native key's evidence, from THIS MethodDef's own extent only."""
    imms32, imms64 = set(), set()
    for ins in insns or ():
        for v in imm_values(ins):
            imms32.add(v & 0xFFFFFFFF)
            imms64.add(v & 0xFFFFFFFFFFFFFFFF)
    return dict(native_immediates32=imms32, native_immediates64=imms64)


def spelling(literal, width):
    """Unsigned hex with the same 32/64-bit pattern as `-literal`."""
    assert width in _UINT_WIDTH.values() and literal > 0
    pattern = (-literal) & ((1 << width) - 1)
    return '0x%0*X%s' % (width // 4, pattern, 'U' if width == 32 else 'UL')


def rewrite_unsigned_integer_literals(decompiler, m, body):
    """Rewrite every proved unsigned-home negative literal in the final body.

    `decompiler` supplies the exact extent decoded for `m`; nothing else about
    the method (VA, owner, name, MI, fixture) is read.  The input list is never
    mutated: a decline returns the original object, a fire returns a new list
    differing only in the literal token of the proved lines.
    """
    out = list(body)
    if not HAVE_ICED or not out or m is None:
        return body
    extent = getattr(decompiler, '_r30_extent', None)
    if not extent or extent[0] is not m:
        return body
    insns = extent[1]
    if not insns:
        return body
    # Cheap prefilter before decoding the extent's instruction text.
    if not any('-' in str(ln) and '=' in str(ln) for ln in out):
        return body
    nf = native_facts(insns)
    names, cands = body_facts(out)
    if not names or not cands:
        return body
    by_line = {}
    for c in cands:
        by_line.setdefault(c[0], []).append(c)
    changed = 0
    for idx in sorted(by_line, reverse=True):
        raw = str(out[idx])
        # Right-to-left within a line keeps earlier spans valid when a line
        # carries more than one bare negative arm.
        for _name, width, literal, a, b, _kind in sorted(
                ((c[1], c[2], c[3], c[4], c[5], c[6])
                 for c in by_line[idx]), key=lambda t: t[3], reverse=True):
            tk = _TOKEN.match(raw[a:b])
            if tk is None or int(tk.group(1)) != literal:
                continue
            pattern = (-literal) & ((1 << width) - 1)
            imms = nf['native_immediates32'] if width == 32 \
                else nf['native_immediates64']
            facts = dict(body_sig=True, fresh=True,
                         native_imm_matches=pattern in imms)
            if not decide(facts):
                continue
            out[idx] = raw[:a] + spelling(literal, width) + raw[b:]
            raw = out[idx]
            changed += 1
    return out if changed else body
