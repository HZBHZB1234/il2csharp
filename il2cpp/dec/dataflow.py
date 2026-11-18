from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.cfg import LBL, _LIT_RX, _in_string

# Inline `re.<fn>("literal", ...)` calls hoisted to compiled patterns:
# `re` caches 512 patterns, and a lift feeds it 300+ distinct literals,
# so the cache thrashed (re._compile: 17.2 s / 433 k calls / 21 k real
# compilations over 250 lifted methods). `re.sub(p, r, s, c, f)` IS
# `_compile(p, f).sub(r, s, c)`, so these are the same calls.
_RX_1 = re.compile(r'[A-Za-z_@<>][\w<>]*')
_RX_2 = re.compile(r'^(.+?\.<>9__\w+) = (\w+);$')
_RX_3 = re.compile(r'^(\s*)(.+?)(?:(?<![\w=!<>])=(?!=))(.+?);\s*$')
_RX_4 = re.compile(r'[A-Za-z_]\w*')
_RX_5 = re.compile(r'\bobj(\d+)\b')
_RX_6 = re.compile(r'\?\?|\?\.')
_RX_7 = re.compile(r'^if \(!?\(?\s*(.+?\.initialized)\s*(?:==|!=)\s*([\w.]+)\s*\)?\)$')
_RX_8 = re.compile(r'\w\s*\(')
_RX_9 = re.compile(r'\bnew\b')
_RX_10 = re.compile(r'\b(?:ref|out)\s+$')
_RX_11 = re.compile(r'typeof\(([\w.]+)\)\.Instance')
_RX_12 = re.compile(r'^(.+?)\s+([A-Za-z_]\w*)$')
_RX_13 = re.compile(r'\bgoto\b')
_RX_14 = re.compile(r'new\s')
_RX_15 = re.compile(r'^L_[0-9a-fA-F]+:$')

