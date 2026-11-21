from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.cfg import _has_arrow, _in_string
from il2cpp.csharp import (FA_INITONLY, FA_LITERAL, FA_STATIC,
                           auto_property_name, field_attrs, safe_ident,
                           sanitize)
from il2cpp.runtime.fields import _storage_name
from il2cpp.stmt_text import _fix_cond_line, _rsplit_op, _split_top
from il2cpp.text import mask_spans as _mask_spans

# Inline `re.<fn>("literal", ...)` calls hoisted to compiled patterns:
# `re` caches 512 patterns, and a lift feeds it 300+ distinct literals,
# so the cache thrashed (re._compile: 17.2 s / 433 k calls / 21 k real
# compilations over 250 lifted methods). `re.sub(p, r, s, c, f)` IS
# `_compile(p, f).sub(r, s, c)`, so these are the same calls.
_RX_1 = re.compile(r'\(\([A-Za-z_][\w$]*\*\)')
_RX_2 = re.compile(r'^!\((.*)\)$')
_RX_3 = re.compile(r'\{\d')
_RX_4 = re.compile(r'^(\s*)default\s*=.*;$')
_RX_5 = re.compile(r'^\(\(byte\*\)[^()=]*\)(?:\[0\])?;')
_RX_6 = re.compile(r'\s*\.\s*([A-Za-z_]\w*)')
_RX_7 = re.compile(r'\*\x28')
_RX_8 = re.compile(r':\s*default\b')
_RX_9 = re.compile(r'[A-Za-z_]\w*$')
_RX_10 = re.compile(r'\s*(?:[<>=|+*/%^\[\].&:-]|!(?==))|\s*[.,);}]|\s*$|\s*\?')
_RX_11 = re.compile(r'[A-Za-z0-9_)\]>]')
_RX_12 = re.compile(r'[A-Za-z0-9_)\]]')
_RX_13 = re.compile(r'^(?:get|set)_')
_RX_14 = re.compile(r';|(?<![=!<>])=(?!=)')
# The two `unknown` repairs below run per LINE (both sit inside list
# comprehensions over the body), so compiling their constant patterns there
# ran ~2,346 times per 100 lifted methods with exactly one distinct pattern
# each. Same pattern, same result: compile once at module scope.
_RX_UNKNOWN_PAIR = re.compile(r'\bunknown\s+unknown\b')
_RX_UNKNOWN_MEMBER_DEFAULT = re.compile(r'\bunknown\.([A-Za-z_]\w*)\s*:\s*default\b')

def _needs_unsafe_block(lines):
    """True when any rendered line uses unsafe pointer syntax: a raw
    `*(...)` deref, a `(T*)` pointer cast of any primitive spelling (fix
    102 renders width-preserving casts, not only byte), or `->`."""
    for ln in lines:
        if '*(' in ln or '*))' in ln or _has_arrow(ln):
            return True
        if _RX_1.search(ln):
            return True
    return False


# The ONE classification of a `?` that closes a nullable TYPE spelling.
#
# A nullable suffix is followed by the token that CLOSES the type around it:
#   typeof(int?)      -> ')'      (int?)v        -> ')'
#   Foo<T?>           -> '>'      Foo<Bar<T?>>   -> '>'
#   int?[]            -> '['      int? x = ...   -> an identifier (NOT the list)
#   x is int?         -> ';' / ')' / ',' / end of line
#   int? : default    -> ':'      (the broken text this rule exists to prevent)
# while a ternary's `?` is followed by the first token of its true arm -- an
# identifier, a literal, or `(`/`!`/`-`/`~`/`ref`/`new`/`typeof`.  The two
# sets are disjoint, so the follower alone decides.
#
# ONE predicate for both passes that ask the question: `_fix_select` (which
# APPENDS ` : default` to a no-false-arm select) and `_strip_dangling_default`
# (which REMOVES a `: default` no live `?` governs).  They used to answer
# differently -- `_fix_select` only skipped `??`/`?.`/`?[`, so round 7's `T?`
# spelling made it append after `typeof(int?)` and produce
# `typeof(int? : default)` (40 mscorlib syntax errors).  `_UK_RX` asks a
# different question (operand-position `?` -> `unknown`) and already agrees.
_QMARK_TYPE_FOLLOWERS = frozenset('>,);=[.?:')


def _closes_nullable_type(s, i):
    """True when the `?` at `s[i]` ends a nullable type spelling.

    Decline-by-default: an unclassifiable follower (including a follower the
    caller cannot see, i.e. end of line is only accepted because no C# value
    can start there) returns False, so the caller keeps today's behaviour.
    """
    n = len(s)
    k = i + 1
    while k < n and s[k] in (' ', '\t'):
        k += 1
    if k >= n:
        return True
    return s[k] in _QMARK_TYPE_FOLLOWERS


