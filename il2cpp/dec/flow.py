from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.cfg import LBL, _ELSEIF_CMP_RX, _ITF_CALL_RX, _ITF_SLOT_RX, _ITF_TYPEOF_RX, _LOOP_HDR_RX, _can_fall, _construct_arms, _falls_to, _header_idx, _hoist_point, _match_brace, _split_args
from il2cpp.expr import _recv_fold, _recv_shaped
from il2cpp.text import mask_spans
from il2cpp.names import safe_ident
from il2cpp.csharp import FA_LITERAL, FA_STATIC, field_attrs

# Inline `re.<fn>("literal", ...)` calls hoisted to compiled patterns:
# `re` caches 512 patterns, and a lift feeds it 300+ distinct literals,
# so the cache thrashed (re._compile: 17.2 s / 433 k calls / 21 k real
# compilations over 250 lifted methods). `re.sub(p, r, s, c, f)` IS
# `_compile(p, f).sub(r, s, c)`, so these are the same calls.
_RX_1 = re.compile(r'L_([0-9a-fA-F]+):')
_RX_2 = re.compile(r'\+\s*0x138\s*\+\s*(\w+)\s*;\s*$')
_RX_3 = re.compile(r'\s+')
_RX_4 = re.compile(r'^goto (L_[0-9a-f]+);$')
_RX_5 = re.compile(r'^L_([0-9a-fA-F]+):$')
_RX_6 = re.compile(r'^(?:\(bool\))?(\w+)$')
_RX_7 = re.compile(r'typeof\s*\(([^()]*)\)')
_RX_8 = re.compile(r'^L_[0-9a-f]+:$')
_RX_9 = re.compile(r'(?:return(?:\s+[^;]+)?|throw\s+[^;]+|goto\s+L_[0-9a-fA-F]+|'
            r'break|continue);')
_RX_10 = re.compile(r'^(?:\(bool\))?(.+)$')
_RX_11 = re.compile(r'goto L_([0-9a-fA-F]+);')
_RX_12 = re.compile(r'(\w+)\s*=\s*$')
_RX_13 = re.compile(r'\s*([A-Za-z_]\w*)')
_RX_14 = re.compile(r'goto (L_[0-9a-f]+);')
_RX_15 = re.compile(r'\s*(for|if|while)\b')
_RX_16 = re.compile(r'^(\s*)')

