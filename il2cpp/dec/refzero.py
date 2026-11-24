"""r30-t1: non-leaf zero-RAX epilogue return in a reference-returning method.

A method whose OWN metadata return is a closed, non-byref reference type,
whose OWN decoded native extent holds exactly ONE byte-exact

    zero-to-RAX (xor/sub/mov imm0) ; RAX-safe epilogue ; 1-byte RET

site, whose extent is LONGER than r21's exact two-instruction stub, and whose
OWN final lifted body has exactly one bare `return 0;` and no other bare
integer return, prints that zero as C# `return null;`.  Win64 returns a
reference as a raw pointer in RAX, so the decoded zero is `null`; today's
`return 0;` is a hard CS0029 (string/class/array) or a boxed-int semantic
error (`object`).

This is a BODY-TEXT rewrite on the fully rendered method body.  It is NOT a
new return-literal emitter and deliberately does not touch `leafreturns.py`:
r19--r29 recoveries stay AST-identical and their pins byte-identical.  The
r21 complement gate (G3, extent length > 2) keeps every r21 fire row out.

The decision function `decide(facts)` is a verbatim mirror of the proven scout
rule (`validation_reports/r30_scout/rule.py`).  Its inputs are restricted to
the exact 14 ALLOWED_KEYS: this MethodDef's own return metadata, its own
decoded bytes and its own final body.  No VA, owner, name, source text, sample
constant, majority, candidate order, owner identity, fixture or MethodDef
index is available.  Every decline path returns (False, None), i.e. today's
output byte-for-byte.
"""
from il2cpp.prelude import *  # noqa: F401,F403

import re

# Exact decision-input key set (the scout's rule.py contract).
ALLOWED_KEYS = frozenset((
    # own return metadata
    "ret_te", "ret_closed", "ret_is_byref", "ret_reference",
    # own decoded native extent / raw bytes
    "native_shape", "site_count", "extent_len", "byte_exact",
    "no_prefix", "one_byte_ret", "site_n_tail",
    # own lifted body
    "body_zero_returns", "body_other_int_returns",
))

FORBIDDEN = frozenset((
    "va", "owner", "name", "method_name", "source", "sample_constant",
    "majority", "candidate_order", "owner_identity", "game_text",
    "fixture", "mi", "addr", "ip", "raw", "body",
))

# CLI element types whose managed value is a reference.
REFERENCE_TE = frozenset((0x0e, 0x12, 0x13, 0x14, 0x15, 0x1c, 0x1d))
SHAPE = "zero_rax_epilogue_ret"
OTHER = "other"
R21_STUB_LEN = 2

_RAX_LANES = frozenset((IReg.AL, IReg.AX, IReg.EAX, IReg.RAX)) if HAVE_ICED else frozenset()
_IMM_KINDS = frozenset((
    OpKind.IMMEDIATE8, OpKind.IMMEDIATE16, OpKind.IMMEDIATE32,
    OpKind.IMMEDIATE32TO64, OpKind.IMMEDIATE8TO64, OpKind.IMMEDIATE64,
)) if HAVE_ICED else frozenset()

# Only a BARE integer-zero return line may be respelled.  Anything with an
# expression, a comment tail, or extra whitespace inside the statement is
# left alone; the rewrite changes at most one line and nothing else.
_RET0 = re.compile(r'^\s*return\s+0(?:u|U)?\s*;\s*$')
_RET0_CORE = re.compile(r'return\s+0(?:u|U)?\s*;\s*$')
_RETINT = re.compile(r'^\s*return\s+-?\d+(?:u|U|l|L|ul|UL|lu|LU)?\s*;\s*$')


