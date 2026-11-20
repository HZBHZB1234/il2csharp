from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.cfg import _LIT_RX, _in_string

# Inline `re.<fn>("literal", ...)` calls hoisted to compiled patterns:
# `re` caches 512 patterns, and a lift feeds it 300+ distinct literals,
# so the cache thrashed (re._compile: 17.2 s / 433 k calls / 21 k real
# compilations over 250 lifted methods). `re.sub(p, r, s, c, f)` IS
# `_compile(p, f).sub(r, s, c)`, so these are the same calls.
_RX_1 = re.compile(r'^([A-Za-z_]\w*) = (.+);$')
_RX_2 = re.compile(r'^(?:[\w.<>\[\],? ]+ )?([A-Za-z_]\w*) = (.+);$')
_RX_3 = re.compile(r'^\s*(?:[A-Za-z_][\w.]*\s+)?(\w+) = (typeof\([^)]*\));')
_RX_4 = re.compile(r'^(\s*)(if|while) \((.*)\)\s*$')
_RX_5 = re.compile(r'^(\s*)return (.*);\s*$')
_RX_6 = re.compile(r'("[^"\\]*(?:\\.[^"\\]*)*")')
_RX_7 = re.compile(r'\b(flag\d+) = \(([^?]+?) \? 1 : 0\);$')
_RX_8 = re.compile(r'\bbool (flag\d+) = \(([^?]+?) \? 1 : 0\);$')
_RX_9 = re.compile(r'\bbool (flag\d+) = ([^?]+?) \? 1 : 0;$')
_RX_10 = re.compile(r'\b(flag\d+) = ([^?]+?) \? 1 : 0;$')
_RX_11 = re.compile(r'\b(flag\d+) = 0;$')
_RX_12 = re.compile(r'\bbool (flag\d+) = 0;$')
_RX_13 = re.compile(r'\b(flag\d+) = 1;$')
_RX_14 = re.compile(r'\bbool (flag\d+) = 1;$')
_RX_15 = re.compile(r'\b(flag\d+) != 0\b')
_RX_16 = re.compile(r'\b(flag\d+) == 0\b')
_RX_17 = re.compile(r'(?<![\w.>)\]])\(([\w.]+)\)\.')
_RX_18 = re.compile(r'^return \(([^?]+?) \? 1 : 0\);$')
_RX_19 = re.compile(r'^([A-Za-z_]\w*)\s*=\s*(.+);$')
_RX_20 = re.compile(r'^[A-Za-z_]\w*$')
_RX_21 = re.compile(r'\*\(((?:obj|num|flag|real)\d+) \+')
_RX_22 = re.compile(r'[<>!=]')
_RX_23 = re.compile(r'flag\d+')
_RX_24 = re.compile(r'([A-Za-z_]\w*)\s*$')


class _LateDecompiler:
    """Late-bound stand-in for il2cpp.dec.Decompiler.

    This module is imported while il2cpp.dec is still initialising, so the
    class is looked up on first attribute use rather than at import time.
    """

    def __getattr__(self, name):
        from il2cpp.dec import Decompiler as _D
        return getattr(_D, name)

    def __setattr__(self, name, value):
        from il2cpp.dec import Decompiler as _D
        setattr(_D, name, value)


Decompiler = _LateDecompiler()

