"""r46-A: IEEE-754 binary32 bit-pattern decimal in a float home -> shortest float.

A native store can write the *bit pattern* of a float into a four-byte slot, but
the rendered assignment reads `NAME = 1065353216;` on a `float` home.  That
decimal is a legal `int -> float` conversion whose value is ~1.065e9, not the
intended 1.0f: the code compiles but is value-wrong (proved as a hard CS0020
under a C# const-expression value assertion in the scout's Roslyn transcript).
The correct spelling is the shortest round-trip float32 literal (`1.0f` for
bits 0x3F800000).  r46-A's recognizer is whole-statement-assignment based;
r47-D adds exactly ONE declaration-form shape on this same choke: for a
`float NAME = V;` line, strip exactly one trailing `;` from the RHS before the
same _INT / five-fact / native-immediate gates.  Only that declaration's RHS
token is re-spelled; r46-A's assignment rule is not widened.

This is a BODY-TEXT re-spell on the last, fully rendered method lines at the
same final-render choke as r30/r40/r41/r42/r43/r45.  It is NOT a return-shape,
zero-comparison, char/int/uint/enum or bool/object-bool emitter, and it never
retypes a home: all of those prior recoveries stay byte-identical.

The decision mirrors `validation_reports/r46_scout/candidate_A/census.py`
(`homes_of`, `_DECL`, `_ASSIGN`, `_INT`, `float_bits`, `classify`) verbatim for
the body half, plus the native-immediate PROOF from the scout's
`verify_common.native_imms`: the bit pattern V must be an immediate of THIS
MethodDef's own decoded extent.  Allowed inputs are only this body's own
declaration homes / assignment RHS and this method's own decoded bytes.  No VA,
MethodDef row, method/owner/field name, sample constant, majority, candidate
order, source text, tree identity, MI row or unrelated raw byte is available to
the decision; those appear only as witness identifiers.

Decline gates (the scout's exact reasons):
  * `float NAME = 0/1;` / `NAME = 0/1;` is an EXACT implicit conversion -- decline.
  * RHS not a plain unsigned decimal (hex, sign or `f`/`u`/`L` suffix) -- decline.
  * home not proved `float` from this body's own single-typed declaration -- decline.
  * V not a short, finite, positive binary32 bit pattern whose shortest
    round-trip spelling (fixed-point tie-break) is <= 12 chars and re-packs to
    the same bits -- decline.
  * V not among this method's own decoded immediate values -- decline.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from collections import defaultdict

# Exact decision-input key set.  The body gates are emitted by `classify`; the
# native gate is added from this MethodDef's own decoded extent.
ALLOWED_KEYS = frozenset((
    "own_float_home",           # this body's own declaration is `float NAME`
    "plain_decimal_rhs",        # RHS matched _INT (no sign / hex / suffix)
    "not_zero_or_one",          # V not in (0, 1): those are exact int->float
    "short_finite_float_bits",  # float_bits(V) succeeded
    "native_imm_matches",       # V is an immediate of THIS decoded extent
))
FORBIDDEN = frozenset((
    "source_text", "va", "sample_constant", "majority", "candidate_order",
    "owner_identity", "method_name", "field_name", "mi_row",
    "unrelated_raw_bytes", "literal_value_identity", "file_name", "tree_name",
    "body_text_outside_this_line",
))

# Own-body recognizers -- copied verbatim from the scout's census.py.
_NAME = r"[A-Za-z_]\w*"
_MODS = r"(?:(?:internal|public|private|protected|static|readonly|unsafe|volatile|new|extern)\s+)*"
_CTRL = frozenset(("return if else while for foreach switch case default throw goto "
                   "break continue new using lock try catch finally do yield base this "
                   "sizeof typeof checked unchecked in out ref is as true false null var "
                   "const stackalloc await").split())
_DECL = re.compile(r"^\s*" + _MODS + r"(" + _NAME + r")\s+(" + _NAME + r")\s*(=|;|\)|\[)(.*)$")
_ASSIGN = re.compile(r"^\s*(" + _NAME + r")\s*=\s*([^;]+?)\s*;\s*(?://.*)?$")
_INT = re.compile(r"^(\d+)$")   # plain unsigned decimal only: no sign, hex or suffix

# iced-x86 immediate operand kinds -- same set as the scout's common.py /
# verify_common.py, built through getattr so an older iced-x86 cannot break
# import.
_IMM_KINDS = frozenset(
    getattr(OpKind, k) for k in (
        'IMMEDIATE8', 'IMMEDIATE8_2ND', 'IMMEDIATE16', 'IMMEDIATE32',
        'IMMEDIATE32TO64', 'IMMEDIATE64', 'IMMEDIATE8TO16',
        'IMMEDIATE8TO32', 'IMMEDIATE8TO64')
    if hasattr(OpKind, k)) if HAVE_ICED else frozenset()


def decide(facts):
    """The scout's rule, verbatim in spirit: bool, exact-key-checked."""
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


