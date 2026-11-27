"""r46-B: a proved ``bool`` home holding an out-of-domain integer -> ``int``.

A fully rendered body can contain ``bool flag5;`` followed by ``flag5 = 63;``
(the native extent writes ``mov r9b,3Fh``), or ``bool flag1;`` with
``flag1 = 2;`` plus ``flag1 = true;``.  C# has no implicit ``int`` -> ``bool``
conversion (CS0029), so the value-faithful repair changes the DECLARED TYPE of
that local to ``int`` and translates the home's whole-RHS ``true``/``false``
assignments to ``1``/``0``.  No other line is touched.

DISJOINT from r42-B (bool home with an *integer-context use* -> int, which
keeps every literal token byte-for-byte and declines boolean-context homes),
from r43-B (0/1 -> false/true with all-Boolean uses), and from r45-A/B
(object/call -> bool, the opposite direction).  This family needs an
out-of-domain decimal literal ({0,1} are legal bool literals in C#), a single
type for the home, NO Boolean-context use of the name anywhere in its own body,
and an immediate of the same value in THIS MethodDef's own decoded extent.
The recurrence in ``validation_reports/r46_scout/candidate_B/census.py`` is
reproduced exactly -- the same ``_DECL``/``_ASSIGN``/``_INT`` recognizers, the
same ``homes_of``/``uses_of`` gates and the same decl/tf line selection -- so
the product's fire set and changed lines are the scout's 29 homes / 23
MethodDefs, not a broader heuristic.

r48-B2 adds exactly ONE declaration-form complement on this same choke: a
``bool NAME = V;`` line carries the declaration's trailing ``;`` in the
``_DECL`` RHS capture, so r46-B's whole-statement ``_INT`` rejects it.  The new
DECL branch strips exactly that one ``;`` before the unchanged out-of-domain
decimal / native-immediate facts, adds the single-declaration and
all-int-compatible-uses gates from ``validation_reports/r48_scout/candidate_bool_decl/rule.py``,
and re-spells ONLY that declaration's ``bool`` token to ``int``.  The shipped
assignment-form rule (including its ``uses_of`` gate) is untouched.

Decision inputs are ONLY this method's own rendered tokens and its own decoded
extent.  The exact key sets are below; VA, MI, owner/method/field name, source
text, sample constant, majority, candidate order, unrelated raw bytes and any
other method's body are never read.  A decline returns the ORIGINAL list.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from collections import defaultdict

# Exact decision-input key set (the r46-B census gates in rule form).
ALLOWED_KEYS = frozenset((
    "bool_home", "out_of_domain_decimal", "no_boolean_context_use",
    "fresh", "native_imm_matches",
))

# r48-B2 declaration-form key set, from the scout's candidate_bool_decl/rule.py.
# The shipped five-key `ALLOWED_KEYS` / `decide` above stay byte-identical and
# own ONLY the assignment form; this six-key set owns ONLY the new DECL branch.
_DECL_ALLOWED_KEYS = frozenset((
    "bool_home", "out_of_domain_decimal", "int_compatible_uses",
    "single_declaration", "fresh", "native_imm_matches",
))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "field_name",
    "sample_constant", "majority", "candidate_order", "literal_value_identity",
    "file_name", "tree_name", "body_text_outside_this_body", "fixture_name",
    "candidate_position", "raw_bytes_outside_own_extent",
))

# Verbatim recognizers from validation_reports/r46_scout/candidate_B/census.py.
_NAME = r"[A-Za-z_]\w*"
_MODS = r"(?:(?:internal|public|private|protected|static|readonly|unsafe|volatile|new|extern)\s+)*"
_CTRL = frozenset(("return if else while for foreach switch case default throw goto "
                   "break continue new using lock try catch finally do yield base this "
                   "sizeof typeof checked unchecked in out ref is as true false null var "
                   "const stackalloc await").split())
_DECL = re.compile(r"^\s*" + _MODS + r"(" + _NAME + r")\s+(" + _NAME + r")\s*(=|;|\)|\[)(.*)$")
_ASSIGN = re.compile(r"^\s*(" + _NAME + r")\s*=\s*([^;]+?)\s*;\s*(?://.*)?$")
# Plain decimal only: 0x3E and 3E/2U/3f suffixes are decline shapes.
_INT = re.compile(r"^(\d+)$")
_FALSE_TRUE = re.compile(r"=\s*(true|false)\s*;")
# r48-B2: the exact declaration shape `bool NAME = V;` (the scout's strict
# BOOL_DECL_LIT).  The RHS capture INCLUDES the single statement terminator;
# the new branch strips exactly that one ';' before the unchanged `_INT` gate.
# A modifier-prefixed line, a second statement, a comment, a hex or a suffixed
# literal cannot match, so the shipped assignment form is not widened.
_BOOL_DECL_RHS = re.compile(r"^\s*bool\s+(" + _NAME + r")\s*=\s*(\d+\s*;\s*)$")

# iced-x86 immediate operand kinds, exactly the scout's facts_common set.
_IMM_KINDS = frozenset(
    getattr(OpKind, k) for k in (
        'IMMEDIATE8', 'IMMEDIATE8_2ND', 'IMMEDIATE16', 'IMMEDIATE32',
        'IMMEDIATE32TO64', 'IMMEDIATE64', 'IMMEDIATE8TO16',
        'IMMEDIATE8TO32', 'IMMEDIATE8TO64')
    if hasattr(OpKind, k)) if HAVE_ICED else frozenset()


def decide(facts):
    """The r46-B gate: an exact five-key AND, never a heuristic score."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ ALLOWED_KEYS,))
    return all(bool(facts[k]) for k in ALLOWED_KEYS)


