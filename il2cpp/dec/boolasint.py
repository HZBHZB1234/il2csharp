"""r42-B: a local declared ``bool`` but consumed as an integer -> retype to int.

A fully rendered body can contain ``bool flag1 = 3;`` followed by
``int num8 = flag1 + num4;``.  The native extent materializes the byte as an
integer immediate and uses it as a count/offset, so the value-faithful repair
is to change the DECLARED TYPE of that local to ``int`` and keep the original
initializer/assignments byte-for-byte.  Re-spelling the literal as ``true``
would lose the integer value and still fail at the arithmetic consumer (C#
has no ``int`` -> ``bool`` conversion, CS0029, and no ``bool + int``, CS0019).

This is a BODY-TEXT rewrite on the last, fully rendered method lines, reached
through a sibling choke of the r30/r40/r41 body-text passes.  It never inserts
a cast, never touches a return-literal emitter, and declines byte-for-byte
when its proof is incomplete, so r19--r41 recoveries stay identical.

The decision mirrors ``validation_reports/r42_scout/candidate_B/rule.py``
exactly: the only decision keys are ``body_sig``, ``int_context_use``,
``fresh`` and ``native_imm_matches``.  All four must be true.  No VA, MI,
method/owner name, source text, sample constant, majority, candidate order or
body text outside THIS method is available to the decision.

Two conservative own-body refinements sit in the candidate/rewrite stage, not
in ``decide`` (they narrow ``body_sig``'s usable set, they are not new keys):

  * a name with any direct boolean use in its own body (``!X``, ``X &&``/
    ``X ||``, a bare ``if (X)`` head, ``X = true/false``, or ``bool Y = X``)
    is NOT retyped -- it still needs a real bool home and retyping would
    introduce CS0029 / CS0021 and change a byte-identical control;
  * a bool declaration whose initializer is a boolean value (``true``,
    ``false``, or a bare identifier) is NOT retyped -- the scout's pinned
    controls ``bool flag1 = isHeaderValue;``, ``bool flag2 = false;`` and
    ``bool flag7 = flag2;`` all decline here.  An integer literal or an
    arithmetic/conditional integer expression keeps its exact text.

Both refinements are needed for the scout's own control set: mi40779's
``flag2 = 2;`` rows have a bool-literal initializer and direct bool uses, so
they stay byte-identical even though their census row is marked FIRE.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.text import mask_spans as _mask_spans

# Exact decision-input key set (candidate_B/rule.py contract).
ALLOWED_KEYS = frozenset(("body_sig", "int_context_use", "fresh",
                          "native_imm_matches"))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "sample_constant",
    "majority", "candidate_order", "literal_value_identity", "file_name",
    "tree_name", "body_text_outside_this_body",
))

# Own-body recognizers.  A declaration is `bool X = ...` or `bool X;`; a fire
# row is a whole-statement `X = L;` / `bool X = L;` with a bare decimal L, or a
# conditional arm `X = ... ? L : ...` (the scout's two shapes).  L outside
# {0,1} is a language fact (0/1 are legal bool literals), never a sample value.
_BOOL_DECL = re.compile(r'\bbool\s+([A-Za-z_]\w*)\s*(?:=|;)')
_ASSIGN_NEG = re.compile(r'^\s*(?:bool\s+)?([A-Za-z_]\w*)\s*=\s*(-?\d+)\s*;\s*$')
_ASSIGN_LHS = re.compile(r'^\s*(?:bool\s+)?([A-Za-z_]\w*)\s*=')
_TERN = re.compile(r'\?\s*(-?\d+)\s*:')
# The raw declaration line, split so only the `bool` token is replaced.
_DECL_RAW = re.compile(r'^(\s*)bool\s+([A-Za-z_]\w*)(\s*(?:=|;))([\s\S]*)$')
# The census's own integer-consumption recognizer: the NAME followed by an
# arithmetic/bitwise/comparison operator (left operand).  Kept deliberately
# asymmetric so the 41 scout declines and 5 fire rows reproduce exactly.
_INT_OPERATORS = r'\+|-|\*|/|%|<<|>>|&|\||\^|>|<|==|!=|>=|<='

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
    return bool(facts["body_sig"] and facts["int_context_use"]
                and facts["fresh"] and facts["native_imm_matches"])


def _masked(line):
    """Length-preserving literal/comment mask for recognizer scanning."""
    try:
        return _mask_spans(str(line), False)[0]
    except Exception:
        return str(line)


def _code_line(s):
    st = s.strip()
    return bool(st) and not st.startswith(('//', '/*', '*', '*/'))


def body_facts(lines):
    """`(bool_names, int_names, candidates)` from ONE rendered body only.

    `bool_names` are the names declared `bool` in this body (the own-body
    authority).  `int_names` are those with integer-consumption evidence in
    this body.  `candidates` is `(index, name, literal)` for every bare-integer
    assignment to a bool-declared name with L outside {0,1}; the index
    addresses the original (unmasked) line.  This mirrors
    ``candidate_B/census.py:classify_body`` exactly.
    """
    names = set()
    for raw in lines:
        s = str(raw)
        if 'bool' not in s or not _code_line(s):
            continue
        for m in _BOOL_DECL.finditer(_masked(s)):
            names.add(m.group(1))
    # One compiled recognizer per name (not per name per line): a large body
    # can carry tens of thousands of lines, and this pass runs on every method.
    int_rx = {n: re.compile(r'\b' + re.escape(n) + r'\s*(?:' +
                            _INT_OPERATORS + r')') for n in names}
    uses = set()
    for raw in lines:
        s = str(raw)
        if not _code_line(s):
            continue
        for name, rx in int_rx.items():
            if name in s and rx.search(s):
                uses.add(name)
    out = []
    for i, raw in enumerate(lines):
        s = str(raw)
        if not _code_line(s):
            continue
        m = _ASSIGN_NEG.match(s)
        if m:
            name, lit = m.group(1), int(m.group(2))
        else:
            ma = _ASSIGN_LHS.match(s)
            mt = _TERN.search(s)
            if ma and mt and ma.group(1) in names:
                name, lit = ma.group(1), int(mt.group(1))
            else:
                continue
        if name in names and lit not in (0, 1):
            out.append((i, name, lit))
    return names, uses, out


def direct_bool_uses(lines, names):
    """Names consumed as a BOOLEAN value in their own body (refinement 1)."""
    # Compile each recognizer once; the substring prefilter skips the masked
    # scan and all five regexes on lines that cannot mention the name.
    rx = {}
    for name in names:
        nm = re.escape(name)
        rx[name] = tuple(re.compile(p) for p in (
            r'!' + nm + r'\b',
            r'\b' + nm + r'\s*(?:&&|\|\|)',
            r'^\s*(?:if|while)\s*\(\s*' + nm + r'\s*\)',
            r'\b' + nm + r'\s*=\s*(?:true|false)\s*;',
            r'\bbool\s+[A-Za-z_]\w*\s*=\s*' + nm + r'\s*;'))
    bad = set()
    for raw in lines:
        s = str(raw)
        if not _code_line(s):
            continue
        mentions = [n for n in names if n in s]
        if not mentions:
            continue
        mk = _masked(s)
        for name in mentions:
            pats = rx[name]
            if (pats[0].search(mk) or pats[1].search(mk) or
                    pats[2].match(mk) or pats[3].search(mk) or
                    pats[4].search(mk)):
                bad.add(name)
    return bad


def bool_declarations(lines, names):
    """`name -> (index, new_line)` for retypable own-body declarations.

    Declines ambiguous (duplicate) declarations and any initializer that is a
    boolean value (refinement 2).  The replacement changes ONLY the `bool`
    token; indentation, name, separator, RHS and trailing comment are kept
    byte-for-byte.
    """
    found = {}
    for i, raw in enumerate(lines):
        s = str(raw)
        if 'bool' not in s or not _code_line(s):
            continue
        m = _DECL_RAW.match(_masked(s))
        if m is None or m.group(2) not in names:
            continue
        found.setdefault(m.group(2), []).append((i, s, m))
    out = {}
    for name, hits in found.items():
        if len(hits) != 1:
            continue
        i, s, dm = hits[0]
        # dm was matched on the MASKED line; use its span on the RAW line (the
        # mask is length-preserving) so only the type token is touched.
        raw_m = _DECL_RAW.match(s)
        if raw_m is None or raw_m.group(2) != name:
            continue
        rhs = raw_m.group(4).split(';', 1)[0].strip()
        # A bare boolean value initializer cannot become an int initializer.
        # The trailing `;` is NOT part of the initializer; without stripping
        # it a `bool flag = false;` declaration would slip through as an
        # `int flag = false;` (CS0029).
        if rhs in ('true', 'false') or re.fullmatch(r'[A-Za-z_]\w*', rhs):
            continue
        out[name] = (i, raw_m.group(1) + 'int ' + raw_m.group(2) +
                     raw_m.group(3) + raw_m.group(4))
    return out


def imm_of(ins):
    """Structured iced-x86 immediate, 32-bit masked (scout facts_common)."""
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
    for ins in insns or ():
        v = imm_of(ins)
        if v is not None:
            imms.add(v & 0xFFFFFFFF)
    return dict(native_immediates32=imms, nins=len(insns or ()))


def rewrite_bool_as_int(decompiler, m, body):
    """Retype every proved bool local in the final rendered body.

    `decompiler` supplies the same Il2Cpp instance and the exact extent decoded
    for `m`; nothing else about the method (VA, owner, name, MI, fixture) is
    read.  The input list is never mutated: a decline returns the ORIGINAL
    object, a fire returns a new list differing only in the `bool` -> `int`
    token of the proved declaration lines.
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
    names, int_names, cands = body_facts(out)
    if not names or not cands:
        return body
    nf = native_facts(insns)
    bad_bool = direct_bool_uses(out, names)
    decls = bool_declarations(out, names)
    changed = 0
    for _idx, name, lit in cands:
        if name not in int_names or name in bad_bool or name not in decls:
            continue
        facts = dict(body_sig=True, int_context_use=True, fresh=True,
                     native_imm_matches=(lit & 0xFFFFFFFF) in
                     nf['native_immediates32'])
        if not decide(facts):
            continue
        d_idx, new_line = decls[name]
        if str(out[d_idx]) == new_line:
            continue
        out[d_idx] = new_line
        changed += 1
    return out if changed else body
