"""r43-B: a bool home assigned bare ``0``/``1`` -> re-spell as ``false``/``true``.

A fully rendered body can contain ``bool flag91 = 0;`` or ``flag58 = 0;`` where
the home is declared ``bool`` in its OWN body and every use of that name in the
body is a Boolean use (condition, ``!X``, logical operand, or assignment to
another bool).  C# has no implicit ``int`` -> ``bool`` conversion (CS0029), but
the method's own decoded extent materializes the 0/1 as a zero/xor-zero or one
immediate and the native store is one byte, so the value-faithful repair is to
re-SPELL the literal ``0``/``1`` as ``false``/``true``.  Only the literal token
is replaced; indentation, name, separator and the rest of the line are kept
byte-for-byte.

This is a BODY-TEXT rewrite on the last, fully rendered method lines, reached
through a sibling choke of the r30/r40/r41/r42 body-text passes.  It is a
DECline-by-default family: no VA, mi, method/owner name, source file, sample
constant, majority, candidate order, or body text outside THIS method is ever
read by the decision.

DISJOINT from r42-B (bool local consumed as an integer -> retype bool->int):
r42-B only considers bare integer literals OUTSIDE {0,1} together with an
integer-context use, while this family only considers literals IN {0,1} with
all-Boolean uses.  A row eligible here cannot be eligible there and vice versa.
mi63432 @ 0x181576b90 (``flag1 = 1;`` consumed as a double argument) is declined
by the all-Boolean-uses gate and is byte-identical under both fixes.

The decision mirrors ``validation_reports/r43_scout/candidate_B/rule.py``
exactly: the only decision keys are ``body_sig``, ``bool_uses``, ``fresh`` and
``native_bool``; all four must hold.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.text import mask_spans as _mask_spans

# Exact decision-input key set (candidate_B/rule.py contract).
ALLOWED_KEYS = frozenset(("body_sig", "bool_uses", "fresh", "native_bool"))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "sample_constant",
    "majority", "candidate_order", "literal_value_identity", "file_name",
    "tree_name", "body_text_outside_this_body",
))

# Own-body recognizers, copied from candidate_B/census.py.  A bool home is a
# declaration WITH an initializer (``bool X = ...``), exactly the scout's
# BOOL_DECL; a fire row is a whole-statement ``bool X = 0/1;`` / ``X = 0/1;``
# (no trailing comment) whose name is in that set.  0/1 are language facts
# (legal bool literals in C#), never sample values.
_BOOL_DECL = re.compile(r"^\s*(?:[\w<>.\[\]]+\s+)*bool\s+([A-Za-z_]\w*)\s*=")
_BOOL_DECL_LIT = re.compile(r"^\s*bool\s+([A-Za-z_]\w*)\s*=\s*([01])\s*;\s*$")
_ASSIGN_LIT = re.compile(r"^\s*([A-Za-z_]\w*)\s*=\s*([01])\s*;\s*$")

# iced-x86 immediate operand kinds, exactly the scout's facts_common set.
_IMM_KINDS = frozenset(
    getattr(OpKind, k) for k in (
        'IMMEDIATE8', 'IMMEDIATE8_2ND', 'IMMEDIATE16', 'IMMEDIATE32',
        'IMMEDIATE32TO64', 'IMMEDIATE64', 'IMMEDIATE8TO16',
        'IMMEDIATE8TO32', 'IMMEDIATE8TO64')
    if hasattr(OpKind, k)) if HAVE_ICED else frozenset()


def decide(facts):
    """candidate_B/rule.py, verbatim: a bool of exactly four keys."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ ALLOWED_KEYS,))
    return bool(facts["body_sig"] and facts["bool_uses"]
                and facts["fresh"] and facts["native_bool"])


def _masked(line):
    """Length-preserving literal/comment mask for recognizer scanning."""
    try:
        return _mask_spans(str(line), False)[0]
    except Exception:
        return str(line)


def _code_line(s):
    st = s.strip()
    return bool(st) and not st.startswith(('//', '/*', '*', '*/'))


def bool_homes(lines):
    """Names declared ``bool X = ...`` in ONE rendered body (own-body authority).

    This is the scout's ``BOOL_DECL`` set verbatim: a declaration without an
    initializer is not a home this family is allowed to re-spell.
    """
    out = set()
    for raw in lines:
        s = str(raw)
        if 'bool' not in s or not _code_line(s):
            continue
        m = _BOOL_DECL.match(_masked(s))
        if m is not None:
            out.add(m.group(1))
    return out