def decide(facts):
    """Return (fires, full_return_line) or (False, None) on every decline."""
    if set(facts) != ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ ALLOWED_KEYS,))

    # G1 -- own return metadata: closed, non-byref reference type.
    if not (facts["ret_reference"] and facts["ret_closed"]
            and not facts["ret_is_byref"]
            and facts["ret_te"] in REFERENCE_TE):
        return False, None

    # G2 -- one byte-exact zero-RAX epilogue return in THIS method's own
    # decoded extent.  Exactly one site (no ambiguous second exit), a RAX-safe
    # epilogue of at least one op before the RET, one-byte RET, no prefixes.
    if not (facts["native_shape"] == SHAPE and facts["site_count"] == 1
            and facts["byte_exact"] and facts["no_prefix"]
            and facts["one_byte_ret"] and facts["site_n_tail"] >= 2):
        return False, None

    # G3 -- r21 complement: the extent is NOT the exact two-instruction
    # `xor eax,eax ; ret` stub that r21 already repairs.  No r21 fire row can
    # reach this rule.
    if facts["extent_len"] <= R21_STUB_LEN:
        return False, None

    # G4 -- the body has exactly one bare zero return and no other bare
    # integer return.  No source text, sample constant, majority or owner
    # identity: the value comes from the decoded zero-to-RAX instruction.
    if len(facts["body_zero_returns"]) != 1 or facts["body_other_int_returns"]:
        return False, None

    return True, "return null;"


def zeroes_rax(ins):
    """An instruction that writes a literal zero into an RAX lane (scout mirror)."""
    if ins.mnemonic == Mnemonic.XOR and ins.op_count == 2 \
            and ins.op0_kind == OpKind.REGISTER and ins.op1_kind == OpKind.REGISTER \
            and ins.op0_register == ins.op1_register and ins.op0_register in _RAX_LANES:
        return True
    if ins.mnemonic == Mnemonic.SUB and ins.op_count == 2 \
            and ins.op0_kind == OpKind.REGISTER and ins.op1_kind == OpKind.REGISTER \
            and ins.op0_register == ins.op1_register and ins.op0_register in _RAX_LANES:
        return True
    if ins.mnemonic == Mnemonic.MOV and ins.op_count == 2 \
            and ins.op0_kind == OpKind.REGISTER and ins.op0_register in _RAX_LANES \
            and ins.op1_kind in _IMM_KINDS \
            and int(ins.immediate(1)) == 0:
        return True
    return False


def _safe_epilogue(ins):
    """Epilogue op that cannot overwrite RAX or change control flow (scout mirror)."""
    if ins.mnemonic == Mnemonic.ADD and ins.op_count == 2 \
            and ins.op0_kind == OpKind.REGISTER and ins.op0_register == IReg.RSP \
            and ins.op1_kind in _IMM_KINDS:
        return True
    if ins.mnemonic == Mnemonic.SUB and ins.op_count == 2 \
            and ins.op0_kind == OpKind.REGISTER and ins.op0_register == IReg.RSP \
            and ins.op1_kind in _IMM_KINDS:
        return True
    if ins.mnemonic == Mnemonic.POP and ins.op_count == 1 \
            and ins.op0_kind == OpKind.REGISTER and ins.op0_register not in _RAX_LANES:
        return True
    if ins.mnemonic == Mnemonic.LEA and ins.op_count == 2 \
            and ins.op0_kind == OpKind.REGISTER and ins.op0_register == IReg.RSP \
            and ins.op1_kind == OpKind.MEMORY and ins.memory_base == IReg.RSP:
        return True
    return False


def strict_zero_sites(insns):
    """Zero-to-RAX instruction followed only by RAX-safe epilogue + 1-byte RET."""
    out = []
    for i, ins in enumerate(insns):
        if not zeroes_rax(ins):
            continue
        if ins.segment_prefix != IReg.NONE or ins.has_rep_prefix or ins.has_repne_prefix:
            continue
        j = i + 1
        while j < len(insns) and j <= i + 6:
            nxt = insns[j]
            if nxt.mnemonic == Mnemonic.RET and nxt.op_count == 0 and nxt.len == 1 \
                    and nxt.segment_prefix == IReg.NONE \
                    and not nxt.has_rep_prefix and not nxt.has_repne_prefix:
                out.append(dict(index=i, ret_index=j, ip=ins.ip, ret_ip=nxt.ip,
                                rawlen=nxt.next_ip - ins.ip))
                break
            if not _safe_epilogue(nxt):
                break
            j += 1
    return out


