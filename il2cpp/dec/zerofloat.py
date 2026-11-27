"""r49-D1: integral home holding a whole-statement ``NAME = 0f;`` -> ``NAME = 0;``.

fix 97b ``_bare_rhs_needs_default`` normalizes ``T x = 0f;`` on DECLARATION
lines only; an ASSIGNMENT line ``NAME = 0f;`` has no declaration token, so in
a non-float integral home (int/ushort/char/long/byte/ulong, ...) it is hard
CS0266/CS0029.  Win64 materializes the zero in this MethodDef's own decoded
extent (a zero immediate or a register-zeroing ``xor``), and ``0f``/``0d`` and
``0`` denote the same zero in every numeric type, so replacing ONLY that RHS
literal token is value-faithful: no home retype, cast or other line is touched.

This is a BODY-TEXT re-spell on the last, fully rendered method lines, reached
through a sibling choke of r30/r40/r41/r42/r43/r45/r46/r48.  It is disjoint
from r43-A (reference-home ``= 0`` -> ``null``), r43-B (bool 0/1 ->
false/true), r45-A/B (object/call -> bool), r46-A/r47-D (binary32 bit-pattern
decimals) and fix 97b (declaration-form zero normalization).  Every float,
double, object, string and bool zero-float home stays byte-identical, as does
every declaration line and every non-numeric home.

The decision mirrors ``validation_reports/r49_scout/candidate_D1/rule.py`` and
``expanded_rules.decide_d1/classify_d1`` exactly.  Its only inputs are the
four ALLOWED_KEYS: THIS body's own declaration homes and whole-statement
assignment token (``nonfloat_integral_home``, ``zero_float_spelling``), THIS
MethodDef's own decoded extent (``native_zero_witness``), and THIS body's
freshness (``fresh``).  No VA, MethodDef row, method/owner/field name, source
text, sample constant, majority, candidate order, file/tree name, fixture
name, MI row or raw byte outside this method's own extent reaches a decision.

The exact-key ``decide`` contract rejects any missing or forbidden fact key.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from collections import defaultdict

# Exact decision-input key set (the scout's D1_KEYS contract).
ALLOWED_KEYS = frozenset((
    "nonfloat_integral_home",   # this body's own declaration is an integral home
    "zero_float_spelling",      # RHS is exactly 0f/0F/0d/0D, assignment form
    "native_zero_witness",      # this MethodDef's own extent zeroes a register
    "fresh",                    # one decision per freshly lifted MethodDef
))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "field_name",
    "sample_constant", "majority", "candidate_order", "tree_name", "file_name",
    "unrelated_raw_bytes", "body_text_outside_this_line",
    "literal_value_identity", "fixture_name", "candidate_position",
    "raw_bytes_outside_own_extent",
))

# Own-body recognizers -- copied verbatim from the scout's rule.py.
_NAME = r"[A-Za-z_]\w*"
_MODS = (r"(?:(?:internal|public|private|protected|static|readonly|unsafe|"
         r"volatile|new|extern)\s+)*")
_CTRL = frozenset(("return if else while for foreach switch case default throw goto "
                   "break continue new using lock try catch finally do yield base this "
                   "sizeof typeof checked unchecked in out ref is as true false null var "
                   "const stackalloc await").split())
_DECL = re.compile(r"^\s*" + _MODS + r"(" + _NAME + r")\s+(" + _NAME +
                   r")\s*(=|;|\)|\[)(.*)$")
# Whole-statement `NAME = <rhs>;` (no declaration token, one `=`, no compound
# operator, no control head).  Applied to the raw rendered line.
_ASSIGN = re.compile(r"^\s*(" + _NAME + r")\s*=\s*([^;]+?)\s*;\s*(?://.*)?$")
# Raw counterpart for the exact RHS-token span replacement.  Group 4 is the
# zero-float token; everything else (indent, name, spacing, trailing comment)
# is preserved byte-for-byte.
_ASSIGN_ZERO_FLOAT_RAW = re.compile(
    r"^(\s*)(" + _NAME + r")(\s*=\s*)(0[fFdD])(\s*;.*)$")
# Cheap whole-body prefilter: never a false negative for a proved assignment.
_ZERO_FLOAT_SCAN = re.compile(r"=\s*0[fFdD]\s*;")

INTEGRAL_NONFLOAT = frozenset(("sbyte", "byte", "short", "ushort", "char",
                               "int", "uint", "long", "ulong"))
_ZERO_FLOAT = re.compile(r"^0[fFdD]$")

# iced-x86 immediate operand kinds -- same set as the scout's common.py.
_IMM_KINDS = frozenset(
    getattr(OpKind, k) for k in (
        "IMMEDIATE8", "IMMEDIATE8_2ND", "IMMEDIATE16", "IMMEDIATE32",
        "IMMEDIATE32TO64", "IMMEDIATE64", "IMMEDIATE8TO16",
        "IMMEDIATE8TO32", "IMMEDIATE8TO64")
    if hasattr(OpKind, k)) if HAVE_ICED else frozenset()

_ZERO_OPS = ("imul", "mul", "sar", "shr", "shl", "cvtsi2ss", "cvtsi2sd",
             "cvttss2si", "cvttsd2si", "movsx", "movzx", "sete", "setne",
             "setz", "setnz", "test", "cmp", "and", "or", "xor")


def decide(facts):
    """The scout's ``decide_d1`` verbatim: bool, not a spelling or a line."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ ALLOWED_KEYS,))
    return bool(all(facts[k] for k in ALLOWED_KEYS))


