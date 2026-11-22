"""Structural naming of unregistered float math intrinsics.

These CRT helpers have no MethodDef, no export and no registration row: the
only honest evidence is the compiled body.  `name_for_target` therefore takes
a decoded function and returns a managed name ONLY when several independent
facts agree:

  * a scalar float -> double conversion (``cvtss2sd``) of the Win64 XMM0
    argument, and a double -> float narrowing on the return path;
  * the IEEE-754 exponent probe (``0x7F800000`` for the single-precision
    sin/cos guards, ``0x7FF0000000000000`` + ``0x7FF`` for atan2);
  * the exact pi/2 reduction constant ``3FE921FB54442D18`` for sin/cos;
  * a reduction branch after that constant, a sign extraction and a double
    polynomial (many ``mulsd``), never a single coincidental constant;
  * at least two direct calls to executable, *unregistered* helpers -- the
    CRT's errno/feature-flag tail, not a managed method;
  * an odd-quarter sign fold for sin versus an even-quarter fold for cos,
    and a float small-angle path for sin only.

Nothing here look at the target VA, a managed method name or a call-site
argument: moving the same bytes to a different address gives the same name.
A runtime type-check trampoline (`jmp <helper>`) has none of these facts and
stays an honest `sub_`, as do pow/fmod and the other CRT math leaves that
share some (but never all) of the constants.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.expr import _R4_TY
from il2cpp.text import reg_name

_NAMES = {'Math.Sin': ('Sin', ('XMM0',)),
          'Math.Cos': ('Cos', ('XMM0',)),
          'Math.Atan2': ('Atan2', ('XMM0', 'XMM1'))}

_EXP32 = 0x7F800000
_EXP64 = 0x7FF0000000000000
_EXP_BITS = 0x7FF
_PI_OVER_2 = 0x3FE921FB54442D18

_CONVERT = (Mnemonic.CVTSS2SD, Mnemonic.VCVTSS2SD) if HAVE_ICED else ()
_NARROW = ((Mnemonic.CVTSD2SS, Mnemonic.VCVTSD2SS,
            Mnemonic.CVTPD2PS, Mnemonic.VCVTPD2PS) if HAVE_ICED else ())
_MULSS = (Mnemonic.MULSS, Mnemonic.VMULSS) if HAVE_ICED else ()
_ADDSS = (Mnemonic.ADDSS, Mnemonic.VADDSS) if HAVE_ICED else ()
_MULSD = (Mnemonic.MULSD, Mnemonic.VMULSD) if HAVE_ICED else ()
_DIVSD = (Mnemonic.DIVSD, Mnemonic.VDIVSD) if HAVE_ICED else ()
_COPIES = (Mnemonic.MOVAPD, Mnemonic.MOVAPS,
           Mnemonic.VMOVAPD, Mnemonic.VMOVAPS) if HAVE_ICED else ()
_BANNED = (Mnemonic.STMXCSR, Mnemonic.IMUL) if HAVE_ICED else ()
_COND = (Mnemonic.JE, Mnemonic.JNE, Mnemonic.JG, Mnemonic.JGE,
         Mnemonic.JL, Mnemonic.JLE, Mnemonic.JA, Mnemonic.JAE,
         Mnemonic.JB, Mnemonic.JBE) if HAVE_ICED else ()
_SIGN_BRANCH = (Mnemonic.JS, Mnemonic.JNS) if HAVE_ICED else ()


def _imm(ins):
    """All immediate readings of one instruction (iced exposes four widths)."""
    out = set()
    for attr in ('immediate8', 'immediate16', 'immediate32', 'immediate64'):
        try:
            out.add(getattr(ins, attr))
        except Exception:
            pass
    out.discard(None)
    return out


def _has_imm(ins, value):
    return value in _imm(ins)


def _has_imm_after(insns, start, value, window=3):
    return any(_has_imm(ins, value)
               for ins in insns[start + 1:start + 1 + window])


def _copy_near(insns, cvt_at, after):
    """A register-to-register XMM copy adjacent to the conversion.

    Sin saves the original float in a callee-visible XMM register *before*
    `cvtss2sd` (its small-angle arm re-loads that float and uses MULSS);
    cos copies the converted double *after* it.  The relative position is
    the mathematical distinction, not a particular register number.
    """
    lo, hi = ((cvt_at + 1, cvt_at + 9) if after
              else (max(0, cvt_at - 4), cvt_at))
    for k in range(lo, min(hi, len(insns))):
        ins = insns[k]
        if ins.mnemonic not in _COPIES:
            continue
        try:
            if (ins.op0_kind == OpKind.REGISTER
                    and ins.op1_kind == OpKind.REGISTER
                    and reg_name(ins.op1_register).startswith('XMM')
                    and reg_name(ins.op0_register).startswith('XMM')):
                return True
        except Exception:
            pass
    return False


def _sin_tail(insns, floor=0):
    """Odd-quarter sign fold: shift the quadrant, xor two derived bits."""
    n = len(insns)
    for k in range(floor, n - 1):
        ins = insns[k]
        if ins.mnemonic != Mnemonic.SHR or not _has_imm(ins, 1):
            continue
        window = insns[k:k + 12]
        if (any(x.mnemonic == Mnemonic.NOT for x in window)
                and any(x.mnemonic == Mnemonic.OR for x in window)
                and any(x.mnemonic == Mnemonic.AND and _has_imm(x, 1)
                        for x in window)
                and any(x.mnemonic in (Mnemonic.JE, Mnemonic.JNE)
                        for x in window)):
            return True
    return False


def _cos_tail(insns, floor=0):
    """Even-quarter sign fold: `add n,1; and n,2; je/jne`."""
    n = len(insns)
    for k in range(floor, n - 2):
        a, b, c = insns[k], insns[k + 1], insns[k + 2]
        if (a.mnemonic == Mnemonic.ADD and _has_imm(a, 1)
                and b.mnemonic == Mnemonic.AND and _has_imm(b, 2)
                and c.mnemonic in (Mnemonic.JE, Mnemonic.JNE)):
            return True
    return False


def _atan2_signs(insns):
    """At least two sign tests of the converted arguments/result."""
    hits = 0
    for k, ins in enumerate(insns):
        if ins.mnemonic != Mnemonic.TEST:
            continue
        if any(x.mnemonic in _SIGN_BRANCH for x in insns[k:k + 4]):
            hits += 1
    return hits >= 2


def classify(insns, call_targets=()):
    """Return 'Math.Sin' / 'Math.Cos' / 'Math.Atan2' or None.

    `call_targets` are the direct CALL destinations of this body that the
    caller already proved executable and unregistered; this function never
    compares an address against a constant.
    """
    if not HAVE_ICED or not insns or any(i.mnemonic == Mnemonic.INVALID
                                         for i in insns):
        return None
    if len(call_targets) < 2:
        return None
    if any(i.mnemonic in _BANNED for i in insns):
        return None

    cvt = [k for k, i in enumerate(insns) if i.mnemonic in _CONVERT]
    narrow = [k for k, i in enumerate(insns) if i.mnemonic in _NARROW]
    if not cvt or not narrow:
        return None
    pi = [k for k, i in enumerate(insns) if _has_imm(i, _PI_OVER_2)]
    exp32 = sum(1 for i in insns if _has_imm(i, _EXP32))
    exp64 = sum(1 for i in insns if _has_imm(i, _EXP64))
    expbits = sum(1 for i in insns if _has_imm(i, _EXP_BITS))
    btr = sum(1 for i in insns if i.mnemonic == Mnemonic.BTR
              and _has_imm(i, 0x3F))
    mulss = sum(1 for i in insns if i.mnemonic in _MULSS)
    addss = sum(1 for i in insns if i.mnemonic in _ADDSS)
    mulsd = sum(1 for i in insns if i.mnemonic in _MULSD)
    divsd = sum(1 for i in insns if i.mnemonic in _DIVSD)

    if len(cvt) == 2 and not pi and exp64 and expbits and divsd >= 2 \
            and mulsd >= 4 and _atan2_signs(insns):
        # atan2(y, x): two float inputs widened separately, exponent/sign
        # branches on both, then a ratio.  fmod (the other two-argument CRT
        # leaf) widens both too, but has no double-exponent sentinel, uses
        # integer scaling, and calls only one helper.
        return 'Math.Atan2'

    if len(pi) != 1 or exp32 != 1 or not btr or mulsd < 4:
        return None
    pk = pi[0]
    if not any(i.mnemonic in _COND for i in insns[pk + 1:pk + 4]):
        return None
    if not any(k > pk for k in narrow):
        return None

    if (mulss >= 2 and addss >= 2 and _sin_tail(insns, pk)
            and _copy_near(insns, cvt[0], after=False)):
        return 'Math.Sin'
    if (mulss == 0 and addss <= 1 and _cos_tail(insns, pk)
            and _copy_near(insns, cvt[0], after=True)):
        return 'Math.Cos'
    return None


def name_for_target(lift, target):
    """The lazy `_call_name` seam: one cached, decline-by-default answer."""
    if not HAVE_ICED or not target:
        return None
    cache = lift.__dict__.setdefault('_native_math_cache', {})
    if target in cache:
        return cache[target]
    name = None
    try:
        bin_ = lift.bin
        if not bin_.is_exec_va(target):
            return None
        cands = getattr(lift.il, 'addr_candidates', None) or {}
        exports = getattr(bin_, 'exports', None) or {}
        rt = getattr(lift, 'rt_names', None) or {}
        if cands.get(target) or target in exports or target in rt:
            return None
        start, end = lift.il.function_extent(target)
        if start != target or end is None or not 0x20 <= end - start <= 0x1000:
            return None
        code = bin_.read(target, end - start)
        if not code:
            return None
        dec = Decoder(64, code, DecoderOptions.NONE)
        dec.ip = target
        insns = list(dec)
        calls = set()
        for ins in insns:
            if ins.mnemonic != Mnemonic.CALL \
                    or ins.op0_kind != OpKind.NEAR_BRANCH64:
                continue
            t = ins.near_branch_target
            if bin_.is_exec_va(t) and not cands.get(t) and t not in exports:
                calls.add(t)
        name = classify(insns, calls)
    except Exception:
        name = None
    cache[target] = name
    return name


# Review r11-t6 F1: a native float register can hold a slot whose LATER
# declaration turns out to be `object`/`Vector2`; by final render the call
# then reads `Math.Atan2(obj9, vector22)` (CS1503).  Slot names have no type
# at the call instruction, so they are not evidence.  Neither is a concrete
# reference/aggregate/generic type on the Expr or its declaration.
_SLOT_RX = re.compile(r'^s_[0-9a-fA-F]+$')
_NON_SCALAR_ENUMS = frozenset((17, 18, 20, 21, 28, 29))  # VALUETYPE..SZARRAY


def _numeric_arg(lift, e):
    if e is None or getattr(e, '_unk', False) or not getattr(e, 'text', None):
        return False
    text = e.text.strip()
    if text in ('?', '_') or _SLOT_RX.fullmatch(text):
        return False
    types = [getattr(e, 'ty', None),
             getattr(lift, '_var_types', {}).get(text)]
    for ty in types:
        if ty is None or not isinstance(ty, tuple):
            continue
        try:
            if lift.il._type_enum(ty) in _NON_SCALAR_ENUMS:
                return False
        except Exception:
            return False
    return True


def handle_call(lift, ins, asm, target, name):
    """Emit a proved math intrinsic call at the native call instruction.

    A dotted managed name handed to the ordinary call path is treated as an
    unknown callee: the Win64 GPR spray is printed as extra arguments and the
    XMM0 float result is replaced by an `object` in RAX.  That is worse than
    the honest `sub_`.  The proof above establishes a one- (sin/cos) or
    two- (atan2) float XMM ABI, so the callee-side spelling is minted here,
    with a float result and no stale GPR argument.  Returns True only when
    this instruction was handled; every other target keeps its old path.
    """
    if target is None:
        return False
    try:
        proved = name_for_target(lift, target)
        if proved not in _NAMES:
            return False
        op, regs = _NAMES[proved]
        args = []
        for reg in regs:
            e = lift.reg(reg)
            if not _numeric_arg(lift, e):
                return False
            args.append(e.text)
        text = '(float)global::System.Math.%s(%s)' % (op, ', '.join(args))
        result = lift._mk(text, _R4_TY, 'float')
        # The unresolved `sub_X` result path changes only XMM0; clearing
        # other registers would destroy a second math call's argument.
        # Bind once at the call: leaving it lazy duplicates the call at
        # every consumer (measured on these same witnesses).
        lift.regs['XMM0'] = result
        lift._bind(result)
        if getattr(lift, 'asm_comments', False) and asm is not None:
            lift.emit(ins.ip, '', asm)
        return True
    except Exception:
        return False