def bool_uses_only(lines, var, homes=None):
    """`(ok, n_uses)`: every use of ``var`` in THIS body is a Boolean use.

    A conservative transcription of candidate_B/census.py:bool_uses_only.  A
    declaration/assignment of the name itself is ignored; `if/while (X)`,
    `!X`, `bool Y = X` (Y a bool home), and `X &&`/`X ||` are Boolean uses;
    anything else (arithmetic, index, argument, comparison to an integer) makes
    the whole name decline.  The masked line is used for recognition so a token
    inside a string/char literal or a comment cannot manufacture a use.
    """
    if homes is None:
        homes = bool_homes(lines)
    nm = re.escape(var)
    decl_rx = re.compile(r"^(?:[\w<>.\[\]]+\s+)*bool\s+" + nm + r"\s*=")
    assign_rx = re.compile(r"^" + nm + r"\s*=\s*[^;]+;\s*$")
    head_rx = re.compile(r"^(?:if|while)\s*\(\s*" + nm + r"\s*\)")
    not_rx = re.compile(r"^!\s*" + nm + r"\b")
    copy_rx = re.compile(r"^(?:bool\s+)?([A-Za-z_]\w*)\s*=\s*" + nm + r"\s*;\s*$")
    logic_rx = re.compile(r"\b" + nm + r"\s*(?:&&|\|\|)\b")
    word_rx = re.compile(r"\b" + nm + r"\b")
    uses = 0
    for raw in lines:
        s = str(raw)
        if not word_rx.search(s) or not _code_line(s):
            continue
        mk = _masked(s).strip()
        if decl_rx.match(mk) or assign_rx.match(mk):
            continue
        if head_rx.match(mk) or not_rx.match(mk):
            uses += 1
            continue
        dm = copy_rx.match(mk)
        if dm is not None and dm.group(1) in homes:
            uses += 1
            continue
        if logic_rx.search(mk):
            uses += 1
            continue
        return False, uses
    return True, uses


def native_facts(insns):
    """Immediate values and coarse op flags from THIS MethodDef's own extent."""
    imms32, ops = set(), set()
    for ins in insns or ():
        try:
            txt = str(ins).lower()
            for op in ("xor",):
                if txt.startswith(op + " ") or " " + op + " " in txt:
                    ops.add(op)
            for k in range(ins.op_count):
                if ins.op_kind(k) in _IMM_KINDS:
                    imms32.add(int(ins.immediate(k)) & 0xFFFFFFFF)
        except Exception:
            pass
    return dict(imms32=imms32, ops=ops, nins=len(insns or ()))


def rewrite_bool_zero_one(decompiler, m, body):
    """Re-spell proved ``bool X = 0/1`` / ``X = 0/1`` lines as false/true.

    `decompiler` supplies the same Il2Cpp instance and the exact extent decoded
    for `m`; nothing else about the method (VA, owner, name, MI, fixture) is
    read.  The input list is never mutated: a decline returns the ORIGINAL
    object; a fire returns a new list differing only in the literal token of
    the proved whole-statement lines.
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
    # Cheap prefilter: no bool declaration can mean no candidate.
    if not any('bool' in str(ln) for ln in out):
        return body
    homes = bool_homes(out)
    if not homes:
        return body
    nf = native_facts(insns)
    # One all-Boolean-uses check per name, never once per candidate line: a
    # large body can have tens of thousands of lines and this pass runs on
    # every method.
    uses_cache = {}
    changed = 0
    for i, raw in enumerate(out):
        s = str(raw)
        if not _code_line(s):
            continue
        mm = _ASSIGN_LIT.match(s) or _BOOL_DECL_LIT.match(s)
        if mm is None or mm.group(1) not in homes:
            continue
        name, lit = mm.group(1), int(mm.group(2))
        if name not in uses_cache:
            uses_cache[name] = bool_uses_only(out, name, homes)
        ok, _uses = uses_cache[name]
        facts = dict(
            body_sig=True, bool_uses=ok, fresh=True,
            native_bool=(lit in nf['imms32'] or
                         (lit == 0 and 'xor' in nf['ops'])))
        if not decide(facts):
            continue
        new = (s[:mm.start(2)] + ('false' if lit == 0 else 'true') +
               s[mm.end(2):])
        if new == s:
            continue
        out[i] = new
        changed += 1
    return out if changed else body