def _site_facts(il, insns, site):
    """Byte-exact re-decode of this site's raw slice with a fresh Decoder."""
    off = il.bin.va2off(site['ip'])
    raw = bytes(il.bin.d[off:off + site['rawlen']]) if off is not None else b''
    fresh = list(Decoder(64, raw, ip=site['ip']))
    orig = insns[site['index']:site['ret_index'] + 1]
    byte_exact = (len(fresh) == len(orig)
                  and all(a.mnemonic == b.mnemonic and a.len == b.len
                          and a.op_count == b.op_count
                          and [a.op_kind(k) for k in range(a.op_count)]
                          == [b.op_kind(k) for k in range(b.op_count)]
                          for a, b in zip(fresh, orig)))
    return dict(byte_exact=bool(byte_exact),
                n_tail=site['ret_index'] - site['index'] + 1)


def native_facts(il, insns):
    """The seven native keys, from THIS method's own decoded extent only."""
    sites = strict_zero_sites(insns)
    sf = _site_facts(il, insns, sites[0]) if len(sites) == 1 else None
    return dict(
        native_shape=SHAPE if len(sites) == 1 else OTHER,
        site_count=len(sites),
        extent_len=len(insns),
        byte_exact=bool(sf and sf['byte_exact']),
        no_prefix=True if sf else False,
        one_byte_ret=True if sf else False,
        site_n_tail=sf['n_tail'] if sf else 0,
    )


def body_facts(body):
    """The two body keys, from THIS method's own final rendered lines only."""
    lines = [str(x) for x in body]
    zret = [x for x in lines if _RET0.match(x)]
    other_int = [x for x in lines if _RETINT.match(x) and not _RET0.match(x)]
    return dict(body_zero_returns=zret, body_other_int_returns=other_int)


def make_facts(il, m, insns, body):
    """All 14 decision keys, or None when the return metadata is unreadable."""
    if not 0 <= m.return_type < len(il.types):
        return None
    R = il.types[m.return_type]
    if R is None:
        return None
    te = il._type_enum(R)
    closed = il._closed_type_key(R) is not None
    byref = bool((R[1] >> 29) & 1)
    reference = bool(closed and not byref and te in REFERENCE_TE)
    facts = dict(ret_te=te, ret_closed=bool(closed), ret_is_byref=byref,
                 ret_reference=reference)
    facts.update(native_facts(il, insns))
    facts.update(body_facts(body))
    return facts


def rewrite_zero_rax_reference_return(decompiler, m, body):
    """Rewrite the one bare `return 0;` line iff this method's own facts fire.

    `decompiler` supplies the same Il2Cpp instance the lift used and the exact
    extent decoded for `m`; nothing else about the method (VA, owner, name,
    fixture or MI) is read.  The input list is never mutated: declines return
    the original object, a fire returns a new list differing in exactly one
    line.
    """
    out = list(body)
    if not HAVE_ICED or not out:
        return body
    # Cheap prefilter: with no bare zero return G4 can never fire.
    if not any(_RET0.match(str(ln)) for ln in out):
        return body
    L = getattr(decompiler, 'L', None)
    il = getattr(L, 'il', None)
    if il is None or m is None:
        return body
    extent = getattr(decompiler, '_r30_extent', None)
    if not extent or extent[0] is not m:
        return body
    try:
        facts = make_facts(il, m, extent[1], out)
        if facts is None:
            return body
        fires, line = decide(facts)
        if not fires:
            return body
        idx = [i for i, ln in enumerate(out) if _RET0.match(str(ln))]
        if len(idx) != 1:
            return body
        # Keep the line's own indentation and trailing whitespace: only the
        # `return 0;` statement is respelled (source similarity north star).
        old = str(out[idx[0]])
        out[idx[0]] = _RET0_CORE.sub(lambda _m: line, old)
        return out
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
        return body
