"""r45-A: a byte-boolean ``object`` home retypes to ``bool`` (declaration only).

A fully rendered body can contain ``object NAME = (cond ? 1 : 0);`` where the
MethodDef's OWN decoded native extent materializes a byte-wide 0/1 boolean
(``setcc r8; test r8|r32,r8|r32; jcc``) and every use of that name in THAT body
is a Boolean use (``if (NAME)``, ``if (!NAME)``, ``while``, ``bool x = NAME;``
or ``x = NAME;`` with ``x`` declared ``bool`` in the same body).  C# has no
``object`` -> ``bool`` conversion (CS0023/CS0266), but the value-faithful
repair is a TYPE RECOVERY of the home: only the declaration line becomes
``bool NAME = cond;``.  Every use line, control line and every other byte of
the body stays identical.

This is a BODY-TEXT rewrite on the last, fully rendered method lines, reached
through a new sibling choke of the r30/r40/r41/r42/r43 body-text passes.  It
is DECline-by-default with the exact six decision keys of
``validation_reports/r45_scout/candidate_A/rule.py``; all six must hold:

  object_ternary_home, all_boolean_uses, single_decl, native_byte_bool,
  no_ternary_cond, bool_condition.

Allowed inputs are only THIS body's declaration/use spellings and THIS
MethodDef's own decoded extent.  Never read: source text, VA, mi, method or
owner name, sample constants, majority, candidate order, file/tree/fixture
name, or any other method's body.  The closed ``object objN`` honesty-marker
rule is NOT evidence here -- a name/type shape alone never fires.  A declined
body returns the original list object byte-for-byte.

DISJOINT by construction from r33--r37 zero/null comparisons (no ``== 0`` /
``== null`` line is touched), r43-B ``bool X = 0/1`` literal re-spelling (that
family needs a bool home and a literal token; this one needs an object home
and a ternary), and r40--r44 literal/cast/retype families (no literal or cast
token is rewritten here).
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.text import mask_spans as _mask_spans

# Exact decision-input key set (candidate_A/rule.py contract).
ALLOWED_KEYS = frozenset((
    "object_ternary_home", "all_boolean_uses", "single_decl",
    "native_byte_bool", "no_ternary_cond", "bool_condition",
))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name",
    "sample_constant", "majority", "candidate_order",
    "literal_value_identity", "file_name", "tree_name",
    "body_text_outside_this_body", "fixture_name",
))

_NAME = r"[A-Za-z_]\w*"
DECL_OBJ = re.compile(r"^\s*object\s+(" + _NAME + r")\s*=\s*(.*?)\s*;\s*$")
DECL_BOOL = re.compile(r"^\s*bool\s+(" + _NAME + r")\s*(?:=|;)")
TERN_TRUE = re.compile(r"^\(?(.*)\?\s*1\s*:\s*0\)?$")
TERN_FALSE = re.compile(r"^\(?(.*)\?\s*0\s*:\s*1\)?$")
HEAD_TRUE = re.compile(r"^\s*(?:if|while)\s*\(\s*" + _NAME + r"\s*\)\s*$")
HEAD_NEG = re.compile(r"^\s*(?:if|while)\s*\(\s*!\s*" + _NAME + r"\s*\)\s*$")
COPY_BOOL = re.compile(r"^(?:bool\s+)?(" + _NAME + r")\s*=\s*" + _NAME + r"\s*;\s*$")
_WORD = re.compile(r"\b[A-Za-z_]\w*\b")
_BOOL_OP = re.compile(
    r"(?:==|!=|>=|<=|&&|\|\||(?<![<>=])[><](?![=>])|\b(?:true|false)\b)")

# 8-bit setcc destination -> the same register's 32-bit spelling used by test.
_REG32 = {
    "al": "eax", "bl": "ebx", "cl": "ecx", "dl": "edx",
    "sil": "esi", "dil": "edi", "spl": "esp", "bpl": "ebp",
    "r8b": "r8d", "r9b": "r9d", "r10b": "r10d", "r11b": "r11d",
    "r12b": "r12d", "r13b": "r13d", "r14b": "r14d", "r15b": "r15d",
}
_SETCC = re.compile(
    r"^set[a-z]{1,3}\s+(r8b|r9b|r10b|r11b|r12b|r13b|r14b|r15b|"
    r"al|bl|cl|dl|sil|dil|spl|bpl)\b")
_JCC = ("je ", "jne ", "jz ", "jnz ", "jbe ", "ja ", "jl ", "jg ",
        "jge ", "jle ")


def decide(facts):
    """candidate_A/rule.py's six-key AND, with forbidden keys rejected."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ ALLOWED_KEYS,))
    return all(bool(facts[k]) for k in ALLOWED_KEYS)


def parse_ternary(rhs):
    """Return ('true'|'false', condition_text) for an exact 1/0 boolean ternary."""
    s = rhs.strip()
    m = TERN_TRUE.match(s)
    if m:
        cond = m.group(1).strip()
        if cond and "?" not in cond and ":" not in cond:
            return "true", cond
    m = TERN_FALSE.match(s)
    if m:
        cond = m.group(1).strip()
        if cond and "?" not in cond and ":" not in cond:
            return "false", cond
    return None, None


