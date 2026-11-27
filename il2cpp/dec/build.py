from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.cfg import Block, _objop_fold
from il2cpp.lifter import Lifter
from il2cpp.metadata import MethodDef, TypeDef
from il2cpp.stmt_text import _cond_dewrap
from il2cpp.text import imm_of, reg_name, mask_spans
from il2cpp.initguard import metadata_init_guards, is_init_barrier
from il2cpp.names import safe_ident
from il2cpp.expr import unwrap_accessor_markers
from il2cpp.rva import array_literal
from il2cpp.dec.typedraw import respell_typed_raw_fields
import collections

# Inline `re.<fn>("literal", ...)` calls hoisted to compiled patterns:
# `re` caches 512 patterns, and a lift feeds it 300+ distinct literals,
# so the cache thrashed (re._compile: 17.2 s / 433 k calls / 21 k real
# compilations over 250 lifted methods). `re.sub(p, r, s, c, f)` IS
# `_compile(p, f).sub(r, s, c)`, so these are the same calls.
_RX_1 = re.compile(r'/\*.*?\*/')
_RX_2 = re.compile(r'`\d+(?=<|$)')
_RX_3 = re.compile(r'^\s*switch\b')
_RX_4 = re.compile(r'^\s*(?!return\b|throw\b|goto\b)[\w.<>\[\]]+ __ret( =|;)')
_RX_5 = re.compile(r'^L_[0-9a-fA-F]+:$')
# `InitializeArray(new T[n], /*fld:<field row>*/ default);` -- the lifter names
# the RVA field whose fieldDefaultValues blob IS the array literal (see
# il2cpp/rva.py); this pass folds the allocation + call into `new T[n] { ... }`.
_RX_INITARR = re.compile(
    r'^(\s*)(?:\w+\.)*RuntimeHelpers\.InitializeArray\(([^,]+),'
    r'(?: /\*fld:(\d+)\*/ default)\);$')
_RX_ARR_ALLOC = re.compile(r'^\s*var (\w+) = (new \S+\[\d+\]);$')
_RX_ARR_STORE = re.compile(r'^(\s*)(.+?) = ([^;]+);$')
_RX_NEWARR = re.compile(r'^new (\S+)\[(\d+)\]$')
#: The lifter's transport marker for a resolved handle whose payload the fold
#: declined (non-primitive element, byte-count mismatch, unexpected consumer):
#: normalized back to the pre-existing honest spelling below.
_RX_FLD_MARK = re.compile(r'/\*fld:\d+\*/ default')

