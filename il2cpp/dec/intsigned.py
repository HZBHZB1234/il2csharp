"""r41-t1: int-typed local assigned a bare uint-range decimal -> signed literal.

C# types a bare decimal literal ``L`` in ``(2^31, 2^32]`` as ``uint``; there is
no implicit ``uint`` -> ``int`` conversion, so a fully rendered line
``int num1 = 4294967295;`` (or ``num3 = 4294967295;`` where that local was
declared ``int`` in its OWN body) is hard CS0266.  The native method materializes
all 32 bits as an ordinary integer immediate and stores them in the int home,
so the value-faithful spelling is the signed decimal with the same bit pattern:
``-1`` for ``4294967295``, ``-8355712`` for ``4286611584`` (0xFF808080).

This is a BODY-TEXT rewrite on the last, fully rendered method lines, reached
through a sibling choke of r40's ``charnarrow`` pass.  It re-SPELLS an existing
literal; it never inserts a cast, so it is a different mechanism from r40 (a
``(char)`` cast in a ``char``-declared local).  Nothing here touches a
return-literal emitter: r19--r40 recoveries stay byte-identical.

The decision mirrors ``validation_reports/r41_scout/rule.py`` exactly.  Its only
inputs are the four ALLOWED_KEYS: this body's own ``int X = L;`` / ``X = L;``
shape, this body's own freshness (the line came from this body), and THIS
MethodDef's own decoded extent (a matching integer immediate and no 32-bit
``imul``).  No VA, MethodDef row, method/owner name, source text, sample
constant, majority or candidate order is available to the decision.  The
``imul`` gate matters: a wide FNV-style accumulator with a matching immediate
may need widening to ``uint``, not a signed-literal spelling, and MUST decline.

ORTHOGONALITY with r40: the own-body declaration type is the authority.  Only a
name declared ``int`` in this body is a candidate, and only a whole-statement
bare-decimal assignment (optionally ``int X = L;``) matches.  A ``char X = L;``
line can never match (its declaration token is ``char``, not ``int``), and a
``char``-declared name never enters the int-name set; likewise ``object X = L;``
and ``long X = L;`` whole statements have two tokens before ``=`` and are not
matched.  The r40 module is deliberately left byte-identical.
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

INT_MAX = 2 ** 31 - 1
UINT_MAX = 2 ** 32 - 1

# Own-body recognizers.  A declaration is `int X = ...` or `int X;`; an
# assignment is a whole statement `X = L;` / `int X = L;` with a BARE decimal
# literal.  A char/object/long declaration has a different leading token and
# cannot match either pattern (the `(?:int\s+)?` group is optional but any
# other type word leaves two identifiers before `=`).  Masked lines never
# match text inside a string/char literal or a line comment; lines starting
# with a comment marker are skipped outright.
_INT_DECL = re.compile(r'\bint\s+([A-Za-z_]\w*)\s*(?:=|;)')
_ASSIGN_MASKED = re.compile(
    r'^\s*(?:int\s+)?([A-Za-z_]\w*)\s*=\s*(\d+)\s*;[\s\x00]*$')
_ASSIGN_RAW = re.compile(r'^(\s*)(?:int\s+)?([A-Za-z_]\w*)(\s*=\s*)(\d+)(\s*;)')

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
    """`(int_names, candidates)` from ONE rendered body only.

    `candidates` is `(index, name, literal)` for every whole-statement
    `int := uint-range L` assignment; the index addresses the original
    (unmasked) line.  The literal range predicate is a language/ISA fact,
    never a sample constant.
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
        if 'int' not in st and '=' not in st:
            continue
        mk = _masked(s)
        for mm in _INT_DECL.finditer(mk):
            names.add(mm.group(1))
        cm = _ASSIGN_MASKED.match(mk)
        if cm:
            lit = int(cm.group(2))
            if INT_MAX < lit <= UINT_MAX:
                cands.append((i, cm.group(1), lit))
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
    """Value-faithful signed decimal with the same 32-bit pattern (report §1)."""
    assert INT_MAX < literal <= UINT_MAX
    return str(literal - (2 ** 32))


def rewrite_int_uint_literals(decompiler, m, body):
    """Rewrite every proved int assignment in the final rendered body.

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
    if not any('int' in str(ln) or '=' in str(ln) for ln in out):
        return body
    nf = native_facts(insns)
    # The wide-accumulator family: a matching immediate is NOT evidence for a
    # signed spelling.  Decline the whole method, byte-for-byte.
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