class _TextPassMixin:
    @classmethod
    def _simplify_cond(cls, c: str) -> str:
        c = c.strip()
        m = _RX_2.match(c)
        if m and cls._negation_spans_whole(c):
            inner = m.group(1).strip()
            for op, neg in cls.NEG.items():
                # try split at last occurrence of ' op ' outside quotes
                idx = _rsplit_op(inner, op)
                if idx is not None:
                    lhs = inner[:idx].strip()
                    rhs = inner[idx + len(op):].strip()
                    if lhs and rhs:
                        return '%s %s %s' % (lhs, neg, rhs)
            return '!(%s)' % inner
        return c

    @staticmethod
    def _negation_spans_whole(c: str) -> bool:
        """True when the `!(` of `!(...)` closes at the final `)`.
        A regex alone cannot tell `!((A) & (B))` (whole negation,
        De Morgan applies) from `!(A) & (B)` (negated first operand
        only); simplifying the latter drops the `!` and strands the
        `&` arm outside the head -- unparseable (MinMaxAABB). String
        literals never affect paren depth."""
        if not c.startswith('!(') or not c.endswith(')'):
            return False
        depth = 0
        for k in range(1, len(c)):
            if _in_string(c, k):
                continue
            ch = c[k]
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0:
                    return k == len(c) - 1
        return False

    # callee-adjacent guard (mirrors SUB_CMP_RE): folding inside a call's
    # own parens (`s_28.ctor(0 + 1)` -> `s_28.ctor1`) deletes the argument
    # list itself (XmlNodeConverter). Grouping parens (after space, open
    # paren or operator) still fold.
    FOLD_RE = re.compile(r'(?<![\w.>\]\)])\((-?(?:0[xX][0-9a-fA-F]+|\d+)) ([+*/&|^-]|<<|>>) '
                         r'(-?(?:0[xX][0-9a-fA-F]+|\d+))\)')
    ZEXT_RE = re.compile(r'\((-?(?:0[xX][0-9a-fA-F]+|\d+)) & (0[xX][0-9a-fA-F]+)/\*z\*/\)')

    # X - C ==/!= D  ->  X ==/!= D+C   (one or more ` - C` terms).
    # X must start at an operand boundary and begin with a letter/underscore,
    # so `(num1 + 2) - 1 != 0` gets no fold and `0 == 0` can never match.
    SUB_CMP_RE = re.compile(
        r'(?<![\w.>\]\)])([A-Za-z_][\w.<>\[\]]*)'               # X
        r'((?: - (?:-?(?:0[xX][0-9a-fA-F]+|\d+)))+)'             # one or more ` - C`
        r' (==|!=) '
        r'(-?(?:0[xX][0-9a-fA-F]+|\d+))')                       # D
    _SUB_CMP_TERM_RE = re.compile(r' - (-?(?:0[xX][0-9a-fA-F]+|\d+))')

    _STR_LIT_RX = re.compile(r'^"(?:[^"\\]|\\.)*"$')
    _TOSTRING_RX = re.compile(r'^(.*)\.ToString\("([^"{}]*)"\)$')

    @classmethod
    def _interp_parts(cls, parts):
        """$"...": interpolation when a concat mixes string literals with
        expressions; None when the shape doesn't fit (all-literal, or a part
        that can't live inside a hole -- nested quotes)."""
        lit = [p for p in parts if cls._STR_LIT_RX.match(p.strip())]
        if not lit or len(lit) == len(parts):
            return None
        out = ['$"']
        for p in parts:
            p = p.strip()
            if cls._STR_LIT_RX.match(p):
                body = p[1:-1]
                if '{' in body or '}' in body:
                    body = body.replace('{', '{{').replace('}', '}}')
                out.append(body)
                continue
            if '"' in p or '\n' in p:
                return None
            m = cls._TOSTRING_RX.match(p)
            if m and m.group(1):
                out.append('{%s:%s}' % (m.group(1), m.group(2)))
            else:
                out.append('{%s}' % p)
        out.append('"')
        return ''.join(out)

    _FMT_HOLE_RX = re.compile(r'\{(\d+)([:,][^{}]*)?\}')

    def _format_interp(self, text: str) -> str:
        """System.String.Format("{0} x {1}", a, b) -> $" {a} x {b} " when
        every hole resolves to an argument that can live inside one."""
        idx = 0
        while True:
            masked, _ = _mask_line_spans(text, False)
            idx = masked.find('System.String.Format(', idx)
            if idx < 0:
                return text
            start = idx + len('System.String.Format(')
            depth = 1
            i = start
            while i < len(text) and depth > 0:
                if masked[i] == '(':
                    depth += 1
                elif masked[i] == ')':
                    depth -= 1
                i += 1
            if depth != 0:
                return text
            parts = _split_top(text[start:i - 1])
            if len(parts) < 2 or not all(p.strip() for p in parts):
                idx = i
                continue
            lit = parts[0].strip()
            if not self._STR_LIT_RX.match(lit):
                idx = i
                continue
            args = [p.strip() for p in parts[1:]]

            def hole_text(a, suffix=''):
                tm = self._TOSTRING_RX.match(a)
                if tm and tm.group(1):
                    return '{%s:%s}' % (tm.group(1), tm.group(2))
                return '{%s%s}' % (a, suffix)

            if any('"' in hole_text(a) or '\n' in hole_text(a) for a in args):
                idx = i
                continue
            body = lit[1:-1].replace('{{', '\x01').replace('}}', '\x02')

            def hole(mo):
                n = int(mo.group(1))
                if n >= len(args):
                    return mo.group(0)
                return hole_text(args[n], mo.group(2) or '')

            body = self._FMT_HOLE_RX.sub(hole, body)
            if _RX_3.search(body):
                idx = i
                continue
            rep = '$"' + body.replace('\x01', '{{').replace('\x02', '}}') + '"'
            text = text[:idx] + rep + text[i:]
            idx += len(rep)

    @classmethod
    def _fold_concat(cls, text: str) -> str:
        # System.String.Concat(a, b, c) -> (a + b + c), or $"..." when the
        # args mix string literals with expressions
        idx = 0
        while True:
            masked, _ = _mask_line_spans(text, False)
            idx = masked.find('System.String.Concat(', idx)
            if idx < 0:
                break
            start = idx + len('System.String.Concat(')
            depth = 1
            i = start
            while i < len(text) and depth > 0:
                if masked[i] == '(':
                    depth += 1
                elif masked[i] == ')':
                    depth -= 1
                i += 1
            if depth != 0:
                break
            inner = text[start:i - 1]
            parts = _split_top(inner)
            if len(parts) >= 2 and all(p.strip() for p in parts):
                inter = cls._interp_parts(parts)
                if inter is not None:
                    text = text[:idx] + inter + text[i:]
                    idx += len(inter)
                else:
                    text = text[:idx] + '(' + ' + '.join(p.strip() for p in parts) + ')' + text[i:]
                    idx += 2
            else:
                idx = i
        return text

    @staticmethod
    def _sub_outside_literals(rx, rep, ln, masked):
        """Match on the mask, splice replacements into the original.

        The mask blanks literals/comments with NULs length-preservingly,
        so a match span in the mask addresses identical offsets in the
        original; the replacement is recomputed from the ORIGINAL match
        text, keeping code folding byte-identical (the `_rename_locals`
        offset-splice pattern). String reps expand against the original
        match; the precompiled-regex cache makes `str` patterns free
        after first use.
        """
        if isinstance(rx, str):
            rx = re.compile(re.escape(rx))
        out = []
        last = 0
        for m in rx.finditer(masked):
            s, e = m.span()
            m2 = rx.match(ln, s, e)
            if m2 is None:
                continue
            out.append(ln[last:s])
            out.append(m2.expand(rep) if isinstance(rep, str) else rep(m2))
            last = e
        out.append(ln[last:])
        return ''.join(out)

    @classmethod
    def _fold_consts(cls, text: str) -> str:
        def zrep(m):
            try:
                return str(int(m.group(1), 0) & int(m.group(2), 0))
            except Exception:
                return m.group(0)
        masked, _ = _mask_line_spans(text, False)
        text = cls._sub_outside_literals(cls.ZEXT_RE, zrep, text, masked)

        def rep(m):
            try:
                a, op, b = int(m.group(1), 0), m.group(2), int(m.group(3), 0)
                if op == '+':
                    return str(a + b)
                if op == '-':
                    return str(a - b)
                if op == '*' and abs(a) < 4096 and abs(b) < 4096:
                    return str(a * b)
                if op == '/' and b != 0 and a % b == 0:
                    return str(a // b)
                if op == '&':
                    return str(a & b)
                if op == '|':
                    return str(a | b)
                if op == '^':
                    return str(a ^ b)
                if op == '<<' and 0 <= b < 64:
                    return str(a << b)
                if op == '>>' and 0 <= b < 64:
                    return str(a >> b)
            except Exception:
                pass
            return m.group(0)
        def sub_cmp_rep(m):
            try:
                cs = sum(int(c, 0) for c in cls._SUB_CMP_TERM_RE.findall(m.group(2)))
                d = int(m.group(4), 0)
                return '%s %s %d' % (m.group(1), m.group(3), d + cs)
            except Exception:
                return m.group(0)
        prev = None
        while prev != text:
            prev = text
            masked, _ = _mask_line_spans(text, False)
            text = cls._sub_outside_literals(cls.FOLD_RE, rep, text, masked)
            masked, _ = _mask_line_spans(text, False)
            text = cls._sub_outside_literals(cls.SUB_CMP_RE, sub_cmp_rep, text, masked)
        return text

    _DEREF_OFF = re.compile(r'([+-])\s*(0x[0-9a-fA-F]+|\d+)\s*$')
    _ADDR_LOCAL_RX = re.compile(
        r'(?<=[\\(,])(?<!\*)\&((?:obj|s|t|v)\d+|this\.[A-Za-z_$][\w$]*)')
    _DSTAR_RX = re.compile(
        r'(?<!\*)\*((?:obj|s|t|v)\d+|this)(?:\.[A-Za-z_$][\w$]*)*')
    _NCONST_RX = re.compile(
        r'(?<![\w)])(?<!\w\s)(?<!\)\s)\*(0x[0-9a-fA-F]+|\d+)')
    # fix 165: the same constant deref after an expression-OPENING keyword
    # (`return *16 == 3;`, `case *8:`, `throw *4;`). The `(?<!\w\s)`
    # lookbehind above exists to keep a real multiplication (`a * 16`)
    # untouched, but a keyword can never be a multiplication operand --
    # `return * 16` is a deref of the address 16. Without this arm the
    # line stayed raw `*16 == 3`, which is not C# (`*` is not a prefix
    # operator there): 8 parse ERROR nodes across 8 files, and the
    # honest base-less spelling `((byte*)16)[0]` is what `_NCONST_RX`
    # already produces elsewhere.
    _NCONST_OPEN_RX = re.compile(
        r'(?:(?<=\breturn )|(?<=\bcase )|(?<=\bthrow )|(?<=\bdefault )'
        r'|(?<=\byield )|(?<=\bawait )|(?<=\bin )|(?<=\bis )|(?<=\bas )'
        r'|(?<=\bout )|(?<=\bref ))\*(0x[0-9a-fA-F]+|\d+)')
    # a cast-prefixed constant deref (`(uint*)*16`, from a folded
    # null-base address) is not a multiplication: the paren group is
    # type-shaped (ends in `*`), so the inner `*` is a redundant
    # deref -- the cast already provides pointerhood. `(a+b)*16`
    # (operand, not cast) never matches and stays untouched.
    _CAST_NCONST_RX = re.compile(
        r'\(([A-Za-z_.<>\,\[\]\*? ]+\*)\)\*(0x[0-9a-fA-F]+|\d+)')
    _RCONST_RX = re.compile(r'\breturn\s+\*(0x[0-9a-fA-F]+|\d+)\s*;')
    _LVAL_OFF_RX = re.compile(
        r'^((?:[A-Za-z_$][\w$]*|typeof\([^()]*\))(?:\.[A-Za-z_$][\w$]*)*)'
        r'\s*\+\s*((?:\([^=]*?\)|[^=;])+?)\s*=')
    _DATA_ADDR_RX = re.compile(r'&(data_[0-9a-fA-F]+)')
    _TYPEOF_STORE_0_RX = re.compile(r'^(\s*)typeof\([^)]*\)\s*=\s*[^=].*;')
    _DEFAULT_OP_RX = re.compile(r'(?<![:\w])\bdefault(?=\s*[><=!&|+*/%]|\s*\.)')
    _DEFAULT_DEQUE_RX = re.compile(r'\bdefault(?:\s+default)+\b|\(\s*\w+\s+default\s*\)')
    _FLAG_SENTINEL_RX = re.compile(r'\x01[^;\r\n]*;')

    def _fix_select(self, ln: str) -> str:
        """`(c ? Y)` (lifter select with no false branch) -> `(c ? Y : default)`.
        Only `?` marks inside paren groups that contain no `:` are touched;
        full `? :` ternaries and unknown-value `default`s already passed."""
        if '?' not in ln:
            return ln
        # NOTE: no whole-line `':' in ln` fast-reject here -- a `:` can sit
        # inside an unrelated string literal (`string.IndexOf(";/?:@&=+_,",
        # c)`) or in a real ternary elsewhere on the same line, and either
        # one used to skip this whole line, select mark and all. The loop
        # below already re-checks `:` per paren GROUP (`ln[k:j]`), which is
        # the actually-correct, narrower rule this docstring describes.
        n = len(ln)
        mk, _ = _mask_line_spans(ln, False)
        i = 0
        while i < n:
            qi = mk.find('?', i)
            if qi < 0:
                break
            if _in_string(ln, qi):
                # a `?` inside a string/char literal is text, not a select
                # mark (`obj17.ctor("Touch Touch Contact?")` was getting
                # ` : default` appended after the literal)
                i = qi + 1
                continue
            nxt1 = mk[qi + 1] if qi + 1 < n else ''
            prv1 = mk[qi - 1] if qi > 0 else ''
            if nxt1 == '?':
                # `??` -- the second `?` is part of the operator too
                i = qi + 2
                continue
            if nxt1 in ('.', '[') or prv1 == '?' or _closes_nullable_type(ln, qi):
                # `?.`/`?[`/`??` are null operators, and a `?` that closes a
                # nullable TYPE spelling (`typeof(int?)`, `Foo<T?>`,
                # `(int?)v`, `x is int?`, a nullable generic argument) is not
                # the lifter's no-false-arm select mark: appending a false arm
                # inside those parens corrupts the expression
                # (`typeof(int? : default)`, 40 mscorlib syntax errors).
                # `_closes_nullable_type` is the SAME predicate
                # `_strip_dangling_default` uses, so the two passes can never
                # disagree about one `?` again.
                i = qi + 1
                continue
            k = qi - 1
            depth = 0
            while k >= 0:
                c2 = mk[k]
                if c2 == ')':
                    depth += 1
                elif c2 == '(':
                    if depth == 0:
                        break
                    depth -= 1
                k -= 1
            if k < 0:
                break
            # the select's expression ends at the first statement-level `;`
            # AFTER the mark (for-headers: the `;` between cond and incr), or
            # at the group's `)` when no `;` intervenes (while/if/assignment,
            # including parenthesized selects before a comma/`;`)
            j = qi + 1
            depth = 0
            while j < n:
                c2 = mk[j]
                if c2 == '(':
                    depth += 1
                elif c2 == ')':
                    if depth == 0:
                        break
                    depth -= 1
                elif c2 == ';' and depth == 0:
                    break
                j += 1
            if any(mk[_m] == ':' and not _in_string(mk, _m) for _m in range(k, j)):
                # the group is already a ternary; never re-process this `?`
                # (j can sit BEFORE the `?` inside a `for` header, so a bare
                # `i = j` would re-find the same mark forever). A `:` inside a
                # STRING literal in this span (`string.IndexOf(";/?:@&", c)`)
                # is not a real ternary colon and must not count here.
                i = qi + 1
                continue
            ln = ln[:j] + ' : default' + ln[j:]
            n = len(ln)
            mk, _ = _mask_line_spans(ln, False)
            i = j + len(' : default')
        return ln

    def _unsafify(self, text: str) -> str:
        """Rewrite residual native pointer syntax into parseable unsafe C#.
        `*(E + N)` (a deref of a pointer-arithmetic base) becomes
        `((byte*)E + N)[0]`; a bare-pointer deref `*E` becomes
        `((byte*)E)[0]`; a raw-offset STORE lvalue `E + N = v` becomes
        `((byte*)E + N)[0] = v`. Only the outermost offset is peeled per
        pass; nested derefs re-enter through the loop. `&objN` argument
        residues become `ref objN`."""
        # fix 165: the paren-matched arm below peels exactly ONE `*(EXPR)`
        # per iteration, so the old fixed 16-iteration bound silently left
        # raw `*(*(...)...)` behind on any line with more than 16 derefs
        # (UnitInformationSummaryTabContent.InitContents: 20 on one
        # ternary chain -> 4 raw remained, and `*(A.B + 0x2a)` is not C#:
        # 258 parse ERROR nodes from that one statement). Bound by the
        # text's own deref count instead; each iteration consumes at least
        # one `*(`, and the rewrite never introduces a new one, so this
        # always terminates.
        _bound = 16 + 2 * text.count('*(')
        for _ in range(_bound):
            m = text
            masked, _ = _mask_line_spans(text, False)
            text = self._sub_outside_literals(self._CAST_NCONST_RX, r'(\1)\2', text, masked)
            text = self._sub_outside_literals(self._DSTAR_RX, r'((byte*)\1)[0]', text, masked)
            text = self._sub_outside_literals(self._NCONST_RX, r'((byte*)\1)[0]', text, masked)
            text = self._sub_outside_literals(self._NCONST_OPEN_RX, r'((byte*)\1)[0]', text, masked)
            text = self._widen_marked(text)
            if text == m:
                m2 = self._LVAL_OFF_RX.match(text)
                if m2:
                    text = '((byte*)%s + %s)[0] = %s' % (m2.group(1), m2.group(2),
                                             text[m2.end():].lstrip())
                else:
                    masked, _ = _mask_line_spans(text, False)
                    mm = _RX_7.search(masked)
                    if mm:
                        i = mm.start() + 1
                        depth = 0
                        j = i
                        while j < len(text):
                            ch = masked[j]
                            if ch == '(':
                                depth += 1
                            elif ch == ')':
                                depth -= 1
                                if depth == 0:
                                    break
                            j += 1
                        if j < len(text):
                            inner = text[i + 1:j]
                            om = self._DEREF_OFF.search(inner)
                            if om:
                                off = om.group(2)
                                sign = om.group(1)
                                base = inner[:om.start()].rstrip('+- ')
                                repl = '((byte*)%s %s %s)[0]' % (base, sign, off)
                                text = text[:mm.start()] + repl + text[j + 1:]
                            # a bare `=` guards against converting an
                            # inner that's actually an assignment/
                            # statement blob, not a real dereference
                            # target -- but `[=;]` also matches the `=`
                            # inside `==`/`!=`/`<=`/`>=`, so any deref
                            # target containing a plain COMPARISON (a
                            # CMOV-derived ternary's condition, e.g.
                            # `*(obj6 + 0x0) == obj7 ? obj6 : 0`, batch
                            # 27) silently skipped conversion, leaving the
                            # raw `*(...)` form -- not just imprecise
                            # output, that raw form is a genuine parse
                            # error whenever the paren-matched inner isn't
                            # a bare identifier (ground-truthed:
                            # `XmlWriterSettings.cs`). Only a real
                            # assignment operator -- `=` not part of one
                            # of those four comparison operators -- or a
                            # statement-terminating `;` should still
                            # block the conversion.
                            elif not _RX_14.search(inner):
                                text = text[:mm.start()] + '((byte*)%s)[0]' % inner + text[j + 1:]
                    if text == m:
                        break
        # fix 134: a marker that never met its deref spells nothing
        if '(__w_' in text:
            masked, _ = _mask_line_spans(text, False)
            text = self._sub_outside_literals(self._WMARK_ANY_RX, '', text, masked)
        return text

    _WMARK_RX = re.compile(r'\(__w_(sbyte|short|ushort|int)\)\*\(')
    _WMARK_ANY_RX = re.compile(r'\(__w_(?:sbyte|short|ushort|int)\)')

    def _widen_marked(self, text: str) -> str:
        """Fix 134: `(__w_T)*(E + N)` -> `((T*)((byte*)E + N))[0]`: the
        native load width (lifter `_width_mark`), byte-addressed
        displacement first, then the width cast (as fix 124 stores).
        Outermost marker first; nested derefs re-enter via the loop."""
        if '(__w_' not in text:
            return text
        for _ in range(32):
            masked, _ = _mask_line_spans(text, False)
            mm = self._WMARK_RX.search(masked)
            if not mm:
                break
            ty = mm.group(1)
            i = mm.end() - 1
            depth = 0
            j = i
            while j < len(text):
                ch = masked[j]
                if ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= len(text):
                text = text[:mm.start()] + text[mm.end() - 2:]
                continue
            inner = text[i + 1:j]
            om = self._DEREF_OFF.search(inner)
            if om:
                base = inner[:om.start()].rstrip('+- ')
                repl = '((%s*)((byte*)%s %s %s))[0]' % (ty, base, om.group(1), om.group(2))
            else:
                repl = '((%s*)((byte*)%s))[0]' % (ty, inner)
            text = text[:mm.start()] + repl + text[j + 1:]
        return text

    @staticmethod
    def _sanitize_dollar(ln: str) -> str:
        """Replace `$` in code only; C# identifiers cannot carry it.

        Metadata names can (Burst's `$BurstManaged`), so the char is
        sanitized -- but a blanket line replace corrupted every string
        literal it touched: JSON.NET's wire names became `_type`/`_id`/
        `_values`, the UTF7 direct-character set lost its `$`, and a
        money template became `MONEY: _`. Strings, chars and comments
        keep their bytes.
        """
        out = []
        n = len(ln)
        i = 0
        while i < n:
            if ln.startswith('//', i):
                out.append(ln[i:])
                break
            if ln.startswith('/*', i):
                j = ln.find('*/', i + 2)
                if j < 0:
                    out.append(ln[i:])
                    break
                out.append(ln[i:j + 2])
                i = j + 2
                continue
            if ln.startswith('$@"', i):
                j = i + 3
                while j < n:
                    if ln.startswith('""', j):
                        j += 2
                        continue
                    if ln[j] == '"':
                        j += 1
                        break
                    j += 1
                out.append(ln[i:j])
                i = j
                continue
            if ln.startswith('$"', i):
                j = i + 2
                while j < n:
                    if ln[j] == '\\':
                        j += 2
                        continue
                    if ln[j] == '"':
                        j += 1
                        break
                    j += 1
                out.append(ln[i:j])
                i = j
                continue
            if ln.startswith('@"', i):
                j = i + 2
                while j < n:
                    if ln.startswith('""', j):
                        j += 2
                        continue
                    if ln[j] == '"':
                        j += 1
                        break
                    j += 1
                out.append(ln[i:j])
                i = j
                continue
            c = ln[i]
            if c in ('"', "'"):
                j = i + 1
                while j < n:
                    if ln[j] == '\\':
                        j += 2
                        continue
                    if ln[j] == c:
                        j += 1
                        break
                    j += 1
                out.append(ln[i:j])
                i = j
                continue
            out.append('_' if c == '$' else c)
            i += 1
        return ''.join(out)

    # ------------------------------------------------------------------
    # static-field spelling: `typeof(X).f` -> `X.f`, READ or STORED
    #
    # `typeof(X)` is a System.Type, so `typeof(X).f` is not a static-field
    # access at all -- it is a MISSING MEMBER on Type, a binding error the
    # tree-sitter gate cannot see. `sugar._fold_static_addrs` mints that
    # spelling on purpose from `typeof(X).__static_fields + N`, and the
    # klass-chain named-slot path mints the same shape for a named static;
    # both are one defect one layer apart, so both are rewritten here --
    # LAST, after every pass that keys on the old spelling (`_sfblob_dedupe`
    # blob twins), and only where the field's metadata identity is proved.
    #
    # ONE predicate decides BOTH statement forms: `_sf_proof`, with an
    # explicit `write` mode. Round 8 removed the older `_TYPEOF_KSTORE_RX`,
    # a line-start regex that rewrote the store with NO field-row proof and
    # NO collision gate; two passes answering "may I spell this as `X.f`?"
    # differently is the bug, not a design (round 7's `_fix_select` /
    # `_strip_dangling_default` lesson). Round 2 of that repair added the
    # mode after review: the field-row clause proves OWNERSHIP, and a WRITE
    # needs a second fact on top -- that the field is assignable (no
    # `readonly`, no get-only auto-property). The two differences between
    # the modes are exactly the facts a write needs and a read does not:
    #   * W  assignability (`_sf_unwritable`): `FA_INITONLY` is CS0198 and a
    #        get-only auto-property is CS0200 -- both legal to READ, and
    #        `_static_field_row` never looked at either;
    #   * R  the `System.Type`/klass deny set (`_sf_type_surface`) is
    #        READ-only: its rationale is "do not read a Type INSTANCE member
    #        through the type name". A store cannot be a Type member at all
    #        -- assigning `typeof(X).f` can only mean X's static field -- so
    #        on the store form the field-row proof is the whole name proof
    #        and the deny set does not fire.
    # The matchers below are RECOGNIZERS (they produce a `(type text,
    # member, form)` question), never decisions: `_SFSPELL_MEMBER_RX` sees a
    # closed dotted type text, `_sf_generic_write_sites` sees the
    # constructed-generic text a store may keep. A store that fails any
    # clause keeps `typeof(X).f = v;` byte-identically, exactly like a read.
    _SFSPELL_TYPE_RX = re.compile(r'^[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*$')
    _SFSPELL_BLOB_RX = re.compile(
        r'typeof\(([A-Za-z_][\w.]*)\)\.__static_fields'
        r'\s*\+\s*(0x[0-9a-fA-F]+|\d+)')
    _SFSPELL_MEMBER_RX = re.compile(r'typeof\(([A-Za-z_][\w.]*)\)\.([A-Za-z_][\w]*)')
    # The tail of a WRITE: plain/compound assignment, `??=`, `++`/`--`.
    # A recognizer only, and deliberately narrow. `==`, `!=`, `<=`, `>=` are
    # reads, and so is `=>` (a lambda arrow is not an assignment), which is
    # why the plain `=` arm excludes a following `=` OR `>`.
    _SFSPELL_WRITE_TAIL_RX = re.compile(
        r'\s*(?:=(?![=>])|\?\?=|<<=|>>=|[-+*/%&|^]=|\+\+|--)')
    # `_mask_line_spans` blanks literals and comments with NULs; for the
    # statement-form classifier a masked run is just whitespace (a comment
    # between the member and its `=` is not an operator).
    _SFSPELL_NUL_RX = re.compile('\x00+')
    _SFSPELL_LOCAL_RX = re.compile(
        r'(?:^|[;{}(]\s*|\bout\s+|\bref\s+|\bin\s+)'
        r'[A-Za-z_][\w.<>,\[\]?]*(?:<[^<>()]*>)?[\[\]?]*\s+'
        r'([A-Za-z_][\w]*)\s*(?:=|;|\bin\b|\))')

    def _sf_scope_names(self, lines):
        """Identifiers in this body that could shadow a bare type spelling.

        A local/parameter of the same name as the type would turn `X.f`
        into a member access on that value (or an error), so the rewrite
        keeps the `typeof` spelling there. Sources, all cheap: metadata
        parameters, the lifter/dec type maps (they are keyed by every temp
        the body can mention), and the declaration shapes the renderer
        itself produced.

        `~80 tests build a Decompiler with __new__` (CLAUDE.md): `self.L` and
        the per-instance maps are not always there, and a missing one is not
        an error -- it is simply less shadowing evidence, so the caller
        declines instead of the rewrite running half-proved.
        """
        names = set()
        L = getattr(self, 'L', None)
        if L is None:
            return names
        m = getattr(L, '_current_method', None)
        try:
            for p in L.meta.method_params(m):
                names.add(p.name)
                try:
                    names.add(safe_ident(sanitize(p.name)))
                except Exception:
                    pass
        except Exception:
            pass
        for mp in ('_var_types', 'slot_types', '_type_hints'):
            try:
                names.update(getattr(L, mp, {}) or {})
            except Exception:
                pass
        try:
            names.update(self._var_types or {})
        except Exception:
            pass
        for ln in lines:
            if ' ' not in ln:
                continue
            masked, _ = _mask_line_spans(ln, False)
            for mm in self._SFSPELL_LOCAL_RX.finditer(masked):
                names.add(mm.group(1))
        names.discard('')
        return names

    @staticmethod
    def _nm(meta, cell):
        """The text of a metadata name cell, without assuming its shape.

        Real metadata hands the same conceptual "name" over in three forms:
        an already-decoded `str` (the Live Limbus rows), `bytes`, or a
        string-table INDEX into `meta.getstr`. `getstr` raises on a `str`, so
        calling it unconditionally lost every member name and left the
        shadowing check silently empty; passing the cell through lost every
        int-indexed table. Decode bytes, pass str through, index ints -- one
        helper, no guessing.
        """
        if isinstance(cell, str):
            return cell
        if isinstance(cell, (bytes, bytearray)):
            return bytes(cell).decode('utf-8', 'replace')
        try:
            got = meta.getstr(cell)
        except Exception:
            return None
        return got if isinstance(got, str) else None

    def _td_idx_unique_by_name(self, full):
        """The ONE TypeDef whose `(namespace, name)` spells `full`, else None.

        `sugar._td_idx_by_name` keeps the FIRST row for a duplicated key
        (`setdefault`), so a spelling two rows share resolves silently to one
        of them -- and a rewrite proved against that row could name the other
        type's field. This map kills a duplicate key outright (None), so the
        proof declines instead of guessing. Built once per instance: TypeDef
        indices are binary-local (CLAUDE.md).
        """
        L = getattr(self, 'L', None)
        if L is None:
            return None
        cache = self.__dict__.setdefault('_sf_tdname_uniq', None)
        if cache is None:
            cache = {}
            try:
                meta = L.meta
                for i, td in enumerate(meta.typedefs):
                    ns = self._nm(meta, td.namespace) or ''
                    nm = self._nm(meta, td.name) or ''
                    key = (ns, nm)
                    cache[key] = None if key in cache else i
            except Exception:
                cache = {}
            self.__dict__['_sf_tdname_uniq'] = cache
        if '.' in full:
            ns, nm = full.rsplit('.', 1)
        else:
            ns, nm = '', full
        return cache.get((ns, nm))

    def _sf_blob_field(self, ty, off):
        """Static-field name at blob offset `off` of `ty`, or None.

        Routed through the UNIQUE TypeDef so a duplicated spelling cannot
        resolve the offset against another type's static block.
        """
        td = self._td_idx_unique_by_name(ty)
        if td is None:
            return None
        L = getattr(self, 'L', None)
        if L is None:
            return None
        try:
            k = int(off, 16) if isinstance(off, str) and off.startswith('0x') \
                else int(off)
        except Exception:
            return None
        try:
            ent = L.il.static_off_path(td, k)
        except Exception:
            return None
        return ent[0] if ent is not None else None

    def _current_td_index(self):
        """Index of the TypeDef this body belongs to, or None.

        `_setup_entry` stores the TypeDef ROW in `L._current_td` while the
        unit stubs (and some call sites) store the INDEX; assuming either one
        silently disabled the shadowing gate for every method (indexing
        `typedefs` with a row raises, and the exception path returned "no
        evidence"). Resolve both shapes here, once, and cache the identity
        scan per instance.
        """
        L = getattr(self, 'L', None)
        if L is None:
            return None
        cur = getattr(L, '_current_td', None)
        if cur is None:
            return None
        if isinstance(cur, int):
            return cur
        idx = getattr(cur, 'index', None)
        if isinstance(idx, int):
            return idx
        cache = self.__dict__.setdefault('_sf_td_obj_cache', {})
        key = id(cur)
        if key in cache:
            return cache[key]
        found = None
        try:
            for i, td in enumerate(L.meta.typedefs):
                if td is cur:
                    found = i
                    break
        except Exception:
            found = None
        cache[key] = found
        return found

    def _sf_member_names(self):
        """`(names, nested_td)` for the type this body belongs to, or None.

        Fields, properties, events, NESTED TYPES and METHOD names all shadow
        a bare type spelling: `Vector3.x` inside a class that declares its own
        `Vector3` field/property/event/nested type/method binds to that member
        instead of to the type. `nested_td` maps a nested type's name to its
        TypeDef row so the proof can tell "the nested type I am spelling"
        (the intended target) from a same-named member that shadows it.

        None means NO member evidence -- a bare spelling then declines
        (decline-by-default); only a dotted spelling may proceed without it.
        """
        L = getattr(self, 'L', None)
        if L is None:
            return None
        td_idx = self._current_td_index()
        if td_idx is None:
            return None
        names = set()
        nested = {}
        try:
            meta = L.meta
            td = meta.typedefs[td_idx]
            for k in range(td.field_count):
                fi = td.field_start + k
                if 0 <= fi < len(meta.fields):
                    nm = self._nm(meta, meta.fields[fi].name)
                    if nm:
                        names.add(nm)
            for k in range(getattr(td, 'property_count', 0)):
                nm = self._nm(meta, meta.properties[td.property_start + k][0])
                if nm:
                    names.add(nm)
            for k in range(getattr(td, 'event_count', 0)):
                nm = self._nm(meta, meta.events[td.event_start + k][0])
                if nm:
                    names.add(nm)
            for k in range(getattr(td, 'nested_count', 0)):
                ni = meta.nested_types[td.nested_start + k]
                if not (0 <= ni < len(meta.typedefs)):
                    continue
                nm = self._nm(meta, meta.typedefs[ni].name)
                if nm:
                    names.add(nm)
                    nested.setdefault(nm, ni)
            for k in range(getattr(td, 'method_count', 0)):
                mi = getattr(td, 'method_start', 0) + k
                if 0 <= mi < len(meta.methods):
                    nm = self._nm(meta, meta.methods[mi].name)
                    if nm:
                        names.add(nm)
        except Exception:
            return None
        return (names, nested)

    def _static_field_row(self, td_idx, name):
        """`(declaring TypeDef, FieldDef row)` of the ONE static field that
        `td_idx` itself declares under storage name `name`, else None.

        `static_off_names` -- the authority the fold resolved the offset
        with -- lists exactly this set (td's OWN statics, literals excluded),
        so a name it produced is a declared static field of td by
        construction. This re-derives it from the FIELD TABLE by name, which
        is the independent fact the re-resolution test asserts on.
        """
        L = getattr(self, 'L', None)
        if L is None:
            return None
        il = L.il
        meta = L.meta
        try:
            td = meta.typedefs[td_idx]
        except Exception:
            return None
        hits = []
        for k in range(td.field_count):
            fi = td.field_start + k
            if not (0 <= fi < len(meta.fields)):
                continue
            attrs = field_attrs(il, meta.fields[fi])
            if not (attrs & FA_STATIC) or (attrs & FA_LITERAL):
                continue
            if _storage_name(il, fi) == name:
                hits.append(fi)
        if len(hits) != 1:
            return None
        return (td_idx, hits[0])

    def _sf_name_hidden(self, td_idx, name):
        """True when an ANCESTOR static also carries `name`.

        C# would bind `X.name` to X's own field, but the *intended* owner is
        then ambiguous between two static slots, and this decompiler cannot
        prove which one the native read meant: decline.
        """
        L = getattr(self, 'L', None)
        if L is None:
            return True                  # no chain evidence: decline
        il = L.il
        try:
            chain = il.base_chain_tds(td_idx) or ()
        except Exception:
            return True
        for anc in chain[1:]:
            if self._static_field_row(anc, name) is not None:
                return True
        return False

    # ------------------------------------------------------------------
    # the WRITE side of the same decision: two store-only facts and one
    # store-only spelling freedom. None of this is a second predicate -- the
    # naming decision stays `_sf_proof`, called with `write=True`.
    # ------------------------------------------------------------------

    def _sf_write_tail(self, masked, pos):
        """True when the access ending at `pos` is WRITTEN, not read.

        A recognizer for the statement form only: `= v`, `+= v`, `??= v`,
        `++` are writes; `== v`, `!= v`, `<= v`, `>= v` and `=>` are reads.
        The write-specific FACTS are `_sf_proof(..., write=True)`'s business.

        `_mask_line_spans` NUL-blanks every literal and comment, so the raw
        characters after `pos` are not the operators as written: a comment
        between the member and its `=` (`typeof(X).f /* note */ = 1;`) leaves
        a NUL run, and matching the raw text would classify that STORE as a
        read and slip it past the assignability clause. So the NUL runs are
        folded to a space first, which is what they are to the grammar. The
        fold runs over the WHOLE remainder before the match, not over a fixed
        window: a comment longer than the window would hide the operator and
        hand a store to the read leg (`typeof(X).ro /*60 chars*/ = 0;`).
        """
        tail = self._SFSPELL_NUL_RX.sub(' ', masked[pos:])
        return self._SFSPELL_WRITE_TAIL_RX.match(tail) is not None

    def _sf_split_instantiation(self, ty):
        """`(base text, arity)` for a constructed-generic C# spelling.

        `Vector<int>` -> `('Vector', 1)`, `Ns.Map<string, List<int>>` ->
        `('Ns.Map', 2)`: the arity is the count of TOP-LEVEL arguments (a
        nested `<...>` belongs to its argument, not to another level), which
        is what the metadata arity name `` `N `` counts.

        Declines (None) on: no `<...>`, more than one top-level group, a
        group that is not the text's tail, an empty argument, an argument
        that is not itself a type spelling, and any text carrying characters
        no C# type spelling has (`\\``, `[]`, `?`, `*`, `&`, spaces).
        """
        if not isinstance(ty, str) or '<' not in ty:
            return None
        start = ty.find('<')
        base = ty[:start]
        if not self._SFSPELL_TYPE_RX.match(base):
            return None
        depth = 0
        arity = 1
        k = start
        while k < len(ty):
            c = ty[k]
            if c == '<':
                depth += 1
                if depth > 8:
                    return None          # absurd nesting: decline
            elif c == '>':
                depth -= 1
                if depth == 0:
                    if k != len(ty) - 1:
                        return None      # something follows the group
                    break
            elif c == ',' and depth == 1:
                arity += 1
            elif c == ' ' and depth >= 1:
                pass                     # `Map<string, List<int>>`
            elif c not in '.,<>' and not (c.isalnum() or c == '_'):
                return None              # `[]`, `?`, `*`, backtick, top-level space
            k += 1
        else:
            return None                  # unbalanced
        args = self._sf_top_level_args(ty[start + 1:-1])
        if not args:
            return None                  # `Foo<>`, `Foo<int,>`, unbalanced
        # every argument must be a type spelling itself (recursively)
        for arg in args:
            if '<' in arg:
                if self._sf_split_instantiation(arg) is None:
                    return None
            elif not self._SFSPELL_TYPE_RX.match(arg):
                return None
        return (base, arity)

    @staticmethod
    def _sf_top_level_args(text):
        """The comma-separated arguments of a generic list, or None."""
        out = []
        depth = 0
        cur = []
        for c in text:
            if c == '<':
                depth += 1
            elif c == '>':
                depth -= 1
                if depth < 0:
                    return None
            if c == ',' and depth == 0:
                out.append(''.join(cur).strip())
                cur = []
                continue
            cur.append(c)
        if depth != 0:
            return None
        out.append(''.join(cur).strip())
        return out if all(out) else None

    def _sf_write_target(self, ty):
        """`(TypeDef index, binding first segment, arity)` for a WRITE, else None.

        A write does not need the type text to be a closed, NAMEABLE spelling
        the way a read does. A read through `X.f` binds to whatever `X` names
        in scope, so the read leg insists on a name it can resolve to exactly
        one TypeDef (`_SFSPELL_TYPE_RX`). A store cannot be a `System.Type`
        member access at all -- assigning `typeof(X).f` can only mean X's
        static field -- and the text is already the C# type spelling the
        store will emit, so a constructed generic keeps it (`Vector<int>.f =
        v;` is valid C#, `typeof(Vector<int>).f = v;` is not).

        What the store still has to prove is OWNERSHIP, so the text must name
        exactly ONE TypeDef: the base spelling resolves as-is, a constructed
        generic resolves through the metadata arity name `` `N `` (the row
        the FIELD TABLE lives on). Anything else declines.
        """
        split = self._sf_split_instantiation(ty)
        if split is None:
            if not self._SFSPELL_TYPE_RX.match(ty):
                return None
            base, arity = ty, 0
        else:
            base, arity = split
        if any(seg.startswith('__') for seg in base.split('.')):
            return None                  # `__c`-style display classes
        key = base if not arity else '%s`%d' % (base, arity)
        td = self._td_idx_unique_by_name(key)
        if td is None:
            return None                  # no unique TypeDef for this spelling
        return (td, base.split('.')[0], arity)

    def _sf_unwritable(self, row):
        """True when the proved member cannot be WRITTEN from this body.

        THE ONE PLACE holding the write-only facts. `_static_field_row`
        filters `FA_STATIC` and `!FA_LITERAL` and nothing else, so it proves
        OWNERSHIP -- that `X.f` is that one static FieldDef -- while saying
        nothing about writing. A write needs three things and a read needs
        only the first:
          1. OWNERSHIP (the caller's gate, `_static_field_row`);
          2. ASSIGNABILITY: `FA_INITONLY` is `static readonly` and `X.f = v`
             is CS0198; a get-only auto-property is CS0200;
          3. ACCESSIBILITY from the body being emitted: the emitter keeps the
             modifier (`internal static bool X { get; private set; }`,
             PlayerLoopHelper.cs:74), so a private setter is CS0272 from
             another type, and CS0122 for a private FIELD.
        Census, reproduced by the scratch helpers `%TEMP%\\r8_write_census.py`,
        `%TEMP%\\r8_backing_count.py` and `%TEMP%\\r8_bucket_audit.py`.
        SCOPING: rows are STATIC, non-literal fields whose RAW name has the
        compiler's auto-property shape `<X>k__BackingField`. Every one of them
        HAS a property row (0 rows lack one on both fixtures), so the bucket
        that used to be called "unresolvable" is really **set-only**: the row
        exists with no getter cell (< 0), `auto_property_maps` maps only
        getter-bearing rows, and `_sf_unwritable`'s BACKING-SHAPE clause
        refuses it (`auto_property_name` is None while the name has the
        compiler's shape) -- a set-only property cannot be a C# auto-property
        (CS8051), so the property is not the right spelling and the store is
        refused.
        Buckets per fixture -- total / initonly / set-only-unmapped /
        get-only / settable-and-mapped:
          unitask              48 / 29 / 3 /  7 /  9
          survivors         79 / 20 / 5 /  9 / 45
        (29+3+7+9 = 48 and 20+5+9+45 = 79; `r8_bucket_audit.py` also reports
        the raw setter-bearing counts 12 and 50, i.e. settable-and-mapped plus
        the set-only rows.)
        The settable setters: unitask **NONE public (5 private, 4 assembly)**,
        survivors 24 private, 11 assembly, 10 public. So 44 of the 54
        settable backings on these two fixtures would be CS0272 from another
        type -- the population this clause serves.
        The accounting styles reconcile: counting every NON-SETTABLE backing
        as refused (initonly + set-only + get-only) gives unitask 39 refused /
        9 admitted and survivors 34 / 45; counting only the MAPPED rows gives
        unitask 16 (7 refused + 9 admitted) and survivors 74 (29 refused + 45
        admitted). The 1,661 and 3,309 initonly totals are over ALL static
        non-literal fields, which is why they exceed the backing buckets.
        NOT CHECKED HERE, and pre-existing for reads too: TYPE-level
        accessibility (a private/internal TYPE named from another image) --
        this clause proves the MEMBER's access, not its type's.
        The auto-property case reads the setter FROM THE PROPERTY ROW (whose
        accessor indices are RELATIVE to the type's method range) and checks
        that setter's own access bits against the body's type; the
        plain-field case checks the FIELD's access bits the same way. No
        body type, no metadata, an unknown mask (0 = compiler-controlled), or
        an unresolvable property row all DECLINE.
        """
        L = getattr(self, 'L', None)
        if L is None:
            return True                  # no metadata: decline
        il = L.il
        meta = L.meta
        td_idx, fi = row
        body = self._current_td_index()
        if body is None:
            return True                  # cannot tell where this is called
        try:
            attrs = field_attrs(il, meta.fields[fi])
        except Exception:
            return True
        if attrs & FA_INITONLY:
            return True                  # CS0198
        try:
            prop = auto_property_name(il, fi)
        except Exception:
            return True                  # cannot tell: decline
        if prop is None:
            raw = meta.fields[fi].name
            if not isinstance(raw, str):
                raw = self._nm(meta, raw)
            if isinstance(raw, str) and raw.startswith('<') \
                    and raw.endswith('>k__BackingField'):
                return True              # backing shape, property did not resolve
            return not self._sf_accessible(td_idx, attrs & 7, body)
        setter = self._sf_property_setter(td_idx, prop)
        if setter is None:
            return True                  # get-only: CS0200
        try:
            bits = meta.methods[setter].flags & 7
        except Exception:
            return True                  # unknown accessor flags: decline
        return not self._sf_accessible(td_idx, bits, body)

    def _sf_property_setter(self, td_idx, prop):
        """Setter METHOD index from the property row of `td_idx`, else None.

        Read from the row, not by scanning for a method named `set_<prop>`:
        the row is the compiler's own (name, getter, setter) triple, and the
        method scan cannot tell an accessor from an ordinary method that
        happens to carry that name. The row's accessor indices are RELATIVE
        to the type's method range (`Emitter._rel_method` is the other
        reader), so the returned index is the absolute MethodDef index.
        """
        L = getattr(self, 'L', None)
        if L is None:
            return None                  # no metadata: decline
        meta = L.meta
        try:
            td = meta.typedefs[td_idx]
        except Exception:
            return None
        for k in range(getattr(td, 'property_count', 0)):
            pi = getattr(td, 'property_start', 0) + k
            if not (0 <= pi < len(meta.properties)):
                continue
            row = meta.properties[pi]
            if self._nm(meta, row[0]) != prop:
                continue
            rel = row[2] if len(row) > 2 else None
            if not isinstance(rel, int) or rel < 0:
                return None              # declared with no setter
            # property/event accessor rows are RELATIVE to the type's method
            # range (metadata v27+; `Emitter._rel_method` is the other reader)
            mi = getattr(td, 'method_start', 0) + rel
            return mi if 0 <= mi < len(meta.methods) else None
        return None

    def _sf_td_image(self, td_idx):
        """Image (assembly) index of a TypeDef, or None.

        IL2CPP splits a binary's metadata into images, one per assembly, and
        `internal` visibility is per image -- so this is the fact the
        accessibility check needs. Cached per instance: image ranges are
        binary-local.
        """
        L = getattr(self, 'L', None)
        if L is None:
            return None
        cache = self.__dict__.setdefault('_sf_td_image_cache', None)
        if cache is None:
            cache = {}
            try:
                for i, im in enumerate(L.meta.images):
                    start = getattr(im, 'type_start', 0)
                    count = getattr(im, 'type_count', 0)
                    for k in range(start, start + count):
                        cache.setdefault(k, getattr(im, 'index', i))
            except Exception:
                cache = {}
            self.__dict__['_sf_td_image_cache'] = cache
        if not cache:
            return None                  # no image table: decline
        return cache.get(td_idx)

    def _sf_accessible(self, decl_td, bits, body):
        """True when a member of `decl_td` with access mask `bits` may be
        assigned from `body` (both TypeDef indices).

        The C# rules, decline-by-default on anything unproven:
          6/7 public             -> always;
          body == declaring type -> any mask (a type may use its own members);
          body NESTED inside it  -> any mask too, at any depth and PROTECTED
                                    included (Roslyn receipt in the body
                                    comment; the walk is `_sf_nested_inside`,
                                    whose fact is the metadata owner table);
          1   private            -> only inside the declaring TypeDef itself
                                    (or nested in it);
          3   internal           -> only in the same image/assembly;
          4   protected          -> from a type deriving from it, INCLUDING
                                    when the body is nested inside such a
                                    derived type (`_sf_enclosing_chain`);
          2   private protected  -> that family relation AND same image;
          5   protected internal -> that family relation OR same image;
          0   compiler-controlled, or any unreadable fact -> decline.
        """
        if bits in (6, 7):
            return True
        L = getattr(self, 'L', None)
        if L is None or body is None or decl_td is None or bits == 0:
            return False                 # no evidence / unreadable mask
        if body == decl_td:
            return True                  # inside the declaring type: any member
        # a NESTED type is inside its enclosing type's body, at any depth: C#
        # lets it use EVERY member of the enclosing type, protected included.
        # Roslyn receipt, re-proved on the gate's OWN compiler (SDK 6.0.428
        # Roslyn / C# 10; first observed on 10.0.301 and every cell below
        # re-run on 6.0.428, because `tools/gate.py` uses that one and a
        # citation the gate cannot reproduce is not evidence):
        #   class A { private static int Q; protected static int S;
        #             class N { void M() { A.Q = 1; A.S = 1; } } }
        # compiles clean. The owner fact comes from `_sf_nested_inside` (the
        # metadata owner table), never from `TypeDef.declaring`.
        if self._sf_nested_inside(body, decl_td):
            return True
        if bits == 1:
            return False                 # private: only inside it
        same_image = (self._sf_td_image(body) is not None
                      and self._sf_td_image(body) == self._sf_td_image(decl_td))
        # `family` (protected) is evaluated over the body's ENCLOSING chain,
        # not its base chain alone: a type nested inside a DERIVED type has
        # the same protected access to the base. Roslyn receipts (csc 6.0.428,
        # C# 10) for both cells this fixes:
        #   class C1 { protected static int P; class N { static void M() {
        #              C1.P = 1; } } }                       // nested in owner
        #   class B { protected static int P; }
        #   class D : B { class N { static void M() { B.P = 1; } } }
        # `base_chain_tds(body)` never sees the enclosing chain, which is why
        # the protected arm answered False for both.
        family = False
        for t in self._sf_enclosing_chain(body):
            if t == decl_td:
                continue
            try:
                sup = L.il.base_chain_tds(t) or (t,)
            except Exception:
                return False
            if decl_td in sup:
                family = True
                break
        if bits == 3:
            return same_image
        if bits == 4:
            return family
        if bits == 2:
            return family and same_image
        if bits == 5:
            return family or same_image
        return False

    def _sf_enclosing_chain(self, body):
        """`(body, its owner, the owner's owner, ...)` via the owner table.

        Bounded at 32 hops and cycle-safe, exactly like `_sf_nested_inside`
        (which is this chain minus the first element). The ENCLOSING chain is
        a different relation from `base_chain_tds` (the class hierarchy): a
        nested type inherits its owner's protected/private access to the
        owner's base types, and only this walk knows that.
        """
        out = []
        cur = body
        for _ in range(32):
            if not isinstance(cur, int) or cur in out:
                break
            out.append(cur)
            nxt = self._sf_td_owner(cur)
            if not isinstance(nxt, int):
                break
            cur = nxt
        return tuple(out)

    def _sf_td_owner(self, td_idx):
        """The TypeDef that declares `td_idx` as its NESTED type, or None.

        THE FACT SOURCE IS THE METADATA'S OWN OWNER TABLE: every TypeDef
        carries `nested_start`/`nested_count` into the flat `nested_types`
        list, so inverting that list once per instance gives child -> owner.
        Built lazily through `self.__dict__.setdefault` (TypeDef indices are
        binary-local, CLAUDE.md) and cached whole: the table is one pass over
        the type rows.

        NOT `TypeDef.declaring`. That field is an Il2CppType index -- the same
        coordinate system as `parent`, which `Il2Cpp.base_chain_tds` resolves
        through `self.types` -- so as a TYPEDEF index it is never valid for
        the nested rows: census on the fixtures (unitask n=5,534: 3,560
        negative and 1,974 >= typedef count; survivors n=11,570: 7,462
        negative and 4,108 >= typedef count), where the out-of-range counts
        are exactly the `nested_types` row counts (1,974 / 4,108). A walk
        over the raw field therefore answered False for every real pair, i.e.
        the nested-access clause could never fire on production metadata.
        A child listed by TWO owners is a malformed table: it maps to None
        (decline), not to whichever row came first.

        WHAT `declaring` ACTUALLY IS, so nobody re-tries the raw reading: it is
        an Il2CppType index (the `parent` coordinate system, which
        `Il2Cpp.base_chain_tds` resolves through `self.types`). Measured on
        unitask by resolving it through `il.types`: all 1,974 nested rows are
        readable, 1,972 resolve to exactly their owner's TypeDef (kinds:
        CLASS 1,685 / VALUETYPE 287 / STRING 2), so the field is usable ONLY
        through the type table. The owner table is used instead because it is
        metadata-direct (no binary, no registration phase), exact
        (1,974 / 1,974 and 4,108 / 4,108 pairs) and cycle-free by
        construction.
        """
        L = getattr(self, 'L', None)
        if L is None:
            return None
        cache = self.__dict__.setdefault('_sf_nested_owner_cache', None)
        if cache is None:
            cache = {}
            try:
                meta = L.meta
                owners = {}
                for td in meta.typedefs:
                    start = getattr(td, 'nested_start', 0)
                    count = getattr(td, 'nested_count', 0)
                    for k in range(start, start + count):
                        if not (0 <= k < len(meta.nested_types)):
                            continue
                        child = meta.nested_types[k]
                        if not isinstance(child, int):
                            continue
                        owners[child] = None if child in owners else td.index
                cache = owners
            except Exception:
                cache = {}
            self.__dict__['_sf_nested_owner_cache'] = cache
        return cache.get(td_idx)

    def _sf_nested_inside(self, body, decl_td):
        """True when `body` is `decl_td` or nested (at any depth) inside it.

        C# gives a nested type the enclosing type's private/protected access
        (Roslyn: `class A { private static int Q; class N { void M() {
        A.Q = 1; } } }` compiles), so this is what makes a non-public member
        of the owner writable from a nested body.

        The walk follows `_sf_td_owner` -- the metadata's owner table, NOT
        `TypeDef.declaring` (see that docstring: `declaring` is an Il2CppType
        index, so the walk over it answered False for 1,974 / 4,108 real
        pairs). Bounded at 32 hops and cycle-safe (a malformed table must not
        hang the pass), and a chain that never reaches `decl_td` says no --
        in particular a type nested inside a DIFFERENT type is not admitted.
        """
        L = getattr(self, 'L', None)
        if L is None or body is None or decl_td is None:
            return False
        if body == decl_td:
            return True
        seen = set()
        cur = body
        for _ in range(32):
            if cur in seen:
                return False
            seen.add(cur)
            nxt = self._sf_td_owner(cur)
            if not isinstance(nxt, int):
                return False
            if nxt == decl_td:
                return True
            cur = nxt
        return False

    def _sf_generic_write_sites(self, masked):
        """`(start, end, type text, member)` for STORE shapes whose type text
        the read matcher cannot parse (a constructed generic), scanned on the
        masked line (a literal is never a spelling; the statement form is
        classified by `_sf_write_tail` from the same masked text).

        A recognizer, not a decision: it only finds the question. Every site
        is answered by `_sf_proof(type_text, member, ..., write=True)`, which
        proves ownership through the metadata arity name and keeps the C#
        spelling the line already carries. A read of the same shape stays
        declined -- a read binds through the type NAME, which is why the read
        leg still insists on `_SFSPELL_TYPE_RX`.
        """
        out = []
        i = masked.find('typeof(')
        while i >= 0:
            j = i + 7
            depth = 0
            k = j
            closed = -1
            while k < len(masked):
                c = masked[k]
                if c == '(':
                    depth += 1
                elif c == ')':
                    if depth == 0:
                        closed = k
                        break
                    depth -= 1
                k += 1
            if closed < 0:
                break
            inner = masked[j:closed]
            if '<' in inner:
                m2 = _RX_6.match(masked[closed + 1:])
                if m2 is not None:
                    # the edit span stops at the member name so the `= v`
                    # tail is left exactly as written
                    end = closed + 1 + m2.end()
                    if self._sf_write_tail(masked, end):
                        out.append((i, end, inner, m2.group(1)))
            i = masked.find('typeof(', closed + 1)
        return out

    # Il2CppClass fields this decompiler spells through a `typeof(...)` value
    # (`_klass_member`'s own vocabulary). Not metadata names, so they cannot
    # be derived from the tables -- a new one can only be added deliberately.
    _SFSPELL_KLASS_MEMBERS = frozenset((
        'static_fields', 'initialized', 'name', 'namespace', 'typeHierarchy',
        'typeHierarchyDepth', 'element_class', 'parent', 'byval_arg',
        'this_arg', 'instance_size', 'natural_size', 'cast_class',
    ))
    # Fallback System.Type surface for a metadata set that cannot be resolved
    # (a fixture whose mscorlib has no unique Type row). The primary gate is
    # `_sf_type_surface()`, built FROM the metadata, so a System.Type member
    # this list misses still declines.
    _SFSPELL_TYPE_SURFACE = frozenset((
        'Name', 'Namespace', 'FullName', 'Assembly', 'AssemblyQualifiedName',
        'BaseType', 'DeclaringType', 'ReflectedType', 'UnderlyingSystemType',
        'TypeHandle', 'GUID', 'Attributes', 'MemberType', 'Module',
        'MetadataToken', 'TypeInitializer',
        # shape predicates
        'IsValueType', 'IsEnum', 'IsArray', 'IsClass', 'IsInterface',
        'IsAbstract', 'IsSealed', 'IsPrimitive', 'IsPointer', 'IsByRef',
        'IsNested', 'IsPublic', 'IsVisible', 'IsSerializable', 'IsSpecialName',
        'IsImport', 'IsCOMObject', 'IsContextful', 'IsMarshalByRef',
        'IsSecurityCritical', 'IsSecuritySafeCritical', 'IsSecurityTransparent',
        'IsSzArray', 'IsVariableBoundArray', 'IsFunctionPointer',
        'IsUnmanagedFunctionPointer', 'IsByRefLike', 'IsGenericParameter',
        'IsGenericMethodParameter', 'IsGenericTypeParameter',
        'IsConstructedGenericType', 'IsGenericType',
        'IsGenericTypeDefinition', 'IsLayoutSequential', 'IsExplicitLayout',
        'IsAnsiClass', 'IsUnicodeClass', 'IsAutoClass', 'IsNotPublic',
        'IsNestedPublic', 'IsNestedPrivate', 'IsNestedFamily',
        'IsNestedAssembly', 'IsNestedFamANDAssem', 'IsNestedFamORAssem',
        'HasElementType',
        # queries / reflection
        'IsAssignableFrom', 'IsSubclassOf', 'GetField', 'GetFields',
        'GetMethod', 'GetMethods', 'GetProperty', 'GetProperties',
        'GetMember', 'GetMembers', 'GetDefaultMembers', 'FindMembers',
        'GetNestedType', 'GetNestedTypes', 'GetConstructor',
        'GetConstructors', 'GetCustomAttributes', 'GetCustomAttribute',
        'GetCustomAttributesData', 'GetTypeHandle',
        'GetInterfaces', 'GetInterface', 'GetInterfaceMap', 'GetEvent',
        'GetEvents', 'GetElementType', 'GetArrayRank', 'GetGenericArguments',
        'GetGenericTypeDefinition', 'GetEnumName', 'GetEnumNames',
        'GetEnumValues', 'GetEnumUnderlyingType', 'GetTypeCode',
        'GetTypeFromHandle', 'GetPseudoCustomAttributes',
        'MakeArrayType', 'MakeGenericType', 'MakePointerType', 'MakeByRefType',
        'InvokeMember', 'ToString', 'GetType', 'Equals', 'GetHashCode',
    ))

    def _sf_type_surface(self):
        """`System.Type`'s own member names, read FROM the metadata.

        The deny side of the member shape must not be a hand-maintained list:
        a `System.Type` member the list misses could be rewritten when the
        spelled type happens to declare a static field with that name. So the
        set is derived from the unique `System.Type` TypeDef (property names
        with the `get_`/`set_` prefix stripped, its methods, its fields), and
        unioned with the emitter's own klass vocabulary. A metadata row that
        appears later can only make this set LARGER, i.e. the pass decline
        more -- never less.
        """
        cache = self.__dict__.setdefault('_sf_type_surface_cache', None)
        if cache is not None:
            return cache
        out = set(self._SFSPELL_KLASS_MEMBERS)
        out.update(self._SFSPELL_TYPE_SURFACE)
        L = getattr(self, 'L', None)
        if L is not None:
            try:
                meta = L.meta
                td_idx = self._td_idx_unique_by_name('System.Type')
                if td_idx is not None:
                    td = meta.typedefs[td_idx]
                    for k in range(getattr(td, 'property_count', 0)):
                        row = meta.properties[td.property_start + k]
                        nm = self._nm(meta, row[0])
                        if nm:
                            out.add(_RX_13.sub('', nm))
                    for k in range(getattr(td, 'method_count', 0)):
                        mi = getattr(td, 'method_start', 0) + k
                        if 0 <= mi < len(meta.methods):
                            nm = self._nm(meta, meta.methods[mi].name)
                            if nm:
                                out.add(_RX_13.sub('', nm))
                    for k in range(getattr(td, 'field_count', 0)):
                        fi = td.field_start + k
                        if 0 <= fi < len(meta.fields):
                            nm = self._nm(meta, meta.fields[fi].name)
                            if nm:
                                out.add(nm)
            except Exception:
                pass
        cache = frozenset(out)
        self.__dict__['_sf_type_surface_cache'] = cache
        return cache

    def _sf_type_rows(self, name):
        """`(kind, row, bits, is_static)` for every row of the UNIQUE
        `System.Type` TypeDef named `name`, or None when no fact was read.

        Round 7 built the deny side as a NAME SET (the fallback list unioned
        with every property/method/field name of Type) and round 8's queue
        asked whether that decision can be TAKEN from the metadata ROW
        instead -- a name list cannot say whether the row is a private
        static field (`_impl`, `s_defaultBinder`) or a public instance
        property (`Name`, `IsValueType`), and a public-only filter would
        throw that fact away. Here the row is read per `(typedef, name)`,
        with its own kind, flags and access bits. A name with NO row is a
        fallback/klass name: no fact, so the caller keeps declining.
        Cached per instance: TypeDef indices and row indices are binary-local.
        """
        cache = self.__dict__.setdefault('_sf_type_rows_cache', None)
        if cache is None:
            cache = {}
            L = getattr(self, 'L', None)
            td = self._td_idx_unique_by_name('System.Type') if L is not None \
                else None
            if td is not None:
                meta = L.meta
                try:
                    trow = meta.typedefs[td]
                    for k in range(trow.field_count):
                        fi = trow.field_start + k
                        if not (0 <= fi < len(meta.fields)):
                            continue
                        nm = self._nm(meta, meta.fields[fi].name)
                        if not nm:
                            continue
                        try:
                            attrs = field_attrs(L.il, meta.fields[fi])
                        except Exception:
                            continue          # unreadable flags: no fact
                        cache.setdefault(nm, []).append(
                            ('field', fi, attrs & 7, bool(attrs & FA_STATIC)))
                    for k in range(getattr(trow, 'property_count', 0)):
                        pi = trow.property_start + k
                        if not (0 <= pi < len(meta.properties)):
                            continue
                        nm = self._nm(meta, meta.properties[pi][0])
                        if nm:
                            attrs = meta.properties[pi][3] \
                                if len(meta.properties[pi]) > 3 else 0
                            cache.setdefault(nm, []).append(
                                ('property', pi, attrs & 7, False))
                    for k in range(getattr(trow, 'method_count', 0)):
                        mi = trow.method_start + k
                        if not (0 <= mi < len(meta.methods)):
                            continue
                        nm = self._nm(meta, meta.methods[mi].name)
                        if nm:
                            cache.setdefault(nm, []).append(
                                ('method', mi, meta.methods[mi].flags & 7,
                                 False))
                except Exception:
                    cache = {}
            self.__dict__['_sf_type_rows_cache'] = cache
        return cache.get(name)

    def _sf_property_getter(self, td_idx, prop):
        """Getter METHOD index from the property row of `td_idx`, else None.

        The getter twin of `_sf_property_setter`: the row's accessor indices
        are RELATIVE to the type's method range, and `[1]` is the getter.
        """
        L = getattr(self, 'L', None)
        if L is None:
            return None
        meta = L.meta
        try:
            td = meta.typedefs[td_idx]
        except Exception:
            return None
        for k in range(getattr(td, 'property_count', 0)):
            pi = getattr(td, 'property_start', 0) + k
            if not (0 <= pi < len(meta.properties)):
                continue
            row = meta.properties[pi]
            if self._nm(meta, row[0]) != prop:
                continue
            rel = row[1] if len(row) > 1 else None
            if not isinstance(rel, int) or rel < 0:
                return None
            mi = getattr(td, 'method_start', 0) + rel
            return mi if 0 <= mi < len(meta.methods) else None
        return None

    def _sf_readable_field(self, row, body):
        """True when the proved static field can be READ from `body`.

        The read-side twin of `_sf_unwritable`'s accessibility clause (no
        assignability fact -- a `readonly` field is legal to read). Used only
        where the metadata row proves that a non-public Type name is not a
        genuine member access; every other read keeps its byte-identical
        decline, so this cannot lose a site that today rewrites.
        """
        L = getattr(self, 'L', None)
        if L is None or body is None:
            return False
        il, meta = L.il, L.meta
        td_idx, fi = row
        try:
            attrs = field_attrs(il, meta.fields[fi])
            prop = auto_property_name(il, fi)
        except Exception:
            return False
        if prop is None:
            return self._sf_accessible(td_idx, attrs & 7, body)
        getter = self._sf_property_getter(td_idx, prop)
        if getter is None:
            return False                      # write-only: not a C# property read
        try:
            bits = meta.methods[getter].flags & 7
        except Exception:
            return False
        return self._sf_accessible(td_idx, bits, body)

    def _sf_type_visible(self, td_idx, body, depth=0):
        """True when the TypeDef's OWN visibility lets `body` name it.

        ECMA-335 II.23.1.15's visibility is a DIFFERENT table from member
        access (0 NotPublic/internal, 1 Public, 2 NestedPublic, 3 NestedPrivate,
        4 NestedFamily, 5 NestedAssembly, 6 NestedFamANDAssem,
        7 NestedFamORAssem). For a TOP-LEVEL type (bits 0/1) the row's own
        flags are the whole fact. For a NESTED type (bits >= 2) the nested
        spelling is a MEMBER of its OWNER, so its visibility is an attribute
        of the OWNER TypeDef, not of the nested row: the check must run as
        `_sf_accessible(owner, as_member, body)` with the owner as decl_td.
        Running it against the nested row itself answers "may this body read
        a member of the nested type" and wrongly refuses a nested-private
        or nested-family type from its own enclosing body. The owner must
        itself be nameable from `body` as well. Unreadable flags, a missing
        owner or a cycle decline.
        """
        L = getattr(self, 'L', None)
        if L is None or td_idx is None or body is None or depth > 32:
            return False
        try:
            bits = L.meta.typedefs[td_idx].flags & 7
        except Exception:
            return False
        as_member = {0: 3, 1: 6, 2: 6, 3: 1, 4: 4, 5: 3, 6: 2, 7: 5}.get(bits)
        if as_member is None:
            return False
        if bits >= 2:                        # nested: visibility belongs to owner
            owner = self._sf_td_owner(td_idx)
            if owner is None or not self._sf_accessible(owner, as_member, body):
                return False
            return self._sf_type_visible(owner, body, depth + 1)
        if not self._sf_accessible(td_idx, as_member, body):
            return False
        return True

    def _sf_type_denies(self, member, row, body):
        """True when a READ of `typeof(X).member` must keep `typeof`.

        The set alone only says "this name is on System.Type's surface".
        The per-row fact decides: a NON-PUBLIC STATIC FIELD row cannot be a
        genuine C# `typeof(X).m` member read -- C# cannot reach a non-public
        Type member from another type, and a static member is never an
        instance access -- so that name is denied ONLY if the target field
        is itself unreadable or its declaring type is not nameable here.
        A public row, any method/property row, a klass member and a name with
        no metadata row behind it all keep declining (no proof, or the
        round-8 pin that a public Type member stays declined).
        """
        if member is None:
            return False
        if member not in self._sf_type_surface():
            return False                      # not a Type/klass name at all
        if member in self._SFSPELL_KLASS_MEMBERS:
            return True                       # native klass member, no row
        rows = self._sf_type_rows(member)
        if not rows:
            return True                       # fallback list only: no fact
        for kind, _r, bits, is_static in rows:
            if kind != 'field' or not is_static or bits in (6, 7):
                return True                   # public/instance/property/method
        if row is None or body is None:
            return True
        if not self._sf_readable_field(row, body):
            return True                       # CS0122 on the target field
        if not self._sf_type_visible(row[0], body):
            return True                       # CS0122 on the declaring type
        return False

    def _sf_proof(self, ty, member, off, scope, members, write=False):
        """`(type text, field name)` for a provable `X.field`, else None.

        ONE decision for both statement forms; `write=True` adds exactly the
        facts a store needs and a read does not (clause 6) and drops exactly
        the clause that is read-only (clause 2).

        Every clause is decline-by-default and every clause is required:
          1. `X` resolves to exactly ONE TypeDef. For a READ the text must be
             a closed, nameable spelling with no `<...>` instantiation and no
             `__`-mangled display-class segment; for a WRITE
             (`_sf_write_target`) a constructed generic C# spelling is
             allowed -- the text is kept verbatim as the emitted LHS, and
             ownership is proved through the metadata arity name `` `N ``.
             Duplicate names decline either way.
          2. READ ONLY: the member is not `System.Type`/Il2CppClass surface
             (deny set derived from the metadata, plus a per-row fact; see `_sf_type_denies`).
             Its rationale is "do not read a Type INSTANCE member through the
             type name"; a per-row fact proves a non-public static field of Type is not such a read,
            but only when the target field and its declaring type are nameable
            from here. A store cannot be a Type member access at all, so on
             the store form the field-row proof is the whole name proof.
          3. OWNERSHIP: the member is the ONE static, non-literal FieldDef
             that row declares under that storage name (`_static_field_row`,
             re-derived from the FIELD TABLE), and no ancestor static hides
             it. This says nothing about write access -- see clause 6.
          4. no local/parameter shadows the FIRST SEGMENT, and no member of the
             enclosing type (field/property/event/nested type/method) carries
             that segment either -- for EVERY spelling shape, bare or dotted,
             because the segment is what the emitted text binds to: a member
             wins over a namespace in C# member lookup. The one exception is
             the nested type that IS the resolved row (the intended target).
          5. `members is None` (the member table could not be built) DECLINES:
             no evidence is not the same as no shadowing.
          6. WRITE ONLY: the proved field is assignable (`_sf_unwritable`) --
             no `FA_INITONLY` (CS0198) and no get-only auto-property whose
             access spelling is the property (CS0200).
        """
        L = getattr(self, 'L', None)
        if L is None:
            return None                  # bare mixin instance: decline
        if write:
            target = self._sf_write_target(ty)
            if target is None:
                return None              # not a provable owner spelling
            td, bind, arity = target
        else:
            if not isinstance(ty, str) or not self._SFSPELL_TYPE_RX.match(ty):
                return None              # generic/instantiated/unnameable
            if any(seg.startswith('__') for seg in ty.split('.')):
                return None              # `__c`-style display classes
            td = self._td_idx_unique_by_name(ty)
            if td is None:
                return None              # no unique TypeDef for this spelling
            bind, arity = ty.split('.')[0], 0
            # READ clause 2 is decided below, AFTER the field row is known:
            # the per-(typedef, name) row fact may prove that a non-public
            # Type static field cannot be a genuine `typeof(X).m` member read,
            # but only when the target field and its type are nameable here.
        try:
            tdrow = L.meta.typedefs[td]
        except Exception:
            return None
        tdnm = self._nm(L.meta, tdrow.name) or ''
        if tdnm.startswith('<') or tdnm.startswith('__'):
            return None
        name = member
        if name is None:
            name = self._sf_blob_field(ty, off)
            if not name or '.' in name:
                return None              # inner value-type component: decline
        row = self._static_field_row(td, name)
        if row is None:
            return None                  # not a static FieldDef of X
        if not write and self._sf_type_denies(member, row,
                                               self._current_td_index()):
            return None                  # Type API / klass member: never a field
        if write and self._sf_unwritable(row):
            return None                  # proved owner, but not assignable
        if self._sf_name_hidden(td, name):
            return None                  # ambiguous owner (hidden ancestor)
        if bind in scope:
            return None                  # shadowed by a local/parameter
        # The FIRST SEGMENT decides what the emitted text binds to, whatever
        # the spelling's shape: a member of the enclosing type wins over a
        # namespace (C# member lookup runs before namespace lookup), so
        # `MyGame.Widget.count` inside a type that declares `MyGame` binds to
        # that member -- invalid C#, or another type's field. The nested type
        # that IS the resolved row is the intended target, not a shadow. A
        # constructed generic spelling (`Vector<int>`) binds through its
        # uninstantiated name, and a nested type of the enclosing type can
        # carry either spelling, so both are tested.
        if members is None:
            return None                  # no member evidence: decline
        names, nested = members
        shadow = (bind,) if not arity else (bind, '%s`%d' % (bind, arity))
        if any(k in names and nested.get(k) != td for k in shadow):
            return None                  # shadowed by a member of this type
        return (ty, name)

    def _sf_rewrite_line(self, ln, masked, scope, members):
        edits = []
        for m in self._SFSPELL_BLOB_RX.finditer(masked):
            # the blob form is a READ of the addressed field UNLESS the tail
            # assigns to it (`... + 0x10 = 1;`); the statement form decides
            # whether `_sf_proof` adds the assignability clause. `m.end()`
            # sits right after the offset digits, so the tail starts exactly
            # where the `=` (or the `;`) does.
            write = self._sf_write_tail(masked, m.end())
            proof = self._sf_proof(m.group(1), None, m.group(2), scope,
                                   members, write=write)
            if proof is None:
                continue
            # same address-hop guard the fold uses: a following `.` is the
            # lifter's own unresolved-offset miss, an operator means the
            # blob is an ADDRESS, not this field
            if ln[m.end():].lstrip()[:1] in ('.', '+', '-', '*', '/'):
                continue
            edits.append((m.start(), m.end(), '%s.%s' % proof))
        for m in self._SFSPELL_MEMBER_RX.finditer(masked):
            if any(s <= m.start() < e for s, e, _r in edits):
                continue                  # inside the blob edit above
            # the statement form is the matcher's finding; `_sf_proof` owns
            # what to do with it (`write=True` adds assignability, drops the
            # read-only deny set)
            write = self._sf_write_tail(masked, m.end())
            proof = self._sf_proof(m.group(1), m.group(2), None, scope,
                                   members, write=write)
            if proof is None:
                continue
            edits.append((m.start(), m.end(), '%s.%s' % proof))
        for s, e, ty, name in self._sf_generic_write_sites(masked):
            if any(x <= s < y for x, y, _r in edits):
                continue                  # overlaps a handled site
            proof = self._sf_proof(ty, name, None, scope, members, write=True)
            if proof is None:
                continue
            edits.append((s, e, '%s.%s' % proof))
        if not edits:
            return ln
        edits.sort()
        out = []
        last = 0
        for s, e, rep in edits:
            if s < last:
                continue
            out.append(ln[last:s])
            out.append(rep)
            last = e
        out.append(ln[last:])
        return ''.join(out)

    def _spell_static_fields(self, lines):
        """Rewrite the provable `typeof(X).field` spellings to `X.field`.

        The only pass that answers "may this `typeof(X).f` be spelled `X.f`?",
        for every statement form. A read (`x = typeof(X).f;`) and a store
        (`typeof(X).f = v;`) both end in `_sf_rewrite_line` -> `_sf_proof`;
        the store passes `write=True` and inherits every naming clause plus
        the one fact only a write needs (assignability). Round 8 removed the
        separate, unproved store rewrite; round 2 of that repair added the
        mode, because "the field is X's" is NOT "the field can be assigned".

        Two recognizers feed the one decision, both purely positional:
        `_SFSPELL_MEMBER_RX` (any form whose type text is a closed dotted
        name) and `_sf_generic_write_sites` (a STORE whose type text is a
        constructed generic the read leg cannot parse but the store may keep,
        since it is already the C# spelling). Neither decides anything.

        Decline-by-default at the entry too: a Decompiler double built with
        __new__ (the ~80 in-tree test stubs) has no `L`, so there is no
        metadata to prove anything with -- the text passes through untouched.
        """
        if getattr(self, 'L', None) is None:
            return lines
        if not any('typeof(' in ln for ln in lines):
            return lines
        scope = self._sf_scope_names(lines)
        members = self._sf_member_names()
        return [self._sf_rewrite_line(ln, *_mask_line_spans(ln, False)[:1],
                                      scope, members)
                if 'typeof(' in ln else ln for ln in lines]

    def _render(self, raw: List[str]) -> List[str]:
        # residual pointer syntax: `*(E + N)` -> `((byte*)E + N)[0]`,
        # `&objN` args -> `ref objN`; files with any of it get wrapped
        # in an unsafe block below (C# permits pointer ops only there)
        raw = [self._sanitize_dollar(ln) for ln in raw]
        raw = [self._sub_outside_literals(self._DATA_ADDR_RX, r'\1', ln, _mask_line_spans(ln, False)[0]) for ln in raw]
        # `typeof(X) = 0;` (a static-field blob store whose offset 0 has no
        # field name to attach) cannot be an lvalue; keep the fact as a
        # comment. A bare `default` that got rewritten into an operator
        # context (`default > x`) is an unknown value, not the keyword.
        # Trailing `;` on the replacement keeps the line a real (if empty)
        # statement -- a bare `/* comment */` with nothing after it is not
        # a statement, so a label with no other tail collapsed to just one
        # of these (e.g. after `case`/`else` funneled into a single elided
        # store) left a MISSING-node parse error: `L_x: /* ... */` needs a
        # statement after the label, and a comment alone doesn't count.
        raw = [self._sub_outside_literals(self._TYPEOF_STORE_0_RX, r'\1/* typeof(X) blob store at offset 0 */;', ln, _mask_line_spans(ln, False)[0]) for ln in raw]
        # `typeof(X).field` / `typeof(X).__static_fields + N` -> `X.field`,
        # for READS and STORES alike (see _spell_static_fields): one decision
        # (`_sf_proof`) answers both statement forms, with `write` adding the
        # store-only assignability fact and dropping the read-only deny set.
        # Runs after every pass that keys on the old spelling, so the
        # blob-twin dedupe keeps behaving exactly as it did.
        raw = self._spell_static_fields(raw)
        raw = [self._sub_outside_literals(self._RCONST_RX, r'return ((byte*)\1)[0];', ln, _mask_line_spans(ln, False)[0]) for ln in raw]
        raw = [self._sub_outside_literals(self._DEFAULT_OP_RX, '0', ln, _mask_line_spans(ln, False)[0]) for ln in raw]
        for _ in range(3):
            raw = [self._sub_outside_literals(self._DEFAULT_DEQUE_RX, 'default', ln, _mask_line_spans(ln, False)[0]) for ln in raw]
        # fix 54b: the `&X` -> `ref X` rewrite that used to wrap this
        # call is gone. Its lookbehind (`(?<=[(,])`) could only ever
        # reach the argument immediately after `(`, because args join
        # with ', ' -- so it spelled `ref` by comma position, not by
        # signature. fix 54 (il2csharp.py `_hint_arg_types`) now does it
        # from the callee's declared parameter type; anything it cannot
        # resolve keeps the honest raw `&`.
        # lone `?` marks an undecodable native value; the lifter's ternary
        # renders are protected: a `?` followed by a real operand
        # (`(c ? X)` no-colon select form and the full `? :` form) stays
        raw = [self._sub_outside_literals('?addr', 'default', ln, _mask_line_spans(ln, False)[0]) for ln in raw]
        # lone `?` marks an undecodable native value. Rewrite ONLY operand
        # positions into the parseable `unknown` name: a `?` preceded by an
        # expression (`(c ? Y)` no-false-arm select, `? 1 : 0` ternary,
        # `int?` nullable) is the lifter's select mark and stays for
        # _fix_select; `??` coalesces are already valid C#. The `?`-as-
        # unknown-op vs operand ambiguity resolves textually: select marks
        # sit AFTER a value (letter/digit/)/]/>) and unknown operands sit
        # after whitespace/opening chars.
        # (documentation form of the scanner below; the scanner is the
        # implementation - it is string-aware and skips whitespace behind
        # the `?` before deciding head-is-a-value)
        _UK_RX = re.compile(r'(?<![A-Za-z0-9_)\]>])\?(?=\s*(?:[<>=|+*/%^\[\].&:-]|!(?==))|[.,);]|\s*$|\s*\?)')

        # keywords that OPEN an expression: a `?` after one is an unknown
        # operand, never a select mark (`return ? - x;`). `this`/`base`/
        # `true`/`false`/`null`/`default`/`unknown` END a value and are
        # deliberately absent.
        _OPENS_EXPR = frozenset((
            'return', 'case', 'goto', 'new', 'throw', 'ref', 'out', 'in',
            'is', 'as', 'yield', 'await', 'else', 'do', 'while', 'if',
            'stackalloc', 'checked', 'unchecked',
        ))

        def _rewrite_unknowns(ln: str) -> str:
            # A character-level scan: skip every line that has no select mark.
            # On a 116k-statement body (TextMeshProUGUI.GenerateTextMesh) this
            # pass ran twice over every line and dominated the render.
            if '?' not in ln:
                return ln
            out = []
            n = len(ln)
            i = 0
            s = ln
            mk, _ = _mask_line_spans(s, False)
            while i < n:
                c = s[i]
                if mk[i] == '\x00':
                    out.append(s[i])
                    i += 1
                    continue
                if c in ('"', "'"):
                    delim = c
                    j = i + 1
                    while j < n:
                        if s[j] == '\\':
                            j += 2
                            continue
                        if s[j] == delim:
                            break
                        j += 1
                    out.append(s[i:j + 1])
                    i = j + 1
                    continue
                if c == '?':
                    if i + 1 < n and s[i + 1] == '?':
                        out.append('??')
                        i += 2
                        continue
                    # a select mark sits after a VALUE, an unknown operand
                    # after an operator/opening char. Look PAST whitespace
                    # for that value: `0 ? &obj5` and `real1 ? -inff` are
                    # selects whose adjacent char is a space. `>` counts
                    # only when adjacent (a generic close, `Foo<T>?`) --
                    # separated by a space it is the comparison operator
                    # (`? > ?`). With the head test whitespace-aware, the
                    # tail set can carry a bare `-`.
                    prev = s[i - 1] if i else ''
                    k = i - 1
                    while k >= 0 and s[k] in ' \t':
                        k -= 1
                    back = s[k] if k >= 0 else ''
                    if back.isalnum() or back == '_':
                        w = _RX_9.search(s[:k + 1])
                        if w and w.group(0) in _OPENS_EXPR:
                            back = ''
                    # `?` is deliberately NOT a back-value: a `? ?` chain
                    # must rewrite BOTH marks so the `unknown unknown`
                    # collapse below folds it to one `unknown`.
                    if not (_RX_11.match(prev)
                            or _RX_12.match(back)):
                        tail = s[i + 1:]
                        if _RX_10.match(tail):
                            out.append('unknown')
                            i += 1
                            continue
                out.append(c)
                i += 1
            return ''.join(out)

        # Repair unknown operands before pointer casts can turn their
        # closing ')' into false evidence of a ternary condition.
        raw = [_rewrite_unknowns(ln) for ln in raw]
        raw = [self._unsafify(ln) for ln in raw]
        raw = [_rewrite_unknowns(ln) for ln in raw]
        # a chain of two unknown operands with an unknown operator between
        # them (`? ? ?` -> `unknown unknown unknown`) collapses to one.
        for _ in range(3):
            raw = [self._sub_outside_literals(_RX_UNKNOWN_PAIR, 'unknown', ln, _mask_line_spans(ln, False)[0])
                   if 'unknown' in ln else ln
                   for ln in raw]
        # `?.NAME : default` is the selective-shock `?` receiver: the rewrite
        # above already produced `unknown.NAME`; drop the dangling ` : default`
        # ternary tail that would leave an unparseable `expr : default` in an
        # argument list (RuntimeHelpers.InitializeArray family). A real
        # ternary keeps its `?` outside strings, so a `: default` whose
        # enclosing statement region has none is a dangling tail.
        raw = [self._sub_outside_literals(_RX_UNKNOWN_MEMBER_DEFAULT, 'unknown.\\1', ln, _mask_line_spans(ln, False)[0]) for ln in raw]

        def _strip_dangling_default(ln: str) -> str:
            out = []
            n = len(ln)
            i = 0
            s = ln
            mk, _ = _mask_line_spans(s, False)
            # Depths of the paren groups holding a live ternary/select
            # `?` mark. A `?` governs a later `: default` only while
            # its own group stays open, so a call's parens inside the
            # true arm (`c ? Foo(x) : default`, synthesized en masse by
            # fix 97b whenever a zero-literal else-arm takes a
            # non-numeric declaration) no longer read as a region
            # boundary orphaning the tail into `? Foo(x) ;`. fix 97e.
            live_q = []
            depth = 0
            while i < n:
                c = s[i]
                if mk[i] == '\x00':
                    out.append(s[i])
                    i += 1
                    continue
                if c in ('"', "'"):
                    j = i + 1
                    while j < n:
                        if s[j] == '\\':
                            j += 2
                            continue
                        if s[j] == c:
                            break
                        j += 1
                    out.append(s[i:j + 1])
                    i = j + 1
                    continue
                if c == '(':
                    depth += 1
                elif c == ')':
                    depth = depth - 1 if depth else 0
                    live_q = [qd for qd in live_q if qd <= depth]
                if c == '?':
                    nxt1 = s[i + 1] if i + 1 < n else ''
                    prv1 = s[i - 1] if i > 0 else ''
                    if nxt1 != '?' and nxt1 != '.' and prv1 != '?':
                        # `??`/`?.` never open a ternary arm, and
                        # neither does a nullable `?` (`T?`, `(T?)`,
                        # `Foo<T?>`): its follower closes the type
                        # instead of starting a value.
                        if not _closes_nullable_type(s, i):
                            live_q.append(depth)
                if c == ',':
                    # a comma only closes sibling groups at its own
                    # depth: one inside a call's arguments
                    # (`c ? Foo(a, b) : default`) must not forget the `?`.
                    live_q = [qd for qd in live_q if qd < depth]
                elif c in ';{' or (c == '=' and i > 0 and s[i - 1] not in '!<='
                                    and not (i + 1 < n and s[i + 1] == '=')):
                    # fix 165: `==` is a comparison, not an assignment --
                    # neither `=` of the pair may clear the live-`?`
                    # context. A ternary whose CONDITION compares
                    # (`newSortType == t ? (...) : default`) lost its
                    # false arm to the strip below and rendered
                    # `? (cond ? 1 : 0) ;` (MirrorDungeon
                    # SetSelectedSortingIndex, Service.cs asyncService1).
                    live_q = []
                if c == ':':
                    m = _RX_8.match(s[i:])
                    if m:
                        nxt = i + len(m.group(0))
                        if nxt >= n or s[nxt] in ');,':
                            if not live_q:
                                i = nxt
                                continue
                out.append(c)
                i += 1
            return ''.join(out)

        raw = [_strip_dangling_default(ln) for ln in raw]
        # the lifter's select form `(c ? Y)` carries no false branch; the
        # grammar needs one, and C# needs a real value: unknown -> default
        raw = [self._fix_select(ln) for ln in raw]
        # a store INTO an untracked address (`?addr = v;`) cannot be
        # re-expressed; keep the fact as a comment, drop the impossible line
        raw = [_RX_4.sub(r'\1/* store into untracked ?addr elided */', ln) for ln in raw]
        needs_unsafe = _needs_unsafe_block(raw)
        # drop pure value-discard statements: a line that IS only a
        # pointer cast/index with no assignment or call has no effect
        cleaned = []
        for ln in raw:
            if _RX_5.match(ln):
                continue
            cleaned.append(ln)
        # drop duplicate call statements followed by var tN = <same call>
        dup = []
        i = 0
        while i < len(cleaned):
            line = cleaned[i].rstrip()
            if line.endswith(';') and i + 1 < len(cleaned):
                nxt = cleaned[i + 1].strip()
                if nxt.startswith('var ') and '=' in nxt:
                    rhs = nxt.split('=', 1)[1].strip().rstrip(';')
                    if rhs == line.rstrip(';') and '(' in line:
                        i += 1
                        dup.append(nxt)
                        i += 1
                        continue
            dup.append(line)
            i += 1
        cleaned = dup
        out = []
        depth = 0
        j = 0
        # simplify conditions
        while j < len(cleaned):
            line = cleaned[j].strip()
            if line.startswith('if (') or line.startswith('while (') or line.startswith('} while'):
                line = _fix_cond_line(line, self)
            if line == '{':
                out.append('    ' * depth + '{')
                depth += 1
                j += 1
                continue
            if line == '}' or line.startswith('} while'):
                if line == '}':
                    depth = max(0, depth - 1)
                    out.append('    ' * depth + '}')
                    j += 1
                    # drop empty if/else blocks: pattern 'if (...)' '{' '}' -> drop all three
                    if len(out) >= 2 and out[-1].strip() == '}' and out[-2].strip() == '{':
                        k = len(out) - 3
                        head = out[k].strip() if k >= 0 else ''
                        if head == 'else':
                            out = out[:k]
                            continue
                        if head.startswith('if ('):
                            # empty then-branch: if an else follows, invert the test and
                            # keep that branch -- purely structural, the condition still
                            # evaluates exactly once, so an IMPURE (call) cond inverts
                            # just as soundly as a bare token (fix 44b; _flag_inline's
                            # inlined call conds relied on the old guard refusing them).
                            # The no-else DROP arm is the one that must stay pure-guarded:
                            # dropping `if (call()) { }` would erase the side effect.
                            # fix 144: an `else if ...` chain head is NOT the bare-else
                            # case -- dropping the empty head there orphans the chain's
                            # `else` heads inside the enclosing block (`if (c)
                            # { else if (a) ... }`, 40 sites tree-wide).  Keep the
                            # construct for any else continuation.
                            nxt = cleaned[j].strip() if j < len(cleaned) else ''
                            if nxt == 'else':
                                j += 1
                                out = out[:k]
                                inner = head[4:-1]
                                for _ in range(4):
                                    if inner[:1] == '(' and inner[-1:] == ')' and self._paren_wraps_whole(inner):
                                        inner = inner[1:-1]
                                    else:
                                        break
                                out.append('    ' * depth
                                           + _fix_cond_line('if (!(%s))' % inner, self))
                            elif nxt.startswith('else'):
                                pass
                            elif not self._IMPURE.search(head[4:-1]):
                                out = out[:k]
                            continue
                    continue
                else:
                    depth = max(0, depth - 1)
                    out.append('    ' * depth + line)
                    j += 1
                    continue
            if line == 'else':
                out.append('    ' * depth + 'else')
                j += 1
                continue
            if line:
                line = self._fold_concat(line)
                line = self._format_interp(line)
                line = self._fold_consts(line)
                out.append('    ' * depth + line)
            j += 1
        if needs_unsafe:
            # the writer owns the method's outer braces, so the unsafe
            # block must be self-contained: `unsafe { ... }` pairs inside.
            out = ['unsafe', '{'] + out + ['}']
        return out


    # ------------------------------------------------------------------

def _mask_line_spans(line, in_block_comment):
    """Blank string/char literals and comments with NULs, same length.

    Module-level shim over `il2cpp.text.mask_spans` (the precompiled-regex
    twin) so textpass paths exercised through partial test doubles (which
    lack the composed class) share ONE implementation with the highlevel
    masker. Signature/return unchanged."""
    return _mask_spans(line, in_block_comment)