def bool_condition(cond, bool_home_names=()):
    """The condition is Boolean by its own syntax or an own-body bool home."""
    s = cond.strip()
    while s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    if s.startswith("!"):
        return True
    if _BOOL_OP.search(s):
        return True
    return s in bool_home_names


def native_byte_bool(insns):
    """Own-extent evidence: setcc r8; a zero test of that register; a jcc.

    Transcribed from candidate_A/rule.py: a byte-wide setcc materialized into
    a return register WITHOUT a zero test and a consumed condition is not
    accepted.  Only THIS MethodDef's decoded extent is read.
    """
    ins = list(insns or ())
    for i, x in enumerate(ins):
        m = _SETCC.match(str(x).strip().lower())
        if m is None:
            continue
        r8, r32 = m.group(1), _REG32[m.group(1)]
        test_rx = re.compile(r"^test\s+(?:%s|%s)\s*,\s*(?:%s|%s)\s*$" %
                             (r8, r32, r8, r32))
        for y in ins[i + 1:i + 4]:
            if test_rx.match(str(y).strip().lower()):
                for z in ins[i + 1:i + 5]:
                    if str(z).strip().lower().startswith(_JCC):
                        return True
    return False


def _masked_lines(lines):
    """Length-preserving literal/comment mask; block-comment state carried."""
    out, in_block = [], False
    for raw in lines:
        mk, in_block = _mask_spans(str(raw), in_block)
        out.append(mk)
    return out


def body_facts(lines):
    """Scan ONE rendered body; return every object-ternary home with facts.

    Only single-declaration object homes are returned.  A use is accepted only
    when the whole line is a Boolean head or a copy into an own-body ``bool``
    home; any other line containing the name (including a masked literal or
    comment) declines that home.  At least one accepted use is required.
    """
    raw = [str(x) for x in lines]
    masked = _masked_lines(raw)
    bool_homes, decls = set(), {}
    for i, mk in enumerate(masked):
        s = mk.strip()
        if "bool" in s:
            mb = DECL_BOOL.match(s)
            if mb is not None:
                bool_homes.add(mb.group(1))
        if "object" in s:
            mo = DECL_OBJ.match(s)
            if mo is not None:
                decls.setdefault(mo.group(1), []).append((i, s, mo.group(2)))
    names = {n for n, ds in decls.items() if len(ds) == 1}
    if not names:
        return []
    bad = dict.fromkeys(names, False)
    uses = dict.fromkeys(names, 0)
    for i, mk in enumerate(masked):
        hit = set(_WORD.findall(mk)) & names
        if not hit:
            continue
        for n in hit:
            if mk.strip() == decls[n][0][1]:
                continue
            # A literal/comment on a line naming the home is never evidence.
            if raw[i].strip() != mk.strip():
                bad[n] = True
                continue
            s = mk.strip()
            if HEAD_TRUE.match(s) or HEAD_NEG.match(s):
                uses[n] += 1
                continue
            cm = COPY_BOOL.match(s)
            if cm is not None and cm.group(1) in bool_homes:
                uses[n] += 1
                continue
            bad[n] = True
    out = []
    for n in sorted(names):
        index, s, rhs = decls[n][0]
        polarity, cond = parse_ternary(rhs)
        # `cond ? 0 : 1` would need an inverted condition; this family proves
        # only the `? 1 : 0` spelling, so it declines the other polarity.
        if polarity != "true" or not cond:
            continue
        facts = dict(
            object_ternary_home=True,
            all_boolean_uses=(not bad[n] and uses[n] > 0),
            single_decl=True,
            native_byte_bool=False,
            no_ternary_cond=("?" not in cond and ":" not in cond),
            bool_condition=bool_condition(cond, bool_homes),
        )
        out.append(dict(index=index, name=n, cond=cond, decl_line=s,
                        expected_line="bool %s = %s;" % (n, cond),
                        facts=facts))
    return out


def rewrite_object_boolean_homes(decompiler, m, body):
    """Retype only proved object byte-bool declarations; decline unchanged.

    `decompiler` supplies THIS fixture's Il2Cpp and the exact extent decoded
    for `m`; nothing else about the method (VA, owner, name, MI, fixture) is
    read.  The input list is never mutated: a decline returns the ORIGINAL
    object, a fire returns a new list differing only in the declaration line.
    """
    out = list(body)
    if not HAVE_ICED or not out or m is None:
        return body
    extent = getattr(decompiler, "_r30_extent", None)
    if not extent or extent[0] is not m or not extent[1]:
        return body
    # Cheap prefilter: the overwhelmingly common body has no object ternary.
    if not any("object" in str(x) and "?" in str(x) for x in out):
        return body
    cands = body_facts(out)
    if not cands:
        return body
    native = native_byte_bool(extent[1])
    if not native:
        return body
    changed = 0
    for c in cands:
        facts = dict(c["facts"], native_byte_bool=native)
        if not decide(facts):
            continue
        # Rebuild the declaration from its own raw bytes: leading indentation
        # and any trailing whitespace are preserved; no use line is touched.
        raw = str(out[c["index"]])
        lead = len(raw) - len(raw.lstrip())
        semi = raw.rfind(";")
        if semi < lead:
            continue
        new = raw[:lead] + c["expected_line"] + raw[semi + 1:]
        if new == raw:
            continue
        out[c["index"]] = new
        changed += 1
    return out if changed else body