class _BuildMixin:
    def __init__(self, lifter: Lifter):
        self.L = lifter
        self._var_types = {}
        self.phi_copies = {}
        self.phi_names = set()
        self.phi_alias = {}
        self.phi_pre = {}
        self._sw_depth = 0
        self._sw_join = -1

    def _typed_raw_field_pass(self, lines, td_index, is_static=False):
        """Single choke point for the r11-t1 late pass and its portable pins.

        `L.il` is binary-local, `td_index` is the lifted method's own
        declaring TypeDef, `self.eh` is the same EH table the Lifter saw,
        and `is_static` comes from the same MethodDef.  Any of those missing
        means the proof cannot be made, so the helper declines, never raises.
        """
        lifter = getattr(self, 'L', None)
        return respell_typed_raw_fields(
            lines, getattr(lifter, 'il', None), td_index,
            eh=getattr(self, 'eh', None), is_static=is_static)

    @staticmethod
    def _memory_rhs_needs_loop_guard(insns):
        """Guard only control flow the native CFG cannot prove.

        Structured direct loops replay their header block inside the loop, so
        memory-derived expressions are recomputed on every native back edge.
        An unresolved or potential indirect branch can still hide an
        unmodelled cycle and therefore keeps the conservative operand fallback.
        """
        for ins in insns or ():
            if ins.flow_control == FlowControl.INDIRECT_BRANCH:
                return True
            if (ins.flow_control in (
                    FlowControl.CONDITIONAL_BRANCH,
                    FlowControl.UNCONDITIONAL_BRANCH)
                    and ins.op0_kind != OpKind.NEAR_BRANCH64):
                return True
        return False

    @staticmethod
    def _allocation_needs_loop_guard(blocks):
        """An actual acyclic CFG permits instruction-local allocation temps.

        Backward branches to a shared error/return tail are not loops. Use
        Kahn's topological test on the prewired native CFG, while retaining
        the guard for unresolved indirect dispatch and *any* actual cycle.
        This does not relax the separate register/memory arithmetic guard.
        """
        for block in blocks:
            if any(ins.flow_control == FlowControl.INDIRECT_BRANCH
                   for ins in block.insns) and (not block.term or block.term[0] != 'switch'):
                return True
        edges = [{s for s in b.succs if 0 <= s < len(blocks)} for b in blocks]
        indegree = [0] * len(blocks)
        for successors in edges:
            for s in successors:
                indegree[s] += 1
        pending = [i for i, n in enumerate(indegree) if n == 0]
        visited = 0
        while pending:
            bid = pending.pop()
            visited += 1
            for s in edges[bid]:
                indegree[s] -= 1
                if indegree[s] == 0:
                    pending.append(s)
        return visited != len(blocks)

    @staticmethod
    def _xor_twin_load_sites(insns, bin):
        """Scalar movsd loads feeding a packed-xor twin stay raw.

        MSVC negates a double3 column as a packed pair (16B load,
        copy, broadcast, two xorps vs the same -0.0 mask, recombine,
        one 16B store) plus a scalar third lane (8B load, xorps vs
        the same mask, 8B store). The packed lanes keep member sugar
        (`val.cN`) while the scalar lane must stay a raw byte deref:
        refining it to `val.cN.z` also mistypes the store `double*`.
        Only scalar 8B loads with a same-mask, same-base packed twin
        at disp - 16 are marked; every unproven shape keeps today's
        spelling, which is at worst cosmetic -- raw is always honest.
        """
        out = set()
        if not insns or bin is None:
            return out
        _NEG0 = b'\x00\x00\x00\x00\x00\x00\x00\x80'
        _XOR = (Mnemonic.XORPS, Mnemonic.XORPD)
        _COPY = (Mnemonic.MOVAPS, Mnemonic.MOVAPD)
        _W16 = (Mnemonic.MOVUPS, Mnemonic.MOVUPD,
                Mnemonic.MOVAPS, Mnemonic.MOVAPD)
        _W8 = (Mnemonic.MOVSD, Mnemonic.MOVQ)
        _W4 = (Mnemonic.MOVSS, Mnemonic.MOVD)
        _NONW = (Mnemonic.CMP, Mnemonic.TEST, Mnemonic.COMISS,
                 Mnemonic.UCOMISS, Mnemonic.COMISD, Mnemonic.UCOMISD)

        def writes(ins, reg):
            return (ins.op0_kind == OpKind.REGISTER
                    and reg_name(ins.op0_register) == reg
                    and ins.mnemonic not in _NONW)

        def trace(reg, before):
            cur = reg
            for pos in range(before - 1, max(-1, before - 201), -1):
                ins = insns[pos]
                if ins.mnemonic == Mnemonic.CALL:
                    return None
                if not writes(ins, cur):
                    continue
                mn = ins.mnemonic
                if mn in _COPY and ins.op1_kind == OpKind.REGISTER:
                    cur = reg_name(ins.op1_register)
                    continue
                if mn in (Mnemonic.UNPCKHPD, Mnemonic.UNPCKLPD) \
                        and ins.op1_kind == OpKind.REGISTER \
                        and reg_name(ins.op1_register) == cur:
                    continue
                if mn in _W16 + _W8 + _W4 \
                        and ins.op1_kind == OpKind.MEMORY:
                    if ins.memory_base == IReg.RIP:
                        return ('const', ins.ip_rel_memory_address)
                    if ins.memory_index != IReg.NONE \
                            or ins.memory_base == IReg.NONE:
                        return None
                    w = 16 if mn in _W16 else (8 if mn in _W8 else 4)
                    return ('mem', reg_name(ins.memory_base),
                            ins.memory_displacement, w, ins.ip)
                return None
            return None

        lanes = []
        for pos, ins in enumerate(insns):
            if ins.mnemonic not in _XOR \
                    or ins.op0_kind != OpKind.REGISTER \
                    or ins.op1_kind != OpKind.REGISTER:
                continue
            dst = reg_name(ins.op0_register)
            src = reg_name(ins.op1_register)
            if dst == src:
                continue
            for lane_reg, mask_reg in ((dst, src), (src, dst)):
                lane = trace(lane_reg, pos)
                mask = trace(mask_reg, pos)
                if lane is None or mask is None or mask[0] != 'const':
                    continue
                try:
                    const = bytes(bin.read(mask[1], 8))
                except Exception:
                    continue
                if const != _NEG0 or lane[0] != 'mem':
                    continue
                lanes.append((mask[1], lane[1], lane[2], lane[3], lane[4]))
        packed = set()
        for (maddr, base, disp, w, _lip) in lanes:
            if w == 16:
                packed.add((maddr, base, disp))
        for (maddr, base, disp, w, lip) in lanes:
            if w == 8 and (maddr, base, disp - 16) in packed:
                out.add(lip)
        return out

    @staticmethod
    def _sqrt_low_lane_sites(insns, helper):
        """Prove packed instructions whose high lane cannot be observable.

        MSVC emits ``ucomisd; ja helper; sqrtpd`` diamonds even for scalar
        source Math.Sqrt.  The alternate helper consumes and returns only
        XMM0's low double, so a high lane used after the join would make the
        two native arms disagree.  Pair the exact branch, helper call and
        normal SQRTPD before allowing Lifter's scalar expression model.
        """
        out = {'root': set(), 'convert': set(), 'narrow': set()}
        if helper is None:
            return out

        non_writers = (Mnemonic.CMP, Mnemonic.TEST, Mnemonic.COMISS,
                       Mnemonic.UCOMISS, Mnemonic.COMISD, Mnemonic.UCOMISD)

        def reads(ins, reg):
            return ((ins.op0_kind == OpKind.REGISTER
                     and reg_name(ins.op0_register) == reg)
                    or (ins.op1_kind == OpKind.REGISTER
                        and reg_name(ins.op1_register) == reg))

        def writes(ins, reg):
            return (ins.op0_kind == OpKind.REGISTER
                    and reg_name(ins.op0_register) == reg
                    and ins.mnemonic not in non_writers)

        def prior_write(reg, before, floor):
            for pos in range(before - 1, floor - 1, -1):
                if writes(insns[pos], reg):
                    return pos
            return None

        moves = (Mnemonic.MOVAPS, Mnemonic.MOVAPD, Mnemonic.MOVSD)
        scalar_ops = (Mnemonic.ADDSD, Mnemonic.SUBSD,
                      Mnemonic.MULSD, Mnemonic.DIVSD)
        conversions = (Mnemonic.CVTPS2PD, Mnemonic.CVTDQ2PD)

        for call_pos, call in enumerate(insns):
            if not (call.mnemonic == Mnemonic.CALL
                    and call.op0_kind == OpKind.NEAR_BRANCH64
                    and call.near_branch_target == helper):
                continue
            alt_pos = call_pos
            source = 'XMM0'
            if (call_pos and insns[call_pos - 1].mnemonic in moves
                    and insns[call_pos - 1].op0_kind == OpKind.REGISTER
                    and reg_name(insns[call_pos - 1].op0_register) == 'XMM0'
                    and insns[call_pos - 1].op1_kind == OpKind.REGISTER):
                alt_pos -= 1
                source = reg_name(insns[alt_pos].op1_register)

            branch_pos = None
            for pos in range(alt_pos - 1, max(-1, alt_pos - 101), -1):
                branch = insns[pos]
                if (branch.mnemonic == Mnemonic.JA
                        and branch.op0_kind == OpKind.NEAR_BRANCH64
                        and branch.near_branch_target == insns[alt_pos].ip):
                    branch_pos = pos
                    break
            if branch_pos is None:
                continue

            compared = False
            for pos in range(branch_pos - 1, max(-1, branch_pos - 8), -1):
                probe = insns[pos]
                if probe.mnemonic == Mnemonic.UCOMISD and reads(probe, source):
                    compared = True
                    break
                if probe.flow_control != FlowControl.NEXT:
                    break
            if not compared:
                continue

            roots = [pos for pos in range(branch_pos + 1, alt_pos)
                     if insns[pos].mnemonic == Mnemonic.SQRTPD
                     and reads(insns[pos], source)]
            if len(roots) != 1:
                continue
            root_pos = roots[0]
            root = insns[root_pos]
            out['root'].add(root.ip)

            floor = max(0, branch_pos - 40)
            defining = prior_write(source, root_pos, floor)
            if defining is not None:
                definition = insns[defining]
                if definition.mnemonic in conversions:
                    out['convert'].add(definition.ip)
                elif (definition.mnemonic in scalar_ops
                        and definition.op1_kind == OpKind.REGISTER):
                    # One observed form subtracts a just-converted float from
                    # an existing double before the root.  SUBSD reads only
                    # that source's low lane, so the same proof applies.
                    operand = reg_name(definition.op1_register)
                    producer = prior_write(operand, defining,
                                           max(0, branch_pos - 50))
                    if (producer is not None
                            and insns[producer].mnemonic in conversions):
                        out['convert'].add(insns[producer].ip)

            root_dst = reg_name(root.op0_register)
            for pos in range(root_pos + 1, alt_pos):
                probe = insns[pos]
                if (probe.mnemonic == Mnemonic.CVTPD2PS
                        and probe.op1_kind == OpKind.REGISTER
                        and reg_name(probe.op1_register) == root_dst):
                    out['narrow'].add(probe.ip)
        return out

    # ==================================================================
    def _r30_zero_rax_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r30-t1 body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/refzero.py; this method only
        hands it the MethodDef, the exact extent decoded for that method and
        the final lines.  It never touches the return-literal emitter, so the
        r19--r29 recoveries and their pins stay byte-identical.
        """
        from il2cpp.dec.refzero import rewrite_zero_rax_reference_return
        return rewrite_zero_rax_reference_return(self, m, lines)

    def _r40_char_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r40-t1 body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/charnarrow.py; this method only
        hands it the MethodDef, the exact extent decoded for that method and
        the final lines.  It never touches a return-literal emitter, so the
        r19--r39 recoveries and their pins stay byte-identical.
        """
        from il2cpp.dec.charnarrow import rewrite_char_integer_literals
        return rewrite_char_integer_literals(self, m, lines)

    def _r41_int_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r41-t1 body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/intsigned.py; this method only
        hands it the MethodDef, the exact extent decoded for that method and
        the final lines.  It re-SPELLS an existing uint-range int literal (no
        cast), a different mechanism from r40, and never touches a
        return-literal emitter, so the r19--r40 recoveries and their pins stay
        byte-identical.
        """
        from il2cpp.dec.intsigned import rewrite_int_uint_literals
        return rewrite_int_uint_literals(self, m, lines)

    def _r42_uint_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r42-A body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/intunsigned.py; this method only
        hands it the MethodDef, the exact extent decoded for that method and
        the final lines.  It re-SPELLS a bare negative literal held by a
        uint/ulong home as unsigned hex (no cast).  It runs after the r40 and
        r41 chokes and never touches their lines or any r19--r39 product.
        """
        from il2cpp.dec.intunsigned import rewrite_unsigned_integer_literals
        return rewrite_unsigned_integer_literals(self, m, lines)

    def _r42_enum_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r42-E body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/enumcast.py; this method only
        hands it the MethodDef, THIS fixture's metadata, the exact extent
        decoded for that method and the final lines.  It inserts an explicit
        namespace-qualified enum cast where the local's OWN declaration is a
        unique metadata enum TypeDef, so r19--r41 recoveries and their pins
        stay byte-identical.
        """
        from il2cpp.dec.enumcast import rewrite_enum_bare_int_casts
        return rewrite_enum_bare_int_casts(self, m, lines)

    def _r42B_bool_int_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r42-B body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/boolasint.py; this method only
        hands it the MethodDef, the exact extent decoded for that method and
        the final lines.  It re-TYPES a proved bool local to int (no cast, no
        literal re-spelling), a different mechanism from r40/r41, and never
        touches a return-literal emitter, so the r19--r41 recoveries and their
        pins stay byte-identical.
        """
        from il2cpp.dec.boolasint import rewrite_bool_as_int
        return rewrite_bool_as_int(self, m, lines)

    def _r43_refzero_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r43-A body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/refzeroassign.py; this method
        hands it the MethodDef, THIS fixture's Il2Cpp, the exact extent decoded
        for that method and the final lines.  It re-SPELLS a bare `X = 0;` on a
        local whose OWN body declaration is `string`/`T[]` as `X = null;`,
        disjoint from the r33--r37 `== 0` comparison passes and from every
        r19--r42 literal/cast/retype product.  Run outermost so it sees the
        final spellings; a decline returns the input object byte-for-byte.
        """
        from il2cpp.dec.refzeroassign import rewrite_refzero_assignments
        return rewrite_refzero_assignments(self, m, lines)

    def _r43_bool01_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r43-B body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/boolzeroone.py; it replaces only
        the literal token of whole-statement `bool X = 0/1;` / `X = 0/1;` on a
        bool home with all-Boolean uses (CS0029 -> false/true), disjoint from
        r42-B's bool-as-int retype.  Outermost; a decline is byte-for-byte.
        """
        from il2cpp.dec.boolzeroone import rewrite_bool_zero_one
        return rewrite_bool_zero_one(self, m, lines)

    def _r45_objbool_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r45-A body-text choke: the last, fully rendered body lines.

        Re-TYPEs a proved byte-boolean `object NAME = (cond ? 1 : 0);` home
        to `bool NAME = cond;` (declaration line only) via the native type-
        recovery proof in il2cpp/dec/objbool.py; disjoint from the r33--r37
        comparison and r40--r44 literal/cast families. Outermost; decline is
        byte-for-byte.
        """
        from il2cpp.dec.objbool import rewrite_object_boolean_homes
        return rewrite_object_boolean_homes(self, m, lines)

    def _r45_B_objboolcall_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r45-B body-text choke: the last, fully rendered body lines.

        Re-TYPEs an object home assigned a call whose own metadata returns
        bool (all same-name candidates + call/byte-test ABI + all-Boolean
        uses) to `bool NAME = call;` (declaration line only), in
        il2cpp/dec/objboolcall.py; line-disjoint from r45-A. Outermost; a
        decline is byte-for-byte.
        """
        from il2cpp.dec.objboolcall import rewrite_obj_bool_call_homes
        return rewrite_obj_bool_call_homes(self, m, lines)

    def _r46_A_floatbits_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r46-A body-text choke: the last, fully rendered body lines.

        Re-SPELLs a proved IEEE-754 binary32 bit-pattern decimal assigned to a
        float home as its shortest round-trip float literal (e.g.
        `real3 = 1065353216;` -> `real3 = 1.0f;`), in il2cpp/dec/floatbits.py.
        It uses only THIS body's own declaration/RHS tokens and the same
        MethodDef's own decoded extent (native immediate proof); no VA, name,
        MI, sample constant or file text reaches the decision.  Outermost; a
        decline returns the input object byte-for-byte.
        """
        from il2cpp.dec.floatbits import rewrite_float_bit_pattern_literals
        return rewrite_float_bit_pattern_literals(self, m, lines)

    def _r46_B_bool_int_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r46-B body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/boolint.py; this method only
        hands it the MethodDef and the exact extent decoded for that method
        plus the final lines.  It re-TYPES a proved bool home holding a plain
        decimal integer outside {0,1} (declaration bool->int and whole-RHS
        true/false->1/0), disjoint from r42-B/r43-B/r45-A/B and from r46-A.
        Outermost; a decline is byte-for-byte.
        """
        from il2cpp.dec.boolint import rewrite_bool_int_homes
        return rewrite_bool_int_homes(self, m, lines)

    def _r48_U_narrowuint_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r48-U body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/narrowuint.py; this method only
        hands it the MethodDef and the exact extent decoded for that method
        plus the final lines.  It re-SPELLS a proved uint-range plain decimal
        held by a byte/ushort home as `unchecked((byte|ushort)Vu)`, changing only
        that literal token.  The FNV `imul` accumulator family and every other
        shape decline byte-for-byte.  It is disjoint from r40 (char), r41 (int),
        r42-A (unsigned hex) and every comparison/return/cast/bool/float rule.
        Outermost; a decline returns the input object byte-for-byte.
        """
        from il2cpp.dec.narrowuint import rewrite_narrow_uint_literals
        return rewrite_narrow_uint_literals(self, m, lines)

    def _r49_D1_zerofloat_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r49-D1 body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/zerofloat.py; this method only
        hands it the MethodDef and the exact extent decoded for that method
        plus the final lines.  It re-SPELLS the RHS token of a whole-statement
        `NAME = 0f;` / `NAME = 0d;` assignment held by a non-float integral home
        (fix 97b's declaration-only zero normalization applied to the assignment
        form) as `NAME = 0;`, value-faithful to the native zero.  Every float,
        double, object, string, bool and declaration-form line stays
        byte-identical.  It is disjoint from r30/r40/r41/r42/r43/r45/r46/r48
        and from fix 97b.  Outermost; a decline returns the input object
        byte-for-byte.
        """
        from il2cpp.dec.zerofloat import rewrite_zero_float_assignments
        return rewrite_zero_float_assignments(self, m, lines)

    def _r49_A1_intwide_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r49-A1 body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/intwide.py; this method only
        hands it the MethodDef and the exact extent decoded for that method
        plus the final lines. It re-SPELLS a proved plain decimal above
        UInt32.MaxValue held by an already-rendered `int` home as its
        signed_low32 literal, extending r41's range predicate one step with a
        FULL 64-bit own-immediate gate and a native `imul` gate. This is a
        line-local compile repair of the rendered int home (NOT recovery of
        the original 64-bit mask type -- see intwide.py's caveat). Outermost;
        a decline returns the input object byte-for-byte.
        """
        from il2cpp.dec.intwide import rewrite_int_wide_literals
        return rewrite_int_wide_literals(self, m, lines)

    def _r50_B2_wideshift_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r50-B2 body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/wideshift.py; this method only
        hands it the MethodDef and the exact extent decoded for that method
        plus the final lines.  It splices an explicit `(ulong)` cast on a narrow
        operand of a rendered `IDENT << N` (32<=N<=63) when THIS extent proves a
        64-bit `shl r64,N` with the same N among its own immediates.  It never
        casts the whole expression (CS0020 wrong-value) and never touches a
        right shift, a wide home or a forbidden identity/name/VA input.  It
        runs outermost, after r49-A1/r49-D1/r48-U/r46-B, so a decline is
        byte-for-byte and every earlier round's pins stay unchanged.
        """
        from il2cpp.dec.wideshift import rewrite_narrow_wide_shifts
        return rewrite_narrow_wide_shifts(self, m, lines)

    def _r51_C5_varshift_body_pass(self, m: MethodDef, lines: List[str]) -> List[str]:
        """r51-C5 body-text choke: the last, fully rendered body lines.

        The new mechanism lives in il2cpp/dec/varshift.py; this method only
        hands it the MethodDef and the exact extent decoded for that method
        plus the final lines.  It splices an explicit `(ulong)` cast on the
        operand of a rendered `IDENT << (expr & 63)` when THIS extent proves a
        64-bit `shl r64, cl` with the x86-64 six-bit count mask.  It never casts
        the whole expression (CS0020 wrong-value), changes the count, or widens
        a right shift; decline is byte-for-byte.  It runs outermost, wrapping
        r50-B2/r49-A1/r49-D1/r48-U/r46-B/.../r30 so an earlier round's pins stay
        unchanged.
        """
        from il2cpp.dec.varshift import rewrite_variable_count_shifts
        return rewrite_variable_count_shifts(self, m, lines)

    def lift_method(self, m: MethodDef, td: TypeDef) -> List[str]:
        # Recovery is transactional: normal state/output always belongs to
        # this decompiler; a proved attempt runs in a disjoint arena.
        self.L._entry_int32_capture = None
        baseline = self._lift_method(m, td)
        self._entry_int32_status = 'disabled'
        if not getattr(self, '_entry_int32_recovery', True):
            chain = self._r46_A_floatbits_body_pass(
                m, self._r45_B_objboolcall_body_pass(
                    m, self._r45_objbool_body_pass(
                        m, self._r43_bool01_body_pass(
                            m, self._r43_refzero_body_pass(
                                m, self._r42B_bool_int_body_pass(
                                    m, self._r42_enum_body_pass(
                                        m, self._r42_uint_body_pass(
                                            m, self._r41_int_body_pass(
                                                m, self._r40_char_body_pass(
                                                    m, self._r30_zero_rax_body_pass(
                                                        m, baseline)))))))))))
            return self._r51_C5_varshift_body_pass(
                m, self._r50_B2_wideshift_body_pass(
                    m, self._r49_A1_intwide_body_pass(
                        m, self._r49_D1_zerofloat_body_pass(
                            m, self._r48_U_narrowuint_body_pass(
                                m, self._r46_B_bool_int_body_pass(m, chain))))))
        self._entry_int32_status = 'not-candidate'
        insns = getattr(self, '_flat_insns', ())
        # Keep the overwhelmingly common path free of recovery imports/cache
        # allocation. The recovery preflight repeats these filters before its
        # exact native/metadata/ABI/CFG proofs; this is only a cheap rejection.
        if (getattr(self.L, 'asm_comments', False) or getattr(self, 'eh', None)
                or getattr(self.L, '_current_method', None) is not m
                or not insns or len(insns) > 512
                or not any(ins.mnemonic == Mnemonic.CVTDQ2PS for ins in insns)):
            chain = self._r46_A_floatbits_body_pass(
                m, self._r45_B_objboolcall_body_pass(
                    m, self._r45_objbool_body_pass(
                        m, self._r43_bool01_body_pass(
                            m, self._r43_refzero_body_pass(
                                m, self._r42B_bool_int_body_pass(
                                    m, self._r42_enum_body_pass(
                                        m, self._r42_uint_body_pass(
                                            m, self._r41_int_body_pass(
                                                m, self._r40_char_body_pass(
                                                    m, self._r30_zero_rax_body_pass(
                                                        m, baseline)))))))))))
            return self._r51_C5_varshift_body_pass(
                m, self._r50_B2_wideshift_body_pass(
                    m, self._r49_A1_intwide_body_pass(
                        m, self._r49_D1_zerofloat_body_pass(
                            m, self._r48_U_narrowuint_body_pass(
                                m, self._r46_B_bool_int_body_pass(m, chain))))))
        from il2cpp.dec.entrycapture import recover_entry_int32
        chain = self._r46_A_floatbits_body_pass(
            m, self._r45_B_objboolcall_body_pass(
                m, self._r45_objbool_body_pass(
                    m, self._r43_bool01_body_pass(
                        m, self._r43_refzero_body_pass(
                            m, self._r42B_bool_int_body_pass(
                                m, self._r42_enum_body_pass(
                                    m, self._r42_uint_body_pass(
                                        m, self._r41_int_body_pass(
                                            m, self._r40_char_body_pass(
                                                m, self._r30_zero_rax_body_pass(
                                                    m, recover_entry_int32(
                                                        self, m, td, baseline))))))))))))
        return self._r51_C5_varshift_body_pass(
            m, self._r50_B2_wideshift_body_pass(
                m, self._r49_A1_intwide_body_pass(
                    m, self._r49_D1_zerofloat_body_pass(
                        m, self._r48_U_narrowuint_body_pass(
                            m, self._r46_B_bool_int_body_pass(m, chain))))))

    def _lift_method(self, m: MethodDef, td: TypeDef) -> List[str]:
        # the proven EH helper set is evidence about the binary, not about
        # this method, so it is built once and reused. Every field the scan
        # touches is re-initialized for m in the lines below -- fix 91
        self._ensure_eh_helper_set()
        # tokens (vN/tN) repeat in every method; a stale entry from the
        # previous method would type this one's locals at random
        self._var_types = {}
        L = self.L
        # the EH helper VAs are per-method evidence, never program constants:
        # a census of 4,526 pad-bearing methods taught 99 distinct rethrow and
        # 9 distinct raise targets, two of them taught as both. Keeping the
        # previous method's value made a body's rendering depend on what was
        # lifted before it, so a pad-less caller could print `throw;` for an
        # ordinary call -- clear them for every method -- fix 90
        L.rethrow_va = None
        L.raise_va = None
        self.eh = L.il.eh_regions(m.addr) if hasattr(L.il, 'eh_regions') else None
        insns, skip = self._decode(m)
        # r30-t1: keep the exact extent decoded for THIS MethodDef so the
        # final body-text pass reads the same native bytes the lift used.
        # Method identity guards against a stale value on early-return paths.
        self._r30_extent = (m, insns)
        if not insns:
            return ['/* no code */']
        # A closed native integer-loop proof avoids lossy char/phi typing.
        # Failure leaves the general symbolic pipeline completely unchanged.
        from il2cpp.dec.stringfold import lift_u32_string_fold
        folded = (lift_u32_string_fold(L.il, m, td, insns, skip, self.eh)
                  if not getattr(L, 'asm_comments', False) else None)
        if folded is not None:
            return folded
        L._sqrt_low_sites = self._sqrt_low_lane_sites(
            insns, getattr(L, 'rt_sqrt', None))
        L._xor_twin_loads = self._xor_twin_load_sites(insns, getattr(L, 'bin', None))
        L._memory_rhs_loop_guard = self._memory_rhs_needs_loop_guard(insns)
        self.skip_ips = skip
        self.entry_ip = insns[0].ip
        self.last_ip = insns[-1].next_ip
        # kept for _jump_table's bounds-check scan: block splitting can put a
        # switch dispatch's `cmp idxreg,N; ja default` in a PREDECESSOR block
        # of the one holding the actual `jmp reg`, so a block-local backward
        # scan alone can miss it -- this flat, unsplit view always has it.
        self._flat_insns = insns
        self._flat_ip_idx = {ins.ip: i for i, ins in enumerate(insns)}
        # Optional all-path scalar return proof owns this exact native body.
        from il2cpp.lifter.resultflow import ScalarResultFlow
        L._scalar_result_flow = ScalarResultFlow(m, insns)
        extra_leaders = self._scan_jump_table_leaders(insns)
        blocks, bmap = self._make_blocks(insns, skip, extra_leaders)
        if not blocks:
            return ['/* empty */']
        if len(blocks) > 3000:
            raise RuntimeError('cfg too large (%d blocks)' % len(blocks))
        self._pad_bids = set()
        if self.eh:
            for p in self.eh.get('pads') or ():
                bi = bmap.get(p)
                if bi is not None:
                    self._pad_bids.add(bi)
            self._seh_helpers(blocks, bmap)
        self._prewire_switches(blocks)
        # fix 139: the inlined interface-table scan joins the resolve
        # helper's miss arm with the same VirtualInvokeData; keep only the
        # helper arm so the join renders one managed interface call
        if HAVE_ICED:
            try:
                from il2cpp.dec.ifaceprune import iface_fast_path_prune
                iface_fast_path_prune(blocks, getattr(L, 'rt_names', None) or {},
                                      skip=skip if isinstance(skip, set) else None)
            except Exception:
                pass
        self._prune_nonreturning(blocks)
        L._array_allocation_loop_guard = self._allocation_needs_loop_guard(blocks)
        self._analyze(m, td, blocks, bmap)
        # type inference: hints gathered during pass 2 feed the renaming pass
        for k, v in getattr(self.L, '_type_hints', {}).items():
            self._var_types.setdefault(k, v)
        if not any(b.stmts or b.cond is not None or b.ret is not None for b in blocks):
            return ['/* nothing */']
        lines = self._final_text(self._structure(blocks, bmap, m))
        if len(lines) > 20000:
            # A pathological body (TextMeshProUGUI.GenerateTextMesh: ~116k
            # statements) makes every cleanup pass below quadratic in the
            # statement count. They are cleanups and folds, not correctness
            # requirements, so a body this size keeps the rendered statements
            # and skips them: the output stays valid C#.
            return lines
        lines = drop_empty_init_guards(lines)
        # fix 201: the same guard, but with a body that is not empty --
        # only the class initializer's own phantom allocation.  Runs right
        # after the empty-body pass and before the card-marker passes so a
        # guard body made of allocation + card residue is NOT touched here
        # (it still has residue at this point, so the body classifier
        # declines and the card passes then decide, exactly as today).
        lines = drop_phantom_init_guards(lines)
        lines = drop_duplicate_raw_stores(lines)
        # fix r11-t1: name the rare raw address whose base is provably typed
        # (this / one declared struct local / one typed array local) and whose
        # normalized native offset resolves to exactly one same-width field of
        # that type.  Decline-by-default; the Lifter's honest raw spelling is
        # kept for every site without that full proof.  Kept after the
        # duplicate-store fold so that fold's exact adjacent twin still wins.
        lines = self._typed_raw_field_pass(
            lines, td.index, bool(getattr(m, 'is_static', False)))
        lines = drop_gc_cardmark_barriers(lines)
        lines = drop_dead_cardmark_fragments(lines)
        # fix 200b: the guard pass above runs BEFORE the two card-marker
        # passes, because it must not depend on them. But a class-init
        # guard's body very often consists ONLY of Boehm write-barrier
        # residue (`while (... >> 12 & 63) { }` plus the card-index
        # fragment lines), and the card-marker passes have just emptied
        # it -- so the guard was non-empty when it ran and is empty now.
        # Re-run the SAME pass here to close it. This is a second call,
        # not a reorder: reordering would change output for methods the
        # current order deliberately shuffles (see docs/quality.md), while
        # this can only ever drop a guard whose body the earlier lines just
        # proved is empty. Idempotent, so calling it twice is harmless when
        # the first call already dropped everything.
        lines = drop_empty_init_guards(lines)
        # fix 201b: the same closing call for the phantom-allocation pass.
        # A guard body of `new T();` plus Boehm card residue was declined
        # above (the residue was still present), and the card passes have
        # just removed that residue, so the body is now exactly the phantom
        # allocation and the same proof applies.  Second call, not a
        # reorder, for the same reason as fix 200b.
        lines = drop_phantom_init_guards(lines)
        try:
            params = {safe_ident(p.name) for p in self.L.meta.method_params(m)}
        except Exception:
            params = set()
        params.update(('this', 'value'))
        lines, _ = hoist_escaping_locals(lines, params)
        # fix 137b: accessor markers unwrap after every purity-judging pass
        out = [unwrap_accessor_markers(ln) for ln in self._sret_local_decl(lines, m)]
        # fix 172: a full-struct hidden-sret copy is one managed assignment,
        # not one raw byte store per 16-byte chunk.
        try:
            rt = self.il.types[m.return_type]
            ret_size = self.il.value_type_size(rt[0])
        except (AttributeError, IndexError, TypeError):
            ret_size = None
        return fold_sret_struct_copies(out, ret_size)

    _SRET_TOK_RX = re.compile(r'(?<![\w.])__ret\b')

    def _sret_local_decl(self, lines, m):
        """Declare the hidden-sret result local (`__ret`, seeded in
        _setup_entry) once at the top of the body when the body uses it.
        `default` mirrors the caller-zeroed buffer IL2CPP passes for a
        struct return; every store then writes one of its fields."""
        if not any('__ret' in ln and self._SRET_TOK_RX.search(ln) for ln in lines):
            return lines
        # an existing declaration (never `return __ret;`, which the
        # first spelling of this guard mistook for one)
        if any(_RX_4.match(ln)
               for ln in lines):
            return lines
        try:
            rt = self.L.il.types[m.return_type]
            tn = self.L.il.type_name(rt)
        except Exception:
            return lines
        tn = _RX_2.sub('', tn or '')
        if not tn or tn == 'void':
            return lines
        ind = ''
        for ln in lines:
            if ln.strip():
                ind = ln[:len(ln) - len(ln.lstrip())]
                break
        return ['%s%s __ret = default;' % (ind, tn)] + list(lines)

    def _fold_static_array_inits(self, lines: List[str]) -> List[str]:
        """Fold `InitializeArray(new T[n], /*fld:F*/ default)` + its store.

        IL2CPP materializes a static array literal as an allocation, a
        RuntimeFieldHandle for a `<PrivateImplementationDetails>` RVA field and
        one `RuntimeHelpers.InitializeArray` call.  The bytes live in the
        metadata's fieldDefaultValues blob (`il2cpp/rva.py`), and the lifter
        names the field on the handle argument.  When the very next statement
        stores that same allocation, the two lines become one carrying the
        values.  Decline-by-default: no proveable element type/count/bytes, or
        a different consumer, leaves today's honest marker untouched.
        """
        out = list(lines)
        n = len(out)
        drop = set()
        for i in range(n):
            if 'InitializeArray' not in out[i]:
                continue
            m = _RX_INITARR.match(out[i])
            if not m or not m.group(3):
                continue
            arg, fld = m.group(2).strip(), int(m.group(3))
            alloc_at = None
            alloc_text = arg
            if not _RX_NEWARR.match(alloc_text):
                # bound allocation: `var arrayN = new T[n];` above the call
                for k in range(i - 1, -1, -1):
                    if not out[k].strip() or out[k].lstrip().startswith('//'):
                        continue
                    am = _RX_ARR_ALLOC.match(out[k])
                    if am and am.group(1) == arg:
                        alloc_at, alloc_text = k, am.group(2)
                    break
                if alloc_at is None:
                    continue
            j = i + 1
            while j < n and (not out[j].strip() or out[j].lstrip().startswith('//')):
                j += 1
            if j >= n:
                continue
            sm = _RX_ARR_STORE.match(out[j])
            if not sm or sm.group(3).strip() != arg:
                continue
            nm = _RX_NEWARR.match(alloc_text)
            if not nm:
                continue
            lit = array_literal(self.L.il, fld, nm.group(1), int(nm.group(2)))
            if lit is None:
                continue
            out[j] = '%s%s = %s;' % (sm.group(1), sm.group(2), lit)
            # Drop the consumed call line (and the bound allocation's own
            # line): a blanked line would leave an empty statement gap in
            # the method body, which no later pass squeezes.
            drop.add(i)
            if alloc_at is not None:
                drop.add(alloc_at)
        # Declines keep today's spelling: the `/*fld:N*/` marker is transport
        # between the lifter and this pass, never output (an enum/struct array
        # or an unexpected consumer must render exactly as before).
        for k, ln in enumerate(out):
            if k not in drop and '/*fld:' in ln:
                out[k] = _RX_FLD_MARK.sub('/*unknown*/ default', ln)
        return [ln for k, ln in enumerate(out) if k not in drop]

    def _final_text(self, raw: List[str]) -> List[str]:
        """Last-pass text cleanup over the fully structured statements:
        `default`-junk arrives from several later passes (select folds,
        `: default` fallbacks), so the de-queue/op rules run once more here
        where they can see the final spellings."""
        raw = self._fold_static_array_inits(raw)
        out = []
        for ln in raw:
            prev = None
            while prev != ln:
                prev = ln
                ln = self._DEFAULT_DEQUE_RX.sub('default', ln)
                # the FLAGS sentinel expr (`lhs\x01rhs`, `_analyze` 808/904)
                # can leak into a value slot as text; its rhs is the flag-
                # pair's rhs ('0'), never a real value. Drop the sentinel
                # tail (to the end of the statement) so the honest lhs
                # survives: `a | b\x010;` -> `a | b;`. The interpolation
                # pass's own {{/}} markers are balanced away before this
                # pass, so a bare \x01 here is always a flags leak.
                if '\x01' in ln:
                    ln = self._FLAG_SENTINEL_RX.sub(';', ln)
                ln = _objop_fold(ln)
                # objop replacements paren-wrap, stacking redundant wraps
                # in condition heads (`if (!((X == null)))`) -- strip them
                # here, after the fold, where render's _fix_cond_line
                # can no longer see them (fix 44c)
                ln = _cond_dewrap(ln)
            out.append(ln)
        # a label directly before `}` (or EOF) has no statement to
        # attach to -- C# requires one, and 169 of the 193 tree-sitter
        # MISSING rows were exactly this shape. The `;` is appended
        # HERE, the last pass of the pipeline: earlier label consumers
        # (_tidy_gotos, _drop_redundant_gotos, _hoist_shared_tails)
        # match labels by the exact `L_x:` spelling and would starve
        # on a `;`-suffixed label.
        for _i in range(len(out)):
            if not _RX_5.match(out[_i].strip()):
                continue
            _j = _i + 1
            # fix arm64scaf: // comment lines are transparent here too --
            # a label above only comments before } is equally statement-less
            while _j < len(out) and (not out[_j].strip() or out[_j].strip().startswith('//')):
                _j += 1
            if _j >= len(out) or out[_j].lstrip().startswith('}'):
                out[_i] = out[_i] + ' ;'
        return out

    # ------------------------------------------------------------------
    # A method bigger than this first window is rare -- 52 of Shift At
    # Midnight's 88,976 distinct entry points declare a span over it -- but
    # truncating one is a WRONG-OUTPUT bug, not a missing-detail one:
    # InventoryManager.Update (0x110A0 bytes) lost its whole 60-case jump
    # table, whose entries all sit past 0x10000.  So decode this much first
    # -- it covers everything else at no cost -- and widen only when the
    # trace proves the method continues past it.
    DECODE_WINDOW = 0x10000
    # Absolute safety bound on the widened pass.  `next_method_start` is the
    # method's true upper bound, but for a shared body it can be megabytes
    # away (the neighbour in address order need not be the neighbour in the
    # metadata), so it is never trusted unbounded.
    DECODE_WINDOW_MAX = 0x40000

    def _decode(self, m):
        L = self.L
        va = m.addr
        nxt = L.il.next_method_start(va) if hasattr(L.il, 'next_method_start') else None
        hard = va + self.DECODE_WINDOW_MAX
        bound = min(nxt or hard, hard)
        end = min(bound, va + self.DECODE_WINDOW)
        while True:
            code = L.bin.read(va, end - va)
            if not code:
                return None, set()
            dec = Decoder(64, code, DecoderOptions.NONE)
            dec.ip = va
            raw = []
            for ins in dec:
                raw.append(ins)
                if len(raw) >= 20000:
                    break
            if not raw:
                return raw, set()
            kept, over = self._trace_reachable(raw, va, bound)
            # Retry only when the WINDOW was the limiter: if the 20000-insn cap
            # stopped the decode short of `end`, a wider window decodes the
            # identical prefix and would just burn the work twice.
            if not over or end >= bound or raw[-1].next_ip < end:
                return kept, self._guards(kept)
            end = bound

    def _trace_reachable(self, raw, va, bound):
        """Trace control flow from the entry instead of cutting at the first
        `ret`: MSVC parks loop bodies, switch cases and cold paths after an
        early epilogue, and next_method_start over-reaches into the following
        function, so neither a linear prefix nor the whole window is the
        method.  Returns (kept instructions, overflowed), where `overflowed`
        says some followed target lay between the end of what was decoded and
        `bound` -- i.e. the decode window cut this method in half and the
        caller should widen it and try again."""
        idx = {x.ip: i for i, x in enumerate(raw)}
        win_end = raw[-1].next_ip
        over = False
        keep = set()
        work = [0]
        eh = getattr(self, 'eh', None)
        if eh:
            for pad_va in eh.get('pads') or ():
                pi = idx.get(pad_va)
                if pi is not None:
                    work.append(pi)
        tables = set()
        while work:
            i = work.pop()
            while 0 <= i < len(raw) and i not in keep:
                keep.add(i)
                ins = raw[i]
                fc = ins.flow_control
                if fc in (FlowControl.RETURN, FlowControl.INTERRUPT,
                          FlowControl.EXCEPTION):
                    break
                if fc == FlowControl.CONDITIONAL_BRANCH:
                    if ins.op0_kind == OpKind.NEAR_BRANCH64:
                        tv = ins.near_branch_target
                        t = idx.get(tv)
                        if t is not None:
                            work.append(t)
                        elif win_end <= tv < bound:
                            over = True
                    i += 1
                    continue
                if fc in (FlowControl.UNCONDITIONAL_BRANCH, FlowControl.INDIRECT_BRANCH):
                    if ins.op0_kind == OpKind.NEAR_BRANCH64:
                        tv = ins.near_branch_target
                        t = idx.get(tv)
                        if t is not None:
                            work.append(t)
                        elif win_end <= tv < bound:
                            over = True
                    elif ins.mnemonic == Mnemonic.JMP and ins.op0_kind == OpKind.REGISTER \
                            and i not in tables:
                        tables.add(i)
                        # `bound`, not the decode window: a table whose entries
                        # sit past the window must still be RECOGNIZED here, or
                        # its first out-of-range entry breaks the entry scan and
                        # the dispatch degrades to an indirect call on the raw
                        # table load -- silently dropping every case body.
                        for tgt in self._jump_table(raw, i, va, bound)[0] or ():
                            t = idx.get(tgt)
                            if t is not None:
                                work.append(t)
                            elif win_end <= tgt < bound:
                                over = True
                    break   # no fallthrough past an unconditional jump
                i += 1
        return [raw[i] for i in sorted(keep)], over

    # Compatibility hook for focused callers; policy lives in one module.
    _is_init_barrier = staticmethod(is_init_barrier)

    def _guards(self, raw):
        L = self.L
        skip = metadata_init_guards(
            raw, getattr(L, 'rt_init_meta', None),
            entry_points=(getattr(self, 'eh', None) or {}).get('pads') or ())
        ip_idx = {x.ip: xi for xi, x in enumerate(raw)}
        for i, ins in enumerate(raw):
            if ins.ip in skip:
                continue
            if ins.mnemonic == Mnemonic.MOV and ins.op0_kind == OpKind.REGISTER \
                    and ins.op1_kind == OpKind.MEMORY and ins.memory_base == IReg.RIP:
                usg = L.il.decode_slot(ins.ip_rel_memory_address)
                if not (usg and usg.get('kind') in (1, 2)):
                    continue
                regA = reg_name(ins.op0_register)
                k = i + 1
                if k >= len(raw):
                    continue
                w = raw[k]
                if not (w.mnemonic == Mnemonic.CMP and w.op0_kind == OpKind.MEMORY
                        and reg_name(w.memory_base) == regA and w.memory_displacement == 0xE4):
                    continue
                k += 1
                if k >= len(raw):
                    continue
                w = raw[k]
                if w.flow_control != FlowControl.CONDITIONAL_BRANCH or w.op0_kind != OpKind.NEAR_BRANCH64:
                    continue
                T = w.near_branch_target
                k += 1
                # T is the guard's own merge point (the fast `jne T` path
                # jumps straight past the call, whatever the slow path does
                # first) -- a provable bound, unlike a fixed instruction-
                # count lookahead, which can run past T and swallow real
                # code when no slot-reload mov exists to stop it early
                # (batch 21: `mov rcx,rA` direct reuse instead of a second
                # `mov rA,[slot]`, e.g. AmbientMusicSystem.Awake -- the
                # zeroing of a real call's null arg and the mov loading its
                # receiver both fell inside the old m3+4 window).
                t_idx = ip_idx.get(T)
                if t_idx is None or t_idx < k:
                    continue
                for m3 in range(k, t_idx):
                    w3 = raw[m3]
                    if w3.mnemonic == Mnemonic.CALL and w3.op0_kind == OpKind.NEAR_BRANCH64:
                        tgt = w3.near_branch_target
                        nm3 = L._call_name(tgt)
                        if 'class_init' in nm3 or 'ClassInit' in nm3 or tgt not in L.il.addr_to_method:
                            # the whole guard body is bounded by T; nothing
                            # in [i+1, t_idx) can be real code (see above)
                            for q in range(i + 1, t_idx):
                                skip.add(raw[q].ip)
                        break
        # icall thunk caches: mov rA,[rel CELL->method]; test rA,rA; jne T;
        # lea rcx,[rel sig]; call helper; mov [rel CELL],rax; T:
        # keep the load (it names the method), swallow the lazy-fill branch
        for i, ins in enumerate(raw):
            if ins.mnemonic == Mnemonic.MOV and ins.op0_kind == OpKind.REGISTER \
                    and ins.op1_kind == OpKind.MEMORY and ins.memory_base == IReg.RIP:
                usg = L.il.decode_slot(ins.ip_rel_memory_address)
                if not (usg and usg.get('kind') == 3):
                    continue
                k = i + 1
                regA = reg_name(ins.op0_register)
                # the test may sit a few instructions out (thunk prologues
                # park register saves between the load and the test); nothing
                # in between may overwrite regA
                t_idx = None
                for k2 in range(k, min(k + 7, len(raw))):
                    w = raw[k2]
                    if (w.mnemonic == Mnemonic.TEST and w.op0_kind == OpKind.REGISTER
                            and reg_name(w.op0_register) == regA):
                        t_idx = k2
                        break
                    if (w.mnemonic == Mnemonic.CMP and w.op0_kind == OpKind.REGISTER
                            and reg_name(w.op0_register) == regA and imm_of(w, 1) == 0):
                        t_idx = k2
                        break
                    if w.flow_control != FlowControl.NEXT or \
                            (w.op0_kind == OpKind.REGISTER
                             and reg_name(w.op0_register) == regA):
                        break
                if t_idx is None:
                    continue
                k = t_idx + 1
                if k >= len(raw):
                    continue
                w = raw[k]
                if w.flow_control != FlowControl.CONDITIONAL_BRANCH or w.op0_kind != OpKind.NEAR_BRANCH64:
                    continue
                T = w.near_branch_target
                range_ips = []
                saw_store = False
                for q in range(k, min(k + 10, len(raw))):
                    wq = raw[q]
                    if wq.ip >= T:
                        break
                    range_ips.append(wq.ip)
                    if wq.mnemonic == Mnemonic.MOV and wq.op0_kind == OpKind.MEMORY \
                            and wq.memory_base == IReg.RIP \
                            and wq.ip_rel_memory_address == ins.ip_rel_memory_address:
                        saw_store = True
                        break
                if saw_store:
                    skip.update(range_ips)
        return skip

    # ------------------------------------------------------------------
    def _make_blocks(self, insns, skip_ips, extra_leaders=None):
        entry_ip = self.entry_ip
        last_ip = self.last_ip
        leaders = {entry_ip}
        # EH pads are entered by the exception dispatcher, not by flow: they
        # must be block leaders or their instructions glue onto whatever
        # block precedes them (typically swallowing a trailing ret block)
        for p in (getattr(self, 'eh', None) or {}).get('pads') or ():
            if entry_ip <= p < last_ip:
                leaders.add(p)
        # jump-table targets (`_scan_jump_table_leaders`, run before this):
        # a target address reached ONLY through the table -- not also via a
        # direct Jcc/JMP the loop below would already catch -- is otherwise
        # never a leader here, so `_prewire_switches` (which runs AFTER
        # blocks exist) can't split a block at it either; its code silently
        # glues onto whatever block already contains that address instead of
        # becoming its own case.
        for t in extra_leaders or ():
            if entry_ip <= t < last_ip:
                leaders.add(t)
        for ins in insns:
            fc = ins.flow_control
            if fc == FlowControl.CONDITIONAL_BRANCH and ins.op0_kind == OpKind.NEAR_BRANCH64:
                t = ins.near_branch_target
                if entry_ip <= t < last_ip:
                    leaders.add(t)
                if ins.next_ip < last_ip:
                    leaders.add(ins.next_ip)
            elif fc in (FlowControl.UNCONDITIONAL_BRANCH, FlowControl.INDIRECT_BRANCH):
                if ins.op0_kind == OpKind.NEAR_BRANCH64:
                    t = ins.near_branch_target
                    if entry_ip <= t < last_ip:
                        leaders.add(t)
                if ins.next_ip < last_ip:
                    leaders.add(ins.next_ip)   # incl. `jmp reg` jump-table dispatch
        import bisect as _bi
        leaders = sorted(leaders)
        ips = [x.ip for x in insns]
        bounds = []
        for li, lip in enumerate(leaders):
            hi = leaders[li + 1] if li + 1 < len(leaders) else last_ip
            a = _bi.bisect_left(ips, lip)
            b = _bi.bisect_left(ips, hi)
            if b > a:
                bounds.append((lip, insns[a:b]))
        bmap = {lip: i for i, (lip, _) in enumerate(bounds)}
        blocks = [Block(i, blk) for i, (_, blk) in enumerate(bounds)]
        for i, (lip, blk) in enumerate(bounds):
            b = blocks[i]
            b.is_entry = (lip == entry_ip)
            last = blk[-1]
            fc = last.flow_control
            if last.ip in skip_ips:
                if i + 1 < len(blocks):
                    b.succs.append(i + 1)
                    b.term = ('fall', i + 1)
                else:
                    b.term = ('stop',)
                continue
            if fc == FlowControl.CONDITIONAL_BRANCH and last.op0_kind == OpKind.NEAR_BRANCH64:
                t = last.near_branch_target
                ti = bmap.get(t, -1)
                fi = i + 1 if i + 1 < len(blocks) else -1
                b.term = ('jcc', ti, fi)
                if ti >= 0:
                    b.succs.append(ti)
                if fi >= 0:
                    b.succs.append(fi)
            elif fc == FlowControl.UNCONDITIONAL_BRANCH and last.op0_kind == OpKind.NEAR_BRANCH64:
                t = last.near_branch_target
                ti = bmap.get(t, -1)
                if ti >= 0:
                    b.term = ('jmp', ti)
                    b.succs.append(ti)
                else:
                    # a near jmp to an address OUTSIDE this method (MSVC tail-
                    # calling a helper -- the write-barrier idiom's tail-jmp
                    # sibling, batch 21g, is one instance; an unrelated shared
                    # copy/memcpy-style helper is another) always finishes
                    # this method's execution, same as `ret` -- NOT a dead
                    # end. Treating it as an unresolved-but-live 'stop' (like
                    # `jmp reg`, just below) instead of a plain edgeless
                    # ('jmp', -1) matters because `_prune_nonreturning` seeds
                    # its "reaches a return" set from `term[0] in ('ret',
                    # 'stop')`: leaving this out of that set silently pruned
                    # every switch case (and any other branch) that ends this
                    # way, on the reasoning meant only for throw-stub dead
                    # ends, dropping real, correct case bodies entirely.
                    b.term = ('stop',)
            elif fc == FlowControl.RETURN:
                b.term = ('ret',)
            elif fc in (FlowControl.INTERRUPT, FlowControl.EXCEPTION):
                b.term = ('abort',)  # int3/ud2: end of a non-returning stub
            elif fc in (FlowControl.UNCONDITIONAL_BRANCH, FlowControl.INDIRECT_BRANCH):
                b.term = ('stop',)   # `jmp reg`: _prewire_switches fills in the targets
            else:
                if i + 1 < len(blocks):
                    b.succs.append(i + 1)
                    b.term = ('fall', i + 1)
                else:
                    b.term = ('stop',)
        for b in blocks:
            for s in b.succs:
                blocks[s].preds.append(b.bid)
        return blocks, bmap

    # ------------------------------------------------------------------
    def _rpo(self, blocks):
        seen = {0}
        order = []
        stack = [(0, iter(blocks[0].succs))]
        while stack:
            node, it = stack[-1]
            adv = False
            for s in it:
                if s >= 0 and s not in seen:
                    seen.add(s)
                    stack.append((s, iter(blocks[s].succs)))
                    adv = True
                    break
            if not adv:
                order.append(node)
                stack.pop()
        order.reverse()
        for b in blocks:
            if b.bid not in seen:
                order.append(b.bid)
        return order

    # ------------------------------------------------------------------
# ----------------------------------------------------------------------
# C# scope repair (compile gate, docs/todo.md P1). Structuring places a
# phi/merge local's declaration at its first textual assignment, which
# is often inside one arm of an if/else or one switch section while the
# value is read after the join -- CS0103 at every later read, CS0136
# when another arm declares the same name again, CS0841 when a goto
# loop reads it above its declaration. All 58k such reads in the full
# build are one shape: the SAME minted local, one type, whose uses are
# not all inside a scope that declares it first. The repair hoists one
# bare `T name;` to the top of the lowest block enclosing every
# declaration and use, and turns each inner declaration into a plain
# assignment. Nothing is initialised: a read the native code never
# assigns on some path stays visible as CS0165 instead of being masked
# by an invented `= default`.
_HOIST_KW = frozenset((
    'return', 'goto', 'else', 'case', 'new', 'throw', 'await', 'yield',
    'using', 'var', 'ref', 'out', 'in', 'is', 'as', 'typeof', 'default',
    'checked', 'unchecked', 'lock', 'fixed', 'unsafe', 'const', 'static'))
# Nested generic members (UniTask<T>.Awaiter) and raw compiler-generated
# names (Owner.<Run>d__3) retain an identifier suffix after the final >.
# Recognize their declarations before the emitter sanitizes type names.
_HOIST_DECL_RX = re.compile(
    r'^(?P<ind>\s*)(?P<ty>[A-Za-z_][\w.]*(?:<[^=;()]*>[\w.]*)?(?:\[,*\])*\**\??)'
    r' (?P<nm>[A-Za-z_]\w*\d)(?P<rest> = .*|);\s*$')
_HOIST_ID_RX = re.compile(r'(?<![\w.@])([A-Za-z_]\w*)\b')
_HOIST_STR_RX = re.compile(
    r'@"(?:[^"]|"")*"|"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
# declarations the statement regex cannot see (loop/catch/using heads,
# out/pattern variables): their names are never touched
_HOIST_HEADDECL_RX = re.compile(
    r'(?:\b(?:out|is)\s+[\w.<>\[\],]+\s+([A-Za-z_]\w*)'
    r'|^\s*(?:foreach|for|catch|using|fixed)\s*\(\s*[\w.<>\[\],*]+\s+'
    r'([A-Za-z_]\w*))')


def _hoist_code(ln):
    s = _HOIST_STR_RX.sub('""', ln)
    k = s.find('//')
    if k >= 0:
        s = s[:k]
    return _RX_1.sub('', s)


def hoist_escaping_locals(lines, params=()):
    """Return (lines, n_hoisted); see the block comment above."""
    n = len(lines)
    parent = {0: None}
    open_line = {0: -1}
    head_line = {0: -1}
    scope_of = [0] * n
    stack = [0]
    nxt = 1
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith('}'):
            if len(stack) > 1:
                stack.pop()
            scope_of[i] = stack[-1]
            if s.endswith('{') and s != '}':
                parent[nxt] = stack[-1]
                open_line[nxt] = i
                head_line[nxt] = i
                stack.append(nxt)
                nxt += 1
            continue
        scope_of[i] = stack[-1]
        if s == '{':
            parent[nxt] = stack[-1]
            open_line[nxt] = i
            j = i - 1
            while j >= 0 and (not lines[j].strip()
                              or lines[j].strip().startswith('//')):
                j -= 1
            head_line[nxt] = j
            stack.append(nxt)
            nxt += 1
    if len(stack) != 1:
        return lines, 0          # unbalanced: not ours to judge

    def anc(a):
        r = []
        while a is not None:
            r.append(a)
            a = parent[a]
        return r
    decls = collections.defaultdict(list)
    uses = collections.defaultdict(list)
    excl = set(params)
    codes = [_hoist_code(ln) for ln in lines]
    for i, c in enumerate(codes):
        for hm in _HOIST_HEADDECL_RX.finditer(c):
            excl.add(hm.group(1) or hm.group(2))
        if '=>' in c or 'delegate' in c:
            # lambda parameters/captures: scope rules differ, decline
            excl.update(_HOIST_ID_RX.findall(c))
        dm = _HOIST_DECL_RX.match(c)
        body = c
        if dm and dm.group('ty') not in _HOIST_KW:
            decls[dm.group('nm')].append((i, scope_of[i], dm.group('ty')))
            body = dm.group('rest')
        for t in _HOIST_ID_RX.findall(body):
            if t[-1].isdigit():
                uses[t].append((i, scope_of[i]))
    plan = {}
    for nm, ds in decls.items():
        if nm in excl:
            continue
        tys = {d[2] for d in ds}
        if len(tys) != 1:
            continue             # conflicting types: no single honest decl
        bad = len(ds) > 1
        if not bad:
            for (ui, us) in uses.get(nm, ()):
                ua = anc(us)
                if not any(di < ui and dsc in ua for (di, dsc, _) in ds):
                    bad = True
                    break
        if not bad:
            continue
        scs = [d[1] for d in ds] + [u[1] for u in uses.get(nm, ())]
        common = anc(scs[0])
        for sc in scs[1:]:
            a = set(anc(sc))
            common = [x for x in common if x in a]
        tgt = common[0]
        # a switch block has no statement position before its first case
        # label; the declaration goes to the enclosing block instead
        while tgt != 0 and head_line[tgt] >= 0 and \
                _RX_3.match(lines[head_line[tgt]]):
            tgt = parent[tgt]
        plan[nm] = (tgt, tys.pop(), ds)
    if not plan:
        return lines, 0
    out = list(lines)
    drop = set()
    for nm, (tgt, ty, ds) in plan.items():
        for (di, _, _) in ds:
            dm = _HOIST_DECL_RX.match(codes[di])
            if dm.group('rest') == '':
                drop.add(di)
            else:
                k0 = len(dm.group('ind')) + len(dm.group('ty')) + 1
                out[di] = dm.group('ind') + out[di][k0:]
    ins = collections.defaultdict(list)
    for nm, (tgt, ty, ds) in sorted(plan.items(),
                                    key=lambda kv: kv[1][2][0][0]):
        ins[open_line[tgt]].append('%s %s;' % (ty, nm))
    res = []
    if -1 in ins:
        ind = ''
        for ln in lines:
            if ln.strip():
                ind = ln[:len(ln) - len(ln.lstrip())]
                break
        res.extend(ind + d for d in ins[-1])
    for i, ln in enumerate(out):
        if i in drop:
            continue
        res.append(ln)
        if i in ins:
            ind = ln[:len(ln) - len(ln.lstrip())] + '    '
            res.extend(ind + d for d in ins[i])
    return res, len(plan)


# The runtime class-init guard whose body every earlier pass emptied
# (`if (typeof(X).initialized == 0) { }`, 24k sites; CS1061 on Type):
# a pure flag read guarding nothing is a no-op, so it is dropped. Only
# the exact empty shape with a bare-identifier/literal comparand and no
# `else` is touched; a guard that still has a body keeps it.
_EMPTY_INIT_GUARD_RXS = (
    # pre-fix-134 spelling: `typeof(X).initialized == 0`
    re.compile(r'^\s*if \((?:!\()?typeof\([^()]*\)\.initialized '
               r'(?:==|!=) (?:\w+)\)?\)\s*$'),
    # fix-134 raw-load spelling: `((byte*)typeof(X) + 0xe0)[0] == 0`.
    # The generic class-init check was always the same native cmpl; only
    # its rendered text changed, so the old pattern silently stopped
    # matching (survivors/UniTask: 1,336 empty guards stayed in the tree).
    re.compile(r'^\s*if \(\(\(byte\*\)typeof\([^()]*\) \+ 0xe0\)\[0\] '
               r'(?:==|!=) (?:\w+)\)\s*$'),
    # Same guard when the class pointer is a lifted temp and the field is
    # read through an `int*` cast: 158 Unitask sites after fix 171.
    re.compile(r'^\s*if \(\(\((?:int|byte)\*\)\(\(byte\*\)[\w.]+ '
               r'\+ 0xe0\)\)\[0\] (?:==|!=) (?:\w+)\)\s*$'),
    # fix 200: the same guard when the class-init flag load was never
    # resolved to a class pointer and still renders as a raw `data_NNN`
    # placeholder (349 sites tree-wide on the live Limbus build).  Same
    # native `cmp byte [flag],0 / jne`, same "an EMPTY body means the
    # guard proves nothing" argument, so the same drop applies.  Match
    # ONLY the bare `!= 0` / `== 0` comparand, and `drop_empty_init_guards`
    # itself still requires an empty body with no `else`: a `data_NNN`
    # that is a real GC-enabled flag guards real stores, so it has a body
    # and is kept.  The `do { ... } while (data_X == 0);` retry is a
    # `while` tail, a different keyword this pattern cannot reach.
    re.compile(r'^\s*if \(data_[0-9A-Fa-f]{6,} (?:!=|==) 0\)\s*$'),
)


def drop_empty_init_guards(lines):
    out = []
    i, n = 0, len(lines)
    while i < n:
        if (i + 2 < n
                and any(rx.match(lines[i]) for rx in _EMPTY_INIT_GUARD_RXS)
                and lines[i + 1].strip() == '{'
                and lines[i + 2].strip() == '}'
                and not (i + 3 < n
                         and lines[i + 3].strip().startswith('else'))):
            i += 3
            continue
        out.append(lines[i])
        i += 1
    return out


# ---------------------------------------------------------------------------
# fix 201: a class-init guard whose body is only a PHANTOM allocation.
#
# IL2CPP emits, ahead of any static access to a class, the runtime guard
#
#     if (typeof(X).initialized == 0) { <run the class initializer> }
#
# and the initializer's own tail is `il2cpp_object_new(typeof(X))` -- the
# allocator call the runtime makes for the type.  The lifter folds that
# allocator call into a `new X()` Expr (lifter/calls.py: an
# `il2cpp_object_new` call whose argument is a `typeof` becomes
# `Expr('new X()')` with `_alloc` set), so a guard body whose only content
# was the allocator renders as an ALLOCATION THAT THE SOURCE NEVER WROTE:
#
#     if (typeof(UnityEngine.Object).initialized == 0)
#     {
#         UnityEngine.Object object1 = new UnityEngine.Object();
#     }
#
# `new UnityEngine.Object()` is not legal source anyway (Object has no
# public parameterless constructor), and the value is never read: the
# allocation exists only so the native `call il2cpp_object_new` has a
# destination register.  Dropping the whole guard is therefore
# behaviour-preserving for the decompiled program, and it removes the
# single largest noise class left in the tree -- 5,853 files changed on the
# live Limbus Assembly-CSharp build, measured by applying this pass to the
# final198_200 tree: `if (typeof(X).initialized == 0)` 27,153 -> 19,646 and
# `il2cpp_object_new(typeof(...))` 2,541 -> 884.
#
# Everything here is decline-by-default.  A guard is dropped ONLY when all
# of the following hold:
#   * the head is one of the class-init spellings and compares `== 0`
#     (the "not initialized yet" arm; the `!= 0` early-return twin is the
#     separate constructor-tail rule below);
#   * the body is a brace block holding ONLY phantom allocations --
#     `T x = new T();`, `x = new T();`, or `il2cpp_object_new(typeof(T));`
#     -- with no nested block, no call, no store, no control flow;
#   * every allocation's type text is exactly the guard's `typeof` text,
#     so the body really is the guard's own class initializer and not a
#     real `new` the source wrote under an unrelated guard;
#   * every named local is never mentioned anywhere else in the METHOD
#     (a mention is any token occurrence, read or write, so a use in a
#     nested block, a `return x;`, a capture or a later `x = ...` all
#     decline); the one exception is the `x = new T();` form's own bare
#     `T x;` declaration, which is required by the rule below and is
#     dropped with the guard once nothing else names `x`;
#   * an `x = new T();` body additionally requires a bare `T x;`
#     declaration somewhere in the method, which is what proves `x` is a
#     local and not an unqualified static field write;
#   * no `else` follows the block.
# Anything else keeps today's output byte-for-byte.  In particular a
# `data_NNN` guard is NEVER touched here: that spelling is the Boehm GC
# card-table flag, a real barrier whose stores the card passes own.  The
# raw `((byte*)typeof(X) + 0xe0)[0]` spellings are fix 200's family and are
# likewise not claimed here.
_PHANTOM_GUARD_RXS = (
    # the `typeof(X).initialized == 0` spelling (fix-134 and later)
    re.compile(r'^(?P<ind>\s*)if \(typeof\((?P<ty>[^()]*)\)\.initialized '
               r'== 0\)\s*$'),
    # the same guard negated by the emitter's `!(...)` de-rewrite
    re.compile(r'^(?P<ind>\s*)if \(!\(typeof\((?P<ty>[^()]*)\)\.initialized '
               r'!= 0\)\)\s*$'),
)
# the `!= 0` early-return twin, only for the constructor-tail rule
_PHANTOM_TAIL_GUARD_RXS = (
    re.compile(r'^(?P<ind>\s*)if \(typeof\((?P<ty>[^()]*)\)\.initialized '
               r'!= 0\)\s*$'),
    re.compile(r'^(?P<ind>\s*)if \(!\(typeof\((?P<ty>[^()]*)\)\.initialized '
               r'== 0\)\)\s*$'),
)
_PHANTOM_DECL_NEW_RX = re.compile(
    r'^(?P<ty>[\w.<>\[\], ]+?) (?P<nm>\w+) = new '
    r'(?P<nt>[\w.<>\[\], ]+?)\(\);\s*$')
_PHANTOM_ASSIGN_NEW_RX = re.compile(
    r'^(?P<nm>\w+) = new (?P<nt>[\w.<>\[\], ]+?)\(\);\s*$')
_PHANTOM_OBJNEW_RX = re.compile(
    r'^il2cpp_object_new\(typeof\((?P<ty>[^()]*)\)\);\s*$')
# The same call as the emitter inlines a trailing `return;` onto it
# (`il2cpp_object_new(typeof(X)); return;`).  Only the constructor-tail rule
# may use this spelling -- inside a body a `return` is control flow and must
# keep the guard.
_PHANTOM_OBJNEW_TAIL_RX = re.compile(
    r'^il2cpp_object_new\(typeof\((?P<ty>[^()]*)\)\);(?: return;)?\s*$')
# `T x;` -- a bare local declaration.  The type must not be a statement
# keyword, so `return x;` / `throw x;` / `goto L;` cannot masquerade as one.
_PHANTOM_BARE_DECL_RX = re.compile(
    r'^(?!return\b|throw\b|goto\b|else\b|case\b|using\b|new\b)'
    r'(?P<ty>[\w.<>\[\], ]+?) (?P<nm>\w+);\s*$')
_PHANTOM_TOK_RX = re.compile(r'(?<![\w.])(@?)([A-Za-z_]\w*)(?![\w])')


def _phantom_guard_body(body):
    """Classify a guard body: (kind, names, type_texts) or None.

    `kind` is a set of 'decl'/'assign'/'objnew'.  Returns None the moment a
    statement is anything but a phantom allocation -- that is the decline
    path and it keeps the caller's output unchanged.
    """
    kinds, names, tys = set(), [], []
    for raw in body:
        s = raw.strip()
        if not s:
            continue
        m = _PHANTOM_OBJNEW_RX.match(s)
        if m is not None:
            kinds.add('objnew')
            tys.append(m.group('ty'))
            continue
        m = _PHANTOM_DECL_NEW_RX.match(s)
        if m is not None:
            kinds.add('decl')
            names.append(('decl', m.group('nm')))
            tys.append(m.group('nt'))
            continue
        m = _PHANTOM_ASSIGN_NEW_RX.match(s)
        if m is not None:
            kinds.add('assign')
            names.append(('assign', m.group('nm')))
            tys.append(m.group('nt'))
            continue
        return None
    if not kinds:
        return None
    return kinds, names, tys


def _phantom_block(lines, i):
    """(body_lines, end_exclusive) of the brace block opening at lines[i].

    Brace counting runs on the literal/comment-masked text (`mask_spans`),
    exactly like the sweep and brace gates: a `}` inside a string, char
    literal or block comment must not end the block early, or the body
    would look phantom-only because the real statements fell outside the
    truncated span.
    """
    n = len(lines)
    if i >= n or lines[i].strip() != '{':
        return None
    depth = 0
    body = []
    in_bc = False
    j = i
    while j < n:
        masked, in_bc = mask_spans(lines[j], in_bc)
        depth += masked.count('{') - masked.count('}')
        if depth == 0:
            return body, j + 1
        if j > i:
            body.append(lines[j])
        j += 1
    return None


def _phantom_next_stmt(lines, i):
    for k in range(i, len(lines)):
        if lines[k].strip():
            return k
    return None


def _phantom_only_closers_after(lines, i):
    """True when every non-blank line from `i` on is just a closing brace.

    Inside the lifter the body list ends at the last statement, so the
    constructor-tail rule sees nothing after its allocator.  On an already
    emitted tree the same body carries the method's own `}` (and, for a
    nested position, the enclosing block's).  Both mean "the method body
    ends here", which is the fact the tail rule needs.
    """
    for k in range(i, len(lines)):
        s = lines[k].strip()
        if s and s != '}':
            return False
    return True


def _phantom_scope_depth(lines):
    """Brace depth *after* each line, from the literal/comment-masked text.

    Used to prove that a bare `T x;` declaration is still visible at the
    guard: the declaration's block must not have closed in between.

    Post-line depth, not pre-line depth, is what makes that proof correct.
    With pre-line depth the line that CLOSES the declaration's block still
    reports the inner depth, so a scope that opened and closed entirely
    before the guard looked like it was still open, and a `x = new T();`
    guard was dropped even though `x` resolved to a field/parameter there
    (adversarial review round 3, R3-1: latent -- 0 of 18,491 changed sites
    on the 178,524-file corpus, but the proof was unsound).
    """
    depths = []
    d = 0
    in_bc = False
    for ln in lines:
        masked, in_bc = mask_spans(ln, in_bc)
        d += masked.count('{') - masked.count('}')
        depths.append(d)
    return depths




_PHANTOM_LOOP_HDR_RX = re.compile(r'^(?:while|for|foreach|do)\b')


def _phantom_in_loop(lines):
    """Per line: True when that line sits inside a loop body.

    The constructor-tail rule deletes a `return;` on the strength of
    "nothing but closing braces follows the allocator", which it reads as
    "the method ends here".  That inference only holds when the closing
    brace ends a plain block that falls through to the method end.  Inside
    a loop body the same `}` LOOPS BACK, so the deleted `return;` was the
    loop's only exit and removing it turns a terminating loop into a spin
    (adversarial review round 2).  Blocks that merely fall through -- if,
    else, try, lock, using, switch -- stay eligible.
    """
    out = []
    stack = []
    pending = None
    in_bc = False
    for ln in lines:
        masked, in_bc = mask_spans(ln, in_bc)
        s = masked.strip()
        out.append('loop' in stack)
        if _PHANTOM_LOOP_HDR_RX.match(s):
            pending = 'loop'
        elif (s.startswith('if') or s.startswith('else')
              or s.startswith('try') or s.startswith('lock')
              or s.startswith('using') or s.startswith('switch')):
            if pending != 'loop':
                pending = 'block'
        for ch in masked:
            if ch == '{':
                stack.append(pending or 'block')
                pending = None
            elif ch == '}':
                if stack:
                    stack.pop()
    return out


def _phantom_locals_are_dead(names, toks, bare_decl_lines, start, end):
    """True when every named local is mentioned nowhere outside [start, end).

    `names` is a list of `(form, name)` pairs, `form` being 'decl' for the
    self-declaring `T x = new T();` or 'assign' for `x = new T();`.  The
    only mention allowed outside the block is the assignment form's own
    bare `T x;` declaration -- that declaration is what proves `x` is a
    local rather than an unqualified static field, so counting it as a use
    would make the rule unsatisfiable.  A declaration-form local gets no
    such licence: it declares itself, so any other mention of the name
    (including a second declaration) is a real use or a re-declaration and
    declines.
    """
    for form, nm in names:
        decls = bare_decl_lines.get(nm, set()) if form == 'assign' else set()
        for k, tl in enumerate(toks):
            if start <= k < end or k in decls:
                continue
            if nm in tl:
                return False
    return True



def _phantom_assign_decls_in_scope(names, bare_decl_lines, depths, guard_index):
    """Every `x = new T();` local has a `T x;` that is visible AT the guard.

    A bare declaration in a sibling or nested block does NOT prove that the
    guard's `x` is that local -- in C# the guard's `x` would then resolve to
    a field or parameter of the same name, and the assignment would be a
    real store.  "Visible at the guard" needs three facts, not a depth
    comparison (adversarial review round 2: a SIBLING block sits at the same
    depth as the guard and used to satisfy a `<=` test):

      * the declaration appears BEFORE the guard, and
      * its block is still open at the guard -- the brace depth never drops
        below the declaration's own depth anywhere between the two, and
      * therefore the declaration's block is the guard's block or one that
        encloses it, which is exactly when C# makes the name visible.

    A declaration after the guard, or in a block that has already closed,
    declines.
    """
    for form, nm in names:
        if form != 'assign':
            continue
        ok = False
        for d in bare_decl_lines.get(nm, ()):
            if d >= guard_index:
                continue
            dd = depths[d]
            if all(depths[k] >= dd for k in range(d + 1, guard_index)):
                ok = True
                break
        if not ok:
            return False
    return True


def drop_phantom_init_guards(lines):
    """Drop class-init guards whose whole body is a phantom allocation.

    See the block comment above for the exact proof.  Idempotent, and
    independent of `drop_empty_init_guards`: a guard it declines keeps
    today's text, so the two passes compose in either order.
    """
    n = len(lines)
    # one token-set per line, so "is this local mentioned anywhere else in
    # the method" is a set membership test instead of a regex sweep per
    # candidate name (a 116k-statement body has thousands of candidates).
    # `@x` is the same C# identifier as `x`, so the verbatim prefix is
    # captured and dropped here -- a read spelled `@obj1` must count as a
    # mention of `obj1` or the guard holding its only definition would go.
    toks = [{m.group(2) for m in _PHANTOM_TOK_RX.finditer(ln)} for ln in lines]
    bare_decls = set()
    bare_decl_lines = {}
    for k, ln in enumerate(lines):
        m = _PHANTOM_BARE_DECL_RX.match(ln.strip())
        if m is not None:
            bare_decls.add(m.group('nm'))
            bare_decl_lines.setdefault(m.group('nm'), set()).add(k)
    depths = _phantom_scope_depth(lines)
    in_loop = _phantom_in_loop(lines)
    drop = [False] * n
    i = 0
    while i < n:
        head = None
        for rx in _PHANTOM_GUARD_RXS:
            head = rx.match(lines[i])
            if head is not None:
                break
        if head is not None:
            got = _phantom_block(lines, i + 1)
            if got is not None:
                body, end = got
                cls = _phantom_guard_body(body)
                nxt = _phantom_next_stmt(lines, end)
                if (cls is not None
                        and not (nxt is not None
                                 and lines[nxt].strip().startswith('else'))):
                    kinds, names, tys = cls
                    gty = head.group('ty')
                    if (all(t == gty for t in tys)
                            and ('assign' not in kinds
                                 or all(nm in bare_decls
                                        for form, nm in names
                                        if form == 'assign'))
                            and _phantom_locals_are_dead(
                                names, toks, bare_decl_lines, i, end)
                            and _phantom_assign_decls_in_scope(
                                names, bare_decl_lines, depths, i)):
                        for k in range(i, end):
                            drop[k] = True
                        # The `x = new T();` form left a `T x;` declaration
                        # behind whose only remaining mention was the
                        # assignment just removed; `_phantom_locals_are_dead`
                        # proved nothing else names it, so the declaration is
                        # dead too.  Only the declaration line itself -- a
                        # second declaration of the same name would have been
                        # a mention and declined above.
                        for form, nm in names:
                            if form == 'assign':
                                for k in bare_decl_lines.get(nm, ()):
                                    drop[k] = True
                        i = end
                        continue
        # constructor tail: `if (typeof(X).initialized != 0) { return; }`
        # whose very next statement is the guard's own phantom allocator and
        # whose method ends right after it.  Only this exact shape: the
        # early return plus the allocator are the whole remaining body, so
        # removing them leaves the same source-level constructor.
        tail = None
        for rx in _PHANTOM_TAIL_GUARD_RXS:
            tail = rx.match(lines[i])
            if tail is not None:
                break
        if tail is not None:
            got = _phantom_block(lines, i + 1)
            if got is not None:
                body, end = got
                stmts = [b.strip() for b in body if b.strip()]
                k = _phantom_next_stmt(lines, end)
                # `_phantom_only_closers_after` says "nothing but closing
                # braces follows the allocator", but that is NOT the same
                # fact as "the method ends here": inside a LOOP body the
                # following `}` loops back, so the `return;` being deleted is
                # the loop's only exit.  A plain block that falls through to
                # the method end stays eligible.  (Adversarial review round 2.)
                if (stmts == ['return;'] and k is not None
                        and not in_loop[i]
                        and _phantom_only_closers_after(lines, k + 1)):
                    m = _PHANTOM_OBJNEW_TAIL_RX.match(lines[k].strip())
                    if m is not None and m.group('ty') == tail.group('ty'):
                        for kk in range(i, k + 1):
                            drop[kk] = True
                        i = k + 1
                        continue
        i += 1
    if not any(drop):
        return list(lines)
    return [ln for k, ln in enumerate(lines) if not drop[k]]


# A GC write-barrier field store and its managed twin:
#     ((byte*)&this.field + 0x0)[0] = value;
#     this.field = value;
# The raw store is the barrier's machine store; the next line is the same
# assignment with the field's real type.  Only the exact, adjacent pair is
# dropped, and only when both sides spell identically -- a differing value
# or a non-store neighbour keeps the raw line (its own store may be the
# only one, e.g. a hidden-sret buffer).
_RAW_FIELD_STORE_RX = re.compile(
    r'^\s*\(\(byte\*\)&(.+?) \+ 0x0\)\[0\] = (.+);\s*$')


def drop_duplicate_raw_stores(lines):
    out = []
    i, n = 0, len(lines)
    while i < n:
        m = _RAW_FIELD_STORE_RX.match(lines[i])
        if m is not None and i + 1 < n:
            lhs, rhs = m.group(1).strip(), m.group(2).strip()
            nxt = lines[i + 1].strip()
            if nxt.endswith(' return;'):
                nxt = nxt[:-len(' return;')].rstrip()
            if nxt == '%s = %s;' % (lhs, rhs):
                i += 1
                continue
        out.append(lines[i])
        i += 1
    return out


# A hidden-sret result buffer (`T __ret = default;`) receiving a whole
# struct value is emitted as one raw byte store per 16-byte chunk:
#     ((byte*)&__ret + 0x0)[0] = uniTask1;
#     ((byte*)&__ret + 0x10)[0] = uniTask1;
# The RHS already has the struct's declared type, so the two machine
# stores are one managed assignment.  Only the exact copy shape is
# folded: every local store must name the same local, the local must be
# declared with `__ret`'s exact type text, offsets must be unique and
# 16-byte aligned, and the store run must be contiguous.  A field-level
# store in another arm does not block a full-copy run in this arm, but a
# lone unknown-size chunk does; any other RHS keeps today's spelling.
_SRET_DECL_RX = re.compile(r'^(\s*)(.+?) __ret = default;\s*$')
_SRET_STORE_RX = re.compile(
    r'^(\s*)\(\(byte\*\)&__ret \+ (0x[0-9a-fA-F]+)\)\[0\] = '
    r'([A-Za-z_]\w*);\s*$')
_SRET_LOCAL_RX = re.compile(
    r'^(\s*)([A-Za-z_][\w.<>\[\], ?]*?) ([A-Za-z_]\w*)'
    r'(?: = .*)?;\s*$')
# The first token can be a statement keyword (`return x;`), never a type.
_SRET_NOT_A_TYPE = frozenset((
    'return', 'throw', 'goto', 'yield', 'break', 'continue', 'else',
    'case', 'using', 'fixed', 'lock', 'checked', 'unchecked',
))


def fold_sret_struct_copies(lines, ret_size=None):
    """Fold 16-byte-chunk raw copies of a struct into `__ret = value;`.

    `ret_size` is the return type's exact size when metadata knows it;
    a single 16-byte chunk at offset 0 is then provably the whole value.
    With an unknown size, only multi-chunk runs fold.
    """
    out = list(lines)
    drop = set()
    i, n = 0, len(lines)
    while i < n:
        decl = _SRET_DECL_RX.match(lines[i])
        if decl is None:
            i += 1
            continue
        ret_ty = decl.group(2).strip()
        end = i + 1
        while end < n and _SRET_DECL_RX.match(lines[end]) is None:
            end += 1
        stores, locals_ = [], {}
        other_store = False
        for j in range(i + 1, end):
            st = lines[j]
            sm = _SRET_STORE_RX.match(st)
            if sm is not None:
                stores.append((j, sm.group(2), sm.group(3)))
                continue
            if '&__ret' in st:
                # A field-level or non-local store elsewhere in the method
                # (often another `if` arm).  It does not invalidate a
                # full-struct copy run; only a single unknown-size chunk
                # needs the whole method to be one store.
                other_store = True
                continue
            lm = _SRET_LOCAL_RX.match(st)
            if (lm is not None
                    and lm.group(2).strip() not in _SRET_NOT_A_TYPE
                    and lm.group(2).strip() == ret_ty):
                locals_[lm.group(3)] = j
        if stores:
            names = {s[2] for s in stores}
            if len(names) == 1 and all(int(s[1], 16) % 0x10 == 0
                                        for s in stores) \
                    and next(iter(names)) in locals_:
                name = next(iter(names))
                runs, cur = [], [stores[0]]
                for s in stores[1:]:
                    if s[0] == cur[-1][0] + 1:
                        cur.append(s)
                    else:
                        runs.append(cur)
                        cur = [s]
                runs.append(cur)
                for run in runs:
                    offsets = [s[1] for s in run]
                    one_full_chunk = (len(run) == 1 and offsets == ['0x0']
                                      and ret_size is not None
                                      and ret_size <= 0x10
                                      and not other_store)
                    if ((len(run) > 1 or one_full_chunk)
                            and len(set(offsets)) == len(offsets)):
                        first = run[0][0]
                        indent = lines[first][:len(lines[first])
                                               - len(lines[first].lstrip())]
                        out[first] = '%s__ret = %s;' % (indent, name)
                        for j, _o, _n in run[1:]:
                            drop.add(j)
        i = max(end, i + 1)
    return [ln for k, ln in enumerate(out) if k not in drop]


# A.3: the pure Boehm GC cardmark write barrier.  `if (data_X != 0) {`
# whose ONLY body is an empty `while (<expr> >> 12 & 63 != 0) { }`.
# PAGE_SHIFT is 12 on x86-64 (HBLKSIZE=4096), so `>> 12 & 63` is the
# card-table algorithm; the fence writes GC-private state only and the
# real store sits before it, so dropping it cannot change behaviour.  A
# body with ANY other statement is a real block and is kept.
_GC_BARRIER_GUARD_RX = re.compile(r'^if \(data_[0-9a-fA-F]+ != 0\)$')
_GC_BARRIER_WHILE_RX = re.compile(
    r'^while \(.+(?:>> 12 & 63|>> 12 & 0x3[fF])(?: != 0)?\)$')


def _drop_empty_cardmark_whiles(lines):
    """Remove every `while (<expr> >> 12 & 63 [!= 0]) { }` (empty body)
    anywhere.  The condition is the mis-modelled cmpxchg retry and a
    literal loop is wrong; the empty body + side-effect-free condition
    make removal always sound.  A non-empty body is left alone."""
    out = []
    i, n = 0, len(lines)
    while i < n:
        if (i + 2 < n
                and _GC_BARRIER_WHILE_RX.match(lines[i].strip())
                and lines[i + 1].strip() == '{'
                and lines[i + 2].strip() == '}'):
            i += 3
            continue
        out.append(lines[i])
        i += 1
    return out


def drop_gc_cardmark_barriers(lines):
    # 1) drop the empty cardmark while everywhere (always sound).
    lines = _drop_empty_cardmark_whiles(lines)
    # 2) drop a `if (data_X != 0) { <empty> }` guard whose body the
    #    step above emptied, and the original pure shape.
    out = []
    i, n = 0, len(lines)
    while i < n:
        if (i + 2 < n
                and _GC_BARRIER_GUARD_RX.match(lines[i].strip())
                and lines[i + 1].strip() == '{'
                and lines[i + 2].strip() == '}'
                and not (i + 3 < n
                         and lines[i + 3].strip().startswith('else'))):
            i += 3
            continue
        out.append(lines[i])
        i += 1
    return out


# GC cardmark-index fragment residue.  When a write barrier is not the
# `if (data_X) { while(...) }` shape but is split into standalone
# assignments, the lifter emits lines like
#     T name = (typeof(X)._F & 8589930496) >> 12 & 63;
# where 8589930496 = 0x200000000 is Boehm's card-table mask.  The RHS
# is pure static-field arithmetic with no side effect; when `name` is
# declared and never used again in the method (41% of them are, and the
# declared type is usually wrong to begin with), the line is dead code
# -- a compiler would have dropped it.  Only this exact shape with the
# GC magic mask is touched; any other bit expression is left alone.
_GC_FRAG_RX = re.compile(
    r'^\s*(?:[\w.<>\[\], ]+ )?(\w+) = \(.*8589930496\) >> '
    r'(?:18|12 & 63);\s*$')


def drop_dead_cardmark_fragments(lines):
    # One occurrence count for every candidate name, not one full scan per
    # fragment line: the per-line scan is O(fragments * lines) and dominated
    # the tail of a 116k-statement body (TextMeshProUGUI.GenerateTextMesh).
    names = []
    for ln in lines:
        # cheap substring pre-filter: _GC_FRAG_RX requires this literal and
        # its leading optional group backtracks quadratically on long lines
        if '8589930496' not in ln:
            continue
        m = _GC_FRAG_RX.match(ln)
        if m:
            names.append(m.group(1))
    if not names:
        return lines
    uniq = set(names)
    # generic identifier scan + set membership: an alternation over every
    # candidate name is retried at every position of every line
    tok = re.compile(r'(?<![\w.])([A-Za-z_]\w*)(?![\w])')
    counts = dict.fromkeys(uniq, 0)
    for ln in lines:
        for mm in tok.finditer(ln):
            g = mm.group(1)
            if g in uniq:
                counts[g] = counts.get(g, 0) + 1
    out = []
    for i, ln in enumerate(lines):
        if '8589930496' not in ln:
            out.append(ln)
            continue
        m = _GC_FRAG_RX.match(ln)
        if m and counts.get(m.group(1), 0) <= 1:
            continue                # dead: drop the whole line
        out.append(ln)
    return out
