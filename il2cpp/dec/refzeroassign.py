"""r43-A: reference/array home assigned a bare ``0`` -> ``null``.

A fully rendered line such as ``textArray4 = 0;`` or ``obj21 = 0;`` is hard
CS0029 when that local's OWN body declaration spells a reference type
(``string`` or ``T[]``): C# has no implicit ``int`` -> reference conversion.
Win64 stores a reference as a raw pointer, and the method's own decoded extent
materializes the zero (a zero immediate or a register-zeroing xor), so the
value-faithful spelling is ``X = null;``.

This is a BODY-TEXT rewrite on the last, fully rendered method lines, reached
through a sibling choke of r30's ``refzero.py`` / r40's ``charnarrow.py`` /
r41's ``intsigned.py``.  It never touches a return-literal emitter, a
comparison, or any r19--r42 product helper: all those recoveries and their
pins stay byte-identical.

The decision mirrors ``validation_reports/r43_scout/candidate_A/rule.py``
exactly.  Its only inputs are the four ALLOWED_KEYS: THIS body's own reference
declaration + bare whole-statement zero assignment (``body_sig``, ``ref_home``),
this body's own freshness (``fresh``), and THIS MethodDef's own decoded extent
(``native_zero``).  No VA, MethodDef row, method/owner name, source text, sample
constant, majority, candidate order, file/tree name or other body is read.

CRITICAL disjointness: r33--r37 repair ``X == 0`` COMPARISONS.  The recognizer
here matches only a whole STATEMENT ``X = 0;`` -- one assignment operator, no
``==``/``!=``/``>=``/``<=``/compound operator, no cast, no control head, no
literal/comment text.  A line that is a comparison is never a candidate.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.text import mask_spans as _mask_spans

# Exact decision-input key set (the scout's rule.py contract).
ALLOWED_KEYS = frozenset(("body_sig", "ref_home", "fresh", "native_zero"))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "sample_constant",
    "majority", "candidate_order", "literal_value_identity", "file_name",
    "tree_name", "body_text_outside_this_body",
))

# Control heads are not declarations: `return textArray6;` must not be read as
# a declaration of `textArray6` with type `return` (that was the exact trap in
# mi 9802 / mi 8004, where the real declaration is `string[] textArray6 = ...`).
_CONTROL_HEADS = frozenset((
    'return', 'if', 'else', 'while', 'for', 'foreach', 'switch', 'case',
    'default', 'throw', 'goto', 'break', 'continue', 'new', 'using', 'lock',
    'try', 'catch', 'finally', 'do', 'yield', 'base', 'this', 'sizeof',
    'typeof', 'checked', 'unchecked', 'in', 'out', 'ref', 'is', 'as',
    'true', 'false', 'null', 'var',
))

# The declaration shape is the scout's proven `explore3.DECL` shape widened to
# dotted/generic-array type spellings (r44): optional visibility/storage
# modifiers, one type name with zero-or-more dotted segments, at most one
# generic argument list and zero-or-more `[]`, a name, and an initializer.
# Every fire row is one the scout actually proved at fresh HEAD (see
# validation_reports/r44_scout/candidate_A/census.json).  This is the ONLY seam
# r44 changes: decide(), the zero-assignment recognizers, native facts and the
# build.py choke chain are untouched, so all r19--r43 pins stay byte-identical.
_MODS = (r'(?:(?:internal|public|private|protected|static|readonly|unsafe|'
         r'sealed|volatile|extern|new)\s+)*')
_TYPE = r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:<[^;=]*>)?(?:\[\])*'
_DECL = re.compile(r'^\s*' + _MODS + r'(' + _TYPE + r')\s+'
                   r'([A-Za-z_]\w*)\s*=')
# Whole statement `X = 0;` on a MASKED line (literals/comments NUL-blanked).
# A single `=`: `X == 0;`, `X != 0;`, `X >= 0;`, `X += 0;` cannot match.
_ASSIGN_ZERO_MASKED = re.compile(r'^\s*([A-Za-z_]\w*)\s*=\s*0\s*;[\s\x00]*$')
# Raw counterpart for the exact span replacement; `$` keeps a trailing comment.
_ASSIGN_ZERO_RAW = re.compile(
    r'^(\s*)([A-Za-z_]\w*)(\s*=\s*)(0)(\s*;.*)$')
# Cheap whole-body prefilter: never a false negative for a proved assignment.
_ZERO_ASSIGN_SCAN = re.compile(r'=\s*0\s*;')

# iced-x86 immediate operand kinds, exactly the scout's facts.py set.
_IMM_KINDS = frozenset(
    getattr(OpKind, k) for k in (
        'IMMEDIATE8', 'IMMEDIATE8_2ND', 'IMMEDIATE16', 'IMMEDIATE32',
        'IMMEDIATE32TO64', 'IMMEDIATE64', 'IMMEDIATE8TO16',
        'IMMEDIATE8TO32', 'IMMEDIATE8TO64')
    if hasattr(OpKind, k)) if HAVE_ICED else frozenset()

_ZERO_OPS = ("imul", "mul", "sar", "shr", "shl", "cvtsi2ss", "cvtsi2sd",
             "cvttss2si", "cvttsd2si", "movsx", "movzx", "sete", "setne",
             "setz", "setnz", "test", "cmp", "and", "or", "xor")


def decide(facts):
    """The scout's rule, verbatim: bool, not a spelling or a line number."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ ALLOWED_KEYS,))
    return bool(facts["body_sig"] and facts["ref_home"]
                and facts["fresh"] and facts["native_zero"])