def homes_of(body):
    """Single-typed declaration homes from ONE rendered body (scout mirror)."""
    h = defaultdict(set)
    for raw in body:
        m = _DECL.match(str(raw).strip())
        if m and m.group(1) not in _CTRL:
            h[m.group(2)].add(m.group(1))
    return {k: next(iter(v)) for k, v in h.items() if len(v) == 1}


def classify(body, imms32, ops):
    """(fires, declines) from ONE body's tokens + its own zero witness.

    Mirrors the scout's ``classify_d1`` exactly.  ``imms32`` is a set of this
    MethodDef's own 32-bit immediates and ``ops`` its coarse opcode flags;
    neither carries a VA, name or any other method's facts.
    """
    homes = homes_of(body)
    fires, declines = [], []
    native_zero = (0 in imms32) or ('xor' in set(ops))
    for li, raw in enumerate(body):
        s = str(raw).strip()
        if not s or s.startswith(('//', '/*', '*', '*/')):
            continue
        # Assignment form only: declaration form is already fixed by fix 97b.
        ma = _ASSIGN.match(str(raw))
        if not ma or ma.group(1) not in homes:
            continue
        if homes[ma.group(1)] not in INTEGRAL_NONFLOAT:
            continue
        rhs = ma.group(2).strip()
        if not _ZERO_FLOAT.match(rhs):
            continue
        facts = dict(nonfloat_integral_home=True, zero_float_spelling=True,
                     native_zero_witness=native_zero, fresh=True)
        if decide(facts):
            fires.append(dict(line=li, name=ma.group(1),
                              home=homes[ma.group(1)], rhs=rhs,
                              new='0', text=s))
        else:
            declines.append(dict(line=li, name=ma.group(1),
                                 reason='no_native_zero', text=s))
    return fires, declines


def native_facts(insns):
    """The native zero key, from THIS MethodDef's own decoded extent only."""
    imms32, ops = set(), set()
    if not HAVE_ICED:
        return dict(imms32=imms32, ops=ops, native_zero=False)
    for ins in insns or ():
        try:
            txt = str(ins).lower()
            for op in _ZERO_OPS:
                if txt.startswith(op + ' ') or ' ' + op + ' ' in txt:
                    ops.add(op)
            for k in range(ins.op_count):
                if ins.op_kind(k) in _IMM_KINDS:
                    imms32.add(int(ins.immediate(k)) & 0xFFFFFFFF)
        except Exception:
            pass
    return dict(imms32=imms32, ops=ops,
                native_zero=(0 in imms32) or ('xor' in ops))


def spelling():
    """Value-faithful numeric zero: no cast, no suffix, just `0`."""
    return '0'


def rewrite_zero_float_assignments(decompiler, m, body):
    """Re-spell only the proved integral-home zero-float assignment tokens.

    `decompiler` supplies the exact extent decoded for `m` through the shared
    `_r30_extent` choke; nothing else about the method (VA, owner, name, MI,
    fixture) is read.  The input list is never mutated: a decline returns the
    original object, a fire returns a new list differing only by the RHS token
    of the proved lines.
    """
    out = list(body)
    if not HAVE_ICED or not out or m is None:
        return body
    if not any(_ZERO_FLOAT_SCAN.search(str(ln)) for ln in out):
        return body
    extent = getattr(decompiler, "_r30_extent", None)
    if not extent or extent[0] is not m or not extent[1]:
        return body
    nf = native_facts(extent[1])
    if not nf['native_zero']:
        return body
    fires, _declines = classify(out, nf['imms32'], nf['ops'])
    if not fires:
        return body
    changed = 0
    for f in fires:
        raw = str(out[f['line']])
        cm = _ASSIGN_ZERO_FLOAT_RAW.match(raw)
        if cm is None or cm.group(2) != f['name']:
            continue
        new = raw[:cm.start(4)] + spelling() + raw[cm.end(4):]
        if new != raw:
            out[f['line']] = new
            changed += 1
    return out if changed else body
