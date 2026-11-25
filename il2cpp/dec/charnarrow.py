"""r40-t1: char-typed local assigned a bare integer literal -> explicit cast.

C# has no implicit `int`/`uint` -> `char` conversion, so a fully rendered line
`char character1 = 4294967295;` (or `character4 = 0;` where that local was
declared `char` in its OWN body) is hard CS0266.  The native method materializes
the value as an ordinary integer immediate and stores its low 16 bits in the
char home; the value-faithful spelling is `(char)L`, wrapped in `unchecked(...)`
when `L > char.MaxValue` (a decimal 32-bit literal needs the `u` suffix so the
cast is accepted in a checked context).

This is a BODY-TEXT rewrite on the last, fully rendered method lines, reached
through the same choke as r30's `refzero.py`.  It is NOT a return-literal
emitter: `leafreturns.py` and every r19--r39 recovery stay untouched.

The decision mirrors `validation_reports/r40_scout/rule.py` exactly.  Its only
inputs are the four ALLOWED_KEYS: this body's own `char X = L;` / `X = L;`
shape, this body's own freshness (the line came from this body), and THIS
MethodDef's own decoded extent (a matching integer immediate and no 32-bit
`imul`).  No VA, MethodDef row, method/owner name, source text, sample
constant, majority or candidate order is available to the decision.  The
`imul` gate matters: a wide FNV accumulator with a matching immediate needs
widening to `uint`, not narrowing to `char`, and MUST decline.

Two scout FIRE rows are deliberately declined: their LHS is `object objN` in
the freshly re-lifted body even though a same-named char local exists elsewhere
in the frozen source file.  Rewriting those would change int boxing into char
boxing.  Own-body declaration type is the authority, never a file-wide name
scan.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.text import mask_spans as _mask_spans

# Exact decision-input key set (the scout's rule.py contract).
ALLOWED_KEYS = frozenset(("body_sig", "fresh", "native_imm_matches", "native_imul32"))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "sample_constant",
    "majority", "candidate_order", "literal_value_identity", "file_name",
    "tree_name", "body_text_outside_this_line",
))

CHAR_MAX = 0xFFFF

# Own-body recognizers.  A declaration is `char X = ...` or `char X;`; an
# assignment is a whole statement `X = L;` / `char X = L;` with a BARE decimal
# literal.  Masked lines never match text inside a string/char literal or a
# line comment; lines starting with a comment marker are skipped outright.
_CHAR_DECL = re.compile(r'\bchar\s+([A-Za-z_]\w*)\s*(?:=|;)')
_ASSIGN_MASKED = re.compile(
    r'^\s*(?:char\s+)?([A-Za-z_]\w*)\s*=\s*(\d+)\s*;[\s\x00]*$')
_ASSIGN_RAW = re.compile(r'^(\s*)(?:char\s+)?([A-Za-z_]\w*)(\s*=\s*)(\d+)(\s*;)')

# iced-x86 immediate operand kinds, exactly the scout's facts.py set.  Built
# through getattr so a missing kind in an older iced-x86 cannot break import.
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
                and facts["native_imm_matches"]
                and not facts["native_imul32"])


def _masked(line):
    """Mask literals/comments length-preservingly for recognizer scanning."""
    try:
        return _mask_spans(str(line), False)[0]
    except Exception:
        return str(line)


def body_facts(lines):
    """`(char_names, candidates)` from ONE rendered body only.

    `candidates` is `(index, name, literal)` for every whole-statement char
    assignment; the index addresses the original (unmasked) line.
    """
    names = set()
    cands = []
    for i, raw in enumerate(lines):
        s = str(raw)
        st = s.strip()
        if not st or st.startswith(('//', '/*', '*', '*/')):
            continue
        # Cheap raw prefilter: a line that cannot match either recognizer on
        # the masked form cannot match it on the raw form either.
        if 'char' not in st and '=' not in st:
            continue
        mk = _masked(s)
        for mm in _CHAR_DECL.finditer(mk):
            names.add(mm.group(1))
        cm = _ASSIGN_MASKED.match(mk)
        if cm:
            cands.append((i, cm.group(1), int(cm.group(2))))
    return names, cands


def imm_of(ins):
    """Structured iced-x86 immediate, 32-bit masked (scout facts.py mirror)."""
    if not HAVE_ICED:
        return None
    try:
        for k in range(ins.op_count):
            if ins.op_kind(k) in _IMM_KINDS:
                return int(ins.immediate(k)) & 0xFFFFFFFF
    except Exception:
        pass
    return None


def native_facts(insns):
    """The two native keys, from THIS MethodDef's own decoded extent only."""
    imul = False
    imms = set()
    for ins in insns:
        t = str(ins).lower()
        if t.startswith('imul ') or ' imul ' in t:
            imul = True
        v = imm_of(ins)
        if v is not None:
            imms.add(v & 0xFFFFFFFF)
    return dict(native_imul32=imul, native_immediates=imms)


def spelling(literal):
    """Value-faithful C# spelling of the narrowing cast (report.md section 1)."""
    if literal <= CHAR_MAX:
        return '(char)%d' % literal
    return 'unchecked((char)%du)' % literal


def rewrite_char_integer_literals(decompiler, m, body):
    """Rewrite every proved char assignment in the final rendered body.

    `decompiler` supplies the same Il2Cpp instance and the exact extent decoded
    for `m`; nothing else about the method (VA, owner, name, MI, fixture) is
    read.  The input list is never mutated: a decline returns the original
    object, a fire returns a new list differing only in the literal token of
    the proved lines.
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
    if not any('char' in str(ln) or '=' in str(ln) for ln in out):
        return body
    nf = native_facts(insns)
    # The FNV wide-accumulator family: a matching immediate is NOT evidence
    # for narrowing.  Decline the whole method, byte-for-byte.
    if nf['native_imul32']:
        return body
    names, cands = body_facts(out)
    if not names or not cands:
        return body
    changed = 0
    for idx, name, literal in cands:
        if name not in names:
            continue                     # own-body declaration is the authority
        facts = dict(body_sig=True, fresh=True,
                     native_imm_matches=(literal & 0xFFFFFFFF) in nf['native_immediates'],
                     native_imul32=nf['native_imul32'])
        if not decide(facts):
            continue
        raw = str(out[idx])
        cm = _ASSIGN_RAW.match(raw)
        if cm is None or cm.group(2) != name or int(cm.group(4)) != literal:
            continue
        out[idx] = raw[:cm.start(4)] + spelling(literal) + raw[cm.end(4):]
        changed += 1
    return out if changed else body