def float_bits(v):
    """Shortest round-trip float32 literal whose bits are v, or None."""
    if not (0 <= v <= 0xFFFFFFFF):
        return None
    f = struct.unpack("<f", struct.pack("<I", v))[0]
    if not math.isfinite(f) or f <= 0.0:
        return None
    # shortest round-trip spelling, fixed-point tie-break (C# 'f' suffix)
    s = repr(f)
    if "." not in s and "e" not in s and "E" not in s:
        s += ".0"
    s = s + "f"
    if len(s) > 12:
        return None
    if struct.unpack("<I", struct.pack("<f", float(s[:-1])))[0] != v:
        return None
    return s


def classify(body):
    """Return (fires, declines) from own body tokens only (scout mirror).

    Each fire is a dict with `line`, `text`, `name`, `v`, `hex`, `new_rhs`; no
    forbidden input is read.  The native-immediate proof is applied separately
    by `rewrite_float_bit_pattern_literals`.
    """
    homes = homes_of(body)
    fires, declines = [], []
    for li, raw in enumerate(body):
        s = str(raw).strip()
        info = None
        m = _DECL.match(s)
        if m and m.group(1) == "float" and m.group(3) == "=":
            decl_rhs = m.group(4).strip()
            # r47-D: a declaration-form RHS carries exactly one trailing ';'
            # that r46-A's _INT rejects.  Strip only that one ';' so a
            # `float NAME = V;` reaches the SAME _INT / five-fact / native
            # gates.  The ASSIGN branch below is untouched (it already
            # excludes ';'), so r46-A's whole-statement rule is not widened.
            if decl_rhs.endswith(";"):
                decl_rhs = decl_rhs[:-1].strip()
            info = (m.group(2), decl_rhs)
        else:
            m = _ASSIGN.match(s)
            if m and m.group(1) in homes and homes[m.group(1)] == "float":
                info = (m.group(1), m.group(2).strip())
        if not info:
            continue
        name, rhs = info
        mi = _INT.match(rhs)
        if not mi:
            continue
        v = int(mi.group(1))
        if v in (0, 1):
            declines.append(dict(line=li, text=s, v=v,
                                 reason="zero_or_one_int_is_exact"))
            continue
        sfx = float_bits(v)
        if sfx is None:
            declines.append(dict(line=li, text=s, v=v,
                                 reason="not_short_finite_float_bits"))
            continue
        fires.append(dict(line=li, text=s, name=name, v=v, hex=hex(v),
                          new_rhs=sfx))
    return fires, declines


def native_immediates(insns):
    """Immediate values of THIS MethodDef's own decoded extent (32-bit masked).

    Mirrors `verify_common.native_imms` / `common.native_facts`: only this
    method's decoded instructions are read, never VAs, sample constants, other
    methods' bytes or any file/tree text.
    """
    out = set()
    if not HAVE_ICED:
        return out
    for ins in insns or ():
        try:
            for k in range(ins.op_count):
                if ins.op_kind(k) in _IMM_KINDS:
                    out.add(int(ins.immediate(k)) & 0xFFFFFFFF)
        except Exception:
            pass
    return out


def rewrite_float_bit_pattern_literals(decompiler, m, body):
    """Re-spell only the proved float bit-pattern lines; decline byte-for-byte.

    `decompiler` supplies the exact extent decoded for `m` (via the shared
    `_r30_extent` choke); nothing else about the method (VA, owner, name, MI,
    fixture) is read.  The input list is never mutated: a decline returns the
    original object, a fire returns a new list differing only in the RHS token
    of the proved lines.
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
    native = native_immediates(insns)
    if not native:
        return body
    fires, _declines = classify(out)
    if not fires:
        return body
    changed = 0
    for f in fires:
        li, v, sfx = f["line"], f["v"], f["new_rhs"]
        facts = dict(
            own_float_home=True,            # classify only fires on a float home
            plain_decimal_rhs=True,         # _INT matched
            not_zero_or_one=(v not in (0, 1)),
            short_finite_float_bits=(sfx is not None),
            native_imm_matches=(v in native),
        )
        if not decide(facts):
            continue
        old = str(out[li])
        needle = "= %d;" % v
        if needle not in old:
            continue
        out[li] = old.replace(needle, "= %s;" % sfx, 1)
        changed += 1
    return out if changed else body