class _FlowMixin:
    def _resolve_labels(self, lines: List[str]) -> List[str]:
        """Turn provisional label markers into real labels, and drop every label
        (marker or already resolved) that nothing jumps to."""
        used = set()
        for st in lines:
            if 'goto L_' in st:
                used.update(_RX_14.findall(st))
        out = []
        for i, st in enumerate(lines):
            s = st.strip()
            lab = None
            if s.startswith(LBL) and s.endswith(':'):
                lab = s[len(LBL):-1]
            elif _RX_8.match(s):
                lab = s[:-1]
            if lab is not None:
                if lab in used:
                    out.append(lab + ':')
                continue
            out.append(st)
        return out

    def _tidy_gotos(self, lines: List[str]) -> List[str]:
        """Collapse the goto shapes that structuring leaves behind when both
        sides of a branch converge on a block that is about to be emitted."""
        def st(k):
            return lines[k].strip() if 0 <= k < len(lines) else None

        def nxt_real(k):
            while k < len(lines) and not lines[k].strip():
                k += 1
            return k

        for _round in range(8):
            drop = set()
            i = 0
            while i < len(lines):
                s = st(i)
                if not s:
                    i += 1
                    continue
                g = self._GOTO_RX.match(s)
                if g and st(nxt_real(i + 1)) == g.group(1) + ':':
                    drop.add(i)
                    i += 1
                    continue
                # if (c) { goto A; } else { goto B; }
                if s.startswith('if (') and st(i + 1) == '{' and st(i + 3) == '}' \
                        and st(i + 4) == 'else' and st(i + 5) == '{' and st(i + 7) == '}':
                    a = self._GOTO_RX.match(st(i + 2) or '')
                    b = self._GOTO_RX.match(st(i + 6) or '')
                    if a and b:
                        after = st(nxt_real(i + 8))
                        if a.group(1) == b.group(1):
                            lines[i] = 'goto %s;' % a.group(1)
                            drop.update(range(i + 1, i + 8))
                            i += 8
                            continue
                        if after == b.group(1) + ':':
                            drop.update(range(i + 4, i + 8))
                            i += 8
                            continue
                        if after == a.group(1) + ':':
                            lines[i] = 'if (!(%s))' % s[4:-1]
                            lines[i + 2] = 'goto %s;' % b.group(1)
                            drop.update(range(i + 4, i + 8))
                            i += 8
                            continue
                # if (c) { goto L; } directly in front of L:
                if s.startswith('if (') and st(i + 1) == '{' and st(i + 3) == '}':
                    a = self._GOTO_RX.match(st(i + 2) or '')
                    if a and not self._IMPURE.search(s[4:-1]) \
                            and st(nxt_real(i + 4)) == a.group(1) + ':':
                        drop.update(range(i, i + 4))
                        i += 4
                        continue
                # else { goto L; } directly in front of L:
                if s == 'else' and st(i + 1) == '{' and st(i + 3) == '}':
                    a = self._GOTO_RX.match(st(i + 2) or '')
                    if a and st(nxt_real(i + 4)) == a.group(1) + ':':
                        drop.update(range(i, i + 4))
                        i += 4
                        continue
                i += 1
            if not drop:
                break
            lines = [l for k, l in enumerate(lines) if k not in drop]
        return lines

    def _drop_redundant_gotos(self, lines: List[str]) -> List[str]:
        """`goto L_x;` immediately followed by `L_x:` is just fallthrough."""
        out = []
        for i, st in enumerate(lines):
            m = _RX_4.match(st.strip())
            if m:
                j = i + 1
                while j < len(lines) and not lines[j].strip():
                    j += 1
                if j < len(lines) and lines[j].strip() == m.group(1) + ':':
                    continue
            out.append(st)
        return out

    def _elseif_flatten(self, lines: List[str]) -> List[str]:
        """Flatten a right-nested if/else compare chain into a flat
        else-if chain (todo lead 2). See this patch's module docstring
        for the two cases and why each is a pure boolean identity --
        no data-flow or CFG reasoning needed, unlike lead 1a's hoist/
        duplicate work on the same source shape."""
        NEG = {'!=': '==', '==': '!='}

        def negate(cond):
            if cond.count('!=') + cond.count('==') == 1 \
                    and '&&' not in cond and '||' not in cond:
                m = _ELSEIF_CMP_RX.match(cond)
                if m:
                    lhs, op, rhs = m.groups()
                    if lhs.count('(') == lhs.count(')') \
                            and rhs.count('(') == rhs.count(')'):
                        return '%s %s %s' % (lhs.strip(), NEG[op], rhs.strip())
            # fix 167: `!(` ... `)` peeling is only the inverse of
            # `!(X)` when the `!` REALLY spans the whole condition.
            # `!(A) | (B)` starts with `!(`, ends with `)` and is NOT
            # `!(...)` -- `cond[2:-1]` then cut from the `!` to the
            # LAST `)`, leaving the stray tail `A) | (B` (which rendered
            # an unparseable `if (A) | (B)` head at 1 site tree-wide,
            # RpgArtifactEffect_KillSpawnBlackFluid.ProcessBursting).
            # Require the paren opened right after the `!` to close at
            # the end.
            if cond.startswith('!(') and self._paren_wraps_whole(cond[1:]):
                return cond[2:-1].strip()
            if cond.startswith('!') and not cond.startswith('!('):
                return cond[1:].strip()
            return '!(%s)' % cond

        def wholly_empty(lo, hi):
            """No non-blank line at all in lines[lo:hi] -- the
            shape _render's own empty-if/else collapse expects to
            see and handle on its own; declined here rather than
            risk placing our merged 'else if (...)' where that
            logic's exact-text 'else' lookahead doesn't recognize
            it (see this patch's module docstring)."""
            return all(not lines[x].strip() for x in range(lo, hi))

        def lone_if(lo, hi):
            """lines[lo:hi] is exactly one if/else(-if) construct and
            nothing else -> (cond_line_idx, if_open_brace, end_close);
            else None."""
            k = lo
            while k < hi and not lines[k].strip():
                k += 1
            if k >= hi or not lines[k].strip().startswith('if ('):
                return None
            mm = k + 1
            while mm < hi and not lines[mm].strip():
                mm += 1
            if mm >= hi or lines[mm].strip() != '{':
                return None
            arms = _construct_arms(lines, mm)
            if not arms:
                return None
            end = arms[-1][1]
            r = end + 1
            while r < hi and not lines[r].strip():
                r += 1
            if r != hi:
                return None
            return k, mm, end

        for _round in range(400):
            n = len(lines)
            i = 0
            changed = False
            while i < n:
                s = lines[i].strip()
                if not (s.startswith('if (') and s.endswith(')')):
                    i += 1
                    continue
                j = i + 1
                while j < n and not lines[j].strip():
                    j += 1
                if j >= n or lines[j].strip() != '{':
                    i += 1
                    continue
                arms = _construct_arms(lines, j)
                if len(arms) != 2 or _header_idx(lines, arms[0][0]) != i:
                    i += 1
                    continue
                (t_open, t_close), (f_open, f_close) = arms
                f_hdr = _header_idx(lines, f_open)
                if f_hdr < 0 or lines[f_hdr].strip() != 'else':
                    i += 1
                    continue
                true_lone = lone_if(t_open + 1, t_close)
                false_lone = lone_if(f_open + 1, f_close)
                if false_lone and not true_lone \
                        and not wholly_empty(t_open + 1, t_close):
                    fcond_i, f_if_open, fend = false_lone
                    lines = (lines[:f_hdr]
                             + ['else', lines[fcond_i].strip()]
                             + lines[f_if_open:fend + 1]
                             + lines[f_close + 1:])
                    changed = True
                    break
                if true_lone and not false_lone \
                        and not wholly_empty(f_open + 1, f_close):
                    tcond_i, t_if_open, tend = true_lone
                    newcond = negate(s[4:-1].strip())
                    lines = (lines[:i]
                             + ['if (%s)' % newcond, '{']
                             + lines[f_open + 1:f_close]
                             + ['}', 'else', lines[tcond_i].strip()]
                             + lines[t_if_open:tend + 1]
                             + lines[f_close + 1:])
                    changed = True
                    break
                i += 1
            if not changed:
                break
        # cosmetic-only merge, once all structural rounds are done: an
        # 'else' line immediately followed by an 'if (...)' line (this
        # pass's own output shape -- kept as two lines through the
        # rounds above so _construct_arms/the scanner keep working on
        # a deeper pyramid level) becomes one 'else if (...)' line.
        out = []
        k = 0
        while k < len(lines):
            if lines[k].strip() == 'else' and k + 1 < len(lines) \
                    and lines[k + 1].strip().startswith('if ('):
                out.append('else ' + lines[k + 1].strip())
                k += 2
                continue
            out.append(lines[k])
            k += 1
        return out


    # ------------------------------------------------------------------
    # Sequential ifs are NOT mutually exclusive. Lifting an else-block's
    # chunks into else-if arms is valid only when every nonfinal taken arm
    # unconditionally transfers control away; the final chunk may fall through.
    # a tuple, not a frozenset: str.startswith takes a tuple
    _MULTI_IF_CTRL = (
        'while (', 'while(', 'do', 'for (', 'for(', 'foreach (',
        'foreach(', 'switch (', 'switch(', 'try', 'try{', 'lock (',
        'lock(', 'using (', 'using(', 'fixed (', 'unsafe')

    @staticmethod
    def _match_brace(lines, open_idx):
        """Index of the `}` matching lines[open_idx] == '{', else -1."""
        depth = 0
        for k in range(open_idx, len(lines)):
            t = lines[k].strip()
            if t == '{':
                depth += 1
            elif t == '}':
                depth -= 1
                if depth == 0:
                    return k
        return -1

    @staticmethod
    def _else_block_chunks(body):
        """Split an else-block's lines into top-level if-constructs.

        Returns a list of chunks (each starting at its own `if (` head)
        when EVERY non-blank line of the block belongs to one of them,
        else None.  A non-if statement before the first if, or between
        two ifs, declines.
        """
        chunks = []
        depth = 0
        cur = None
        in_comment = False
        for x in body:
            masked, in_comment = mask_spans(x, in_comment)
            t = masked.replace('\x00', ' ').strip()
            if depth == 0 and t.startswith('if (') and t.endswith(')'):
                if cur is not None:
                    chunks.append(cur)
                cur = [x]
                depth += t.count('{') - t.count('}')
                continue
            if cur is None:
                return None          # work before the first if
            cur.append(x)
            depth += t.count('{') - t.count('}')
        if cur is not None:
            chunks.append(cur)
        return chunks or None

    @staticmethod
    def _chunk_is_liftable(chunk):
        """A chunk must be ONE lone if-construct: the `if (` head, its
        braced body, and nothing else.

        The v39 tree taught two holes (fix 143): the old tracker only
        updated `depth` while depth==0, so a chunk's construct never
        closed in the tracker at all -- and a statement between two ifs
        of the else-block (mi 317598 `ApplyToMaterial`: `bool flag1 =
        target == null;` sat between the first and second if) silently
        joined the preceding chunk, so the lift minted an orphan
        `else if` head (a statement separates it from its chain) and
        dropped the else-block's closing brace: parse-broken output the
        brace audit cannot see. Any non-brace line at depth 0 after the
        head declines."""
        depth = 0
        in_comment = False
        for idx, x in enumerate(chunk):
            masked, in_comment = mask_spans(x, in_comment)
            t = masked.replace('\x00', ' ').strip()
            if depth == 0 and idx > 0 and t and t not in ('{', '}'):
                return False
            if t == 'else':
                return False
            if t.startswith(_FlowMixin._MULTI_IF_CTRL):
                return False
            # A local target could turn a syntactic goto into fall-through,
            # or admit entry into the middle of a rewritten chain.
            if t.endswith(':'):
                return False
            depth += t.count('{') - t.count('}')
            if depth < 0:
                return False
        return depth == 0 and not in_comment

    @staticmethod
    def _chunk_transfers(chunk):
        """Prove a final direct transfer at the chunk body's top level.

        A nested conditional return is not an unconditional transfer. Mask
        literals/comments so a diagnostic string cannot serve as a proof.
        Labels and control constructs are separately rejected by liftability.
        """
        depth = 0
        last = None
        in_comment = False
        for line in chunk[1:]:
            masked, in_comment = mask_spans(line, in_comment)
            t = masked.replace('\x00', ' ').strip()
            if t == '{':
                depth += 1
            elif t == '}':
                depth -= 1
            elif depth == 1 and t:
                last = t
        return bool(last and _RX_9.fullmatch(last))

    def _elseif_flatten_multi(self, lines):
        out = []
        i, n = 0, len(lines)
        while i < n:
            s = lines[i].strip()
            if not (s.startswith('if (') and s.endswith(')')):
                out.append(lines[i]); i += 1; continue
            j = i + 1
            while j < n and not lines[j].strip():
                j += 1
            if j >= n or lines[j].strip() != '{':
                out.append(lines[i]); i += 1; continue
            t_open = j
            t_close = self._match_brace(lines, t_open)
            if t_close < 0:
                out.append(lines[i]); i += 1; continue
            k = t_close + 1
            while k < n and not lines[k].strip():
                k += 1
            if k >= n or lines[k].strip() != 'else':
                out.append(lines[i]); i += 1; continue
            k += 1
            while k < n and not lines[k].strip():
                k += 1
            if k >= n or lines[k].strip() != '{':
                out.append(lines[i]); i += 1; continue
            f_open = k
            f_close = self._match_brace(lines, f_open)
            if f_close < 0:
                out.append(lines[i]); i += 1; continue
            chunks = self._else_block_chunks(lines[f_open + 1:f_close])
            if chunks is None or len(chunks) < 2:
                out.append(lines[i]); i += 1; continue
            if not all(self._chunk_is_liftable(c) for c in chunks):
                out.append(lines[i]); i += 1; continue
            if not all(self._chunk_transfers(c) for c in chunks[:-1]):
                out.append(lines[i]); i += 1; continue
            # emit: the outer if and its true arm verbatim, then each
            # chunk with its head rewritten to `else if (`
            out.extend(lines[i:t_close + 1])
            for c in chunks:
                head = c[0].strip()
                out.append('else ' + head)
                out.extend(c[1:])
            i = f_close + 1
        return out
    # fix 72e: the case-body emitter for _switch_synth -- verbatim
    # arm body one indent level deeper, a synthetic break unless the
    # body's last statement is itself a flow transfer (an EMPTY body
    # gets one: an empty case block falls through, the if-chain's
    # empty arm did not).
    _SWITCH_FLOW_RX = re.compile(r'^(?:return\b|throw\b|goto\b|break;|continue;)')

    def _emit_case_body(self, out, lines, lo, hi, indent):
        last = None
        for bl in lines[lo:hi]:
            if bl.strip():
                out.append(indent + '    ' + bl)
                last = bl.strip()
            else:
                out.append(bl)
        if not last or not self._SWITCH_FLOW_RX.match(last):
            out.append(indent + '        break;')

    _SWITCH_SUBJ_RX = re.compile(r'^[A-Za-z_@][\w@]*(?:\.[A-Za-z_@][\w@]*)*$')
    _SWITCH_CONST_RX = re.compile(
        r"^(?:-?0[xX][0-9a-fA-F]+[uUlL]*|-?\d+[uUlL]*|'(?:\\.|[^'\\])')$")
    # an enum member is a compile-time constant too, and a same-subject chain
    # over one is exactly a `switch (subject)` -- see _switch_const_ok for the
    # metadata proof that keeps a plain static field (CS0150) out.
    _SWITCH_ENUM_RX = re.compile(
        r'^([A-Za-z_@][\w@]*)\.([A-Za-z_@][\w@]*)$')
    _SWITCH_CMP_RX = re.compile(r'^(.+?)\s*==\s*(.+)$')
    _SWITCH_GOTO_RX = re.compile(r'(?<![\w.])goto\b')
    _SWITCH_LBL_RX = re.compile(r'^L_[0-9a-fA-F]+:')
    _SWITCH_BREAK_RX = re.compile(r'(?<![\w.])break\s*;')

    def _switch_const_ok(self, text):
        """True for a legal `case` label: a numeric/char literal, or an enum
        member PROVED by metadata (the struct/enum table, not a name shape)."""
        t = (text or '').strip()
        if self._SWITCH_CONST_RX.match(t):
            return True
        m = self._SWITCH_ENUM_RX.match(t)
        if not m:
            return False
        enum_short, member = m.group(1), m.group(2)
        try:
            maps = self._enum_value_maps()
        except Exception:
            return False
        for by_name, _members in maps.get(enum_short) or ():
            if member in by_name:
                return True
        return False

    def _switch_synth(self, lines: List[str]) -> List[str]:
        """Synthesize a real C# `switch` from a flat same-subject
        ==-constant else-if chain (todo lead 2's second half, batch
        50-sized: work/census_b50_switch.py found 314 clean chains at
        the b71 shape, 227 of them 2-arm -- those stay if/else -- and
        ~90 at 3+ arms). Runs right after _elseif_flatten, whose flat
        output shape IS the input, so the census's hazards are the
        actual hazards (new.md section 4: measure a rule against what
        ENTERS the pass). The rewrite is a pure boolean identity:
        the chain tests one subject against distinct constants in
        order with a final default, which is exactly switch
        semantics -- EXCEPT for evaluation count (switch evaluates
        the subject once), which is why the subject must be a pure
        dotted-identifier path (decompiled property reads render as
        getter CALLS, so a dotted path here is a field read). A
        `break;` in an arm would newly bind to the synthesized
        switch (a loop's break changes meaning); goto/label in an
        arm and duplicate case values reject the whole chain; case
        labels must be int/hex/char literals (C# forbids float
        switch). Nothing after this pass re-flattens switches:
        _switch_to_if (the <=2-case inverse) ran earlier, and only
        _drop_dead_lastdef + _render follow."""
        n = len(lines)
        out: List[str] = []
        i = 0
        while i < n:
            s = lines[i].strip()
            if not (s.startswith('if (') and s.endswith(')')):
                out.append(lines[i])
                i += 1
                continue
            cond = s[4:-1].strip()
            cm = self._SWITCH_CMP_RX.match(cond)
            if not cm:
                out.append(lines[i])
                i += 1
                continue
            subj = cm.group(1).strip()
            c0 = cm.group(2).strip()
            if not self._SWITCH_SUBJ_RX.match(subj) \
                    or not self._switch_const_ok(c0):
                out.append(lines[i])
                i += 1
                continue
            indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
            j = i + 1
            while j < n and not lines[j].strip():
                j += 1
            if j >= n or lines[j].strip() != '{':
                out.append(lines[i])
                i += 1
                continue
            # parse the flat chain: arms = (const, body_lo, body_hi)
            arms = []
            consts = set()
            els_body = None
            okchain = True
            cur_const = c0
            pos = j
            nxt = j
            while True:
                close = _match_brace(lines, pos)
                if close is None:
                    okchain = False
                    break
                body = lines[pos + 1:close]
                bad = False
                for bl in body:
                    t = bl.strip()
                    if not t:
                        continue
                    if self._SWITCH_BREAK_RX.search(t) \
                            or self._SWITCH_GOTO_RX.search(t) \
                            or self._SWITCH_LBL_RX.match(t):
                        bad = True
                        break
                if bad or cur_const in consts:
                    okchain = False
                    break
                consts.add(cur_const)
                arms.append((cur_const, pos + 1, close))
                nxt = close + 1
                while nxt < n and not lines[nxt].strip():
                    nxt += 1
                if nxt >= n:
                    break
                t = lines[nxt].strip()
                if t == 'else':
                    k = nxt + 1
                    while k < n and not lines[k].strip():
                        k += 1
                    if k >= n or lines[k].strip() != '{':
                        okchain = False
                        break
                    dclose = _match_brace(lines, k)
                    if dclose is None:
                        okchain = False
                        break
                    els_body = (k + 1, dclose)
                    nxt = dclose + 1
                    break
                if t.startswith('else if (') and t.endswith(')'):
                    cnd = t[9:-1].strip()
                    cmm = self._SWITCH_CMP_RX.match(cnd)
                    if not cmm:
                        okchain = False
                        break
                    s2 = cmm.group(1).strip()
                    if s2 != subj \
                            or not self._switch_const_ok(cmm.group(2).strip()):
                        okchain = False
                        break
                    k = nxt + 1
                    while k < n and not lines[k].strip():
                        k += 1
                    if k >= n or lines[k].strip() != '{':
                        okchain = False
                        break
                    cur_const = cmm.group(2).strip()
                    pos = k
                    continue
                break
            if not okchain or len(arms) < 3:
                out.append(lines[i])
                i += 1
                continue
            out.append(indent + 'switch (%s)' % subj)
            out.append(indent + '{')
            for cst, lo, hi in arms:
                out.append(indent + '    case %s:' % cst)
                out.append(indent + '    {')
                self._emit_case_body(out, lines, lo, hi, indent)
                out.append(indent + '    }')
            if els_body is not None:
                out.append(indent + '    default:')
                out.append(indent + '    {')
                self._emit_case_body(out, lines, els_body[0], els_body[1], indent)
                out.append(indent + '    }')
            out.append(indent + '}')
            i = nxt
        return out

    _HASH_DEF_RX = re.compile(r'^uint (\w+) = (?:\(uint\))?(.+);$')
    _HASH_CALL_RX = re.compile(r'^(.+)\(([^()]*)\)$')
    _HASH_SUB_RX = re.compile(r'^[A-Za-z_]\w*$')
    _HASH_LIT_RX = re.compile(r'^"((?:\\.|[^"\\])*)"$')
    _HASH_ARG_RX = re.compile(r'^(\w+)\s*,\s*(.+?)\s*$')
    _HASH_EQUALS_RX = re.compile(r'^(?:[\w.]*\.)?Equals$')
    _HASH_OPEQ_RX = re.compile(r'^(?:[\w.]*\.)?op_Equality$')
    _HASH_NAME_RX = re.compile(r'^(?:[\w.<>]*\.)?ComputeStringHash$')
    _HASH_SUBVA_RX = re.compile(r'^sub_([0-9a-f]+)')
    _HASH_IF_RX = re.compile(r'^if \((\w+)\s*(<=|<|==|!=|>=|>)\s*(\d+)\s*\)$')
    _HASH_DECL_RX = re.compile(r'^(?:object|string) (\w+) = (.*?);$')
    _HASH_SWITCH_RX = re.compile(r'^\s*switch\b')

    @staticmethod
    def _hash_fnv1a(s):
        h = 2166136261
        b = s.encode('utf-16-le')
        for i in range(0, len(b), 2):
            h = ((h ^ (b[i] | (b[i + 1] << 8))) * 16777619) & 0xFFFFFFFF
        return h

    @staticmethod
    def _hash_unescape(t):
        out = []
        i = 0
        simple = {'n': '\n', 'r': '\r', 't': '\t', '0': '\0',
                  'a': '\a', 'b': '\b', 'f': '\f', 'v': '\v'}
        while i < len(t):
            c = t[i]
            if c != '\\':
                out.append(c)
                i += 1
                continue
            if i + 1 >= len(t):
                return None
            e = t[i + 1]
            if e in ('\\', '"'):
                out.append(e)
                i += 2
            elif e in simple:
                out.append(simple[e])
                i += 2
            elif e == 'u' and i + 5 < len(t):
                try:
                    out.append(chr(int(t[i + 2:i + 6], 16)))
                except ValueError:
                    return None
                i += 6
            else:
                return None
        return ''.join(out)

    @staticmethod
    def _hash_escape(s):
        out = []
        for c in s:
            o = ord(c)
            if c == '\\':
                out.append('\\\\')
            elif c == '"':
                out.append('\\"')
            elif c == '\n':
                out.append('\\n')
            elif c == '\r':
                out.append('\\r')
            elif c == '\t':
                out.append('\\t')
            elif 32 <= o < 127:
                out.append(c)
            else:
                out.append('\\u%04x' % o)
        return ''.join(out)

    def _hash_callee_names(self, callee):
        """Method names for a call text, or None when unresolvable."""
        m = self._HASH_SUBVA_RX.match(callee)
        if m:
            try:
                cands = (getattr(self.L.il, 'addr_candidates', None) or {}).get(int(m.group(1), 16))
                if not cands:
                    return None
                names = []
                for kind, idx in cands:
                    if kind != 'method':
                        return None
                    names.append(self.L.meta.methods[idx].name)
                return names
            except Exception:
                return None
        return [callee]

    def _hash_is_hashcall(self, callee):
        if self._HASH_NAME_RX.match(callee):
            return True
        if not self._HASH_SUBVA_RX.match(callee):
            return False
        names = self._hash_callee_names(callee)
        return names is not None and len(names) > 0 \
            and all(n == 'ComputeStringHash' for n in names)

    def _hash_is_equalscall(self, callee):
        if self._HASH_EQUALS_RX.match(callee) or self._HASH_OPEQ_RX.match(callee):
            return True
        if not self._HASH_SUBVA_RX.match(callee):
            return False
        names = self._hash_callee_names(callee)
        if names is None or not names:
            return False
        if not all(n in ('Equals', 'op_Equality') for n in names):
            return False
        try:
            tds = set()
            for kind, idx in (getattr(self.L.il, 'addr_candidates', None) or {}).get(
                    int(self._HASH_SUBVA_RX.match(callee).group(1), 16)) or []:
                if kind != 'method':
                    return False
                tds.add(self.L.meta.methods[idx].declaring)
            if len(tds) != 1:
                return False
            td = self.L.meta.typedefs[next(iter(tds))]
            return td.name == 'String'
        except Exception:
            return False

    def _hash_confirm(self, lines, lo, hi, H, S, eq, jumped):
        """[(literal, body_lo, body_hi)] for one dispatch arm, [] for
        an empty arm, 'nested' for a lone nested H-test, else None."""
        idx = [i for i in range(lo, hi) if lines[i].strip()]
        if not idx:
            return []
        n = len(lines)
        fpos = None
        felse = None
        for p in idx:
            t = lines[p].strip()
            if not (t.startswith('if (') and t.endswith(')')):
                continue
            hm = self._HASH_IF_RX.match(t)
            if hm and hm.group(1) == H:
                if p == idx[0]:
                    return 'nested'
                return None
            q = p + 1
            while q < n and not lines[q].strip():
                q += 1
            if q >= n or lines[q].strip() != '{':
                continue
            bc = _match_brace(lines, q)
            if bc < 0:
                continue
            e2 = bc + 1
            while e2 < n and not lines[e2].strip():
                e2 += 1
            if e2 < n and lines[e2].strip() == 'else':
                k2 = e2 + 1
                while k2 < n and not lines[k2].strip():
                    k2 += 1
                if k2 >= n or lines[k2].strip() != '{':
                    continue
                ec2 = _match_brace(lines, k2)
                if ec2 < 0:
                    continue
                if ec2 == idx[-1]:
                    fpos = p
                    felse = (k2 + 1, ec2)
                    break
            elif bc == idx[-1]:
                fpos = p
                break
        if fpos is None:
            return None
        defined = {}
        for j in idx:
            if j >= fpos:
                break
            tj = lines[j].strip()
            lm2 = _RX_5.match(tj)
            if lm2:
                if lm2.group(1) in jumped:
                    return None
                continue
            dm = self._HASH_DECL_RX.match(tj)
            if not dm:
                return None
            defined[dm.group(1)] = dm.group(2).strip()
        first = lines[fpos].strip()
        cond = first[4:-1].strip()
        q0 = fpos + 1
        while q0 < n and not lines[q0].strip():
            q0 += 1
        fb = _match_brace(lines, q0)
        neg = False
        if cond.startswith('!'):
            rest = cond[1:].strip()
            if len(rest) >= 2 and rest.startswith('(') and rest.endswith(')'):
                depth = 0
                ok = True
                for ch in rest[1:-1]:
                    if ch == '(':
                        depth += 1
                    elif ch == ')':
                        depth -= 1
                        if depth < 0:
                            ok = False
                            break
                if not ok or depth != 0:
                    return None
                rest = rest[1:-1].strip()
            cond = rest
            neg = True
        if neg:
            if felse is None:
                return None
            if any(lines[i].strip() for i in range(q0 + 1, fb)):
                return None
            body_span = felse
        else:
            if felse is not None:
                return None
            body_span = (q0 + 1, fb)
        lits = set()
        parts = cond.split('==')
        if len(parts) == 2 and parts[0].strip() == S and fpos == idx[0]:
            lm = self._HASH_LIT_RX.match(parts[1].strip())
            if not lm:
                return None
            lit = self._hash_unescape(lm.group(1))
            if lit is None:
                return None
            lits.add(lit)
        else:
            callrhs = None
            fm = _RX_6.match(cond)
            if fm and self._HASH_SUB_RX.match(fm.group(1)) and fm.group(1) != S:
                v = fm.group(1)
                if v not in defined:
                    return None
                callrhs = defined[v]
            else:
                dm2 = _RX_10.match(cond)
                inner = dm2.group(1).strip() if dm2 else None
                cm0 = self._HASH_CALL_RX.match(inner) if inner else None
                if not cm0 or not self._hash_is_equalscall(cm0.group(1)):
                    return None
                callrhs = inner
            cm = self._HASH_CALL_RX.match(callrhs)
            if not cm or not self._hash_is_equalscall(cm.group(1)):
                return None
            am = self._HASH_ARG_RX.match(cm.group(2))
            if not am:
                return None
            a1, a2 = am.group(1), am.group(2)
            other = a2 if a1 == S else (a1 if a2 == S else None)
            if other is None:
                return None
            lm = self._HASH_LIT_RX.match(other)
            if lm:
                lit = self._hash_unescape(lm.group(1))
                if lit is None:
                    return None
                lits.add(lit)
            elif other in defined:
                lm = self._HASH_LIT_RX.match(defined[other])
                if not lm:
                    return None
                lit = self._hash_unescape(lm.group(1))
                if lit is None:
                    return None
                lits.add(lit)
            else:
                return None
            for t, rhs in defined.items():
                lm = self._HASH_LIT_RX.match(rhs)
                if lm:
                    lit2 = self._hash_unescape(lm.group(1))
                    if lit2 is None or lit2 not in lits:
                        return None
                    continue
                cm2 = self._HASH_CALL_RX.match(rhs)
                if not cm2 or not self._hash_is_equalscall(cm2.group(1)):
                    return None
        if eq is None or len(lits) != 1:
            return None
        lit = next(iter(lits))
        if self._hash_fnv1a(lit) != eq:
            return None
        blo, bhi = body_span
        body_txt = '\n'.join(lines[blo:bhi])
        if self._SWITCH_BREAK_RX.search(body_txt) \
                or self._SWITCH_GOTO_RX.search(body_txt) \
                or self._HASH_SWITCH_RX.search(body_txt):
            return None
        for lbl in _RX_1.findall(body_txt):
            if lbl in jumped:
                return None
        if re.search(r'(?<![\w.])%s(?![\w])' % re.escape(H), body_txt):
            return None
        if re.search(r'(?<![\w.])%s(?![\w])' % re.escape(S), body_txt):
            return None
        if re.search(r'(?<![\w.])%s\s*=(?![=>])' % re.escape(S), '\n'.join(lines[lo:hi])):
            return None
        for t in defined:
            if re.search(r'(?<![\w.])%s(?![\w])' % re.escape(t), body_txt):
                return None
        return [(lit, blo, bhi)]

    def _hash_walk(self, lines, if_idx, H, S, jumped):
        """(cases, end_idx) for an H-test if-tree, or (None, None)."""
        n = len(lines)
        while if_idx < n and not lines[if_idx].strip():
            if_idx += 1
        if if_idx >= n:
            return None, None
        s = lines[if_idx].strip()
        if s.startswith('else '):
            s = s[5:].strip()
        hm = self._HASH_IF_RX.match(s)
        if not hm or hm.group(1) != H:
            return None, None
        op, const = hm.group(2), int(hm.group(3))
        b = if_idx + 1
        while b < n and not lines[b].strip():
            b += 1
        if b >= n or lines[b].strip() != '{':
            return None, None
        close = _match_brace(lines, b)
        if close < 0:
            return None, None
        cases = []
        r = self._hash_confirm(lines, b + 1, close, H, S,
                               const if op == '==' else None, jumped)
        if r == 'nested':
            r2, e2 = self._hash_walk(lines, b + 1, H, S, jumped)
            if r2 is None:
                return None, None
            while e2 < close and not lines[e2].strip():
                e2 += 1
            if e2 != close:
                return None, None
            cases.extend(r2)
        elif r is None:
            if any(lines[i].strip() for i in range(b + 1, close)):
                return None, None
            r = []
        else:
            cases.extend(r)
        nxt = close + 1
        while nxt < n and not lines[nxt].strip():
            nxt += 1
        if nxt < n and lines[nxt].strip() == 'else':
            k = nxt + 1
            while k < n and not lines[k].strip():
                k += 1
            if k >= n or lines[k].strip() != '{':
                return None, None
            ec = _match_brace(lines, k)
            if ec < 0:
                return None, None
            r = self._hash_confirm(lines, k + 1, ec, H, S,
                                   const if op == '!=' else None, jumped)
            if r == 'nested':
                r2, e2 = self._hash_walk(lines, k + 1, H, S, jumped)
                if r2 is None:
                    return None, None
                while e2 < ec and not lines[e2].strip():
                    e2 += 1
                if e2 != ec:
                    return None, None
                cases.extend(r2)
            elif r is None:
                return None, None
            else:
                cases.extend(r)
            return cases, ec + 1
        if nxt < n and lines[nxt].strip().startswith('else if (') \
                and lines[nxt].strip().endswith(')'):
            r2, end2 = self._hash_walk(lines, nxt, H, S, jumped)
            if r2 is None:
                return None, None
            cases.extend(r2)
            return cases, end2
        return cases, nxt

    def _hash_string_switch(self, lines: List[str]) -> List[str]:
        """`switch (string)` over a ComputeStringHash dispatch tree.

        Roslyn lowers `switch` on strings to a hash binary-search with
        a string-equality confirm per arm. The range tests only route;
        each confirm (`S == "lit"` or `Equals(S, lit)` under a hash
        equality the FNV-1a value verifies) is the real dispatch, so a
        tree of them is exactly `switch (S)` with the tail as default.
        Every leaf proves itself: hash callee unanimously
        ComputeStringHash, confirm literal's FNV-1a equals the arm's
        hash constant, pairwise-distinct hashes (a collision would fire
        the wrong case), Equals callees on String, bodies free of
        rebindable flow and S/H references, and H dead past the tree.
        Anything unproven keeps the honest if-tree. Runs after
        _switch_synth; `_drop_dead_lastdef` below collects the dead
        literal/equals temps the extraction orphans."""
        n = len(lines)
        out: List[str] = []
        i = 0
        while i < n:
            dm = self._HASH_DEF_RX.match(lines[i].strip())
            if not dm:
                out.append(lines[i])
                i += 1
                continue
            H, calltext = dm.group(1), dm.group(2)
            cm = self._HASH_CALL_RX.match(calltext)
            if not cm or not self._hash_is_hashcall(cm.group(1)):
                out.append(lines[i])
                i += 1
                continue
            S = cm.group(2).strip()
            if not self._HASH_SUB_RX.match(S):
                out.append(lines[i])
                i += 1
                continue
            j = i + 1
            while j < n and not lines[j].strip():
                j += 1
            if j >= n:
                out.append(lines[i])
                i += 1
                continue
            indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
            jumped = set(_RX_11.findall('\n'.join(lines)))
            cases, end = self._hash_walk(lines, j, H, S, jumped)
            if cases is None or len(cases) < 3:
                out.append(lines[i])
                i += 1
                continue
            seen = set()
            ok = True
            for lit, _blo, _bhi in cases:
                h = self._hash_fnv1a(lit)
                if lit in seen or h in [self._hash_fnv1a(x) for x in seen]:
                    ok = False
                    break
                seen.add(lit)
            if not ok:
                out.append(lines[i])
                i += 1
                continue
            span = '\n'.join(lines[i + 1:j] + lines[end:])
            if re.search(r'(?<![\w.])%s(?![\w])' % re.escape(H), span):
                out.append(lines[i])
                i += 1
                continue
            bodyidx = set()
            for _lit, _blo, _bhi in cases:
                bodyidx.update(range(_blo, _bhi))
            temps = set()
            for k in range(i, end):
                if k in bodyidx:
                    continue
                t = lines[k].strip()
                if not t:
                    continue
                lm = _RX_5.match(t)
                if lm and lm.group(1) in jumped:
                    out.append(lines[i])
                    i += 1
                    cases = None
                    break
                dm = self._HASH_DECL_RX.match(t)
                if dm:
                    temps.add(dm.group(1))
            if cases is None:
                continue
            outside = '\n'.join(lines[:i] + lines[end:])
            bad = False
            for t in temps:
                rx = r'(?<![\w.])%s(?![\w])' % re.escape(t)
                if re.search(rx, outside):
                    bad = True
                    break
                for _lit, _blo, _bhi in cases:
                    if re.search(rx, '\n'.join(lines[_blo:_bhi])):
                        bad = True
                        break
                if bad:
                    break
            if bad:
                out.append(lines[i])
                i += 1
                continue
            out.append(indent + 'switch (%s)' % S)
            out.append(indent + '{')
            for lit, blo, bhi in cases:
                out.append(indent + '    case "%s":' % self._hash_escape(lit))
                out.append(indent + '    {')
                self._emit_case_body(out, lines, blo, bhi, indent)
                out.append(indent + '    }')
            out.append(indent + '}')
            i = end
        return out

    @staticmethod
    def _itf_inline_typeof(lines, slot_line, call_i):
        """typeof(IFace) text for a scan loop without a typeof decl.

        Some interfaceOffsets searches compare against an inline
        typeof(IFace) in the loop comparator instead of declaring
        Type t = typeof(IFace). Accept it only with dual agreement:
        exactly one distinct inline interface in a loop/comparison
        line within the search window, AND the slot line trailing
        token must carry a typed declaration naming that same
        interface (a bare reassignment in between voids it). The
        trail token is corroboration only -- it is never rendered
        (the receiver stays the call's first argument; substituting
        it would guess object identity). Ground truth:
        A `typeof(X).Member` occurrence (static access, e.g. the
        class-init `typeof(X).initialized` guard) is never a scan
        comparison and is skipped where found.
        EndlessGenerationManager 25132 (IEnumerable<string>
        comparator + IEnumerable_1<string> enumerable12 decl).
        Anything else keeps the honest indirect marker.
        """
        try:
            slot_txt = lines[slot_line]
        except Exception:
            return None
        tm = _RX_2.search(slot_txt)
        if tm is None:
            return None
        trail = tm.group(1)
        found = []
        for j in range(max(0, slot_line - 40), min(len(lines), call_i + 1)):
            s = lines[j].strip()
            if _ITF_TYPEOF_RX.match(s):
                continue
            for mm in _RX_7.finditer(s):
                if mm.end() < len(s) and s[mm.end()] == '.':
                    continue
                rest = s[:mm.start()] + s[mm.end():]
                if _RX_15.match(s) or '==' in rest or '!=' in rest:
                    t = mm.group(1).strip()
                    if t and t not in found:
                        found.append(t)
        if len(found) != 1:
            return None
        iface = found[0]
        inw = _RX_3.sub('', iface)
        bare = re.compile(r'^\s*' + re.escape(trail) + r'\s*=(?!=)')
        for j in range(slot_line - 1, max(-1, slot_line - 60), -1):
            ln = lines[j]
            if bare.match(ln):
                return None
            dm = re.match(r'^\s*([A-Za-z_][\w.<>,\s]*?)\s*' + re.escape(trail) + r'\s*=\s*[^=]', ln)
            if dm is None:
                continue
            dn = _RX_3.sub('', dm.group(1))
            if dn == inw or dn.endswith('.' + inw) or inw.endswith('.' + dn):
                return iface
            return None
        return None

    def _name_interface_dispatch(self, lines: List[str]) -> List[str]:
        """todo lead #3: name an interface-dispatch call il2cpp made
        through its runtime interfaceOffsets search (typeof(IFace) +
        a linear scan of klass->interfaceOffsets[] for a matching
        interfaceType, landing on the absolute class-vtable slot
        where that interface's OWN method block begins). Ground
        truth: GameManager.CheckAllReady VA 0x1806DF770 -- three
        back-to-back searches for IEnumerable<PlayerRef>/IEnumerator/
        IEnumerator<PlayerRef> resolve to GetEnumerator/MoveNext/
        get_Current exactly (Il2Cpp.interface_method_by_offset's
        docstring has the offset-arithmetic proof).

        Purely textual, no CFG reasoning: given a call site, walk
        backward for the nearest same-token slot-address assignment,
        then further back for the nearest typeof() decl actually
        referenced inside that span (so an unrelated typeof several
        statements earlier can't be picked up by accident). Declines
        silently -- leaving the honest /*indirect*/ marker -- whenever
        any link in the chain doesn't hold, or the receiver doesn't
        fold cleanly; a wrong name is worse than an honest unknown
        (CLAUDE.md's sub_x/*shared body*/ precedent)."""
        il = self.L.il
        meta = il.meta
        out = list(lines)
        for i, raw in enumerate(out):
            cm = _ITF_CALL_RX.search(raw)
            if not cm:
                continue
            slot_tok, k_txt, args_txt = cm.groups()
            k = int(k_txt, 16)
            if k % 0x10:
                continue
            rel = k // 0x10
            slot_line = None
            for j in range(i - 1, max(-1, i - 60), -1):
                mm = _ITF_SLOT_RX.match(out[j].strip())
                if mm and mm.group(1) == slot_tok:
                    slot_line = j
                    break
            if slot_line is None:
                continue
            iface_text = None
            for j in range(slot_line - 1, max(-1, slot_line - 40), -1):
                tm = _ITF_TYPEOF_RX.match(out[j].strip())
                if not tm:
                    continue
                tok, txt = tm.groups()
                ref = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(tok))
                # the typeof token is usually referenced at the call
                # itself (mi 25368: obj17 appears only at the call),
                # so search through the call line, not just the slot.
                if any(ref.search(out[k2]) for k2 in range(j + 1, i + 1)):
                    iface_text = txt
                break
            if iface_text is None:
                # No Type t = typeof(...) decl in range: accept an
                # inline comparator typeof with dual agreement (above).
                iface_text = self._itf_inline_typeof(out, slot_line, i)
            if iface_text is None:
                continue
            mi = il.interface_method_by_offset(iface_text, rel)
            if mi is None or not (0 <= mi < len(meta.methods)):
                continue
            method = meta.methods[mi]
            try:
                _brt = il.types[method.return_type] \
                    if 0 <= method.return_type < len(il.types) else None
            except Exception:
                _brt = None
            if _brt is not None and il._type_enum(_brt) == 0x02:
                # bool-returning dispatch: a later `object X =
                # <call>; if (X == null)` folds to bool form. Recorded,
                # never rendered: at lift time the callee is unknown.
                _lhs = _RX_12.search(raw[:cm.start()])
                if _lhs is not None:
                    try:
                        self._boxed_bool_tmps.add(_lhs.group(1))
                    except Exception:
                        pass
            argl, _ = _split_args('(%s)' % args_txt, 0)
            if not argl or len(argl) < 2:
                continue
            recv_txt = argl[0]
            if not _recv_shaped(recv_txt):
                continue
            mname = method.name[1:] if method.name.startswith('.') else method.name
            mname = mname.replace('|', '_').replace('@', '_')
            real_args = argl[2:2 + method.param_count]
            if mname.startswith('get_') and method.param_count == 0 and not real_args:
                call = '%s.%s;' % (_recv_fold(recv_txt), mname[4:])
            else:
                call = '%s.%s(%s);' % (_recv_fold(recv_txt), mname, ', '.join(real_args))
            out[i] = raw[:cm.start()] + call + raw[cm.end():]
        return out

    def _boxed_bool_null_fold(self, lines: List[str]) -> List[str]:
        """Fold `object X = <bool dispatch>; if (X == null)` to bool.

        The bool proof exists only after textual interface naming at
        render: at lift time the callee is unknown, so the null test
        is the honest lift. `_name_interface_dispatch` records
        bool-returning resolutions in `_boxed_bool_tmps`; every other
        temp keeps its boxed shape rather than invent a bool. Runs
        last, after semantic names, so no pass after it can see new
        identifiers and no earlier vocabulary is disturbed.
        """
        tmps = getattr(self, '_boxed_bool_tmps', None) or set()
        if not tmps:
            return lines
        out = list(lines)
        for tok in sorted(tmps):
            te = re.escape(tok)
            didx = [i for i, st in enumerate(out)
                    if re.match(r'^\s*object\s+%s\s*=\s*.+?;\s*(//.*)?$' % te, st)]
            if len(didx) != 1:
                continue
            di = didx[0]
            dm = re.match(r'^(\s*)object\s+%s\s*=\s*(.+?);\s*(//.*)?$' % te,
                          out[di])
            if dm is None or not dm.group(2).rstrip().endswith(')'):
                continue
            heads = []
            ok = True
            for j, ln in enumerate(out):
                if j == di:
                    continue
                for _mm in re.finditer(r'(?<![\w.])%s(?![\w])' % te, ln):
                    hm = re.fullmatch(
                        r'\s*if\s*\(\s*%s\s*(==|!=)\s*null\s*\)\s*(\{)?\s*' % te, ln)
                    if hm is not None:
                        heads.append((j, hm.group(1), hm.group(2) or ''))
                        continue
                    if not self._bool_use_ok(ln, tok, out):
                        ok = False
                        break
                if not ok:
                    break
                if re.search(r'(?<![\w.])%s\s*(?:[+\-*/%%&|^]|<<|>>)?=(?![=>])' % te, ln):
                    ok = False
                    break
                if re.search(r'&\s*%s\b' % te, ln) or \
                        re.search(r'\b(?:ref|out)\s+%s\b' % te, ln):
                    ok = False
                    break
            if not ok or not heads:
                continue
            trail = (' ' + dm.group(3)) if dm.group(3) else ''
            out[di] = '%sbool %s = %s;%s' % (dm.group(1), tok, dm.group(2), trail)
            for j, op, brace in heads:
                cond = '!' + tok if op == '==' else tok
                out[j] = '%sif (%s)%s' % (
                    _RX_16.match(out[j]).group(1), cond,
                    (' ' + brace) if brace else '')
        return out


    _NULL_ZERO_KW = frozenset(
        'this base null true false default typeof sizeof nameof checked unchecked'.split())
    _NULL_ZERO_PRIM = frozenset(
        ('bool byte sbyte short ushort int uint long ulong float double char decimal void '
         'nint nuint').split())

    def _null_zero_is_ref(self, tt):
        """True when a declaration spelling provably names a reference type.

        Only exact map hits count: `_eq_typedef_map` holds printed full
        spellings plus unique short names (ambiguous shorts are absent,
        `'object'` is excluded). Anything the map cannot name --
        primitives (keyword set), generics/arrays/pointers/nullable/byref
        (any of `<[(*?&` or whitespace), unresolvable spellings --
        declines, as do `object`, valuetypes and enums. `string` is
        named explicitly: it is sealed, so any `string` spelling is a
        reference regardless of keyword-vs-dotted render.
        """
        try:
            L = getattr(self, 'L', None)
            if L is None:
                return False
            s = (tt or '').strip()
            import re as _re
            s = _re.sub(r'^global::', '', s).strip()
            if not s or s in ('object', 'System.Object'):
                return False
            if s in ('string', 'String', 'System.String'):
                return True
            if s in self._NULL_ZERO_PRIM:
                return False
            if _re.search(r'[<\[(*?&\s]', s):
                return False
            try:
                mp = self._eq_typedef_map()
            except Exception:
                return False
            tdi = mp.get(s)
            if tdi is None:
                return False
            try:
                tdo = L.meta.typedefs[tdi]
            except Exception:
                return False
            if getattr(tdo, 'is_enum', False):
                return False
            if getattr(tdo, 'is_valuetype', False):
                return False
            try:
                if (getattr(tdo, 'namespace', ''), getattr(tdo, 'name', '')) == ('System', 'Object'):
                    return False
            except Exception:
                pass
            return True
        except Exception:
            return False

    # r33: member-field complement of the bare-identifier rewrite below.
    # `this.<field> ==/!= 0` is a hard CS0019 when the field's OWN metadata
    # type is a closed reference type: Win64 emits a pointer-width (qword)
    # zero test for the managed null check.  The bare regexes intentionally
    # decline member bases, so this path is disjoint from them by construction.
    _MEMBER_ZERO_RX = re.compile(
        r'(?<![\w.])this\.([A-Za-z_]\w*)\s*(==|!=)\s*0(?![\w.])')
    _MEMBER_ZERO_YODA_RX = re.compile(
        r'(?<![\w.])0\s*(==|!=)\s*this\.([A-Za-z_]\w*)(?![\w.])')
    _MEMBER_ZERO_REF_TE = frozenset((0x0e, 0x12, 0x1d))  # STRING / CLASS / SZARRAY
    _MEMBER_ZERO_INT_TE = frozenset(
        (0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
         0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d))

    # r34: NESTED member-field complement -- the two-hop chain. The r33 regex
    # above requires `this.<field>` to be IMMEDIATELY followed by ==/!=, so it
    # cannot match `this.<f1>.<f2> == 0`; the bare-identifier regex's lookbehind
    # declines member bases. This family is therefore disjoint from both by
    # construction. Exactly two hops are required: a third (a property or
    # another field) leaves `.name` where `==` must sit, so the pattern misses.
    # As in r33 the RHS must be a plain literal `0` (not 0x/0L/0.0/00), the base
    # must be `this` (a local `fc._cc._subtractor` never matches), and Yoda and
    # `!=` shapes fold in place inside if / return / ternary heads alike.
    _NESTED_MEMBER_ZERO_RX = re.compile(
        r'(?<![\w.])this\s*\.\s*([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)\s*'
        r'(==|!=)\s*0(?![\w.])')
    _NESTED_MEMBER_ZERO_YODA_RX = re.compile(
        r'(?<![\w.])0\s*(==|!=)\s*this\s*\.\s*([A-Za-z_]\w*)\s*\.\s*'
        r'([A-Za-z_]\w*)(?![\w.])')

    def _member_zero_native_ok(self, m):
        """The method's OWN decoded extent holds a pointer-width zero test.

        CMP <op>,0 with a qword memory operand, or TEST r64,r64 (same
        register).  Narrow integer compares do not qualify.  Facts are read
        from the decoded instructions only -- never the address, owner, name
        or any other method identity.
        """
        try:
            insns = self._decode(m)[0]
        except Exception:
            return False
        if not insns:
            return False
        any_zero = False
        qword = False
        for x in insns:
            try:
                if x.mnemonic == Mnemonic.CMP:
                    for k in range(x.op_count):
                        if x.op_kind(k) in (OpKind.IMMEDIATE8, OpKind.IMMEDIATE16,
                                            OpKind.IMMEDIATE32, OpKind.IMMEDIATE32TO64,
                                            OpKind.IMMEDIATE8TO64, OpKind.IMMEDIATE64) \
                                and int(x.immediate(k)) == 0:
                            any_zero = True
                            if x.op0_kind == OpKind.MEMORY and int(x.memory_size) == 5:
                                qword = True
                elif x.mnemonic == Mnemonic.TEST and x.op_count == 2 \
                        and x.op_kind(0) == OpKind.REGISTER \
                        and x.op_kind(1) == OpKind.REGISTER \
                        and x.op0_register == x.op1_register:
                    any_zero = True
                    if x.op0_register in (IReg.RAX, IReg.RCX, IReg.RDX, IReg.RBX,
                                          IReg.RSI, IReg.RDI, IReg.RBP, IReg.RSP,
                                          IReg.R8, IReg.R9, IReg.R10, IReg.R11,
                                          IReg.R12, IReg.R13, IReg.R14, IReg.R15):
                        qword = True
            except Exception:
                continue
        return bool(any_zero and qword)

    def _member_zero_is_ref_field(self, il, meta, m, name):
        """True iff `this.<name>` names the unique instance field of m's OWN
        typedef whose own metadata type is a closed, non-generic, non-Object
        reference with no int conversion operator.  Every gate is local to
        this MethodDef/field row; a miss returns today's spelling.
        """
        try:
            if m is None or not (0 <= m.declaring < len(meta.typedefs)):
                return False
            td = meta.typedefs[m.declaring]
            fi = [k for k in meta.type_fields(td)
                  if 0 <= k < len(meta.fields) and meta.fields[k].name == name]
            if len(fi) != 1:                       # unique own field only
                return False
            k = fi[0]
            if il.field_static(k):                 # instance field only
                return False
            frow = meta.fields[k]
            fty = il.types[frow.type] if 0 <= frow.type < len(il.types) else None
            if fty is None:
                return False
            te = il._type_enum(fty)
            if te not in self._MEMBER_ZERO_REF_TE:
                return False
            if il._closed_type_key(fty) is None:
                return False
            ftdi = il.td_of_ty(fty)
            ftd = meta.typedefs[ftdi] if isinstance(ftdi, int) \
                and 0 <= ftdi < len(meta.typedefs) else None
            if ftd is not None:
                if getattr(ftd, 'generic_container', -1) not in (-1, None):
                    return False
                if getattr(ftd, 'is_valuetype', False) or getattr(ftd, 'is_enum', False):
                    return False
                if (getattr(ftd, 'namespace', ''), getattr(ftd, 'name', '')) \
                        == ('System', 'Object'):
                    return False
                # op_Implicit/op_Explicit from int, or op_Equality(int),
                # means `T == 0` already compiles: firing would be churn.
                for cmi in meta.type_methods(ftd):
                    if not 0 <= cmi < len(meta.methods):
                        continue
                    cm = meta.methods[cmi]
                    if cm.name not in ('op_Implicit', 'op_Explicit', 'op_Equality'):
                        continue
                    for p in meta.method_params(cm):
                        pt = il.types[p.type] if 0 <= p.type < len(il.types) else None
                        if pt is not None and il._type_enum(pt) in self._MEMBER_ZERO_INT_TE:
                            return False
            elif te == 0x12:
                return False                       # CLASS needs a readable row
            return True
        except Exception:
            return False

    def _nested_member_zero_is_ref_chain(self, il, meta, m, f1, f2):
        """True iff `this.<f1>.<f2>` is a metadata-proven reference chain.

        Two hops, both local to this MethodDef/field rows: `f1` is the unique
        instance field of m's OWN declaring typedef and its type resolves to a
        readable intermediate typedef; `f2` is the unique instance field of
        THAT typedef; `f2`'s own type is a closed, non-generic, non-Object,
        non-value reference (string/class/SZARRAY) with no int conversion
        operator. No address, owner, name, source text, sample constant,
        majority, candidate order or identity is consulted. A miss declines.
        """
        try:
            if m is None or not (0 <= m.declaring < len(meta.typedefs)):
                return False
            own = meta.typedefs[m.declaring]
            if own is None:
                return False
            # hop 1: unique instance field of the method's own typedef
            k1 = [k for k in meta.type_fields(own)
                  if 0 <= k < len(meta.fields) and meta.fields[k].name == f1]
            if len(k1) != 1 or il.field_static(k1[0]):
                return False
            ti1 = meta.fields[k1[0]].type
            t1 = il.types[ti1] if 0 <= ti1 < len(il.types) else None
            if t1 is None:
                return False
            try:
                midi = il.td_of_ty(t1)
            except Exception:
                return False
            if not isinstance(midi, int) or not (0 <= midi < len(meta.typedefs)):
                return False
            mid = meta.typedefs[midi]
            if mid is None:
                return False
            # hop 2: unique instance field of that intermediate typedef
            k2 = [k for k in meta.type_fields(mid)
                  if 0 <= k < len(meta.fields) and meta.fields[k].name == f2]
            if len(k2) != 1 or il.field_static(k2[0]):
                return False
            ti2 = meta.fields[k2[0]].type
            t2 = il.types[ti2] if 0 <= ti2 < len(il.types) else None
            if t2 is None:
                return False
            # terminal: closed non-generic non-Object non-value reference
            if il._type_enum(t2) not in self._MEMBER_ZERO_REF_TE:
                return False
            if il._closed_type_key(t2) is None:
                return False
            try:
                t2di = il.td_of_ty(t2)
            except Exception:
                t2di = None
            t2td = meta.typedefs[t2di] if isinstance(t2di, int) \
                and 0 <= t2di < len(meta.typedefs) else None
            if t2td is not None:
                if getattr(t2td, 'generic_container', -1) not in (-1, None):
                    return False
                if getattr(t2td, 'is_valuetype', False) or getattr(t2td, 'is_enum', False):
                    return False
                if (getattr(t2td, 'namespace', ''), getattr(t2td, 'name', '')) \
                        == ('System', 'Object'):
                    return False
                # An int conversion means `T == 0` already compiles (churn).
                for cmi in meta.type_methods(t2td):
                    if not 0 <= cmi < len(meta.methods):
                        continue
                    cm = meta.methods[cmi]
                    if cm.name not in ('op_Implicit', 'op_Explicit', 'op_Equality'):
                        continue
                    for p in meta.method_params(cm):
                        pt = il.types[p.type] if 0 <= p.type < len(il.types) else None
                        if pt is not None and il._type_enum(pt) in self._MEMBER_ZERO_INT_TE:
                            return False
            return True
        except Exception:
            return False

    def _nested_member_zero_rewrite(self, lines, m=None):
        """`this.<f1>.<ref-f2> ==/!= 0` -> `==/!= null` (r34, decline by default).

        Mask-then-splice like r33's single-field path (literals and comments
        never match), with a two-hop metadata chain resolver from the method's
        OWN declaring typedef and the same decoded qword-zero-test gate. Local
        bases (`fc._cc._subtractor`), 3+ hop chains, non-bare-zero RHS, and any
        primitive / bool / value / Object / generic / int-conversion terminal
        keep today's spelling byte-for-byte.
        """
        try:
            L = getattr(self, 'L', None)
            if L is None or m is None:
                return list(lines)
            il = getattr(L, 'il', None)
            meta = getattr(L, 'meta', None)
            if il is None or meta is None:
                return list(lines)
            masked = []
            in_bc = False
            for st in lines:
                try:
                    mm, in_bc = self._mask_literals(st, in_bc)
                except Exception:
                    mm = st
                masked.append(mm)
            cands = set()
            for mm in masked:
                for cm in self._NESTED_MEMBER_ZERO_RX.finditer(mm):
                    cands.add((cm.group(1), cm.group(2)))
                for cm in self._NESTED_MEMBER_ZERO_YODA_RX.finditer(mm):
                    cands.add((cm.group(2), cm.group(3)))
            if not cands:
                return list(lines)
            if not self._member_zero_native_ok(m):
                return list(lines)
            fire = set()
            for f1, f2 in cands:
                if self._nested_member_zero_is_ref_chain(il, meta, m, f1, f2):
                    fire.add((f1, f2))
            if not fire:
                return list(lines)
            out = list(lines)
            for i, (st, mm) in enumerate(zip(lines, masked)):
                spans = []
                for cm in self._NESTED_MEMBER_ZERO_RX.finditer(mm):
                    if (cm.group(1), cm.group(2)) in fire:
                        spans.append((cm.end() - 1, cm.end()))
                for cm in self._NESTED_MEMBER_ZERO_YODA_RX.finditer(mm):
                    if (cm.group(2), cm.group(3)) in fire:
                        spans.append((cm.start(), cm.start() + 1))
                if not spans:
                    continue
                spans.sort()
                parts, last = [], 0
                for a, b in spans:
                    if a < last:
                        continue
                    parts.append(st[last:a])
                    parts.append('null')
                    last = b
                parts.append(st[last:])
                out[i] = ''.join(parts)
            return out
        except Exception:
            return list(lines)

    def _member_zero_rewrite(self, lines, m=None):
        """`this.<ref-field> ==/!= 0` -> `==/!= null` (r33, decline by default).

        Mask-then-splice like the bare path (literals and comments never
        match), with two extra whole-method gates: the field's own metadata
        type and the method's own decoded qword zero test.  Bases other than
        `this`, non-bare-zero RHS, primitive/bool/Object/pointer/generic
        fields and methods without a qword zero test keep today's spelling.
        """
        try:
            L = getattr(self, 'L', None)
            if L is None or m is None:
                return list(lines)
            il = getattr(L, 'il', None)
            meta = getattr(L, 'meta', None)
            if il is None or meta is None:
                return list(lines)
            masked = []
            in_bc = False
            for st in lines:
                try:
                    mm, in_bc = self._mask_literals(st, in_bc)
                except Exception:
                    mm = st
                masked.append(mm)
            cands = set()
            for mm in masked:
                for cm in self._MEMBER_ZERO_RX.finditer(mm):
                    cands.add(cm.group(1))
                for cm in self._MEMBER_ZERO_YODA_RX.finditer(mm):
                    cands.add(cm.group(2))
            if not cands:
                return list(lines)
            if not self._member_zero_native_ok(m):
                return list(lines)
            fire = set()
            for nm in cands:
                if self._member_zero_is_ref_field(il, meta, m, nm):
                    fire.add(nm)
            if not fire:
                return list(lines)
            out = list(lines)
            for i, (st, mm) in enumerate(zip(lines, masked)):
                spans = []
                for cm in self._MEMBER_ZERO_RX.finditer(mm):
                    if cm.group(1) in fire:
                        spans.append((cm.end() - 1, cm.end()))
                for cm in self._MEMBER_ZERO_YODA_RX.finditer(mm):
                    if cm.group(2) in fire:
                        spans.append((cm.start(), cm.start() + 1))
                if not spans:
                    continue
                spans.sort()
                parts, last = [], 0
                for a, b in spans:
                    if a < last:
                        continue
                    parts.append(st[last:a])
                    parts.append('null')
                    last = b
                parts.append(st[last:])
                out[i] = ''.join(parts)
            return out
        except Exception:
            return list(lines)

    # r35: STATIC-field complement of r33/r34/bare. All three of those
    # regexes decline a namespace-qualified type base (`this.` or a bare
    # identifier is required), so this path is disjoint by construction.
    # `Namespace.Type.<static-ref-field> ==/!= 0` is a hard CS0019; Win64
    # compiles the managed null check into a pointer-width (qword) zero test.
    # The RHS must be a plain literal `0` (Yoda and `!=` included); a field
    # chain such as `Type.s_ObserverState.observers.length == 0` cannot
    # resolve the greedy type prefix or the terminal field row and declines.
    _STATIC_TYPE = r'[A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)+'
    _STATIC_FIELD_ZERO_RX = re.compile(
        r'(?<![\w.])(?!this\s*\.)(' + _STATIC_TYPE + r')\s*\.\s*'
        r'([A-Za-z_]\w*)\s*(==|!=)\s*0(?![\w.])')
    _STATIC_FIELD_ZERO_YODA_RX = re.compile(
        r'(?<![\w.])0\s*(==|!=)\s*(?!this\s*\.)(' + _STATIC_TYPE + r')\s*\.\s*'
        r'([A-Za-z_]\w*)(?![\w.])')

    def _static_field_zero_is_ref_field(self, il, meta, tdname, fname):
        """True iff `tdname.fname` is the unique STATIC non-literal field of
        one printed-name-resolved typedef whose own metadata type is a closed,
        non-generic, non-Object reference with no int conversion.

        Static/literal come from the field's real CLI attrs (field_attrs),
        never the always-False `field_static` stub. Names, address, owner,
        sample constants and candidate order are never consulted; any miss
        returns False so today's spelling stays byte-identical.
        """
        try:
            tyname = re.sub(r'\s', '', tdname or '')
            if not tyname or re.search(r'[<\[(*?&`]', tyname):
                return False
            try:
                mp = self._eq_typedef_map()
            except Exception:
                return False
            tdi = mp.get(tyname)
            if not isinstance(tdi, int) or not (0 <= tdi < len(meta.typedefs)):
                return False
            td = meta.typedefs[tdi]
            if td is None:
                return False
            fi = [k for k in meta.type_fields(td)
                  if 0 <= k < len(meta.fields) and meta.fields[k].name == fname]
            if len(fi) != 1:                       # unique field on that typedef
                return False
            frow = meta.fields[fi[0]]
            attrs = field_attrs(il, frow)
            if not (attrs & FA_STATIC) or (attrs & FA_LITERAL):
                return False
            fty = il.types[frow.type] if 0 <= frow.type < len(il.types) else None
            if fty is None:
                return False
            te = il._type_enum(fty)
            if te not in self._MEMBER_ZERO_REF_TE:
                return False
            if il._closed_type_key(fty) is None:
                return False
            ftdi = il.td_of_ty(fty)
            ftd = meta.typedefs[ftdi] if isinstance(ftdi, int) \
                and 0 <= ftdi < len(meta.typedefs) else None
            if ftd is not None:
                if getattr(ftd, 'generic_container', -1) not in (-1, None):
                    return False
                if getattr(ftd, 'is_valuetype', False) or getattr(ftd, 'is_enum', False):
                    return False
                if (getattr(ftd, 'namespace', ''), getattr(ftd, 'name', '')) \
                        == ('System', 'Object'):
                    return False
                for cmi in meta.type_methods(ftd):
                    if not 0 <= cmi < len(meta.methods):
                        continue
                    cm = meta.methods[cmi]
                    if cm.name not in ('op_Implicit', 'op_Explicit', 'op_Equality'):
                        continue
                    for p in meta.method_params(cm):
                        pt = il.types[p.type] if 0 <= p.type < len(il.types) else None
                        if pt is not None and il._type_enum(pt) in self._MEMBER_ZERO_INT_TE:
                            return False
            elif te == 0x12:
                return False                       # CLASS needs a readable row
            return True
        except Exception:
            return False

    def _static_field_zero_rewrite(self, lines, m=None):
        """`Namespace.Type.<static-ref-field> ==/!= 0` -> `==/!= null`.

        Mask-then-splice like r33/r34 (literals and comments never match),
        with two whole-method gates: the field's own metadata type and the
        method's own decoded qword zero test. Unqualified/bare, instance or
        literal fields, member chains, non-bare-zero RHS, primitive/bool/
        Object/generic/int-conversion terminals and methods without a qword
        zero test keep today's spelling byte-for-byte.
        """
        try:
            L = getattr(self, 'L', None)
            if L is None or m is None:
                return list(lines)
            il = getattr(L, 'il', None)
            meta = getattr(L, 'meta', None)
            if il is None or meta is None:
                return list(lines)
            masked = []
            in_bc = False
            for st in lines:
                try:
                    mm, in_bc = self._mask_literals(st, in_bc)
                except Exception:
                    mm = st
                masked.append(mm)
            cands = set()
            for mm in masked:
                for cm in self._STATIC_FIELD_ZERO_RX.finditer(mm):
                    cands.add((cm.group(1), cm.group(2)))
                for cm in self._STATIC_FIELD_ZERO_YODA_RX.finditer(mm):
                    cands.add((cm.group(2), cm.group(3)))
            if not cands:
                return list(lines)
            if not self._member_zero_native_ok(m):
                return list(lines)
            fire = set()
            for tyname, fname in cands:
                if self._static_field_zero_is_ref_field(il, meta, tyname, fname):
                    fire.add((tyname, fname))
            if not fire:
                return list(lines)
            out = list(lines)
            for i, (st, mm) in enumerate(zip(lines, masked)):
                spans = []
                for cm in self._STATIC_FIELD_ZERO_RX.finditer(mm):
                    if (cm.group(1), cm.group(2)) in fire:
                        spans.append((cm.end() - 1, cm.end()))
                for cm in self._STATIC_FIELD_ZERO_YODA_RX.finditer(mm):
                    if (cm.group(2), cm.group(3)) in fire:
                        spans.append((cm.start(), cm.start() + 1))
                if not spans:
                    continue
                spans.sort()
                parts, last = [], 0
                for a, b in spans:
                    if a < last:
                        continue
                    parts.append(st[last:a])
                    parts.append('null')
                    last = b
                parts.append(st[last:])
                out[i] = ''.join(parts)
            return out
        except Exception:
            return list(lines)

    # r36: THREE-HOP nested member-field complement. r33 requires `==/!=`
    # immediately after `this.<f1>`, r34 immediately after `this.<f1>.<f2>`,
    # r35 requires a namespace-qualified TYPE base, and the bare rule declines
    # member bases: a third `.f3` makes all four regexes miss. This path is
    # therefore disjoint by construction. Exactly three hops are required;
    # a fourth leaves `.name` where `==` must sit and declines.
    _TRIPLE_MEMBER_ZERO_RX = re.compile(
        r'(?<![\w.])this\s*\.\s*([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)\s*\.\s*'
        r'([A-Za-z_]\w*)\s*(==|!=)\s*0(?![\w.])')
    _TRIPLE_MEMBER_ZERO_YODA_RX = re.compile(
        r'(?<![\w.])0\s*(==|!=)\s*this\s*\.\s*([A-Za-z_]\w*)\s*\.\s*'
        r'([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)(?![\w.])')

    def _triple_member_zero_is_ref_chain(self, il, meta, m, f1, f2, f3):
        """True iff `this.<f1>.<f2>.<f3>` is a metadata-proven reference chain.

        Three hops, all local to this MethodDef and its own field rows:
        `f1` is the unique instance field of m's OWN declaring typedef and
        its type resolves to a readable intermediate typedef; `f2` is the
        unique instance field of THAT typedef and its type resolves to a
        second readable intermediate typedef; `f3` is the unique instance
        field of THAT typedef whose own type is a closed, non-generic,
        non-Object, non-value reference (string/class/SZARRAY) with no int
        conversion operator. Static/literal come from the real CLI attrs,
        never the unreliable `field_static` stub. No address, owner, name,
        source text, sample constant or identity is consulted; a miss
        declines and keeps today's spelling byte-for-byte.
        """
        try:
            if m is None or not (0 <= m.declaring < len(meta.typedefs)):
                return False
            own = meta.typedefs[m.declaring]
            if own is None:
                return False
            fields, tys = meta.fields, il.types

            def _instance_field_type(td, name):
                ks = [k for k in meta.type_fields(td)
                      if 0 <= k < len(fields) and fields[k].name == name]
                if len(ks) != 1:                   # unique field row only
                    return None
                f = fields[ks[0]]
                attrs = field_attrs(il, f)
                if (attrs & FA_STATIC) or (attrs & FA_LITERAL):
                    return None
                ti = f.type
                if not (0 <= ti < len(tys)) or tys[ti] is None:
                    return None
                return tys[ti]

            t1 = _instance_field_type(own, f1)
            if t1 is None:
                return False
            try:
                midi = il.td_of_ty(t1)
            except Exception:
                return False
            if not isinstance(midi, int) or not (0 <= midi < len(meta.typedefs)):
                return False
            mid = meta.typedefs[midi]
            if mid is None:
                return False
            t2 = _instance_field_type(mid, f2)
            if t2 is None:
                return False
            try:
                mid2i = il.td_of_ty(t2)
            except Exception:
                return False
            if not isinstance(mid2i, int) or not (0 <= mid2i < len(meta.typedefs)):
                return False
            mid2 = meta.typedefs[mid2i]
            if mid2 is None:
                return False
            t3 = _instance_field_type(mid2, f3)
            if t3 is None:
                return False
            te = il._type_enum(t3)
            if te not in self._MEMBER_ZERO_REF_TE:
                return False
            if il._closed_type_key(t3) is None:
                return False
            try:
                t3di = il.td_of_ty(t3)
            except Exception:
                t3di = None
            t3td = meta.typedefs[t3di] if isinstance(t3di, int) \
                and 0 <= t3di < len(meta.typedefs) else None
            if t3td is not None:
                if getattr(t3td, 'generic_container', -1) not in (-1, None):
                    return False
                if getattr(t3td, 'is_valuetype', False) or getattr(t3td, 'is_enum', False):
                    return False
                if (getattr(t3td, 'namespace', ''), getattr(t3td, 'name', '')) \
                        == ('System', 'Object'):
                    return False
                # An int conversion means `T == 0` already compiles: firing
                # would be churn, and for bool the right fix is `!x`.
                for cmi in meta.type_methods(t3td):
                    if not 0 <= cmi < len(meta.methods):
                        continue
                    cm = meta.methods[cmi]
                    if cm.name not in ('op_Implicit', 'op_Explicit', 'op_Equality'):
                        continue
                    for p in meta.method_params(cm):
                        pt = tys[p.type] if 0 <= p.type < len(tys) else None
                        if pt is not None and il._type_enum(pt) in self._MEMBER_ZERO_INT_TE:
                            return False
            elif te == 0x12:
                return False                       # CLASS needs a readable row
            return True
        except Exception:
            return False

    def _triple_member_zero_rewrite(self, lines, m=None):
        """`this.<f1>.<f2>.<ref-f3> ==/!= 0` -> `==/!= null` (r36).

        Mask-then-splice like r33/r34/r35 (literals and comments never
        match), with a three-hop metadata chain resolver from the method's
        OWN declaring typedef and the same decoded qword-zero-test gate.
        Local bases, 2-hop/4+ hop chains, non-bare-zero RHS, and every
        primitive / bool / value / Object / generic / int-conversion
        terminal keep today's spelling byte-for-byte.
        """
        try:
            L = getattr(self, 'L', None)
            if L is None or m is None:
                return list(lines)
            il = getattr(L, 'il', None)
            meta = getattr(L, 'meta', None)
            if il is None or meta is None:
                return list(lines)
            masked = []
            in_bc = False
            for st in lines:
                try:
                    mm, in_bc = self._mask_literals(st, in_bc)
                except Exception:
                    mm = st
                masked.append(mm)
            cands = set()
            for mm in masked:
                for cm in self._TRIPLE_MEMBER_ZERO_RX.finditer(mm):
                    cands.add((cm.group(1), cm.group(2), cm.group(3)))
                for cm in self._TRIPLE_MEMBER_ZERO_YODA_RX.finditer(mm):
                    cands.add((cm.group(2), cm.group(3), cm.group(4)))
            if not cands:
                return list(lines)
            if not self._member_zero_native_ok(m):
                return list(lines)
            fire = set()
            for f1, f2, f3 in cands:
                if self._triple_member_zero_is_ref_chain(il, meta, m, f1, f2, f3):
                    fire.add((f1, f2, f3))
            if not fire:
                return list(lines)
            out = list(lines)
            for i, (st, mm) in enumerate(zip(lines, masked)):
                spans = []
                for cm in self._TRIPLE_MEMBER_ZERO_RX.finditer(mm):
                    if (cm.group(1), cm.group(2), cm.group(3)) in fire:
                        spans.append((cm.end() - 1, cm.end()))
                for cm in self._TRIPLE_MEMBER_ZERO_YODA_RX.finditer(mm):
                    if (cm.group(2), cm.group(3), cm.group(4)) in fire:
                        spans.append((cm.start(), cm.start() + 1))
                if not spans:
                    continue
                spans.sort()
                parts, last = [], 0
                for a, b in spans:
                    if a < last:
                        continue
                    parts.append(st[last:a])
                    parts.append('null')
                    last = b
                parts.append(st[last:])
                out[i] = ''.join(parts)
            return out
        except Exception:
            return list(lines)

    # r37: ARRAY-ELEMENT complement of r33-r36 and the bare-identifier rule.
    # Every shipped regex needs `==/!=` IMMEDIATELY after its last field name;
    # a trailing `[<index>]` makes all five miss, so this path is disjoint by
    # construction (see validation_reports/r37_scout/disjoint.json). The index
    # is deliberately NOT captured and never consulted: only the field row's
    # own SZARRAY element metadata decides.
    _ARRAY_ELEM_ZERO_RX = re.compile(
        r'(?<![\w.])this\s*\.\s*([A-Za-z_]\w*)\s*\[[^\]]+\]\s*(==|!=)\s*0(?![\w.])')
    _ARRAY_ELEM_ZERO_YODA_RX = re.compile(
        r'(?<![\w.])0\s*(==|!=)\s*this\s*\.\s*([A-Za-z_]\w*)\s*\[[^\]]+\](?![\w.])')

    def _array_elem_zero_is_ref_field(self, il, meta, m, name):
        """True iff `this.<name>[<index>]` is an element access on the unique
        instance SZARRAY field of m's OWN typedef whose OWN element type (read
        through il.type_from_ptr(field_ty[0])) is a closed, non-generic,
        non-Object, non-value reference with no int conversion operator.

        Static/literal come from the field's real CLI attrs, never the
        unreliable `field_static` stub. No address, owner, method/field name,
        source text, index expression, sample constant, majority, candidate
        order or identity is consulted; a miss declines byte-for-byte.
        """
        try:
            if m is None or not (0 <= m.declaring < len(meta.typedefs)):
                return False
            td = meta.typedefs[m.declaring]
            if td is None:
                return False
            ks = [k for k in meta.type_fields(td)
                  if 0 <= k < len(meta.fields) and meta.fields[k].name == name]
            if len(ks) != 1:                          # unique own field only
                return False
            frow = meta.fields[ks[0]]
            attrs = field_attrs(il, frow)
            if (attrs & FA_STATIC) or (attrs & FA_LITERAL):
                return False
            ty = il.types[frow.type] if 0 <= frow.type < len(il.types) else None
            if ty is None or il._type_enum(ty) != 0x1d:
                return False                          # SZARRAY field only
            elem = il.type_from_ptr(ty[0])
            if elem is None:
                return False
            ete = il._type_enum(elem)
            if ete not in self._MEMBER_ZERO_REF_TE:
                return False                          # string / class / SZARRAY
            if il._closed_type_key(elem) is None:
                return False
            etdi = il.td_of_ty(elem)
            etd = meta.typedefs[etdi] if isinstance(etdi, int) \
                and 0 <= etdi < len(meta.typedefs) else None
            if etd is not None:
                if getattr(etd, 'generic_container', -1) not in (-1, None):
                    return False
                if getattr(etd, 'is_valuetype', False) or getattr(etd, 'is_enum', False):
                    return False
                if (getattr(etd, 'namespace', ''), getattr(etd, 'name', '')) \
                        == ('System', 'Object'):
                    return False
                # An int conversion means `T == 0` already compiles (churn);
                # for bool the right fix is `!x`, never `null`.
                for cmi in meta.type_methods(etd):
                    if not 0 <= cmi < len(meta.methods):
                        continue
                    cm = meta.methods[cmi]
                    if cm.name not in ('op_Implicit', 'op_Explicit', 'op_Equality'):
                        continue
                    for p in meta.method_params(cm):
                        pt = il.types[p.type] if 0 <= p.type < len(il.types) else None
                        if pt is not None and il._type_enum(pt) in self._MEMBER_ZERO_INT_TE:
                            return False
            elif ete == 0x12:
                return False                          # CLASS needs a readable row
            return True
        except Exception:
            return False

    def _array_elem_zero_rewrite(self, lines, m=None):
        """`this.<ref-array-field>[<index>] ==/!= 0` -> `==/!= null` (r37).

        Mask-then-splice like r33-r36 (literals and comments never match),
        with own-typedef field resolution, the real CLI instance gate and the
        same decoded qword-zero-test gate. Bases other than `this`, non-bare
        zero RHS, index shapes outside `[...]`, primitive/bool/value/Object/
        generic/int-conversion element types and methods without a qword zero
        test keep today's spelling byte-for-byte.
        """
        try:
            L = getattr(self, 'L', None)
            if L is None or m is None:
                return list(lines)
            il = getattr(L, 'il', None)
            meta = getattr(L, 'meta', None)
            if il is None or meta is None:
                return list(lines)
            masked = []
            in_bc = False
            for st in lines:
                try:
                    mm, in_bc = self._mask_literals(st, in_bc)
                except Exception:
                    mm = st
                masked.append(mm)
            cands = set()
            for mm in masked:
                for cm in self._ARRAY_ELEM_ZERO_RX.finditer(mm):
                    cands.add(cm.group(1))
                for cm in self._ARRAY_ELEM_ZERO_YODA_RX.finditer(mm):
                    cands.add(cm.group(2))
            if not cands:
                return list(lines)
            if not self._member_zero_native_ok(m):
                return list(lines)
            fire = set()
            for nm in cands:
                if self._array_elem_zero_is_ref_field(il, meta, m, nm):
                    fire.add(nm)
            if not fire:
                return list(lines)
            out = list(lines)
            for i, (st, mm) in enumerate(zip(lines, masked)):
                spans = []
                for cm in self._ARRAY_ELEM_ZERO_RX.finditer(mm):
                    if cm.group(1) in fire:
                        spans.append((cm.end() - 1, cm.end()))
                for cm in self._ARRAY_ELEM_ZERO_YODA_RX.finditer(mm):
                    if cm.group(2) in fire:
                        spans.append((cm.start(), cm.start() + 1))
                if not spans:
                    continue
                spans.sort()
                parts, last = [], 0
                for a, b in spans:
                    if a < last:
                        continue
                    parts.append(st[last:a])
                    parts.append('null')
                    last = b
                parts.append(st[last:])
                out[i] = ''.join(parts)
            return out
        except Exception:
            return list(lines)

    def _null_zero_is_prim(self, tt):
        """True when a declaration spelling provably names a value type."""
        try:
            L = getattr(self, 'L', None)
            if L is None:
                return False
            s = (tt or '').strip()
            import re as _re
            s = _re.sub(r'^global::', '', s).strip()
            if not s or s in ('object', 'System.Object', 'string', 'String', 'System.String'):
                return False
            if s in self._NULL_ZERO_PRIM:
                return True
            if _re.search(r'[<\[(*?&\s]', s):
                return False
            try:
                mp = self._eq_typedef_map()
            except Exception:
                return False
            tdi = mp.get(s)
            if tdi is None:
                return False
            try:
                tdo = L.meta.typedefs[tdi]
            except Exception:
                return False
            return bool(getattr(tdo, 'is_enum', False) or getattr(tdo, 'is_valuetype', False))
        except Exception:
            return False

    # fix 179: `x = 0;` under a declared non-numeric type.
    _ZERO_ASSIGN_RX = re.compile(r'^(\s*)([A-Za-z_]\w*)\s*=\s*0;\s*$')
    _ZERO_DECL_RX = re.compile(
        r'^(\s*)([A-Za-z_][\w.<>\[\], ]*?)\s+([A-Za-z_]\w*)\s*=(?!=|>)')

    def _zero_needs_default(self, tt):
        """True when a declaration spelling provably cannot convert from `0`.

        Stack-slot zeroing renders `= 0` under whatever type the slot
        carries; the DECLARATION path already respells that to `default`
        (`_bare_rhs_needs_default`, fix 97b), but a plain re-assignment of an
        already-declared local was left alone: `awaiter1 = 0;` under
        `UniTask.Awaiter` (a struct) is CS0029, exactly like the declaration
        form. Reference types and non-enum value types cannot convert from
        the int literal; primitives and enums can; unresolvable spellings and
        generic/array/nullable/pointer shapes decline.
        """
        try:
            L = getattr(self, 'L', None)
            if L is None:
                return False
            s = (tt or '').strip()
            import re as _re
            s = _re.sub(r'^global::', '', s).strip()
            if not s or s in ('object', 'System.Object', 'var'):
                return False
            if s in self._NULL_ZERO_PRIM:
                return False
            if _re.search(r'[<\[(*?&\s]', s):
                return False
            try:
                mp = self._eq_typedef_map()
            except Exception:
                return False
            tdi = mp.get(s)
            if tdi is None:
                return False
            try:
                tdo = L.meta.typedefs[tdi]
            except Exception:
                return False
            if getattr(tdo, 'is_enum', False):
                return False
            return True
        except Exception:
            return False

    # fix 185: a metadata arity suffix in a code position (`X`1.M(...)`).
    _ARITY_REF_RX = re.compile(r'([A-Za-z_][\w.]*)`(\d+)\.([A-Za-z_]\w*)\(')

    def _arity_suffix_respell(self, lines):
        """Respell or mark a `Name`N` type reference left in code.

        A shared static body for an instance method on an open generic type
        renders as `EqualityComparer`1.GetHashCode(comparer, value)` -- the
        metadata arity suffix, which is not C# (CS1056, the only parse error
        in the game's `UnityEngine.TextCoreTextEngineModule`). The first
        argument of that call is the folded receiver, so when it is a local
        whose declaration names the same generic type with closed arguments
        (`EqualityComparer<Vector4> comparer7`), that spelling is the same
        type. Anything else (unknown receiver, arity mismatch) drops the
        reference to the `unknown` marker, which the marker rules already
        turn into something that compiles.
        """
        decl = {}
        for st in lines:
            m = self._ZERO_DECL_RX.match(st)
            if not m:
                continue
            name, dt = m.group(3), m.group(2).strip()
            if name in decl and decl[name] != dt:
                decl[name] = None
            else:
                decl.setdefault(name, dt)
        out = list(lines)
        for i, st in enumerate(out):
            if '`' not in st:
                continue
            masked, _ = mask_spans(st, False)
            if '`' not in masked:
                continue          # the suffix is inside a literal/comment
            def _fix(m):
                base, arity, _meth = m.group(1), m.group(2), m.group(3)
                rest = masked[m.end():]
                am = _RX_13.match(rest)
                arg = dict(decl).get(am.group(1)) if am else None
                if arg:
                    short = arg.split('<')[0].strip()
                    if short == base and arg.count('<') and arg.count('>') \
                            and arg[arg.find('<'):].count(',') + 1 == int(arity):
                        return arg + '.' + _meth + '('
                return 'unknown.' + _meth + '('
            out[i] = self._ARITY_REF_RX.sub(_fix, st)
        return out

    def _zero_assign_default(self, lines):
        """Rewrite `x = 0;` to `x = default;` when x's type cannot take `0`.

        Value-preserving: `default` is the zero every one of those types
        starts with. A local declared twice with different spellings declines
        (the pass cannot tell which one is live). Fields, member stores,
        element stores and compound assignments never match -- only a bare
        `name = 0;` line whose declaration is visible in this body.
        """
        decl = {}
        for st in lines:
            m = self._ZERO_DECL_RX.match(st)
            if not m:
                continue
            name, dt = m.group(3), m.group(2).strip()
            if name in decl and decl[name] != dt:
                decl[name] = None      # ambiguous: decline
            else:
                decl.setdefault(name, dt)
        out = list(lines)
        for i, st in enumerate(out):
            m = self._ZERO_ASSIGN_RX.match(st)
            if not m:
                continue
            dt = decl.get(m.group(2))
            if dt and self._zero_needs_default(dt):
                out[i] = '%s%s = default;' % (m.group(1), m.group(2))
        return out

    def _null_zero_rewrite(self, lines, m=None):
        """`X == 0` -> `X == null` for proven reference locals (interface-zero).

        Lift-time root (mi 5694 `AppendFormatHelper`): `GetFormat` returns
        through an indirect `call rax`, so its result temp is untyped with
        int kind; the TEST parks a `'null'` rhs that analyze's kind gate
        re-picks as `'0'` (a None type passes the string-only exemption).
        By render time the temp carries an interface-typed declaration,
        and `Iface == 0` never compiles -- the native was a null test.

        Runs outermost, after the last rename: needs final identifiers
        and final declaration spellings. Fires only when X has exactly
        one declaration spelling (decls, foreach/catch binders and exact
        method-param types all count; clashes decline), that spelling
        resolves to a non-valuetype non-enum non-Object type, no
        `&X`/`ref`/`out`/`in` escape exists, and no store to X carries a
        provably-primitive value (nonzero numerics, `true`/`false`,
        string/char literals, primitive-declared single-identifier RHS;
        lone-`0`, `null` and `default` stores are null-shaped and fine,
        as are unresolvable RHSs). Yoda and `!=` shapes fold in place;
        literals/comments never match (mask-then-splice). Primitives,
        `object`, valuetypes, enums, unresolvable spellings, member
        bases (`a.X`, `X.Y`) and keyword operands keep today's spelling.
        """
        # r33: the `this.<field>` member-field complement. The identifier
        # logic below deliberately declines member bases (its lookbehind),
        # so this pre-pass is disjoint and cannot alter the bare path's
        # candidates. A failure here keeps today's spelling unchanged.
        try:
            lines = self._member_zero_rewrite(lines, m)
        except Exception:
            pass
        # r34: the two-hop nested complement. Disjoint from the single-field
        # rewrite above (its regex needs `this.<field>` immediately followed by
        # ==/!=) and from the bare-identifier path below (lookbehind declines
        # member bases). A failure here keeps today's spelling unchanged.
        try:
            lines = self._nested_member_zero_rewrite(lines, m)
        except Exception:
            pass
        # r35: the namespace-qualified STATIC-field complement. Its regex
        # requires a dotted type base, so it cannot touch r33's `this.<f>`,
        # r34's `this.<f1>.<f2>` or the bare-identifier candidates below.
        try:
            lines = self._static_field_zero_rewrite(lines, m)
        except Exception:
            pass
        # r36: the three-hop nested complement. Its regex needs `.f3` before
        # ==/!=, so it cannot touch r33's `this.<f>`, r34's `this.<f1>.<f2>`,
        # r35's dotted type base or the bare-identifier candidates below.
        # A failure here keeps today's spelling unchanged.
        try:
            lines = self._triple_member_zero_rewrite(lines, m)
        except Exception:
            pass
        # r37: the array-element complement. Its regex needs a trailing
        # `[<index>]` before ==/!=, so it cannot touch r33/r34/r35/r36 or the
        # bare-identifier candidates above. The index is never a decision.
        try:
            lines = self._array_elem_zero_rewrite(lines, m)
        except Exception:
            pass
        try:
            L = getattr(self, 'L', None)
            if L is None or getattr(L, 'il', None) is None:
                return lines
            import re as _re
            masked = []
            in_bc = False
            for st in lines:
                try:
                    mm, in_bc = self._mask_literals(st, in_bc)
                except Exception:
                    mm = st
                masked.append(mm)
            found = {}
            multi = set()

            def _add(nm, ty):
                if not nm or nm in multi:
                    return
                if nm in found:
                    if found[nm] != ty:
                        multi.add(nm)
                        del found[nm]
                    return
                found[nm] = ty

            for mm in masked:
                s = mm.strip()
                dm = self._STUB_DECL_RX.match(s)
                if dm is not None:
                    ty = dm.group(1).strip()
                    try:
                        kw = ty.split()[0] in self._STUB_KEYWORDS
                    except Exception:
                        kw = True
                    if not kw:
                        _add(dm.group(2), ty)
                    continue
                fm = self._STUB_FOREACH_RX.match(s)
                if fm is not None:
                    _add(fm.group(2), fm.group(1).strip())
                    continue
                cm = self._STUB_CATCH_RX.match(s)
                if cm is not None:
                    _add(cm.group(2), cm.group(1).strip())
            try:
                il = self.L.il
                for p in self.L.meta.method_params(m):
                    ty = il.types[p.type] if 0 <= p.type < len(il.types) else None
                    if ty is not None:
                        try:
                            _add(p.name, il.type_name(ty))
                        except Exception:
                            pass
            except Exception:
                pass
            if not found:
                return lines
            cmp_rx = _re.compile(r'(?<![\w.])([A-Za-z_]\w*)\s*(==|!=)\s*0(?![\w.])')
            yoda_rx = _re.compile(r'(?<![\w.])0\s*(==|!=)\s*([A-Za-z_]\w*)(?![\w.])')
            as_rx = _re.compile(r'(?<![\w.])([A-Za-z_]\w*)\s*=(?![=>])(.*);\s*$')
            esc_rx = _re.compile(r'(?:&\s*([A-Za-z_]\w*)|\b(?:ref|out|in)\s+([A-Za-z_]\w*)\b)')
            cand = set()
            for mm in masked:
                for cm in cmp_rx.finditer(mm):
                    if cm.group(1) not in self._NULL_ZERO_KW:
                        cand.add(cm.group(1))
                for cm in yoda_rx.finditer(mm):
                    if cm.group(2) not in self._NULL_ZERO_KW:
                        cand.add(cm.group(2))
            fire = set()
            for nm in cand:
                ty = found.get(nm)
                if ty is None or not self._null_zero_is_ref(ty):
                    continue
                ok = True
                for mm in masked:
                    for em in esc_rx.finditer(mm):
                        if em.group(1) == nm or em.group(2) == nm:
                            ok = False
                            break
                    if not ok:
                        break
                    dm2 = self._STUB_DECL_RX.match(mm.strip())
                    if dm2 is not None and dm2.group(2) == nm:
                        continue
                    fm2 = self._STUB_FOREACH_RX.match(mm.strip())
                    if fm2 is not None and fm2.group(2) == nm:
                        continue
                    cm2 = self._STUB_CATCH_RX.match(mm.strip())
                    if cm2 is not None and cm2.group(2) == nm:
                        continue
                    am = as_rx.match(mm)
                    if am is None or am.group(1) != nm:
                        continue
                    rhs = (am.group(2) or '').strip()
                    if rhs in ('0', 'null') or _re.match(r'default(?!\w)', rhs):
                        continue
                    if rhs in ('true', 'false'):
                        ok = False
                        break
                    if _re.fullmatch(r'-?\d[\w.]*', rhs):
                        ok = False
                        break
                    if rhs and all(c == '\x00' for c in rhs):
                        ok = False
                        break
                    im = _re.fullmatch(r'@?([A-Za-z_]\w*)', rhs)
                    if im is not None:
                        rn = im.group(1)
                        if rn == nm or rn in self._NULL_ZERO_KW or rn == 'null':
                            continue
                        rt = found.get(rn)
                        if rt is None:
                            continue
                        if self._null_zero_is_prim(rt):
                            ok = False
                            break
                if ok:
                    fire.add(nm)
            if not fire:
                return lines
            out = list(lines)
            for i, (st, mm) in enumerate(zip(lines, masked)):
                spans = []
                for cm in cmp_rx.finditer(mm):
                    if cm.group(1) in fire:
                        spans.append((cm.end() - 1, cm.end()))
                for cm in yoda_rx.finditer(mm):
                    if cm.group(2) in fire:
                        spans.append((cm.start(), cm.start() + 1))
                if not spans:
                    continue
                spans.sort()
                parts = []
                last = 0
                for a, b in spans:
                    if a < last:
                        continue
                    parts.append(st[last:a])
                    parts.append('null')
                    last = b
                parts.append(st[last:])
                out[i] = ''.join(parts)
            return out
        except Exception:
            return lines

    def _hoist_shared_tails(self, lines: List[str]) -> List[str]:
        """Kill the `goto` that jumps INTO a sibling/nested block -- illegal
        C# -- by hoisting the label's tail out past the construct it sits in.
        MSVC emits this when a diamond's merge block was inlined into one arm
        and the other arm is left jumping back to it:

            if (!flag1)
            {
                L_181ad286f:
                obj14 = obj1;
            }
            else
            {
                System.Threading.Monitor.Exit(obj7);
                goto L_181ad286f;
            }

        becomes

            if (flag1)
            {
                System.Threading.Monitor.Exit(obj7);
            }
            obj14 = obj1;

        Sound only when every into-block goto to L falls through to the
        hoist point with nothing else executing in between (no statement
        after the goto at any crossed level, no loop/switch/SEH level
        crossed). An emptied label arm collapses into the sibling arm (or a
        bare condition when both arms emptied). Unproven sites are left
        exactly as they are -- an illegal goto is a known, greppable defect;
        a silently wrong hoist is not."""
        for _round in range(200):
            cur_braces: List[int] = []
            stack: List[tuple] = []
            label_of = {}
            gotos = []
            for i, raw in enumerate(lines):
                stack.append(tuple(cur_braces))
                s = raw.strip()
                m = self._LBLDEF_RX.match(s)
                if m:
                    label_of.setdefault(m.group(0)[:-1], i)
                for g in self._GOTO_RX.finditer(s):
                    gotos.append((i, g.group(1)))
                if s == '{':
                    cur_braces.append(i)
                elif s == '}' or s.startswith('} while'):
                    if cur_braces:
                        cur_braces.pop()
            changed = False
            for name, li in sorted(label_of.items()):
                lstack = stack[li]
                if not lstack:
                    continue
                gs = [g for g in gotos if g[1] == name]
                if not gs:
                    continue
                into = []
                same = []
                for gi, _ in gs:
                    gst = stack[gi]
                    if len(lstack) <= len(gst) and gst[:len(lstack)] == lstack:
                        same.append(gi)
                    else:
                        into.append(gi)
                if not into:
                    continue
                arm = lstack[-1]
                ac = _match_brace(lines, arm)
                if ac is None or ac <= 0:
                    continue
                hdr_i = _header_idx(lines, arm)
                hdr = lines[hdr_i].strip() if hdr_i >= 0 else ''
                if _LOOP_HDR_RX.match(hdr) or hdr.startswith('switch') \
                        or hdr in ('try', 'finally') or hdr.startswith('catch') \
                        or hdr.startswith('case') or hdr.startswith('default'):
                    continue
                # another label inside the tail would move with it and its
                # own gotos would dangle; overlapping tails stay put
                if any(self._LBLDEF_RX.match(lines[k].strip())
                       for k in range(li + 1, ac)):
                    continue
                H = _hoist_point(lines, ac)
                dup_ok = False
                if H >= 0 and all(_falls_to(lines, gi, stack[gi], H)
                                  for gi in into):
                    arms_c = _construct_arms(lines, arm)
                    region_start = _header_idx(lines, arms_c[0][0]) \
                        if arms_c else -1
                    # fix 51c: the classic path needs the funnel
                    # just as much as the LCA path (the pass
                    # shipped without classify_into2's
                    # arm_fallthread and a 51-hoist once
                    # unblocked a leaky classic cascade)
                    if region_start >= 0 and not self._funnel_ok(
                            lines, stack, li, ac, region_start, H,
                            into, lstack):
                        # falls_to already proved every into-goto
                        # reaches H cleanly -- only funnel_ok (a
                        # HOISTING-specific concern about OTHER,
                        # non-participant paths leaking into a
                        # MOVED tail) rejected the move; duplication
                        # never touches those paths (todo lead 1a)
                        dup_ok = True
                        region_start = -1
                else:
                    # fix 51: the classic point (from the label's own
                    # arm) is unreachable from some into-goto -- try
                    # the LCA of every participant stack instead
                    H, region_start = self._lca_hoist_plan(lines, stack,
                                                           li, lstack,
                                                           into)
                    if H < 0:
                        dup_ok = self._lca_hoist_plan(
                            lines, stack, li, lstack, into,
                            until_funnel=True)[0] >= 0
                if H < 0 or region_start < 0:
                    # NEW (todo lead 1a): no sound hoist point --
                    # duplicate the tail into each into-goto site
                    # instead of moving it once. `dup_ok` is only
                    # ever set once _falls_to (classic) or
                    # _lca_hoist_plan's own structural+falls_to
                    # checks (LCA) already proved the goto's own
                    # unwind is clean -- the SAME li+1..ac tail
                    # hoisting would have used, at the goto's own
                    # position, is always behaviorally identical to
                    # what the goto already does (nothing else
                    # jumps INTO a goto's own spot); the nested-
                    # label guard above already covers this exact
                    # li+1..ac range. Ground-truthed against
                    # InventoryManager.PickupNewObj, VA
                    # 0x1807018d0 (work/probe_b42_hoist.py).
                    if dup_ok:
                        for k in range(li + 1, ac):
                            if 'goto ' not in lines[k]:
                                continue
                            for g in self._GOTO_RX.finditer(
                                    lines[k].strip()):
                                t = label_of.get(g.group(1))
                                if t is not None and not (li <= t < ac):
                                    dup_ok = False
                    if dup_ok:
                        dtail = [lines[k] for k in range(li + 1, ac)
                                 if lines[k].strip()]
                        # hardening (still fix 56): a tail containing
                        # its OWN try/finally/catch (e.g. a
                        # Monitor.Enter guard region) must not be
                        # duplicated -- a second occurrence of the
                        # guard shape elsewhere in the method
                        # corrupts an UNRELATED dead-arm collapse at
                        # an entirely different position in the SAME
                        # method (live, disasm-confirmed:
                        # XmlDownloadManager's async MoveNext, VA
                        # 0x18235e500 -- a valid `if/else if/else`
                        # guard chain degenerated into a dangling
                        # `else if` with no `if` once a second
                        # Monitor.Enter region existed). Leave these
                        # as an honest goto until that separate
                        # interaction is root-caused.
                        if any(ln.strip() in ('try', 'finally')
                               or ln.strip().startswith('catch')
                               for ln in dtail):
                            continue
                        # fix 56 (todo lead 1a-a): every copy is the
                        # SAME text, so a tail-local decl (`obj4 = ...`)
                        # re-declares the identical token in each copy
                        # -- legal C# (each copy sits in its own block
                        # scope) but it breaks every later single-
                        # assignment-only pass (_singleton_cse,
                        # _value_cse: `assigns[tok] != 1` now sees 2+
                        # and drops the token from folding ENTIRELY,
                        # not partially) -- root cause of the 108->324
                        # InventoryManager.AssignTemplates balloon that
                        # motivated the old 24-line cap this replaces
                        # (VA 0x1806faf40, work/probe_b48_relift.py).
                        # Mint each copy its own fresh number for every
                        # token declared ONLY inside the tail (one
                        # never read outside [li+1, ac) pre-
                        # duplication); a token also read outside the
                        # tail (an outer singleton fetch the tail
                        # merely reads) names one shared value and
                        # stays untouched.
                        outside_toks = set()
                        for oi, ln in enumerate(lines):
                            if li + 1 <= oi < ac:
                                continue
                            outside_toks.update(self._LOC_RX.findall(ln))
                        local_toks = []
                        seen = set()
                        for ln in dtail:
                            for tok in self._LOC_RX.findall(ln):
                                if tok in seen or tok in outside_toks:
                                    continue
                                seen.add(tok)
                                local_toks.append(tok)
                        # Alpha-renaming the same value must preserve its
                        # existing facts. Keep each map separate (and thus its
                        # lookup precedence); never infer from the new RHS.
                        fact_maps = (self._var_types,
                                     getattr(self.L, '_var_types', {}),
                                     getattr(self.L, '_type_hints', {}))
                        blocked = getattr(self.L, '_gp_blocked', set())
                        reserved = set(blocked)
                        for facts in fact_maps:
                            reserved.update(facts)
                        method = getattr(self.L, '_current_method', None)
                        if method is not None:
                            reserved.update(safe_ident(p.name) for p in
                                            self.L.meta.method_params(method))
                        maxnum = {}
                        for ln in lines:
                            for tok in self._LOC_RX.findall(ln):
                                pre = tok.rstrip('0123456789')
                                n = int(tok[len(pre):])
                                if n > maxnum.get(pre, 0):
                                    maxnum[pre] = n
                        into_set = set(into)
                        out = []
                        for k, raw in enumerate(lines):
                            if k not in into_set:
                                out.append(raw)
                                continue
                            if not local_toks:
                                out.extend(dtail)
                                continue
                            ren = {}
                            for t in local_toks:
                                pre = t.rstrip('0123456789')
                                maxnum[pre] = maxnum.get(pre, 0) + 1
                                fresh = '%s%d' % (pre, maxnum[pre])
                                while fresh in reserved:
                                    maxnum[pre] += 1
                                    fresh = '%s%d' % (pre, maxnum[pre])
                                reserved.add(fresh)
                                ren[t] = fresh
                                for facts in fact_maps:
                                    if t in facts:
                                        facts[fresh] = facts[t]
                                if t in blocked:
                                    blocked.add(fresh)
                            out.extend(
                                self._LOC_RX.sub(
                                    lambda mm: ren.get(mm.group(1),
                                                        mm.group(1)), ln)
                                for ln in dtail)
                        lines = out
                        changed = True
                        break
                    continue
                # fix 51a: a goto inside the tail must not target a
                # label that stays inside the hoisted-over region --
                # the moved goto would jump backward into a block (a
                # newly minted into-block goto)
                tailgoto_bad = False
                for k in range(li + 1, ac):
                    if 'goto ' not in lines[k]:
                        continue
                    for g in self._GOTO_RX.finditer(lines[k].strip()):
                        t = label_of.get(g.group(1))
                        if t is not None and region_start <= t < H \
                                and not li <= t < ac:
                            tailgoto_bad = True
                if tailgoto_bad:
                    continue
                tail = [lines[k] for k in range(li + 1, ac) if lines[k].strip()]
                drop = set(into)
                drop.add(li)
                drop.update(range(li + 1, ac))
                ins_at_h = (['%s:' % name] if same else []) + tail
                ins_at_hdr = []
                drop_hdr = set()
                if all(k in drop or not lines[k].strip()
                       for k in range(arm + 1, ac)):
                    plan = self._collapse_arm(lines, stack, arm, ac, hdr_i, hdr, drop)
                    if plan is not None:
                        ins_at_hdr = plan[0] or []
                        drop_hdr = plan[1]
                out = []
                h_done = hdr_done = False
                for k, raw in enumerate(lines):
                    if k == hdr_i and ins_at_hdr and not hdr_done:
                        out.extend(ins_at_hdr)
                        hdr_done = True
                    if k == H and ins_at_h and not h_done:
                        out.extend(ins_at_h)
                        h_done = True
                    if k in drop or k in drop_hdr:
                        continue
                    out.append(raw)
                if not h_done:
                    out.extend(ins_at_h)
                if not hdr_done:
                    out.extend(ins_at_hdr)
                lines = out
                changed = True
                break
            if not changed:
                break
        return lines

    def _funnel_ok(self, lines, stack, li, ac, region_start, H, into,
                   lstack):
        """Fix 51 funnel (v4, the spine model): after hoisting the tail
        (li, ac) to H, every path that falls out of the hoisted-over
        region must already have executed the tail -- passed the label
        or one of the dropped gotos. The participants are the last
        statement of their chains at every level (_falls_to and the
        label-side checks guarantee it), so inside a participant arm
        everything before the carrying LINK construct funnels into it.
        Only the link's own arms can leak: a non-participant link arm
        that can fall exits the region without the tail; a no-else or
        loop/switch/SEH link bypasses or exits past a participant it
        holds. Arms inside the tail move with it."""
        parts = [li] + list(into)
        # fix 51f: a single `return;` hoisted to the end of the
        # statement list is sound for every path -- falling out of the
        # region and executing it is identical to the implicit
        # fall-off-the-end those paths had before
        tail = [k for k in range(li + 1, ac) if lines[k].strip()]
        if len(tail) == 1 and lines[tail[0]].strip() == 'return;' \
                and all(not lines[k].strip()
                        for k in range(H, len(lines))):
            return True

        def on_lp(pos):
            return (li > pos and pos < H and pos < len(stack)
                    and stack[pos][:len(lstack)] == lstack)

        def container_ok(lo, hi, parts_here):
            k = lo
            while k < hi:
                if lines[k].strip() != '{':
                    k += 1
                    continue
                arms = _construct_arms(lines, k)
                if not arms:
                    return False
                if arms[-1][1] < hi - 1:
                    k = arms[-1][1] + 1     # pre-link: funnels ahead
                    continue
                # the link: the last statement of this arm
                hdr_i = _header_idx(lines, arms[0][0])
                hdr = lines[hdr_i].strip() if hdr_i >= 0 else ''
                holds_part = any(arms[0][0] <= p <= arms[-1][1]
                                 for p in parts_here)
                if holds_part:
                    if _LOOP_HDR_RX.match(hdr) or hdr.startswith('switch') \
                            or hdr in ('try', 'finally') \
                            or hdr.startswith('catch'):
                        return False    # bypass/normal exit skips it
                    ce = arms[-1][1] + 1
                    if hdr.startswith('if') and len(arms) == 1 \
                            and not on_lp(ce):
                        return False    # false path bypasses it
                for a2, c2 in arms:
                    if a2 > li and c2 < ac:
                        continue        # inside the tail: moves with it
                    sub = [p for p in parts_here if a2 <= p <= c2]
                    if sub:
                        if not container_ok(a2 + 1, c2, sub):
                            return False
                    elif _can_fall(lines, a2):
                        return False
                return True
            return True                     # participant line is last

        return container_ok(region_start, H, parts)

    def _lca_hoist_plan(self, lines, stack, li, lstack, into,
                        until_funnel=False):
        """Fix 51: hoist point for the goto-convergence case the
        classic point (the label's own arm) cannot serve -- the end of
        the smallest construct containing the label AND every
        into-goto, with the strict funnel validated. Returns
        (H, region_start) or (-1, -1); region_start bounds the fix-51a
        tail-goto guard. until_funnel=True (todo lead 1a) stops right
        before the funnel_ok call and returns the structurally-clean,
        falls_to-proven H anyway -- funnel_ok is a HOISTING-specific
        check (do OTHER, non-participant paths leak into a MOVED
        tail?) that the tail-duplication fallback doesn't need."""
        n = len(lstack)
        parts = [li] + list(into)
        ac = _match_brace(lines, lstack[-1])
        for lvl in range(n - 1, -1, -1):
            arm = lstack[lvl]
            arms_c = _construct_arms(lines, arm)
            if not arms_c:
                return -1, -1
            E = arms_c[-1][1] + 1
            hdr_i = _header_idx(lines, arms_c[0][0])
            if hdr_i < 0:
                return -1, -1
            if not all(hdr_i < gi < E and any(b in stack[gi]
                                              for b, _ in arms_c)
                       for gi in into):
                continue
            for lv in range(n - 2, lvl - 1, -1):
                inner = _construct_arms(lines, lstack[lv + 1])
                if not inner:
                    return -1, -1
                outer_close = _match_brace(lines, lstack[lv])
                for k in range(inner[-1][1] + 1, outer_close):
                    s = lines[k].strip()
                    if s and s not in ('{', '}', 'else'):
                        return -1, -1
            for lv in range(n - 1, lvl - 1, -1):
                hi = _header_idx(lines, lstack[lv])
                h = lines[hi].strip() if hi >= 0 else ''
                if _LOOP_HDR_RX.match(h) or h.startswith('switch') \
                        or h in ('try', 'finally') or h.startswith('catch'):
                    return -1, -1
            H = E
            if not all(_falls_to(lines, gi, stack[gi], H) for gi in into):
                return -1, -1
            if until_funnel:
                return H, hdr_i
            # fix 51c: region-wide funnel (v2)
            if not self._funnel_ok(lines, stack, li, ac, hdr_i, H,
                                    into, lstack):
                return -1, -1
            return H, hdr_i
        return -1, -1

    def _collapse_arm(self, lines, stack, arm, ac, hdr_i, hdr, drop=()):
        """The label arm emptied; fold the if/else construct it sat in down
        to the arm that kept content, or to a bare condition when both arms
        emptied. Returns (ins_lines, drop_set) or None to leave the (valid
        but empty) shape alone. `drop` is the caller's own drop set (label
        line + hoisted tail + every into-goto) -- an else-arm being copied
        out whole as the new collapsed body must not carry along a goto this
        same round is deleting; its label would already be gone."""
        def cond_of(h):
            return h[4:-1].strip() if h.startswith('if (') and h.endswith(')') \
                else None

        if hdr.startswith('if ('):
            cond = cond_of(hdr)
            if cond is None:
                return None
            j = ac + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].strip() == 'else':
                k = j + 1
                while k < len(lines) and not lines[k].strip():
                    k += 1
                if k < len(lines) and lines[k].strip() == '{':
                    ec = _match_brace(lines, k)
                    if ec is not None and ec > k:
                        ebody = [lines[t] for t in range(k + 1, ec)
                                 if lines[t].strip() and t not in drop]
                        if ebody:
                            if cond.startswith('!(') and cond.endswith(')'):
                                newcond = cond[2:-1].strip()
                            elif cond.startswith('!'):
                                newcond = cond[1:].strip()
                            else:
                                newcond = '!(%s)' % cond
                            if not newcond:
                                return None
                            return (['if (%s)' % newcond, '{'] + ebody + ['}'],
                                    set(range(hdr_i, ec + 1)))
                        return ([] if cond in ('true', 'false') else ['%s;' % cond],
                                set(range(hdr_i, ec + 1)))
                    return None
                return None
            return ([] if cond in ('true', 'false') else ['%s;' % cond],
                    set(range(hdr_i, ac + 1)))
        if hdr == 'else':
            tc = hdr_i - 1
            while tc >= 0 and not lines[tc].strip():
                tc -= 1
            if tc < 0 or lines[tc].strip() != '}':
                return None
            st = stack[tc]
            to = st[-1] if st else -1
            if to < 0 or to >= ac:
                return None
            th_i = _header_idx(lines, to)
            th = lines[th_i].strip() if th_i >= 0 else ''
            cond = cond_of(th)
            if cond is None:
                return None
            tbody = [lines[t] for t in range(to + 1, tc) if lines[t].strip()]
            if tbody:
                return (None, set(range(hdr_i, ac + 1)))
            return ([] if cond in ('true', 'false') else ['%s;' % cond],
                    set(range(th_i, ac + 1)))
        return None

    _IMPURE = re.compile(r'[\w\]\)]\s*\(')
    # klass loads are call-shaped but side-effect free: a dead materialization
    # of a getClass()/typeof() read may drop (receivers may carry `[i - 1]`)
    # fix 72d: typeof(...).member chains (the blob register load,
    # a named static read) are pure too -- a bare typeof was the
    # only accepted spelling, so every dead
    # `objN = typeof(X).__static_fields;` spill survived all three
    # dead-store drops. Member chains only -- no calls, no indexers.
    # packed SIMD constant-pool loads (`(float2)(0.0f, 1.0f)`, the only
    # packed spelling the lifter emits) are pure construction over
    # literals: an unread one drops like any dead load. Paren-free args
    # only, mirroring the typeof carve-out above -- a later pass may
    # substitute a call into the args, and erasing that call with the
    # dead store would drop a real effect.
    _PURE_LOAD_RX = re.compile(
        r'^(?:[\w.\[\] +-]+\.getClass\(\)'
        r'|typeof\([^()]*\)(?:\.(?:<>)*[A-Za-z_]\w*)*'
        r'|\(float2\)\([^()]*\))$')

    _RHS_TEXT_RX = re.compile(r'=\s*(.*);\s*$')
