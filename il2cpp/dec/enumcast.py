"""r42-E: metadata enum-typed local assigned a bare nonzero int -> explicit cast.

C# converts only the literal ``0`` implicitly to an enum; every other bare
integer constant in an enum home is hard CS0266.  A fully rendered line such
as ``dateTimeKind1 = 2;`` or
``System.Threading.StackCrawlMark stackCrawlMark1 = 1;`` is therefore
uncompilable when that local's OWN declaration type is a real metadata enum.
The native extent materializes the value as an ordinary integer immediate, so
the value-faithful spelling is an explicit, namespace-qualified
``(EnumType)N`` cast.

This is a BODY-TEXT rewrite on the last, fully rendered method lines, reached
through a sibling choke of r30's ``refzero.py`` / r40's ``charnarrow.py`` /
r41's ``intsigned.py``.  It never touches a return-literal emitter: all
r19--r41 recoveries and their pins stay untouched.

The decision mirrors ``validation_reports/r42_scout/candidate_E/rule.py``
exactly.  Its only inputs are the four ALLOWED_KEYS: THIS body's own enum
declaration + bare nonzero assignment (``enum_metadata_proved``, ``body_sig``),
this body's own freshness (``fresh``), and THIS MethodDef's own decoded extent
(``native_imm_matches``).  No VA, MethodDef row, method/owner name, source
text, sample constant, majority or candidate order is available to the
decision.

CRITICAL identity rule: the enum type is resolved from the local's OWN
declaration spelling against THIS fixture's metadata typedef table.  Only a
namespace-qualified spelling that maps to EXACTLY ONE ``is_enum`` TypeDef and
to no other typedef is accepted; an unqualified or ambiguous/colliding name
(``Type`` vs ``System.Type``, duplicate ``TokenType`` rows) declines.  The cast
uses that one TypeDef's canonical full name, never a short-name guess.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.text import mask_spans as _mask_spans

# Exact decision-input key set (the scout's rule.py contract).
ALLOWED_KEYS = frozenset(("enum_metadata_proved", "body_sig", "fresh",
                          "native_imm_matches"))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "sample_constant",
    "majority", "candidate_order", "literal_value_identity", "file_name",
    "tree_name", "body_text_outside_this_line",
))

# A namespace-qualified type spelling: at least one dot, every component a
# plain identifier.  An unqualified name is deliberately never a candidate.
_QTYPE = r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+'
_DECL = re.compile(r'(?<![\w.])(' + _QTYPE + r')\s+([A-Za-z_]\w*)\s*(?:=|;)')
_ASSIGN_MASKED = re.compile(
    r'^\s*(?:(' + _QTYPE + r')\s+)?([A-Za-z_]\w*)\s*=\s*(\d+)\s*;[\s\x00]*$')
# Group layout: 1 indent, 2 name, 3 '=' spacing, 4 literal, 5 ';' + suffix.
_ASSIGN_RAW = re.compile(
    r'^(\s*)(?:' + _QTYPE + r'\s+)?([A-Za-z_]\w*)(\s*=\s*)(\d+)(\s*;.*)$')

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
    return bool(facts["enum_metadata_proved"] and facts["body_sig"]
                and facts["fresh"] and facts["native_imm_matches"])


def enum_names_of(il):
    """Exact, unambiguous, namespace-qualified enum names in THIS metadata.

    A name is accepted only when it is the full name of exactly one typedef
    and that typedef is an enum.  Duplicate rows (including duplicate enum
    rows with no namespace) and non-enum lookalikes decline.  The answer is
    cached on the Il2Cpp instance -- never at module level: typedef indices and
    names are binary-local (cf. the per-instance cache invariant).
    """
    if il is None:
        return frozenset()
    cached = il.__dict__.get('_r42_enum_names')
    if cached is not None:
        return cached
    meta = getattr(il, 'meta', None)
    tds = getattr(meta, 'typedefs', ()) if meta is not None else ()
    counts, enum_names = {}, set()
    for td in tds:
        ns = getattr(td, 'namespace', '') or ''
        full = (ns + '.' + td.name) if ns else td.name
        counts[full] = counts.get(full, 0) + 1
        if getattr(td, 'is_enum', False):
            enum_names.add(full)
    out = frozenset(name for name in enum_names
                    if counts.get(name) == 1 and '.' in name)
    try:
        il.__dict__['_r42_enum_names'] = out
    except Exception:
        pass
    return out


def _masked(line):
    """Mask literals/comments length-preservingly for recognizer scanning."""
    try:
        return _mask_spans(str(line), False)[0]
    except Exception:
        return str(line)


def body_facts(lines, enums):
    """`(declared, candidates)` from ONE rendered body only.

    `declared` maps a local name to the exact metadata enum full name proved by
    that local's OWN declaration line.  A name declared with two different
    enum spellings is removed (ambiguous).  `candidates` is
    `(index, name, enum_full_name, literal)` for every whole-statement bare
    nonzero assignment to one of those names; the index addresses the original
    (unmasked) line.
    """
    allowed = set(enums or ())
    declared = {}
    conflicts = set()
    cands = []
    for i, raw in enumerate(lines):
        s = str(raw)
        st = s.strip()
        if not st or st.startswith(('//', '/*', '*', '*/')):
            continue
        if '.' not in st and '=' not in st:
            continue
        mk = _masked(s)
        for mm in _DECL.finditer(mk):
            ety, name = mm.group(1), mm.group(2)
            if ety not in allowed:
                continue
            old = declared.get(name)
            if old is not None and old != ety:
                conflicts.add(name)
            declared[name] = ety
        cm = _ASSIGN_MASKED.match(mk)
        if cm:
            prefix, name, lit = cm.group(1), cm.group(2), int(cm.group(3))
            ety = declared.get(name)
            if ety is None or lit == 0:
                continue
            # A fully spelled declaration prefix must agree with the local's
            # own declaration; a foreign prefix is not this family.
            if prefix is not None and prefix != ety:
                continue
            cands.append((i, name, ety, lit))
    if conflicts:
        cands = [c for c in cands if c[1] not in conflicts]
    return declared, cands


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
    """The native key, from THIS MethodDef's own decoded extent only."""
    imms = set()
    for ins in insns:
        v = imm_of(ins)
        if v is not None:
            imms.add(v & 0xFFFFFFFF)
    return dict(native_immediates=imms)