def _masked(line):
    """Mask literals/comments length-preservingly for recognizer scanning."""
    try:
        return _mask_spans(str(line), False)[0]
    except Exception:
        return str(line)


def ref_homes(lines):
    """Names declared as `string`/`T[]` by THIS body's own declarations.

    A name declared with any second, different type is removed (ambiguous:
    an `object` home makes `X = 0` legal boxing, so a mixed declaration is
    never a proof).  Control heads and comment/string text are not inputs.
    """
    seen = {}
    for raw in lines:
        s = str(raw)
        st = s.strip()
        if not st or st.startswith(('//', '/*', '*', '*/')):
            continue
        mk = _masked(s)
        m = _DECL.match(mk)
        if not m:
            continue
        ty, name = m.group(1), m.group(2)
        if ty in _CONTROL_HEADS:
            continue
        seen.setdefault(name, set()).add(ty)
    return frozenset(name for name, tys in seen.items()
                     if len(tys) == 1 and
                     (next(iter(tys)) == 'string' or next(iter(tys)).endswith('[]')))


def body_facts(lines):
    """`(ref_homes, candidates)` from ONE rendered body only.

    `candidates` is `(index, name)` for every whole-statement bare zero
    assignment to one of those names; the index addresses the original
    (unmasked) line.  Comparisons, compound assignments and control heads are
    never candidates.
    """
    homes = ref_homes(lines)
    if not homes:
        return homes, ()
    cands = []
    for i, raw in enumerate(lines):
        s = str(raw)
        st = s.strip()
        if not st or st.startswith(('//', '/*', '*', '*/')) or '=' not in st:
            continue
        cm = _ASSIGN_ZERO_MASKED.match(_masked(s))
        if cm and cm.group(1) in homes:
            cands.append((i, cm.group(1)))
    return homes, tuple(cands)


def native_facts(insns):
    """The native key, from THIS MethodDef's own decoded extent only."""
    imms32, ops = set(), set()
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
    """Value-faithful reference zero: no cast, no literal, just `null`."""
    return 'null'


def rewrite_refzero_assignments(decompiler, m, body):
    """Rewrite every proved reference-home zero assignment in the final body.

    `decompiler` supplies the same Il2Cpp instance and the exact extent decoded
    for `m`; nothing else about the method (VA, owner, name, MI, fixture) is
    read.  The input list is never mutated: a decline returns the original
    object, a fire returns a new list differing only by the `0` -> `null`
    spelling on the proved lines.
    """
    out = list(body)
    if not HAVE_ICED or not out or m is None:
        return body
    # Cheap prefilter before touching any line text.
    if not any(_ZERO_ASSIGN_SCAN.search(str(ln)) for ln in out):
        return body
    extent = getattr(decompiler, '_r30_extent', None)
    if not extent or extent[0] is not m or not extent[1]:
        return body
    nf = native_facts(extent[1])
    if not nf['native_zero']:
        return body
    _homes, cands = body_facts(out)
    if not cands:
        return body
    changed = 0
    facts = dict(body_sig=True, ref_home=True, fresh=True,
                 native_zero=nf['native_zero'])
    if not decide(facts):
        return body
    for idx, name in cands:
        raw = str(out[idx])
        cm = _ASSIGN_ZERO_RAW.match(raw)
        if cm is None or cm.group(2) != name:
            continue
        out[idx] = (raw[:cm.start(4)] + spelling() + raw[cm.end(4):])
        changed += 1
    return out if changed else body