def homes_of(body):
    """`name -> unique declaration type` from ONE body (ambiguous declines)."""
    h = defaultdict(set)
    for raw in body:
        m = _DECL.match(str(raw).strip())
        if m and m.group(1) not in _CTRL:
            h[m.group(2)].add(m.group(1))
    return {k: next(iter(v)) for k, v in h.items() if len(v) == 1}


def uses_of(body, name):
    """Boolean-context uses of `name` in ONE body (the decline gate).

    Exactly census.py:uses_of: a bare condition head, a `!NAME` token, or a
    `NAME ?`/`NAME &&`/`NAME ||` short-circuit/ternary use.  ANY hit declines
    the whole home: sur mi40779 @ 0x181888560 is the recorded pin.
    """
    pat = re.compile(r"(?<![\w.])" + re.escape(name) + r"(?![\w])")
    uses = []
    for li, raw in enumerate(body):
        s = str(raw).strip()
        if re.match(r"^(if|while|else if|do)\s*\(", s) and ")" in s:
            cond = s[s.index("(") + 1:s.rindex(")")]
            if pat.search(cond):
                uses.append((li, "condition"))
        if re.search(r"(?<![!\w])!\s*" + re.escape(name) + r"(?![\w(])", s):
            uses.append((li, "bang"))
        if pat.search(s) and re.search(re.escape(name) + r"\s*(?:&&|\|\||\?)", s):
            uses.append((li, "shortcircuit_or_ternary"))
    return uses


# ---------------------------------------------------------------------------
# r48-B2: declaration-form complement (candidate_bool_decl/rule.py mirror).
# These helpers own ONLY `bool NAME = V;` lines; the five-key `decide`,
# `uses_of` and `classify` above keep their shipped assignment-form behaviour.
# ---------------------------------------------------------------------------

def decide_declaration(facts):
    """The r48-B2 six-key AND; exact-key-checked like the shipped `decide`."""
    if set(facts) != _DECL_ALLOWED_KEYS:
        raise ValueError("r48-B2 facts have forbidden/missing keys: %r" %
                         (set(facts) ^ _DECL_ALLOWED_KEYS,))
    return all(bool(facts[k]) for k in _DECL_ALLOWED_KEYS)


def _single_declaration(body, name):
    """True when `name` is declared exactly once in this body (scout gate)."""
    n = 0
    for raw in body:
        m = _DECL.match(str(raw).strip())
        if m and m.group(1) not in _CTRL and m.group(2) == name:
            n += 1
    return n == 1