def spelling(enum_full, literal):
    """Value-faithful explicit cast; the exact metadata spelling, not a guess."""
    return '(%s)%d' % (enum_full, literal)


def rewrite_enum_bare_int_casts(decompiler, m, body):
    """Rewrite every proved enum assignment in the final rendered body.

    `decompiler` supplies the same Il2Cpp instance and the exact extent decoded
    for `m`; nothing else about the method (VA, owner, name, MI, fixture) is
    read.  The input list is never mutated: a decline returns the original
    object, a fire returns a new list differing only by the inserted cast.
    """
    out = list(body)
    if not HAVE_ICED or not out or m is None:
        return body
    L = getattr(decompiler, 'L', None)
    enums = enum_names_of(getattr(L, 'il', None))
    if not enums:
        return body
    extent = getattr(decompiler, '_r30_extent', None)
    if not extent or extent[0] is not m:
        return body
    insns = extent[1]
    if not insns:
        return body
    # Cheap prefilter before touching the extent's instruction text.
    if not any('=' in str(ln) for ln in out):
        return body
    nf = native_facts(insns)
    _declared, cands = body_facts(out, enums)
    if not cands:
        return body
    changed = 0
    for idx, name, ety, literal in cands:
        facts = dict(enum_metadata_proved=True, body_sig=True, fresh=True,
                     native_imm_matches=(literal & 0xFFFFFFFF) in
                     nf['native_immediates'])
        if not decide(facts):
            continue
        raw = str(out[idx])
        cm = _ASSIGN_RAW.match(raw)
        if cm is None or cm.group(2) != name or int(cm.group(4)) != literal:
            continue
        out[idx] = (raw[:cm.start(4)] + spelling(ety, literal) +
                    raw[cm.end(4):])
        changed += 1
    return out if changed else body