class _SugarMixin:
    def _image_table_fold(self, lines: List[str]) -> List[str]:
        """`*(&data_180000000 + i*4 + T) + &data_180000000` is the runtime's
        RVA function-table idiom: the il2cpp-section tables (invoker/thunk
        pointer arrays) hold rel32 offsets the code reads and rebases to a
        VA. The double-base dance collapses to one named table access; the
        index arithmetic stays exactly as composed."""
        out = []
        for s in lines:
            m = self._IMG_TABLE_RX.search(s)
            if m:
                va = 0x180000000 + int(m.group(2), 16)
                s = s[:m.start()] + '*(data_%x + %s)' % (va, m.group(1)) + s[m.end():]
            out.append(s)
        return out

    @staticmethod
    def _isinst_arm(lines, idx):
        """The `{...}` arm that follows the condition at `idx`, as a tuple of
        statements, or None when there is no block. Braces are counted on the
        statement text (the diamond's arms are plain C# blocks at this point).
        """
        if idx + 1 >= len(lines) or lines[idx + 1].strip() != '{':
            return None
        depth = 0
        for k in range(idx + 1, len(lines)):
            depth += lines[k].count('{') - lines[k].count('}')
            if depth == 0:
                return tuple(s.strip() for s in lines[idx + 2:k])
        return None

    # A TYPED local declaration with a side-effect-free guard RHS. Bare
    # assignments are NOT declarations -- dropping one would remove a real
    # write to an outer local -- and a call's result is an effect.
    _ISINST_GUARD_DECL = re.compile(
        r'^[A-Za-z_][\w.<>,\[\]? ]*\s+([A-Za-z_]\w*)\s*=\s*'
        r'(?:[A-Za-z_][\w.]*\.getClass\(\)(?:\.typeHierarchy)?|'
        r'typeof\([^)]*\)\.typeHierarchyDepth|'
        r'\*\([^;]*\+ 0x0\))\s*;$')

    @classmethod
    def _isinst_core(cls, lines, arm):
        """The arm's fall-through outcome: the arm with GUARD declarations
        dropped, but only when the local's SOLE mention in that arm is the
        declaration itself (C# block scope). A guard that any statement in the
        same arm reads is a real effect and keeps the arm distinct, so the two
        arms then fail convergence. The `lines` argument is kept for the
        symmetrical whole-body check the caller applies when dropping.
        """
        core = []
        for s in arm:
            m = cls._ISINST_GUARD_DECL.match(s)
            if m:
                name = m.group(1)
                rx = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(name))
                if sum(1 for ln in arm if rx.search(ln)) == 1:
                    continue                  # sole mention is the declaration
            core.append(s)
        return tuple(core)

    def _isinst_diamond_fold(self, lines: List[str]) -> List[str]:
        """The two literal forms of the same native `isinst` diamond whose
        klass was never materialized into a link (audit-other-bucket-r9 §2.2):

          * `recv.getClass()` is STILL inline in both reads;
          * the klass pointer is read from a reference header (`*(base+0x0)`)
            and probed at 0x130 / 0xc8 with the same T.

        These are real IL2CPP class-hierarchy reads, so the fold is legal, but
        only when the proof obligations are all present:
          1. ONE klass expression is shared by the depth compare and the
             hierarchy probe (same receiver text, or the same header deref);
          2. the probe's T is the depth compare's T (`same_t`);
          3. both mismatch arms have the SAME fall-through outcome after dead
             guard declarations are removed;
          4. only declarations whose sole mention is themselves are dropped.
        A raw deref through a local whose definition is NOT a proved header
        read, a mixed polarity (`==` probe), a negated depth, a generic-shared
        receiver and a differing T all decline byte-identically.
        """
        n = len(lines)
        edits = {}
        for i, s in enumerate(lines):
            if 'typeHierarchyDepth' not in s or ' < ' not in s:
                continue
            q0 = _RX_4.match(s)
            if q0 is None:
                continue
            cond = q0.group(3).strip()
            # FULL condition match: a `!(depth < T.depth)` gate is the OPPOSITE
            # (the `is` arm), not a fail check, and a search() here would
            # silently drop its `!`. Same for `>=` and any compound condition.
            d = self._IDEEP_RX.fullmatch(cond)
            if d:
                recv, t = d.group(1), d.group(2)
                klass = '%s.getClass()' % recv
                # `recv` must be a stable reference expression: a local, a
                # field path or an index, never a call / raw pointer expr.
                if '(' in recv or '*' in recv:
                    continue
            else:
                d = self._RAWDEPTH_RX.fullmatch(cond)
                if not d:
                    continue
                klass, t = d.group(1), d.group(2)
                m = re.match(r'^\*\((\S+) \+ 0x0\)$', klass)
                if not m:
                    continue
                recv = m.group(1)
                if '(' in recv or '*' in recv:
                    continue
            # the RHS type identity must be the literal `typeof(T)` the native
            # code loaded; a bare identifier may be a shared generic variable,
            # and a generic spelling has no proved klass identity here.
            if not t.startswith('typeof(') or '<' in t or '>' in t:
                continue
            if '<' in recv or '>' in recv or '?' in recv:
                continue
            # obligation 2: the probe must name that exact klass and that T.
            ppat = (r'\*\(' + re.escape(klass) +
                    r'\.typeHierarchy \+ ' + re.escape(t) +
                    r'\.typeHierarchyDepth(?:\s*&\s*0x[0-9a-fA-F]+(?:/\*z\*/))?'
                    r'\*8 - 0x8\) != ' + re.escape(t))
            probed = None
            for j in range(i + 1, min(n, i + 24)):
                q = _RX_4.match(lines[j])
                if q is None or 'typeHierarchy' not in q.group(3):
                    continue
                pcond = q.group(3).strip()
                if re.fullmatch(ppat, pcond):
                    probed = j
                    break
                # the header-deref probe wraps the klass in one more deref
                if klass.startswith('*('):
                    alt = ppat.replace(re.escape(klass) + r'\.typeHierarchy',
                                       r'\*\(' + re.escape(klass) +
                                       r' \+ 0xc8\)')
                    if re.fullmatch(alt, pcond):
                        probed = j
                        break
            if probed is None:
                continue
            # obligation 3: the two mismatch arms converge on one outcome.
            a1, a2 = self._isinst_arm(lines, i), self._isinst_arm(lines, probed)
            if a1 is None or a2 is None:
                continue
            if self._isinst_core(lines, a1) != self._isinst_core(lines, a2):
                continue
            if i in edits or probed in edits:
                continue
            edits[i] = '!({recv} is {ty})'.format(recv=recv, ty=t[7:-1]
                                                   if t.startswith('typeof(')
                                                   else t)
            edits[probed] = edits[i]
        if not edits:
            return lines
        out = []
        for idx, s in enumerate(lines):
            if idx not in edits:
                out.append(s)
                continue
            m = _RX_4.match(s)
            if m is None:
                return lines                  # never rewrite a non-condition
            out.append('%s%s (%s)' % (m.group(1), m.group(2), edits[idx]))
        # obligation 4: drop only declarations whose sole surviving mention
        # is the declaration itself (the existing pass below applies the same
        # test to its own link temps).
        rx_decl = re.compile(
            r'^\s*(?:[A-Za-z_][\w.]*(?:<[^=]*?>)?(?:\[\d*\])*(?:\* )?)?'
            r'([A-Za-z_]\w*) = (?:[A-Za-z_][\w.]*\.getClass\(\)|'
            r'\*\(\*\([\w.\[\]]+ \+ 0x0\)(?: \+ 0x0)?\)|'
            r'typeof\([^)]*\)\.typeHierarchyDepth);$')
        names = set()
        for s in out:
            m = rx_decl.match(s)
            if m:
                names.add(m.group(1))
        if names:
            drop = set()
            for name in names:
                rx = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(name))
                if sum(1 for ln in out if rx.search(ln)) <= 1:
                    drop.add(name)
            if drop:
                drx = re.compile(
                    r'^\s*(?:[A-Za-z_][\w.]*(?:<[^=]*?>)?(?:\[\d*\])*(?:\* )?)?(%s) = '
                    % '|'.join(re.escape(d) for d in sorted(drop)))
                out = [s for s in out if not drx.match(s)]
        return out

    def _is_sugar(self, lines: List[str]) -> List[str]:
        """The inlined il2cpp IsInst fast path: a depth pre-check
        (`objType.typeHierarchyDepth < typeof(T).typeHierarchyDepth`, taken
        when definitely-not-T) and the hierarchy check
        (`objType.typeHierarchy[T.depth - 1] != typeof(T)`). With the
        `klass = recv.getClass()` link both become `recv is T`."""
        lines = self._isinst_diamond_fold(lines)
        link = {}
        tlink = {}
        for s in lines:
            m = self._GETCLASS_RX.match(s)
            if m:
                link[m.group(1)] = m.group(2)
            m = _RX_3.match(s)
            if m:
                tlink[m.group(1)] = m.group(2)[7:-1]

        def ty_of(t: str) -> str:
            # the is-RHS is a type name, not a typeof() expression
            if t.startswith('typeof(') and t.endswith(')'):
                return t[7:-1]
            return tlink.get(t, t)

        def same_t(a: str, b: str) -> bool:
            if a.startswith('typeof('):
                a = a[7:-1]
            if b.startswith('typeof('):
                b = b[7:-1]
            return a == b or tlink.get(a) == tlink.get(b)

        def rw_cond(c: str) -> str:
            m = self._DEPTH_RX.search(c)
            if m:
                k = link.get(m.group(1), m.group(1))
                return c[:m.start()] + '!(%s is %s)' % (k, ty_of(m.group(2))) + c[m.end():]
            m = self._HIER_RX.search(c)
            if m and same_t(m.group(2), m.group(3)):
                k = link.get(m.group(1), m.group(1))
                return c[:m.start()] + '!(%s is %s)' % (k, ty_of(m.group(2))) + c[m.end():]
            return c

        out = []
        for s in lines:
            if '.typeHierarchyDepth' not in s and '.typeHierarchy ' not in s:
                out.append(s)
                continue
            m = _RX_4.match(s)
            if m:
                out.append('%s%s (%s)' % (m.group(1), m.group(2),
                                          rw_cond(m.group(3))))
                continue
            m = _RX_5.match(s)
            if m and ('typeHierarchy' in m.group(2)):
                out.append('%sreturn %s;' % (m.group(1), rw_cond(m.group(2))))
                continue
            out.append(s)
        # a rewritten condition no longer names the link temps: drop the
        # `objN = recv.getClass();` / `objN = typeof(T);` decls whose only
        # remaining occurrence is the declaration itself
        drops = set()
        for t in set(link) | set(tlink):
            tr = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(t))
            if sum(1 for s in out if tr.search(s)) <= 1:
                drops.add(t)
        if drops:
            drx = re.compile(r'^\s*(?:[A-Za-z_][\w.]*(?:<[^=]*?>)?(?:\[\d*\])*(?:\* )?)?(%s) = '
                             % '|'.join(re.escape(d) for d in sorted(drops)))
            out = [s for s in out if not drx.match(s)]
        return out

    # fix 72b: closure-class members start with `<>` (`<>9__1_0`, the
    # `<>c` singleton `<>9`) -- `\w+` never matched them, so a named
    # delegate-cache store was never marked seen and its byte-cast
    # twin (fix 72c) always survived.
    _SF_NAMED_RX = re.compile(
        r'^\s*(typeof\([^)]*\)|[\w.]+)\.((?:<>)*\w+) = (.*);\s*$')
    _SF_BLOB_RX = re.compile(
        r'^\s*((?:typeof\([^)]*\)|[\w.]+)\.__static_fields)(?: \+ (0x[0-9a-f]+|\d+))? = (.*);\s*$')
    # fix 72c: the same twin through the residual-pointer render --
    # the store's address composed through an ADD, so `_render`'s
    # `*(E + N)` spelling became `((byte*)BLOB + N)[0] = v;`
    # (1,403 sites, most of them the __c delegate-cache slot).
    _SF_BCAST_RX = re.compile(
        r'^\s*\(\(byte\*\)((?:typeof\([^)]*\)|[\w.<>]+)\.__static_fields)'
        r'(?: \+ (0x[0-9a-f]+|\d+))?\)\[0\] = (.*);\s*$')
    # fix 72d: the twin's spelling AT DEDUPE TIME is the star-deref
    # store (renamed_locals mints it, _render re-spells it into the
    # byte-cast form at the very end) -- the spelling the original
    # blob regex and the byte-cast regex both miss.
    _SF_BSTAR_RX = re.compile(
        r'^\s*\*\(((?:typeof\([^)]*\)|[\w.<>]+)\.__static_fields)'
        r'(?: \+ (0x[0-9a-f]+|\d+))?\) = (.*);\s*$')

    _CLSINIT_IF_RX = re.compile(
        r'^\s*if \(!?\(?'
        r'((?:typeof\([^)]*\)|[\w.]+)\.initialized'
        r'|\*\((?:obj|num|flag|real)\d+ \+ (?:0xe4|224)\))'
        r'\s*(==|!=)\s*((?:obj|num|flag|real)\d+|0)'
        r'\)?\)?\s*$')
    _CLSINIT_IF2_RX = re.compile(
        r'^\s*if \(!?\(?((?:obj|num|flag|real)\d+)'
        r'\s*(==|!=)\s*'
        r'((?:typeof\([^)]*\)|[\w.]+)\.initialized)'
        r'\)?\)?\s*$')
    _CLSINIT_BODY_RX = re.compile(
        r'^(?:[\w.]+ = )?il2cpp_runtime_class_init\((?:[\w.]+|typeof\([^)]*\))\);$')
    # dead register copies and hoisted klass loads MSVC schedules inside the
    # guard block (both side-effect-free; the block's only live effect is
    # the class-init call itself)
    _CLSINIT_COPY_RX = re.compile(
        r'^(?:obj|num|flag|real)\d+ = (?:(?:obj|num|flag|real)\d+|typeof\([^)]*\));$')
    # a stray `objN = il2cpp_runtime_class_init(...)` outside a stripped
    # guard: the helper returns the klass, so the assignment reads as a
    # plain klass load (which _drop_dead_locals removes once unused)
    _CLSINIT_ASSIGN_RX = re.compile(
        r'^(?:(object|Type)\s+)?(\w+) = il2cpp_runtime_class_init'
        r'\((?:typeof\(([^)]*)\)|([\w.]+))\);$')

    # fix 61c: a 16-bit zero-extension now spells its own mask, so the
    # identity strip has to know both widths. fix 68: the strip itself
    # moved off a character-class regex onto _bzext_strip's balanced-
    # paren walk -- see its docstring, and work/patch_b68_bzext.py.
    _BZEXT_ANCHOR_RX = re.compile(r' & 0xFF(?:FF)?/\*z\*/')
    _BZEXT_KW = frozenset(('if', 'while', 'switch', 'for', 'foreach',
                          'using', 'lock', 'catch', 'fixed'))

    @staticmethod
    def _bzext_strip(s):
        """Zero-extension of a byte is the identity (`b & 0xFF == b`
        for both byte and bool in C#); strip the `/*z*/`-marked mask
        wherever it survives. Two shapes (batch 58 sizing, work/
        census_b68_bzext.py): WRAPPED -- il2csharp.py's `_mk` always
        builds the mask as `(%s & %s/*z*/)`, so a close paren
        immediately follows the marker by construction whenever that
        wrapper is still there -- and BARE -- no wrapper at all,
        because the renderer's own precedence logic (fix 61a) already
        knew none was needed (`x = ok & 0xFF/*z*/;`).
        For the wrapped shape, walk backward from the close paren to
        its TRUE match (nesting-aware, so a call/cast/indexer inside
        the masked expression is transparent to it) rather than
        assuming the first close paren after the marker belongs to
        the mask, then refuse to touch that pair (falling back to
        deleting the marker text alone) whenever it is NOT actually
        the mask's own droppable wrapper: (1) the span between the
        parens holds a top-level comma, or goes negative-depth on a
        stray literal paren -- an enclosing call/group with sibling
        arguments whose own wrapper was already dropped, e.g.
        `Resize(a, b, x & 0xFF/*z*/)` (fix 68); or (2) -- fix 68b,
        found by a unit test, not a build -- what immediately
        PRECEDES the open paren is itself a required delimiter: an
        identifier/`)`/`]`/`>` touching it with no space is call/
        indexer/generic-close syntax, and whitespace then one of
        if/while/switch/for/foreach/using/lock/catch/fixed is a
        statement condition -- both grammatically MANDATORY parens
        that a single-content mask (no comma to catch it under (1))
        can leave looking exactly like a droppable wrapper, e.g.
        `while (canceled & 0xFF/*z*/)`. `return (`/`throw (` end in
        a keyword too but are checked by name and left OPTIONAL --
        C# never requires those parens. String/char literals are
        blanked (length-preserving) before any of this -- a real
        corpus line has a literal `(` inside a string argument that
        would otherwise miscount the walk. Every deletion removes
        only the marker text itself or, when the wrapper is confirmed
        mask-owned, that plus its own matching parens -- never a
        paren belonging to anything else."""
        pos = 0
        while True:
            blank = _LIT_RX.sub(lambda mm: 'x' * len(mm.group(0)), s)
            am = Decompiler._BZEXT_ANCHOR_RX.search(blank, pos)
            if am is None:
                return s
            end = am.end()
            if end < len(blank) and blank[end] == ')':
                depth = 1
                j = end - 1
                open_idx = None
                while j >= 0:
                    c = blank[j]
                    if c == ')':
                        depth += 1
                    elif c == '(':
                        depth -= 1
                        if depth == 0:
                            open_idx = j
                            break
                    j -= 1
                if open_idx is not None:
                    span = blank[open_idx + 1:am.start()]
                    d = 0
                    reject = False
                    for c in span:
                        if c in '([':
                            d += 1
                        elif c in ')]':
                            d -= 1
                            if d < 0:
                                reject = True
                                break
                        elif c == ',' and d == 0:
                            reject = True
                            break
                    if not reject:
                        before = blank[open_idx - 1] if open_idx > 0 else ''
                        if before and before in '=+-*/%&|^!~?:,([{;':
                            pass
                        elif before.isspace():
                            wm = _RX_24.search(blank[:open_idx])
                            if wm and wm.group(1) in Decompiler._BZEXT_KW:
                                reject = True
                        elif before != '':
                            reject = True
                    if not reject:
                        s = s[:open_idx] + s[open_idx + 1:am.start()] + s[end + 1:]
                        pos = open_idx
                        continue
            s = s[:am.start()] + s[end:]
            pos = am.start()

    _BK_RX = re.compile(r'<([A-Za-z_]\w*)>k__BackingField')
    _STATIC_ADDR_RX = re.compile(
        r'(typeof\(([A-Za-z_][\w.]*(?:<[^()]*>)?)\)\.__static_fields'
        r'(?: \+ (0x[0-9a-fA-F]+|\d+))?)')

    def _member_fold(self, lines: List[str]) -> List[str]:
        """Two render-quality folds, both literal-aware:
        - compiler auto-property fields render as `<Foo>k__BackingField`;
          the diamond/suffix is metadata noise -- the accessor pair IS the
          property, so the field reads `Foo`.
        - a `typeof(T).__static_fields + N` blob whose offset resolves
          through the metadata static-field map reads `typeof(T).field`
          (same as the klass-chain named-store path). Intermediate hops of
          a longer address chain (blob followed by more arithmetic) stay
          raw -- the named form would fold the wrong offset."""
        out = []
        for s in lines:
            parts = _RX_6.split(s)
            for k in range(0, len(parts), 2):
                parts[k] = self._fold_static_addrs(parts[k])
                parts[k] = self._BK_RX.sub(r'\1', parts[k])
                # stale receiver parens (fix 40d): a fix-40 fold
                # parenthesized the then-complex receiver, and a
                # rewrite here (accessor -> property) simplified the
                # inside to a plain token/dotted text. `(token).` is
                # never a cast (casts take an operand, not a dot).
                # fix 134e: a `(` glued to `>`/`)`/`]` is a CALL
                # paren (`Find<T>(true).Length`, `f()(x).y`) --
                # stripping it glued callee to argument
                # (`Find<T>true.Length`). Rendered binary operators
                # are space-separated, so `>(` is never `a > (b)`.
                parts[k] = _RX_17.sub(r'\1.', parts[k])
            out.append(''.join(parts))
        return out

    def _fold_static_addrs(self, text):
        m = self._STATIC_ADDR_RX.search(text)
        while m:
            # fix 72b: look PAST whitespace -- rendered chains are
            # space-separated, so the old one-char check saw `' '`
            # and an intermediate `+ N` hop folded anyway (naming
            # the first offset's field for an address past it). The
            # tuple also avoids `'' in '+-*/'` (empty string is a
            # substring of anything), which silently disabled the
            # guard at end-of-string.
            after = text[m.end():].lstrip()[:1]
            if after in ('+', '-', '*', '/'):
                return text
            # fix 72b: a `.` after the blob is the lifter's own
            # unresolved-offset miss spelling (`.__static_N`);
            # naming the blob as its offset-0 field while the
            # suffix claims another offset minted a
            # confidently-wrong name. Leave it honest (fix 72 in
            # il2csharp.py resolves the resolvable ones upstream).
            if after == '.':
                return text
            fi = self._static_field_name(m.group(2), m.group(3))
            if fi is None:
                return text
            start = m.start()
            end = m.end()
            pre = text[start - 1] if start > 0 else ''
            # a `(` immediately before the blob is the enclosing CALL's
            # paren (write_barrier(typeof...) -- do not swallow it; a bare
            # (blob) with a matching `)` after is the blob's own group.
            # `pre == '(' and after == ')'` alone CANNOT tell those apart:
            # in a SINGLE-ARGUMENT call (`NotifyPropertyChanged(blob);`) the
            # `(` is the call's open paren and the `)` is its close paren,
            # and swallowing both glued the callee to its argument
            # (`NotifyPropertyChangedtypeof(X).field;`). The batch-16
            # write_barrier fix only held because that call has a second
            # arg, so `after` was `,`. Disambiguate one char further out: a
            # call paren attaches directly to the callee identifier, a
            # grouping paren never does.
            pre2 = text[start - 2] if start > 1 else ''
            call_paren = bool(pre2) and (pre2.isalnum() or pre2 == '_')
            # fix 58d: this decompiler also spells callees with a trailing
            # annotation -- `Method() /*indirect*/(args)`, `sub_X/*shared
            # body, N candidates*/(args)`. The char before those call
            # parens is `/`, not an identifier char, so the test above
            # read them as grouping parens and glued the callee to its
            # argument. A call paren attaches directly to the callee's
            # closing comment just as it does to its identifier.
            if not call_paren and start > 2 and text[start - 3:start - 1] == '*/':
                call_paren = True
            # A GENERIC callee ends in `>`, not an identifier char
            # (`EnsureInitializedCore<T>(blob)`), and a call can follow `]`
            # or `)` too. Those elided the call's own parens and glued the
            # callee to its argument:
            # `EnsureInitializedCore<object>typeof(Hashtable).s_field`
            # -- the one unparseable line in the game's mscorlib
            # (`Hashtable.get_SerializationInfoTable`). A binary `>` is
            # always space-separated in rendered text, so an identifier
            # character just before the `>` proves a generic callee.
            if not call_paren and pre2 == '>':
                _b4 = text[start - 3] if start > 2 else ''
                call_paren = bool(_b4) and (_b4.isalnum() or _b4 in '_]>')
            elif not call_paren and pre2 in (']', ')'):
                call_paren = True
            if pre == '(' and after == ')' and not call_paren:
                start = start - 1
                end = end + 1
            text = '%stypeof(%s).%s%s' % (text[:start], m.group(2), fi,
                                          text[end:])
            m = self._STATIC_ADDR_RX.search(text, start + 10)
        return text

    _SF_DECL_RX = re.compile(r'^([\w.<>\[\], ]+)\s+([A-Za-z_]\w*)\s*=\s*(.+);$')
    _SF_RHS_RX = re.compile(r'^([A-Za-z_]\w*)\.([A-Za-z_]\w*)$')
    _SF_KW = frozenset(
        'this typeof null true false default sizeof nameof checked unchecked'.split())

    def _decl_types(self, lines, masked):
        """Temp/param name -> set of declared type texts (masked scan)."""
        out = {}
        for st, mm in zip(lines, masked):
            m = self._SF_DECL_RX.match(mm)
            if not m:
                continue
            ty, nm = m.group(1).strip(), m.group(2)
            if not nm or nm in self._SF_KW:
                continue
            a, b = m.span(1)
            if st[a:b] != mm[a:b]:
                continue
            out.setdefault(nm, set()).add(ty)
        return out

    def _single_field_assign_fold(self, lines, m):
        """`T t = X.f` -> `T t = X` for single-field structs (F2-C1).

        The lifter renders whole-struct value flows through field-lane
        spellings (`offset._ticks`); when the destination is that same
        single-field struct type, the field hop is provably the whole
        value and the fold removes an uncompilable mismatch. Requires:
        exact one-field typedef (non-enum), the field name matches, the
        base is a bare temp with exactly one declared type equal to T
        (lifeter maps, body decls, or method params), and T is also
        X's recorded type. Mismatched consumers (int/ulong lanes, enums,
        object decls, unknown types, calls, complex bases) keep today's
        spelling. Masked matching keeps literals/comments honest.
        """
        try:
            L = getattr(self, 'L', None)
            il = getattr(L, 'il', None)
            if L is None or il is None:
                return lines
            masked = []
            in_bc = False
            for st in lines:
                mm, in_bc = self._mask_literals(st, in_bc)
                masked.append(mm)
            decls = self._decl_types(lines, masked)
            params = {}
            try:
                if m is not None:
                    for p in L.meta.method_params(m):
                        pn = getattr(p, 'name', None)
                        if pn and pn not in self._SF_KW:
                            params[pn] = p.type
            except Exception:
                params = {}
            out = list(lines)
            for i, (st, mm) in enumerate(zip(lines, masked)):
                m2 = self._SF_DECL_RX.match(mm)
                if m2 is not None:
                    a, b = m2.span(3)
                    if st[a:b] != mm[a:b]:
                        continue
                    t, rhs = m2.group(2), m2.group(3).strip()
                    tds0 = decls.get(t, set())
                    if len(tds0) != 1:
                        continue
                    ttn = next(iter(tds0))
                else:
                    m3 = _RX_19.match(mm)
                    if not m3:
                        continue
                    t, rhs = m3.group(1), m3.group(2).strip()
                    a, b = m3.span(2)
                    if st[a:b] != mm[a:b]:
                        continue
                    tds0 = decls.get(t, set())
                    if len(tds0) != 1:
                        continue
                    ttn = next(iter(tds0))
                mr = self._SF_RHS_RX.match(rhs)
                if not mr:
                    continue
                x, f = mr.group(1), mr.group(2)
                if x in self._SF_KW:
                    continue
                tdi = self._td_idx_by_name(ttn)
                if tdi is None:
                    continue
                try:
                    tdo = L.meta.typedefs[tdi]
                    chain = il.instance_field_chain(tdi) or {}
                except Exception:
                    continue
                if getattr(tdo, 'is_enum', False) or not getattr(tdo, 'is_valuetype', False) or len(chain) != 1:
                    continue
                try:
                    (foff, (fname, _fti)), = chain.items()
                except Exception:
                    continue
                if fname != f:
                    continue
                xty = self._sf_temp_type(L, decls, params, x)
                if xty is None:
                    continue
                try:
                    xtd = L._td_of(xty) if hasattr(L, '_td_of') else None
                except Exception:
                    xtd = None
                if xtd != tdi:
                    continue
                s0, s1 = mm.find(rhs), mm.find(rhs) + len(rhs)
                out[i] = st[:s0] + x + st[s1:]
            return out
        except Exception:
            return lines

    def _sf_temp_type(self, L, decls, params, x):
        """Il2CppType tuple for temp X, else None (maps, decls, params)."""
        try:
            for mp in ('_var_types', '_type_hints', 'slot_types'):
                try:
                    mm = getattr(L, mp, None)
                    v = mm.get(x) if mm else None
                except Exception:
                    v = None
                if isinstance(v, tuple):
                    return v
            tds = decls.get(x, set())
            if len(tds) == 1:
                tdi = self._td_idx_by_name(next(iter(tds)))
                if tdi is not None:
                    return (tdi, 0x11 << 16)
            if x in params:
                try:
                    pt = L.il.types[params[x]] \
                        if 0 <= params[x] < len(L.il.types) else None
                except Exception:
                    pt = None
                if isinstance(pt, tuple):
                    return pt
        except Exception:
            pass
        return None

    def _td_idx_by_name(self, full):
        # Per INSTANCE, never per class: the values are TypeDef indices, which
        # are binary-local (CLAUDE.md), so a class-level map hands a second
        # Decompiler -- a second fixture -- another binary's indices, and
        # _static_field_name then names another type's static field.
        c = self.__dict__.setdefault('_tdname_cache', None)
        if c is None:
            c = {}
            try:
                for i, td in enumerate(self.L.meta.typedefs):
                    c.setdefault((td.namespace, td.name), i)
            except Exception:
                c = {}
            self.__dict__['_tdname_cache'] = c
        if '.' in full:
            ns, nm0 = full.rsplit('.', 1)
        else:
            ns, nm0 = '', full
        return c.get((ns, nm0))

    def _static_field_name(self, full, off):
        td = self._td_idx_by_name(full)
        if td is None:
            return None
        try:
            sm = self.L.il.static_off_names(td)
        except Exception:
            return None
        if not sm:
            return None
        if off:
            try:
                k = int(off, 16) if off.startswith('0x') else int(off)
            except ValueError:
                return None
        else:
            k = 0
        # fix 72b: static_off_path is the lifter's own resolution
        # authority now -- a direct hit is the field's name, a miss
        # can resolve an inner component through the owning static
        # field's value type (`+ zeroVector_off + 8` -> zeroVector.z).
        ent = self.L.il.static_off_path(td, k)
        return ent[0] if ent is not None else None

    def _sfblob_dedupe(self, lines: List[str]) -> List[str]:
        """The static-field stores render twice: once through the named
        field (`typeof(X).fieldName = v;`, from the klass chain) and once
        through the blob register (`typeof(X).__static_fields + N = v;`,
        the use-count re-render with the type dropped). Keep the named
        one, drop the blob twin that assigns the same value -- but only
        when the key writes one unambiguous offset (Dec F6)."""
        # fix 72c: two-phase -- named twins are collected first, so
        # a blob/byte-cast twin is dropped wherever it sits relative
        # to its named twin (the old single pass kept both when the
        # twin rendered first).
        seen = {}          # (owner, value) -> True
        for s in lines:
            m = self._SF_NAMED_RX.match(s)
            if m and '.__static' not in m.group(2):
                seen[(m.group(1), m.group(3))] = True
        # Dec F6: (owner, value) alone is not the twin's identity -- two
        # static fields of one type can receive the same value. The named
        # store only proves the blob write redundant when that key has a
        # single offset spelling; with several the twin is ambiguous, so
        # keep them all (raw is honest).
        offsets = {}       # (owner, value) -> set of offset spellings
        blob = []          # one match per line, aligned with `lines`
        for s in lines:
            m = self._SF_BLOB_RX.match(s) or self._SF_BSTAR_RX.match(s) \
                or self._SF_BCAST_RX.match(s)
            blob.append(m)
            if m:
                owner = m.group(1)[: -len('.__static_fields')]
                offsets.setdefault((owner, m.group(3)),
                                   set()).add(m.group(2))
        out = []
        for s, m in zip(lines, blob):
            if m:
                owner = m.group(1)[: -len('.__static_fields')]
                key = (owner, m.group(3))
                if seen.get(key) and len(offsets.get(key, ())) <= 1:
                    continue
            out.append(s)
        return out

    # ---- round 8: the DEGENERATE class-init guard ----------------------
    # `_class_init_strip` below recovers the guard whose body IS the
    # class-init call. Two degenerate shapes survive it (docs/audit-klass-
    # member-r8.md §4.2): the arms of the guard can be the SAME statements
    # (`if (K) { A } else { A }`, the CFG duplicating the block after the
    # init call), and the guarded body can RE-ASSIGN a value the preceding
    # statement just produced. Neither is the runtime flag's business, and
    # both are what a real source statement looks like once the bookkeeping
    # is removed -- but only while the token stays a KLASS READ (§ identity
    # clause below).
    _CLSINIT_MEMBER = 'initialized'
    # the guard's receiver as a `typeof(...)` value: the ONE shape whose
    # identity this file can check against the metadata
    _CLSINIT_KLASS_RX = re.compile(r'^typeof\(([^()]*)\)\.initialized$')
    # ... and the lifter's other spelling of the same read: the klass
    # pointer deref at Il2CppClass's `initialized` offset (`KLASS_INITIALIZED`
    # = 0xE4). Identity here is the OFFSET, not any name.
    _CLSINIT_DEREF_RX = re.compile(
        r'^\*\((?:obj|num|flag|real)\d+ \+ (?:0xe4|224)\)$')
    # a value a redundant-body guard may re-assign: a plain name/member/index
    # chain or a bare literal -- no call, no operator, no `new`. Re-running it
    # cannot observe anything, which is the whole proof for that shape.
    _CLSINIT_PURE_VAL_RX = re.compile(
        r'^(?:-?(?:0x[0-9a-fA-F]+|\d+)(?:\.\d+)?'
        r'|"(?:[^"\\]|\\.)*"'
        r"|\'(?:[^\'\\]|\\.)*\'"
        r'|[A-Za-z_]\w*(?:\.\w+|\[[^\[\]]*\])*)$')
    # the guard's OWN bookkeeping lines, the same vocabulary the class-init
    # fold above already treats as removable: a klass load copied into a temp
    # (`System.Type obj11 = typeof(X);`, `obj1 = obj2;`) and the runtime
    # class-init call itself (bare, or assigned to a temp). A DECLARED effect
    # (`bool flag1 = false;`) is deliberately not matched -- only the
    # typeof/init/copy shapes are bookkeeping.
    _CLSINIT_BOOK_RX = re.compile(
        r'^(?:(?:object|Type|System\.Type)\s+)?'
        r'(?P<var>(?:obj|num|flag|real)\d+) = '
        r'(?:il2cpp_runtime_class_init\((?P<arg>.*)\)'
        r'|typeof\(.*\)'
        r'|(?:obj|num|flag|real)\d+);$')

    @staticmethod
    def _clsinit_name_text(meta, v):
        """A TypeDef name/namespace as text (`Metadata` rows usually hold a
        decoded `str`; a raw string-table index is decoded defensively)."""
        if isinstance(v, str):
            return v
        try:
            return meta.getstr(v) or ''
        except Exception:
            return ''

    def _clsinit_name_index(self):
        """TypeDef NAME -> list of indices, cached ON THE BINARY.

        The guard's receiver is usually a SHORT spelling (`typeof(Debug)`), so
        `_td_idx_by_name`'s `(namespace, name)` key misses it. This index
        answers the one question the identity clause asks -- "can the type this
        spelling means declare a static field named `initialized`?" -- and
        answers it CONSERVATIVELY: every row with that name counts, so an
        ambiguous spelling can only make the guard decline.

        Cached on `il`, not on the Decompiler: the map holds TypeDef indices,
        which are binary-local, and one `il` IS one binary (CLAUDE.md's
        per-binary rule). A per-Decompiler build would rescan ~51k TypeDefs
        for every method.
        """
        L = getattr(self, 'L', None)
        il = getattr(L, 'il', None) if L is not None else None
        if il is None:
            return None
        cache = getattr(il, '_clsinit_name_idx', None)
        if cache is not None:
            return cache
        try:
            meta = il.meta
            built = {}
            for i, td in enumerate(meta.typedefs):
                nm = self._clsinit_name_text(meta, getattr(td, 'name', ''))
                if nm:
                    built.setdefault(nm, []).append(i)
        except Exception:
            return None
        try:
            il._clsinit_name_idx = built
        except Exception:
            pass
        return built

    def _clsinit_is_klass_read(self, lhs):
        """True when the guard's compared token is a KLASS-STRUCTURE read.

        Identity, never the spelling. Two shapes qualify:
          * `*(k + 0xe4)` -- the lifter's own deref of Il2CppClass's
            `initialized` flag; the offset IS the identity.
          * `typeof(<T>).initialized` -- but ONLY when no metadata type that
            spelling could name declares a STATIC field called `initialized`.
            A real static field of that name is a source member: folding its
            test as a class-init guard would delete a real branch. Round 8's
            census found 2/6/17 INSTANCE fields of that name across the three
            fixtures and no static one, which is exactly why this is checked
            rather than assumed.
        Anything else -- an instance-shaped receiver, an unresolvable dotted
        spelling, a metadata set this Decompiler cannot see -- declines.
        """
        s = lhs.strip()
        if self._CLSINIT_DEREF_RX.match(s):
            return True
        km = self._CLSINIT_KLASS_RX.match(s)
        if km is None:
            return False
        L = getattr(self, 'L', None)
        if L is None:
            return False                      # no metadata: decline
        ty = km.group(1).strip()
        if not ty:
            return False
        cands = None
        try:
            td = self._td_idx_by_name(ty)
        except Exception:
            td = None
        if td is not None:
            cands = [td]
        else:
            idx = self._clsinit_name_index()
            if not idx:
                return False                  # no metadata: decline
            cands = idx.get(ty.rsplit('.', 1)[-1])
            if not cands:
                # A single unresolvable identifier can only be a TYPE
                # PARAMETER (`typeof(T)`), and C# has no static access through
                # one -- so the receiver cannot be a field.
                return bool(_RX_20.match(ty))
        il = L.il
        for t in cands:
            try:
                names = il.static_off_names(t)
            except Exception:
                return False
            if names is None:
                return False                  # no field table: decline
            for ent in names.values():
                if ent and ent[0] == self._CLSINIT_MEMBER:
                    return False              # a REAL static field of that name
        return True

    def _clsinit_guard_span(self, lines, i):
        """`(then_lo, then_hi, close, else_span)` for the guard at `i`, else None.

        Indentation-matched: an arm's closing `}` is the first later line whose
        `}` sits at the HEAD's own indentation, which is how every emitted
        block is written. `else_span` is `(else_lo, body_lo, body_hi)` for the
        `else { ... }` arm, or None when the construct has no else.
        Declines on anything irregular: no brace line, an `else if`, an
        unterminated arm.
        """
        head = lines[i]
        ind = len(head) - len(head.lstrip())
        if i + 1 >= len(lines) or lines[i + 1].strip() != '{':
            return None
        j = i + 2
        while j < len(lines):
            if (lines[j].rstrip() == '}' or lines[j].strip() == '}') and \
                    len(lines[j]) - len(lines[j].lstrip()) == ind:
                break
            j += 1
        else:
            return None
        k = j + 1
        if k < len(lines) and lines[k].strip() == 'else' and \
                len(lines[k]) - len(lines[k].lstrip()) == ind:
            if k + 1 >= len(lines) or lines[k + 1].strip() != '{':
                return None
            kk = k + 2
            while kk < len(lines):
                if lines[kk].strip() == '}' and \
                        len(lines[kk]) - len(lines[kk].lstrip()) == ind:
                    break
                kk += 1
            else:
                return None
            return (i + 2, j, j, (k, k + 2, kk))
        return (i + 2, j, j, None)

    @staticmethod
    def _clsinit_dedent(body, head_ind):
        """Re-indent a kept arm to the guard's own level (it was one block
        deeper). An irregular body is returned verbatim rather than mangled."""
        first = body[0]
        delta = max(0, (len(first) - len(first.lstrip())) - head_ind)
        if delta == 0:
            return list(body)
        out = []
        for ln in body:
            if not ln.strip():
                out.append(ln)
                continue
            lead = len(ln) - len(ln.lstrip())
            if lead < delta:
                return list(body)
            out.append(ln[delta:])
        return out

    def _clsinit_split_book(self, arm, tok):
        """`(effect_lines, removed_names, saw_init)` for one guard arm.

        Bookkeeping (`_CLSINIT_BOOK_RX`) is dropped; everything else is an
        EFFECT the two arms must agree on. `saw_init` records whether the
        runtime class-init call for THIS guard's klass was among the dropped
        lines -- without it the arm is not the class-init bookkeeping at all
        and the caller declines.
        """
        eff, names, saw = [], set(), False
        for ln in arm:
            s = ln.strip()
            m = self._CLSINIT_BOOK_RX.match(s)
            if m is None:
                eff.append(ln)
                continue
            names.add(m.group('var'))
            arg = m.group('arg')
            if arg is not None and (tok is None or arg.strip() == tok):
                saw = True
        return eff, names, saw

    def _clsinit_degenerate(self, lines, i, out, tok=None):
        """Recover a DEGENERATE class-init guard, or None (decline).

        Three shapes, each with its proof that dropping the guard cannot change
        a value anyone reads:

          * ARMS IDENTICAL -- `if (K) { A } else { B }` with `A` and `B` the
            same statements (indentation aside). `K` is a klass-flag READ (no
            effects), so both paths execute `A`; the construct IS `A`.
          * ARMS IDENTICAL AFTER BOOKKEEPING -- the two arms differ only in the
            guard's own lines (a klass load into a temp, and the runtime
            class-init call for the same klass), which is what the CFG deposits
            on either side of the init call. Dropping those leaves `A` in both
            arms, and `A` is what the source wrote. The init call must name the
            guard's own receiver, exactly as the class-init fold above requires.
          * REDUNDANT BODY -- `if (K) { x = V; }` where the last emitted
            statement is already `x = V;` (or `T x = V;`) and `V` is a pure
            name/member/literal chain. Before the guard x holds V, and the arm
            re-assigns that same V, so every path leaves x == V; the arm has
            no other statement. Dropping it leaves x == V.

        Everything else declines and keeps today's text: arms that differ in an
        effect, an arm of several statements, a `V` with a call or operator in
        it, no preceding assignment of the same value, a removed temp the kept
        statements still read.
        """
        span = self._clsinit_guard_span(lines, i)
        if span is None:
            return None
        lo, hi, close, els = span
        head_ind = len(lines[i]) - len(lines[i].lstrip())
        then = lines[lo:hi]
        if els is not None:
            other = lines[els[1]:els[2]]
            if then and len(then) == len(other) and \
                    [t.strip() for t in then] == [t.strip() for t in other]:
                out.extend(self._clsinit_dedent(then, head_ind))
                return els[2] + 1
            teff, tgone, tsaw = self._clsinit_split_book(then, tok)
            eeff, egone, esaw = self._clsinit_split_book(other, tok)
            if not teff or len(teff) != len(eeff):
                return None
            if [t.strip() for t in teff] != [t.strip() for t in eeff]:
                return None
            if not (tsaw or esaw):
                return None           # not the runtime init -> not this guard
            gone = tgone | egone
            if gone:
                body = ' '.join(t.strip() for t in teff)
                for nm in gone:
                    if re.search(r'\b%s\b' % re.escape(nm), body):
                        return None   # an effect still reads the removed temp
            out.extend(self._clsinit_dedent(teff, head_ind))
            return els[2] + 1
        if len(then) != 1:
            # The arm may still carry its own bookkeeping (the class-init call
            # for this guard's klass); strip it before asking whether the arm
            # re-assigns what the previous statement already produced.
            eff, gone, saw = self._clsinit_split_book(then, tok)
            if not saw or len(eff) != 1:
                return None
            if gone and any(re.search(r'\b%s\b' % re.escape(nm), eff[0])
                            for nm in gone):
                return None
            then = eff
        stmt = then[0].strip()
        m = _RX_1.match(stmt)
        if m is None:
            return None
        var, val = m.group(1), m.group(2)
        if not self._CLSINIT_PURE_VAL_RX.match(val):
            return None
        if not out:
            return None
        prev = out[-1].strip()
        pm = _RX_2.match(prev)
        if pm is None or pm.group(1) != var or pm.group(2) != val:
            return None
        return close + 1

    def _class_init_strip(self, lines):
        """The runtime's one-time class-init guard: `if (k.initialized == 0) {
        il2cpp_runtime_class_init(k); }` is bookkeeping; drop it. Guards that
        compare the flag against a register temp (the lifter's reads through
        the klass object) or deref the klass pointer directly (`*(objN +
        0xe4) == 0`) are the same shape as long as the guard body's own
        class-init argument is the same klass. The preceding
        `Type objN = typeof(X);` dies in _drop_dead_locals when nothing else
        reads it."""
        out = []
        i, n = 0, len(lines)
        while i < n:
            m = self._CLSINIT_IF_RX.match(lines[i])
            lhs = m.group(1) if m else None
            if not m:
                m2 = self._CLSINIT_IF2_RX.match(lines[i])
                lhs = m2.group(3) if m2 else None
            tok = None
            if m or m2:
                if lhs.startswith('*'):
                    tm = _RX_21.match(lhs)
                    tok = tm.group(1) if tm else None
                else:
                    tok = lhs[: -len('.initialized')]
                if i + 1 < n and lines[i + 1].strip() == '{':
                    j = i + 2
                    ok = True
                    saw = False
                    while j < n and lines[j].strip() != '}':
                        t = lines[j].strip()
                        if self._CLSINIT_COPY_RX.match(t):
                            pass
                        else:
                            bm = self._CLSINIT_BODY_RX.match(t)
                            if bm:
                                arg = t[t.find('(') + 1:t.rfind(')')]
                                if tok is None or arg == tok:
                                    saw = True
                                else:
                                    ok = False
                                    break
                            else:
                                ok = False
                                break
                        j += 1
                    if ok and saw and (j + 1 >= n or lines[j + 1].strip() != 'else'):
                        i = j + 1
                        continue
                    # round 8: the two DEGENERATE declines right above this
                    # fold (docs/audit-klass-member-r8.md §4.2). Gated on the
                    # identity clause -- a token that could be a REAL static
                    # field is never a class-init guard, so it never folds.
                    if self._clsinit_is_klass_read(lhs):
                        step = self._clsinit_degenerate(lines, i, out, tok)
                        if step is not None:
                            i = step
                            continue
            am = self._CLSINIT_ASSIGN_RX.match(lines[i])
            if am:
                if am.group(3):
                    val = 'typeof(%s)' % am.group(3)
                else:
                    val = am.group(4)
                decl = ('%s ' % am.group(1)) if am.group(1) else ''
                lines[i] = '%s%s = %s;' % (decl, am.group(2), val)
            out.append(lines[i])
            i += 1
        return out

    def _bool_sugar(self, lines, m=None):
        """Zero-extension of a byte is the identity in C# (`b & 0xFF` == b
        for byte and bool alike), so the MOVZX noise strips safely; flagN
        locals then read as real booleans. When the current method's return
        type is bool, `return (cond ? 1 : 0);` folds to `return cond;`."""
        if m is not None:
            try:
                rt = self.L.il.types[m.return_type]
                ret_is_bool = bool(rt) and self.L.il._type_enum(rt) == 0x02
            except Exception:
                ret_is_bool = False
        else:
            ret_is_bool = False
        out = []
        for s in lines:
            s = self._bzext_strip(s)
            if ret_is_bool:
                if s in ('return 0;', 'return 1;'):
                    s = 'return true;' if s == 'return 1;' else 'return false;'
                m = _RX_18.match(s)
                if m and (_RX_22.search(m.group(1)) or _RX_23.fullmatch(m.group(1).strip())):
                    s = 'return %s;' % m.group(1)
            # flagN locals are bool by construction: `cond ? 1 : 0` renders
            # of a setcc fold back to the bare condition. The condition must
            # not itself contain a ternary (junk renders from setcc chains
            # like `a ? 1 : 0 | b != 0 ? 1 : 0` stay as-is).
            # flagN locals are bool by construction: `cond ? 1 : 0` renders
            # of a setcc fold back to the bare condition. The plain (no
            # trailing-parens) forms guard with [^?] so a condition that is
            # itself a ternary (junk renders like `a ? 1 : 0 | b != 0 ? 1 : 0`)
            # is never unfolded; the paren-wrapped form was validated
            # tree-wide in earlier batches and stays exactly as is.
            # paren-wrapped forms use the same [^?] guard as the plain
            # ones below: a lazy (.+?) spans a `&`-joined pair of
            # ternaries (`(A ? 1 : 0) & (B ? 1 : 0)`), dropping the outer
            # parens asymmetrically into unparseable text (101899 etc.).
            s = _RX_7.sub(r'\1 = \2;', s)
            s = _RX_8.sub(r'bool \1 = \2;', s)
            s = _RX_9.sub(r'bool \1 = \2;', s)
            s = _RX_10.sub(r'\1 = \2;', s)
            s = _RX_9.sub(r'bool \1 = \2;', s)
            s = _RX_11.sub(r'\1 = false;', s)
            s = _RX_12.sub(r'bool \1 = false;', s)
            s = _RX_13.sub(r'\1 = true;', s)
            s = _RX_14.sub(r'bool \1 = true;', s)
            s = _RX_15.sub(r'\1', s)
            s = _RX_16.sub(r'!\1', s)
            out.append(s)
        return out

    _FLAG_DECL_RX = re.compile(r'^bool (flag\d+) = (.*);$')

    def _flag_inline(self, lines: List[str]) -> List[str]:
        """`bool flagN = <cond>; if (flagN)` -> `if (<cond>)`: the branch
        machinery hoists a condition result into a single-use temp
        immediately before its only consumer, the if head (150 decls in
        InventoryManager.cs at b38: 104 `if (flagN)`, 32 `if (!flagN)`,
        14 `if (!(flagN))`; 2,343 AC sites). Fires only when the decl and
        the if are the ONLY literal-aware mentions of the token in the
        body -- any other mention (reassignment, a ternary or later-if
        read, a shadowing redecl, an arm-body read) keeps the temp, which
        also guarantees an impure cond is never evaluated twice. Strict
        adjacency, exact-shape heads only. Loop heads are deliberately
        NOT inlined: the temp holds a value set once that the loop head
        re-reads each iteration, so inlining the condition would
        re-evaluate it -- a semantic change. fix 44; unit mirror
        work/flag_test.py."""
        out = []
        i = 0
        n = len(lines)
        while i < n:
            s = lines[i].strip()
            m = self._FLAG_DECL_RX.match(s)
            if m is None:
                out.append(lines[i])
                i += 1
                continue
            flag = m.group(1)
            j = i + 1
            while j < n and not lines[j].strip():
                j += 1
            neg = None
            if j < n:
                t = lines[j].strip()
                if t == 'if (%s)' % flag:
                    neg = False
                elif t in ('if (!(%s))' % flag, 'if (!%s)' % flag):
                    neg = True
                # 45b: the pre-render head is often the double
                # negation (the branch machinery's setcc feed);
                # _render normalizes it only after every pass
                elif t in ('if (!(!(%s)))' % flag, 'if (!(!%s))' % flag):
                    neg = False
            if neg is None:
                out.append(lines[i])
                i += 1
                continue
            rx = re.compile(r'\b%s\b' % re.escape(flag))
            extra = False
            for k, s2 in enumerate(lines):
                if k in (i, j):
                    continue
                for mm in rx.finditer(s2):
                    if not _in_string(s2, mm.start()):
                        extra = True
                        break
                if extra:
                    break
            if extra:
                out.append(lines[i])
                i += 1
                continue
            cond = m.group(2)
            for _ in range(4):
                if cond[:1] == '(' and cond[-1:] == ')' \
                        and self._paren_wraps_whole(cond):
                    cond = cond[1:-1]
                else:
                    break
            head = 'if (%s)' % (('!(%s)' % cond) if neg else cond)
            indent = lines[j][:len(lines[j]) - len(lines[j].lstrip())]
            out.append(indent + head)
            i = j + 1
        return out

    @staticmethod
    def _paren_wraps_whole(s):
        """True when s starts with '(' and that paren closes exactly at
        the last char -- string-literal aware, so a ')' or '(' inside a
        literal cannot skew the depth count."""
        masked = _LIT_RX.sub(lambda mm: '""' if mm.group(0).startswith('"')
                             else "''", s)
        depth = 0
        for k, c in enumerate(masked):
            if c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0:
                    return k == len(masked) - 1
        return False