def _int_compatible_uses(body, name, bool_homes):
    """True when retyping `name` -> int introduces no boolean-context CS0029.

    Mirror of candidate_bool_decl/rule.py:int_compatible_uses.  A boolean head,
    `!NAME`, a `NAME &&`/`||`/`?` short-circuit or ternary, an assignment of
    true/false to NAME, or a bool copy (`bool Y = NAME;` / `Y = NAME;` with Y a
    bool home) declines; an int-context use such as `int X = NAME;` is fine.
    """
    pat = re.compile(r"(?<![\w.])" + re.escape(name) + r"(?![\w])")
    head = re.compile(r"^\s*(?:if|while|else\s+if|do)\s*\(")
    for li, raw in enumerate(body):
        s = str(raw).strip()
        if not pat.search(s):
            continue
        if head.match(s) and ")" in s:
            cond = s[s.index("(") + 1:s.rindex(")")]
            if pat.search(cond):
                return False, (li, "boolean_head")
        if re.search(r"(?<![!\w])!\s*" + re.escape(name) + r"(?![\w(])", s):
            return False, (li, "bang")
        if re.search(re.escape(name) + r"\s*(?:&&|\|\||\?)", s):
            return False, (li, "shortcircuit_or_ternary")
        if re.search(re.escape(name) + r"\s*=\s*(?:true|false)\s*;", s):
            return False, (li, "bool_literal_assign")
        bm = re.match(r"^(?:bool\s+)?(" + _NAME + r")\s*=\s*" + re.escape(name) +
                      r"\s*;\s*$", s)
        if bm and bm.group(1) in bool_homes:
            return False, (li, "bool_copy")
    return True, None


def classify_declaration(body):
    """r48-B2 (fires, declines) from ONE body's own tokens only.

    The native-immediate proof is applied later by `rewrite_bool_int_homes`;
    this function never reads a VA, MI, name, sample value or another body.
    """
    homes = homes_of(body)
    bool_homes = {n for n, t in homes.items() if t == "bool"}
    fires, declines = [], []
    for li, raw in enumerate(body):
        s = str(raw)
        m = _BOOL_DECL_RHS.match(s)
        if m is None or m.group(1) not in bool_homes:
            continue
        name = m.group(1)
        # Strip exactly ONE trailing ';' -- the declaration terminator that
        # r46-B's `_DECL` capture keeps and its `_INT` gate rejects.
        rhs = m.group(2).strip()
        if rhs.endswith(";"):
            rhs = rhs[:-1].strip()
        im = _INT.match(rhs)
        if im is None:
            continue
        v = int(im.group(1))
        if v in (0, 1):
            declines.append(dict(line=li, reason="zero_or_one_is_legal_bool",
                                 text=s.strip()))
            continue
        if not _single_declaration(body, name):
            declines.append(dict(line=li, reason="multiple_declarations",
                                 text=s.strip(), name=name, v=v))
            continue
        ok, why = _int_compatible_uses(body, name, bool_homes)
        if not ok:
            declines.append(dict(line=li,
                                 reason=why[1] if isinstance(why, tuple) else why,
                                 text=s.strip(), name=name, v=v))
            continue
        fires.append(dict(line=li, name=name, v=v, text=s.strip()))
    return fires, declines


def classify(body):
    """The scout's census.classify, verbatim: (fires, declines) for ONE body."""
    homes = homes_of(body)
    bool_homes = {n for n, t in homes.items() if t == "bool"}
    fires, declines = [], []
    assigns = defaultdict(list)
    for li, raw in enumerate(body):
        s = str(raw).strip()
        info = None
        m = _DECL.match(s)
        if m and m.group(1) not in _CTRL and m.group(3) in ("=", ";"):
            info = (m.group(2), m.group(4).strip() if m.group(3) == "=" else None,
                    m.group(1))
        else:
            m = _ASSIGN.match(s)
            if m:
                info = (m.group(1), m.group(2).strip(), None)
        if info and info[0] in bool_homes:
            assigns[info[0]].append((li, s, info[1], info[2]))
    for name in sorted(bool_homes):
        rows = assigns.get(name, [])
        ood = [(li, s, int(mm.group(1)))
               for li, s, rhs, _ty in rows if rhs is not None
               for mm in [_INT.match(rhs)] if mm and int(mm.group(1)) not in (0, 1)]
        if not ood:
            continue
        uses = uses_of(body, name)
        if uses:
            declines.append(dict(name=name, reason="boolean_context_use",
                                 ood_lines=[r[0] for r in ood], uses=uses[:4]))
            continue
        decl_lines = [li for li, _s, rhs, ty in rows if rhs is None or ty == "bool"]
        tf_lines = [li for li, _s, rhs, _ty in rows if rhs in ("true", "false")]
        fires.append(dict(name=name, ood_lines=[r[0] for r in ood],
                          values=[r[2] for r in ood],
                          ood_texts=[r[1] for r in ood],
                          decl_lines=sorted(set(decl_lines)),
                          tf_lines=tf_lines, use_lines=uses))
    return fires, declines


