"""r48-U: byte/ushort narrow home holding a uint-range plain decimal.

A rendered line `ushort num4 = 4294967295;` has no implicit uint -> ushort
constant conversion (CS0266/CS0031).  The native extent materializes the 32-bit
pattern and truncates it into the 8/16-bit home, so the value-faithful spelling
is `unchecked((ushort)4294967295u)`; only that literal token is re-spelled.

This is a BODY-TEXT re-spell on the last, fully rendered method lines at the
same final-render choke as r30/r40/r41/r42/r43/r45/r46.  It is disjoint from
r40 (char), r41 (int), r42-A (unsigned negative hex) and every comparison /
return / cast / bool / float family.

Decision inputs: this body's own declaration homes and RHS tokens, plus this
MethodDef's own decoded extent (32-bit immediates and the presence of a native
`imul`).  The FNV offset-basis accumulator family carries a 32-bit immediate
too, but its `imul` proves the value needs WIDENING, not narrowing, so the whole
body declines byte-for-byte (the r40/r41 decline discipline).  No VA, MethodDef
row, method/owner/field name, sample constant, majority, candidate order, source
text, tree identity or unrelated raw byte reaches a decision; those are witness
identifiers only.

The recognizer and the gate mirror `validation_reports/r48_scout/
candidate_ushort_narrow/rule.py` verbatim.  `decide` uses the same exact-key
contract as every sibling rule: any missing or forbidden fact key is a hard
error, and all five facts must hold.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from collections import defaultdict

# Exact decision-input key set.  Four body/native facts plus the freshness fact.
ALLOWED_KEYS = frozenset((
    "narrow_home",             # this body's own declaration is byte/ushort/...
    "out_of_range_decimal",    # RHS is a plain decimal above the home's max
    "native_imm_matches",      # V is a 32-bit immediate of THIS decoded extent
    "no_native_imul32",        # this extent has no `imul` (FNV widening family)
    "fresh",                   # one decision per freshly lifted MethodDef
))
FORBIDDEN = frozenset((
    "source_text", "va", "mi", "method_name", "owner_name", "field_name",
    "sample_constant", "majority", "candidate_order", "tree_name", "file_name",
    "unrelated_raw_bytes", "body_text_outside_this_line",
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
_ASSIGN = re.compile(r"^\s*(" + _NAME + r")\s*=\s*([^;]+?)\s*;\s*(?://.*)?$")
_INT = re.compile(r"^(\d+)$")   # plain unsigned decimal only: no sign/hex/suffix
_LIMIT = {"byte": 255, "sbyte": 127, "short": 32767, "ushort": 65535,
          "char": 65535}

# iced-x86 immediate operand kinds -- same set as the scout's rule.py, built
# through getattr so an older iced-x86 cannot break import.
_IMM_KINDS = frozenset(
    getattr(OpKind, k) for k in (
        "IMMEDIATE8", "IMMEDIATE8_2ND", "IMMEDIATE16", "IMMEDIATE32",
        "IMMEDIATE32TO64", "IMMEDIATE64", "IMMEDIATE8TO16",
        "IMMEDIATE8TO32", "IMMEDIATE8TO64")
    if hasattr(OpKind, k)) if HAVE_ICED else frozenset()


def decide(facts):
    """Exact-key-checked conjunction of the five decision facts."""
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


def classify(body):
    """(fires, declines) from own body tokens only (scout mirror).

    Each fire carries `line`, `name`, `type`, `v`, `text`.  The native-immediate
    and `imul` proofs are applied separately by the rewrite entry point.
    """
    homes = homes_of(body)
    fires, declines = [], []
    for li, raw in enumerate(body):
        s = str(raw)
        m = _DECL.match(s.strip())
        info = None
        if m and m.group(1) in _LIMIT and m.group(3) == "=":
            rhs = m.group(4).strip()
            # A declaration-form RHS carries exactly one trailing ';'.  Strip
            # that one character so `ushort num4 = V;` reaches the same _INT
            # gate as the whole-statement `num4 = V;` shape.
            if rhs.endswith(";"):
                rhs = rhs[:-1].strip()
            info = (m.group(2), m.group(1), rhs, li)
        else:
            ma = _ASSIGN.match(s)
            if ma and ma.group(1) in homes and homes[ma.group(1)] in _LIMIT:
                info = (ma.group(1), homes[ma.group(1)], ma.group(2).strip(), li)
        if not info:
            continue
        name, ty, rhs, line = info
        mi = _INT.match(rhs)
        if not mi:
            continue
        v = int(mi.group(1))
        if v > _LIMIT[ty]:
            fires.append(dict(line=line, name=name, type=ty, v=v,
                              text=s.strip()))
        else:
            declines.append(dict(line=line, reason="in_range", text=s.strip()))
    return fires, declines


def native_imms32(insns):
    """(32-bit immediate set, native `imul` present) for THIS decoded extent.

    Mirrors the scout's `native_imms32`: only this method's decoded instructions
    are read, never VAs, sample constants, other methods' bytes or file text.
    """
    out = set()
    imul = False
    if not HAVE_ICED:
        return out, imul
    for ins in insns or ():
        try:
            t = str(ins).lower()
            if t.startswith("imul ") or " imul " in t:
                imul = True
            for k in range(ins.op_count):
                if ins.op_kind(k) in _IMM_KINDS:
                    out.add(int(ins.immediate(k)) & 0xFFFFFFFF)
        except Exception:
            pass
    return out, imul


def spelling(ty, v):
    """The value-faithful unchecked narrowing cast of the 32-bit pattern."""
    return "unchecked((%s)%du)" % (ty, v)


def rewrite_narrow_uint_literals(decompiler, m, body):
    """Re-spell only the proved narrow-home literal lines; decline byte-for-byte.

    `decompiler` supplies the exact extent decoded for `m` through the shared
    `_r30_extent` choke; nothing else about the method (VA, owner, name, MI,
    fixture) is read.  The input list is never mutated: a decline returns the
    original object; a fire returns a new list differing only in the literal
    token of the proved lines.
    """
    out = list(body)
    if not HAVE_ICED or not out or m is None:
        return body
    extent = getattr(decompiler, "_r30_extent", None)
    if not extent or extent[0] is not m:
        return body
    insns = extent[1]
    if not insns:
        return body
    fires, _declines = classify(out)
    if not fires:
        return body
    imms, imul = native_imms32(insns)
    if imul:
        # FNV wide accumulator: the value needs uint WIDENING, not narrowing.
        return body
    changed = 0
    for f in fires:
        facts = dict(
            narrow_home=True,                 # classify only fires on a narrow home
            out_of_range_decimal=True,        # _INT matched and v > limit
            native_imm_matches=((f["v"] & 0xFFFFFFFF) in imms),
            no_native_imul32=not imul,
            fresh=True,
        )
        if not decide(facts):
            continue
        old = str(out[f["line"]])
        needle = "= %d;" % f["v"]
        if needle not in old:
            continue
        new = old.replace(needle, "= %s;" % spelling(f["type"], f["v"]), 1)
        if new != old:
            out[f["line"]] = new
            changed += 1
    return out if changed else body
