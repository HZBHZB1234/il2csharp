"""Call-site lifting: Win64 argument registers, shared bodies, helper seams.

Two conventions this module owns are easy to mistake for cosmetics:

`_` is the *lost-value* marker, not a name and not a discard. It means
"this argument position exists -- the callee consumes it -- but the
expression the caller wrote could not be recovered" (the packed-SIMD lane
extraction behind the interface dispatchers is the standard cause). Every
trim/flatten path compares against `_`, and `_render_args` is the single
place that spells it on the way out, as `default`: legal C# anywhere, and
the same token the raw `sub_` spelling printed in that slot.

An interface-offset dispatcher resolves a member only when every one of
its four registers is proved: the slot literal, the inline `typeof(I)`
klass, a receiver spelling that can carry a managed call (`_iface_recv_ok`,
mirroring `_iface_resolve_target`'s `_unk` discipline), and a MethodDef row
whose own name is a plain identifier. Anything short of that keeps the
honest `sub_` marker byte for byte.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.csharp import param_modifier
from il2cpp.common import csharp_type_name
from il2cpp.expr import acc_get, acc_lhs, acc_set
from il2cpp.expr import Expr, _BARE_TOKEN_RX, _R4_TY, _R8_TY, _REFARG_RX, _USE_BIND_MIN, _byref_arg_render, _is_unresolved_gp, _param_abi_keep, _recv_fold, _recv_shaped
from il2cpp.runtime.meta import IMM_OPS
from il2cpp.text import _int_lit, _deref_spans_all, _norm_twin, _paren_spans_all, _term_up, disp_add, reg_name, rty_has_value, sdisp, strip_outer
from il2cpp.x64 import ARG_REGS, ARG_XMM, KLASS_VTABLE, VOLATILE
from il2cpp.entrylive import entry_live_args, xmm0_result_width
from il2cpp.lifter.typehandles import recover_type_handle_call

# Inline `re.<fn>("literal", ...)` calls hoisted to compiled patterns:
# `re` caches 512 patterns, and a lift feeds it 300+ distinct literals,
# so the cache thrashed (re._compile: 17.2 s / 433 k calls / 21 k real
# compilations over 250 lifted methods). `re.sub(p, r, s, c, f)` IS
# `_compile(p, f).sub(r, s, c)`, so these are the same calls.
_RX_1 = re.compile(r'\(?((?:0[xX][0-9a-fA-F]+|\d+))\)?')
_RX_2 = re.compile(r'sub_[0-9a-f]+')
_RX_3 = re.compile(r'(?<![\w?])\?(?![?])')
_RX_4 = re.compile(r'[A-Za-z_$][\w$]*$')
_RX_5 = re.compile(r'([A-Za-z_]\w*)\.([A-Za-z_]\w*)')
_RX_6 = re.compile(r'^(.*?) = .*;$')
_RX_7 = re.compile(r'typeof\(([^[]+)(\[(,*)\])\)')
_RX_8 = re.compile(r'^\w+\(')
_RX_9 = re.compile(r'typeof\(([^)]+)\)')
_RX_10 = re.compile(r'\([^()]*\)')
_RX_11 = re.compile(r'^@?[A-Za-z_$][\w$]*(?:\.[@A-Za-z_$][\w$]*)*\??\.$')
_RX_12 = re.compile(r'[^A-Za-z0-9]')
_RX_13 = re.compile(r'new .+\(\)')
_RX_14 = re.compile(r'[+\-*/%]')
_RX_15 = re.compile(r'&data_([0-9a-f]+)')
_RX_16 = re.compile(r'^s_[0-9a-fA-F]+$')
_RX_17 = re.compile(r'@?[A-Za-z_]\w*')
_RX_18 = re.compile(r'[A-Za-z_]\w*')
_RX_19 = re.compile(r'[\w$.]+$')
_RX_20 = re.compile(r'&"([^"]*)"')
_RX_21 = re.compile(r'^(?:this|[A-Za-z_]\w*)(?:\.[A-Za-z_]\w*)*$')
_RX_22 = re.compile(r'\.vtable\[(\d+)\]$')
_RX_23 = re.compile(r'\d+')
_RX_24 = re.compile(r'^\([\w.<>\[\], ]+\)[\w.]+$')
_RX_25 = re.compile(r'^[A-Za-z_][\w.]*(?:\[[^\[\]]*\])+$')
_RX_26 = re.compile(r'^[A-Za-z_]\w*$')
_RX_27 = re.compile(r'\+ (0x[0-9a-f]+)\)(?:\[0\])?$')

# r16-t3: the first byte of `cmp [rcx], r/m` in a folded primitive
# `T.Equals(T)` body. Only the 1-byte and 4-byte scalar encodings are in
# scope: `38 11 0f 94 c0 c3` (bool/i1/u1) and `39 11 0f 94 c0 c3`
# (i4/u4). Wider/narrower shapes are left to the honest marker.
_PRIM_EQUALS_CMP = {0x02: 0x38, 0x04: 0x38, 0x05: 0x38,
                   0x08: 0x39, 0x09: 0x39}


def _fp32_arg_ok(text):
    """True when an argument text is spellable enough to print.

    A bare `?` never parses, so an argument containing one is not a
    proven argument and the call keeps today's spelling. Null-conditional
    `?.`, coalescing `??`, and the honest `unknown` marker all parse and
    pass; declining a valid text (a ternary, a quoted `?`) only keeps an
    old spelling, never invents a wrong one.
    """
    try:
        t = text or ''
        if '?' not in t:
            return True
        return _RX_3.search(t) is None
    except Exception:
        return False


# r5-3 (F1): a RECEIVER may only be spelled as something a managed instance
# call can be made on. The interface dispatchers prove that R8 IS the
# receiver, but not that its rendered text is an OBJECT EXPRESSION: the
# flattened address spellings the lifter produces for an untyped value
# (`((byte*)obj43 + 0x0)[0]`, `*(obj5 + 0x8)`, `&s_30`) parse as C# yet name
# a `byte`/pointer, so `recv.GetStatus(x)` is CS1061 -- a recompilability
# regression, and one the syntax gates cannot see. Those sites keep the
# `sub_` marker, whose raw call printed the same expression as a legal
# argument.
_IFACE_RECV_PTR_RX = re.compile(r'\*|\)\[0\]$')

# Round 8: which proof channels may rewrite a generic call's printed type
# argument away from IL2CPP's canonical `System.Object` placeholder.
# This is an ATTRIBUTE SET, not a boolean: a decline-by-default proof empties
# it wholesale (`INST_PROOF_ARMS = frozenset()` in the neutral arm) so every
# site must then keep today's text byte-identically, and each channel can also
# be exercised alone.  Read at call time, never captured at import.
INST_PROOF_ARMS = frozenset(('C2', 'C3'))


def _iface_recv_ok(receiver):
    """DISPLAY-ONLY spelling guard: can this text be *printed* as a receiver?

    It answers the renderer's question ("is this spelling safe to print in a
    member-call position"), not the prover's ("is this value a managed
    object"), and it over-declines on purpose: `GetArray()[0]` and
    `arr[i * 2]` are legal receivers that its `*`/`)[0]` spelling rules
    refuse. Where it is still consulted:

      * the interface-DISPATCHER arms (`_nullary_`/`_param_interface_dispatch`,
        t6/t7) use it as their display-shape gate -- there the receiver is R8
        of an inline dispatcher and the failure it prevents is a
        non-spellable call;
      * the r7-2 SLOT path (`_iface_slot_recv_class`) does NOT: that path
        asks the object question and uses `_iface_recv_object`, whose answer
        is structural (`_expr_object_shape`) plus provenance, so the two
        guards are documented as answering different questions rather than
        contradicting each other.

    The Expr's `kind` is deliberately NOT consulted here: the register copy
    that seats R8 is a `movq r8,xmm6`, so a perfectly good managed receiver
    routinely carries the stale XMM kind `float` (`awaiter2` arrives that
    way), while a `byte`-deref receiver can carry any kind at all. Never
    raises.
    """
    try:
        if receiver is None or getattr(receiver, '_unk', False):
            return False
        text = (receiver.text or '').strip()
        if not _recv_shaped(text):
            return False
        return _IFACE_RECV_PTR_RX.search(text) is None
    except Exception:
        return False


# ---------------------------------------------------------------- shapes
#
# r7-2 (t35 F2/F4): "is this receiver an object expression?" is a question
# about STRUCTURE, so it is answered here by walking the expression text --
# balanced groups, a trailing index, a leading cast -- never by substring
# tests. The rules are the C# ones:
#
#   value        a bare identifier, `this`, or a dotted member chain; always
#                admissible (the value's type is checked separately).
#   index / cast / call
#                `BASE[i]`, `(T)X`, `M(...)`: admissible only when the Expr
#                ALSO records a managed provenance kind -- the shape alone
#                cannot promise the element/return is a reference, so a
#                bare temp thrown through a composite stays unproved.
#   address, dereference, pointer, arithmetic, literal, token, opaque
#                never a managed object expression at a call site.
_VALUE_KINDS = ('obj', 'arr', 'str', 'local', 'klass', 'usage')
# cast targets that are a scalar or an address, never a managed reference
_SCALAR_CASTS = frozenset((
    'bool', 'byte', 'sbyte', 'char', 'short', 'ushort', 'int', 'uint',
    'long', 'ulong', 'float', 'double', 'decimal', 'nint', 'nuint',
    'System.IntPtr', 'System.UIntPtr', 'System.Byte', 'System.SByte',
    'System.Int16', 'System.UInt16', 'System.Int32', 'System.UInt32',
    'System.Int64', 'System.UInt64', 'System.Single', 'System.Double',
    'System.Decimal', 'System.Char', 'System.Boolean',
))
_ARITH_OPS = frozenset('+-*/%&|^')
_RX_NUM_LIT = re.compile(
    r'^\(?[-+]?(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)[fFuUlLmMdD]*\)?$')
_RX_BARE = re.compile(r'^@?[A-Za-z_$][\w$]*$')
_RX_MEMBER = re.compile(
    r'^@?[A-Za-z_$][\w$]*(?:\.[@A-Za-z_$][\w$]*|\?\.@?[A-Za-z_$][\w$]*)+$')


def _split_leading_group(text):
    """(inside, rest) when `text` opens with a balanced `(...)`, else None."""
    if not text or text[0] != '(':
        return None
    depth = 0
    for i, ch in enumerate(text):
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0:
                return text[1:i], text[i + 1:]
    return None


def _split_trailing_index(text):
    """(base, index) when `text` is `BASE[...]` with BASE non-empty, else None.

    Only a trailing, balanced bracket group counts; anything inside the base
    is classified by the recursive call.
    """
    if not text or not text.endswith(']'):
        return None
    depth = 0
    for i in range(len(text) - 1, -1, -1):
        ch = text[i]
        if ch == ']':
            depth += 1
        elif ch == '[':
            depth -= 1
            if depth == 0:
                base = text[:i].strip()
                if not base:
                    return None
                return base, text[i + 1:-1]
    return None


def _expr_has_toplevel_arith(text):
    """True when `text` carries a binary operator outside every group."""
    depth = 0
    prev = ''
    for ch in text:
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth -= 1
        elif depth == 0 and ch in _ARITH_OPS:
            # `?.`/`??` are member/null operators, and a unary sign at the
            # very start of a literal is not arithmetic between two values
            if prev in ('?', '=') or (ch in '+-' and prev == ''):
                prev = ch
                continue
            return True
        prev = ch
    return False


def _expr_object_shape(text, depth=0):
    """Classify a receiver spelling by STRUCTURE (see the rules above)."""
    t = (text or '').strip()
    if depth > 8 or not t:
        return 'opaque'
    if t in ('_', '?', 'null', 'true', 'false', 'default'):
        return 'opaque'
    # accessor sugar travels call-shaped: unwrap to the receiver it reads
    if t.startswith('__accget(') or t.startswith('__accset('):
        g = _split_leading_group(t[t.index('('):])
        if g is not None:
            inner, rest = g
            if rest.strip() == '' or _RX_10.fullmatch(rest.strip()):
                return _expr_object_shape(inner, depth + 1)
        return 'opaque'
    if t.startswith('&'):
        return 'address'
    if t.startswith('*'):
        return 'dereference'
    if _RX_NUM_LIT.match(t):
        return 'literal'
    if t.startswith('typeof(') and t.endswith(')'):
        return 'token'
    if _paren_spans_all(t):
        return _expr_object_shape(t[1:-1], depth + 1)
    if _expr_has_toplevel_arith(t):
        return 'arithmetic'
    # a leading cast: `(T)value` -- the cast target decides
    lead = _split_leading_group(t)
    if lead is not None:
        head, rest = lead
        rest = rest.strip()
        if rest:
            if '*' in head or head.strip() in _SCALAR_CASTS:
                return 'pointer' if '*' in head else 'scalar-cast'
            inner = _expr_object_shape(rest, depth + 1)
            if inner != 'value':
                return inner
            return 'cast'
        return 'opaque'
    idx = _split_trailing_index(t)
    if idx is not None:
        base, _index = idx
        bshape = _expr_object_shape(base, depth + 1)
        if bshape != 'value':
            return bshape
        return 'index'
    # a call expression (`M(...)`, `x.M(...)`, `x?.M(...)`)
    if t.endswith(')'):
        open_at = t.rfind('(')
        head = t[:open_at].strip() if open_at > 0 else ''
        if head and not _expr_has_toplevel_arith(head) \
                and (_RX_BARE.match(head) or _RX_MEMBER.match(head)
                     or head.endswith('?.') or _RX_11.match(head)):
            return 'call'
        # a deref spelled through the array form (`expr[0]` after a pointer
        # cast has already been handled above) or any other head shape
        return 'opaque'
    if t == 'this' or _RX_BARE.match(t) or _RX_MEMBER.match(t):
        return 'value'
    return 'opaque'


def _iface_recv_object(recv):
    """(ok, shape) -- is `recv` a managed object expression for a call site?

    The PROOF half of the receiver question (the interface arms consult this;
    `_iface_recv_ok` is the display-only spelling guard and stays out of it):

    * `_unk` / missing / no rendered text -> refused;
    * a plain value shape (`ident`, `this`, dotted chain) -> admitted, the
      value's tracked type is then checked by the caller;
    * a composite (`index`, `cast`, `call`) -> admitted only when the Expr
      also records a managed provenance kind, because the shape alone does
      not prove the element/return is a reference;
    * address / dereference / pointer / arithmetic / literal / token /
      anything unparsable -> refused. Arithmetic is refused REGARDLESS of a
      tracked `ty`: a `ty` is evidence of the value's type, not evidence that
      the expression could ever be written as a C# object (`(t1040 + 0x18)`
      with a class `ty` is still pointer arithmetic).

    Never raises.
    """
    try:
        if recv is None or getattr(recv, '_unk', False):
            return False, 'missing'
        shape = _expr_object_shape(recv.text or '')
        if shape == 'value':
            return True, shape
        if shape in ('index', 'cast', 'call'):
            if getattr(recv, 'kind', None) in _VALUE_KINDS:
                return True, shape
            return False, 'composite-without-provenance'
        return False, shape
    except Exception:
        return False, 'opaque'



def _iface_member_name_ok(name):
    """True only for a MethodDef name that can be a C# member of the type.

    r5-3 (F2/F3): the interface's OWN default-implementation rows carry an
    explicit-interface-qualified metadata name
    (`System.Threading.Tasks.Sources.IValueTaskSource.GetStatus`) and
    compiler-generated rows carry `<Clone>$`. Naming either one renders a
    member chain the receiver has no member for, or text that is not an
    identifier at all. `_iface_resolve_target` already refuses the dotted
    form; both dispatchers must apply the same rule, and a leading `.`
    (ctor-style metadata spelling) is still allowed.
    """
    try:
        nm = name or ''
        return '.' not in nm.lstrip('.') and '<' not in nm and '>' not in nm
    except Exception:
        return False


_IFACE_SLOT_RECV_TE = (0x12, 0x15)      # class, closed generic instance


def _iface_td_ifaces(lift, tdi):
    """Transitive interface TypeDefs reachable from TypeDef `tdi`, or None.

    t35 F1: `base_chain_tds` walks the TypeDef PARENT chain only, so an
    interface that inherits the resolved interface through ANOTHER interface
    (`IRasterRenderGraphBuilder : IBaseRenderGraphBuilder,
    IRenderAttachmentRenderGraphBuilder`) was refused as a contradiction even
    though metadata proves the relationship. Each TypeDef's own
    `interfaces` table (`interfaces_start`/`interfaces_count`, rows into
    `meta.interfaces`, each a type-table index) supplies those edges, and the
    walk is transitive over both the rows and the parent chain.

    Cached PER Il2Cpp INSTANCE (`il.__dict__`, like `_tdname_cache`): TypeDef
    indices are binary-local, so a module-level cache would hand a second
    binary the first one's answer -- a documented class of bugs in this repo.
    Returns None when a row cannot be read: the caller then keeps the
    conservative 'contradiction' rather than guessing. Never raises.
    """
    try:
        cache = lift.il.__dict__.setdefault('_iface_td_ifaces_cache', {})
    except Exception:
        return None
    if tdi in cache:
        return cache[tdi]
    out = set()
    seen = set()
    stack = [tdi]
    ok = True
    try:
        while stack:
            cur = stack.pop()
            if cur is None or cur in seen or not 0 <= cur < len(lift.meta.typedefs):
                continue
            seen.add(cur)
            td = lift.meta.typedefs[cur]
            start = getattr(td, 'interfaces_start', 0) or 0
            count = getattr(td, 'interfaces_count', 0) or 0
            for k in range(count):
                row = lift.meta.interfaces[start + k]
                types = getattr(lift.il, 'types', None)
                tup = types[row] if (types is not None
                                     and 0 <= row < len(types)) else None
                itd = lift._td_of(tup) if tup is not None else None
                if itd is None and types is None \
                        and 0 <= row < len(lift.meta.typedefs):
                    # A minimal unit double may carry no type table at all; on
                    # a real Il2Cpp instance `il.types` always exists, so this
                    # fallback never runs there. It lets the closure walk be
                    # tested with `interfaces` rows that ARE TypeDef indices.
                    itd = row
                if itd is None:
                    ok = False
                    break
                out.add(itd)
                stack.append(itd)
            if not ok:
                break
            parent = getattr(td, 'parent', -1)
            if parent is not None and parent >= 0:
                stack.append(parent)
    except Exception:
        ok = False
    res = frozenset(out) if ok else None
    try:
        cache[tdi] = res
    except Exception:
        pass
    return res


def _iface_slot_recv_class(lift, recv, iface_tdi):
    """Classify the receiver of a resolved interface slot as an object or not.

    r7-2 (t34, repaired for t35): `_iface_resolve_target` proves the MEMBER
    (slot -> the interface's own MethodDef table) but never proved the
    RECEIVER, so the name also landed on values that are not managed
    references at all and the emitted
    `(((byte*)obj5 + 0xf8)[0]).GetActivatedBuffTurn(...)` cannot compile
    (CS1061). The verdict is a *classification*, not a boolean, because each
    refusal names a different missing fact:

    'entry-seed'    `_unk`: minted by the entry seed / a clobber, never
                    written since.
    'untracked'     no `ty` at all -- the CS1061 class: a raw
                    pointer/arithmetic residue (`(((byte*)obj5 + 0xf8)[0])`,
                    `*(t1040 + 0x0)`), nothing to make a member call on.
    'open'          an open VAR/MVAR (or a generic whose arguments do not
                    close).
    'unreadable'    the type does not name a TypeDef this metadata can read.
    'value-type'    a struct receiver: not a managed reference.
    'unspellable'   a value expression that is not a C# object expression --
                    an address, a literal, a placeholder, a deref/byte-pointer
                    composite, arithmetic (`(t1040 + 0x18)` even with a class
                    `ty`), or a composite whose element/return provenance is
                    not recorded. Answered by `_iface_recv_object` (structure
                    + provenance), never by substring tests.
    'contradiction' a readable interface TypeDef that is neither the resolved
                    interface, nor inherits it through `base_chain_tds`, nor
                    lists/inherits it in its transitive `interfaces` closure.
    'proven'        the tracked type IS the interface, or reaches it through
                    the parent chain or the interface closure, and the value
                    is a C# object expression.

    TWO LEGS ARE NOT FULLY PROVED, and they are named here rather than
    implied (t35 F3):
      1. A CLASS receiver is admitted without proving that it implements the
         resolved interface. The implemented-interface set IS readable now
         (`_iface_td_ifaces` walks a class's `interfaces` rows through its
         base chain), but the repo's `runtime/types.py` still owns the
         interface-offset side of that question, and a class that genuinely
         cannot implement a *virtual* member still compiles when the member
         is reached through an interface it does implement. So the class leg
         is an ADMIT with a residual CS1061 risk, recorded here, not a proof.
      2. `_iface_td_ifaces` returning None (an unreadable `interfaces` row)
         keeps 'contradiction' -- conservative, never an admit.
    Never raises.
    """
    try:
        if recv is None:
            return 'missing'
        if getattr(recv, '_unk', False):
            return 'entry-seed'
        ty = getattr(recv, 'ty', None)
        if not isinstance(ty, tuple) or len(ty) != 2:
            return 'untracked'
        ck = getattr(lift.il, '_closed_type_key', None)
        te = lift.il._type_enum(ty)
        if te in (0x13, 0x1e):
            # VAR / MVAR: the type is literally a type parameter, so the
            # member's declaring type cannot be checked at all.
            return 'open'
        if ck is not None and ck(ty) is None:
            return 'open'
        if te not in _IFACE_SLOT_RECV_TE:
            return 'value-type' if te == 0x11 else 'unreadable'
        rtd = lift._td_of(ty)
        if rtd is None or not 0 <= rtd < len(lift.meta.typedefs):
            return 'unreadable'
        td = lift.meta.typedefs[rtd]
        if td.is_valuetype:
            return 'value-type'
        # the value must BE a C# object expression: structure + provenance,
        # independent of its tracked type (t35 F4)
        ok, _shape = _iface_recv_object(recv)
        if not ok:
            return 'unspellable'
        if iface_tdi is None or rtd == iface_tdi:
            return 'proven'
        try:
            chain = tuple(lift.il.base_chain_tds(rtd))
        except Exception:
            return 'unreadable'
        if iface_tdi in chain:
            return 'proven'
        # t35 F1: the TypeDef `interfaces` table (transitively) is a second
        # legitimate way for an interface/class receiver to reach it.
        closure = _iface_td_ifaces(lift, rtd)
        if closure and iface_tdi in closure:
            return 'proven'
        if td.flags & 0x20:
            return 'contradiction'
        return 'proven'          # a class: the documented F3 admit above
    except Exception:
        return 'unreadable'


class _CallsMixin:
    def _info_name(self, info):
        """info tuple -> C# name for a resolved call target, or None."""
        if info is None:
            return None
        kind, payload = info
        if kind == 'method':
            m = self.meta.methods[payload]
            td = self.meta.typedefs[m.declaring] if 0 <= m.declaring < len(self.meta.typedefs) else None
            ns = td.namespace + '.' if td and td.namespace else ''
            tpart = csharp_type_name(ns + td.name if td else '?', strip_arity=True)
            nm = m.name.lstrip('.')
            nm = nm.replace('|', '_')
            nm = nm.replace('@', '_')
            return '%s.%s' % (tpart, nm)
        if kind == 'generic':
            return self.il.generic_method_name(payload)
        if kind == 'thunk':
            mod_name, token = payload
            mod = _RX_12.sub('', mod_name or '') or 'dll'
            return 'adjustor%s_%06x' % (mod, token & 0xFFFFFF)
        return None

    def _thunk_final(self, va):
        """Follow chains of `jmp <imm32>` + padding thunks to the real
        callee. The IL2CPP VM layer routes through hundreds of these; the
        shim address is an implementation detail, not a code location."""
        cache = self._thunk_cache
        if va in cache:
            return cache[va]
        cur = va
        for _ in range(8):
            if not self.bin.is_exec_va(cur):
                break
            code = self.bin.read(cur, 16)
            if not code:
                break
            try:
                dec = Decoder(64, code, DecoderOptions.NONE)
                dec.ip = cur
                ins = next(iter(dec))
            except Exception:
                break
            if ins.mnemonic != Mnemonic.JMP \
                    or ins.op0_kind != OpKind.NEAR_BRANCH64 \
                    or ins.len > 6:
                break
            cur = ins.near_branch_target
        # noreturn forwarders: `sub rsp,X; call T; <int3 pad>` wrappers just
        # forward into T with the same registers; T is the real callee.
        for _ in range(4):
            if not self.bin.is_exec_va(cur):
                break
            code = self.bin.read(cur, 32)
            if not code:
                break
            try:
                dec = Decoder(64, code, DecoderOptions.NONE)
                dec.ip = cur
                ii = [next(iter(dec)) for _ in range(3)]
            except Exception:
                break
            if ii[0].mnemonic != Mnemonic.SUB \
                    or ii[0].op0_kind != OpKind.REGISTER \
                    or reg_name(ii[0].op0_register) != 'RSP' \
                    or ii[1].mnemonic != Mnemonic.CALL \
                    or ii[1].op0_kind != OpKind.NEAR_BRANCH64 \
                    or ii[2].mnemonic not in (Mnemonic.INT3, Mnemonic.UD2):
                break
            cur = ii[1].near_branch_target
        res = cur if cur != va else None
        cache[va] = res
        return res

    def _fp32_scalar_next(self, ins):
        """Width of the scalar XMM0 consume after `ins`, if any.

        Walks forward from the next instruction (at most 16) to a scalar
        FP consume of XMM0 (`mulss/addss/subss/divss xmm0, ...`, or a
        `movss` spill/copy from XMM0): the caller expects the call's float
        result there. Skipped instructions must not touch the value
        channel -- no XMM0/YMM0 mention (reg_name folds YMM into XMM),
        no calls (volatile clobber), no returns, unconditional jumps,
        indirect flow, or kernel transitions; flag tests, conditional
        branches, NOPs, constant loads, and unrelated moves all skip
        (memory effects between call and consume do not disturb XMM0,
        and the bind stays pinned at the call). A conditional branch
        whose target lands between the call and the consume declines
        (the consume would read a merge, not the call's value), as does
        any revisit (loops), decode failure, or running past the cap.
        Anything else declines and the call keeps today's spelling.
        """
        if not HAVE_ICED:
            return None
        try:
            call_ip = ins.ip
            ip = ins.next_ip
        except Exception:
            return False
        targets = []
        seen = set()
        for _ in range(16):
            if ip in seen:
                return False
            seen.add(ip)
            try:
                code = self.bin.read(ip, 16)
                if not code:
                    return None
                dec = Decoder(64, code, DecoderOptions.NONE)
                dec.ip = ip
                nx = next(iter(dec))
            except Exception:
                return False
            try:
                m = nx.mnemonic
                width = None
                if m in (Mnemonic.MULSS, Mnemonic.ADDSS,
                         Mnemonic.SUBSS, Mnemonic.DIVSS) \
                        and nx.op0_kind == OpKind.REGISTER \
                        and reg_name(nx.op0_register) == 'XMM0':
                    width = 'f'
                elif m == Mnemonic.MOVSS and nx.op_count == 2 \
                        and nx.op1_kind == OpKind.REGISTER \
                        and reg_name(nx.op1_register) == 'XMM0':
                    width = 'f'
                elif m in (Mnemonic.CVTSS2SD, Mnemonic.CVTSS2SI,
                            Mnemonic.CVTTSS2SI) and nx.op_count == 2 \
                        and nx.op1_kind == OpKind.REGISTER \
                        and reg_name(nx.op1_register) == 'XMM0':
                    width = 'f'
                elif m == Mnemonic.MOVAPS and nx.op_count == 2 \
                        and nx.op0_kind == OpKind.REGISTER \
                        and nx.op1_kind == OpKind.REGISTER \
                        and reg_name(nx.op1_register) == 'XMM0':
                    width = 'f'
                elif m in (Mnemonic.CVTSD2SI, Mnemonic.CVTTSD2SI) \
                        and nx.op_count == 2 \
                        and nx.op1_kind == OpKind.REGISTER \
                        and reg_name(nx.op1_register) == 'XMM0':
                    width = 'd'
            except Exception:
                return None
            if width is not None:
                for t in targets:
                    if call_ip < t <= ip:
                        return None
                return width
            if not self._fp32_skip_next(nx):
                return None
            if nx.flow_control == FlowControl.CONDITIONAL_BRANCH:
                try:
                    targets.append(nx.near_branch_target)
                except Exception:
                    return False
            ip = nx.next_ip
        return None

    @staticmethod
    def _fp32_skip_next(nx):
        """True when walking past `nx` cannot disturb an XMM0 value."""
        try:
            m = nx.mnemonic
            if m == Mnemonic.CALL or m == Mnemonic.RET:
                return False
            if m in (Mnemonic.SYSCALL, Mnemonic.SYSENTER, Mnemonic.INT,
                      Mnemonic.HLT) or nx.has_lock_prefix:
                return False
            if m == Mnemonic.CPUID:
                return False
            if nx.flow_control == FlowControl.INDIRECT_BRANCH:
                return False
            if nx.flow_control == FlowControl.UNCONDITIONAL_BRANCH:
                return False
            for i in range(nx.op_count):
                if getattr(nx, 'op%d_kind' % i) != OpKind.REGISTER:
                    continue
                if reg_name(getattr(nx, 'op%d_register' % i)) == 'XMM0':
                    return False
            return True
        except Exception:
            return False

    def _dead_shared_forwarder(self, target, ins):
        """True when a pending bare-statement must be declined: the caller
        address has several metadata owners (a shared body), the call
        target has exactly one, and the instruction after the call is
        an abort (int3/ud2) -- the result is dead by construction and
        naming one sibling for all arms repeats the batch-11
        confidently-wrong-name fault. Every gate declines to the old
        flush behavior."""
        if target is None:
            return False
        il = getattr(self, 'il', None)
        m = getattr(self, '_current_method', None)
        if il is None or m is None:
            return False
        try:
            cands = getattr(il, 'addr_candidates', None) or {}
            own = cands.get(m.addr)
            if not own or len(own) < 2:
                return False
            tgt = cands.get(target)
            if tgt is None or len(tgt) != 1:
                return False
        except Exception:
            return False
        try:
            b = getattr(self, 'bin', None)
            nx_ip = ins.next_ip
            if b is None or not b.is_exec_va(nx_ip):
                return False
            code = b.read(nx_ip, 16)
            if not code:
                return False
            dec = Decoder(64, code, DecoderOptions.NONE)
            dec.ip = nx_ip
            nx = next(iter(dec))
            if nx.mnemonic not in (Mnemonic.INT3, Mnemonic.UD2):
                return False
        except Exception:
            return False
        return True

    def _dead_shared_forwarder_return(self, target, ins, call, rty):
        """`return <call>;` for a noreturn-shared forwarder, else None.

        Same shape `_dead_shared_forwarder` declines (shared caller body,
        exactly one target owner, abort right after the call): the call is
        the whole reachable behavior and MSVC's own `call; int3/ud2` is
        the noreturn evidence, so spelling it as a tail `return` compiles
        and names only proven identities. Fires only when the target is
        one readable MethodDef whose exact return tuple equals the
        caller's (so `return` type-checks), both non-void, and the call
        text carries no honesty marker. Everything else declines to the
        old drop."""
        if not call or '/*' in call or rty is None:
            return None
        if not self._dead_shared_forwarder(target, ins):
            return None
        try:
            cands = (getattr(self.il, 'addr_candidates', None) or {}).get(target) or []
            if len(cands) != 1 or cands[0][0] != 'method':
                return None
            tmi = cands[0][1]
            m = getattr(self, '_current_method', None)
            if m is None or not 0 <= tmi < len(self.meta.methods):
                return None
            if self.il._type_enum(rty) == 0x01:
                return None
            crt = self.il.types[m.return_type] \
                if 0 <= m.return_type < len(self.il.types) else None
            if crt is None or crt != rty:
                return None
            return 'return %s;' % call
        except Exception:
            return None

    # fix 93: the noreturn raisers the discovery pass names from the
    # exception-class string their wrapper chain lea's
    # (`raise_IndexOutOfRangeException`,
    # `raise_NullReferenceException`). Each raises one specific new
    # exception, so the honest render is `throw new <Exc>();` -- not a
    # bare `throw;` (which loses which exception is thrown) and not a
    # named call with a fabricated `object` result (they never return).
    _NAMED_RAISE_THROW = {
        'raise_IndexOutOfRangeException': 'System.IndexOutOfRangeException',
        'raise_NullReferenceException': 'System.NullReferenceException',
    }

    def _named_raise_throw(self, target, name):
        """Fully-qualified exception for a proved named-raise call, else None.

        Every gate is a property of the callee, never the call site: the
        exact evidence-derived name, arity 0, unregistered native code,
        and the `sub rsp,X; call T; int3/ud2` noreturn-forwarder shape
        (the same trailing-int3 gate `_thunk_final` uses). Only positive
        proof renders; an unreadable target keeps the old named call.
        """
        exc = self._NAMED_RAISE_THROW.get(name)
        if exc is None or target is None:
            return None
        if self.RT_ARITY.get(name, 0) != 0:
            return None
        il = getattr(self, 'il', None)
        if il is not None:
            if target in (getattr(il, 'addr_to_method', None) or {}):
                return None
            cands = getattr(il, 'addr_candidates', None)
            if cands is not None:
                try:
                    if cands.get(target):
                        return None
                except Exception:
                    pass
        b = getattr(self, 'bin', None)
        if b is not None and target in (getattr(b, 'exports', None) or {}):
            return None
        try:
            if b is None or not b.is_exec_va(target):
                return None
            code = b.read(target, 32)
            if not code:
                return None
            dec = Decoder(64, code, DecoderOptions.NONE)
            dec.ip = target
            ii = [next(iter(dec)) for _ in range(3)]
        except Exception:
            return None
        if not (ii[0].mnemonic == Mnemonic.SUB
                and ii[0].op0_kind == OpKind.REGISTER
                and reg_name(ii[0].op0_register) == 'RSP'
                and ii[1].mnemonic == Mnemonic.CALL
                and ii[1].op0_kind == OpKind.NEAR_BRANCH64
                and ii[2].mnemonic in (Mnemonic.INT3, Mnemonic.UD2)):
            return None
        return exc

    # r18-t2: the unregistered IL2CPP raise helper.  Unity compiles
    # `il2cpp_codegen_raise_exception(exc, method)` into a small noreturn
    # forwarder that clears two exception fields, then hands the SAME two
    # arguments to a private Runtime::Raise sink and traps.  It has no
    # MethodDef and no export, so the only honest way to name it is a proof
    # over its bounded native bytes plus a per-call argument proof.  Nothing
    # here is keyed by address or by a source/method name.
    _RAISE_SAVED_REGS = frozenset(('RBX', 'RDI', 'RSI', 'R12', 'R13',
                                   'R14', 'R15'))

    def _system_exception_td(self):
        """The unique System.Exception TypeDef, or None (per Lifter)."""
        if '_system_exception_td_index' in self.__dict__:
            return self._system_exception_td_index
        hits = [i for i, td in enumerate(getattr(self.meta, 'typedefs', ()) or ())
                if (getattr(td, 'namespace', '') or '') == 'System'
                and getattr(td, 'name', '') == 'Exception'
                and not getattr(td, 'is_valuetype', False)]
        self._system_exception_td_index = hits[0] if len(hits) == 1 else None
        return self._system_exception_td_index

    def _stamp_exception_allocation(self, e, ty):
        """Mark an exact `new T()` Expr when metadata proves T : Exception.

        The stamp rides on the exact allocation Expr (like `_alloc`), through
        ctor completion, copies and temp binding.  A type with no unique
        System.Exception ancestor, an open/generic shape, or an unreadable
        chain is left unmarked: the raise site then keeps its `sub_`.
        """
        if e is None or ty is None:
            return e
        ex = self._system_exception_td()
        if ex is None:
            return e
        try:
            if (ty[1] >> 29) & 1:
                return e
            td = self._td_of(ty) if hasattr(self, '_td_of') else None
            if td is None or not 0 <= td < len(self.meta.typedefs):
                return e
            if getattr(self.meta.typedefs[td], 'is_valuetype', False):
                return e
            if ex in self.il.base_chain_tds(td):
                e._exc_alloc = td
        except Exception:
            pass
        return e

    def _is_clr_raise_helper(self, target):
        """True only for the bounded, structurally-proved raise forwarder.

        Decline-by-default: unregistered native code, a bounded function
        extent, exactly three CALLs, two field clears on offsets of the saved
        first argument, both original arguments re-loaded for the last CALL,
        and an INT3/UD2 trap after it.  The last CALL's target must itself be
        unregistered native code that traps.  No address, member name, or
        source text takes part in the decision.
        """
        cache = self.__dict__.setdefault('_clr_raise_proof', {})
        if target in cache:
            return cache[target]
        cache[target] = False
        b = getattr(self, 'bin', None)
        il = getattr(self, 'il', None)
        is_exec = getattr(b, 'is_exec_va', None)
        if not HAVE_ICED or b is None or il is None or not target \
                or not callable(is_exec) or not is_exec(target):
            return False
        if (il.addr_candidates.get(target)
                or target in (getattr(b, 'exports', None) or {})):
            return False
        try:
            start, finish = il.function_extent(target)
        except Exception:
            return False
        if start != target or finish is None \
                or not 0x20 <= finish - target <= 0x100:
            return False
        code = b.read(target, finish - target)
        if not code:
            return False
        try:
            dec = Decoder(64, code, DecoderOptions.NONE)
            dec.ip = target
            insns = list(dec)
        except Exception:
            return False
        if len(insns) < 8 or insns[-1].mnemonic not in (Mnemonic.INT3,
                                                        Mnemonic.UD2):
            return False
        calls = [(n, i) for n, i in enumerate(insns)
                 if i.mnemonic == Mnemonic.CALL
                 and i.op0_kind == OpKind.NEAR_BRANCH64]
        if len(calls) != 3:
            return False
        (i0, c0), (i1, c1), (i2, c2) = calls
        clear_va = c0.near_branch_target
        sink = c2.near_branch_target
        if clear_va != c1.near_branch_target or sink == clear_va:
            return False
        if il.addr_candidates.get(sink) or sink in (getattr(b, 'exports', None) or {}):
            return False
        # the two saves of the caller's arguments, before any call
        saved_exc = saved_owner = None
        for i in insns[:i0]:
            if i.mnemonic == Mnemonic.MOV and i.op0_kind == OpKind.REGISTER \
                    and i.op1_kind == OpKind.REGISTER:
                dst = reg_name(i.op0_register)
                src = reg_name(i.op1_register)
                if dst in self._RAISE_SAVED_REGS:
                    if src == 'RCX':
                        saved_exc = dst
                    elif src == 'RDX':
                        saved_owner = dst
        if saved_exc is None or saved_owner is None \
                or saved_exc == saved_owner:
            return False
        def _imm(i):
            k = i.op1_kind
            if k in (OpKind.IMMEDIATE8, OpKind.IMMEDIATE8TO16,
                     OpKind.IMMEDIATE8TO32, OpKind.IMMEDIATE8TO64):
                return i.immediate8
            if k == OpKind.IMMEDIATE16:
                return i.immediate16
            if k in (OpKind.IMMEDIATE32, OpKind.IMMEDIATE32TO64):
                return i.immediate32
            if k == OpKind.IMMEDIATE64:
                return i.immediate64
            return None

        offsets = []
        for ci in (i0, i1):
            field = None
            for i in insns[max(0, ci - 4):ci]:
                imm = _imm(i)
                if i.mnemonic == Mnemonic.ADD and i.op0_kind == OpKind.REGISTER \
                        and reg_name(i.op0_register) == 'RCX' \
                        and imm is not None and 0 < imm < 0x100:
                    field = imm
                elif i.mnemonic == Mnemonic.LEA \
                        and i.op0_kind == OpKind.REGISTER \
                        and reg_name(i.op0_register) == 'RCX' \
                        and i.op1_kind == OpKind.MEMORY \
                        and reg_name(i.memory_base) == saved_exc \
                        and 0 < i.memory_displacement < 0x100:
                    field = i.memory_displacement
            if field is None:
                return False
            offsets.append(field)
        if offsets[0] == offsets[1]:
            return False
        # the final CALL must receive the two saved arguments untouched
        rdx_ok = rcx_ok = False
        for i in insns[i1 + 1:i2]:
            if i.mnemonic == Mnemonic.MOV and i.op0_kind == OpKind.REGISTER \
                    and i.op1_kind == OpKind.REGISTER:
                dst, src = reg_name(i.op0_register), reg_name(i.op1_register)
                if dst == 'RDX' and src == saved_owner:
                    rdx_ok = True
                elif dst == 'RCX' and src == saved_exc:
                    rcx_ok = True
                elif dst in ('RCX', 'RDX'):
                    return False
        if not (rdx_ok and rcx_ok):
            return False
        # the sink is a private noreturn trap routine, not a managed method
        try:
            sc, sf = il.function_extent(sink)
            scode = b.read(sink, min(sf - sc, 0x80) if sf and sf > sc else 0x40)
            sdec = Decoder(64, scode, DecoderOptions.NONE)
            sdec.ip = sink
            s_ins = list(sdec)
            if not any(x.mnemonic in (Mnemonic.INT3, Mnemonic.UD2)
                       for x in s_ins):
                return False
        except Exception:
            return False
        cache[target] = True
        return True

    def _clr_raise_arg(self, e):
        """The metadata-proven exception expression of a raise call, else None."""
        if e is None or getattr(e, '_unk', False) or e.kind != 'obj' \
                or not e.text or e.text.strip() in ('?', '_'):
            return None
        td = getattr(e, '_exc_alloc', None)
        if not isinstance(td, int):
            return None
        ex = self._system_exception_td()
        if ex is None:
            return None
        try:
            if ex not in self.il.base_chain_tds(td):
                return None
        except Exception:
            return None
        return e.text

    def _system_type_ty(self):
        """Type tuple for System.Type, cached; None when unresolvable.

        Stamps the `System.Type.GetType(...)` helper result so its
        local declares `Type` (not the stale `object`/`string` lane
        the surrounding spray carried). One pass over typedefs and
        one over the type table, memoized for the process.
        """
        cached = self.__dict__.get('_system_type_ty_cache')
        if cached is not None:
            return cached[0]
        td = next((i for i, t in enumerate(self.meta.typedefs)
                   if t.name == 'Type' and t.namespace == 'System'), None)
        ty = None
        if td is not None:
            for row in self.il.types:
                if row is not None and row[0] == td \
                        and ((row[1] >> 16) & 0xFF) == 0x12:
                    ty = row
                    break
        self.__dict__['_system_type_ty_cache'] = (ty,)
        return ty

    def _value_receiver_field(self, recv, m2):
        """The field a primitive instance call is really invoked on.

        IL2CPP lowers `v.x.Equals(w.x)` for a struct field `x` to a call to
        `Single.Equals` whose hidden `this` is `&v` (offset 0) or `&v+4`.
        Offset 0 is textually the whole struct, so the receiver used to
        print `v.Equals(w.x)` -- a method that does not exist on `v`.
        When the callee's declaring type is a value type and the receiver's
        FIRST field has exactly that declared type, the receiver text is
        that field.  Only a simple `this`/local/member-chain receiver is
        refined; call results, casts and byref spellings keep their text.
        """
        if recv is None or m2 is None or m2.is_static:
            return None
        try:
            rtd = self._td_of(recv.ty)
            mtd = self.meta.typedefs[m2.declaring]
        except (AttributeError, IndexError, TypeError):
            return None
        if rtd is None or rtd == m2.declaring or not mtd.is_valuetype:
            return None
        try:
            chain = self.il.instance_field_chain(rtd)
        except (AttributeError, IndexError, TypeError):
            return None
        if not chain:
            return None
        # `field_offsets` are object-relative for a class (header 0x10).
        # A value-type receiver is a pointer to the value itself, so its
        # first field sits at object-relative 0x10; any other minimum
        # means offset 0 is padding, not a field, and we decline.
        try:
            rtd_obj = self.meta.typedefs[rtd]
            off = 0x10 if rtd_obj.is_valuetype else 0
        except (AttributeError, IndexError, TypeError):
            return None
        first = chain.get(off)
        if not first:
            return None
        name, fty = first
        try:
            ftd = self._td_of(fty)
        except (AttributeError, IndexError, TypeError):
            ftd = None
        if ftd is None:
            # primitive fields are encoded inline, not by typedef row
            _PRIM = {
                'bool': 'System.Boolean', 'char': 'System.Char',
                'sbyte': 'System.SByte', 'byte': 'System.Byte',
                'short': 'System.Int16', 'ushort': 'System.UInt16',
                'int': 'System.Int32', 'uint': 'System.UInt32',
                'long': 'System.Int64', 'ulong': 'System.UInt64',
                'float': 'System.Single', 'double': 'System.Double',
            }
            try:
                canon = _PRIM.get(self.il.type_name(self.il.types[fty]))
            except (AttributeError, IndexError, TypeError):
                canon = None
            if canon is not None and canon == '%s.%s' % (
                    mtd.namespace, mtd.name):
                return name
            return None
        if ftd != m2.declaring:
            return None
        return name

    def _caller_is_void(self):
        """True when the method being lifted returns void.

        A tail call in a void method is `<call>; return;`: `return
        <call>;` has nowhere to put the value and is not C#. Only an
        exact metadata void proves it; anything unreadable keeps the
        old rendering. -- fix 95
        """
        m = getattr(self, '_current_method', None)
        il = getattr(self, 'il', None)
        if m is None or il is None:
            return False
        try:
            rti = m.return_type
            types = il.types
            rt = types[rti] if 0 <= rti < len(types) else None
            enum = il._type_enum(rt) if rt is not None else None
        except Exception:
            return False
        return enum == 0x01

    @staticmethod
    def _render_args(args):
        """fix 155: the `_` placeholder becomes `default` at render time.

        `_` is the internal "this slot rendered to nothing" sentinel --
        every trim and tail path compares against it, so it must survive
        until the decisions are made. C# 8 discards cover out-arguments
        and declarations only, so a bare `_` in an ordinary argument
        list is CS0103; `default` is legal anywhere and says the same.
        """
        return ', '.join('default' if a == '_' else a for a in args)

    def _usg_walk_identity(self, cands, arg_exprs):
        """Shared-body identity carried as a lazy-MethodRef pointer walk.

        The site inlines the source method's core and calls the shared
        helper body, passing the identity MethodInfo* through a short
        pointer walk rooted at a lazy MethodRef cell (`[cell] -> [+0x20]
        -> [+0xC0] -> [+0x70]`). The registered candidates then carry
        whatever names the toolchain folded onto the address -- names
        this fixture demonstrably mispairs (pure-search FindEntry bodies
        registered under Remove specs at 0x183c23bc0/0x1857f89d0), so a
        receiver-type or candidate-name match would buy a wrong method.
        The walk's root cell is the runtime's own identity -- the
        SOURCE-level call (TryGetValue/ContainsKey/Add) -- and outranks
        every registered name. `_read_mem_raw` propagates the root onto
        each deref as `_usg_root`; exactly one distinct root may sit in
        the argument spray. Returns ``(arg_index, usage_idx)`` or None.
        -- fix 147
        """
        root = None
        hit_i = None
        for i, ae in enumerate(arg_exprs):
            r = getattr(ae, '_usg_root', None) if ae is not None else None
            if r is None:
                continue
            if root is not None and r != root:
                return None
            root, hit_i = r, i
        return (hit_i, root) if root is not None else None

    def _accessor_prop(self, mi):
        """fix 137: the property row a MethodDef accessor belongs to.

        Returns ``(kind, name, n_index)`` -- kind 'get'/'set', the
        property's emitted member name and its index-parameter count --
        when MethodDef ``mi`` is the getter or setter of a property row
        on its own declaring type, else None. The emitter declares exactly
        these rows as properties (index parameters -> ``this[...]``), so
        a call naming one can use the member syntax the declaration
        provides: ``s.get_Chars(i)`` -> ``s[i]`` (String's indexer row is
        named Chars), ``Gizmos.set_color(c)`` -> ``Gizmos.color = c``.
        Explicit (dotted) rows, a row whose accessor name disagrees, and
        unreadable metadata decline. Per instance: MethodDef indices are
        binary-local.
        """
        cache = self.__dict__.setdefault('_acc_prop_cache', {})
        if mi in cache:
            return cache[mi]
        res = None
        try:
            m = self.meta.methods[mi]
            if m.declaring >= 0:
                td = self.meta.typedefs[m.declaring]
                rel = mi - td.method_start
                for k in range(td.property_count):
                    pr = self.meta.properties[td.property_start + k]
                    if rel == pr[1]:
                        kind, nidx = 'get', m.param_count
                    elif rel == pr[2]:
                        kind, nidx = 'set', m.param_count - 1
                    else:
                        continue
                    raw = self.meta.getstr(pr[0])
                    if raw and '.' not in raw and nidx >= 0 \
                            and m.name == kind + '_' + raw:
                        from il2cpp.names import safe_ident, sanitize
                        res = (kind, safe_ident(sanitize(csharp_type_name(raw, strip_arity=True))), nidx)
                    break
        except Exception:
            res = None
        cache[mi] = res
        return res

    def _accessor_sugar(self, mi, recv, rest):
        """fix 137: member spelling of a proved accessor call.

        ``recv`` is the receiver text of an instance accessor (a leading
        ``&`` already stripped by the caller) or the owner type text of a
        static one; ``rest`` is the declared argument list without the
        receiver. Returns ``('expr', text)`` for a getter, ``('stmt',
        text)`` (no ``;``) for a setter, or None: not an accessor row,
        arity disagreeing with the row, a placeholder argument, a static
        indexer, or a receiver text that is not receiver-shaped.
        """
        ap = self._accessor_prop(mi) if mi is not None else None
        if ap is None or not recv:
            return None
        kind, pname, nidx = ap
        if self.meta.methods[mi].is_static:
            if nidx:
                return None
            head = recv
        else:
            if not _recv_shaped(recv):
                return None
            head = _recv_fold(recv)
        if any(a in ('?', '', '_') for a in rest):
            return None
        if kind == 'get':
            if len(rest) != nidx:
                return None
            if nidx == 0:
                return ('expr', acc_get('%s.%s' % (head, pname)))
            return ('expr', acc_get('%s[%s]' % (head, ', '.join(rest))))
        if len(rest) != nidx + 1:
            return None
        if nidx == 0:
            return ('stmt', acc_set('%s.%s' % (head, pname), rest[-1]))
        return ('stmt', acc_set('%s[%s]' % (head, ', '.join(rest[:-1])), rest[-1]))

    def _static_owner(self, name, mi):
        """fix 137: the owner text of a resolved static call `Owner.method`."""
        try:
            suf = '.' + self.meta.methods[mi].name
        except Exception:
            return None
        if name and name.endswith(suf) and len(name) > len(suf):
            return name[:-len(suf)]
        return None

    def _tail_accessor(self, mi, args):
        """fix 137: accessor spelling of a resolved tail call's printed
        argument list (receiver first for instance accessors). A getter
        tail in a void caller declines: `R.X; return;` is not a statement.
        """
        try:
            m = self.meta.methods[mi]
        except Exception:
            return None
        if '.' in m.name:
            return None
        if m.is_static:
            own = self._static_owner(self._info_name(('method', mi)), mi)
            sg = self._accessor_sugar(mi, own, list(args)) if own else None
        elif args:
            r = args[0]
            if r.startswith('&') and _REFARG_RX.match(r[1:]):
                r = r[1:]
            sg = self._accessor_sugar(mi, r, list(args[1:]))
        else:
            sg = None
        if sg is None or (sg[0] == 'expr' and self._caller_is_void()):
            return None
        return sg[1]

    def _emit_tail(self, ip, call, asm, void=False, marker=True):
        """Emit a tail call, honoring a void caller. -- fix 95

        `void` is the callee-side proof the existing tails already
        carry; the caller side is new: a value-returning tail in a void
        method renders `<call>; return;`. Each site keeps its own
        `/* tail */` marker habit.
        """
        if void or self._caller_is_void():
            self.emit(ip, '%s; return;' % call, asm)
        elif marker:
            self.emit(ip, 'return %s; /* tail */' % call, asm)
        else:
            self.emit(ip, 'return %s;' % call, asm)

    def _spec_md(self, si):
        """MethodDef row for a MethodSpec index, or None when unreadable."""
        try:
            md = self.il.method_specs[si][0]
        except Exception:
            return None
        try:
            if 0 <= md < len(self.meta.methods):
                return md
        except Exception:
            pass
        return None

    def _tail_hidden_generic(self, cands, args, arg_exprs):
        """Resolve a shared tail through its hidden instantiation argument.

        Mirrors the `_call` generic-identity proof -- IL2CPP passes the
        exact instantiation as an argument whose text is exactly what
        `generic_method_name()` renders for it -- with two tightenings
        tails need. First, the match must be trailing: the instantiation
        travels last, so an identity with a real (written,
        non-placeholder) argument after it is a stale leftover, not this
        call's callee. Ground-truthed at AudioVolumeSliders.Start, whose
        `mov r8,[slot]` sits immediately before the tail jmp. Second,
        every identity in play must name one spec: conflicting
        identities decline. Candidate MEMBERSHIP is deliberately not
        required: the same method proves the registry can miss a true
        sharer (eight listed candidates are all zero-arg TypeTraits
        getters while R8 selects UnityEvent<float>.AddListener, which the
        body dispatches through). Returns (display_name, md_row_or_None,
        drop_index) or None. The row is set only for one distinct spec,
        so a shared rendering never trims to the wrong signature. --
        fix 94
        """
        if not cands or len(cands) < 2:
            return None
        try:
            generics = [c for c in cands if c[0] == 'generic']
        except Exception:
            return None
        gname = getattr(self.il, 'generic_method_name', None)
        if gname is None:
            return None
        exprs = arg_exprs or []
        argv = args or []

        def _written(j):
            if j < 0 or j >= len(exprs):
                return False
            if j < len(argv) and (not argv[j] or not argv[j].strip()
                                 or argv[j] == '_'):
                return False
            ae = exprs[j]
            return ae is not None and not getattr(ae, '_unk', False)

        matches = []  # (index, spec_slot, name)
        for i, ae in enumerate(exprs):
            if ae is None or not ae.text:
                continue
            si = getattr(ae, '_usg_idx', None)
            if si is not None:
                try:
                    nm6 = gname(si)
                except Exception:
                    nm6 = None
                if nm6 is not None and ae.text == nm6:
                    matches.append((i, si, nm6))
                    continue
            for c in generics:
                try:
                    nm = gname(c[1])
                except Exception:
                    continue
                if ae.text == nm:
                    matches.append((i, c[1], nm))
                    break
        if not matches:
            return None
        if len({mm[1] for mm in matches}) != 1:
            return None
        valid = [mm for mm in matches
                 if not any(_written(j) for j in range(mm[0] + 1, len(exprs)))]
        if not valid:
            # The trailing rule is sufficient but not necessary: stale
            # spray can follow the real identity (PluginsManager.PurgeAll
            # tails Dictionary`2<Type,ITweenPlugin>.Clear with two dead
            # GPRs after the MethodRef). The ABI fixes where the hidden
            # MethodInfo* belongs -- one slot past the last declared GPR
            # slot of the named method. An identity sitting exactly there
            # cannot be a leftover: the value a call passes in its hidden
            # slot IS the callee's own MethodInfo, and a stale cell load
            # would have to land on that precise slot by coincidence.
            # Positions at or past the four argument registers decline in
            # the helper (stack homes never appear in the GPR spray).
            for mm in matches:
                if self._methodinfo_slot(mm[1]) == mm[0]:
                    valid.append(mm)
        if not valid:
            return None
        return (valid[0][2], self._spec_md(valid[0][1]), valid[0][0])

    def _methodinfo_slot(self, spec_index):
        """GPR slot index where the hidden MethodInfo* argument belongs.

        The hidden argument travels after the last declared GPR slot:
        the hidden sret buffer, then the instance receiver, then every
        by-value non-float parameter (floats travel in XMM and occupy no
        GPR slot -- same classification `_shared_slot_classes` uses). A
        slot at or beyond the four argument registers is a stack home the
        GPR spray can never show, and an unreadable row declines.
        """
        md = self._spec_md(spec_index)
        if md is None:
            return None
        m2 = self.meta.methods[md]
        rt3 = self.il.types[m2.return_type] \
            if 0 <= m2.return_type < len(self.il.types) else None
        try:
            slot = int(self.il.returns_sret(rt3)) + (0 if m2.is_static else 1)
            for p in self.meta.method_params(m2):
                if not 0 <= p.type < len(self.il.types):
                    return None
                bits = self.il.types[p.type][1]
                te = (bits >> 16) & 0xFF
                is_float = te in (0x0c, 0x0d) and not ((bits >> 29) & 1)
                if not is_float:
                    slot += 1
        except Exception:
            return None
        return slot if slot < len(ARG_REGS) else None

    def _tail_trim_stale(self, args, arg_exprs):
        """Drop trailing placeholder/stale tail arguments (fix-58 mirror).

        A tail call's argument registers must be written at the jump: a
        trailing slot still holding its entry-seed/clobber unknown (or
        never written at all) carries no argument. `_call` trims exactly
        these; tails never did. Both lists stay parallel (tails carry no
        appended XMM tail, unlike `_call`). -- fix 94
        """
        try:
            width = len(ARG_REGS)
        except Exception:
            width = 4
        unk = [(a is not None and getattr(a, '_unk', False))
               for a in (arg_exprs or [])[:width]]
        while args and (args[-1] == '_'
                        or (len(args) <= len(unk) and unk[len(args) - 1])):
            args.pop()
            if len(arg_exprs or []) > len(args):
                arg_exprs.pop()

    def _shared_arity_cap(self, cands, rty=None):
        """Largest declared argument-slot count across shared-body candidates.

        Batch 21j's proof, factored out of `_call` so tails can trim with
        it too: every candidate names a call into the same compiled
        machine code, so they all consume the same argument registers,
        and the largest declared arity among them -- receiver included,
        plus the hidden sret buffer whenever `rty` is the all-candidates
        consensus return -- bounds the slots the call can use. A
        candidate the registry cannot read is skipped (the inline loop
        this came from bounded only the generic row's index and let a
        malformed method row propagate); `None` means nothing was
        readable and the caller keeps its legacy spelling.
        """
        if not cands:
            return None
        wants = []
        for c in cands:
            m3 = None
            try:
                if c[0] == 'method':
                    if 0 <= c[1] < len(self.meta.methods):
                        m3 = self.meta.methods[c[1]]
                elif c[0] == 'generic':
                    md3 = self.il.method_specs[c[1]][0]
                    if 0 <= md3 < len(self.meta.methods):
                        m3 = self.meta.methods[md3]
            except Exception:
                continue
            if m3 is None:
                continue
            rt3 = self.il.types[m3.return_type] \
                if 0 <= m3.return_type < len(self.il.types) else None
            abi_rt3 = rty if rty is not None else rt3
            wants.append(m3.param_count + (0 if m3.is_static else 1)
                         + int(self.il.returns_sret(abi_rt3)))
        return max(wants) if wants else None

    def _shared_slot_classes(self, cands, rty=None):
        """All-candidate agreement on each argument slot's register class.

        Every candidate names a call into the same compiled machine code,
        so they consume the same argument registers.  `_shared_arity_cap`
        bounds HOW MANY slots that is; this bounds WHICH LANE each slot
        uses -- but only when every candidate is a readable non-generic
        MethodDef that agrees on the class of every slot: 'g' for the
        receiver, the hidden sret buffer, integers, pointers and byrefs,
        'x' for a by-value float/double parameter (R4/R8).  A generic
        spec, an unreadable row, or any disagreement returns None and the
        caller keeps the raw GPR-first spelling.  The hidden sret buffer
        is classified exactly like `_shared_arity_cap` does when `rty` is
        the consensus return, so the two agree on the slot count.
        """
        if not cands:
            return None
        sigs = []
        for c in cands:
            if c[0] != 'method' or not 0 <= c[1] < len(self.meta.methods):
                return None
            m3 = self.meta.methods[c[1]]
            rt3 = self.il.types[m3.return_type] \
                if 0 <= m3.return_type < len(self.il.types) else None
            abi_rt3 = rty if rty is not None else rt3
            cls = []
            if not m3.is_static:
                cls.append('g')          # receiver in the first free GPR
            if self.il.returns_sret(abi_rt3):
                cls.append('g')          # hidden return buffer in RCX
            for p in self.meta.method_params(m3):
                if not 0 <= p.type < len(self.il.types):
                    return None
                bits = self.il.types[p.type][1]
                te = (bits >> 16) & 0xFF
                is_float = te in (0x0c, 0x0d) and not ((bits >> 29) & 1)
                cls.append('x' if is_float else 'g')
            sigs.append(''.join(cls))
        if len(set(sigs)) != 1:
            return None
        return sigs[0]

    def _shared_positional_args(self, args, classes):
        """Rebuild a shared body's printed arguments by ABI position.

        `args` is the raw GPR-first spray with any tracked XMM values
        appended, so truncating it to the all-candidates arity cap prints
        the stale RCX value where a float parameter lives and drops the
        real XMM argument (mi 20081: the `op_Implicit` triple at
        0x182da54f0 takes one float; the `mulss xmm0,xmm0` square leaf
        0x1826e1660 likewise).  With `_shared_slot_classes` proving every
        candidate agrees on the class sequence, position k is XMMk when
        classes[k] == 'x' and the k-th GPR slot otherwise.  An untracked
        slot prints the same `_` placeholder the raw path uses.
        """
        xmm = getattr(self, '_xmm_pending', None) or []
        out = []
        for k, cls in enumerate(classes):
            if cls == 'x':
                xe = None
                for kk, e in xmm:
                    if kk == k:
                        xe = e
                        break
                out.append(xe.text if xe is not None and xe.text else '_')
            else:
                out.append(args[k] if k < len(args) else '_')
        return out

    def _shared_tail_keep(self, target, args):
        """How many arguments an unresolved shared-body tail may print.

        `_call` bounds every ambiguous shared body's list by the largest
        declared arity among its candidates (batch 21j); tails printed the
        whole register spray instead, so one VA rendered `(x)` when called
        and `(x, 0)` when tail-jumped, though both name the same compiled
        code. Reuse that proof here, narrowly: only a trailing run of
        literal zeros is dropped -- the plumbing value a shared forwarder
        wrote into a register no candidate declares (`xor edx,edx` / `mov
        r8d,0` right ahead of the jmp), which is never something the
        source wrote. A non-zero trailing argument keeps today's spelling,
        so a registry-missed sharer whose extra register really is read
        (probed: List`1.CopyTo's R8 at 0x180df9c30) is untouched.
        Returns the keep count, or None to leave the list alone.
        """
        cands = self.il.addr_candidates.get(target) if target else None
        if not cands or len(cands) < 2 or len(args) <= 1:
            return None
        cap = self._shared_arity_cap(cands)
        if cap is None or not 0 < cap < len(args):
            return None
        for i in range(cap, min(len(args), len(ARG_REGS))):
            if args[i] != '0':
                return None
        return cap

    # -- round 8: the PROVED generic instantiation, never the fabricated
    #    placeholder -----------------------------------------------------
    def _note_inst_channel(self, channel, spec_index):
        """Record one proved site in the per-image channel census.

        The audit requires the channel to be named per site.  A census on
        the image (not on the lifter, which resets every method) lets a
        whole-tree measurement state how many sites each channel proved
        without depending on rendering order.
        """
        try:
            c = self.il.__dict__.setdefault('_inst_channels', {})
            c[channel] = c.get(channel, 0) + 1
        except Exception:
            pass

    def _spec_for_rendered_name(self, md, name):
        """The one MethodSpec of `md` that renders `name`, or None.

        Tails reach `_tail_generic_call` with the already-rendered name and
        no spec index (the insn-side generic branch keeps its own), so the
        printed row has to be recovered from the name.  Two siblings cannot
        render identically unless their instantiations are identical, and
        ambiguity declines rather than picking one.
        """
        if md is None or not name:
            return None
        sibs = getattr(self.il, 'method_spec_siblings', None)
        if sibs is None:               # lightweight doubles omit the census
            return None
        hit = None
        for sib in sibs(md):
            try:
                if self.il.generic_method_name(sib) != name:
                    continue
            except Exception:
                return None
            if hit is not None and hit != sib:
                return None
            hit = sib
        return hit

    def _proved_inst_spec(self, printed_si, callee_md, arg_exprs, tail=False,
                          args=None):
        """(spec index, channel) that PROVES a placeholder-rendered instantiation.

        The printed argument list is `System.Object` only where IL2CPP shared
        one compiled body across reference-type instantiations and wrote its
        canonical row into the spec (docs/audit-object-instantiation-r7.md).
        Two channels are used, in the audit's ranked order:

        C2 -- the call's own hidden instantiation argument.  IL2CPP passes the
              exact `RuntimeMethod*` for a shared instantiation as a hidden
              argument; `_tail_hidden_generic` and `_call` already use that
              identity for DISPATCH, but nothing consulted it when the call
              text was rendered, which is why 154 `GetOrAddComponent<object>`
              sites printed the canonical row while the very next argument
              held `GetOrAddComponent<AsyncAwakeTrigger>`.  The proof: an
              argument whose `_usg_idx` names a spec of the SAME MethodDef,
              whose rendered text is exactly that argument's text, whose
              method instantiation is closed and placeholder-free, whose
              class rows are the printed spec's own, and which sits in the
              ABI's hidden-instantiation slot (or trails every written
              argument -- `_inst_identity_position`, the discipline
              `_tail_hidden_generic` already ground-truthed).

        Only the TAIL seam needs this: `_call` already replaces a shared
        body's spec with the one its hidden argument names (with its own
        RCX-position guard), and that replacement feeds the same
        `candidate_return_type`/`_call_instantiation_args` typing seams.
        The tail seam renders `generic_method_name(info[1])` directly and
        never consulted the argument, which is where the 154 sites printed
        the canonical row.

        C3 -- consumer-type narrowing, TAIL sites only.  A tail jump hands the
              callee's result straight to the caller, so a callee returning
              exactly its own generic parameter is instantiated with a type
              that converts to the caller's declared return type; exactly one
              sibling spec may satisfy that (`unique_inst_sibling`'s
              base-chain gate), otherwise the consumer names a base of
              several instantiations and the site declines.

        C1 (the argument position) is NOT used.  With a parameter declared
        exactly `T`, C# inference from a `Tween`-typed argument accepts any
        sibling argument that is `Tween` or one of its BASES, and the recorded
        sibling set does not say which the source wrote -- measured on the
        survivors fixture, `SetTarget<T>(T, object)` owns 15 distinct
        arguments with several of them in one base chain, so an
        argument-position rule resolves nothing that C2 does not already
        prove.  See docs/audit-object-instantiation-r7.md and the round-8
task record (t61) for the measurement.

        Returns None -- today's `<object>` text, byte-identically -- when no
        channel proves the list.
        """
        if printed_si is None or callee_md is None:
            return None
        try:
            ords = self.il.placeholder_ordinals(printed_si)
        except Exception:
            return None
        if not ords:
            return None                       # already the metadata's answer
        specs = self.il.method_specs
        gname = getattr(self.il, 'generic_method_name', None)
        arms = INST_PROOF_ARMS
        # ---- C2: the call's own hidden instantiation argument ----------
        if 'C2' in arms and gname is not None:
            for i, ae in enumerate(arg_exprs or ()):
                si = getattr(ae, '_usg_idx', None) if ae is not None else None
                if si is None or si == printed_si:
                    continue
                txt = getattr(ae, 'text', None)
                if not txt or not (0 <= si < len(specs)):
                    continue
                try:
                    if specs[si][0] != callee_md:
                        continue
                    if not self.il.spec_inst_proved(si):
                        continue
                    if not self.il.spec_class_args_match(si, printed_si):
                        continue
                    if gname(si) != txt:
                        continue
                    if not self._inst_identity_position(si, i, args, arg_exprs):
                        continue
                except Exception:
                    continue
                return (si, 'C2')
        # ---- C3: consumer narrowing at a tail call ---------------------
        if tail and len(ords) == 1 and 'C3' in arms:
            try:
                return self._inst_consumer_spec(printed_si, callee_md, ords[0])
            except Exception:
                return None
        return None

    def _inst_identity_position(self, si, index, args, arg_exprs):
        """Whether the hidden instantiation really travels at `index`.

        The same two disciplines `_tail_hidden_generic` ground-truthed:
        the ABI's own slot for the hidden MethodInfo (one past the last
        declared GPR slot), or else a TRAILING identity -- no written,
        non-placeholder argument after it.  An identity anywhere else is
        stale register spray, and printing its type argument would name a
        different instantiation than the one this call receives.
        """
        try:
            slot = self._methodinfo_slot(si)
        except Exception:
            slot = None
        if slot is not None and slot == index:
            return True
        for k in range(index + 1, len(arg_exprs or ())):
            if k < len(args or ()) and (not args[k] or not args[k].strip()
                                        or args[k] == '_'):
                continue
            e = arg_exprs[k]
            if e is not None and not getattr(e, '_unk', False):
                return False
        return True

    def _inst_consumer_spec(self, printed_si, callee_md, ordinal):
        """C3: the sibling spec a TAIL's consumer type uniquely names."""
        m = getattr(self, '_current_method', None)
        if m is None or not (0 <= m.return_type < len(self.il.types)):
            return None
        want = self.il.types[m.return_type]
        if self.il._closed_type_key(want) is None:
            return None
        callee = self.meta.methods[callee_md]
        if not (0 <= callee.return_type < len(self.il.types)):
            return None
        crt = self.il.types[callee.return_type]
        if ((crt[1] >> 16) & 0xFF) != 0x1e or ((crt[1] >> 29) & 1):
            return None                        # returns something other than `T`
        if not (0 <= crt[0] < len(self.meta.generic_parameters)):
            return None
        if self.meta.generic_parameters[crt[0]][4] != ordinal:
            return None                        # not the placeholder's parameter
        sib = self.il.unique_inst_sibling(printed_si, ordinal, want)
        if sib is None:
            return None
        return (sib, 'C3')

    def _tail_generic_call(self, tg_name, tg_md, args, arg_exprs):
        """Render a tail resolved through its hidden instantiation argument.

        Signature-trimmed via `_tail_method_args` and instance-folded
        exactly like a resolved method tail, but named for the true
        generic instantiation instead of the shared marker. A resolved
        constructor takes the initializer pseudo-form (`this..ctor` /
        `base..ctor`) the emitter promotes -- a single-dot `this.ctor`
        would be dead legacy text no pass owns. Returns (call_text,
        method). -- fix 94

        Round 8: the NAME may come from a spec whose method instantiation is
        IL2CPP's canonical `System.Object` placeholder.  Before rendering,
        `_proved_inst_spec` asks the ranked channels for the recorded
        instantiation (C2: the hidden instantiation argument this tail
        already carries; C3: the consumer type a tail hands the result to)
        and, when one proves it, the name is re-rendered from THAT spec.
        Only the type argument changes: the argument list is built from the
        same `args`/`arg_exprs` either way, so a site that fails its proof
        keeps today's text byte-identically.
        """
        m2 = self.meta.methods[tg_md]
        self._inst_proof = None
        _pspec = self._spec_for_rendered_name(tg_md, tg_name)
        if _pspec is not None:
            _pr = self._proved_inst_spec(_pspec, tg_md, arg_exprs, tail=True,
                                         args=args)
            if _pr is not None:
                self._inst_proof = (_pr[1], _pr[0], _pspec)
                self._note_inst_channel(_pr[1], _pr[0])
                try:
                    tg_name = self.il.generic_method_name(_pr[0])
                except Exception:
                    self._inst_proof = None
        init_kind = self._constructor_initializer_kind(
            m2, arg_exprs[0] if arg_exprs else None)
        if init_kind is not None:
            targs = self._tail_method_args(tg_md, args, arg_exprs)
            return ('%s..ctor(%s)' % (init_kind, ', '.join(targs[1:])), m2)
        targs = self._tail_method_args(tg_md, args, arg_exprs)
        if not m2.is_static and targs and targs[0] != '?' \
                and (targs[0] == 'this' or '.' in targs[0]
                     or _BARE_TOKEN_RX.match(targs[0])
                     or (_recv_shaped(targs[0])
                         and not m2.name.startswith('.'))):
            base = m2.name.rpartition('.')[2] if '.' in m2.name else m2.name
            return ('%s.%s(%s)' % (_recv_fold(targs[0]), base, ', '.join(targs[1:])), m2)
        return ('%s(%s)' % (tg_name, ', '.join(targs)), m2)

    def _tail_subst_closed(self, ty, spec):
        """Closed type tuple for one signature type under a MethodSpec.

        Single-level VAR/MVAR substitution through the spec's class
        (0x13) or method (0x1e) instantiation, mirroring
        `candidate_return_type` including byref preservation; anything
        else passes through for `_closed_type_key` gating (nested-open
        and unreadable rows gate to None there). Any failure declines
        with None. -- fix 100

        Round 8: `spec` is the spec the SITE printed, and for a shared
        instantiation that row's method arguments are the canonical
        `System.Object` placeholder -- substituting it turns the callee's
        own `T` into `object`, which is the CS0266/CS1503 half of the
        `<object>` defect.  When `_tail_generic_call` just proved a better
        spec for this very site, the signature substitutes through the
        PROVEN rows: the printed name and the printed type then come from
        one fact.  A site with no proof keeps today's answer.
        """
        try:
            if spec is not None and ty is not None and isinstance(ty, tuple) and len(ty) == 2:
                te = (ty[1] >> 16) & 0xFF
                if te in (0x13, 0x1e) and 0 <= ty[0] < len(self.meta.generic_parameters):
                    ordinal = self.meta.generic_parameters[ty[0]][4]
                    _pr = getattr(self, '_inst_proof', None)
                    if _pr is not None and 0 <= _pr[2] < len(self.il.method_specs) \
                            and spec is self.il.method_specs[_pr[2]]:
                        spec = self.il.method_specs[_pr[1]]
                    inst = spec[1] if te == 0x13 else spec[2]
                    args = self.il._method_spec_type_args(inst)
                    actual = args[ordinal] if args is not None and 0 <= ordinal < len(args) else None
                    if actual is None:
                        return None
                    return (actual[0], (actual[1] & ~(1 << 29)) | (ty[1] & (1 << 29)))
            return ty
        except Exception:
            return None

    def _call_instantiation_args(self, info, mi, recv, name):
        """(class_args, method_args) proved by THIS call's own instantiation.

        A generic member's declarations name the DEFINITION's parameters
        (`T`, `TValue`, `IEnumerable<TSource>`), and a call site already
        knows the instantiation: it is the MethodSpec the call itself
        prints (`Pause<Sequence>`, `Select<Token, Token>`). `_hint_arg_types`
        records those declared parameter types as type evidence for bare
        tokens and stack homes, so on a non-generic consumer that evidence
        used to become the consumer's declaration -- `T value1` in a method
        with no `T` in scope, which is CS0246.

        Evidence, and nothing else:
          * the resolved MethodSpec's own class (0x13) and method (0x1e)
            type argument rows -- accepted only while the rendered name is
            exactly that spec's generic name, so a shared body that merely
            owns a first candidate contributes nothing;
          * for a direct call whose declaring type IS the receiver's closed
            GENERICINST definition, that receiver's own arguments (the same
            proof `_recv_member_ty` uses for field types).
        Never a name match, never "the only closed type in scope", never a
        guess: unreadable rows, an open argument, a different definition or
        an unknown receiver decline to `(None, None)`, and the consumer
        keeps today's open spelling byte-identically.
        """
        class_args = method_args = None
        try:
            if info is not None and info[0] == 'generic' \
                    and 0 <= info[1] < len(self.il.method_specs):
                spec = self.il.method_specs[info[1]]
                if name is not None and name == self.il.generic_method_name(info[1]):
                    class_args = self.il._method_spec_type_args(spec[1])
                    method_args = self.il._method_spec_type_args(spec[2])
            elif mi is not None and 0 <= mi < len(self.meta.methods) \
                    and recv is not None:
                m = self.meta.methods[mi]
                td_idx = m.declaring
                if not (0 <= td_idx < len(self.meta.typedefs)):
                    return (None, None)
                if self.meta.typedefs[td_idx].generic_container == -1:
                    return (None, None)
                if self._td_of(recv.ty) != td_idx:
                    return (None, None)
                class_args = self._generic_class_args(recv.ty)
        except Exception:
            return (None, None)
        if not class_args:
            class_args = None
        if not method_args:
            method_args = None
        return (class_args, method_args)

    def _tail_sig_key(self, cand):
        """Canonical rendering key for one shared-tail candidate.

        Two candidates share a key only if the resolved-tail renderer
        prints them identically from the same call-site state (same
        name text, staticness, closed parameter types, callee
        voidness). Anything unrenderable -- unreadable rows, unbound
        VARs (open generic definitions need receiver instantiation, a
        separate proof), unknown names, generic owners on static
        method candidates (the bare owner spelling would drop `<T>`) --
        declines with None, so it can only ever block a resolution,
        never join one. -- fix 100
        """
        try:
            kind = cand[0]
        except Exception:
            return None
        try:
            if kind == 'method':
                mi = cand[1]
                m = self.meta.methods[mi]
                owner = self.meta.typedefs[m.declaring] if 0 <= m.declaring < len(self.meta.typedefs) else None
                if owner is None or m.generic_container != -1 or owner.generic_container != -1:
                    return None
                nm = self._info_name(('method', mi))
                if nm is None:
                    return None
                pkeys = []
                for p in self.meta.method_params(m):
                    if not (0 <= p.type < len(self.il.types)):
                        return None
                    k = self.il._closed_type_key(self.il.types[p.type])
                    if k is None:
                        return None
                    pkeys.append(k)
                rti = m.return_type
                rty = self.il.types[rti] if 0 <= rti < len(self.il.types) else None
                void = rty is not None and ((rty[1] >> 16) & 0xFF) == 0x01
                return (('m', nm, bool(m.is_static), tuple(pkeys), bool(void)), ('method', mi))
            if kind == 'generic':
                si = cand[1]
                spec = self.il.method_specs[si]
                md = self._spec_md(si)
                if md is None:
                    return None
                m = self.meta.methods[md]
                nm = self.il.generic_method_name(si)
                if nm is None:
                    return None
                pkeys = []
                for p in self.meta.method_params(m):
                    if not (0 <= p.type < len(self.il.types)):
                        return None
                    ty = self._tail_subst_closed(self.il.types[p.type], spec)
                    if ty is None:
                        return None
                    k = self.il._closed_type_key(ty)
                    if k is None:
                        return None
                    pkeys.append(k)
                rti = m.return_type
                rty = self.il.types[rti] if 0 <= rti < len(self.il.types) else None
                void = rty is not None and ((rty[1] >> 16) & 0xFF) == 0x01
                return (('g', nm, md, bool(m.is_static), tuple(pkeys), bool(void)), ('generic', nm, md))
            return None
        except Exception:
            return None

    def _shared_tail_return_target(self, cands):
        """Resolve an ambiguous shared tail by the caller's return type.

        A `return <call>` tail delivers the callee's value as the
        caller's own, so the true callee's closed, spec-inflated return
        must equal the caller's exact metadata return. Keep nothing on
        speculation: open or unreadable candidate returns decline the
        whole resolution (a fully-closed-or-decline rule -- an unbound
        row might be the true callee), closed mismatches drop, and only
        one distinct rendering (`_tail_sig_key`) across every survivor
        resolves, in the render form the existing resolved-tail
        emitters consume (`('method', mi)` for the `info` path,
        `('generic', name, md)` for `_tail_generic_call`). Decline on
        void callers (fix 95 owns voids, where a value filter is both
        vacuous and unsound), on open or unknown caller returns, on
        empty or split survivors, and on any non-method/generic row.
        Never invents a name: winners always come from the listed set,
        and identical renderings make the pick unobservable. -- fix 100
        """
        try:
            m = getattr(self, '_current_method', None)
            if m is None or self._caller_is_void():
                return None
            il = self.il
            crt = il.types[m.return_type] if 0 <= m.return_type < len(il.types) else None
            ckey = il._closed_type_key(crt)
            if ckey is None:
                return None
            keys = []
            for c in cands:
                try:
                    kind = c[0]
                except Exception:
                    return None
                if kind == 'method':
                    cm = self.meta.methods[c[1]]
                    rt = il.types[cm.return_type] if 0 <= cm.return_type < len(il.types) else None
                elif kind == 'generic':
                    si = c[1]
                    spec = il.method_specs[si]
                    md = self._spec_md(si)
                    if md is None:
                        return None
                    cm = self.meta.methods[md]
                    rt = self._tail_subst_closed(
                        il.types[cm.return_type] if 0 <= cm.return_type < len(il.types) else None, spec)
                    if rt is None:
                        return None
                else:
                    return None
                if rt is None:
                    return None
                try:
                    rkey = il._closed_type_key(rt)
                except Exception:
                    return None
                if rkey is None:
                    return None
                if rkey != ckey:
                    continue
                built = self._tail_sig_key(c)
                if built is None:
                    return None
                keys.append(built)
            if not keys:
                return None
            first = keys[0][0]
            if any(k != first for k, _r in keys):
                return None
            return keys[0][1]
        except Exception:
            return None

    _IMM_KINDS = (OpKind.IMMEDIATE8, OpKind.IMMEDIATE8TO16,
              OpKind.IMMEDIATE8TO32, OpKind.IMMEDIATE8TO64,
              OpKind.IMMEDIATE16, OpKind.IMMEDIATE32, OpKind.IMMEDIATE64)

    def _is_class_init_twin(self, va):
        """The out-of-line copy of the class-init fast path the compiler
        usually inlines: `cmp dword [rcx+0E4h],0; je <export>; ret`.
        Tail-jmps land here far more often than calls, so the init census
        misses it; check lazily and memoize."""
        c = self._twin_cache
        if va in c:
            return c[va]
        ex = self._cls_init_export
        res = False
        if ex and self.bin.is_exec_va(va):
            code = self.bin.read(va, 16)
            if code:
                try:
                    dec5 = Decoder(64, code, DecoderOptions.NONE)
                    dec5.ip = va
                    ins0 = next(iter(dec5))
                    ins1 = next(iter(dec5))
                    if ins0.mnemonic == Mnemonic.CMP \
                            and ins0.op0_kind == OpKind.MEMORY \
                            and ins0.memory_base == IReg.RCX \
                            and ins0.memory_displacement == 0xE4 \
                            and ins0.op1_kind in self._IMM_KINDS \
                            and ins1.mnemonic in (Mnemonic.JE, Mnemonic.JNE) \
                            and ins1.op0_kind == OpKind.NEAR_BRANCH64 \
                            and ins1.near_branch_target == ex:
                        res = True
                except Exception:
                    pass
        c[va] = res
        return res

    def _is_stack_probe(self, va):
        """True when VA is the MSVC stack probe (__chkstk). Three call
        shapes share one callee on this corpus (1,094 sites / 392 method
        extents, work/probe_census.py): the constant big-frame prologue
        `mov eax,imm; call; sub rsp,rax`, and the dynamic-alloca twins
        `mov rax,r8; call; sub rsp,r8` / `and rax,~0xF; call; sub rsp,rax`.
        Identified by SIGNATURE -- a gs-relative TEB stack read plus the
        1-byte [r11] page-touch store -- so a different build's chkstk
        address still matches; memoized per VA."""
        c = getattr(self, '_probe_va_cache', None)
        if c is None:
            c = self._probe_va_cache = {}
        if va in c:
            return c[va]
        res = False
        try:
            if va and self.bin.is_exec_va(va) \
                    and not self.il.addr_to_method.get(va) \
                    and not self.il.addr_candidates.get(va):
                code = self.bin.read(va, 96)
                if code:
                    d = Decoder(64, code, DecoderOptions.NONE)
                    d.ip = va
                    saw_gs = saw_touch = False
                    for pin in d:
                        if pin.memory_segment == IReg.GS:
                            saw_gs = True
                        if pin.mnemonic == Mnemonic.MOV \
                                and pin.op0_kind == OpKind.MEMORY \
                                and pin.memory_base == IReg.R11 \
                                and int(pin.memory_size) == 1 \
                                and pin.op1_kind in IMM_OPS \
                                and pin.immediate(1) == 0:
                            saw_touch = True
                        if saw_gs and saw_touch:
                            res = True
                            break
        except Exception:
            res = False
        c[va] = res
        return res

    def _shared_static_arg_target(self, cands, arg_exprs):
        """Resolve only the identical-ABI, one-struct-argument static case.

        A LayerMask argument distinguishes op_Implicit(LayerMask) from the
        folded int/uint/other-struct identity functions. All candidates must
        consume exactly one GPR value and return one GPR value: otherwise a
        typed RCX may just be stale beside a float argument or a hidden sret
        buffer. Generic, pointer, receiver and stack-argument cases stay
        unresolved. Match metadata identity, never a printed name or arity.
        """
        if not cands or not arg_exprs:
            return None
        actual = arg_exprs[0]
        ty = actual.ty if actual is not None else None
        if ty is None or actual._unk or actual.kind in ('ptr', 'klass', 'usage') \
                or (actual.text or '').startswith('&'):
            return None
        if self.il._type_enum(ty) != 0x11 or (ty[1] >> 29) & 1:
            return None
        ti = self._td_of(ty)
        if ti is None or not self.meta.typedefs[ti].is_valuetype:
            return None
        scalar = {0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
                  0x08, 0x09, 0x0a, 0x0b, 0x11}
        hits = []
        for kind, mi in cands:
            if kind != 'method' or not 0 <= mi < len(self.meta.methods):
                return None
            method = self.meta.methods[mi]
            if not method.is_static or method.param_count != 1:
                return None
            params = list(self.meta.method_params(method))
            if len(params) != 1 or not 0 <= params[0].type < len(self.il.types) \
                    or not 0 <= method.return_type < len(self.il.types):
                return None
            pt, rt = self.il.types[params[0].type], self.il.types[method.return_type]
            for candidate_ty in (pt, rt):
                if self.il._type_enum(candidate_ty) not in scalar \
                        or (candidate_ty[1] >> 29) & 1 \
                        or self.il.returns_sret(candidate_ty):
                    return None
            # Field/parameter attributes live in the low 16 bits; they
            # differ without changing the underlying Il2CppType identity.
            if pt[0] == ty[0] and self.il._type_enum(pt) == 0x11:
                hits.append(('method', mi))
        return hits[0] if len(hits) == 1 else None

    def _shared_static_signature_target(self, cands, arg_exprs):
        """Select one static owner from exact typed GPR arguments.

        Only a common, non-sret, non-generic ABI is considered. Unknown
        operands give no evidence; known operands must all fit a candidate's
        declared parameter types. Class arguments may match ancestors, so a
        derived operand cannot silently prefer an overload on that class.
        """
        if not cands or not arg_exprs:
            return None
        evidence = []
        strong = False
        for i, expr in enumerate(arg_exprs[:4]):
            if expr is None or expr._unk or expr.ty is None \
                    or not expr.text or expr.text in ('0', 'null', '_'):
                continue
            if expr.kind in ('ptr', 'klass', 'usage') \
                    or expr.text.startswith('&') or (expr.ty[1] >> 29) & 1:
                return None
            te = self.il._type_enum(expr.ty)
            if te not in (0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
                          0x08, 0x09, 0x0a, 0x0b, 0x0e, 0x11, 0x12,
                          0x18, 0x19):
                return None
            evidence.append((i, expr.ty))
            strong |= te in (0x0e, 0x11, 0x12)
        if not strong:
            return None
        methods = []
        arity = None
        for kind, mi in cands:
            if kind != 'method' or not 0 <= mi < len(self.meta.methods):
                return None
            method = self.meta.methods[mi]
            if not method.is_static or method.generic_container != -1 \
                    or not 1 <= method.param_count <= 4 \
                    or not 0 <= method.return_type < len(self.il.types) \
                    or self.il.returns_sret(self.il.types[method.return_type]):
                return None
            if arity is None:
                arity = method.param_count
            elif arity != method.param_count:
                return None
            params = list(self.meta.method_params(method))
            if len(params) != arity:
                return None
            ptys = []
            for p in params:
                if not 0 <= p.type < len(self.il.types):
                    return None
                pt = self.il.types[p.type]
                pte = self.il._type_enum(pt)
                if (pt[1] >> 29) & 1 or pte in (
                        0x0f, 0x10, 0x0c, 0x0d, 0x13, 0x15, 0x1c):
                    return None
                # Object accepts any reference (and boxed values), while
                # interface compatibility needs the implemented-interface
                # table. Neither may be excluded by an exact argument type.
                if pte == 0x12:
                    tds = getattr(self.meta, 'typedefs', ())
                    find_object = getattr(self.il, '_system_object_td', None)
                    object_td = find_object() if find_object is not None else None
                    if not 0 <= pt[0] < len(tds) \
                            or getattr(tds[pt[0]], 'flags', 0) & 0x20 \
                            or pt[0] == object_td:
                        return None
                ptys.append(pt)
            methods.append((kind, mi, ptys))
        if any(i >= arity for i, _ in evidence):
            return None
        hits = []
        for kind, mi, ptys in methods:
            matches = True
            for i, actual in evidence:
                expected = ptys[i]
                ate, pte = self.il._type_enum(actual), self.il._type_enum(expected)
                if ate == pte and actual[0] == expected[0]:
                    continue
                if ate == 0x12 and pte == 0x12:
                    chain = self.il.base_chain_tds(actual[0])
                    if expected[0] in chain:
                        continue
                matches = False
                break
            if matches:
                hits.append((kind, mi))
        return hits[0] if len(hits) == 1 else None

    def _shared_same_render_target(self, cands):
        """Collapse method-only twins that render identically.

        When every candidate is a non-generic MethodDef with the same
        rendered owner-qualified name, the same static/instance shape,
        the same exact parameter types and the same return, the emitted
        call text, arity trim and result type are identical no matter
        which row is picked -- choosing the first is unobservable, not
        a guess at identity. Constructors, generic methods, sret
        returns and mixed generic specs all decline; anything else
        keeps today's honest shared-body marker.
        """
        if not cands or len(cands) < 2:
            return None
        names = set()
        sigs = set()
        first = None
        for kind, mi in cands:
            if kind != 'method' or not 0 <= mi < len(self.meta.methods):
                return None
            m = self.meta.methods[mi]
            if m.name in ('.ctor', '.cctor') or m.generic_container != -1:
                return None
            if not 0 <= m.declaring < len(self.meta.typedefs):
                return None
            if not 0 <= m.return_type < len(self.il.types):
                return None
            if self.il.returns_sret(self.il.types[m.return_type]):
                return None
            nm = self._info_name(('method', mi))
            if nm is None:
                return None
            names.add(nm)
            if len(names) > 1:
                return None
            try:
                ptypes = tuple(p.type for p in self.meta.method_params(m))
            except Exception:
                return None
            sigs.add((m.name, m.is_static, ptypes, m.return_type))
            if len(sigs) > 1:
                return None
            if first is None:
                first = ('method', mi)
        if len(names) != 1 or len(sigs) != 1:
            return None
        return first

    def _shared_sret_receiver_target(self, cands, arg_exprs):
        """Prove the two-pointer Win64 shared-body family, never from RCX.

        RCX is the return buffer, RDX the receiver (or a static pointer
        parameter). Every owner must return a *known*, equally-sized sret
        value and consume exactly that one source pointer. A unique exact
        pointee identity then selects the owner. Unknown/generic layouts,
        by-value statics and duplicate matches keep the shared marker.
        Stack LEAs carry their type in slot_types, not in Expr.ty.
        """
        if not cands or len(arg_exprs) < 2:
            return None
        buf, source = arg_exprs[:2]
        for arg in (buf, source):
            if arg is None or arg._unk or arg.kind in ('klass', 'usage') \
                    or not (arg.text or '').startswith('&') \
                    or not _REFARG_RX.fullmatch(arg.text[1:]):
                return None
        tok = source.text[1:]
        evidence = [source.ty, getattr(self, 'slot_types', {}).get(tok),
                    getattr(self, '_type_hints', {}).get(tok)]
        keys = {(ty[0], self.il._type_enum(ty)) for ty in evidence if ty is not None}
        if len(keys) != 1:
            return None
        actual = next(iter(keys))
        if actual[1] not in (0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
                             0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x11):
            return None
        hits, sizes = [], set()
        for kind, mi in cands:
            if kind != 'method' or not 0 <= mi < len(self.meta.methods):
                return None
            method = self.meta.methods[mi]
            if method.generic_container != -1 \
                    or not 0 <= method.declaring < len(self.meta.typedefs) \
                    or not 0 <= method.return_type < len(self.il.types):
                return None
            owner = self.meta.typedefs[method.declaring]
            if owner.generic_container != -1:
                return None
            rt = self.il.types[method.return_type]
            if self.il._type_enum(rt) != 0x11 or not self.il.returns_sret(rt):
                return None
            size = self.il.value_type_size(rt[0])
            if size is None or size <= 0:
                return None
            sizes.add(size)
            if len(sizes) != 1:
                return None
            params = list(self.meta.method_params(method))
            if method.is_static:
                if method.param_count != 1 or len(params) != 1 \
                        or not 0 <= params[0].type < len(self.il.types):
                    return None
                pt = self.il.types[params[0].type]
                if (pt[1] >> 29) & 1:
                    pointee = (pt[0], pt[1] & ~(1 << 29))
                elif self.il._type_enum(pt) in (0x0f, 0x10):
                    pointee = self.il.type_from_ptr(pt[0])
                else:
                    return None
                if pointee is None or self.il._type_enum(pointee) not in (
                        0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08,
                        0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x11):
                    return None
                expected = (pointee[0], self.il._type_enum(pointee))
            else:
                if method.param_count != 0 or params or not owner.is_valuetype:
                    return None
                expected = (method.declaring, 0x11)
            if expected == actual:
                hits.append((kind, mi))
        return hits[0] if len(hits) == 1 else None

    def _legacy_shared_receiver_chain(self, recv_td):
        """The pre-Review-84 chain used by the broad shared-call heuristic.

        IL2CPP_TYPE_OBJECT support completes base_chain_tds, but System.Object
        was absent from derived receivers when that heuristic was designed.
        Keep that old specificity here; constructor proof uses the complete
        chain separately. An actual System.Object receiver still retains it.
        """
        if recv_td is None:
            return set()
        chain = set(self.il.base_chain_tds(recv_td))
        find_object = getattr(self.il, '_system_object_td', None)
        object_td = find_object() if find_object is not None else None
        if object_td is not None and recv_td != object_td:
            chain.discard(object_td)
        return chain

    def _shared_object_receiver_target(self, cands, recv):
        """Resolve Object's method only when every other owner is excluded.

        The broad receiver heuristic omits Object because it would make an
        unrelated typed receiver look like a match. Here the full candidate
        set is checked: each owner has the same parameterless instance ABI,
        and exactly one belongs to the receiver's complete base chain.
        """
        if recv is None or recv._unk or recv.ty is None or not cands:
            return None
        if (recv.ty[1] >> 29) & 1 or self.il._type_enum(recv.ty) != 0x12:
            return None
        td = self._td_of(recv.ty)
        find_object = getattr(self.il, '_system_object_td', None)
        object_td = find_object() if find_object is not None else None
        if td is None or object_td is None or td == object_td:
            return None
        chain = set(self.il.base_chain_tds(td))
        if object_td not in chain:
            return None
        hits = []
        for kind, mi in cands:
            if kind != 'method' or not 0 <= mi < len(self.meta.methods):
                return None
            method = self.meta.methods[mi]
            if method.is_static or method.param_count != 0 or (
                    method.generic_container != -1):
                return None
            if not 0 <= method.return_type < len(self.il.types):
                return None
            if self.il.returns_sret(self.il.types[method.return_type]):
                return None
            if method.declaring in chain:
                hits.append((kind, mi))
        if len(hits) == 1 and self.meta.methods[hits[0][1]].declaring == object_td:
            return hits[0]
        return None

    def _shared_value_receiver_target(self, cands, recv):
        """Use an exact stack pointee to distinguish folded value-type getters.

        A stack LEA has no Expr.ty; its slot retains the value type. Every
        candidate must use RCX as an instance receiver (never a static
        argument or sret buffer). A MethodSpec with the same declaring
        TypeDef blocks selection until its instantiation is proved.
        """
        if recv is None or recv._unk or recv.kind != 'ptr' \
                or not (recv.text or '').startswith('&') \
                or not _REFARG_RX.fullmatch(recv.text[1:]):
            return None
        tok = recv.text[1:]
        evidence = (recv.ty, getattr(self, 'slot_types', {}).get(tok),
                    getattr(self, '_type_hints', {}).get(tok))
        keys = {(ty[0], self.il._type_enum(ty))
                for ty in evidence if ty is not None}
        if len(keys) != 1:
            return None
        td, enum = next(iter(keys))
        if enum != 0x11 or not 0 <= td < len(self.meta.typedefs) \
                or not self.meta.typedefs[td].is_valuetype \
                or self.meta.typedefs[td].generic_container != -1:
            return None
        hits = []
        for candidate in cands:
            kind, index = candidate
            if kind == 'method':
                mi = index
            elif kind == 'generic':
                specs = getattr(self.il, 'method_specs', ())
                if not 0 <= index < len(specs):
                    return None
                mi = specs[index][0]
            else:
                return None
            if not 0 <= mi < len(self.meta.methods):
                return None
            method = self.meta.methods[mi]
            if method.is_static or not 0 <= method.return_type < len(self.il.types):
                return None
            rty = (self.il.candidate_return_type(candidate)
                   if kind == 'generic' else self.il.types[method.return_type])
            if rty is None or self.il.returns_sret(rty):
                return None
            if method.declaring == td:
                if kind != 'method' or method.generic_container != -1 \
                        or method.param_count != 0:
                    return None
                hits.append(candidate)
        return hits[0] if len(hits) == 1 else None

    def _shared_primitive_equals_target(self, cands, arg_exprs, target):
        """Name a folded primitive `T.Equals(T)` from the call's typed argument.

        Only a candidate whose declared parameter is the argument's primitive
        type (bool/i1/u1/i4/u4) is considered; other overloads sharing the body
        are skipped, including a non-primitive owner whose parameter type does
        not match. A candidate that reaches the owner checks must be a
        non-generic instance `Equals` whose OWN type row (TypeDef.byval) is
        that primitive; any such non-primitive or self-mismatched owner rejects
        the whole address. RCX must carry a native stack slot (`&s_<hex>`),
        and RDX an lvalue-shaped
        expression -- a bare local/parameter, a dotted field chain or one
        index -- whose il2cpp type was proved by metadata; literal constants
        and computed expressions decline. The callee's own bounded native
        body must be exactly `cmp [rcx], r/m ; sete al ; ret` with the width
        of that type, so the slot holds the same scalar T the argument names.
        The argument's type picks one owner; no candidate order, source text,
        sample constant, majority or same-owner VA identity is consulted.
        Anything else keeps `sub_`.
        """
        if not cands or len(cands) < 2 or target is None \
                or not arg_exprs or len(arg_exprs) < 2:
            return None
        recv, arg = arg_exprs[0], arg_exprs[1]
        if recv is None or recv._unk or recv.kind != 'ptr' \
                or not (recv.text or '').startswith('&') \
                or not _RX_16.fullmatch(recv.text[1:]):
            return None
        if arg is None or arg._unk or not arg.ty or len(arg.ty) != 2 \
                or not arg.text or not _REFARG_RX.fullmatch(arg.text) \
                or arg.text in ('true', 'false', 'null') \
                or _int_lit(arg.text) is not None:
            return None
        data, bits = arg.ty
        if (bits >> 29) & 1:
            return None
        enum = (bits >> 16) & 0xFF
        opcode = _PRIM_EQUALS_CMP.get(enum)
        if opcode is None:
            return None
        try:
            code = self.bin.read(target, 6)
        except Exception:
            return None
        if len(code or b'') != 6 or code[0] != opcode or code[1:3] != b'\x11\x0f' \
                or code[3:5] != b'\x94\xc0' or code[5] != 0xC3:
            return None
        hits = []
        for kind, mi in cands:
            if kind != 'method':
                return None
            m = self.meta.methods[mi]
            if m.is_static or m.name != 'Equals' or m.param_count != 1 \
                    or m.generic_container != -1:
                return None
            if not 0 <= m.return_type < len(self.il.types):
                return None
            rt = self.il.types[m.return_type]
            if rt is None or (rt[1] >> 16) & 0xFF != 0x02:
                return None
            ps = self.meta.method_params(m)
            if len(ps) != 1 or not 0 <= ps[0].type < len(self.il.types):
                return None
            pt = self.il.types[ps[0].type]
            if pt is None or (pt[0], (pt[1] >> 16) & 0xFF,
                              (pt[1] >> 29) & 1) != (data, enum, 0):
                # A different primitive overload of the same shared body is
                # an ordinary co-candidate: the argument type selects among
                # them. Only a candidate that claims THIS argument but is not
                # a primitive T.Equals(T) rejects the address below.
                continue
            if not 0 <= m.declaring < len(self.meta.typedefs):
                return None
            td = self.meta.typedefs[m.declaring]
            if not getattr(td, 'is_valuetype', False) or td.generic_container != -1:
                return None
            byval = getattr(td, 'byval', -1)
            if not 0 <= byval < len(self.il.types):
                return None
            oty = self.il.types[byval]
            if oty is None or (oty[0], (oty[1] >> 16) & 0xFF,
                               (oty[1] >> 29) & 1) != (data, enum, 0):
                return None
            hits.append((kind, mi))
        return hits[0] if len(hits) == 1 else None

    # r11-t2: a shared struct getter's receiver is a TYPED ARRAY address,
    # `(<base> + 0xN)`. The base is a live temp/field expression whose own
    # Expr.ty (or _var_types row) is the SZARRAY; no source text or printed
    # name is consulted.
    _RX_TYPED_ARRAY_ADDR = re.compile(
        r'^\(([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*) \+ (0x[0-9a-fA-F]+)\)$')

    def _shared_getter_field_offset(self, target):
        """Native field displacement of a one-load value-type getter, or None.

        The callee body must be exactly `[nop] ; movss xmm0,[rcx+disp] ; ret`
        (int3 padding after the ret is ignored). Any other instruction before
        the ret -- a second load, an effect, a wider/narrower load, an index,
        a different return register -- declines. This is a structural proof of
        which field the getter reads; it never names an owner.
        """
        if not HAVE_ICED or not target or not self.bin.is_exec_va(target):
            return None
        code = self.bin.read(target, 24)
        if not code:
            return None
        dec = Decoder(64, code, DecoderOptions.NONE)
        dec.ip = target
        load = None
        saw_ret = False
        for ins in dec:
            if ins.mnemonic == Mnemonic.NOP and load is None:
                continue
            if ins.mnemonic == Mnemonic.RET:
                saw_ret = True
                break
            if load is not None or ins.mnemonic in (Mnemonic.INT3, Mnemonic.UD2):
                return None
            load = ins
        if not saw_ret or load is None or load.ip - target > 8:
            return None
        if load.mnemonic != Mnemonic.MOVSS \
                or load.op0_kind != OpKind.REGISTER \
                or load.op0_register != IReg.XMM0 \
                or load.op1_kind != OpKind.MEMORY \
                or load.memory_base != IReg.RCX \
                or load.memory_index != IReg.NONE \
                or load.memory_size != 29:   # iced FLOAT32 == 29 (4-byte load)
            return None
        disp = sdisp(load.memory_displacement)
        if disp < 0 or disp > 0x7f:
            return None
        return disp

    def _typed_szarray_element_td(self, base_text):
        """One SZARRAY element TypeDef proven at this base expression.

        Both channels are lift-time type evidence: the temp's declared type
        (_var_types) and any live Expr still carrying the same text. Every
        typed witness must be the same SZARRAY row, or the proof declines.
        """
        elems = set()
        evidence = [getattr(self, '_var_types', {}).get(base_text)]
        evidence.extend(e.ty for e in getattr(self, 'regs', {}).values()
                        if getattr(e, 'text', None) == base_text)
        for ty in evidence:
            if not isinstance(ty, tuple):
                continue
            if (ty[1] >> 29) & 1 or self.il._type_enum(ty) != 0x1d:
                return None
            elem = self.il.type_from_ptr(ty[0])
            if elem is None:
                return None
            td = self._td_of(elem)
            if td is None:
                return None
            elems.add(td)
        if len(elems) != 1:
            return None
        return next(iter(elems))

    def _shared_typed_array_getter_target(self, cands, arg_exprs, target):
        """Pick the one owner of a shared struct getter from typed evidence.

        (a) the receiver base is a live SZARRAY expression -> its element
        TypeDef; (b) the callee reads one field at native `disp`, which the
        value-type +0x10 rule (r10 t1's `_nat`) maps to metadata `disp+0x10`;
        the 0x3c array displacement must also land on an element boundary of
        that exact element size; (c) exactly one candidate is a closed,
        parameterless instance MethodDef whose declaring type IS that element
        type and owns a float field at that metadata offset. Otherwise the
        honest `sub_<va>/*shared body, N candidates*/` marker stays byte for
        byte. Never reads source text, candidate order, printed type names,
        or a pinned address/owner name.
        """
        if not cands or len(cands) < 2 or not arg_exprs:
            return None
        recv = arg_exprs[0]
        if recv is None or recv._unk or recv.kind != 'ptr' or not recv.text:
            return None
        m = self._RX_TYPED_ARRAY_ADDR.fullmatch(recv.text)
        if m is None:
            return None
        base, disp = m.group(1), int(m.group(2), 16)
        elem_td = self._typed_szarray_element_td(base)
        if elem_td is None:
            return None
        owner = self.meta.typedefs[elem_td]
        if not owner.is_valuetype or owner.generic_container != -1:
            return None
        size = self.il.value_type_size(elem_td)
        if size is None or size <= 0 or disp < 0x20 or (disp - 0x20) % size:
            return None
        ld = self._shared_getter_field_offset(target)
        if ld is None:
            return None
        meta_off = ld + 0x10
        chain = self.il.instance_field_chain(elem_td) or {}
        field = chain.get(meta_off)
        if field is None or not field[0]:
            return None
        ft = self.il.types[field[1]] if 0 <= field[1] < len(self.il.types) else None
        if ft is None or self.il._type_enum(ft) != 0x0c:   # float field
            return None
        hits = []
        for cand in cands:
            if cand[0] != 'method' or not 0 <= cand[1] < len(self.meta.methods):
                return None
            method = self.meta.methods[cand[1]]
            if method.is_static or method.param_count \
                    or method.generic_container != -1 \
                    or not 0 <= method.return_type < len(self.il.types):
                return None
            rty = self.il.types[method.return_type]
            if self.il._type_enum(rty) != 0x0c or method.declaring != elem_td:
                continue
            own = (self.il.instance_field_chain(method.declaring) or {}).get(meta_off)
            if own is None or own[1] != field[1]:
                continue
            hits.append(cand)
        if len(hits) != 1:
            return None
        # Review r11-t5 F1: the proof located ONE array element, so spell that
        # element as a C# index expression instead of leaving the raw
        # `(array + disp)` pointer arithmetic as the member's receiver.  The
        # receiver Expr is consumed by this call; no other use is rewritten.
        index = (disp - 0x20) // size
        recv.text = '%s[%d]' % (base, index)
        return hits[0]

    def _array_receiver_td(self, ty):
        """System.Array typedef for an SZARRAY/ARRAY receiver type.

        `_td_of` maps only CLASS/VALUETYPE/OBJECT/GENERICINST, so an
        array-typed receiver (e.g. a `byte[]` field home) never reaches
        the chain filter. Arrays have no subclasses and Array owns
        their instance dispatch, so the Array typedef roots the chain;
        rank and element openness cannot change which Clone/CopyTo body
        runs. Byref markers, non-array types, and a missing/ambiguous
        Array row decline to None.
        """
        if ty is None or (ty[1] >> 29) & 1:
            return None
        if self.il._type_enum(ty) not in (0x1d, 0x14):
            return None
        find = getattr(self.il, '_system_array_td', None)
        return find() if find is not None else None

    def _shared_parameterless_ctor_target(self, cands, recv):
        """Resolve a folded zero-argument constructor from exact identity.

        A typed `this` is accepted only while lifting that type's constructor,
        and only ancestor owners are eligible. A fresh allocation must be the
        exact Expr minted by il2cpp_object_new. Candidate methods and generic
        specs are both examined: any constructor on the eligible chain with a
        different ABI blocks the proof, and a generic match blocks false
        uniqueness. Only one concrete, closed MethodDef can win.
        """
        if not cands or recv is None or recv._unk or recv.kind != 'obj' \
                or recv.ty is None or ((recv.ty[1] >> 29) & 1):
            return None
        is_this = recv.text == 'this'
        allocation = getattr(recv, '_alloc', None)
        is_fresh = bool(allocation and _RX_13.fullmatch(allocation))
        if not is_this and not is_fresh:
            return None
        te = self.il._type_enum(recv.ty)
        if te not in (0x12, 0x15, 0x1c):
            return None
        recv_td = self._td_of(recv.ty)
        if recv_td is None or not 0 <= recv_td < len(self.meta.typedefs) \
                or self.meta.typedefs[recv_td].is_valuetype:
            return None
        chain = self.il.base_chain_tds(recv_td)
        if not chain or chain[0] != recv_td:
            return None
        if is_this:
            caller = getattr(self, '_current_method', None)
            current_td = getattr(self, '_current_td', None)
            if caller is None or caller.name != '.ctor' or caller.is_static \
                    or caller.declaring != recv_td \
                    or current_td is None or current_td.index != recv_td:
                return None
            allowed = set(chain[1:])
        else:
            allowed = set(chain)
        if not allowed:
            return None

        matches = []
        for candidate in cands:
            kind, index = candidate
            if kind == 'method':
                mi = index
            elif kind == 'generic':
                specs = getattr(self.il, 'method_specs', ())
                if not 0 <= index < len(specs):
                    return None
                mi = specs[index][0]
            else:
                return None
            if not 0 <= mi < len(self.meta.methods):
                return None
            method = self.meta.methods[mi]
            if method.name != '.ctor' or method.declaring not in allowed:
                continue
            if method.is_static or method.param_count != 0 \
                    or not 0 <= method.return_type < len(self.il.types) \
                    or self.il._type_enum(self.il.types[method.return_type]) != 0x01:
                return None
            matches.append((candidate, method))
        if len(matches) != 1 or matches[0][0][0] != 'method':
            return None
        candidate, method = matches[0]
        owner = self.meta.typedefs[method.declaring]
        if method.generic_container != -1 or owner.generic_container != -1:
            return None
        return candidate

    def _constructor_initializer_kind(self, callee, recv):
        """Return `this`/`base` only for a proved current-constructor call."""
        caller = getattr(self, '_current_method', None)
        current_td = getattr(self, '_current_td', None)
        if caller is None or current_td is None or caller.name != '.ctor' \
                or caller.is_static or callee.name != '.ctor' or callee.is_static \
                or recv is None or recv._unk or recv.text != 'this':
            return None
        recv_td = self._td_of(recv.ty)
        if recv_td is None or recv_td != caller.declaring \
                or current_td.index != caller.declaring:
            return None
        if callee.declaring == caller.declaring:
            return 'this'
        chain = self.il.base_chain_tds(recv_td)
        return 'base' if callee.declaring in chain[1:] else None

    def _complete_fresh_constructor(self, recv, ctor_args):
        """Turn this allocation Expr's `new T()` into `new T(args)` once."""
        if recv is None or recv._unk or recv.kind != 'obj':
            return False
        allocation = getattr(recv, '_alloc', None)
        if not allocation or not _RX_13.fullmatch(allocation):
            return False
        completed = allocation[:-1] + ', '.join(ctor_args) + ')'
        current = recv.text
        if getattr(self, 'dry', False):
            recv.text = self.new_var()
            recv._prec = None
            recv._alloc = None
            return True
        if current == allocation:
            recv.text = completed
            recv._prec = None
            recv._alloc = None
            self._bind(recv)
            return True
        if not _BARE_TOKEN_RX.fullmatch(current):
            return False

        old_line = 'var %s = %s;' % (current, strip_outer(allocation))
        new_line = 'var %s = %s;' % (current, strip_outer(completed))
        dp = recv._defpos
        dblk = dp[0] if dp is not None else getattr(self.out, 'block', None)
        sink = self._stmt_sink(dblk)
        found = []
        for i, statement in enumerate(sink):
            text = statement if type(statement) is str \
                else (statement[1] if type(statement) is tuple else None)
            if text == old_line:
                found.append(i)
        if len(found) != 1:
            return False
        i = found[0]
        statement = sink[i]
        sink[i] = new_line if type(statement) is str \
            else (statement[0], new_line, statement[2])
        recv._alloc = None
        return True

    def _array_allocation(self, text, ty, ip, asm):
        """Give one native allocation one identity, even for short new T[n].

        The generic use-binder deliberately skips short/non-call text; it
        must not duplicate an allocation at every element store or Concat.
        Emit at the allocation instruction, not at a later text-matched use.
        Cyclic/indirect structured bodies retain the old representation until
        dominance, per-iteration identity and alias lifetime are proved. Correct
        loop-header placement alone does not establish those properties.
        """
        if getattr(self, '_array_allocation_loop_guard',
                   getattr(self, '_memory_rhs_loop_guard', False)):
            # the loop guard keeps the old full-text representation (no
            # per-allocation temp until per-iteration identity is proved),
            # but the value is still this exact newarr on every execution,
            # so the exactness proof rides along identically.
            ge = Expr(text, ty, 'arr')
            ge._newarr = True
            return ge
        name = self.new_var()
        if ty is not None and not getattr(self, 'dry', False):
            self._var_types[name] = ty
        self.emit(ip, 'var %s = %s;' % (name, text), asm)
        e = Expr(name, ty, 'arr')
        # exactness proof for the element-class fold (`_elem_klass_name`):
        # a same-method newarr fixes the array's runtime klass to exactly
        # E[], so [klass+0x40] is provably E's klass. Array covariance lets
        # a param/field/static/`as`-refined E[] hold a D[] at runtime, so
        # only an allocation carries this flag. `_copy_expr`/`_kill_one`
        # preserve it because both freeze the identical value under a new
        # name; any other value drops it and the site keeps today's marker.
        e._newarr = True
        return e

    def _call_name(self, target) -> str:
        # MSVC folds identical bodies, and IL2CPP shares one body across
        # generic instantiations, so an address can carry more than one true
        # owner (measured on the real target: 6.3% of direct-method addrs,
        # 18% of generic addrs). Picking one and printing it as fact is how
        # `Guid.cs` ends up calling `ReadOnlySpan<Obi.BurstCollisionMaterial>`
        # -- receiver-blind here, so stay honest instead of guessing; `_call`
        # tries harder once it knows the receiver's type (see below).
        cands = self.il.addr_candidates.get(target)
        info = cands[0] if cands and len(cands) == 1 else None
        ambiguous = bool(cands) and len(cands) > 1
        if info is None and not ambiguous:
            info = self.il.addr_to_method.get(target)
        if info:
            nm = self._info_name(info)
            if nm is not None:
                return nm
        if target in self.il.bin.exports:
            return self.il.bin.exports[target]
        nm = self.rt_names.get(target)
        if nm is not None:
            return nm
        if target and self._is_class_init_twin(target):
            self.rt_names[target] = 'il2cpp_runtime_class_init'
            return 'il2cpp_runtime_class_init'
        try:
            _aan = self._array_addr_name(target)
        except Exception:
            _aan = None
        if _aan is not None:
            return _aan
        if self.rt_init_meta and target == self.rt_init_meta:
            return 'il2cpp_codegen_initialize_runtime_metadata'
        tgt = self._thunk_final(target) if target else None
        if tgt is not None and tgt != target:
            if tgt in self.il.bin.exports:
                return self.il.bin.exports[tgt]
            nm = self.rt_names.get(tgt)
            if nm is not None:
                return nm
            cf = self.il.addr_candidates.get(tgt)
            if cf and len(cf) == 1:
                nf = self._info_name(cf[0])
                if nf is not None:
                    return nf
        if ambiguous:
            return 'sub_%x/*shared body, %d candidates*/' % (target, len(cands))
        return 'sub_%x' % target

    _IDENTITY_PURE_ARG = re.compile(
        r'(?:&)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*|-?(?:0x[0-9a-fA-F]+|[0-9]+)')

    def _shared_identity_value(self, target, cands, arg_exprs, xmm):
        """Prove a shared native leaf copies RCX to RAX without effects.

        Dropped register values must be pure because their expressions may
        not have been materialized yet. The result itself is bound at the
        call instruction, preserving the copied value across later writes.
        This proves machine semantics only; it never selects a MethodDef.
        """
        if target is None or not cands or len(cands) < 2 \
                or not getattr(self.bin, 'is_exec_va', lambda _va: False)(target):
            return None
        cache = getattr(self, '_shared_identity_cache', None)
        if cache is None:
            cache = self._shared_identity_cache = {}
        if target not in cache:
            cache[target] = self.bin.read(target, 4) == b'\x48\x8b\xc1\xc3'
        if not cache[target] or not arg_exprs:
            return None
        value = arg_exprs[0]
        if value is None or value._unk or value.kind not in (
                'obj', 'int', 'str', 'arr', 'local', '?') \
                or not value.text or value.text.startswith('&') \
                or not self._IDENTITY_PURE_ARG.fullmatch(value.text):
            return None
        for extra in list(arg_exprs[1:4]) + [e for _, e in xmm]:
            if extra is None or extra._unk:
                continue
            if not extra.text or not self._IDENTITY_PURE_ARG.fullmatch(extra.text):
                return None
        return value

    def _shared_string_equality(self, cands, arg_exprs, xmm):
        """Prove the common behavior of the exact System.String aliases.

        Both metadata owners point to the same native body and declare the
        same (string, string) -> bool ABI. The operator does not identify
        the source spelling or select one MethodDef.
        """
        if not cands or len(cands) != 2 or len(arg_exprs) < 2:
            return False
        names = set()
        owner_idx = None
        for kind, mi in cands:
            if kind != 'method' or not 0 <= mi < len(self.meta.methods):
                return False
            method = self.meta.methods[mi]
            if (not method.is_static or method.param_count != 2
                    or method.generic_container != -1
                    or not 0 <= method.declaring < len(self.meta.typedefs)
                    or not 0 <= method.return_type < len(self.il.types)):
                return False
            if owner_idx is None:
                owner_idx = method.declaring
            elif owner_idx != method.declaring:
                return False
            owner = self.meta.typedefs[method.declaring]
            ret = self.il.types[method.return_type]
            if ((owner.namespace, owner.name) != ('System', 'String')
                    or self.il._type_enum(ret) != 0x02
                    or (ret[1] >> 29) & 1):
                return False
            params = list(self.meta.method_params(method))
            if len(params) != 2:
                return False
            for param in params:
                if not 0 <= param.type < len(self.il.types):
                    return False
                pty = self.il.types[param.type]
                if self.il._type_enum(pty) != 0x0e or (pty[1] >> 29) & 1:
                    return False
            names.add(method.name)
        if names != {'Equals', 'op_Equality'}:
            return False
        for expr in arg_exprs[:2]:
            if (expr is None or expr._unk or not expr.text
                    or expr.kind in ('ptr', 'klass', 'usage')
                    or expr.text.startswith('&')):
                return False
            if expr.text in ('0', 'null'):
                continue
            if (expr.kind == 'str' and expr.text.startswith('"')
                    and expr.text.endswith('"')):
                continue
            if (expr.ty is None or (expr.ty[1] >> 29) & 1
                    or self.il._type_enum(expr.ty) != 0x0e):
                return False
        for extra in list(arg_exprs[2:4]) + [e for _, e in xmm]:
            if (extra is not None and not extra._unk
                    and (not extra.text
                         or not self._IDENTITY_PURE_ARG.fullmatch(extra.text))):
                return False
        return True

    def _interface_delegate_constructor(self, cands, args):
        """Prove one fresh delegate ctor from an exact interface MethodInfo.

        This is not a shared-owner heuristic. Both receiver identity and the
        fully closed Invoke/target signatures must agree. No variance, generic
        method inference, ABI guesses or text-based receiver identity.
        """
        try:
            if len(args) < 3 or any(e is not None and not e._unk
                    and e.text != '0' for e in args[3:]):
                return None
            recv, target, ptr = args[:3]
            if recv is None or recv._unk or recv.kind != 'obj' \
                    or recv.ty is None or (recv.ty[1] >> 29) & 1 \
                    or not getattr(recv, '_alloc', None) \
                    or not _RX_13.fullmatch(recv._alloc):
                return None
            if target is None or target._unk or target.kind != 'obj' \
                    or not _RX_17.fullmatch(target.text or '') \
                    or target.ty is None or (target.ty[1] >> 29) & 1 \
                    or ptr is None or ptr._unk or ptr.kind != 'ptr' \
                    or getattr(ptr, '_ifrecv', None) is not target:
                return None
            proof = getattr(ptr, '_ifm', None)
            if proof is None or len(proof) != 5 or proof[4] != 'method':
                return None
            mi, class_args, _, _, _ = proof
            if not isinstance(mi, int) or not 0 <= mi < len(self.meta.methods):
                return None
            method = self.meta.methods[mi]
            owner = self.meta.typedefs[method.declaring]
            if self._td_of(target.ty) != method.declaring:
                return None
            if not owner.flags & 0x20 or method.is_static \
                    or method.generic_container != -1 \
                    or not _RX_18.fullmatch(method.name):
                return None
            delegate_td = self._td_of(recv.ty)
            if delegate_td is None or not any(
                    (self.meta.typedefs[i].namespace,
                     self.meta.typedefs[i].name) == ('System', 'MulticastDelegate')
                    for i in self.il.base_chain_tds(delegate_td)[1:]):
                return None
            invoke_mi = self._delegate_invoke_method(recv.ty)
            if invoke_mi is None:
                return None
            invoke = self.meta.methods[invoke_mi]
            if invoke.declaring != delegate_td or invoke.is_static \
                    or invoke.generic_container != -1 \
                    or invoke.param_count != method.param_count:
                return None
            delegate_args = self._generic_class_args(recv.ty)
            target_args = self._generic_class_args(target.ty)
            target_keys = tuple(self.il._closed_type_key(t) for t in (target_args or ()))
            proof_keys = tuple(self.il._closed_type_key(t) for t in (class_args or ()))
            if any(k is None for k in target_keys + proof_keys) or target_keys != proof_keys:
                return None

            def signature(m, ca):
                params = self.meta.method_params(m)
                if len(params) != m.param_count:
                    return None
                tys = [self.il.types[m.return_type]] + [
                    self.il.types[p.type] for p in params]
                closed = [self.il._subst_closed(ty, ca, None) for ty in tys]
                keys = [self.il._closed_type_key(ty) for ty in closed]
                if any(k is None for k in keys):
                    return None
                return tuple((key, param_modifier(ty))
                             for key, ty in zip(keys, closed))

            key = signature(invoke, delegate_args)
            if key is None or signature(method, class_args) != key:
                return None
            matches = set()
            for candidate in cands or ():
                kind, index = candidate
                if kind == 'method':
                    ci, ca = index, None
                    if delegate_args:
                        continue
                elif kind == 'generic':
                    ci, inst, minst = self.il.method_specs[index]
                    if minst != -1:
                        continue
                    ca = self.il._method_spec_type_args(inst)
                    if ca is None or delegate_args is None:
                        continue
                    ca_keys = tuple(self.il._closed_type_key(t) for t in ca)
                    da_keys = tuple(self.il._closed_type_key(t) for t in delegate_args)
                    if any(k is None for k in ca_keys + da_keys) or ca_keys != da_keys:
                        continue
                else:
                    return None
                ctor = self.meta.methods[ci]
                if ctor.declaring == delegate_td and ctor.name == '.ctor' \
                        and not ctor.is_static and ctor.param_count == 2 \
                        and ctor.generic_container == -1:
                    matches.add(candidate)
            if len(matches) != 1:
                return None
            return next(iter(matches)), target.text + '.' + method.name
        except (AttributeError, IndexError, TypeError, ValueError):
            return None

    def _iface_resolve_target(self, arg_exprs):
        """fix 139: (mi, class_args, name, rty) for a resolved interface slot.

        The inline interface dispatch calls the resolve helper (named
        `il2cpp_interface_get_method`, proved structurally) with
        (RCX=receiver, RDX=typeof(I), R8=slot) and invokes the returned
        VirtualInvokeData through `call [rax]` with `[rax+8]` as the
        hidden MethodInfo. Slot S of interface I is I's S-th declared
        method -- the same index `_nullary_interface_dispatch` resolves.
        Declines (None) on an opaque klass, a non-interface, an
        out-of-range slot, a static, or a return the ABI path cannot
        close (open VAR, sret buffer). Never raises.
        """
        try:
            if len(arg_exprs) < 3:
                return None
            recv, iface, slot = arg_exprs[:3]
            if recv is None or iface is None or slot is None or recv._unk:
                return None
            offset = _int_lit(slot.text)
            if offset is None or not 0 <= offset <= 0xffff \
                    or iface.kind != 'klass' or not iface.text.startswith('typeof('):
                return None
            td_index = self._td_of(iface.ty)
            if td_index is None:
                return None
            td = self.meta.typedefs[td_index]
            if not td.flags & 0x20 or not 0 <= offset < td.method_count:
                return None
            mi = td.method_start + offset
            method = self.meta.methods[mi]
            if method.is_static or not 0 <= method.return_type < len(self.il.types):
                return None
            if '.' in method.name.lstrip('.') or '<' in method.name:
                return None
            # r7-2 (t34): the MEMBER proof above does not prove the RECEIVER.
            # A name may reach a call site only when the receiver is a proved
            # managed object of a compatible closed type; anything else keeps
            # today's raw `il2cpp_interface_get_method(...)` + `call [rax]`
            # spelling byte for byte. See `_iface_slot_recv_class`.
            if _iface_slot_recv_class(self, recv, td_index) != 'proven':
                return None
            class_args = self._generic_class_args(iface.ty)
            rty = self.il.types[method.return_type]
            closed_key = getattr(self.il, '_closed_type_key', None)
            if closed_key is not None and closed_key(rty) is None:
                subst = getattr(self.il, '_subst_closed', None)
                rty = subst(rty, class_args, None) if class_args and subst else None
            if rty is None or not self.il._return_abi_is_known(rty) \
                    or self.il.returns_sret(rty):
                return None
            t2 = td
            ns2 = (t2.namespace + '.') if t2.namespace else ''
            name = '%s%s.%s' % (ns2, t2.name,
                                method.name.lstrip('.').replace('|', '_').replace('@', '_'))
            return mi, (class_args or None), name, rty
        except Exception:
            return None

    def _nullary_interface_dispatch(self, target, arg_exprs):
        """Recognize the Win64 interface-offset search and shared tail call.

        The template fixes slot/type/receiver in RCX/RDX/R8. Only the slow
        lookup's relative call displacement varies; all loads, branches,
        slot arithmetic and both paths to invoke_impl must match. A body
        admitted by `_iface_dispatch_arity` as a nullary member (same
        arithmetic, no R9 read, different prologue -- 0x180002210 and
        0x180002380 on the fixture) takes that structural proof instead of
        the byte template.
        """
        if target is None or len(arg_exprs) < 3:
            return None
        slot, iface, receiver = arg_exprs[:3]
        if slot is None or iface is None or receiver is None:
            return None
        # r5-3 (F1): same receiver proof as the parameterized twin -- R8 is
        # the receiver, but only a spellable object expression can carry the
        # member call.
        if not _iface_recv_ok(receiver):
            return None
        offset = _int_lit(slot.text)
        if offset is None or not 0 <= offset <= 0xffff \
                or iface.kind != 'klass' or not iface.text.startswith('typeof('):
            return None
        if self._iface_arity(target) != 0:
            prefix = bytes.fromhex(
                '48895c2408574883ec20498b184533c9498bf8440fb7932e010000'
                '66453bca73264c8b9bb00000000f1f840000000000410fb7c14803c0'
                '493914c3742d6641ffc166453bca72e9440fb7c1488bcfe8')
            suffix = bytes.fromhex(
                '4c8b00488bcf488b5008488b5c24304883c4205f49ffe0410fb7d1'
                '4803d20fb7c9418b44d30803c1489848c1e0044805380100004803c3ebc7')
            code = self.bin.read(target, len(prefix) + 4 + len(suffix))
            if code is None or not code.startswith(prefix) \
                    or code[len(prefix) + 4:] != suffix:
                return None
        td_index = self._td_of(iface.ty)
        if td_index is None:
            return None
        td = self.meta.typedefs[td_index]
        if not td.flags & 0x20 or not 0 <= offset < td.method_count:
            return None
        mi = td.method_start + offset
        method = self.meta.methods[mi]
        if method.is_static or method.param_count \
                or not 0 <= method.return_type < len(self.il.types):
            return None
        # r5-3 (F2/F3): the row must be nameable (no dotted
        # explicit-interface-qualified name, no compiler-generated `<...>`).
        if not _iface_member_name_ok(method.name):
            return None
        rty = self.il.types[method.return_type]
        # `IEnumerable<T>.GetEnumerator()` returns `IEnumerator<T>`: close
        # the declaring interface's VAR/MVAR from the generic instantiation
        # the call site named. Printing the open tuple would render
        # `IEnumerator_1<T>` with no T in scope; an unclosable return keeps
        # the honest `sub_` fallback instead.
        closed_key = getattr(self.il, '_closed_type_key', None)
        if closed_key is not None and closed_key(rty) is None:
            class_args = None
            gen_fn = getattr(self, '_generic_class_args', None)
            if gen_fn is not None:
                try:
                    class_args = gen_fn(iface.ty)
                except Exception:
                    class_args = None
            subst = getattr(self.il, '_subst_closed', None)
            rty = subst(rty, class_args, None) if class_args and subst else None
        if rty is None or not self.il._return_abi_is_known(rty) \
                or self.il.returns_sret(rty):
            return None
        return mi, receiver, rty

    def _iface_ty_match(self, a, b):
        """Exact-or-closed type equality for the typed-unknown R9 proof.

        A merged `default`-poisoned local (kind '?') may still carry the
        exact declared type; accept it only on proof, never on text.
        """
        try:
            if a is not None and b is not None and a == b:
                return True
            ck = getattr(self.il, '_closed_type_key', None)
            if ck is None:
                return False
            ka, kb = ck(a), ck(b)
            return ka is not None and ka == kb
        except Exception:
            return False

    def _param_interface_dispatch(self, target, arg_exprs):
        """(mi, receiver, rty[, r9arg...]) for a forwarded interface call.

        The A-family twin of `_nullary_interface_dispatch`: same slot /
        typeof / receiver triple in RCX/RDX/R8, plus the managed
        argument the helper forwards through R9 (proved live on entry
        by `_iface_dispatch_arity`, never by address). A zero-parameter
        target drops the R9 spray the same way arity trimming drops
        unread registers. Multi-parameter targets recover params 1..
        from the Win64 stack homes [rsp+0x20+8k] behind per-parameter
        GPR-class, width and spelling gates. Byref parameters,
        non-GPR R9 values and unclosable returns keep the honest
        `sub_` fallback. A different runtime keeps `sub_` too.

        The forwarded argument's VALUE and the callee's IDENTITY are
        separate proofs, and only the second one is required here
        (fix r5-2). IL2CPP inlines `awaiter.GetResult()` as a packed
        128-bit struct read whose token lane is extracted with
        `pextrw r9d,xmm6,4` / `psrldq xmm7,8; movq r9,xmm7`; the
        lifter has no Expr model for that extraction, so R9 ends up
        holding nothing at all -- either the modelled write produced no
        value, or the register still carries the entry/post-clobber
        seed unknown. The identity proof does not consume the value:
        the slot literal indexes the interface's own MethodDef table,
        RDX names the interface, R8 is the receiver, and the helper's
        forwarded arity plus the target's declared parameter list fix
        the argument COUNT. Such a site therefore still resolves, and
        the lost value is spelled with the `_` placeholder -- byte for
        byte the `default` the raw `sub_` call already printed in that
        position, so no value claim is added. A placeholder is only
        accepted when the parameter's declared class is a word-sized
        GPR one (a float/struct parameter cannot travel in R9, so an
        unprovable value there would be a guess), and an argument the
        lifter DID produce but could not spell (`?`/`_`/empty) or that
        fails its own type proof still declines.
        """
        if target is None or len(arg_exprs) < 4:
            return None
        slot, iface, receiver = arg_exprs[:3]
        r9e = arg_exprs[3]
        if slot is None or iface is None or receiver is None:
            return None
        # r5-3 (F1): the receiver must be something a managed member call can
        # be made on. Proving that R8 holds the receiver does not prove its
        # spelling is an object expression.
        if not _iface_recv_ok(receiver):
            return None
        offset = _int_lit(slot.text)
        if offset is None or not 0 <= offset <= 0xffff \
                or iface.kind != 'klass' or not iface.text.startswith('typeof('):
            return None
        if self._iface_arity(target) != 1:
            return None
        td_index = self._td_of(iface.ty)
        if td_index is None:
            return None
        td = self.meta.typedefs[td_index]
        if not td.flags & 0x20 or not 0 <= offset < td.method_count:
            return None
        mi = td.method_start + offset
        method = self.meta.methods[mi]
        if method.is_static or not 0 <= method.return_type < len(self.il.types):
            return None
        # r5-3 (F2/F3): the row itself must be nameable -- a dotted
        # explicit-interface-qualified name or a compiler-generated `<...>`
        # name is not a member of the receiver's type.
        if not _iface_member_name_ok(method.name):
            return None
        # Zero-parameter targets never consult the parameter table
        # (the landed arity-0 path predates it); consistency between
        # the table and the declared arity binds only param >= 1.
        _ps = []
        if method.param_count >= 1:
            try:
                _ps = self.meta.method_params(method)
            except Exception:
                return None
            if len(_ps) != method.param_count:
                return None
        try:
            _pts = [self.il.types[p.type] if 0 <= p.type < len(self.il.types) else None
                    for p in _ps]
        except Exception:
            return None
        if any(t is None or ((t[1] >> 29) & 1) for t in _pts):
            return None
        # Word-sized GPR parameter types only: floats travel in XMM (a
        # stack home holds shadow garbage, not the argument) and structs
        # span homes. The arity-1 path below keeps its landed gates;
        # the class allowlist binds only the new multi-parameter shape.
        _GPR_TES = (0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09,
                    0x0a, 0x0b, 0x0e, 0x0f, 0x12, 0x14, 0x1b, 0x1c, 0x1d)
        _STK_TES = {0x08: 4, 0x09: 4, 0x0a: 8, 0x0b: 8, 0x0e: 8, 0x0f: 8,
                    0x12: 8, 0x14: 8, 0x1b: 8, 0x1c: 8, 0x1d: 8}
        # fix r5-2: is the forwarded argument a nameable value? Two states
        # say "the argument exists, its expression does not": the register
        # holds no value at all (R9 is None -- the modelled write produced
        # nothing), and the entry/post-clobber seed unknown (`_unk`). A
        # rendered-to-nothing spelling (`?`, `_`, '') is NOT that: it is a
        # value the lifter did produce and could not spell, and those
        # keep the landed decline.
        _r9_lost = False
        if method.param_count >= 1:
            if r9e is None:
                _r9_lost = True
            else:
                try:
                    r9t = (r9e.text or '').strip()
                except Exception:
                    return None
                if not r9t or r9t in ('_', '?'):
                    return None
                if getattr(r9e, '_unk', False):
                    _r9_lost = True
            if _r9_lost:
                try:
                    _te0 = self.il._type_enum(_pts[0])
                except Exception:
                    return None
                if _te0 not in _GPR_TES:
                    return None
            else:
                if getattr(r9e, 'kind', None) not in ('obj', 'int', 'ptr', 'arr', 'str', 'local'):
                    # A merged `default`-poisoned local keeps the exact
                    # declared type under kind '?': accept it only when the
                    # type closes to the parameter's own type (mi 104027
                    # `action1` vs `System.Action`), never on text alone.
                    if getattr(r9e, 'kind', None) != '?' \
                            or not self._iface_ty_match(getattr(r9e, 'ty', None), _pts[0]):
                        return None
                if method.param_count >= 2:
                    try:
                        _te0 = self.il._type_enum(_pts[0])
                    except Exception:
                        return None
                    if _te0 not in _GPR_TES:
                        return None
        _stack_args = []
        if method.param_count >= 2:
            try:
                _rsp = self.rsp_delta
            except Exception:
                return None
            # Tile proving records phi-source types in the ambient
            # hint tables; a speculative recovery must not leak
            # those into statements the twin never names -- snapshot
            # and restore around the loop, resolve or decline.
            _hint_mark = None
            try:
                _hint_mark = (dict(self._type_hints),
                              dict(getattr(self, '_aggregate_phi_types', None) or {}))
            except Exception:
                _hint_mark = None
            try:
                for _i in range(1, method.param_count):
                    try:
                        _te = self.il._type_enum(_pts[_i])
                    except Exception:
                        return None
                    _w = _STK_TES.get(_te)
                    if _w is None:
                        return None
                    try:
                        _sa = self._stack_piece(_rsp + 0x20 + 8 * (_i - 1), _w, _pts[_i])
                    except Exception:
                        return None
                    if _sa is None:
                        return None
                    try:
                        _sat = (_sa.text or '').strip()
                    except Exception:
                        return None
                    if not _sat or _sat in ('_', '?'):
                        return None
                    _sak = getattr(_sa, 'kind', None)
                    if _sak not in ('obj', 'int', 'ptr', 'arr', 'str', 'local'):
                        # Stack tiles of bare constants carry kind 'bits':
                        # accept only a provable integer-literal spelling.
                        if not (_sak == 'bits' and _int_lit(_sat) is not None):
                            return None
                    _stack_args.append(_sa)
            finally:
                if _hint_mark is not None:
                    try:
                        self._type_hints.clear()
                        self._type_hints.update(_hint_mark[0])
                        _pht = getattr(self, '_aggregate_phi_types', None)
                        if _pht is not None:
                            _pht.clear()
                            _pht.update(_hint_mark[1])
                    except Exception:
                        pass
        rty = self.il.types[method.return_type]
        closed_key = getattr(self.il, '_closed_type_key', None)
        if closed_key is not None and closed_key(rty) is None:
            class_args = None
            gen_fn = getattr(self, '_generic_class_args', None)
            if gen_fn is not None:
                try:
                    class_args = gen_fn(iface.ty)
                except Exception:
                    class_args = None
            subst = getattr(self.il, '_subst_closed', None)
            rty = subst(rty, class_args, None) if class_args and subst else None
        if rty is None or not self.il._return_abi_is_known(rty) \
                or self.il.returns_sret(rty):
            return None
        # Single-field struct returns flow whole unless a consumer
        # provably wants the lane: struct-typed declarations fold
        # through F2-C1 and struct-typed call args through F2-C2,
        # while int/ulong/object consumers keep lane spellings.
        # Unreadable typedefs/chains stay declined; enums flow
        # cleanly (mi 104498 `ProcessRegularUpdates`).
        try:
            _rte = self.il._type_enum(rty)
        except Exception:
            _rte = None
        if _rte in (0x11, 0x15):
            try:
                _rtd = self._td_of(rty)
                _rtdo = self.meta.typedefs[_rtd] if _rtd is not None else None
                _rfm = self.il.instance_field_chain(_rtd) if _rtd is not None else None
            except Exception:
                _rtdo, _rfm = None, None
            if _rtdo is None or _rfm is None:
                return None
        if method.param_count == 0:
            return mi, receiver, rty
        # fix r5-2: a `None` here is the forwarded argument whose
        # expression the lifter lost (`_r9_lost` above); `_call` renders
        # it as the `_` placeholder, exactly as the raw call did.
        if method.param_count == 1:
            return mi, receiver, rty, (None if _r9_lost else r9e)
        return (mi, receiver, rty, (None if _r9_lost else r9e)) + tuple(_stack_args)

    def _wb_operands(self, args, arg_exprs):
        """`il2cpp_codegen_write_barrier(&field, value)` -> (lvalue text,
        rvalue text) for the assignment it really is. Shared between `_call`
        (the ordinary case) and the tail-jmp handler (a write barrier can be
        the very last thing a void method does, compiled as a tail call --
        5,797 sites tree-wide render the raw helper call unconverted without
        this, one of the "spaghetti" complaints a bare tail-call render
        produces)."""
        dst = args[0][1:] if args[0].startswith('&') else args[0]
        src2 = args[1] if len(args) > 1 else '?'
        # a constant-folded null-base address (`16`, `(16)`) is not a
        # variable: `16 = v;` never parses and `*16 = v;` breaks the
        # tree-sitter grammar. Spell it as the deref the plain-store
        # twin uses (`((byte*)16)[0]` parses); the twin comparison
        # canonicalizes primitive casts, so the duplicate still drops.
        mnum = _RX_1.fullmatch(dst or '')
        if mnum:
            return '((byte*)%s)[0]' % mnum.group(1), src2
        # storing a bare temp into a typed location types the temp -- the
        # write-barrier idiom is a SEPARATE emit path from _write_mem (a
        # reference-typed store almost always compiles through the barrier,
        # not a plain mov), so it needs its own copy of the same hint: the
        # address arg's Expr carries its pointee's type (the "address-of
        # expression carries its pointee's type" convention _bind
        # documents), which is usually far more useful than a shared/
        # unresolved generic return type on the value being stored
        # (GetComponent<T>() and friends -- fix 21f's other half).
        dst_e = arg_exprs[0] if arg_exprs else None
        if dst_e is not None and isinstance(dst_e.ty, tuple) \
                and not _is_unresolved_gp(dst_e.ty) and _BARE_TOKEN_RX.match(src2):
            self._type_hints.setdefault(src2, dst_e.ty)
        # the lvalue must read exactly like _mem_lvalue's render of the
        # same write: a paren/address composite gets the leading `*` (the
        # plain store `mov [r+0x20],v` prints `*(r + 0x20) = v;`, and the
        # compiled barrier is its GC twin). Without this the twin renders
        # `(r + 0x20) = v;` -- invalid C#, and the plain/barrier dedup
        # in `_call` misses.
        # a bare value-typed address register targets the struct's
        # first field (raw disp 0, no header) -- fold it so the
        # lvalue reads like the paired plain store and the twin
        # dedup in _wb_finish fires (`this` -> `this.this_`)
        if dst_e is not None and _RX_4.match(dst) and self._recv_is_vt(dst_e):
            fe = self._field_expr(dst_e, 0, 8)
            if ('.' in fe.text or '->' in fe.text) \
                    and fe.kind in ('obj', 'arr', 'str'):
                dst = fe.text
        if _paren_spans_all(dst):
            dst = '*' + dst
        elif _RX_14.search(dst) and not _RX_19.match(dst):
            # an address composite (or a PARTIAL deref/paren like
            # `*(x) + i*8 + 0x20` or `(x << 4) + i`, whose `*`/parens cover
            # only the first term) must read as the WHOLE write:
            # `*(...) = v;`
            if not _deref_spans_all(dst):
                dst = '*(%s)' % dst
        # single-field whole store through a barrier (F2-S2 twin of the
        # plain fold): `X.f` displays as `X` under the same closed-type
        # proof. Barrier writes are pointer-sized, so the struct must be
        # 8 bytes; the field name (not a displacement) selects the single
        # field. Dedups in `_wb_finish` then see the same spelling as a
        # paired plain store instead of a permanent twin.
        try:
            _mx = _RX_5.fullmatch((dst or '').strip())
            if _mx is not None and len(arg_exprs) > 1:
                _ve = arg_exprs[1]
                _rty = _ve.ty if _ve is not None else None
                _hty = None
                for _mp in ('_var_types', '_type_hints', 'slot_types'):
                    try:
                        _mm = getattr(self, _mp, None)
                        _hty = _mm.get(_mx.group(1)) if _mm else None
                    except Exception:
                        _hty = None
                    if isinstance(_hty, tuple):
                        break
                if isinstance(_hty, tuple) and isinstance(_rty, tuple):
                    _xtd = self._td_of(_hty) if hasattr(self, '_td_of') else None
                    _xtdo = self.meta.typedefs[_xtd] \
                        if _xtd is not None and 0 <= _xtd < len(self.meta.typedefs) else None
                    if _xtdo is not None:
                        _ch = self.il.instance_field_chain(_xtd) \
                            if _xtd is not None else None
                        try:
                            _sz = self.il.value_type_size(_xtd)
                        except Exception:
                            _sz = None
                        if _sz == 8:
                            _got = self._single_field_store(
                                dst, _hty, _rty, 8, 8, 0,
                                _ch or {},
                                bool(getattr(_xtdo, 'is_enum', False)),
                                bool(getattr(_xtdo, 'is_valuetype', False)))
                            if _got is not None:
                                dst = _got
        except Exception:
            pass
        return dst, src2

    def _wb_finish(self, ip, dst, src2, asm, tail=False):
        """Emit (or dedup-skip) the assignment statement `_wb_operands`
        built, shared by every write-barrier call site: ordinary (`_call`)
        and tail-jmp (the tail call can be the very last thing a void
        method does; `tail=True` closes it with `return;`)."""
        stmt = '%s = %s;' % (dst, src2)
        if self._last_stmt_text() == stmt:   # twin of the plain store
            if self.asm_comments and asm:
                self.emit(ip, '', asm)
            return
        # the plain store and its barrier twin can render the same address
        # differently (`v + i * 8 + 32` from the lea/add chain vs
        # `v + i*8 + 0x20` from the memory operand): compare a whitespace/
        # radix-normalized form so the twin still dedups
        if _norm_twin(self._last_stmt_text()) == _norm_twin(stmt):
            if self.asm_comments and asm:
                self.emit(ip, '', asm)
            return
        # a barrier whose target was written by the immediately preceding
        # store is the GC hook of THAT write: the reference store already
        # rendered (the paired value register is often clobbered -- xor
        # edx,edx sprays a junk `= 0;` twin). Skip it by lvalue, not by
        # value: the jump-address twin (same target, same value) landed in
        # the exact-text dedup above.
        last = self._last_stmt_text()
        if last is not None:
            lm = _RX_6.match(last)
            if lm is not None and _norm_twin(lm.group(1).strip()) == _norm_twin(dst):
                if self.asm_comments and asm:
                    self.emit(ip, '', asm)
                return
        self._kill_stale(dst)
        self.emit(ip, (stmt + ' return;') if tail else stmt, asm)

    def _kill_byref_slots(self, mi, rty, arg_exprs):
        """A byref parameter is a proved write through the passed address.
        Drop the slot's cached value so later reads reload instead of
        reusing the pre-call constant. Same slot walk as _hint_arg_types
        (GPR positions only -- byref is pointer-class, never float); the
        sret early-return fold does not reach here and keeps old behavior.

        fix 199: the width used to come from `_sf_field_size(pointee)` and
        silently did nothing when that returned None. For `out TValue` the
        pointee is the open VAR, whose width is only knowable through the
        call's own closed instantiation, so `_stack_store` never ran and
        the post-call `mov rax,[rsp+30h]` re-read the pre-call 0 --
        `GetData` returned null on every path (mi 119774/119776). The
        width now resolves through `_call_class_args` when that
        instantiation is provable (`_sf_field_size_closed`).

        An UNPROVABLE width still declines the store, exactly as before, and
        now also RECORDS the slot's address in `_slot_escapes()`
        (audit-binder-m1-r8 §2.1): the callee writes through that address and
        no width claim exists, so `aggregates._stack_piece` must not answer a
        later read that covers it -- the pre-call zero-init tile was being
        forwarded into guard arguments as a fabricated `((byte*)16)[0]`
        (mi 19/57 DrawTransparentDepthRendererFeature / CustomGrabPassFeature).
        Recording emits nothing and drops no tile, so a decline still costs
        only the fold at that slot.
        A blanket pointer-sized fallback was tried and reverted: it fires
        at sites whose real pointee is narrower or whose home is not the
        one the callee writes, and the extra `!mem:` fact then makes the
        post-call reload materialize a SECOND copy of the call
        (`bool f = d.TryGetValue(k, out x); if (!(d.TryGetValue(k, out x)))`
        -- mi 19/20 DrawTransparentDepthRendererFeature). A decline costs
        the fix at that site; the fallback bought a duplicated side effect.
        `_sf_subst` already returns None for MVAR, for a missing/short
        argument list and for a still-open argument, so the open-generic
        and shared-body cases keep today's behavior here too."""
        if not hasattr(self.il, '_sf_field_size'):
            return
        m2 = self.meta.methods[mi]
        trust = rty is None or self.il._type_enum(rty) != 0x15
        if not trust:
            return
        ri = 0 if m2.is_static else 1
        if self.il.returns_sret(rty):
            ri += 1
        # the call's closed class arguments (a generic MethodSpec's own, or
        # a receiver's GENERICINST) -- the only proof that can close a VAR.
        subst = getattr(self, '_call_class_args', None)
        for pi, p in enumerate(self.meta.method_params(m2)):
            pt = self.il.types[p.type] if 0 <= p.type < len(self.il.types) else None
            if pt is None:
                break
            bits = pt[1]
            if not ((bits >> 29) & 1) and ((bits >> 16) & 0xFF) != 0x10:
                continue
            slot = ri + pi
            if slot > 3 or slot >= len(arg_exprs):
                continue
            e = arg_exprs[slot]
            if e is None:
                continue
            off = getattr(e, '_stack_offset', None)
            if off is None:
                continue
            pointee = (pt[0], pt[1] & ~(1 << 29))
            # the closed-instantiation resolver falls back to the plain
            # span authority, so a host without it (a unit-test double)
            # keeps exactly the pre-fix width path.
            closed = getattr(self.il, '_sf_field_size_closed', None)
            if closed is not None:
                size = closed(pointee, 0, subst)
            else:
                size = self.il._sf_field_size(pointee, 0)
            name = e.text[1:] if e.text.startswith('&') and _REFARG_RX.fullmatch(e.text[1:]) else None
            if name is None:
                for addr, nm in self.stack_map.items():
                    if addr == off:
                        name = nm
                        break
            if name is None:
                continue
            if size is None:
                # round 8 (audit-binder-m1-r8 §2.1): NO width proof. Do NOT
                # invent one -- the blanket pointer-sized fallback above was
                # tried and reverted. RECORD that a call received this
                # slot's ADDRESS, so `aggregates._stack_piece` refuses a read
                # that covers it and the compiler's pre-call zero-init tile
                # cannot forward a fabricated `((byte*)16)[0]` into a guard
                # argument (mi 19/57 DrawTransparentDepthRendererFeature /
                # CustomGrabPassFeature). Record ONLY: no store is emitted
                # and no tile is dropped, so every site whose width resolves
                # -- and every site with no escape -- is byte-identical.
                self._slot_escapes().add(off)
            else:
                self._stack_store(off, size, None)
            self.stack_values.pop(name, None)
            self._kill_stale(name)

    @staticmethod
    def _single_field_arg(arg_text, param_ty, param_byref, x_ty, chain, is_enum, is_valuetype=True):
        """Folded `X` for a single-field lane arg, else None (F2-C2).

        Pure decision: `X.f` becomes `X` when the parameter declares
        the same closed value type X resolves to, that type is a
        non-enum single-field valuetype struct, and f is the field.
        Everything else (byref, mismatched/unknown types, multi-field,
        enums, non-valuetype holders, non-`X.f` shapes) keeps today's
        spelling.
        """
        try:
            import re as _re
            m = _re.fullmatch(r'([A-Za-z_]\w*)\.([A-Za-z_]\w*)',
                               (arg_text or '').strip())
            if not m or param_byref:
                return None
            x, f = m.group(1), m.group(2)
            if not isinstance(x_ty, tuple) or x_ty != param_ty:
                return None
            if is_enum or not is_valuetype or not chain or len(chain) != 1:
                return None
            try:
                (_fo, (_fn, _fti)), = chain.items()
            except Exception:
                return None
            if _fn != f:
                return None
            return x
        except Exception:
            return None

    @staticmethod
    def _single_field_store(lv_text, lv_ty, rhs_ty, width, size, disp,
                            chain, is_enum, is_valuetype=True):
        """Folded `X` for a single-field whole store, else None (F2-S2).

        Pure decision: `X.f = Y` becomes `X = Y` when the holder and
        the RHS resolve to the same closed value type, that type is a
        non-enum single-field valuetype, f is its single field at the
        written displacement, and the access width covers the whole
        struct (size caller-proven, mirroring the C1 unanimity gate).
        Open holders decline via chain resolution at the call site
        (no chain, no fold). Everything else (partial stores,
        mismatched/unknown types, multi-field, enums, non-valuetypes,
        non-`X.f` shapes) keeps today's spelling.
        """
        try:
            import re as _re
            m = _re.fullmatch(r'([A-Za-z_]\w*)\.([A-Za-z_]\w*)',
                               (lv_text or '').strip())
            if not m:
                return None
            x, f = m.group(1), m.group(2)
            if not isinstance(lv_ty, tuple) or not isinstance(rhs_ty, tuple):
                return None
            if lv_ty != rhs_ty:
                return None
            if is_enum or not is_valuetype:
                return None
            if not chain or len(chain) != 1:
                return None
            try:
                (_fo, (_fn, _fti)), = chain.items()
            except Exception:
                return None
            if _fn != f:
                return None
            try:
                if disp + 0x10 != _fo:
                    return None
            except Exception:
                return None
            if size is None:
                return None
            try:
                if width != size:
                    return None
            except Exception:
                return None
            return x
        except Exception:
            return None

    @staticmethod
    def _bare_typeof_target(text):
        """Inner `T` of a whole-string `typeof(T)`, else None (slice 2).

        Pure string fence: blanks `"..."`/`'...'` spans (a quoted
        `typeof` inside a string literal must never shape-match),
        then walks parens from `typeof(` to its match. Fires only
        when the close paren ends the string (member/call wraps like
        `typeof(T).Get()` decline) and `T` is non-empty. Mirrors the
        dec-side `_fence_bare_typeof` walk without importing dec.
        """
        try:
            import re as _re
            s = text if isinstance(text, str) else ''
            if not s:
                return None
            muted = list(s)
            _q = None
            _i = 0
            while _i < len(s):
                ch = s[_i]
                if _q is None and ch in ('"', "'"):
                    _q = ch
                    muted[_i] = '#'
                elif _q is not None and ch == _q:
                    muted[_i] = '#'
                    _q = None
                elif _q is not None:
                    muted[_i] = '#'
                _i += 1
            if _q is not None:
                return None
            m = _re.match(r'typeof\s*\(', ''.join(muted))
            if not m:
                return None
            depth = 0
            for _j in range(m.end() - 1, len(s)):
                c = muted[_j]
                if c == '(':
                    depth += 1
                elif c == ')':
                    depth -= 1
                    if depth == 0:
                        if _j != len(s) - 1:
                            return None
                        inner = s[m.end():_j].strip()
                        return inner if inner else None
            return None
        except Exception:
            return None

    # every spelling iced-x86 may report for the four Win64 GPR arguments
    _ARG_GPR_IDS = tuple(
        frozenset(int(getattr(IReg, r)) for r in names if hasattr(IReg, r))
        for names in (('RCX', 'ECX', 'CX', 'CL', 'CH'),
                      ('RDX', 'EDX', 'DX', 'DL', 'DH'),
                      ('R8', 'R8D', 'R8W', 'R8B'),
                      ('R9', 'R9D', 'R9W', 'R9B')))

    def _native_written_argregs(self):
        """Whole-method static set of written argument-register spellings.

        A per-execution 'written since last call' flag is NOT usable here:
        the decompiler walks blocks in CFG order and a sibling branch's call
        can reset the flag ahead of a dominating write. Whole-method decoding
        has no such order sensitivity -- it only answers the strong question
        'does any native instruction in this method ever write R9?'.
        """
        m = getattr(self, '_current_method', None)
        if m is None or not getattr(m, 'addr', 0):
            return None
        cache = getattr(self, '_argreg_written_cache', None)
        if cache is not None and cache.get('m') is m:
            return cache['set']
        try:
            from iced_x86 import InstructionInfoFactory, OpAccess
            va = m.addr
            end = (self.il.next_method_start(va)
                   if hasattr(self.il, 'next_method_start') else va + 0x10000)
            code = self.bin.read(va, min(end or va + 0x10000, va + 0x10000) - va)
            if not code:
                return None
            dec = Decoder(64, code, DecoderOptions.NONE)
            dec.ip = va
            fac = InstructionInfoFactory()
            written = set()
            for ins in dec:
                for u in fac.info(ins).used_registers():
                    if u.access in (OpAccess.WRITE, OpAccess.READ_WRITE,
                                    OpAccess.COND_WRITE):
                        written.add(int(u.register))
            res = frozenset(written)
            self._argreg_written_cache = {'m': m, 'set': res}
            return res
        except Exception:
            return None

    def _trim_unproven_trailing_gpr(self, gargs):
        """Drop a trailing GPR argument whose register native never writes.

        The register file alone cannot tell: a `_bind` turns a clobber
        unknown into a named `objN` that parses, so neither brace counting
        nor the parse gate catches it. mi 20031 @ c7b78b7 printed
        `sub_1800040f0(25, systemType, num1, obj11)` although no instruction
        in the method writes R9 -- the fourth argument was a stale register
        and `obj11` an undeclared local (CS0103). Declines (returns the
        input) when the method cannot be decoded or a caller builds a Lifter
        with __new__.
        """
        if not gargs:
            return gargs
        written = self._native_written_argregs()
        if written is None:
            return gargs
        n = 0
        for i, ids in enumerate(self._ARG_GPR_IDS):
            if i >= len(gargs):
                break
            if written & ids:
                n = i + 1
        return gargs[:n]

    def _entry_live_call_args(self, target, gexprs, gtexts, xexprs):
        """Fix 132: positional argument texts for a plain `sub_` call,
        or None to keep the register spray.

        Position i carries RCX/RDX/R8/R9 when the callee reads that GPR
        on entry, XMM0-3 when it reads the XMM; the list ends at the last
        read position. A dead interior position (the callee provably
        never reads either register) renders `0`. Declines (None) when
        the callee has no proof, reads both registers of one position,
        or reads a register whose value the lifter does not hold.
        Never raises.
        """
        try:
            if target is None or self.il.addr_candidates.get(target) \
                    or target in self.bin.exports:
                return None
            sig = entry_live_args(self.il, target)
            if sig is None:
                return None
            n = max([i + 1 for i, k in enumerate(sig) if k] or [0])
            out = []
            for i in range(n):
                k = sig[i]
                if k == '':
                    out.append('0')
                elif k == 'g':
                    e = gexprs[i]
                    if e is None or e._unk or not gtexts[i] or gtexts[i] == '_':
                        return None
                    out.append(gtexts[i])
                elif k == 'x':
                    e = xexprs[i]
                    if e is None or e._unk or not e.text or not e.text.strip():
                        return None
                    # 132e: placeholder spellings (`GenericMethod#N`, a
                    # bare `?`) do not parse; keep the spray instead
                    if '#' in e.text or not _fp32_arg_ok(e.text):
                        return None
                    out.append(e.text)
                else:
                    return None
            return out
        except Exception:
            return None

    def _delegate_slot_invoke(self, base, disp, idxr):
        """r7-1: prove `call [d.invoke_impl]` is `d.Invoke(...)`, else None.

        IL2CPP compiles a delegate invocation into an indirect call through
        the delegate OBJECT's own invocation-entry field, with the runtime
        plumbing spliced into the argument registers:

            mov rax,[rcx+18h]        ; rax = d          (the delegate field read)
            mov r8,[rax+28h]         ; plumbing: MethodInfo*  (field `method`)
            mov rdx,[rcx+20h]        ; real argument 0
            mov rcx,[rax+40h]        ; plumbing: invoke data (field `method_code`)
            call qword ptr [rax+18h] ; d.invoke_impl

        None of that carries an identity, so today the site prints
        `((byte*)d + 0x18)[0]()(d.method_code, a, d.method)`. This proves the
        invocation structurally and returns `(invoke_mi, recv, mc_name,
        m_name)` for `_call` to fold; every step is independently required:

        (a) RECEIVER: `base.ty` is a closed class (a plain class, or a
            GENERICINST whose every argument already closes) whose own
            TypeDef is not a value type / interface and whose base chain
            reaches `System.MulticastDelegate` through readable rows;
            `base` must be a spellable, non-`_unk` value expression with no
            call provenance (so a `Delegate.Combine(...)` result declines).
        (b) SLOT: the called cell is the receiver type's `invoke_impl`
            field -- located through `instance_field_chain`, never a
            hardcoded displacement -- and that type declares exactly ONE
            non-static `Invoke` row (the `_delegate_invoke_method` contract).
            An ambiguous field layout or a second `Invoke` declines.
        (c) The row must be a real member: single owner, not static, not
            generic, declared on this TypeDef.
        (d) The site must not BE the delegate's own runtime plumbing:
            a body declared on any TypeDef in the delegate's base chain
            (`Action.Invoke`, `Delegate.Combine`, ...) is the implementation
            of the invocation, so folding it would print a self-call.

        Argument alignment (the plumbing values and the declared arity) is
        checked by `_delegate_slot_align` on the built spray. Never raises.
        """
        try:
            if base is None or idxr is not None or self.dry:
                return None
            if getattr(base, '_unk', False):
                return None
            text = (base.text or '').strip()
            if not _recv_shaped(text) or '(' in text or '&' in text:
                return None
            ty = base.ty
            if not isinstance(ty, tuple) or len(ty) != 2:
                return None
            te = self.il._type_enum(ty)
            if te != 0x12 and te != 0x15:
                return None
            if te == 0x15:
                # a closed generic delegate (`Action<int>`): every class
                # argument must already close, else the signature row is open
                ca = self._generic_class_args(ty)
                if not ca:
                    return None
                ck = getattr(self.il, '_closed_type_key', None)
                if ck is not None and any(ck(a) is None for a in ca):
                    return None
            tdi = self._td_of(ty)
            if tdi is None or not 0 <= tdi < len(self.meta.typedefs):
                return None
            td = self.meta.typedefs[tdi]
            if td.is_valuetype or td.flags & 0x20:
                return None
            chain_tds = tuple(self.il.base_chain_tds(tdi))
            if not chain_tds or len(chain_tds) < 2:
                return None
            if not any((self.meta.typedefs[i].namespace,
                        self.meta.typedefs[i].name) == ('System', 'MulticastDelegate')
                       for i in chain_tds[1:]):
                return None
            # (d) the delegate class family's own bodies are the runtime's
            # implementation of the invocation, not a call site.
            cur = getattr(self, '_current_method', None)
            if cur is not None and getattr(cur, 'declaring', None) in chain_tds:
                return None
            # (b) the called cell is the receiver's `invoke_impl` field
            fields = self.il.instance_field_chain(tdi)
            if not fields:
                return None
            impl_off = mc_off = mi_off = None
            for off, (fname, _fti) in fields.items():
                if fname == 'invoke_impl':
                    if impl_off is not None:
                        return None
                    impl_off = off
                elif fname == 'method_code':
                    if mc_off is not None:
                        return None
                    mc_off = off
                elif fname == 'method':
                    if mi_off is not None:
                        return None
                    mi_off = off
            if impl_off is None or mc_off is None or mi_off is None \
                    or sdisp(disp) != sdisp(impl_off):
                return None
            # (b)+(c) exactly one `Invoke` row, on this TypeDef, non-static
            rows = [i for i in range(td.method_start,
                                      min(td.method_start + td.method_count,
                                          len(self.meta.methods)))
                    if self.meta.methods[i].name == 'Invoke'
                    and not self.meta.methods[i].is_static]
            if len(rows) != 1:
                return None
            mi = rows[0]
            inv = self.meta.methods[mi]
            if inv.declaring != tdi or inv.generic_container != -1 \
                    or not 0 <= inv.return_type < len(self.il.types):
                return None
            return (mi, base, _recv_fold(text) + '.method_code',
                    _recv_fold(text) + '.method', te == 0x15)
        except Exception:
            return None

    def _delegate_slot_align(self, proof, args, arg_exprs):
        """r7-1 (c)+(d): the spray must BE the plumbing plus the parameters.

        The invoke entry's Win64 signature is `(method_code, params..,
        MethodInfo*)`: the leading value is the receiver's own `method_code`
        field, the trailing value is its own `method` field, and everything
        between is exactly the declared parameter list. One extra register, a
        stale XMM slot, a bound temp instead of the field read, or a count
        that is not `param_count + 2` declines -- the list is never trimmed
        to fit the signature. Returns `(mi, rty, args, arg_exprs)` or None.
        """
        try:
            mi, recv, mc_name, m_name, _generic = proof
            inv = self.meta.methods[mi]
            want = inv.param_count + 2
            if getattr(self, '_xmm_pending', None):
                return None
            # `args` is the trimmed visible list; `arg_exprs` keeps one entry
            # per GPR register (an absent register is a trailing None the
            # placeholder path already tolerates), so only the visible length
            # must equal the signature -- never a caller-side trim.
            if len(args) != want or len(arg_exprs) < want:
                return None
            if (args[0] or '').strip() != mc_name \
                    or (args[-1] or '').strip() != m_name:
                return None
            if arg_exprs[0] is None or arg_exprs[-1] is None:
                return None
            rty = self.il.types[inv.return_type]
            ck = getattr(self.il, '_closed_type_key', None)
            if ck is not None and ck(rty) is None:
                if inv.generic_container != -1:
                    return None
                rty = self._class_type_subst(rty)
                if rty is None or (ck(rty) is None):
                    return None
            if not self.il._return_abi_is_known(rty) or self.il.returns_sret(rty):
                return None
            return (mi, rty,
                    [recv.text] + list(args[1:-1]),
                    [recv] + list(arg_exprs[1:-1]))
        except Exception:
            return None

    def _call(self, ins, asm):
        target = None
        self.ind_slot = None
        self.ic_mi = None
        self._ifm_args = None
        self._ifm_rty = None
        self.delegate_mi = None
        self.delegate_recv = None
        # r7-1: the delegate-invocation-through-the-object proof, when the
        # callee cell is a delegate receiver's own `invoke_impl` field.
        self._dslot_proof = None
        self._call_class_args = None
        # this call's own instantiation, as declared-type evidence for the
        # hint pass (see _call_instantiation_args). Evidence only: every
        # rendering/ABI decision keeps reading the open declaration rows.
        self._hint_inst_args = None
        if ins.op0_kind == OpKind.NEAR_BRANCH64:
            target = ins.near_branch_target
            name = self._call_name(target)
            if __import__('il2cpp.dec.native_math', fromlist=['handle_call']).handle_call(self, ins, asm, target, name): return
        elif ins.op0_kind == OpKind.REGISTER:
            e = self.reg(reg_name(ins.op0_register))
            _ifm = getattr(e, '_ifm', None) if e is not None else None
            if _ifm is not None and len(_ifm) == 5 and _ifm[4] == 'methodPtr':
                # fix 139: methodPtr loaded off a resolved interface entry
                name = _ifm[2]
                self.ic_mi = _ifm[0]
                self._ifm_args = _ifm[1]
                self._ifm_rty = _ifm[3]
            elif e is not None and e.kind == 'vtmethod':
                name = 'VIRT_CALL'
                # `mov rax,[klass+0x138+16N]; call rax` -- the
                # vtmethod expr's own text carries the slot (its
                # recv the receiver); without this the site renders
                # `/*vtable slot None*/` and no arity bound applies
                mvt = _RX_22.search(e.text)
                if mvt is not None:
                    self.vt_recv_slot = int(mvt.group(1))
                    if getattr(e, 'recv', None) is not None:
                        self.vt_recv = e.recv
            elif e is not None and e.kind == 'fptr':
                name = e.text
                # fix 66: an icall thunk cell resolved to a real MethodDef
                self.ic_mi = e._mi
            elif e is not None and e.kind == 'delegate_impl' \
                    and getattr(e, 'recv', None) is not None:
                self.delegate_recv = e.recv
                self.delegate_mi = self._delegate_invoke_method(e.recv.ty)
                self._call_class_args = self._generic_class_args(e.recv.ty)
                name = 'DELEGATE_CALL' if self.delegate_mi is not None \
                    else (e.text + '() /*indirect*/')
            else:
                name = (e.text + '() /*indirect*/') if e else 'indirect()'
                # batch 38b: constant-displacement vtable dispatch
                # through a klass chain the type tracker can't name --
                # the outer `+ 0xNNN` is 0x138 + 16*slot. Only when the
                # base under it is a klass-load chain (`)[0]` tail or a
                # folded getClass()): a bare pointer-field base
                # (`((byte*)bounds.m_Center + 0x338)[0]()`, a native
                # callback table) must not be treated as a vtable.
                if e is not None:
                    # lifter-side text is `*(base + 0xNNN)`; the
                    # `)[0]` tail only appears later in _unsafify
                    mvt2 = _RX_27.search(e.text or '')
                    if mvt2 is not None:
                        c2 = int(mvt2.group(1), 16)
                        b2 = e.text[:mvt2.start()].rstrip()
                        if c2 >= 0x138 and (c2 - 0x138) % 16 == 0 \
                                and (b2.endswith('+ 0x0)')
                                    or b2.endswith('getClass()')):
                            self.ind_slot = (c2 - 0x138) // 16
        elif ins.op0_kind == OpKind.MEMORY:
            if ins.memory_base == IReg.RIP:
                slot = ins.ip_rel_memory_address
                q = self.bin.qword(slot)
                name = self._call_name(q) if (q and self.bin.is_exec_va(q)) else ('sub_%x' % slot)
            else:
                base = self.reg(reg_name(ins.memory_base)) if ins.memory_base != IReg.NONE else None
                idxr = reg_name(ins.memory_index) if ins.memory_index != IReg.NONE else None
                disp = ins.memory_displacement
                _ifm = getattr(base, '_ifm', None) if base is not None else None
                if _ifm is not None and len(_ifm) == 4 and disp == 0 and idxr is None:
                    # fix 139: VirtualInvokeData.methodPtr of a resolved
                    # interface slot -- a managed interface call
                    name = _ifm[2]
                    self.ic_mi = _ifm[0]
                    self._ifm_args = _ifm[1]
                    self._ifm_rty = _ifm[3]
                elif base is not None and base.kind == 'klass' and disp >= KLASS_VTABLE                         and (disp - KLASS_VTABLE) % 16 == 0:
                    slotn = (disp - KLASS_VTABLE) // 16
                    self.vt_recv = base.recv if base.recv is not None else None
                    self.vt_recv_slot = slotn
                    name = 'VIRT_CALL'
                elif base is not None:
                    # r7-1: `call [d.invoke_impl]` on a proved delegate
                    # receiver is a managed invocation, not a native
                    # function-pointer call. Only the PROOF is recorded here:
                    # the fold below is what renames the site, so a proof that
                    # passes but then fails argument alignment (or any decline)
                    # leaves this raw spelling byte for byte unchanged.
                    name = '*(%s %s)()' % (_term_up(base.text), disp_add(disp)) if base.kind != 'klass' else '?'
                    if base.kind != 'klass':
                        self._dslot_proof = self._delegate_slot_invoke(base, disp, idxr)
                else:
                    name = 'call_ptr_%x' % ins.ip
        else:
            name = 'call_%x' % ins.ip

        if target is not None and target == getattr(self, 'rethrow_va', None):
            self.emit(ins.ip, 'throw;', asm)
            for r in VOLATILE:
                self.regs.pop(r, None)
            self._fresh_unknowns()
            return
        if target is not None and target == getattr(self, 'raise_va', None):
            e = self.regs.get('RCX')
            self.emit(ins.ip, 'throw %s;' % (e.text if e else '?'), asm)
            for r in VOLATILE:
                self.regs.pop(r, None)
            self._fresh_unknowns()
            return
        if target is not None:
            # the pad shapes above are this method's own evidence, and a
            # method with no EH pad has none -- fall back to the helpers
            # proven across the whole binary, each in its dominant role,
            # so a pad-less caller stops printing a bare helper call for
            # a throw -- fix 91
            role = (getattr(self, 'eh_helper_set', None) or {}).get(target)
            if role == 'raise_va':
                e = self.regs.get('RCX')
                self.emit(ins.ip, 'throw %s;' % (e.text if e else '?'), asm)
                for r in VOLATILE:
                    self.regs.pop(r, None)
                self._fresh_unknowns()
                return
            if role:
                self.emit(ins.ip, 'throw;', asm)
                for r in VOLATILE:
                    self.regs.pop(r, None)
                self._fresh_unknowns()
                return

        if target is not None:
            # fix 93: the two evidence-named noreturn raisers raise one
            # specific new exception each -- render the throw, not a named
            # call with a fabricated object result.
            raise_exc = self._named_raise_throw(target, name)
            if raise_exc is not None:
                self.emit(ins.ip, 'throw new %s();' % raise_exc, asm)
                for r in VOLATILE:
                    self.regs.pop(r, None)
                self._fresh_unknowns()
                return

        if target is not None and self._is_clr_raise_helper(target):
            # r18-t2: the helper is proved from its own bounded bytes and the
            # first argument is proved to be a metadata-derived Exception
            # allocation; the second (MethodBase for the stack trace) is
            # native plumbing, so the honest source operation is the throw.
            # Anything else keeps the unverified `sub_X(...)` spelling.
            exc_text = self._clr_raise_arg(self.regs.get('RCX'))
            if exc_text is not None:
                self.emit(ins.ip, 'throw %s;' % exc_text, asm)
                for r in VOLATILE:
                    self.regs.pop(r, None)
                self._fresh_unknowns()
                return

        if target is not None and target == self.rt_init_meta:
            # slot init: side effect only
            if self.asm_comments and asm:
                self.emit(ins.ip, '', asm)
            for r in VOLATILE:
                self.regs.pop(r, None)
            for i in range(6):
                self.regs.pop('XMM%d' % i, None)
            self._fresh_unknowns()
            return

        # Fix 130: the jmp-thunk band named after the same routine is
        # `InitializeRuntimeMetadata(slot, true)` and RETURNS the slot's
        # metadata item (`lea rcx,[TypeInfo slot]; call thunk; mov rcx,
        # rax; call il2cpp_object_new` -- EnumBuilder.GetMembers 0x181BD4E80;
        # `lea rcx,[method slot]; call thunk; mov rdx,rax` feeds the raise
        # helper its MethodInfo). Rendering it as an ordinary call bound the
        # result to a fresh `object objN = il2cpp_codegen_initialize_runtime_
        # metadata(typeof(T));` temp, so the allocation read
        # `il2cpp_object_new(objN)` instead of `new T()` (8.5k CS0103 +
        # 3.3k on the fixture gate). The lazy init is runtime plumbing (the
        # wrapper above already drops it); RAX carries the slot's own
        # expression, exactly what a direct `mov rax,[slot]` load reads.
        if target is not None and name == 'il2cpp_codegen_initialize_runtime_metadata':
            slot_e = self.regs.get('RCX')
            for r in VOLATILE:
                self.regs.pop(r, None)
            for i in range(6):
                self.regs.pop('XMM%d' % i, None)
            self._fresh_unknowns()
            if slot_e is not None and not slot_e._unk and slot_e.text \
                    and slot_e.text.strip() not in ('?', '_'):
                res = self._mk(slot_e.text, slot_e.ty, slot_e.kind)
                res._no_bind = True
                self.regs['RAX'] = res
            if self.asm_comments and asm:
                self.emit(ins.ip, '', asm)
            return

        # Unregistered scalar sqrt/domain wrapper.  The structural
        # recognizer proves a double in XMM0 and a double result in XMM0;
        # treating it as an ordinary unknown call would instead spray stale
        # GPR arguments and put a fabricated result in RAX.  Math.Sqrt is the
        # source-level operation on both the hardware and helper arms.
        if target is not None and target == getattr(self, 'rt_sqrt', None):
            value = self.reg('XMM0')
            self._hint_tok(value, _R8_TY)
            text = value.text if value is not None and not value._unk else '?'
            result = self._mk('global::System.Math.Sqrt(%s)' % text, _R8_TY, 'float')
            result._no_bind = True
            for r in VOLATILE:
                self.regs.pop(r, None)
            for i in range(6):
                self.regs.pop('XMM%d' % i, None)
            self._fresh_unknowns()
            self.regs['XMM0'] = result
            if self.asm_comments and asm:
                self.emit(ins.ip, '', asm)
            return

        # Unregistered pure-FP32-unary leaf (ground truth 0x1804cdb00,
        # proved per callee, never by address): the callee reads exactly
        # XMM0 and no GPR/stack argument with no caller-visible effects,
        # and the next instruction consumes a scalar float from XMM0 (see
        # above). Render that shape -- one float argument, a float XMM0
        # result -- instead of the stale-GPR spray with a fabricated
        # `object` RAX result that drops the value (`0f * 20.0f`). The
        # name stays `sub_X`; the managed identity is never inferred.
        if target is not None and _RX_2.fullmatch(name) is not None \
                and self._is_fp32_unary_leaf(target):
            value = self.reg('XMM0')
            width = None
            if value is not None and not value._unk and value.text \
                    and value.text.strip() \
                    and value.text.strip() not in ('?', '_') \
                    and _fp32_arg_ok(value.text):
                width = self._fp32_scalar_next(ins)
            if width is not None:
                rty = _R4_TY if width == 'f' else _R8_TY
                self._hint_tok(value, rty)
                call = '%s(%s)' % (name, value.text)
                for r in VOLATILE:
                    self.regs.pop(r, None)
                for i in range(1, 6):
                    self.regs.pop('XMM%d' % i, None)
                self._fresh_unknowns()
                result = Expr(call, rty, 'float')
                self.regs['XMM0'] = result
                self._bind(result)
                if self.asm_comments and asm:
                    self.emit(ins.ip, '', asm)
                return

        # --- il2cpp_codegen_resolve_icall(sig), EARLY arm: read the
        # signature UNCOUNTED (before the argument build below use-binds
        # it) so the `lea rcx,[sig]` that feeds RCX never materializes
        # as a temp statement. The resolve itself is runtime plumbing:
        # its only render is the annotated fptr in RAX, which the
        # following `call rax` (the guarded invoke) renders as the
        # managed call. An unresolved signature declines to the normal
        # call path below (the honest `sub_` render).
        icall_helper = getattr(self.il, 'rt_icall_resolve', None)
        if target is not None and icall_helper is not None \
                and target == icall_helper:
            a0 = dict.get(self.regs, 'RCX')
            s = None
            if a0 is not None and isinstance(a0.text, str):
                m = _RX_15.match(a0.text)
                if m:
                    s = self.bin.cstr(int(m.group(1), 16), 512)
                else:
                    m = _RX_20.match(a0.text)
                    if m:
                        s = m.group(1)
            ann = None
            ann_mi = None
            if s and '::' in s:
                r = self.il._icall_annotation(s)
                if isinstance(r, dict):
                    ann = r.get('text')
                    ann_mi = r.get('method')
            if ann:
                # The guard load already put the cell's annotated fptr in
                # RAX (`mov rax,[cell]; test; jne; lea; call resolve`) --
                # the resolve returns that same pointer, so KEEP it: the
                # merge lanes then hold one Expr and the guarded invoke
                # folds to the direct managed call. A different shape
                # (the r10 spill guard) gets a fresh annotated fptr.
                # The clobber pops go FIRST -- VOLATILE includes RAX.
                cur = dict.get(self.regs, 'RAX')
                for _vr in VOLATILE:
                    self.regs.pop(_vr, None)
                for i in range(1, 6):
                    self.regs.pop('XMM%d' % i, None)
                self._fresh_unknowns()
                if not (cur is not None and cur.kind == 'fptr'
                        and getattr(cur, '_mi', None) is not None):
                    ex = Expr(ann, None, 'fptr')
                    # fix 66: the eager-resolve twin of the cached-cell
                    # read -- same identity, so the call through it trims
                    # the same way
                    ex._mi = ann_mi
                    self.regs['RAX'] = ex
                else:
                    self.regs['RAX'] = cur
                if self.asm_comments and asm:
                    self.emit(ins.ip, '', asm)
                return

        # --- P/Invoke resolver: il2cpp_codegen_resolve_pinvoke(descriptor)
        # The caller builds a stack descriptor {module_chars@0, module_len@8,
        # entrypoint_chars@0x10, entrypoint_len@0x18, ...} from two literals,
        # the resolver returns the native fnptr, and the caller caches and
        # invokes it. il2cpp strips DllImportAttribute from the attribute
        # blobs, so the managed identity comes from scan_pinvoke_stubs:
        # (module, entrypoint) -> mi. Collect the `&"literal"` texts the
        # site staged (registers uncounted + the tracked stack slots) and
        # pair-match against the map -- the map keys are exact, so the
        # match is the proof. The resolve renders nothing; the guarded
        # invoke folds to the managed DllImport call via _mi.
        pinv_helper = getattr(self.il, 'rt_pinvoke_resolve', None)
        if target is not None and pinv_helper is not None \
                and target == pinv_helper:
            pmap = getattr(self.il, 'pinvoke_map', None) or {}
            if pmap:
                lits = []
                for _r in ('RCX', 'RDX', 'R8', 'R9', 'RAX', 'R10', 'R11'):
                    e = dict.get(self.regs, _r)
                    t = getattr(e, 'text', None)
                    if isinstance(t, str) and t.startswith('&"') \
                            and t.endswith('"'):
                        lits.append(t[2:-1])
                for sv in (getattr(self, 'stack_values', None) or {}).values():
                    t = getattr(sv, 'text', None)
                    if isinstance(t, str) and t.startswith('&"') \
                            and t.endswith('"'):
                        lits.append(t[2:-1])
                ann = None
                ann_mi = None
                for a in lits:
                    for bb in lits:
                        mi = pmap.get((a, bb))
                        if mi is not None:
                            m = self.meta.methods[mi]
                            tdo = self.meta.typedefs[m.declaring]
                            ns = (tdo.namespace + '.') if tdo.namespace else ''
                            ann = '%s%s.%s' % (ns, tdo.name, m.name.lstrip('.'))
                            ann_mi = mi
                            break
                    if ann is not None:
                        break
            else:
                ann = None
                ann_mi = None
            if ann:
                for _vr in VOLATILE:
                    self.regs.pop(_vr, None)
                for i in range(1, 6):
                    self.regs.pop('XMM%d' % i, None)
                self._fresh_unknowns()
                ex = Expr(ann, None, 'fptr')
                ex._mi = ann_mi
                self.regs['RAX'] = ex
                if self.asm_comments and asm:
                    self.emit(ins.ip, '', asm)
                return

        # build arg list
        args = []
        arg_exprs = []
        # fix 58: an argument register still holding the unknown its entry
        # seed / post-call clobber minted has not been written since --
        # and every one of these registers is volatile, so argument setup
        # MUST write it at the call site. Such a slot therefore carries no
        # argument (see work/patch_b58_unkargs.py for the full argument).
        unk_slot = []
        for r in ARG_REGS:
            e = self.regs.get(r)
            arg_exprs.append(e)
            unk_slot.append(e is not None and e._unk)
            if e is not None and getattr(e, '_ifm', None) is not None:
                # fix 139: interface-entry plumbing (the resolve result,
                # its methodPtr / MethodInfo) rides argument registers
                # the arity trim drops; never spill it to a temp
                args.append(e.text)
                continue
            args.append(self._materialize(e, 110) if e else '_')
        gpr_texts = list(args)
        gpr_exprs = list(arg_exprs)
        xmm_exprs = [self.regs.get(x) for x in ARG_XMM]
        self._xmm_pending = []
        for k, x in enumerate(ARG_XMM):
            e = self.regs.get(x)
            if e is not None and not e._unk:
                args.append(e.text)
                self._xmm_pending.append((k, e))
        while args and (args[-1] == '_'
                        or (len(args) <= len(unk_slot) and unk_slot[len(args) - 1])):
            args.pop()
        # an expression that rendered to nothing (killed text, empty slot read)
        # must still occupy its argument position -- `f(a, , b)` is not C#;
        # `_` is the placeholder the absent-register path above already uses.
        args = [a if a and a.strip() else '_' for a in args]

        # The native body itself can settle a shared identity leaf even
        # when thousands of MethodSpecs own its address. Bind the copied
        # RCX value where the call executes; no method name is invented.
        if target is not None and '/*shared body,' in name:
            identity = self._shared_identity_value(
                target, self.il.addr_candidates.get(target), arg_exprs,
                self._xmm_pending)
            if identity is not None:
                if identity._defpos is None:
                    blk = getattr(self.out, 'block', None)
                    identity._defpos = (
                        blk, len(blk.stmts) if blk is not None else len(self.out))
                self._bind(identity)
                for r in VOLATILE:
                    self.regs.pop(r, None)
                for i in range(6):
                    self.regs.pop('XMM%d' % i, None)
                self._fresh_unknowns()
                self.regs['RAX'] = identity
                if self.asm_comments and asm:
                    self.emit(ins.ip, '', asm)
                return

        # These two System.String names share one native string-equality
        # body. Emit its string == behavior without assigning a MethodDef.
        if (target is not None and '/*shared body,' in name
                and self._shared_string_equality(
                    self.il.addr_candidates.get(target), arg_exprs,
                    self._xmm_pending)):
            left, right = [('null' if a == '0' else a) for a in args[:2]]
            bool_ty = self.il.types[
                self.meta.methods[self.il.addr_candidates[target][0][1]].return_type]
            result = Expr('(%s == %s)' % (left, right), bool_ty, 'int')
            self._bind(result)
            for r in VOLATILE:
                self.regs.pop(r, None)
            for i in range(6):
                self.regs.pop('XMM%d' % i, None)
            self._fresh_unknowns()
            self.regs['RAX'] = result
            if self.asm_comments and asm:
                self.emit(ins.ip, '', asm)
            return

        # --- element load: il2cpp_array_getref(arr, i) -> arr[i]
        # The helper bounds-checks and returns the reference itself, so
        # the managed value is the indexed element. Renders in place so
        # the result keeps flowing through the ordinary value path.
        # -- fix 151
        if name == 'il2cpp_array_getref' and len(args) >= 2:
            _ae = arg_exprs[0] if arg_exprs else None
            _arr = (_ae.text if _ae is not None and _ae.text else args[0])
            _idx = args[1]
            if _arr and _arr != '_' and _idx and _idx != '_' \
                    and not _arr.startswith('new '):
                e = Expr('%s[%s]' % (_recv_fold(_arr), _idx),
                         None, 'obj')
                self.regs['RAX'] = e
                if self.asm_comments and asm:
                    self.emit(ins.ip, '', asm)
                return

        # --- parameterless runtime-metadata init: pure plumbing, and it
        # reads NO argument -- the register residue must not travel. The
        # census name (`..._initialize_runtime_metadata`) elides and
        # propagates RCX, which is correct for its one-argument entry;
        # doing that here leaked stale values into RAX (a float lane
        # picked up a pointer). Drop the call and let RAX go unknown.
        # -- fix 152
        if name == 'il2cpp_runtime_init_meta_void':
            for r in VOLATILE:
                self.regs.pop(r, None)
            for i in range(6):
                self.regs.pop('XMM%d' % i, None)
            self._fresh_unknowns()
            if self.asm_comments and asm:
                self.emit(ins.ip, '', asm)
            return

        # --- null check: il2cpp_null_check(obj) has no managed spelling.
        # The helper's whole body guards its argument and returns; C#
        # null checks are implicit, so the statement is dropped and the
        # registers keep flowing (the checked value is untouched by the
        # helper). -- fix 150
        if name == 'il2cpp_null_check':
            if self.asm_comments and asm:
                self.emit(ins.ip, '', asm)
            return

        # --- element store: il2cpp_array_setref(arr, i, v) -> arr[i] = v;
        # The helper returns a GC bitmap word, never a value source code
        # reads, so the managed shape is a statement and RAX goes
        # unknown afterwards. Receiver and index must both be readable
        # (an unshaped text would print as raw pointer arithmetic and
        # is better left honest). -- fix 149
        if name == 'il2cpp_array_setref' and len(args) >= 3:
            # Two source shapes share this helper:
            #  (a) `arr[i] = v;` -- a statement on an existing array;
            #  (b) `new T[n] { v0, v1, ... }` -- a COLLECTION INITIALIZER,
            #      which compiles to one allocation followed by constant-
            #      index stores, then the array is used as a value. That
            #      is the dominant shape here (8,104 of 8,110 sampled
            #      sites), and rendering it per-element would allocate
            #      the array once per element.
            # The array argument's Expr already went through
            # `_array_allocation`, so a hoisted `new T[n]` reads as its
            # own temp (shape (a)); an inline `new T[n]` means the
            # array's value is consumed afterwards (shape (b)). -- fix 149
            _ae = arg_exprs[0] if arg_exprs else None
            _arr = (_ae.text if _ae is not None and _ae.text else args[0])
            _idx, _val = args[1], args[2]
            _inline_new = 'new ' in _arr or _arr.startswith('(')
            if _arr and _arr != '_' and _idx and _idx != '_':
                if _inline_new:
                    # shape (b): accumulate the initializer on the array
                    # expression so the consumer renders `new T[n]{...}`.
                    _inits = getattr(_ae, '_arr_inits', None)
                    if _inits is None:
                        _inits = {}
                        try:
                            _ae._arr_inits = _inits
                        except AttributeError:
                            _inits = None
                    if _inits is not None and _RX_23.fullmatch(_idx.strip()):
                        _inits[int(_idx)] = _val or 'default'
                        self.regs['RAX'] = _ae
                        if self.asm_comments and asm:
                            self.emit(ins.ip, '', asm)
                        return
                else:
                    self.emit(ins.ip, '%s[%s] = %s;' % (
                        _recv_fold(_arr), _idx, _val or 'default'), asm)
                    for r in VOLATILE:
                        self.regs.pop(r, None)
                    for i in range(6):
                        self.regs.pop('XMM%d' % i, None)
                    self._fresh_unknowns()
                    return

        # --- value boxing: il2cpp_value_box(klass, &value) -> (object)(value)
        # the box is an allocation, so a standalone box statement is dead code
        # and dropped; only the value travels on
        rt_box = getattr(self, 'rt_value_box', None)
        if target is not None and len(args) >= 2                 and (target == rt_box or name == 'il2cpp_value_box'):
            v = args[1]
            if v.startswith('&'):
                v = v[1:]
            else:
                pe = arg_exprs[1] if len(arg_exprs) > 1 else None
                if pe is not None:
                    p = self._pointee_of(pe)
                    if p is not None and p.text != pe.text:
                        v = p.text
            for r in VOLATILE:
                self.regs.pop(r, None)
            for i in range(6):
                self.regs.pop('XMM%d' % i, None)
            self._fresh_unknowns()
            self.regs['RAX'] = Expr('(object)(%s)' % v, None, 'obj')
            if self.asm_comments and asm:
                self.emit(ins.ip, '', asm)
            return

        info = self.il.addr_to_method.get(target) if target else None
        recv = arg_exprs[0] if arg_exprs else None
        # A shared-address target: `_call_name` already rendered the honest
        # `sub_x/*shared body*/` fallback above (receiver-blind). Now that
        # args are known, a collision can often be settled for good:
        #  - direct (non-generic) methods: arg0 of an instance/ctor call is
        #    declared by exactly one candidate somewhere in the receiver's
        #    own base chain -- not just its exact type. A `: base()`
        #    constructor call is the common case this exact-match-only
        #    missed: MonoBehaviour's trivial ctor is folded with dozens of
        #    other Unity component ctors, and the receiver is the DERIVED
        #    script, never MonoBehaviour itself, so an exact match never
        #    fires. `call` targets a compile-time-fixed declaration the
        #    same way a vtable slot resolves through the base chain, so
        #    walking it here is the same kind of lookup, not a guess.
        #  - shared generic bodies: IL2CPP v27.1+ passes the exact
        #    instantiation as a hidden trailing argument, resolved through a
        #    lazy metadata usage slot (decode_slot kind 6 / MethodRef) --
        #    the same mechanism that already names typeof()/string-literal
        #    slots elsewhere. If one of this call's raw arguments is that
        #    slot's value (its text is exactly what generic_method_name()
        #    renders for one candidate), that argument IS the callee's
        #    identity -- use it, and drop it from the printed args since
        #    it's compiler plumbing, not something the source wrote.
        cands = self.il.addr_candidates.get(target) if target else None
        if cands and len(cands) > 1:
            recv_td = self._td_of(recv.ty) if recv is not None else None
            if recv_td is None and recv is not None:
                # array-typed receivers (mi 275/326/4047): _td_of maps
                # no array type; Array owns their instance dispatch.
                recv_td = self._array_receiver_td(recv.ty)
            chain = self._legacy_shared_receiver_chain(recv_td)
            hits = [c for c in cands if c[0] == 'method'
                    and self.meta.methods[c[1]].declaring in chain]
            # An sret owner makes RCX buffer evidence, never receiver
            # evidence. Do not let the legacy base-chain match select an
            # owner from the buffer's type when the stricter proof declines.
            if any(c[0] == 'method' and self.il.returns_sret(
                    self.il.types[self.meta.methods[c[1]].return_type]) for c in cands):
                hits = []
            sret_info = self._shared_sret_receiver_target(cands, arg_exprs)
            ctor_info = self._shared_parameterless_ctor_target(cands, recv)
            generics = [c for c in cands if c[0] == 'generic']
            gi, ghit = None, None
            for i, ae in enumerate(arg_exprs):
                if ae is None or not ae.text:
                    continue
                for c in generics:
                    if ae.text == self.il.generic_method_name(c[1]):
                        gi, ghit = i, c
                        break
                if gi is not None:
                    break
            if gi is not None:
                info = ghit
                name = self.il.generic_method_name(ghit[1])
                arg_exprs = arg_exprs[:gi] + arg_exprs[gi + 1:]
                if gi < len(args):
                    args = args[:gi] + args[gi + 1:]
            elif sret_info is not None:
                info = sret_info
                name = self._info_name(info)
            elif ctor_info is not None:
                info = ctor_info
                name = self._info_name(info)
            elif len(hits) == 1:
                info = hits[0]
                m2 = self.meta.methods[info[1]]
                t2 = self.meta.typedefs[m2.declaring]
                ns2 = (t2.namespace + '.') if t2.namespace else ''
                name = '%s%s.%s' % (ns2, t2.name,
                                     m2.name.lstrip('.').replace('|', '_').replace('@', '_'))
            else:
                info = self._shared_object_receiver_target(cands, recv)
                if info is None:
                    info = self._shared_value_receiver_target(cands, recv)
                if info is None:
                    info = self._shared_primitive_equals_target(
                        cands, arg_exprs, target)
                if info is None:
                    info = self._shared_static_arg_target(cands, arg_exprs)
                if info is None:
                    info = self._shared_static_signature_target(cands, arg_exprs)
                if info is None:
                    info = self._shared_same_render_target(cands)
                if info is None:
                    # r11-t2: typed array element + getter's field displacement
                    # + one owning candidate; otherwise the marker stays.
                    info = self._shared_typed_array_getter_target(
                        cands, arg_exprs, target)
                if info is not None:
                    name = self._info_name(info)
        # Fully shared generic bodies: the address may carry one registered
        # owner (or several) while the hidden trailing argument -- a decoded
        # MethodRef usage slot -- names the true instantiation. Trust the
        # slot: it is the callee's identity the runtime itself receives.
        if info is None or info[0] == 'generic':
            for i, ae in enumerate(arg_exprs):
                si = getattr(ae, '_usg_idx', None) if ae is not None else None
                if si is None or not ae.text:
                    continue
                nm6 = self.il.generic_method_name(si)
                if ae.text == nm6:
                    # The vector still uses physical GPR positions here.
                    # An instance call needs a receiver before its hidden
                    # MethodInfo (and sret can only add another argument).
                    # RCX holding that MethodInfo therefore disproves this
                    # identity: metadata helpers also take it as an ordinary
                    # argument. Keep their raw call, not an invented managed
                    # invocation. This is only a negative proof; the legacy
                    # _methodinfo_slot cannot validate closed sret/FP ABIs.
                    if i == 0 and not self.meta.methods[
                            self.il.method_specs[si][0]].is_static:
                        continue
                    info = ('generic', si)
                    name = nm6
                    arg_exprs = arg_exprs[:i] + arg_exprs[i + 1:]
                    if i < len(args):
                        args = args[:i] + args[i + 1:]
                    break
        # fix 147: the identity can also arrive as a POINTER WALK rooted
        # at the same kind of lazy MethodRef cell -- see
        # `_usg_walk_identity`. The walk's root cell is the runtime's
        # own identity and outranks every registered name.
        if info is None and cands and len(cands) > 1:
            walked = self._usg_walk_identity(cands, arg_exprs)
            if walked is not None:
                hit_i, root = walked
                nm6 = self.il.generic_method_name(root)
                info = ('generic', root)
                name = nm6
                arg_exprs = arg_exprs[:hit_i] + arg_exprs[hit_i + 1:]
                if hit_i < len(args):
                    args = args[:hit_i] + args[hit_i + 1:]
        # A fresh delegate plus its metadata method pointer proves the ctor,
        # even when the native body is shared with Invoke specializations.
        delegate_target = None
        iface_delegate = self._interface_delegate_constructor(cands, arg_exprs)
        if iface_delegate is not None:
            info, delegate_target = iface_delegate
            name = self._info_name(info)
        if delegate_target is None and recv is not None and len(arg_exprs) > 1:
            ptr_index = next((i for i, value in enumerate(arg_exprs[1:], 1)
                              if value is not None and value.kind == 'methodinfo'), None)
            ptr = arg_exprs[ptr_index] if ptr_index is not None else None
            invoke = self._delegate_invoke_method(recv.ty) if ptr is not None else None
            if invoke is not None and ptr is not None and ptr.kind == 'methodinfo' \
                    and getattr(ptr, '_mi', None) is not None:
                td = self._td_of(recv.ty)
                ctors = [ci for ci in self.meta.type_methods(self.meta.typedefs[td])
                         if self.meta.methods[ci].name == '.ctor'
                         and self.meta.methods[ci].param_count == 2]
                if len(set(ctors)) == 1:
                    info = ('method', ctors[0])
                    name = self.il.method_simple_name(ctors[0])
                    target_method = self.meta.methods[ptr._mi]
                    target_owner = self.meta.typedefs[target_method.declaring]
                    receiver = arg_exprs[ptr_index - 1] if ptr_index > 1 else None
                    if target_method.is_static:
                        owner = ((target_owner.namespace + '.') if target_owner.namespace else '') + target_owner.name
                    else:
                        owner = _recv_fold(receiver.text) if receiver is not None else None
                    if owner is not None:
                        delegate_target = owner + '.' + target_method.name
        rty = None
        mi = None
        shared_rty = False
        if info and info[0] in ('method', 'generic'):
            mi = info[1] if info[0] == 'method' else self.il.method_specs[info[1]][0]
            if mi is not None and 0 <= mi < len(self.meta.methods):
                rt_idx = self.meta.methods[mi].return_type
                rty = self.il.types[rt_idx] if 0 <= rt_idx < len(self.il.types) else None
                if info[0] == 'generic':
                    closed_return = self.il.candidate_return_type(info)
                    if closed_return is not None:
                        rty = closed_return
                    self._call_class_args = self.il._method_spec_type_args(
                        self.il.method_specs[info[1]][1])
        if info and info[0] == 'generic':
            home = self._proved_struct_home(info, args, rty)
            if home is not None:
                self.slot_types.setdefault(home[0], home[1])
                self._type_hints.setdefault(home[0], home[1])
        # The callee identity can remain honestly ambiguous while every
        # registered owner still declares the exact same closed return type.
        # Use only that all-candidates consensus: it fixes the result register,
        # sret handling, and local declaration without inventing a method name.
        if mi is None and cands and len(cands) > 1:
            consensus = getattr(self.il, 'shared_return_type', None)
            if consensus is not None:  # lightweight test doubles may omit it
                agreed = consensus(target)
                # A managed struct call can be rendered confidently only
                # when its hidden return buffer is an observed address.
                # Otherwise the buffer would leak into the source argument
                # list and RAX is merely its echoed native pointer.
                if agreed is not None and (not self.il.returns_sret(agreed)
                                           or (args and args[0].startswith('&'))):
                    rty = agreed
                    shared_rty = True
        interface_call = self._nullary_interface_dispatch(target, arg_exprs) if mi is None else None
        iface_identity = interface_call is not None
        if interface_call is not None:
            mi, recv, iface_rty = interface_call
            rty = iface_rty
            name = self.il.method_simple_name(mi)
            args, arg_exprs = [recv.text], [recv]
        else:
            _pif = self._param_interface_dispatch(target, arg_exprs) if mi is None else None
            if _pif is not None:
                mi, recv, iface_rty = _pif[:3]
                rty = iface_rty
                name = self.il.method_simple_name(mi)
                if len(_pif) > 3:
                    # fix r5-2: a `None` extra is a forwarded argument the
                    # lifter could not express; the `_` placeholder is the
                    # same token `_render_args` already turned into
                    # `default` for the raw call, and the parameter count
                    # still fixes the arity.
                    _extra = list(_pif[3:])
                    args = [recv.text] + [('_' if a is None else a.text)
                                          for a in _extra]
                    arg_exprs = [recv] + _extra
                else:
                    args, arg_exprs = [recv.text], [recv]
                iface_identity = True
        # Resolve a vtable slot to its metadata method up front, so arg trimming,
        # instance-style rendering and property-accessor folding below apply to
        # virtual calls exactly as they do to direct ones.
        vt_slot = self.vt_recv_slot
        _vt_fb = False
        if name == 'VIRT_CALL' and vt_slot is not None:
            recv0 = recv if recv is not None else getattr(self, 'vt_recv', None)
            recv_td = self._td_of(recv0.ty) if recv0 is not None else None
            vm = self.il.vtable_method(recv_td, vt_slot) if recv_td is not None else None
            if vm is None:
                # fix 140: `obj->klass->vtable[N](obj, ...)` -- the object
                # whose klass the slot was read from (vt_recv) is the
                # dispatch type when arg0's own type is unknown; arg0 may
                # also be the hidden sret buffer (`&objN`), the receiver
                # then being arg1. An sret reading is accepted only when
                # the resolved callee really returns through a buffer.
                _sbuf = bool(args) and args[0].startswith('&')
                _vr = getattr(self, 'vt_recv', None)
                _alts = [_vr]
                if _sbuf and len(arg_exprs) > 1:
                    _alts.append(arg_exprs[1])
                for _r in _alts:
                    if _r is None or _r is recv0:
                        continue
                    _td = self._td_of(_r.ty)
                    _vm = self.il.vtable_method(_td, vt_slot) if _td is not None else None
                    if _vm is None or not (0 <= _vm < len(self.meta.methods)):
                        continue
                    _m = self.meta.methods[_vm]
                    _rt = self.il.types[_m.return_type] \
                        if 0 <= _m.return_type < len(self.il.types) else None
                    if _sbuf != bool(_rt is not None and self.il.returns_sret(_rt)):
                        continue
                    vm, recv0, recv_td = _vm, _r, _td
                    _k = 1 if _sbuf else 0
                    if len(arg_exprs) > _k and len(args) > _k:
                        # the receiver arg is statically typed above the
                        # dispatch type (`GraphNode node` dispatching as a
                        # TriangleMeshNode): spell the cast the member
                        # call needs, as the castclass path does
                        _a = arg_exprs[_k]
                        _atd = self._td_of(_a.ty)
                        try:
                            _chain = self.il.base_chain_tds(_atd) if _atd is not None else ()
                        except Exception:
                            _chain = ()
                        if _m.declaring not in _chain and args[_k] == _a.text:
                            try:
                                _tn = self.il.type_name(_r.ty)
                            except Exception:
                                _tn = None
                            if _tn:
                                args = list(args)
                                args[_k] = '(%s)%s' % (_tn, _a.text)
                                arg_exprs = list(arg_exprs)
                                arg_exprs[_k] = Expr(args[_k], _r.ty, 'obj')
                        # an sret instance call: arg1 is the receiver the
                        # member render folds (`recv`), not the buffer
                        recv = arg_exprs[_k]
                    _vt_fb = True
                    break
            if vm is None and getattr(self, '_cast_narrow', None):
                # fix 140: a dominating inlined castclass names the type
                _k = 1 if (args and args[0].startswith('&') and len(args) > 1) else 0
                for _r in (recv0, getattr(self, 'vt_recv', None)):
                    _nty = self._cast_narrow.get(_r.text) if _r is not None else None
                    if _nty is None:
                        continue
                    _td = self._td_of(_nty)
                    _vm = self.il.vtable_method(_td, vt_slot) if _td is not None else None
                    if _vm is None or not (0 <= _vm < len(self.meta.methods)):
                        continue
                    _m = self.meta.methods[_vm]
                    _rt = self.il.types[_m.return_type] \
                        if 0 <= _m.return_type < len(self.il.types) else None
                    if (_k == 1) != bool(_rt is not None and self.il.returns_sret(_rt)):
                        continue
                    try:
                        _tn = self.il.type_name(_nty)
                    except Exception:
                        _tn = None
                    if not _tn or len(args) <= _k or args[_k] != _r.text:
                        continue
                    args = list(args)
                    args[_k] = '(%s)%s' % (_tn, _r.text)
                    if len(arg_exprs) > _k:
                        arg_exprs = list(arg_exprs)
                        arg_exprs[_k] = Expr(args[_k], _nty, 'obj')
                    vm, recv0, recv_td = _vm, arg_exprs[_k] if len(arg_exprs) > _k else _r, _td
                    if _k == 0 and arg_exprs:
                        recv = arg_exprs[0]
                    _vt_fb = True
                    break
            if vm is not None and 0 <= vm < len(self.meta.methods):
                mi = vm
                m2 = self.meta.methods[vm]
                t2 = self.meta.typedefs[m2.declaring]
                ns2 = (t2.namespace + '.') if t2.namespace else ''
                name = '%s%s.%s' % (ns2, t2.name,
                                     m2.name.lstrip('.').replace('|', '_').replace('@', '_'))
                rt_idx = m2.return_type
                rty = self.il.types[rt_idx] if 0 <= rt_idx < len(self.il.types) else None
                # fix 129b: a slot declared on the receiver's own generic
                # definition sees its class VARs bound by the receiver's
                # GENERICINST arguments (Comparer<float>.Compare(T, T)
                # takes XMM1/XMM2, not RDX/R8).  An ancestor-declared
                # slot maps VARs through the base chain: left unbound.
                if self._call_class_args is None and m2.declaring == recv_td:
                    _cca = self._generic_class_args(recv0.ty)
                    if _cca:
                        self._call_class_args = _cca
                        rty = self._class_type_subst(rty)
        # An icall thunk cell (fix 66) names its method as firmly as a
        # vtable slot does: seat it the same way, so everything below --
        # the arity trim, `_hint_arg_types`, `_positional_args`, the
        # byref/`ref` render, the sret and property folds -- applies.
        # Without this `mi` stays None and the site prints its already
        # resolved name as `Foo.Bar() /*indirect*/(...)` followed by every
        # stale GPR/XMM slot the register file happened to be holding.
        if mi is None and self.ic_mi is not None \
                and 0 <= self.ic_mi < len(self.meta.methods):
            mi = self.ic_mi
            m2 = self.meta.methods[mi]
            t2 = self.meta.typedefs[m2.declaring] \
                if 0 <= m2.declaring < len(self.meta.typedefs) else None
            if t2 is None:
                mi = None
            else:
                ns2 = (t2.namespace + '.') if t2.namespace else ''
                name = '%s%s.%s' % (ns2, t2.name,
                                    m2.name.lstrip('.').replace('|', '_').replace('@', '_'))
                rt_idx = m2.return_type
                rty = self.il.types[rt_idx] \
                    if 0 <= rt_idx < len(self.il.types) else None
                if self._ifm_rty is not None:
                    # fix 139: `IEnumerable<T>.GetEnumerator` returns the
                    # IEnumerator<T> closed from typeof(I) at resolve time
                    if self._ifm_args:
                        self._call_class_args = self._ifm_args
                    rty = self._ifm_rty
                    # the enumerator result flows through a stack home
                    # and a phi copy: materialize it once at the call
                    iface_identity = True
        # Delegate invoke_impl is called with method_code in the managed
        # receiver slot, then the real arguments and trailing runtime
        # plumbing.  The delegate TypeDef's Invoke declaration supplies the
        # exact signature: replace method_code with the delegate receiver and
        # let the ordinary resolved-call path trim and render it.  A hidden
        # sret buffer stays in args[0] and shifts the replacement to args[1].
        if mi is None and self.delegate_mi is not None \
                and 0 <= self.delegate_mi < len(self.meta.methods):
            mi = self.delegate_mi
            m2 = self.meta.methods[mi]
            rt_idx = m2.return_type
            rty = self.il.types[rt_idx] \
                if 0 <= rt_idx < len(self.il.types) else None
            rty = self._class_type_subst(rty)
            dri = 1 if self.il.returns_sret(rty) else 0
            drecv = self.delegate_recv
            if drecv is not None and dri < len(args):
                args[dri] = drecv.text
                if dri < len(arg_exprs):
                    arg_exprs[dri] = drecv
                recv = drecv
                name = 'Invoke'
        # r7-1: the same fold for a delegate read from a field, parameter or
        # local -- the case with no same-method construction to lean on. The
        # identity comes from the receiver's own delegate TypeDef and the
        # argument list must decompose exactly (see `_delegate_slot_align`),
        # so a spray that does not fit keeps the raw text byte for byte.
        if mi is None and self._dslot_proof is not None:
            _al = self._delegate_slot_align(self._dslot_proof, args, arg_exprs)
            if _al is not None:
                mi, rty, args, arg_exprs = _al
                recv = self._dslot_proof[1]
                name = 'Invoke'
                self._call_class_args = None
        for r in VOLATILE:
            self.regs.pop(r, None)
        for i in range(6):
            self.regs.pop('XMM%d' % i, None)
        self._fresh_unknowns()

        # --- fix 139: il2cpp_interface_get_method(obj, typeof(I), S)
        # resolves I's slot S on obj; its VirtualInvokeData feeds a
        # `call [rax]` (see the MEMORY branch above). RAX carries the
        # identity unbound; an unconsumed result keeps the call text.
        if target is not None and name == 'il2cpp_interface_get_method':
            _ifm = self._iface_resolve_target(arg_exprs)
            if _ifm is not None:
                _res = Expr('%s(%s)' % (name, ', '.join(args[:3])), None, 'ptr')
                _res._ifm = _ifm
                _res._ifrecv = arg_exprs[0]
                _res._no_bind = True
                self.regs['RAX'] = _res
                if self.asm_comments and asm:
                    self.emit(ins.ip, '', asm)
                return

        # --- Type.GetType(string) helper: sub_x(name, stale, MethodRef)
        # -> System.Type.GetType(name). The hidden MethodInfo context (R8)
        # and the dead RDX slot are plumbing the source never wrote; the
        # 51-byte body template proved the helper, so the ABI's RCX is
        # the assembly-qualified type name and the result is a Type.
        if target is not None and target in getattr(self, 'rt_type_gettype', ()) \
                and arg_exprs and arg_exprs[0] is not None \
                and arg_exprs[0].text and not arg_exprs[0]._unk:
            _e = self._mk('System.Type.GetType(%s)' % arg_exprs[0].text,
                          self._system_type_ty(), 'obj')
            self.regs['RAX'] = _e
            if self.asm_comments and asm:
                self.emit(ins.ip, '', asm)
            return

        # --- IsInst intrinsic: sub_x(obj, typeof(T)) -> obj as T
        if target is not None and target in getattr(self, 'rt_isinst', ()) \
                and len(arg_exprs) >= 2:
            _obj, _klass = arg_exprs[0], arg_exprs[1]
            if _obj is not None and _klass is not None \
                    and _klass.kind == 'klass' \
                    and isinstance(_klass.text, str) \
                    and _klass.text.startswith('typeof(') \
                    and _klass.text.endswith(')'):
                _tname = _klass.text[len('typeof('):-1]
                _e = self._mk('(%s as %s)' % (_obj.text, _tname),
                              _klass.ty, 'obj')
                self.regs['RAX'] = _e
                if self.asm_comments and asm:
                    self.emit(ins.ip, '', asm)
                return

        # --- Interlocked.CompareExchange(ref loc, value, comparand)
        if target is not None and target in getattr(self, 'rt_interlocked', ()) \
                and len(arg_exprs) >= 3:
            _loc, _val, _cmp = arg_exprs[0], arg_exprs[1], arg_exprs[2]
            if _loc is not None and _val is not None and _cmp is not None \
                    and isinstance(_loc.text, str) and _loc.text.startswith('&'):
                _e = self._mk(
                    'System.Threading.Interlocked.CompareExchange(ref %s, %s, %s)'
                    % (_loc.text[1:], _val.text, _cmp.text),
                    _val.ty if isinstance(_val.ty, tuple) else None, 'obj')
                self.regs['RAX'] = _e
                if self.asm_comments and asm:
                    self.emit(ins.ip, '', asm)
                return

        # --- object allocation helper: sub_x(typeof(T)) -> new T()
        if target is not None and (target == self.rt_alloc
                                   or target in getattr(self, 'rt_allocs', ())) \
                and recv is not None and recv.kind == 'klass':
            tn = self.il.type_name(recv.ty)
            allocation = Expr('new %s()' % tn, recv.ty, 'obj')
            allocation._alloc = allocation.text
            self._stamp_exception_allocation(allocation, recv.ty)
            self.regs['RAX'] = allocation
            if self.asm_comments and asm:
                self.emit(ins.ip, '', asm)
            return

        # --- array allocation: new T[len]
        if target is not None and target in self.rt_arrnew and recv is not None                 and recv.kind == 'klass':
            tn = self.il.type_name(recv.ty)
            dim_rank = 0
            while tn.endswith('[]') or tn.endswith('[,]'):
                dim_rank += 1
                tn = tn[:-2]
            dims = [a for a in args[1:1 + dim_rank] if a and a != '_']
            self.regs['RAX'] = self._array_allocation(
                'new %s[%s]' % (tn, ']['.join(dims) if dims else '0'),
                recv.ty, ins.ip, asm)
            if self.asm_comments and asm:
                self.emit(ins.ip, '', asm)
            return

        # --- write barrier: store(&field, value) -> field = value
        if target is not None and target in self.rt_wbarrier and args:
            dst, src2 = self._wb_operands(args, arg_exprs)
            self._wb_finish(ins.ip, dst, src2, asm)
            ae0 = arg_exprs[0] if arg_exprs else None
            off = getattr(ae0, '_stack_offset', None)
            if off is not None and hasattr(self.il, '_sf_field_size') and len(arg_exprs) > 1:
                self._stack_store(off, 8, arg_exprs[1])
            return
        # --- ambiguous shared body (the `sub_x/*shared body, N
        # candidates*/` honest-fallback case): `mi` is unknown, but every
        # candidate names a call into the SAME compiled machine code, so
        # they all consume the SAME argument registers regardless of which
        # metadata identity is the true one -- trimming to the largest
        # declared arity among them is sound (not a guess at WHICH
        # candidate), and stops a call that actually reads 2-3 registers
        # from dragging along whatever stale GPR/XMM values a `_bind`
        # elsewhere in the method happened to leave behind as bogus extra
        # "arguments" (unrelated read-before-def temps in the render).
        if mi is None and cands and len(cands) > 1:
            # Consensus applies to every candidate, including a root
            # VAR/MVAR inflated to a concrete struct.  Use it for the
            # hidden-buffer slot when available; the raw MethodDef
            # signature cannot classify that ABI.
            want0 = self._shared_arity_cap(cands, rty if shared_rty else None)
            classes = self._shared_slot_classes(cands, rty if shared_rty else None)
            if classes is not None and 'x' in classes \
                    and len(classes) == want0 and len(classes) <= len(ARG_REGS):
                args = self._shared_positional_args(args, classes)
            elif want0 is not None and len(args) > want0:
                args = args[:want0]
            shapes = set()
            for c in cands:
                m3 = None
                if c[0] == 'method':
                    m3 = self.meta.methods[c[1]]
                elif c[0] == 'generic':
                    md3 = self.il.method_specs[c[1]][0]
                    if 0 <= md3 < len(self.meta.methods):
                        m3 = self.meta.methods[md3]
                if m3 is not None:
                    rt3 = self.il.types[m3.return_type] \
                        if 0 <= m3.return_type < len(self.il.types) else None
                    shapes.add((m3.is_static, m3.param_count,
                                bool(rt3 is not None and self.il.returns_sret(rt3))))
            if len(shapes) > 1 and hasattr(self.il, '_sf_field_size'):
                ae0 = arg_exprs[0] if arg_exprs else None
                off = getattr(ae0, '_stack_offset', None)
                if off is not None:
                    for key in [k for k in self.regs if k.startswith('!mem:')]:
                        _, lo, n = key.split(':'); lo, n = int(lo), int(n)
                        if lo <= off < lo + n:
                            del self.regs[key]
                    for addr, slot in self.stack_map.items():
                        if addr == off:
                            self.stack_values.pop(slot, None)
                            break

        # The declared-type evidence the hint pass may substitute with: this
        # call's OWN instantiation, proved from metadata rows only (the
        # MethodSpec the call prints, or the closed generic receiver's own
        # arguments). It types what the callee DECLARES at a bare-token
        # argument or at the home its address names -- never a rendering
        # decision, so the call text is untouched.
        self._hint_inst_args = self._call_instantiation_args(
            info, mi, recv, name)

        # --- struct-return: Foo(&s_N, ...) with valuetype return -> s_N = Foo(...)
        # When the callee is an instance property getter, the sret buffer is
        # arg0 and the RECEIVER is arg1: fold `buf = recv.get_Prop()` to
        # `buf = recv.Prop` (Transform.get_position -> transform.position).
        if args and args[0].startswith('&') and self.il.returns_sret(rty):
            buf = args[0][1:]
            stack_address = getattr(arg_exprs[0], '_stack_offset', None) if arg_exprs else None
            if stack_address is not None and hasattr(self.il, '_sf_field_size'):
                prev = getattr(self, '_sret_home_buf', {}).get(stack_address)
                if prev is not None and prev[1] == rty:
                    buf = prev[0]
                else:
                    buf = self.new_var()
                    self._var_types[buf] = rty
                    hb = getattr(self, '_sret_home_buf', None)
                    if hb is not None:
                        hb[stack_address] = (buf, rty)
            rest = args[1:]
            short2 = None
            if mi is not None and 0 <= mi < len(self.meta.methods):
                m2 = self.meta.methods[mi]
                # This early-return path must rebuild Win64 positions too:
                # parameters five and later live in the stack home area, not
                # in the stale XMM tail of the raw argument list.
                self._hint_arg_types(args, arg_exprs, mi, rty)
                rest = self._positional_args(args, m2, rty)[1:]
                want = m2.param_count + (0 if m2.is_static else 1)
                if len(rest) > want:
                    rest = rest[:want]
                # fix 54c: same declared-parameter render as fix 54's
                # `_hint_arg_types` hook -- which this branch never
                # reaches, because it returns below. Here the sret
                # question is SETTLED rather than inferred (arg0 was
                # peeled off as the buffer), so `rest` is
                # [receiver?] + params exactly and no trust guard is
                # needed. rest[0] of an instance call is the receiver,
                # never a declared param, so the fold below is safe.
                b2 = 0 if m2.is_static else 1
                for pi2, p2 in enumerate(self.meta.method_params(m2)):
                    ai2 = b2 + pi2
                    if ai2 >= len(rest) or not rest[ai2].startswith('&'):
                        continue
                    pt2 = self.il.types[p2.type] \
                        if 0 <= p2.type < len(self.il.types) else None
                    # fix 199: declared-parameter ABI survives the closed
                    # substitution (see _param_abi_keep)
                    pt2 = _param_abi_keep(pt2, self._class_type_subst(pt2))
                    if pt2 is None:
                        break
                    aggregate2 = self._copied_struct_arg(rest[ai2], pt2) \
                        if hasattr(self.il, '_sf_field_size') else None
                    if aggregate2 is not None:
                        rest[ai2] = aggregate2
                        continue
                    bits2 = pt2[1]
                    rep2 = _byref_arg_render(
                        rest[ai2],
                        bool(((bits2 >> 29) & 1)
                             or (bits2 >> 16) & 0xFF == 0x10),
                        self._byval_struct(pt2), True, param_modifier(pt2) or 'ref ')
                    if rep2 is not None:
                        rest[ai2] = rep2
                mbase2 = m2.name.rpartition('.')[2] if '.' in m2.name else m2.name
                if not m2.is_static and rest and rest[0] not in ('?', ''):
                    rt2 = rest[0][1:] if rest[0].startswith('&') else rest[0]
                    # fix 140: a parameter / named-local receiver (`node`)
                    # and the receiver cast `(T)x` fold too -- arg1 of an
                    # sret instance call is the receiver by the ABI
                    if rt2 == 'this' or '.' in rt2 or _BARE_TOKEN_RX.match(rt2) \
                            or _RX_16.match(rt2) \
                            or (_RX_26.match(rt2)
                                and rt2 not in ('null', 'true', 'false', 'default')) \
                            or _RX_24.match(rt2) \
                            or _RX_25.match(rt2):
                        if mbase2 == 'get_Item' and len(rest) == 2:
                            short2 = '%s[%s]' % (rt2, rest[1])
                        elif mbase2.startswith('get_') and len(rest) == 1:
                            short2 = '%s.%s' % (rt2, mbase2[4:].replace('|', '_').replace('@', '_'))
                        elif not mbase2.startswith(('set_', 'get_')) \
                                and mbase2 != '.ctor':
                            short2 = '%s.%s(%s)' % (_recv_fold(rt2), mbase2, ', '.join(rest[1:]))
                # fix 137: static getters, indexer rows and parameter /
                # local receivers (`hits[0]`, `Random.onUnitSphere`)
                if (short2 is None or short2.endswith(')')) and '.' not in m2.name:
                    _sg2 = None
                    if m2.is_static:
                        _own2 = self._static_owner(name, mi)
                        _sg2 = self._accessor_sugar(mi, _own2, list(rest)) if _own2 else None
                    elif rest and rest[0] not in ('?', ''):
                        _r2 = rest[0][1:] if rest[0].startswith('&') \
                            and _REFARG_RX.match(rest[0][1:]) else rest[0]
                        _sg2 = self._accessor_sugar(mi, _r2, list(rest[1:]))
                    if _sg2 is not None and _sg2[0] == 'expr':
                        short2 = _sg2[1]
            self._kill_stale(buf)
            if short2 is not None:
                self.emit(ins.ip, '%s = %s;' % (buf, short2), asm)
            else:
                self.emit(ins.ip, '%s = %s(%s);' % (buf, name, ', '.join(rest)), asm)
            self.slot_types[buf] = rty
            if stack_address is not None and hasattr(self.il, '_sf_field_size'):
                # unknown layout sizes record no facts (an open generic
                # definition has no row): storing a None width crashes the
                # span math below, and piece reads off it would be guesses.
                _sz = self.il._sf_field_size(rty, 0)
                if _sz is not None:
                    self._stack_store(stack_address, _sz, Expr(buf, rty, 'obj'))
            # Win64 sret ABI: the callee echoes the hidden buffer
            # pointer back in RAX, and MSVC callers read the result
            # through it (`movsd xmm1,[rax]`) -- without this binding
            # every such read dereferences a fresh vN unknown, the
            # *(v80 + 0x0) / ((byte*)obj11 + 0x0)[0] family.
            # Size guard (b35c): structs of size <= 8 come back IN RAX
            # by value (MSVC) -- binding those to the buffer invents a
            # pointer (`if (&s_890 != 256)`, 7 sites in the TMP
            # flat-lift files at b35_out1). fix 59d: that guard was a
            # field-offset guess for "spans past 8 bytes"; the exact
            # size now gates the whole fold one level up, so reaching
            # here already means a real buffer. Keeping the old guess
            # too would re-lose the cases it cannot see (a struct whose
            # single field is a 64-byte struct has no offset >= 0x18).
            self.regs['RAX'] = Expr('&%s' % buf, rty, 'ptr')
            self.regs['RAX']._stack_offset = stack_address
            from il2cpp.lifter.materialized import record_materialized_sret
            record_materialized_sret(self, ins, stack_address, rty, buf)
            return



        # --- class-init helpers take just the class
        if ('class_init' in name or name.startswith('il2cpp_runtime_class_init')
                or 'ClassInit' in name) and args:
            args = args[:1]

        # --- trim args to the known signature; instance-style rendering
        # Only a bounded same-block native Il2CppType setup plus the exact
        # core-library signature proves typeof(T); rendered text never does.
        short = recover_type_handle_call(
            self.il, ins, mi, arg_exprs[0] if arg_exprs else None,
            block=getattr(getattr(self, 'out', None), 'block', None))
        if mi is not None and 0 <= mi < len(self.meta.methods):
            m2 = self.meta.methods[mi]
            want = m2.param_count + (0 if m2.is_static else 1)
            # fix 69 (todo lead 5c): a hidden sret buffer that reaches
            # here (the struct-return fold above returns whenever it
            # fires, so getting this far already means it did NOT --
            # register-held buffer, not a literal `&s_N`) still spends
            # args[0] on the buffer. Mirrors _hint_arg_types/
            # _positional_args' own unconditional `ri += 1` two lines
            # below -- they already assume this slot; the trim was the
            # one returns_sret call site that didn't.
            if self.il.returns_sret(rty):
                want += 1
            # hint first: _hint_arg_types reads the raw GPR + XMM-tail
            # layout; `_positional_args` then rebuilds the visible list by
            # ABI position so float params, stack args and the hidden sret
            # slot all land in the right place before any arity trim.
            self._hint_arg_types(args, arg_exprs, mi, rty)
            self._kill_byref_slots(mi, rty, arg_exprs)
            args = self._positional_args(args, m2, rty)
            if len(args) > want:
                args = args[:want]
            args = self._materialize_float_lanes(args, arg_exprs, m2, rty)
            recv_txt = recv.text if recv is not None else ''
            bare_inner = recv_txt[1:] if recv_txt.startswith('&') else recv_txt
            byref = recv_txt.startswith('&') and ('.' in recv_txt
                                                  or _BARE_TOKEN_RX.match(bare_inner))
            if byref:
                recv_txt = recv_txt[1:]
            # A primitive instance call whose hidden `this` is the first
            # field of a struct: print `self.x.Equals(...)`, not
            # `self.Equals(...)` (see _value_receiver_field).
            if recv_txt and not recv_txt.startswith('&'):
                _vfield = self._value_receiver_field(recv, m2)
                if _vfield is not None and _RX_21.match(recv_txt):
                    recv_txt = '%s.%s' % (recv_txt, _vfield)
            mname = m2.name
            # A display budget must not change known instance dispatch. Keep
            # generic methods/constructors on their existing paths until closed
            # ref/ABI recovery is proved. Also require the recovered arg0 to
            # match recv_txt: argument rendering may have materialized a long
            # receiver, and reusing its old text would evaluate it twice.
            _long_instance = (m2.generic_container == -1
                              and not mname.startswith('.'))
            # metadata ctor names carry a leading dot (`.ctor`); the
            # instance join below adds its own
            mdot = (mname[1:] if mname.startswith('.') else mname)
            mdot = mdot.replace('|', '_').replace('@', '_')
            # explicit interface implementations carry dotted accessor names
            # (IFace.get_X); the accessor checks read the last segment
            mbase = mname.rpartition('.')[2] if '.' in mname else mname
            # fix 137: a parameterized property is declared `this[...]`
            # whatever its metadata name (String.Chars), so its accessors
            # fold through the indexer branches below exactly like Item.
            _ap137 = self._accessor_prop(mi) if '.' not in mname else None
            if _ap137 is not None and _ap137[2] >= 1:
                mbase = 'get_Item' if _ap137[0] == 'get' else 'set_Item'
            # a proved generic identity (exact hidden-slot match) prints its
            # closed token; the metadata open name feeds only the guards
            if info is not None and info[0] == 'generic':
                try:
                    gname = self.il.generic_method_name(info[1])
                except Exception:
                    gname = None
                if gname is not None and gname == name:
                    # Split at the LAST dot outside generic brackets:
                    #   Component.GetComponent<UnityEngine.Rigidbody2D>
                    #     -> GetComponent<...>   (dot inside the argument)
                    #   System.Collections.Generic.List<T>.RemoveAll
                    #     -> RemoveAll           (dot after the closing `>`)
                    # The old global rfind('.') handled the first shape but
                    # not the second; the first-bracket variant then broke
                    # `List<T>.RemoveAll` into `List<T>.RemoveAll` after the
                    # receiver (`list1.List<...>.RemoveAll`).
                    _depth = 0
                    _sep = -1
                    for _i, _ch in enumerate(gname):
                        if _ch == '<':
                            _depth += 1
                        elif _ch == '>':
                            _depth = max(0, _depth - 1)
                        elif _ch == '.' and _depth == 0:
                            _sep = _i
                    if _sep >= 0:
                        mdot = gname[_sep + 1:]
            # fix 69b: args[0] is the receiver only when the return
            # does NOT need a hidden sret buffer -- Win64 puts the
            # buffer in RCX and shifts the receiver to RDX when it
            # does. Same `ri` walk as _hint_arg_types/_positional_args
            # two sections up (only consumed below where `not
            # m2.is_static`, so the static+sret case -- buffer only,
            # no receiver to skip -- never reaches it).
            rest_off = 0 if m2.is_static else 1
            if self.il.returns_sret(rty):
                rest_off += 1
            rest = args[rest_off:] if args else []
            # F2-C2: single-field lane args at struct-typed params.
            # `Foo(X.f, ...)` becomes `Foo(X, ...)` when X resolves
            # to the same closed non-enum single-field value type
            # the parameter declares (exact tuple match) and f is
            # that field. Dotted args are never type-hinted, so no
            # stale hint survives; evaluation count is unchanged
            # (one read either way). Generic/sret/arity-mismatched
            # calls, byref params/args, call/complex bases and
            # unknown types keep today's spelling.
            try:
                _c2ps = self.meta.method_params(m2)
            except Exception:
                _c2ps = None
            if _c2ps is not None and m2.generic_container == -1 \
                    and not self.il.returns_sret(rty) \
                    and len(rest) == len(_c2ps):
                for _i, (_a, _p) in enumerate(zip(rest, _c2ps)):
                    try:
                        _pt = self.il.types[_p.type] \
                            if 0 <= _p.type < len(self.il.types) else None
                    except Exception:
                        _pt = None
                    if _pt is None:
                        continue
                    try:
                        _pb = bool((_pt[1] >> 29) & 1)
                    except Exception:
                        continue
                    _m = _RX_5.fullmatch((_a or '').strip())
                    if not _m:
                        continue
                    _x = _m.group(1)
                    _xt = None
                    for _mp in ('_var_types', '_type_hints', 'slot_types'):
                        try:
                            _mm = getattr(self, _mp, None)
                            _xt = _mm.get(_x) if _mm else None
                        except Exception:
                            _xt = None
                        if isinstance(_xt, tuple):
                            break
                    if not isinstance(_xt, tuple):
                        continue
                    try:
                        _xtd = self._td_of(_xt) if hasattr(self, '_td_of') else None
                        _xtdo = self.meta.typedefs[_xtd] \
                            if _xtd is not None and 0 <= _xtd < len(self.meta.typedefs) else None
                        _ch = self.il.instance_field_chain(_xtd) if _xtd is not None else None
                        _en = bool(getattr(_xtdo, 'is_enum', False)) if _xtdo is not None else True
                        _vt = bool(getattr(_xtdo, 'is_valuetype', False)) if _xtdo is not None else False
                    except Exception:
                        continue
                    if _xtdo is None:
                        continue
                    _got = self._single_field_arg(_a, _pt, _pb, _xt, _ch or {}, _en, _vt)
                    if _got is None:
                        continue
                    rest[_i] = _got
                    try:
                        args[rest_off + _i] = _got
                    except Exception:
                        pass
            # Constructors are not callable members in C#. Recover the source
            # initializer when the receiver is this, or complete the exact
            # il2cpp_object_new Expr in place so every alias observes one
            # allocation rather than `new T(args); ... = new T();`.
            init_kind = self._constructor_initializer_kind(m2, recv)
            if init_kind is not None:
                self.emit(ins.ip, '%s..ctor(%s);' %
                          (init_kind, ', '.join(rest)), asm)
                return
            if delegate_target is not None:
                rest = [delegate_target]
            if m2.name == '.ctor' and not m2.is_static \
                    and self._complete_fresh_constructor(recv, rest):
                return
            # property accessors fold through ANY receiver: the accessor's
            # own metadata declares arg0 an instance of the declaring type,
            # so an untyped `*(x + 0x40)` pointee or a `&local` byref still
            # reads correctly as a member (byref receivers: strip the '&')
            acc = (not m2.is_static and recv is not None
                   and recv_txt and recv_txt != '?'
                   and ((mbase.startswith('get_') and not rest)
                        or (mbase.startswith('set_') and len(rest) == 1
                            and not rty_has_value(self, rty))
                        or (mbase == 'get_Item' and 1 <= len(rest) <= 2)
                        or ((mbase.startswith('add_') or mbase.startswith('remove_')) and len(rest) == 1 and not rty_has_value(self, rty)) or (mbase == 'set_Item' and len(rest) == 2)))
            if acc and recv_txt.startswith('&'):
                recv_txt = recv_txt[1:]
            if not m2.is_static and args and recv is not None \
                    and (acc
                         or (recv.kind in ('obj', 'arr', 'str')
                             and ('.' in recv_txt or recv_txt == 'this'
                                  or _BARE_TOKEN_RX.match(recv_txt)))
                         or (recv.kind == 'byref' and byref
                             and ('.' in recv_txt or recv_txt == 'this'
                                  or _BARE_TOKEN_RX.match(recv_txt)))):
                # property accessors
                if mbase.startswith('get_') and not rest:
                    cand = '%s.%s' % (_recv_fold(recv_txt), mbase[4:])
                    if len(cand) < 150 or (_long_instance
                                          and recv_txt == args[0]):
                        short = cand
                elif mbase.startswith('set_') and len(rest) == 1 and not rty_has_value(self, rty):
                    cand = None
                    lv = '%s.%s' % (_recv_fold(recv_txt), mbase[4:])
                    acc_hint = self._hint_accessor_recv(recv, m2)
                    if acc_hint is not None:
                        self.slot_types.setdefault(acc_hint[0], acc_hint[1])
                        self._type_hints.setdefault(acc_hint[0], acc_hint[1])
                    self._kill_stale(lv)
                    self.emit(ins.ip, '%s = %s;' % (lv, rest[0]), asm)
                    for rr in VOLATILE:
                        self.regs.pop(rr, None)
                    return
                elif (mbase.startswith('add_') or mbase.startswith('remove_')) and len(rest) == 1 and not rty_has_value(self, rty):
                    cand = None
                    lv = '%s.%s' % (_recv_fold(recv_txt), mbase[4:] if mbase.startswith('add_') else mbase[7:])
                    self._kill_stale(lv)
                    self.emit(ins.ip, '%s %s= %s;' % (lv, '+' if mbase.startswith('add_') else '-', rest[0]), asm)
                    for rr in VOLATILE:
                        self.regs.pop(rr, None)
                    return
                elif mbase == 'get_Item' and 1 <= len(rest) <= 2:
                    # indexer accessors: recv.get_Item(k) -> recv[k]
                    cand = '%s[%s]' % (_recv_fold(recv_txt), ', '.join(rest))
                    if len(cand) < 150 or (_long_instance
                                          and recv_txt == args[0]):
                        short = cand
                elif mbase == 'set_Item' and len(rest) == 2:
                    lv = '%s[%s]' % (_recv_fold(recv_txt), rest[0])
                    self._kill_stale(lv)
                    self.emit(ins.ip, '%s = %s;' % (lv, rest[1]), asm)
                    for rr in VOLATILE:
                        self.regs.pop(rr, None)
                    return
                else:
                    cand = '%s.%s(%s)' % (_recv_fold(recv_txt), mdot, self._render_args(rest))
                    if len(cand) < 150 or (_long_instance
                                          and recv_txt == args[0]):
                        short = cand
        if short is None and mi is not None and 0 <= mi < len(self.meta.methods):
            m2 = self.meta.methods[mi]
            if m2.is_static and m2.name.startswith('get_') and m2.param_count == 0:
                short = '%s.%s' % (name.rsplit('.', 1)[0], m2.name[4:])
            # fix 137: a static property setter is an assignment
            # (`Gizmos.set_color(c)` -> `Gizmos.color = c;`)
            if short is None and m2.is_static:
                _own = self._static_owner(name, mi)
                _sg = self._accessor_sugar(mi, _own, list(args)) if _own else None
                if _sg is not None and _sg[0] == 'stmt':
                    self._kill_stale(acc_lhs(_sg[1]))
                    self.emit(ins.ip, _sg[1] + ';', asm)
                    for rr in VOLATILE:
                        self.regs.pop(rr, None)
                    return
        # receiver-tracked but not folded, or receiver untracked (byref
        # receivers loaded through usage slots, or plain obj receivers the
        # register tracking missed): for non-static calls arg0 IS the
        # receiver by IL2CPP convention -- fold when it reads as a safe
        # receiver (bare token, dotted member, this, or & of those)
        if short is None and mi is not None and 0 <= mi < len(self.meta.methods) \
                and not self.meta.methods[mi].is_static and args:
            a0 = args[0]
            if a0.startswith('&') and ('.' in a0
                                       or _BARE_TOKEN_RX.match(a0[1:])
                                       or _RX_16.match(a0[1:])):
                a0 = a0[1:]
            if a0 != args[0] or a0 == 'this' or '.' in a0 \
                    or _BARE_TOKEN_RX.match(a0) \
                    or _RX_16.match(a0):
                args[0] = a0
                cand = '%s.%s(%s)' % (_recv_fold(args[0]), mdot, self._render_args(args[1:]))
                # fix 137: proved accessor rows use member syntax
                _sg = self._accessor_sugar(mi, a0, list(args[1:])) \
                    if '.' not in m2.name else None
                if _sg is not None and _sg[0] == 'stmt':
                    self._kill_stale(acc_lhs(_sg[1]))
                    self.emit(ins.ip, _sg[1] + ';', asm)
                    for rr in VOLATILE:
                        self.regs.pop(rr, None)
                    return
                if _sg is not None:
                    cand = _sg[1]
                if len(cand) < 150 or (_long_instance
                                      and recv_txt == args[0]):
                    short = cand
            elif _recv_shaped(a0) and not m2.name.startswith('.'):
                # fix 40: a resolved instance method's arg0 IS the
                # receiver even when it renders as a raw deref, array
                # element, or call result -- the same any-receiver
                # rule the accessor branch above applies
                # (`GameObject.SetActive(obj22[num2], 0)` ->
                # `obj22[num2].SetActive(0)`). ctor names keep their
                # dedicated paths; unshaped texts stay static-style.
                cand = '%s.%s(%s)' % (_recv_fold(a0), mdot, self._render_args(args[1:]))
                # fix 137: proved accessor rows use member syntax
                _sg = self._accessor_sugar(mi, a0, list(args[1:])) \
                    if '.' not in m2.name else None
                if _sg is not None and _sg[0] == 'stmt':
                    self._kill_stale(acc_lhs(_sg[1]))
                    self.emit(ins.ip, _sg[1] + ';', asm)
                    for rr in VOLATILE:
                        self.regs.pop(rr, None)
                    return
                if _sg is not None:
                    cand = _sg[1]
                if len(cand) < 150 or (_long_instance
                                      and recv_txt == args[0]):
                    short = cand
        # --- runtime-helper arity: `name` from rt_names knows the true
        # signature; the register spray's leftover residues exceed it.
        # array_new additionally recovers the `new T[n]` shape even when
        # the klass arg was a nested init call instead of a klass-tracked
        # register (see the klass-kind branch above).
        if name == 'il2cpp_array_new' and args:
            m0 = _RX_7.search(args[0])
            if m0:
                rank = 1 + len(m0.group(3))
                if len(args) > 1 + rank:
                    args = args[:1 + rank]
                dims = [a for a in args[1:1 + rank] if a and a != '_']
                # fix 130: one allocation, one identity -- the same binder
                # the klass-kind branch uses; a bare `new T[n]` Expr is
                # re-printed at every use (each a fresh array).
                self.regs['RAX'] = self._array_allocation(
                    'new %s[%s]' % (m0.group(1), ']['.join(dims) if dims else '0'),
                    None, ins.ip, asm)
                if self.asm_comments and asm:
                    self.emit(ins.ip, '', asm)
                return
        if name == 'il2cpp_object_new' and args and \
                _RX_8.match(args[0]) and 'typeof(' in args[0]:
            m0 = _RX_9.search(args[0])
            if m0:
                allocation = Expr('new %s()' % m0.group(1), None, 'obj')
                allocation._alloc = allocation.text
                # r18-t2: the `typeof(...)` argument Expr carries the exact
                # Il2CppType (and therefore the typedef) that was loaded at
                # this instruction. Prove the derived-Exception ancestor from
                # that metadata, never from the printed type name; an absent
                # or ambiguous chain leaves the allocation unstamped.
                a0 = arg_exprs[0] if arg_exprs and arg_exprs[0] is not None \
                    else None
                if a0 is not None and a0.text == args[0]:
                    self._stamp_exception_allocation(allocation, a0.ty)
                self.regs['RAX'] = allocation
                if self.asm_comments and asm:
                    self.emit(ins.ip, '', asm)
                return
        if name in self.RT_ARITY and len(args) > self.RT_ARITY[name]:
            args = args[:self.RT_ARITY[name]]
        elif _RX_2.fullmatch(name):
            # fix 132: the callee's entry-live registers decide the
            # positional list (see il2cpp/entrylive.py); no proof keeps
            # the four-GPR spray.
            proven = self._entry_live_call_args(target, gpr_exprs, gpr_texts, xmm_exprs)
            if proven is not None:
                # the callee-side proof already fixed the positional list
                # (including XMM slots); a caller-side GPR trim would mistake
                # an XMM position for RCX and drop a real float argument
                args = proven
            else:
                if len(args) > 4:
                    args = args[:4]
                # t3 blocker: no callee proof, so the raw GPR spray is the
                # only spelling. A trailing position whose register native
                # never writes is a stale register, never an argument (and
                # printing it mints an undeclared objN).
                args = self._trim_unproven_trailing_gpr(args[:4]) + args[4:]
        elif getattr(self, 'ind_slot', None) is not None:
            # batch 38b: the indirect vtable-dispatch bound -- same
            # max-arity-across-all-types proof as VIRT_CALL's
            mx2 = self.il.slot_max_arity(self.ind_slot)
            if mx2 is not None and len(args) > mx2:
                args = args[:mx2]
            self.ind_slot = None
        # fix 155: `_` is the internal "this slot rendered to nothing"
        # sentinel -- the trims above and the tail paths compare against
        # it, so it must stay `_` until every decision is made. At the
        # RENDER point it becomes `default`: C# 8 discards cover
        # out-arguments and declarations only, so a bare `_` in an
        # ordinary argument list is CS0103 (235 sites tree-wide). A
        # `default` literal is legal anywhere and states the same thing.
        # A RuntimeFieldHandle argument carries the field whose
        # fieldDefaultValues blob IS the array literal; name the field in a
        # marker so the final text pass can fold the allocation + call into
        # `new T[n] { ... }` (il2cpp/rva.py, dec/build.py::_final_text).
        if name and name.endswith('InitializeArray') and len(arg_exprs) > 1 \
                and len(args) > 1:
            _fld = getattr(arg_exprs[1], '_field', None)
            if _fld is not None:
                args[1] = '/*fld:%d*/ default' % _fld
        call = short if short is not None else '%s(%s)' % (
            name, self._render_args(args))
        # conversion-operator twins (Decimal.op_Explicit x4...): decls
        # render as `explicit/implicit operator`, so a `T.op_X(a)` call
        # names a member that no longer exists. Recast `(R)(a)` for the
        # resolved single-arg collision only; a leading `ref `/`&` (byref
        # group homes) strips to the value, matching the by-value
        # operator decl. ponytail: mi + shape gated; non-colliding op_
        # call spellings keep rendering.
        _m2c = self.meta.methods[mi] \
            if mi is not None and 0 <= mi < len(self.meta.methods) else None
        if _m2c is not None and _m2c.name in ('op_Explicit', 'op_Implicit') \
                and _m2c.is_static and '.' not in _m2c.name and _m2c.generic_container == -1 \
                and len(args) == 1 and args[0] not in ('_', '?', '') and rty is not None:
            try:
                _pc = self.meta.method_params(_m2c)
                _ptc = tuple(self.il.types[p.type] for p in _pc)
                _cc = self.il.op_collision_conv(_m2c.declaring, _m2c.name, _ptc) \
                    if len(_ptc) == 1 else None
                _rtn = self.il.type_name(rty) if _cc is not None else None
            except Exception:
                _cc, _rtn = None, None
            if _cc is not None and _rtn:
                _av = args[0][4:] if args[0].startswith('ref ') else args[0]
                if _av.startswith('&'):
                    _av = _av[1:]
                call = '(%s)(%s)' % (_rtn, _av)
        # --- unresolved vtable slot (receiver type unknown)
        if name == 'VIRT_CALL':
            recv0 = recv if recv is not None else getattr(self, 'vt_recv', None)
            if vt_slot is not None:
                mx = self.il.slot_max_arity(vt_slot)
                if mx is not None and len(args) > mx:
                    args = args[:mx]
            call = '/*vtable slot %s*/ %s(%s)' % (
                vt_slot, recv0.text if recv0 else '?', self._render_args(args))
        self.vt_recv_slot = None
        self.vt_recv = None

        if rty is not None:
            te = self.il._type_enum(rty)
            if te == 0x01:
                self.emit(ins.ip, call + ';', asm)
                if mi is not None and m2.name == '.ctor' and not m2.is_static \
                        and hasattr(self.il, '_sf_field_size'):
                    re0 = arg_exprs[0] if arg_exprs else None
                    off = getattr(re0, '_stack_offset', None)
                    dt = self.meta.typedefs[m2.declaring] \
                        if 0 <= m2.declaring < len(self.meta.typedefs) else None
                    sz = self.il._sf_field_size((m2.declaring, 0x11 << 16), 0) \
                        if dt is not None and dt.is_valuetype else None
                    slot = args[0][1:] if args and args[0].startswith('&') else None
                    if slot is None and args and _RX_16.match(args[0]):
                        # the member fold strips the `&` (1899-1912);
                        # a slot-shaped receiver still names its home
                        # (18054: `s_48.ctor(t0, t1)` lost both `&`
                        # and the receiver's stack offset).
                        slot = args[0]
                    if slot is None and off is not None:
                        for addr, slot_nm in self.stack_map.items():
                            if addr == off:
                                slot = slot_nm
                                break
                    if slot is not None:
                        # construction proof, sizing-independent: the
                        # sized store below still needs off+sz (an open
                        # genericinst ctor has no provable size), but
                        # the home is constructed either way.
                        cs = getattr(self, '_ctor_slots', None)
                        if cs is not None:
                            cs.add(slot)
                    if off is not None and sz is not None and slot is not None:
                        self._stack_store(off, sz, Expr(slot, (m2.declaring, 0x11 << 16), 'obj'))
                        self.slot_types[slot] = (m2.declaring, 0x11 << 16)
                return
            dstreg = self._return_value_register(rty)
            isf = dstreg == 'XMM0'
            # Round 10 (t5): a resolved *non*-MethodSpec call on a closed
            # generic receiver (e.g. `ArrayPool<char>.Rent`, whose declaring
            # method is a plain MethodDef) still declares its return as the
            # DEFINITION's open type (`T[]`). `_call_instantiation_args`
            # already proved THIS call's own class/method arguments above
            # (`_hint_inst_args`); reuse that proof here, at the call, so the
            # returned-value local is typed from evidence captured NOW.
            # Lifetime boundary: a pending call is bound LATER (analyze.py),
            # after later calls have overwritten `_hint_inst_args`, so the
            # closed type must be frozen on the Expr at this instruction --
            # never read from the mutable hint slot at bind time. Rendering
            # (`te`, `isf`, `call`) keeps the open declaration and is byte-
            # identical; only the value's carried type moves. A call with no
            # provable instantiation leaves the open type untouched (decline).
            result_ty = self._hint_closed_type(rty)
            result = Expr(call, result_ty,
                          'obj' if te >= 0x10 else ('float' if isf else 'int'))
            self.regs[dstreg] = result
            # An unresolved shared call was always materialized at its call
            # instruction.  Keep that ordering guarantee when consensus adds
            # its type: identity/purity is still unknown, and delaying a
            # one-use expression could move the call across visible effects.
            if shared_rty:
                self._bind(result)
                return
            # An interface dispatch result regularly flows through a stack
            # home (the enumerator) and a phi copy; left lazy, the home's
            # own declaration and the later `_bind` both materialize the
            # call (a duplicated GetEnumerator whose second instance is the
            # one actually iterated). Materialize once at the call
            # instruction instead, like the shared-return path above.
            # Getters keep the inline property render.
            # fix 140: a slot resolved only through vt_recv / sret / a
            # castclass was materialized at the call while unresolved;
            # keep that ordering (a lazy render duplicates the call)
            if (iface_identity or _vt_fb) and not getattr(self, 'dry', False):
                base = self.meta.methods[mi].name.rpartition('.')[2]
                if not base.startswith('get_'):
                    self._bind(result)
                    return
            # A reference factory has identity and effects. Field/condition
            # expressions copy its text, not its Expr object; binding after
            # such a copy can execute the call again. Materialize a proven
            # static nullary, non-generic own-class factory at the native
            # call site, before any consumer can snapshot the text.
            # Broader reference returns need consumer/stack type propagation
            # repaired first: early binding there can freeze stale T/object.
            if not getattr(self, 'dry', False) and mi is not None and not \
                    self.meta.methods[mi].name.rpartition('.')[2].startswith('get_'):
                if len(call) >= _USE_BIND_MIN and self._dead_shared_forwarder(target, ins):
                    ret = self._dead_shared_forwarder_return(target, ins, call, rty)
                    if ret is not None:
                        self.emit(ins.ip, ret, asm)
                    return
                factory = self.meta.methods[mi]
                if te == 0x12 and not (rty[1] & (1 << 29)) \
                        and factory.is_static and factory.param_count == 0 \
                        and factory.generic_container == -1 \
                        and self._td_of(rty) == factory.declaring:
                    self._bind(result)
                    return
                # Scalar ignored results still run for effect; used scalars
                # retain their lazy render. Short texts cannot be use-traced.
                if len(call) >= _USE_BIND_MIN:
                    pc = getattr(self, '_pending_calls', None)
                    if pc is None:
                        pc = self._pending_calls = []
                    pc.append((result, ins.ip, asm))
                    dp = result._defpos
                    if te == 0x12 and dp is not None and dp[0] is not None:
                        anchors = getattr(self, '_pending_phi_anchors', None)
                        if anchors is None:
                            anchors = self._pending_phi_anchors = {}
                        epoch = getattr(self, '_stmt_insert_epochs', {}).get(id(dp[0]), 0)
                        anchors[id(result)] = (result, dp[0], dp[1], epoch)
            return
        # unresolved-return calls cannot be emitted bare AND kept as a
        # value: the next store/read would re-render the entire call text
        # (`sub_X(...);` then `*(...) = sub_X(...);` -- twin junk). Bind
        # the result: `var s_N = sub_X(...);` is the one statement that
        # carries the call, and every consumer reads s_N. The register
        # map stamps the def position, so the materialization lands
        # exactly where the call instruction sits; a dead result leaves
        # the line in place, which is also correct (the call executes
        # for effect). Dead-var passes keep call-lines.
        # fix 132b: the caller's own code reads XMM0 -- a volatile
        # register the call just clobbered -- as the result, with a
        # scalar width, before touching RAX: the value lives in XMM0.
        if _RX_2.fullmatch(name):
            fw = xmm0_result_width(self.bin, ins.next_ip)
            if fw is None:
                # A branch is not a return-type guess: every bounded native
                # continuation must consume the same scalar low-lane width.
                flow = getattr(self, '_scalar_result_flow', None)
                if flow is not None:
                    fw = flow.width(self, ins)
            if fw is not None:
                r = Expr('(%s)%s' % ('float' if fw == 4 else 'double', call),
                         _R4_TY if fw == 4 else _R8_TY, 'float')
                self.regs['XMM0'] = r
                self._bind(r)
                return
        r = Expr(call, None, '?')
        self.regs['RAX'] = r
        self._bind(r)
        return

    # ------------------------------------------------------------------