class _DataflowMixin:
    def _drop_dead_copies(self, lines: List[str]) -> List[str]:
        """Remove phi copies nothing reads. A copy's own left-hand side does not
        count as a use, so self-referential ones (`v1 = v1 + 1`) die too.

        A phi copy's RHS is `pb.end_state.get(k)` -- always a snapshot of a
        value already computed somewhere in the predecessor, never a fresh
        invocation -- so an impure (call-shaped) one is NOT automatically a
        real side effect the way an ordinary dead-temp candidate would be:
        the call that produced it was already emitted as its own statement
        by the normal exec_block path (batch 23c, found live-tracing
        `ControllerLayoutMenu.SetupKeysFromCurrentLanguage`, VA
        0x1806A18F0: ~25 independent `if (x == null) throw;` guards funnel
        into ONE shared handler that only calls `raise_NullReferenceException()`
        and reads none of them, yet each edge's dead, unread copy of an
        upstream `.GetMiscText(...)` call survived as a phantom duplicate
        because this function refused to drop ANY impure RHS,
        unconditionally). Dropping every dead impure copy outright would be
        unsound if one were ever the ONLY surviving record of a call's
        effect, so the bar is the same exact-text-twin proof `_wb_finish`/
        `_sfblob_dedupe` already use elsewhere in this file: an unread
        impure copy drops only when its RHS text is proven to survive
        elsewhere too (keep the first occurrence of any given text, never
        drop the last one standing).

        Liveness (which pure copies survive) is mark-and-sweep
        reachability, not a flat occurrence count -- same defect, same
        fix shape, as `_drop_dead_locals` (batch 25): a flat count can't
        see past a mutual copy CYCLE (`v25 = v5;` / `v5 = v25;`, each
        counting as a "use" of the other forever). Seed live from every
        token a non-candidate line reads or writes, PLUS every impure
        candidate's RHS tokens unconditionally: an impure copy either
        survives itself (live, or duplicate-protected per above) or is
        dropped only because an exact-text twin survives in its place --
        and that twin, being textually identical, names the same tokens
        -- so either way the tokens are genuinely live. That sidesteps a
        live/protected chicken-and-egg: only a PURE candidate's own
        liveness is an open question here, and pure candidates never go
        through duplicate protection. Propagate through live pure
        candidates to a fixed point; anything never reached, including
        every member of a dead cycle, drops."""
        rx = re.compile(r'^(v\d+) = (.*);$')
        for _ in range(8):
            cand = []  # (nm, rhs) if this line is a phi-copy candidate
            for st in lines:
                s = st.strip()
                m = rx.match(s)
                nm = m.group(1) if (m and m.group(1) in self.phi_names) else None
                cand.append((nm, m.group(2) if nm else None))
            live = set()
            for st, (nm, rhs) in zip(lines, cand):
                if nm is None:
                    live.update(self._TOKRX.findall(st.strip()))
                elif self._impure(rhs):
                    live.update(t for t in self._TOKRX.findall(rhs) if t != nm)
            changed = True
            while changed:
                changed = False
                for nm, rhs in cand:
                    if nm is not None and nm in live and not self._impure(rhs):
                        for tok in self._TOKRX.findall(rhs):
                            if tok != nm and tok not in live:
                                live.add(tok)
                                changed = True
            rhs_all = [(self._RHS_TEXT_RX.search(st.strip()).group(1)
                        if self._RHS_TEXT_RX.search(st.strip()) else None)
                       for st in lines]
            # remaining[text] counts every line (any shape, phi copy or
            # not) sharing that exact RHS text -- a real statement
            # elsewhere with the same text always counts, so it always
            # protects a dead impure twin even though it never enters
            # `drop` itself. Decrementing as candidates are approved keeps
            # a run of N dead impure duplicates of the same text from all
            # qualifying against each other in one pass and erasing every
            # trace of the call -- one survivor is always left standing.
            remaining = Counter(t for t in rhs_all if t is not None)
            drop = set()
            for i, (nm, rhs) in enumerate(cand):
                if nm is None or nm in live:
                    continue
                if not self._impure(rhs):
                    drop.add(i)
                    continue
                if remaining[rhs_all[i]] > 1:
                    drop.add(i)
                    remaining[rhs_all[i]] -= 1
            if not drop:
                break
            lines = [st for i, st in enumerate(lines) if i not in drop]
        return lines

    _TTOK_RX = re.compile(r'(?<![\w.])(t\d+)(?![\w])')
    _TDEF_RX = re.compile(r'^(?:var )?(t\d+) = (.*);$')
    _CMT_RX = re.compile(r'/\*.*?\*/')

    _IMPURE_GTX = re.compile(r'[\w\]\)]\s*\(|>\(')

    def _impure(self, rhs: str) -> bool:
        """Impurity test for DCE guards only (CSE purity keeps the bare
        _IMPURE: the rpc pin depends on folding `CopyFromArray<int>`).
        Blind to interposed block comments (`sub_VA/*shared body*/(...)`
        defeated the bare shape; 108722's orphaned call dropped as pure)
        and to generic-instantiation brackets (`Schedule<T>(...)` missed
        `>` before `(`; 32832's blocks vanished). `>(` with no space keeps
        `x > (y)` / `a >> (b)` pure. ponytail: DCE-only scope; CSE keeps
        folding generic calls (pinned behavior) until a golden demands
        otherwise."""
        return bool(self._IMPURE_GTX.search(self._CMT_RX.sub('', rhs)))

    def _drop_dead_temps(self, lines: List[str]) -> List[str]:
        """Drop `var tN = ...;` materializations nothing reads. Kill-on-write
        binds a stale expression defensively at every store; when the register
        turns out to be dead after the store the temp is never referenced."""
        for _ in range(16):
            counts = {}
            for st in lines:
                for tok in set(self._TTOK_RX.findall(self._CMT_RX.sub('', st))):
                    counts[tok] = counts.get(tok, 0) + 1
            out = []
            for st in lines:
                m = self._TDEF_RX.match(st.strip())
                if m and counts.get(m.group(1), 0) <= 1                         and not (self._impure(m.group(2))
                         and not self._PURE_LOAD_RX.match(m.group(2))):
                    continue
                out.append(st)
            if len(out) == len(lines):
                return lines
            lines = out
        return lines

    # ------------------------------------------------------------------
    _LOC_RX = re.compile(r'(?<![\w.])(obj\d+|num\d+|flag\d+|real\d+|v\d+|t\d+)(?![\w])')
    # optional declaration prefix: `var `, a (possibly generic/qualified)
    # type name, or nothing -- a plain assignment. The grammar cannot
    # swallow `this.field =` (no space before the local token).
    _LDEF_RX = re.compile(r'^(?:(?:var|(?:ref )?[A-Za-z_][\w.]*(?:<[^=]*?>)?(?:\[\d*\])*(?:\*+)?) )?'
                          r'(obj\d+|num\d+|flag\d+|real\d+|v\d+|t\d+) = (.*);$')

    def _drop_dead_locals(self, lines: List[str]) -> List[str]:
        """Drop assignments to renamed locals nothing ever reads. SSA
        destruction leaves per-edge copies and instruction observations
        (`objN = expr;`) whose value dies immediately; a local whose only
        occurrence in the body is its own assignment is dead. Impure right
        sides (calls) stay: they execute for effect.

        Liveness is mark-and-sweep reachability, not a flat occurrence
        count. A flat count is blind to a mutual copy CYCLE: `obj25 =
        obj5;` and `obj5 = obj25;` each count as a "use" of the other, so
        neither line's count ever drops to <=1 no matter how many peeling
        passes run -- a live-looking cycle that never actually escapes to
        any real (non-copy) statement (batch 25, ground-truthed against
        InventoryManager.DropEverything's raw disassembly: ten such
        cycles, all 100% unread, rendered as ~20 permanent phantom
        locals). Fix: seed "live" from every token a non-candidate line
        (one this pass would never remove regardless of count -- impure,
        goto-bearing, or not an assignment to a renamed local at all)
        reads or writes, then propagate backward along candidate `dst =
        rhs;` lines -- if dst is live, every local token in its rhs
        becomes live too -- until fixed point. Anything never reached,
        including every member of a cycle with no external reader, is
        dead."""
        for _ in range(4):
            parsed = []  # (is_candidate, lhs, rhs) per line, in order
            for st in lines:
                s = st.strip()
                m = self._LDEF_RX.match(s)
                if m and not (self._impure(m.group(2))
                              and not self._PURE_LOAD_RX.match(m.group(2))) \
                        and 'goto' not in m.group(2):
                    parsed.append((True, m.group(1), m.group(2)))
                else:
                    parsed.append((False, None, None))
            live = set()
            for st, (is_cand, _lhs, _rhs) in zip(lines, parsed):
                if is_cand:
                    continue
                live.update(self._LOC_RX.findall(self._CMT_RX.sub('', st)))
            changed = True
            while changed:
                changed = False
                for is_cand, lhs, rhs in parsed:
                    if is_cand and lhs in live:
                        for tok in self._LOC_RX.findall(rhs):
                            if tok not in live:
                                live.add(tok)
                                changed = True
            out = [st for st, (is_cand, lhs, _rhs) in zip(lines, parsed)
                   if not (is_cand and lhs not in live)]
            if len(out) == len(lines):
                return lines
            lines = out
        return lines

    # ------------------------------------------------------------------
    _LD_ESC_RX = re.compile(
        r'(?:&|\b(?:ref|out)\s+)(obj\d+|num\d+|flag\d+|real\d+|v\d+|t\d+)')
    _LD_GOTO_RX = re.compile(r'\bgoto\s+([A-Za-z_]\w*)\s*;')
    _LD_LBL_RX = re.compile(r'^([A-Za-z_]\w*):')
    _LD_LOOP_RX = re.compile(r'^(?:while|for|foreach|do)\b')
    # the population is local-to-local copies and constant stores (the
    # census's exact shape). A pure MEMBER load is deliberately excluded:
    # dropping `objN = this.foo.bar;` would drop a NullReferenceException
    # along with the store.
    _LD_RHS_RX = re.compile(
        r'^(?:obj\d+|num\d+|flag\d+|real\d+|v\d+|t\d+|this|null|true|false'
        r'|-?(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?)[fdmulFDMUL]{0,2})$')

    # ------------------------------------------------------------------
    # fix 75b: the Roslyn/MCS cached-delegate backer triple. After fix
    # 75 the merge renders as two phi copies around the fork, so the
    # whole compiler pattern is recognisable and folds to the ?? spelling,
    # dropping the cctor artifact, the unresolved shared-ctor call and
    # the phi copies:
    #   T objA = CACHE;                       T objA = CACHE ?? (CACHE = new T(a1, a2));
    #   [objB = objA;]                        <later uses of objB -> objA>
    #   if (objA == null) | if (!(objA != null))
    #   {
    #       [if (X.initialized != objA) { }]  (the cctor artifact, empty)
    #       T objC = new T();
    #       object objD = sub_.../*..*/(objC, a1, a2);
    #       CACHE = objC;
    #       [dead spills: single-occurrence LHS, side-effect-free RHS]
    #       [objB = objC;]
    #   }
    # Guards: the arm carries NOTHING else; the decl's cache text and the
    # store's LHS agree exactly; objA/objB have no other assignments; the
    # ctor call's LHS, the new token and every spill LHS occur nowhere
    # else; spill RHS is side-effect-free (_DC_PURE_RX -- _PURE_LOAD_RX
    # rejects digit-leading `<>9`-style member names, which is exactly
    # the singleton spill's spelling, so this pass carries its own).
    _DC_CACHE_RX = re.compile(r'^(.+)\.(<>9__\w+)$')
    _DC_DECL_RX = re.compile(
        r'^((?:ref )?[A-Za-z_][\w.]*(?:<[^=]*?>)?(?:\[\d*\])* )?(\w+) = (.+);$')
    # like _DC_DECL_RX but the type prefix is `\S+` so a NESTED OWNER path the
    # mangler leaves (`AbilityEffect_X.<>c obj15 = ...`) still parses.
    _DC_LDECL_RX = re.compile(r'^(\S+ )?(\w+) = (.+);$')
    _DC_COPY_RX = re.compile(r'^(\w+) = (\w+);$')
    # inline new now accepts an argument list (current emitter renders
    # `T p = new Predicate<X>(__c._M);`); group(4) is the arg text.
    _DC_NEW_RX = re.compile(
        r'^([\w.<>,\[\] ]+ )?(\w+) = new ([\w.<>,\[\] ]+)\((.*)\);$')
    _DC_CTOR_RX = re.compile(
        r'^([\w.<>,\[\] ]+ )?(\w+) = (sub_[0-9a-fA-F]+)\s*\((.*)\);$')
    _DC_PURE_RX = re.compile(
        r'^typeof\([^()]*\)(?:\.[\w<>]+)*$'
        r'|^(?:-?\d+|0x[0-9a-fA-F]+|true|false|null|this)$'
        r'|^[A-Za-z_][\w]*(?:\.[\w<>]+)*$')
    _DC_HEAD_RX = (re.compile(r'^if \(!\((\w+) != null\)\)$'),
                   re.compile(r'^if \((\w+) == null\)$'))
    # a decompiler-generated lambda/closure method target (b__N_M / g__X_N):
    # proves the `new T(...)` is a delegate creation from a method group.
    _DC_BTARGET_RX = re.compile(r'\b(?:b__|g__)\w*')
    # a pure member/field path with no call parens and no operators -- safe
    # to hoist above the null-guard (e.g. `<>c.<>9`, `state._bufList`).
    _DC_INLINE_RX = re.compile(r'^[<>\w.\[\]]+$')
    # the boehm GC-card barrier residue arm head: `if (data_XXXX == 0)`.
    _DC_BARRIER_RX = re.compile(r'^if \(data_[0-9A-Fa-f]+ (?:==|!=) 0\)$')
    # an empty class-init spin `while (<...> >> 12 & 63 [!= 0]) { }` left inside a
    # card-barrier arm (build.py strips its sibling form later; here it must be
    # ignored so the two arms compare equal).
    _DC_SPIN_RX = re.compile(
        r'^while \(.+(?:>> 12 & 63|>> 12 & 0x3[fF])(?: != 0)?\)$')

    @staticmethod
    def _dc_tokens(tok):
        return re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(tok))

    @staticmethod
    def _dc_strip_cmts(s):
        out = []
        i = 0
        while i < len(s):
            if s.startswith('/*', i) and not _in_string(s, i):
                j = s.find('*/', i + 2)
                if j < 0:
                    break
                out.append(' ')
                i = j + 2
                continue
            out.append(s[i])
            i += 1
        return ''.join(out)

    @staticmethod
    def _dc_split_args(s):
        args = []
        depth = 0
        cur = []
        i = 0
        while i < len(s):
            c = s[i]
            if c == '"':
                j = i + 1
                while j < len(s):
                    if s[j] == '"' and s[j - 1] != '\\':
                        break
                    j += 1
                cur.append(s[i:j + 1])
                i = j + 1
                continue
            if c in '([':
                depth += 1
            elif c in ')]':
                depth -= 1
            elif c == ',' and depth == 0:
                args.append(''.join(cur).strip())
                cur = []
                i += 1
                continue
            cur.append(c)
            i += 1
        tail = ''.join(cur).strip()
        if tail:
            args.append(tail)
        return args

    def _dc_tok_count(self, lines, tok):
        rx = self._dc_tokens(tok)
        return sum(len(rx.findall(l)) for l in lines)

    def _dc_is_assign(self, lines, tok):
        """Lines assigning tok (`... tok = ...` at statement head)."""
        rx = re.compile(r'^(?:[\w.<>,\[\] ]+ )?%s = ' % re.escape(tok))
        hits = 0
        for l in lines:
            if rx.match(l.strip()):
                hits += 1
        return hits

    def _delegate_cache_fold(self, lines: List[str]) -> List[str]:
        # fix 75b / scheme alpha: fold the Roslyn/MCS cached-delegate backer
        # into `CACHE ?? (CACHE = new Delegate(target))`.
        #
        # The ORIGINAL pass only understood the fix-75-era render
        #   T tmp = new T();  object d = sub_cctor(tmp, a1, a2);  CACHE = tmp;
        # The current emitter renders the SAME construct inline:
        #   T p = new Predicate<X>(__c._M);  CACHE = p;
        # and the LCS/GC-card residue may leave extra layout between the cache
        # load and the null test, a degenerate `typeof(X).initialized == ref`
        # cctor artifact, and an equivalent `if (data_X == 0){A}else{B}` card
        # barrier at the arm tail.  This version recognises all of that while
        # staying DECLINE-BY-DEFAULT: any shape it cannot prove is left byte
        # identical (the old `i += 1; continue;` path).
        #
        # Folded shape (all must hold):
        #   <cache-decl>                         T lhs = CACHE;
        #   <pre-head tolerated stmts>           [pure stmts / objB alias / LCS reload]
        #   if (lhs == null) | if (!(lhs != null))
        #   {
        #       [degenerate cctor artifact: typeof(X).initialized == 0|ref]
        #       [leading pure single-use spills, hoisted out]
        #       T newtok = new T(a1, a2)         (inline)  |  T newtok = new T();
        #       [object d = sub_...(newtok, a1, a2);]      (old shared-ctor mode)
        #       CACHE = newtok;
        #       [equivalent data_ card barrier, arms token-equal]
        #       [objB = newtok;]
        #   }
        # `lhs` and `newtok` are single-definition; any pre-head tolerated line is
        # left in place (only [head .. closing brace] is replaced); the card
        # barrier is dropped only when both arms normalise equal AND every one of
        # its assignments is already established by the kept pre-head lines.
        out = list(lines)
        n = len(out)
        i = 0
        while i < n:
            st = out[i].strip()
            dm = self._DC_DECL_RX.match(st)
            if not dm:
                i += 1
                continue
            lhs = dm.group(2)
            cache = dm.group(3).strip()
            if not self._DC_CACHE_RX.match(cache):
                i += 1
                continue
            # ---- walk forward over tolerated statements to the null-guard head.
            objB = None
            objb_line = None
            prehead = []          # stripped lines kept in place (i+1 .. p-1), minus objB copy
            k = i + 1
            while k < n:
                sk = out[k].strip()
                if not sk:
                    k += 1
                    continue
                if self._dc_head_line(sk, lhs):
                    break
                ab = self._dc_alias_line(sk, lhs)
                if ab is not None and objB is None:
                    objB = ab
                    objb_line = k
                    k += 1
                    continue
                if self._dc_prehead_tol(sk, lhs):
                    prehead.append(sk)
                    k += 1
                    continue
                break
            if k >= n or not self._dc_head_line(out[k].strip(), lhs):
                i += 1
                continue
            p = k
            q = p + 1
            while q < n and not out[q].strip():
                q += 1
            if q >= n or out[q].strip() != '{':
                i += 1
                continue
            close = self._dc_match_brace(out, q)
            if close < 0:
                i += 1
                continue
            e = close + 1
            while e < n and not out[e].strip():
                e += 1
            if e < n and out[e].strip().startswith('else'):
                i += 1
                continue
            inner = [out[x].strip() for x in range(q + 1, close) if out[x].strip()]
            r = self._dc_parse_delegate_arm(inner, lhs, cache, objB, out, prehead)
            if r is None:
                i += 1
                continue
            new_tok, new_ty, extra, hoist, kept_stmts = r
            # ---- global single-definition / no-escape guards (kept region only)
            kept = out[:p] + out[close + 1:]
            if self._dc_is_assign(kept, lhs) != 1:
                i += 1
                continue
            if self._dc_tok_count(out, new_tok) != self._dc_tok_count(inner, new_tok):
                i += 1
                continue
            if objB:
                if self._dc_tok_count(out[:i + 1], objB):
                    i += 1
                    continue
                # exactly one assignment to objB outside the arm: the pre-head alias.
                outside = [t for t in range(n)
                           if not (p <= t <= close)
                           and self._dc_is_assign([out[t]], objB)]
                if len(outside) != 1 or outside[0] != objb_line:
                    i += 1
                    continue
            # ---- rewrite: hoisted spills + one `??` line + kept pre-head lines,
            # dropping [head .. closing brace].
            type_prefix = dm.group(1) or ''
            new_decl = '%s%s = %s ?? (%s = new %s(%s));' % (
                type_prefix, lhs, cache, cache, new_ty, ', '.join(extra))
            kept_pre = [out[t] for t in range(i + 1, p) if t != objb_line]
            out = out[:i] + hoist + [new_decl] + kept_pre + kept_stmts + out[close + 1:]
            n = len(out)
            if objB:
                rx = self._dc_tokens(objB)
                for t in range(i + 1, len(out)):
                    l2 = out[t]
                    if not rx.search(l2):
                        continue
                    out[t] = rx.sub(
                        lambda mm: lhs if not _in_string(l2, mm.start())
                        else mm.group(0), l2)
            i += 1
        return out

    # -- helpers for _delegate_cache_fold -------------------------------------
    @staticmethod
    def _dc_alias_line(sk: str, lhs: str):
        """If `sk` is the objB alias for lhs -- `objB = lhs;` or the typed
        `T objB = lhs;` the current emitter renders -- return objB, else None."""
        m = re.match(r'^(?:[\w.<>,\[\] ]+ )?(\w+) = %s;$' % re.escape(lhs), sk)
        if m and m.group(1) != lhs:
            return m.group(1)
        return None

    def _dc_match_brace(self, out: List[str], q: int) -> int:
        """Index of the `}` matching the `{` at q, else -1."""
        depth = 1
        k = q + 1
        while k < len(out):
            s = out[k].strip()
            depth += s.count('{') - s.count('}')
            if depth <= 0:
                return k
            k += 1
        return -1

    @staticmethod
    def _dc_head_line(s: str, lhs: str) -> bool:
        for rx in _DataflowMixin._DC_HEAD_RX:
            m = rx.match(s)
            if m and m.group(1) == lhs:
                return True
        return False

    @staticmethod
    def _dc_prehead_tol(sk: str, lhs: str) -> bool:
        """A tolerated pre-head statement: a single ordinary `...;` line that
        does NOT assign `lhs`, is not control flow, and carries no brace. The
        objB alias copy is handled separately. Such lines are left in place;
        they never read `cache` and (being assignments to other locals) do not
        change the delegate identity."""
        if not sk.endswith(';'):
            return False
        if any(ch in sk for ch in '{}'):
            return False
        head = sk.split(None, 1)[0]
        if head in ('return', 'goto', 'if', 'while', 'for', 'foreach', 'switch',
                    'break', 'continue', 'throw', 'else', 'do', 'using', 'lock'):
            return False
        # must not assign lhs:  `... <lhs> = ` at statement head
        if re.match(r'^(?:[\w.<>,\[\] ]+ )?%s = ' % re.escape(lhs), sk):
            return False
        return True

    def _dc_normalize_arm(self, arm_lines: List[str]) -> List[str]:
        """Reduce one card-barrier arm to its surviving "real" statements.

        Every leading typed temporary whose RHS is a proven pure value/load is
        inlined into its single later use and dropped; a fresh temp (`T x = <call>;`)
        whose only other occurrence is a `dst = x;` is dropped and that copy is
        rewritten to `dst = <call>;` (the SAME call text both arms re-load). Call
        temps used elsewhere or side-effecting statements are kept untouched."""
        work = [l.strip() for l in arm_lines if l.strip()]
        changed = True
        guard = 0
        while changed and guard < 200:
            guard += 1
            changed = False
            # only declared temporaries in THIS arm are candidates; a bare
            # `x = ...;` store targets an outer variable the fold needs to keep,
            # so it must never be collapsed.
            declared = set()
            for w in work:
                mm = self._DC_LDECL_RX.match(w)
                if mm and mm.group(1) and mm.group(1).strip():
                    declared.add(mm.group(2))
            for j, line in enumerate(work):
                if self._DC_SPIN_RX.match(line):
                    # the class-init spin is always an empty `{ }` body; drop it
                    # together with its brace pair so the arms stay comparable.
                    del work[j]
                    if j < len(work) and work[j] == '{' \
                            and j + 1 < len(work) and work[j + 1] == '}':
                        del work[j:j + 2]
                    changed = True
                    break
                m = self._DC_LDECL_RX.match(line)
                if not m or not (m.group(1) and m.group(1).strip()):
                    continue
                tok = m.group(2)
                rhs = m.group(3).strip()
                rx = self._dc_tokens(tok)
                hits = [x for x in range(len(work)) if rx.search(work[x]) and x != j]
                pure = bool(self._DC_INLINE_RX.match(rhs)
                            or self._DC_PURE_RX.match(rhs))
                # (a) pure value/load temp: inline its RHS into the single use.
                # The inline is only sound when nothing between the definition
                # and that use could change what the RHS denotes -- otherwise
                # two arms that read a field at different times would normalize
                # to the same text and the barrier would be judged "equivalent"
                # and dropped, silently changing which value the program reads.
                # (Adversarial review, 2026-11-13.)
                if pure and len(hits) == 1:
                    if self._dc_intervening_hazard(work, j, hits[0], rhs):
                        continue
                    work[hits[0]] = rx.sub(lambda mm: rhs, work[hits[0]])
                    work.pop(j)
                    changed = True
                    break
                if pure and not hits:
                    work.pop(j)
                    changed = True
                    break
                # (b) fresh temp forwarding into exactly one `dst = tok;`
                if len(hits) == 1:
                    hm = re.match(r'^(\w+) = %s;$' % re.escape(tok), work[hits[0]])
                    if hm and hm.group(1) != tok and hm.group(1) not in declared:
                        work[hits[0]] = '%s = %s;' % (hm.group(1), rhs)
                        work.pop(j)
                        changed = True
                        break
        return work

    def _dc_barrier_consume(self, inner, idx, prehead, new_tok, lhs, objB):
        """If inner[idx] heads an equivalent `if (data_X == 0){A}else{B}` card
        barrier, consume it iff BOTH arms reduce to the same SET of assignments
        and every such assignment is already established by the kept pre-head
        lines (or is `objB = lhs`). Return the index just past the barrier, else
        None (decline)."""
        s = inner[idx]
        if not self._DC_BARRIER_RX.match(s):
            return None
        if idx + 1 >= len(inner) or inner[idx + 1] != '{':
            return None
        depth = 1
        j = idx + 2
        while j < len(inner):
            if inner[j] == '{':
                depth += 1
            elif inner[j].startswith('}'):
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j >= len(inner):
            return None
        close_a = j
        arm_a = inner[idx + 2:close_a]
        if close_a + 2 >= len(inner) or inner[close_a + 1] != 'else' \
                or inner[close_a + 2] != '{':
            return None
        depth = 1
        j = close_a + 3
        while j < len(inner):
            if inner[j] == '{':
                depth += 1
            elif inner[j].startswith('}'):
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j >= len(inner):
            return None
        close_b = j
        arm_b = inner[close_a + 3:close_b]
        na = self._dc_normalize_arm(arm_a)
        nb = self._dc_normalize_arm(arm_b)
        if not na or sorted(na) != sorted(nb):
            return None
        # The two arms are textually equivalent after normalization.  That alone
        # does NOT license deleting the barrier: an arm may contain a real
        # INVOCATION (`obj21 = obj12.Find(obj11);`, or a bare `state.Advance();`)
        # whose execution must survive.  Two forms, in this order:
        #
        #   (a) COLLAPSE: every arm statement is a call-free store that the
        #       pre-head region already established -> the whole barrier goes.
        #   (b) KEEP-ONE-ARM: otherwise, if no arm statement can have an effect
        #       the other arm's absence would lose -- i.e. both arms are the
        #       same statements in the same order -- emit ONE copy of the arm
        #       and drop the `if (data_X == 0) / else` shell.  The barrier's
        #       condition is a GC card-table flag that never selects managed
        #       behaviour, so one arm is exactly what the source had; but the
        #       invocation is still performed, so nothing is deleted.
        #
        # Anything else declines and keeps today's text.
        # (Adversarial review, 2026-11-13: form (a) used to accept ANY pre-head
        # statement as "already established", so a repeated call counted as
        # redundant and one invocation was silently dropped.)
        #
        # The PRE-head region is permissive on purpose: it is only the
        # justification, and nothing there is deleted.  But a key must still
        # HOLD at the barrier -- merely appearing somewhere earlier is not
        # enough (adversarial review round 2: `z = 5; Mutate();` established
        # the key `z = 5;`, then Mutate() rewrote the target, so deleting the
        # barrier's re-establishing store lost it).
        #
        # The split is by what the assignment targets:
        #   * a DECLARATION (`T x = ...;`) introduces a local that no plain
        #     call can rebind -- UNLESS its address escapes, because `ref`/
        #     `out`/`&x` lets the callee write it.  So the key survives the
        #     rest of the region only when the name is never address-taken
        #     there (adversarial review round 4: the unqualified form of this
        #     rule was semantically wrong, latent only because the emitter
        #     never produces an arm that re-establishes a spill whose address
        #     a pre-head line took -- 0 hits in 48,000 instrumented methods);
        #   * a BARE `z = ...;` writes a field or an outer variable, which an
        #     intervening call or a later same-root store may change -- such a
        #     key is only counted when nothing after it can invalidate it.
        redundant = set()
        for t, pl in enumerate(prehead):
            dm2 = self._DC_LDECL_RX.match(pl.strip())
            is_decl = bool(dm2 and dm2.group(1) and dm2.group(1).strip())
            key = self._dc_assign_key(pl)
            if is_decl:
                if self._dc_addr_taken(dm2.group(2), prehead):
                    continue
                redundant.add(key)
                continue
            root = self._dc_root(self._dc_store_lhs(pl) or '')
            stale = False
            for u in range(t + 1, len(prehead)):
                later = prehead[u]
                if self._impure(later):
                    stale = True
                    break
                lroot = self._dc_root(self._dc_store_lhs(later) or '')
                if root is not None and lroot == root:
                    stale = True
                    break
            if not stale:
                redundant.add(key)
        if objB:
            redundant.add('%s = %s;' % (objB, lhs))
        # `lhs = newtok` is the fold's own result (`lhs = CACHE ?? ...`); after
        # the newtok->lhs map it reads `lhs = lhs`, a no-op, so accept it too.
        redundant.add('%s = %s;' % (lhs, lhs))
        newrx = self._dc_tokens(new_tok)
        collapse = True
        for stmt in na:
            norm = self._dc_pure_store(newrx.sub(lambda mm: lhs, stmt))
            if norm is None or norm not in redundant:
                collapse = False
                break
        if collapse:
            return close_b + 1, []
        # (b) KEEP-ONE-ARM was attempted and REVERTED: splicing a normalized arm
        # into the enclosing block reintroduced references to tokens that only
        # existed inside the (now removed) barrier scope -- measured on
        # AbilityEffect_ContemptSight.OnRefreshState (mi 35376), where the
        # spliced `predicate2 = obj24;` named a token declared only inside the
        # arm that was dropped, producing an UNDECLARED `obj24` in the output.
        # A text pass cannot prove that a spliced statement's every token is
        # still in scope, so the honest answer is to decline and keep the
        # barrier.  (Adversarial review + captain measurement, 2026-11-13.)
        return None

    def _dc_addr_taken(self, name, lines):
        """True when `name` is passed by `ref`/`out` or has its address taken.

        A local whose address escapes can be written by any callee, so its
        value is not preserved across a call and a pre-head assignment to it
        does not establish anything at the barrier.
        """
        n = re.escape(name)
        rx = re.compile(r'\b(?:ref|out)\s+%s\b|&\s*%s\b' % (n, n))
        return any(rx.search(l) for l in lines)

    def _dc_assign_key(self, s: str) -> str:
        """Canonical `lhs = rhs;` text with any leading type prefix dropped, so
        a kept `T x = e;` matches an arm's bare `x = e;`."""
        m = self._DC_LDECL_RX.match(s.strip())
        if m:
            return '%s = %s;' % (m.group(2), m.group(3).strip())
        return s.strip()

    def _dc_pure_store(self, s):
        """The canonical `lhs = rhs;` key of a CALL-FREE store, else None.

        This is the only shape a card-barrier arm may contribute as "already
        established by the pre-head region".  A bare call statement
        (`state.Advance();`) is not a store at all, and an assignment whose RHS
        invokes something (`dst = Next();`) re-executes that call when the
        barrier is dropped -- both must decline, or dissolving the barrier
        deletes a real invocation.  (Adversarial review, 2026-11-13.)
        """
        m = self._DC_LDECL_RX.match(s.strip())
        if m is None:
            return None
        rhs = m.group(3).strip()
        if '(' in rhs:
            return None
        return '%s = %s;' % (m.group(2), rhs)

    @staticmethod
    def _dc_store_lhs(s):
        """The assignment target path of a statement, or None.

        A leading type prefix is dropped by taking the last space-separated
        token before ` = `, so `List<X> l2 = ...` yields `l2` while
        `state.x = ...` yields `state.x`.
        """
        i = s.find(' = ')
        if i < 0:
            return None
        parts = s[:i].strip().split()
        return parts[-1] if parts else None

    @staticmethod
    def _dc_root(path):
        m = _RX_1.match(path)
        return m.group(0) if m else None

    def _dc_intervening_hazard(self, work, lo, hi, rhs):
        """True when a statement strictly between `lo` and `hi` could change
        what `rhs` denotes, so inlining `rhs` from `lo` to `hi` is unsound.

        A call has unknown effects on anything it can reach, and a store whose
        target path starts at `rhs`'s root rewrites part of the path.  Either
        one declines the inline; this is what stops the fold from fabricating
        two "equal" arms that actually read a field at different times.
        """
        root = self._dc_root(rhs)
        if root is None:
            return True
        for k in range(lo + 1, hi):
            s = work[k]
            if '(' in s:
                return True
            lhs = self._dc_store_lhs(s)
            if lhs is not None and (lhs == root
                                    or lhs.startswith(root + '.')
                                    or lhs.startswith(root + '[')):
                return True
        return False

    def _dc_parse_delegate_arm(self, inner, lhs, cache, objB, out, prehead):
        """Parse the delegate-cache arm -> (new_tok, new_ty, extra, hoist) or None."""
        idx = 0
        # (0) optional degenerate cctor artifact
        if idx < len(inner) and inner[idx].startswith('if (') \
                and '.initialized' in inner[idx]:
            m4 = _RX_7.match(inner[idx])
            if not m4 or m4.group(2) not in ('0', lhs):
                return None
            if idx + 1 >= len(inner) or inner[idx + 1] != '{':
                return None
            depth = 1
            j = idx + 2
            while j < len(inner):
                if inner[j] == '{':
                    depth += 1
                elif inner[j].startswith('}'):
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= len(inner):
                return None
            body = inner[idx + 2:j]
            for bl in body:
                bm = self._DC_LDECL_RX.match(bl)
                brhs = bm.group(3).strip() if bm else ''
                if not bm or not self._DC_NEW_RX.match(bl) \
                        or self._dc_split_args(
                            self._DC_NEW_RX.match(bl).group(4)) != []:
                    return None
                # the cctor artifact's `new` object is dead (single occurrence)
                if self._dc_tok_count(out, bm.group(2)) != 1:
                    return None
            idx = j + 1
        # (1) leading pure single-use spills (hoisted above the folded line)
        hoist = []
        kept_stmts = []   # arm statements a kept (not collapsed) barrier contributes
        lead = []
        while idx < len(inner):
            lm = self._DC_LDECL_RX.match(inner[idx])
            if not lm or not (lm.group(1) and lm.group(1).strip()):
                break
            tok = lm.group(2)
            rhs = lm.group(3).strip()
            if tok == lhs or not self._DC_INLINE_RX.match(rhs):
                break
            if self._DC_NEW_RX.match(inner[idx]):
                break
            lead.append((tok, rhs, inner[idx]))
            idx += 1
        # (2) the allocation
        if idx >= len(inner):
            return None
        nm = self._DC_NEW_RX.match(inner[idx])
        if not nm:
            return None
        new_tok = nm.group(2)
        new_ty = nm.group(3)
        argtext = nm.group(4)
        idx += 1
        if argtext.strip():
            extra = self._dc_split_args(argtext)
            if not extra or not self._DC_BTARGET_RX.search(' '.join(extra)):
                return None
        else:
            # old shared-ctor mode: `d = sub_...(newtok, a1, a2);`
            if idx >= len(inner):
                return None
            cmm = self._DC_CTOR_RX.match(self._dc_strip_cmts(inner[idx]))
            if not cmm:
                return None
            args = self._dc_split_args(cmm.group(4))
            if not args or args[0] != new_tok:
                return None
            extra = args[1:]
            idx += 1
        # (3) the cache store
        if idx >= len(inner):
            return None
        sm = _RX_2.match(inner[idx])
        if not sm or sm.group(1) != cache or sm.group(2) != new_tok:
            return None
        idx += 1
        # (4) trailing: equivalent card barrier / objB phi copy / dead spills
        while idx < len(inner):
            s3 = inner[idx]
            if objB and s3 == '%s = %s;' % (objB, new_tok):
                idx += 1
                continue
            jj = self._dc_barrier_consume(inner, idx, prehead, new_tok, lhs, objB)
            if jj is not None:
                idx = jj[0]
                continue
            lm = self._DC_LDECL_RX.match(s3)
            if lm and lm.group(1) and lm.group(1).strip() and lm.group(2) != lhs:
                spill = lm.group(2)
                rhs = lm.group(3).strip()
                if self._dc_tok_count(out, spill) == 1 \
                        and self._DC_INLINE_RX.match(rhs):
                    idx += 1
                    continue
            return None
        # (5) leading pure temps: inline each into `extra` (single use inside the
        #     arm; its RHS re-materialises in the `new` call), dropping the line.
        joined = ' '.join(extra)
        for tok, rhs, line in lead:
            if not self._dc_tokens(tok).search(joined):
                continue
            # the temp appears exactly twice in the arm: its decl and this use.
            if self._dc_tok_count(inner, tok) != 2:
                return None
            joined, nsub = self._dc_tokens(tok).subn(lambda mm: rhs, joined)
            if nsub != 1:
                return None
        if lead:
            extra = self._dc_split_args(joined)
            if not extra:
                return None
        return new_tok, new_ty, extra, hoist, kept_stmts


    def _drop_dead_lastdef(self, lines: List[str]) -> List[str]:
        """fix 55 (batch 48): drop a local's LAST definition when no
        backward flow can carry it to an earlier read.

        `_drop_dead_locals` above is occurrence-based and flow-
        insensitive -- a single mention anywhere, including only BEFORE
        the store, marks the token live and protects every definition of
        it. That is 78.5% of the 19,720 no-later-read pure copies at
        b47_out1 (work/census_b48_noread.py); `_copy_prop`'s backward
        sweep refuses another 55% for sitting above any later `goto`,
        and 16.3% are minted by the LATE `_hoist_shared_tails` after
        both sweeps have already run.

        Soundness: a store whose destination has no occurrence at any
        later line can only be observed by reaching an EARLIER line that
        reads it, and that needs backward flow. So the drop is refused
        when the line is inside a loop frame, inside the span of a
        backward `goto` (label at k, goto at j>=k protects [k, j] --
        a goto-formed loop is a loop), or when the destination is ever
        address-taken (a callee holds the pointer; nothing in the
        statement text tracks what it does with it). Right sides stay
        bare tokens and literals so no exception-raising load is ever
        dropped with the store.

        Iterated to a fixpoint: dropping one last-def can make the
        definition above it a last-def in turn."""
        # early-out: the measured yield is 405 lines tree-wide, so the
        # per-method cost must be near zero. One cheap match per line
        # (no scrubbing, no occurrence map) rules out the large
        # majority of methods, which carry no candidate at all.
        for st in lines:
            m0 = self._LDEF_RX.match(st.strip())
            if m0 and self._LD_RHS_RX.match(m0.group(2).strip()):
                break
        else:
            return lines
        for _ in range(6):
            n = len(lines)
            clean = [self._CMT_RX.sub('', _LIT_RX.sub('""', s.strip()))
                     for s in lines]
            # loop frames, by brace level
            in_loop = [False] * n
            frames = []
            last_ctrl = ''
            for i, s in enumerate(clean):
                in_loop[i] = any(frames)
                if s == '{':
                    frames.append(bool(self._LD_LOOP_RX.match(last_ctrl)))
                    in_loop[i] = any(frames)
                elif s.startswith('}'):
                    if frames:
                        frames.pop()
                last_ctrl = s
            # backward-goto spans: `goto L` at j with L defined at k<=j
            label_at = {}
            for i, s in enumerate(clean):
                m = self._LD_LBL_RX.match(s)
                if m:
                    label_at.setdefault(m.group(1), i)
            back = [False] * n
            for j, s in enumerate(clean):
                for g in self._LD_GOTO_RX.finditer(s):
                    k = label_at.get(g.group(1))
                    if k is not None and k <= j:
                        for x in range(k, j + 1):
                            back[x] = True
            escaped = set()
            for s in clean:
                escaped.update(m.group(1) for m in self._LD_ESC_RX.finditer(s))
            # occurrences of each local, by line
            occ = {}
            for i, s in enumerate(clean):
                for tok in set(self._LOC_RX.findall(s)):
                    occ.setdefault(tok, []).append(i)
            drop = set()
            for i, s in enumerate(clean):
                if in_loop[i] or back[i]:
                    continue
                m = self._LDEF_RX.match(s)
                if not m or not self._LD_RHS_RX.match(m.group(2).strip()):
                    continue
                dst = m.group(1)
                if dst in escaped or dst == m.group(2).strip():
                    continue
                if any(j > i and j not in drop for j in occ.get(dst, ())):
                    continue
                drop.add(i)
            if not drop:
                return lines
            lines = [st for i, st in enumerate(lines) if i not in drop]
        return lines

    _DU_KEYWORDS = frozenset((
        'var', 'ref', 'in', 'out', 'scoped', 'readonly', 'const',
        'fixed', 'volatile', 'else', 'if', 'for', 'foreach', 'while',
        'do', 'switch', 'using', 'lock', 'try', 'return', 'throw',
        'goto', 'case', 'default', 'new'))

    def _dead_unknown_head(self, l1, l2):
        """Fold an adjacent dead `unknown` store, or None.

        Returns ('drop',) to delete the first line, ('strip', text)
        to replace it with a bare declaration, or None to keep both.
        Ground truth: LagCompensationUtils 63027
        (`vector32 = unknown;` + `vector32 = 0;`, ~16 twins) and
        GraphCollision 105032 (pointer-slot twin). An adjacent
        overwrite with no line between is unconditionally sequenced,
        so the first store is dead iff its right side is
        side-effect-free (bare `unknown` always is) and the second
        right side never reads the destination. Labels, `==`, calls
        in the destination, and `var`/`ref`/keyword declarations
        all decline; fields were never evidenced, so only bare,
        index/slot, and plain-typed locals qualify. Never raises.
        """
        try:
            return self._dead_unknown_head_inner(l1, l2)
        except Exception:
            return None

    def _dead_unknown_head_inner(self, l1, l2):
        m1 = _RX_3.match(l1)
        if m1 is None:
            return None
        ind, lhs, rhs = m1.group(1), m1.group(2).strip(), m1.group(3).strip()
        if rhs != 'unknown' or ':' in lhs:
            return None
        if _RX_8.search(lhs) or _RX_9.search(lhs):
            return None
        if _RX_4.fullmatch(lhs):
            mode, key, head = 'drop', lhs, None
        elif lhs.endswith(']') and '[' in lhs:
            mode, key, head = 'drop', lhs, None
        else:
            dm = _RX_12.match(lhs)
            if dm is None:
                return None
            if not dm.group(1).strip() or dm.group(1).strip().split()[0] in self._DU_KEYWORDS:
                return None
            mode, key = 'strip', dm.group(2)
            head = ind + dm.group(1).strip() + ' ' + dm.group(2) + ';'
        m2 = _RX_3.match(l2)
        if m2 is None:
            return None
        lhs2, rhs2 = m2.group(2).strip(), m2.group(3).strip()
        if mode == 'strip':
            if lhs2 != key:
                return None
        elif lhs2 != key:
            return None
        toks_lhs = set(_RX_4.findall(lhs))
        toks_rhs = set(_RX_4.findall(rhs2))
        if toks_lhs & toks_rhs:
            return None
        if mode == 'drop':
            return ('drop',)
        return ('strip', head)

    def _drop_dead_unknown_store(self, lines: List[str]) -> List[str]:
        """Drop `LHS = unknown;` overwritten by the next statement.

        Runs on rendered lines just before `_semantic_local_names`,
        after every restructuring pass, so the adjacency it sees is
        final; the flow-insensitive `_drop_dead_locals` cannot drop
        these (the destination is read later), and this pass cannot
        disturb it (one deleted pure line, zero uses between).
        """
        out = []
        i, n = 0, len(lines)
        while i < n:
            if i + 1 < n:
                r = self._dead_unknown_head(lines[i], lines[i + 1])
                if r is not None:
                    if r[0] == 'strip':
                        out.append(r[1])
                    i += 1
                    continue
            out.append(lines[i])
            i += 1
        return out

    # ------------------------------------------------------------------
    _CP_REFOUT_RX = re.compile(
        r'(?:(?:\b(?:ref|out))\s+|&)(obj\d+|num\d+|flag\d+|real\d+|v\d+|t\d+)')
    _CP_KILLDEF_RX = re.compile(
        r'(?<![\w.])(obj\d+|num\d+|flag\d+|real\d+|v\d+|t\d+)'
        r'\s*(?:(?:\+\+|--)|(?:\+=|-=|\*=|/=|%=|&=|\|=|\^=|<<=|>>=)|=(?![=]))')
    _CP_BARE_RX = re.compile(r'^(?:obj\d+|num\d+|flag\d+|real\d+|v\d+|t\d+|this)$')
    _CP_CTRL_RX = re.compile(r'^(while|for|foreach|do|if|else|switch|using|lock|try)\b')
    _CP_BREAK_RX = re.compile(r'^(?:return\b|throw\b|goto\b|break;|continue;)')

    def _cp_subst(self, s, active, skip_spans):
        if not active:
            return s
        cspans = [m.span() for m in self._CMT_RX.finditer(s)]
        out = []
        last = 0
        for m in self._LOC_RX.finditer(s):
            rep = active.get(m.group(1))
            if rep is None:
                continue
            i = m.start()
            if _in_string(s, i) or any(a <= i < b for a, b in cspans) \
                    or any(a <= i < b for a, b in skip_spans):
                continue
            # `&tok`/`ref tok`/`out tok` bind the SLOT, not the value --
            # never substitute there (and the kill scan rebinds them)
            if i > 0 and s[i - 1] == '&':
                continue
            if _RX_10.search(s[:i]):
                continue
            out.append(s[last:i])
            out.append(rep)
            last = m.end()
        if not out:
            return s
        out.append(s[last:])
        return ''.join(out)

    _CP_DECL_RX = re.compile(r'^\s*(?!return\b)([A-Za-z_@][^=;(){}]*?)\s+'
                             r'(obj\d+|num\d+|flag\d+|real\d+|t\d+)\s*=(?![=])')
    _CP_OBJECT_TYPES = frozenset(('object', 'System.Object'))

    def _copy_prop(self, lines: List[str]) -> List[str]:
        """Forward substitution for pure local-to-local copies (todo SS3
        #3: 171k `objN = objM;` + 2.1k `objN = this;` lines), then a
        backward last-def-dead sweep. A copy's uses are rewritten to the
        source while it provably still holds the same value: any
        redefinition of either side, a `ref`/`out`/`&` of it, a label /
        catch / finally join, a flow-break line, or the closing `}` of
        the level that recorded it ends the substitution (conservative
        -- correctness never depends on dominance here, only on
        straight-line textual order). The sweep then drops pure
        assignments no later line reads (loop-keyword frames and any
        later `goto` block the drop: a back edge can re-read the value
        on the next iteration even when no text-later read exists)."""
        LOC = self._LOC_RX
        out = []
        active = {}
        decl_ty = {}
        for _st in lines:
            _m = self._CP_DECL_RX.match(_st.strip())
            if _m and _m.group(2) not in decl_ty:
                decl_ty[_m.group(2)] = _m.group(1).strip()
        frames = []          # per brace level: [keys added there, is_loop]
        in_loop = []         # per emitted line: inside any loop frame
        last_ctrl = ''
        for st in lines:
            ind = st[:len(st) - len(st.lstrip())]
            s = st.strip()
            if not s:
                out.append(st)
                in_loop.append(any(f[1] for f in frames))
                continue
            if s == '{':
                frames.append([[], last_ctrl in ('while', 'for', 'foreach', 'do')])
                out.append(st)
                in_loop.append(any(f[1] for f in frames))
                last_ctrl = ''
                continue
            if s == '}':
                if frames:
                    for k in frames.pop()[0]:
                        active.pop(k, None)
                out.append(st)
                in_loop.append(any(f[1] for f in frames))
                last_ctrl = ''
                continue
            if (s.endswith(':') and (_RX_15.match(s)
                                     or s.startswith(LBL) or s.startswith('case ')
                                     or s == 'default:')) \
                    or s.startswith(('catch', 'finally')):
                active.clear()
                out.append(st)
                in_loop.append(any(f[1] for f in frames))
                last_ctrl = ''
                continue
            cspans = [m.span() for m in self._CMT_RX.finditer(s)]
            kill_spans = []
            kills = []
            for m in self._CP_KILLDEF_RX.finditer(s):
                if _in_string(s, m.start()) \
                        or any(a <= m.start(1) < b for a, b in cspans):
                    continue
                kills.append(m.group(1))
                kill_spans.append(m.span(1))
            for m in self._CP_REFOUT_RX.finditer(s):
                if _in_string(s, m.start()):
                    continue
                kills.append(m.group(1))
                kill_spans.append(m.span(1))
            s2 = self._cp_subst(s, active, kill_spans)
            for tok in kills:
                active.pop(tok, None)
                for k in [k for k, v in active.items() if v == tok]:
                    del active[k]
            m = self._LDEF_RX.match(s)
            if m and self._CP_BARE_RX.match(m.group(2)) \
                    and m.group(1) != m.group(2):
                src = active.get(m.group(2), m.group(2))
                dt = decl_ty.get(m.group(1))
                st = decl_ty.get(src)
                if dt is None or st is None \
                        or dt in self._CP_OBJECT_TYPES \
                        or st in self._CP_OBJECT_TYPES or dt == st:
                    active[m.group(1)] = src
                # else: declared concrete types disagree (a struct home
                # copied over a typed temp, or vice versa) -- the copy is
                # not value-preserving, so it never registers; both sides
                # keep their own proved spellings.
                if frames:
                    frames[-1][0].append(m.group(1))
            if self._CP_BREAK_RX.match(s2):
                active.clear()
            mc = self._CP_CTRL_RX.match(s)
            last_ctrl = mc.group(1) if mc else ''
            out.append(ind + s2)
            in_loop.append(any(f[1] for f in frames))
        # ---- backward last-def-dead sweep ----------------------------
        for _ in range(4):
            n = len(out)
            reads_after = Counter()
            goto_after = False
            drop = [False] * n
            for i in range(n - 1, -1, -1):
                s = out[i].strip()
                if not drop[i] and s:
                    m = self._LDEF_RX.match(s)
                    if m and not in_loop[i] and not goto_after \
                            and reads_after.get(m.group(1), 0) == 0 \
                            and 'goto' not in m.group(2) \
                            and not (self._impure(m.group(2))
                                     and not self._PURE_LOAD_RX.match(m.group(2))):
                        drop[i] = True
                if not drop[i] and s:
                    sm = self._LDEF_RX.match(s)
                    body = s[sm.end(1):] if sm else s
                    body = self._CMT_RX.sub('', _LIT_RX.sub('""', body))
                    for t in LOC.findall(body):
                        reads_after[t] += 1
                    if _RX_13.search(s):
                        goto_after = True
            if not any(drop):
                break
            out = [st for i, st in enumerate(out) if not drop[i]]
            in_loop = [fl for i, fl in enumerate(in_loop) if not drop[i]]
        return out


    _SELFCOPY_RX = re.compile(
        r'^((?:obj\d+|num\d+|flag\d+|real\d+|v\d+|t\d+)) = \1;'
        r'(?:\s*/\*.*\*/)?$')

    def _selfcopy_drop(self, lines: List[str]) -> List[str]:
        """fix 49 (todo lead #1): bare `X = X;` self-copies drop
        unconditionally. The lifter mints them as loop-phi copies
        (first statements of a for body); _copy_prop never registers
        them (its dst != src guard) and its backward dead sweep
        refuses in-loop drops, so they survived to output (103 AC
        lines at b40_out2). Assigning a local its own current value
        is a no-op whatever surrounds it -- loop-carried,
        address-taken, in an arm: the slot already holds exactly
        the value being written. Only whole bare-token statements
        match; `X += X`, `X = X + 1`, member self-assigns and decl
        lines are not the shape."""
        out = []
        for st in lines:
            if self._SELFCOPY_RX.match(st.strip()):
                continue
            out.append(st)
        return out

    # ------------------------------------------------------------------
    _SINGLETON_DECL_RX = re.compile(
        r'^(?:(?:var|[A-Za-z_][\w.<>]*(?:\[\])?) )?(obj\d+|t\d+) = typeof\(([\w.]+)\)\.Instance;$')
    _CSE_CTRL_RX = re.compile(
        r'^(?:if\s*\(|else\b|while\s*\(|for\s*\(|foreach\s*\(|switch\s*\(|'
        r'case\b|default:|try\b|catch\b|finally\b|do\b|return\b|break;|continue;|goto\b)')

    _SJS_TYOF_TEMP_RX = re.compile(
        r'^(?:(?:var|[A-Za-z_][\w.<>]*(?:\[\])?) )?(obj\d+|t\d+) = typeof\(([\w.]+)\);$')
    _SJS_HAZ_RX = re.compile(
        r'typeof\(([\w.]+)\)(?:\.[\w.]+)*\s*'
        r'(?:=[^=>]|[-+*/%&|^]=|<<=|>>=|\+\+|--)')
    _SJS_SFBLOB_RX = re.compile(r'typeof\(([\w.]+)\)\.__static_fields')
    _SJS_INST_STORE_RX = re.compile(
        r'((?:typeof\([\w.]+\))|[\w.\[\]]+)\s*\.Instance\s*'
        r'(?:=[^=>]|[-+*/%&|^]=|<<=|>>=|\+\+|--)')
    _SJS_ASSIGN_RX = re.compile(
        r'([A-Za-z_]\w*)\s*(?:(?:[-+*/%&|^]|<<|>>)?=(?![=>])|\+\+|--)')
    _SJS_BYREF_RX = re.compile(r'(?:&|\bref\b|\bout\b)\s*([A-Za-z_]\w*)')
    _SJS_STRLIT_SPLIT = re.compile(r'("(?:[^"\\]|\\.)*")')

    def _singleton_cse(self, lines: List[str]) -> List[str]:
        """fix 46 (todo lead #1): ONE `typeof(X).Instance` fetch per type
        per method. The load itself is pure (the Unity singleton pattern
        compiles to a plain static-slot read), but the lifter
        re-materializes it into a fresh temp after every call that
        clobbers the register holding it -- 1,175 redundant fetches in
        Assembly-CSharp at b38, three inside five statements in
        InventoryManager.PickupNewObj. The first fetch decl hoists to
        the method head (a pure load evaluated early is invisible),
        later fetch decls drop and alias to it, and INLINE spellings
        rewrite to the canon token -- `(typeof(T).Instance).member`,
        bare `objK = typeof(T).Instance;` assignment sites, and the
        `Type objK = typeof(T); objK.Instance` temp path included.

        Calls between fetches no longer reset the cache: that is the
        documented, accepted trade (a called method could in principle
        reassign the static mid-method; these singletons are set once
        in Awake, and one temp per method is what the source read).
        What still disqualifies, conservatively: any store to the
        type's statics in this method (`*typeof(T).Instance = v`,
        `typeof(T).field = v`), an unresolved `typeof(T).
        __static_fields` mention, a store to `.Instance` through a
        receiver whose type is unprovable from text (disqualifies
        every type -- the receiver could be any of them), and any
        fetch token that is reassigned or taken byref anywhere (its
        value is not the fetch everywhere, so aliasing it would merge
        two values). Mint: a type whose only fetches are inline
        spellings gets a fresh `var objN = typeof(T).Instance;` head
        decl. Unit mirror: work/cse_test.py."""
        def mask(s):
            # even parts are code, odd parts are string literals
            return ''.join(p if k % 2 == 0 else ''
                           for k, p in enumerate(self._SJS_STRLIT_SPLIT.split(s)))

        stripped = [st.strip() for st in lines]
        assigns = {}
        byref = set()
        for s in stripped:
            ms = mask(s)
            for mm in self._SJS_ASSIGN_RX.finditer(ms):
                assigns[mm.group(1)] = assigns.get(mm.group(1), 0) + 1
            for mm in self._SJS_BYREF_RX.finditer(ms):
                byref.add(mm.group(1))
        fetch = {}          # idx -> (token, type) for EVERY decl-fetch line
        for i, s in enumerate(stripped):
            mm = self._SINGLETON_DECL_RX.match(s)
            if mm:
                fetch[i] = (mm.group(1), mm.group(2))
        tyof_temp = {}      # token -> type, single-assignment typeof temps
        for s in stripped:
            mm = self._SJS_TYOF_TEMP_RX.match(s)
            if mm and assigns.get(mm.group(1), 0) == 1 and mm.group(1) not in byref:
                tyof_temp[mm.group(1)] = mm.group(2)
        # hazards: statics stores / unresolved blobs / Instance stores
        bad = set()
        for s in stripped:
            ms = mask(s)
            for mm in self._SJS_HAZ_RX.finditer(ms):
                bad.add(mm.group(1))
            for mm in self._SJS_SFBLOB_RX.finditer(ms):
                bad.add(mm.group(1))
            for mm in self._SJS_INST_STORE_RX.finditer(ms):
                if not mm.group(1).startswith('typeof('):
                    # `.Instance = v` through an unprovable receiver:
                    # no type in this method folds
                    return lines
        # participating fetch decls (token never reassigned, never byref)
        by_ty = {}
        for i in sorted(fetch):
            tok, ty = fetch[i]
            if ty in bad or assigns.get(tok, 0) != 1 or tok in byref:
                continue
            by_ty.setdefault(ty, []).append(i)
        part = {i for v in by_ty.values() for i in v}
        skip = set(fetch) - part      # their fetch stays an independent read

        # inline spelling census per type (decl lines and skip lines
        # excluded). Candidates come from decl fetches, typeof-temps
        # AND a direct spelling pre-scan -- the mint path has no decl
        # to announce the type (46c).
        spell = 'typeof(%s).Instance'
        cand = set(list(by_ty) + list(tyof_temp.values()))
        for s in stripped:
            for mm in _RX_11.finditer(mask(s)):
                cand.add(mm.group(1))
        inline_ct = {}
        temp_of = {ty: [k for k, v in tyof_temp.items() if v == ty]
                   for ty in cand}
        for i, s in enumerate(stripped):
            if i in part or i in skip:
                continue
            ms = mask(s)
            for ty in cand:
                if ty in bad:
                    continue
                c = ms.count(spell % ty)
                for kp in temp_of.get(ty, ()):
                    c += len(re.findall(r'(?<![\w.])%s\.Instance\b' % re.escape(kp), ms))
                if c:
                    inline_ct[ty] = inline_ct.get(ty, 0) + c
        # fold decision + canon selection
        drop = set()
        alias = {}
        hoist = []          # (first_site_idx, canon_decl_text)
        canon_tok = {}
        minted = 0
        maxobj = 0
        for mm in _RX_5.finditer('\n'.join(stripped)):
            maxobj = max(maxobj, int(mm.group(1)))
        for ty in sorted(set(list(by_ty) + list(inline_ct)),
                         key=lambda t: (by_ty.get(t, [len(lines) + 1])[0],
                                        -inline_ct.get(t, 0))):
            sites = by_ty.get(ty, [])
            if len(sites) + inline_ct.get(ty, 0) < 2:
                continue
            if sites:
                ci = sites[0]
                tok = fetch[ci][0]
                text = stripped[ci]
                drop.add(ci)
                for j in sites[1:]:
                    alias[fetch[j][0]] = tok
                    drop.add(j)
            else:
                minted += 1
                tok = 'obj%d' % (maxobj + minted)
                text = 'var %s = %s;' % (tok, spell % ty)
            canon_tok[ty] = tok
            hoist.append((sites[0] if sites else len(lines) + 1, text))
        if not hoist:
            return lines
        hoist.sort(key=lambda t: t[0])
        out = [text for _, text in hoist]
        toks = '|'.join(re.escape(t) for t in canon_tok.values())
        paren_rx = re.compile(r'\((%s)\)\.' % toks)
        for i, st in enumerate(lines):
            if i in drop or i in skip:
                continue
            parts = self._SJS_STRLIT_SPLIT.split(st)
            for k in range(0, len(parts), 2):
                seg = parts[k]
                for ty, tok in canon_tok.items():
                    seg = seg.replace(spell % ty, tok)
                    for kp in temp_of.get(ty, ()):
                        seg = re.sub(r'(?<![\w.])%s\.Instance\b' % re.escape(kp),
                                     tok, seg)
                seg = self._LOC_RX.sub(
                    lambda m2: alias.get(m2.group(1), m2.group(1)), seg)
                seg = paren_rx.sub(r'\1.', seg)
                parts[k] = seg
            out.append(''.join(parts))
        return out

    _VAL_DECL_RX = re.compile(
        r'^(?:(var|[A-Za-z_][\w.<>]*(?:\[\])?) )?(obj\d+|t\d+) = (.+);$')
    _VAL_PURETYOF_RX = re.compile(r'typeof\([\w.]+\)')
    _VAL_KILL_ASSIGN_RX = re.compile(
        r'([A-Za-z_]\w*)\s*(?:(?:[-+*/%&|^]|<<|>>)?=(?![=>])|\+\+|--)')
    _VAL_KILL_BYREF_RX = re.compile(r'(?:&|\bref\b|\bout\b)\s*([A-Za-z_]\w*)')
    _VAL_STRLIT_SPLIT = re.compile(r'("(?:[^"\\]|\\.)*")')

    def _value_cse(self, lines: List[str]) -> List[str]:
        """fix 47 (todo lead #2): fold same-block decls whose RHS is the
        SAME pure-load text (`InputActionAsset objN = this.playerInput.
        actions;` x14 in InventoryManager.Update at b39 -- the lifter
        re-materializes a member read after every call). Identical RHS
        text + same type prefix -> later decls drop and alias to the
        first. Calls between decls do NOT reset (the documented
        singleton-class trade); a store to ANY identifier named in the
        cached RHS does (the load's base/index changed), as does a
        ref/out/& of one, and every brace/label/control head (block-
        local runs only). Bare-token RHS is copy_prop's domain; an RHS
        with call parens (past the pure `typeof(T)` carve-out) or a
        ternary `?` is never cached. Unit mirror: work/cse_test.py."""
        def mask(s):
            return ''.join(p if k % 2 == 0 else ''
                           for k, p in enumerate(self._VAL_STRLIT_SPLIT.split(s)))

        alias = {}
        drop = set()
        # a decl may only fold when its token is assigned exactly
        # once in the body (this line): a multi-assigned token holds
        # other values elsewhere, and renaming would merge them
        # (47c -- BurstSolverImpl.ApplyFrame's duplicated stores)
        n_assigns = {}
        for st in lines:
            ms0 = mask(st.strip())
            for mm in self._VAL_KILL_ASSIGN_RX.finditer(ms0):
                n_assigns[mm.group(1)] = n_assigns.get(mm.group(1), 0) + 1
        avail = {}       # (type_text, rhs) -> canon token
        depth_of = {}    # canon token -> brace depth at its decl
        idents = {}      # canon token -> set of identifiers in its line
        depth = 0
        for i, st in enumerate(lines):
            s = st.strip()
            if not s:
                continue
            if s == '{':
                depth += 1
                continue
            if s == '}':
                depth -= 1
                for k2 in [k2 for k2, dd in depth_of.items() if dd > depth]:
                    for kk in [kk for kk, vv in avail.items() if vv == k2]:
                        del avail[kk]
                    idents.pop(k2, None)
                    depth_of.pop(k2, None)
                continue
            # join points end every run (a jump-in can skip the canon's
            # initialization); ctrl HEADS do not -- same-block textual
            # order is init order, and arm stores still kill below
            if self._LBLDEF_RX.match(s) or 'goto ' in s \
                    or s.startswith(('case ', 'default:', 'catch', 'finally')):
                avail = {}
                idents = {}
                depth_of = {}
                continue
            ms = mask(s)
            m = self._VAL_DECL_RX.match(s)
            tok = m.group(2) if m else None
            key = None
            # fix 96: a `new` allocation mints a fresh object identity on
            # every execution -- it is never a pure load, even
            # parameterless (`new T()` slips past _IMPURE: `>` is not in
            # its lead class and `new ` breaks word-paren adjacency, and
            # `new T[n]` has no parens at all). Caching one aliases
            # distinct objects (AudioVolumeSliders.Start's two
            # UnityAction<float> listeners folded into one).
            rhs3 = m.group(3) if m else ''
            if m and '?' not in rhs3 and ('.' in rhs3 or '[' in rhs3) \
                    and not _RX_14.match(rhs3) \
                    and not self._IMPURE.search(self._VAL_PURETYOF_RX.sub('', rhs3)):
                key = (m.group(1) or '', rhs3)
            if key is not None and n_assigns.get(tok, 0) == 1:
                hit = avail.get(key)
                if hit is not None and depth_of.get(hit, -1) <= depth:
                    alias[tok] = hit
                    drop.add(i)
                    continue
            # kills: stores / byrefs touching a cached entry's identifiers,
            # from ANY depth (a crossed arm's store must still kill)
            if avail:
                kills = {mm.group(1) for mm in self._VAL_KILL_ASSIGN_RX.finditer(ms)}
                kills |= {mm.group(1) for mm in self._VAL_KILL_BYREF_RX.finditer(ms)}
                if kills:
                    for k2 in [k2 for k2, iv in idents.items() if iv & kills]:
                        for kk in [kk for kk, vv in avail.items() if vv == k2]:
                            del avail[kk]
                        idents.pop(k2, None)
                        depth_of.pop(k2, None)
            if key is not None:
                avail[key] = tok
                depth_of[tok] = depth
                idents[tok] = {mm.group(0) for mm in _RX_4.finditer(ms)}
        if not drop:
            return lines
        out = [st for i, st in enumerate(lines) if i not in drop]
        rx = re.compile(r'\b(%s)\b' % '|'.join(re.escape(t) for t in alias))
        return [rx.sub(lambda mm: alias.get(mm.group(1), mm.group(1)), st)
                for st in out]

    _SUB_DECL_TOK_RX = re.compile(r'^(num\d+|obj\d+|t\d+)$')
    _SUB_OP_RX = re.compile(r'[.\[?+\-*/%&|^><]')
    _SUB_NEW_RX = re.compile(r'(?<![\w.])new\s')
    _SUB_UNSTABLE_RX = re.compile(r'(?<![\w.])(?:flag\d+|real\d+|v\d+|s_[0-9a-fA-F]+)(?![\w])')

    def _sub_split_ternary(self, frag):
        """Split the first `cond ? a : b` at its own nesting depth, or
        None when the shape is not exactly that (nested/missing colons
        decline; `??`, `?.` and quoted text never reach here -- the caller
        filters them first). Depth is relative: real ternaries sit inside
        grouping parens (`(T) - 1`), so absolute depth-0 matching would
        miss every one. Parts may carry unbalanced parens; purity checks
        do not care, and rewrites are literal text swaps."""
        n = len(frag)
        depth = 0
        q = -1
        dq = 0
        i = 0
        while i < n:
            c = frag[i]
            if c in '([{':
                depth += 1
            elif c in ')]}':
                depth -= 1
            elif c == '?':
                q = i
                dq = depth
                break
            i += 1
        if q < 0:
            return None
        depth = dq
        for j in range(q + 1, n):
            c = frag[j]
            if c in '([{':
                depth += 1
            elif c in ')]}':
                depth -= 1
            elif c == ':' and depth == dq and frag[j + 1:j + 2] != ':':
                return (frag[:q], frag[q + 1:j], frag[j + 1:])
        return None

    def _sub_pure(self, frag):
        """True when `frag` is a reusable pure computation: the exact
        `_value_cse` purity test (`_IMPURE` over the typeof-carved text),
        plus no allocation identity (`new`), no lambdas, no quoted text,
        no `??`/`?.`, and at least one member/index/ternary/arithmetic
        operator (bare-token copies stay in `_copy_prop`'s domain). A `?`
        must split as a well-formed ternary; unstable namespaces
        (bool/float bit-temps, phi `v`-temps, stack homes) decline --
        their passes own them. All checks run on the whole fragment:
        impurity anywhere (even inside one ternary arm) declines the
        whole seed."""
        if not frag:
            return False
        if '"' in frag or "'" in frag or '=>' in frag:
            return False
        if _RX_6.search(frag):
            return False
        if self._SUB_NEW_RX.search(frag):
            return False
        if self._IMPURE.search(self._VAL_PURETYOF_RX.sub('', frag)):
            return False
        if self._SUB_UNSTABLE_RX.search(frag):
            return False
        if '?' in frag and self._sub_split_ternary(frag) is None:
            return False
        if not self._SUB_OP_RX.search(frag):
            return False
        return True

    def _sub_code_spans(self, line):
        """(start, end) code spans of `line`: string literals cut out via
        the literal split and `//` tails cut per segment, so a rewrite
        can never land inside either. Block comments are refused by the
        caller when a match would overlap one."""
        spans = []
        parts = self._VAL_STRLIT_SPLIT.split(line)
        off = 0
        for k, p in enumerate(parts):
            if k % 2 == 0:
                cut = p.find('//')
                seg = p if cut < 0 else p[:cut]
                spans.append((off, off + len(seg)))
            off += len(p)
        return spans

    def _sub_comment_spans(self, line):
        spans = []
        i = 0
        n = len(line)
        while True:
            j = line.find('/*', i)
            if j < 0:
                break
            k = line.find('*/', j + 2)
            if k < 0:
                spans.append((j, n))
                break
            spans.append((j, k + 2))
            i = k + 2
        return spans

    def _sub_replace_seg(self, seg, frag, tok):
        """First whole-token occurrence of `frag` in one code segment.
        A match extended by an identifier char on the right is a longer
        name, not this value; a match preceded by an identifier char, `.`
        or `>` is a member suffix, not this value (same discipline as
        `_bind_replace`). Member access, calls, indexing and operators
        ON the value still fold. One redundant paren layer left around
        the bare temp strips: temps are atoms, grouping proves nothing.
        Returns (new_seg, hit)."""
        j = seg.find(frag)
        if j < 0:
            return seg, False
        n = len(frag)
        before = seg[j - 1] if j > 0 else ''
        after = seg[j + n] if j + n < len(seg) else ''
        if (before and (before.isalnum() or before in '_.>$')) \
                or (after and (after.isalnum() or after == '_')):
            return seg, False
        new = seg[:j] + tok + seg[j + n:]
        pre = j - 1
        post = j + len(tok)
        # only a grouping paren may go: a call/type/index context
        # (`name(tok)`, `C<T>(tok)`, `a[i](tok)`, `sub_X/*c*/(tok)`)
        # needs its parens to stay a call, while nested grouping
        # (`f((tok))`) still folds.
        if pre >= 0 and post < len(new) and new[pre] == '(' and new[post] == ')' \
                and not (pre > 0 and (new[pre - 1].isalnum() or new[pre - 1] in '_.>]/$')):
            return new[:pre] + tok + new[post + 1:], True
        return new, True

    def _subexpr_cse(self, lines: List[str]) -> List[str]:
        """Nested pure-subexpression reuse (blocker 4: power-of-two fill).
        `_value_cse` folds only whole-RHS duplicate decls of `obj/t`
        temps and declines `?`; the lifter binds per expression object,
        so two executions of one pure text never share a temp. This pass
        closes exactly that gap for pure subexpressions: an anchor decl
        (`num`/`obj`/`t` temp, single-assigned, pure RHS) lends its token
        to later occurrences of its RHS text inside other decl RHSs
        (`num3 = num2 | num2 >> 16` instead of re-expanding `T-1`).
        Soundness mirrors the strictest existing passes: depth-scoped
        anchors (like `_value_cse`), full reset on labels/gotos/case/
        catch/finally plus return/throw/break/continue (like `_copy_prop`),
        store/byref kills from any depth, no use across loop frames or
        backward-goto spans (like `_drop_dead_lastdef`), single-assignment
        anchors never address-taken (like `_value_cse`), and the fix-58b
        invariant holds because call-shaped and `new` fragments can never
        seed (a second identical call is a second execution)."""
        for _ in range(4):
            n = len(lines)
            clean = [self._CMT_RX.sub('', _LIT_RX.sub('""', s.strip()))
                     for s in lines]
            in_loop = [False] * n
            frames = []
            last_ctrl = ''
            for i, s in enumerate(clean):
                in_loop[i] = any(frames)
                if s == '{':
                    frames.append(bool(self._LD_LOOP_RX.match(last_ctrl)))
                    in_loop[i] = any(frames)
                elif s.startswith('}'):
                    if frames:
                        frames.pop()
                last_ctrl = s
            label_at = {}
            for i, s in enumerate(clean):
                m = self._LD_LBL_RX.match(s)
                if m:
                    label_at.setdefault(m.group(1), i)
            back = [False] * n
            for j, s in enumerate(clean):
                for g in self._LD_GOTO_RX.finditer(s):
                    k = label_at.get(g.group(1))
                    if k is not None and k <= j:
                        for x in range(k, j + 1):
                            back[x] = True
            n_assigns = {}
            taken = set()
            for st in lines:
                ms = ''.join(p if k % 2 == 0 else ''
                             for k, p in enumerate(self._VAL_STRLIT_SPLIT.split(st.strip())))
                for mm in self._VAL_KILL_ASSIGN_RX.finditer(ms):
                    n_assigns[mm.group(1)] = n_assigns.get(mm.group(1), 0) + 1
                for mm in self._VAL_KILL_BYREF_RX.finditer(ms):
                    taken.add(mm.group(1))
            anchors = []
            anchor_at = {}
            depth = 0
            for i, st in enumerate(lines):
                s = st.strip()
                if s == '{':
                    depth += 1
                    continue
                if s == '}':
                    depth -= 1
                    continue
                m = self._LDEF_RX.match(s)
                if not m:
                    continue
                tok, rhs = m.group(1), m.group(2)
                if not self._SUB_DECL_TOK_RX.match(tok):
                    continue
                if n_assigns.get(tok, 0) != 1 or tok in taken:
                    continue
                if not self._sub_pure(rhs):
                    continue
                idents = {mm.group(0) for mm in _RX_4.finditer(rhs)}
                anchors.append((i, tok, rhs, idents, depth))
                anchor_at[i] = len(anchors) - 1
            if not anchors:
                return lines
            avail = []
            depth = 0
            changed = False
            for i, st in enumerate(lines):
                s = st.strip()
                if s == '{':
                    depth += 1
                    continue
                if s == '}':
                    depth -= 1
                    avail = [a for a in avail if a[4] <= depth]
                    continue
                if self._LBLDEF_RX.match(s) or 'goto ' in s \
                        or s.startswith(('case ', 'default:', 'catch', 'finally')) \
                        or self._CP_BREAK_RX.match(s):
                    avail = []
                    continue
                ms = ''.join(p if k % 2 == 0 else ''
                             for k, p in enumerate(self._VAL_STRLIT_SPLIT.split(s)))
                kills = {mm.group(1) for mm in self._VAL_KILL_ASSIGN_RX.finditer(ms)}
                kills |= {mm.group(1) for mm in self._VAL_KILL_BYREF_RX.finditer(ms)}
                if kills:
                    avail = [a for a in avail if not (a[3] & kills)]
                if i in anchor_at:
                    avail.append(anchors[anchor_at[i]])
                m = self._LDEF_RX.match(s)
                if not m or not self._SUB_DECL_TOK_RX.match(m.group(1)):
                    continue
                for a_idx, a_tok, a_frag, a_id, a_dep in sorted(
                        [a for a in avail if a[0] < i and not in_loop[a[0]]
                         and not in_loop[i] and not back[a[0]] and not back[i]],
                        key=lambda a: -len(a[2])):
                    if a_tok == m.group(1):
                        continue
                    spans = self._sub_code_spans(st)
                    cspans = self._sub_comment_spans(st)
                    done = False
                    for b, e in spans:
                        seg = st[b:e]
                        if a_frag not in seg:
                            continue
                        new_seg, hit = self._sub_replace_seg(seg, a_frag, a_tok)
                        if not hit:
                            continue
                        j = seg.find(a_frag)
                        if any(j + b < ce and j + b + len(a_frag) > cb for cb, ce in cspans):
                            continue
                        lines[i] = st[:b] + new_seg + st[e:]
                        changed = True
                        done = True
                        break
                    if done:
                        break
            if not changed:
                return lines
        return lines

    # ------------------------------------------------------------------
    _ENTER_RX = re.compile(r'^System\.Threading\.Monitor\.Enter\((.+), (&[\w.]+)\);$')
    _EXIT_RX = re.compile(r'^System\.Threading\.Monitor\.Exit\((.+)\);$')
    _LBLDEF_RX = re.compile(r'^L_[0-9a-fA-F]+:$')
    _GOTO_RX = re.compile(r'goto (L_[0-9a-fA-F]+)')