def native_imms32(insns):
    """Immediate values of THIS MethodDef's own decoded extent (32-bit masked)."""
    out = set()
    for ins in insns or ():
        try:
            for k in range(ins.op_count):
                if ins.op_kind(k) in _IMM_KINDS:
                    out.add(int(ins.immediate(k)) & 0xFFFFFFFF)
        except Exception:
            pass
    return out


def rewrite_bool_int_homes(decompiler, m, body):
    """Retype every proved bool home in the final rendered body.

    `decompiler` supplies the exact extent decoded for `m` and nothing else
    about the method (no VA, MI, owner/name, fixture or source text).  The
    input list is never mutated: a decline returns the ORIGINAL object; a fire
    returns a new list differing only in the `bool` -> `int` token of the
    proved declaration lines and the whole-RHS `true`/`false` -> `1`/`0` of
    that same home.
    """
    out = list(body)
    if not HAVE_ICED or not out or m is None:
        return body
    extent = getattr(decompiler, '_r30_extent', None)
    if not extent or extent[0] is not m or not extent[1]:
        return body
    # Cheap prefilter: no bool declaration can mean no candidate.
    if not any('bool' in str(ln) for ln in out):
        return body
    fires, _declines = classify(out)
    imms = native_imms32(extent[1])
    changed = 0
    # (1) The shipped r46-B assignment-form rule, byte-for-byte unchanged.
    for f in fires:
        # Native proof: every out-of-domain value is an immediate from THIS
        # MethodDef's own decoded extent, never a sample or majority value.
        facts = dict(
            bool_home=True,
            out_of_domain_decimal=True,
            no_boolean_context_use=not f['use_lines'],
            fresh=True,
            native_imm_matches=all((v & 0xFFFFFFFF) in imms for v in f['values']),
        )
        if not decide(facts):
            continue
        for li in f['decl_lines']:
            line = str(out[li])
            if not re.search(r'\bbool\b', line):
                continue
            new = re.sub(r'\bbool\b', 'int', line, count=1)
            if new != line:
                out[li] = new
                changed += 1
        for li in f['tf_lines']:
            line = str(out[li])
            new = _FALSE_TRUE.sub(
                lambda mm: '= %s;' % ('1' if mm.group(1) == 'true' else '0'), line)
            if new != line:
                out[li] = new
                changed += 1
    # (2) r48-B2 declaration-form complement -- a disjoint DECL branch that
    # re-spells ONLY the `bool` token of a proved `bool NAME = V;` line.
    dfires, _ddeclines = classify_declaration(out)
    for f in dfires:
        facts = dict(
            bool_home=True,                 # home proved `bool` by homes_of
            out_of_domain_decimal=True,     # _INT matched, v not in (0, 1)
            int_compatible_uses=True,       # _int_compatible_uses found none
            single_declaration=True,        # exactly one declaration in body
            fresh=True,
            native_imm_matches=(f['v'] & 0xFFFFFFFF) in imms,
        )
        if not decide_declaration(facts):
            continue
        li = f['line']
        old = str(out[li])
        mm = re.match(r'^(\s*)bool\b', old)
        if mm is None:
            continue
        new = mm.group(1) + 'int' + old[mm.end():]
        if new != old:
            out[li] = new
            changed += 1
    return out if changed else body
