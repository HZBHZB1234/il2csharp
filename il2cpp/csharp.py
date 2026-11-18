from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.names import safe_ident, sanitize

# Inline `re.<fn>("literal", ...)` calls hoisted to compiled patterns:
# `re` caches 512 patterns, and a lift feeds it 300+ distinct literals,
# so the cache thrashed (re._compile: 17.2 s / 433 k calls / 21 k real
# compilations over 250 lifted methods). `re.sub(p, r, s, c, f)` IS
# `_compile(p, f).sub(r, s, c)`, so these are the same calls.
_RX_1 = re.compile(r'[<>\[\],*]')
_RX_2 = re.compile(r"_\d+$")
_RX_3 = re.compile(r'<(.+)>k__BackingField')
_RX_4 = re.compile(r'[^A-Za-z0-9_]')

MEMBER_VIS = {0: '', 1: 'private ', 2: 'private protected ', 3: 'internal ',
              4: 'protected ', 5: 'protected internal ', 6: 'public ',
              7: 'public '}
METH_VIS = MEMBER_VIS
FIELD_VIS = MEMBER_VIS
# TypeAttributes visibility is a DIFFERENT table (ECMA-335 II.23.1.15):
# 0 NotPublic, 1 Public, then the six nested forms.
TYPE_VIS = {0: 'internal ', 1: 'public ', 2: 'public ', 3: 'private ',
            4: 'protected ', 5: 'internal ', 6: 'private protected ',
            7: 'protected internal '}
# CLI FieldAttributes (ECMA-335 II.23.1.5), as IL2CPP stores them
FA_STATIC = 0x0010
FA_INITONLY = 0x0020
FA_LITERAL = 0x0040
FA_HASRVA = 0x0100


def param_modifier(ty) -> str:
    """C# parameter modifier from context-specific Il2CppType attrs.

    Low 16 bits are ParamAttributes HERE (not FieldAttributes). Out-only
    byrefs are `out`; [In, Out] and [In] ref remain `ref`. The In flag alone
    does not prove C# readonly `in` semantics (a plain `ref` parameter also
    carries `[In]` and the two spell differently at every call site), so
    this stays flag-only -- it is what the LIFTER's call-argument renderer
    uses. Declarations go through `param_csharp_modifier`, which adds the
    one per-parameter fact that does prove `in`.
    """
    if ty is None or not (ty[1] >> 29) & 1:
        return ''
    return 'out ' if ty[1] & 3 == 2 else 'ref '


# Roslyn marks a C# `in` parameter (a readonly byref) with this attribute on
# the PARAMETER row and nowhere else at parameter position. It is the only
# exact discriminator: `ref` also carries ParamAttributes `[In]`, and `out`
# is spelled by the flags alone, so the flags can never decide `in` vs `ref`.
PARAM_READONLY_ATTR = 'System.Runtime.CompilerServices.IsReadOnlyAttribute'


def _record_param_anomaly(il, p, image):
    """Record an `out` parameter that ALSO carries the readonly marker.

    C# makes `out` and `in` mutually exclusive, so such a row is malformed
    metadata. The modifier keeps `out` (the flag-proved spelling, and the
    one every call site already uses) and the row is recorded on the Il2Cpp
    instance instead of being silently resolved. Diagnostic only: nothing
    reads this back to decide output.
    """
    try:
        store = il.__dict__.setdefault('_param_anomalies', {})
        tok = getattr(p, 'token', -1)
        key = 'token=%s image=%s' % (
            ('%#x' % tok) if isinstance(tok, int) else tok, image)
        store[key] = store.get(key, 0) + 1
    except Exception:
        pass


def param_body_veto(body, name) -> bool:
    """True when the ALREADY-LIFTED body contradicts a readonly `in`.

    The attribute row proves what the original source declared, but it is not
    sufficient: the emitted body has to agree with it, and C# forbids a
    readonly reference from being passed on as `ref`/`out` or written through
    (CS8329 -- measured: `DecCalc.VarDecCmp` is emitted as
    `return DecCalc.VarDecCmpSub(ref d1, ref d2);`, so declaring `in d1`
    would make the file uncompilable). The pre-existing body text is the
    verdict; when it fires, the parameter keeps today's `ref` byte-for-byte.

    DIRECTION: this is the CALLEE-BODY half of the contract. It reads one
    method's own emitted text and therefore covers exactly the rows whose
    body this build lifted (34 of the fixture's 282 marked rows, 12%); the
    other 248 are attribute-only -- `addr == 0` stubs or a `--decls-only`
    build -- and are emitted `in` unvetoed, deliberately (fail-open; see
    `param_csharp_modifier`). CALLERS are NOT covered here at all: a call
    site that passes `ref` is handled by the caller-side keyword drop
    (`Emitter._drop_ref_for_in`), which is legal C# for an `in` target.

    Signals, on literal/comment-masked text of every body line:

      A  `ref name` / `out name`  -- the body passes the parameter by writable ref
      B  `&name`                  -- takes its address
      C  `name = ` (not `x.name = `)  -- writes the parameter itself
      D  `name.field = ` / `name[i] = `  -- writes through it
      E  `((byte*)name …)[0] = ` / `*(name …) = `  -- raw write through it
    """
    if not body or not name:
        return False
    from il2cpp.text import mask_spans      # local: keeps this module import-free
    esc = re.escape(name)
    pats = (
        re.compile(r'(?<![\w.])ref\s+%s\b' % esc),
        re.compile(r'(?<![\w.])out\s+%s\b' % esc),
        re.compile(r'&\s*%s\b' % esc),
        re.compile(r'(?<![\w.])%s\s*=(?!=)' % esc),
        re.compile(r'(?<![\w.])%s\s*(?:\.\s*\w+|\[[^\]]*\])\s*'
                   r'(?:\+|-|\*|/|\||&|\^|<<|>>)?=(?!=)' % esc),
        re.compile(r'(?:\(\s*\(\s*byte\s*\*\s*\)\s*%s|\*\s*\(?\s*%s)'
                   r'[^=\n]*=(?!=)' % (esc, esc)),
    )
    comment = False
    for line in body:
        masked, comment = mask_spans(line, comment)
        for rx in pats:
            if rx.search(masked):
                return True
    return False


def param_csharp_modifier(il, p, ty, image=-1, body_veto=False) -> str:
    """Declaration modifier for ONE parameter row, with the readonly proof.

    `param_modifier` reads only the Il2CppType flags, which cannot tell
    `ref` from `in`. This adds the exact per-parameter fact Roslyn emits:
    `System.Runtime.CompilerServices.IsReadOnlyAttribute` on the parameter
    row, read through the image-scoped attribute decoder
    (`il.has_custom_attr(p.token, …, image)` — the token is an image-local
    rid, so the image is part of the proof) -- AND, when a body was actually
    lifted, requires that body to agree (`body_veto`, see
    `param_body_veto`): an attribute-only `in` whose body `ref`-passes the
    parameter is CS8329.

    PROOF DIRECTION (read this before quoting the veto): this is a
    CALLEE-BODY veto, not a whole-contract proof. It says nothing about the
    callers of the method -- a `ref` argument at a call site is a different
    fact, and cross-image callers are invisible to any local scan. Callers
    are handled on the call-site side by the emitter (`_drop_ref_for_in`),
    which omits the keyword for an `in` target (always legal C#). The two halves are
    independent by design: this one can only ever REMOVE `in`, that one can
    only ever remove a keyword.

    COVERAGE: the veto arbitrates only the rows whose body this build
    actually lifted -- 34 of the fixture's 282 marked rows (12%). The other
    248 are attribute-only (their methods are `addr == 0` stubs, or the
    build is `--decls-only`), and they are emitted `in` WITHOUT any body
    check. That asymmetry is deliberate (fail-open, matching the call site):
    with the caller-side keyword drop the declaration is legal either way,
    and refusing `in` on a body we never lifted would discard proof.

    Precedence:
      * non-byref                      -> '' (the flags stay ignored);
      * `out` (ParamAttributes Out without In, `ty[1] & 3 == 2`) wins over
        everything, because C# forbids `out` and `in` on one parameter; a
        row presenting both is recorded as an anomaly and still prints
        `out`;
      * byref + the readonly attribute, and either no body to check
        (fail-open, see COVERAGE) or a body that does not veto -> 'in ';
      * no attribute, an undecodable blob (None), or a proved body-side
        contradiction -> 'ref ', byte-identically.
    """
    if ty is None or not (ty[1] >> 29) & 1:
        return ''
    if ty[1] & 3 == 2:
        try:
            if il.has_custom_attr(p.token, PARAM_READONLY_ATTR, image) is True:
                _record_param_anomaly(il, p, image)
        except Exception:
            pass
        return 'out '
    try:
        readonly = il.has_custom_attr(p.token, PARAM_READONLY_ATTR, image) is True
    except Exception:
        readonly = False
    return 'in ' if (readonly and not body_veto) else 'ref '


def field_attrs(il, f) -> int:
    """FieldAttributes of a field row. IL2CPP does not carry field flags
    in the field table -- they live in the low 16 bits of the field's
    Il2CppType (`attrs:16`, below the type enum at bits 16-23 and the
    byref bit at 29). static/readonly/const/visibility all come from
    here; the offset-threshold and has-a-default-value heuristics this
    replaced misread 7,085 fields on the reference corpus."""
    t = il.types[f.type] if 0 <= f.type < len(il.types) else None
    return (t[1] & 0xFFFF) if t else 0


def source_field_name(il, fi):
    """Keep storage distinct from properties/events, by FieldDef identity.

    Do not rewrite metadata: reflection strings and native symbol maps retain
    their original spelling. The same per-binary map serves declarations and
    every offset/usage-slot path in the lifter.
    """
    names = getattr(il, '_source_field_names', None)
    if names is None:
        names = {}
        meta = il.meta
        for td in meta.typedefs:
            props = {meta.getstr(meta.properties[td.property_start + k][0])
                     for k in range(getattr(td, 'property_count', 0))}
            events = {meta.getstr(meta.events[td.event_start + k][0])
                      for k in range(getattr(td, 'event_count', 0))}
            members = props | events
            if not members:
                continue
            fields = list(meta.type_fields(td))
            occupied = {safe_ident(sanitize(n)) for n in members}
            occupied.update(safe_ident(sanitize(meta.fields[i].name)) for i in fields)
            occupied.update(safe_ident(sanitize(meta.methods[i].name))
                            for i in meta.type_methods(td))
            for k in range(getattr(td, 'nested_count', 0)):
                ni = meta.nested_types[td.nested_start + k]
                if 0 <= ni < len(meta.typedefs):
                    occupied.add(safe_ident(sanitize(meta.typedefs[ni].name)))
            for i in fields:
                raw = meta.fields[i].name
                backing = _RX_3.fullmatch(raw)
                member = backing.group(1) if backing else raw
                if member not in members:
                    continue
                # Explicit-interface members carry dots (A.B.C.name) no field
                # identifier can spell; flatten every non-word char so storage
                # stays one token the backing-field fold matches.
                stem = '__field_' + safe_ident(_RX_4.sub('_', member))
                name = stem
                suffix = 2
                while name in occupied:
                    name = stem + '_' + str(suffix)
                    suffix += 1
                occupied.add(name)
                names[i] = name
        il._source_field_names = names
    return names.get(fi, il.meta.fields[fi].name)


def auto_property_maps(il):
    """Two maps tying compiler auto-property backing fields to their property.

    `field.raw == '<X>k__BackingField'` plus a property named `X` on the same
    type is a *compiler guarantee*, not a heuristic: that field-name shape is
    emitted for an auto-property and for nothing else. The access side can
    therefore spell the property (`o.X`, which is what the source wrote and
    what binds across assemblies) while the declaration keeps the renamed
    field the collision rules already chose.

    0: field index -> property name (access spelling)
    1: (typedef index, property name) -> field index (declaration side)
    """
    maps = getattr(il, '_auto_prop_maps', None)
    if maps is not None:
        return maps
    by_field, by_prop = {}, {}
    meta = il.meta
    try:
        for td in meta.typedefs:
            count = getattr(td, 'property_count', 0)
            if not count:
                continue
            props = set()
            for k in range(count):
                try:
                    row = meta.properties[td.property_start + k]
                    # an AUTO-PROPERTY always has a getter: C# requires one
                    # for auto-implementation (CS8051), so a set-only property
                    # was written with an explicit body over a plain field.
                    # Treating its field as a backing field respells the body
                    # to X = value -- infinite recursion.
                    if row[1] is None or row[1] < 0:
                        continue
                    props.add(meta.getstr(row[0]))
                except Exception:
                    continue
            if not props:
                continue
            for fi in meta.type_fields(td):
                try:
                    raw = meta.fields[fi].name or ''
                except Exception:
                    continue
                m = _RX_3.fullmatch(raw)
                if not m or m.group(1) not in props:
                    continue
                by_field[fi] = m.group(1)
                by_prop[(td.index, m.group(1))] = fi
    except Exception:
        by_field, by_prop = {}, {}
    maps = (by_field, by_prop)
    il._auto_prop_maps = maps
    return maps


def auto_property_name(il, fi):
    """Property name for an auto-property backing field, else None."""
    return auto_property_maps(il)[0].get(fi)


def auto_property_field(il, td_index, prop_name):
    """Backing-field index for an auto-property on `td_index`, else None."""
    return auto_property_maps(il)[1].get((td_index, prop_name))


class UsingTracker:
    """Namespace references used by one emitted file, rendered as sorted,
    de-duplicated using statements. Sources are the file's rendered text --
    field types, parameter and return types, base and interface types, and
    dotted call targets inside bodies. Only namespaces that actually exist
    in the game metadata are emitted, so string literals and member paths
    can't smuggle in fake ones."""
    # Explicit global/extern alias paths are already rooted. Importing their
    # namespace is unnecessary and can rebind unrelated short names. Do not
    # restart a match inside that chain; generic argument types still scan.
    _DOTID_RX = re.compile(r'(?<![\w.:])[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+')
    _STR_RX = re.compile(r'"(?:[^"\\]|\\.)*"')

    def __init__(self, il2: 'Il2Cpp' = None):
        self._valid = il2.all_namespaces if il2 is not None else None
        self.used: set = set()

    def add_name(self, dotted: str):
        """Collect the namespace prefix of one dotted identifier: the longest
        prefix that is a real namespace (System.Collections.Generic for
        System.Collections.Generic.List`1, never the type itself)."""
        name = dotted.strip()
        if '.' not in name:
            return
        for chunk in _RX_1.split(name):
            chunk = chunk.strip()
            if '.' not in chunk:
                continue
            parts = chunk.split('.')
            for k in range(len(parts) - 1, 0, -1):
                cand = '.'.join(parts[:k])
                if self._valid is None or cand in self._valid:
                    self.used.add(cand)
                    break

    def add_text(self, text: str):
        """Collect every dotted identifier in a chunk of rendered source;
        string literals are masked out first."""
        for m in self._DOTID_RX.finditer(self._STR_RX.sub('', text)):
            self.add_name(m.group(0))

    def render(self, skip=()) -> List[str]:
        skip = set(skip or ())
        return ['using %s;' % n for n in sorted(self.used - skip)]


_NS_CHAIN_RX = re.compile(r'(?<![\w.:])([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)')


def _visible_ns(ns, file_ns, uses):
    if not ns:
        return True
    if ns in uses or ns == file_ns:
        return True
    return bool(file_ns) and file_ns.startswith(ns + ".")


def _ambiguous_head(head, file_ns, uses, short_to_ns, ns_finals):
    for key in (head, _RX_2.sub("", head)):
        nss = set(short_to_ns.get(key, ()))
        # Global-namespace typedefs never win against using-imported names
        # (the probe's ambiguity census never shows them); counting them
        # would keep every common short name qualified.
        if sum(1 for ns in nss if ns and _visible_ns(ns, file_ns, uses)) >= 2:
            return True
    return head in ns_finals


def collision_heads(buf_text, file_ns, uses, short_to_ns, declared=()):
    """Short heads that shortening must never produce, mirroring rep():
    for every dotted chain and every using-prefix strip rep() would apply,
    the remaining head must resolve unambiguously (one visible typedef and
    no visible namespace final-segment match). Computed on masked text so
    strings/comments can only over-keep.

    `declared` are the type names this FILE declares (its own type and the
    nested types it holds). A name declared in the file SHADOWS a same-named
    namespace type at every point inside it, so shortening
    `UnityEngine.UIElements.UxmlTraits` to `UxmlTraits` inside
    `class VisualElement`, which declares its own nested `UxmlTraits`,
    produced `class UxmlTraits : UxmlTraits` -- CS0146 circular base, which
    then cascaded into 52 CS0311 constraint errors.
    """
    try:
        masked = UsingTracker._STR_RX.sub("", buf_text)
    except Exception:
        masked = buf_text
    vis_ns = set(uses or ())
    if file_ns:
        parts = file_ns.split(".")
        for k in range(1, len(parts) + 1):
            vis_ns.add(".".join(parts[:k]))
    ns_finals = set(ns.split(".")[-1] for ns in vis_ns if ns)
    local = {d for d in (declared or ()) if d}
    order = sorted(uses or (), key=lambda u: (-len(u), u))
    dup = set()
    for m in UsingTracker._DOTID_RX.finditer(masked):
        chain = m.group(0)
        for u in order:
            if chain.startswith(u + "."):
                rest = chain[len(u) + 1:]
                head = rest.split(".")[0]
                if head in local or _ambiguous_head(head, file_ns, uses,
                                                   short_to_ns, ns_finals):
                    dup.add(head)
    return dup


def strip_namespaces(lines: List[str], uses: set, file_ns="", dup=(), namespaces=()) -> List[str]:
    """Drop the namespace prefix of every dotted reference the file's own
    using set imports (longest imported prefix wins), so a body carrying
    `UnityEngine.Transform` under `using UnityEngine;` reads `Transform`.
    String literals and // comments are left untouched."""
    order = sorted(uses, key=lambda u: (-len(u), u))
    known = set(namespaces)
    parts = file_ns.split('.') if file_ns else []
    scopes = ['.'.join(parts[:k]) for k in range(len(parts), 0, -1)]

    def qualified(chain):
        # Even a fully spelled namespace is relative in C#. A child
        # namespace N.Game.N shadows root N inside namespace N.Game.
        # Only retained, namespace-proven chains need global rooting;
        # never change ordinary dotted member/variable expressions.
        head = chain.split('.')[0]
        if any(scope + '.' + head in known for scope in scopes):
            return 'global::' + chain
        return chain

    def rewrite(s: str) -> str:
        out = []
        i = 0
        n = len(s)
        while i < n:
            ch = s[i]
            if ch in ('"', "'"):
                j = i + 1
                while j < n and s[j] != ch:
                    j += 2 if s[j] == '\\' else 1
                out.append(s[i:min(j + 1, n)])
                i = j + 1
                continue
            if ch == '/' and i + 1 < n and s[i + 1] == '/':
                out.append(s[i:])
                break
            j = i
            while j < n and s[j] not in '"\'':
                if s[j] == '/' and j + 1 < n and s[j + 1] == '/':
                    break
                j += 1
            code = s[i:j]

            def rep(m):
                chain = m.group(0)
                for u in order:
                    if chain.startswith(u + '.'):
                        rest = chain[len(u) + 1:]
                        # Self-shadow: the stripped prefix ends where the
                        # remainder begins (`HID.HIDDeviceDescriptor` from
                        # `...HID.HID...`). Shortening rebinds the head to
                        # the namespace instead of the nested owner, so the
                        # full chain stays.
                        if rest.split('.')[0] == u.split('.')[-1]:
                            return qualified(chain)
                        if rest.split('.')[0] in dup:
                            return qualified(chain)
                        return rest
                return chain

            out.append(_NS_CHAIN_RX.sub(rep, code))
            i = j
        return ''.join(out)

    return [rewrite(l) for l in lines]


_NAMEOF_DENY = {
    'None', 'All', 'Default', 'Name', 'Value', 'True', 'False', 'Auto',
    'Other', 'Unknown', 'Normal', 'Custom', 'Left', 'Right', 'Center',
    'Top', 'Bottom', 'Start', 'End', 'None1', 'First', 'Last', 'Empty',
}
_NAMEOF_LIT_RX = re.compile(r'"([A-Za-z_]\w{2,})"')


def nameof_sugar(lines: List[str], members) -> List[str]:
    """Rewrite string literals that name an enum member (of an enum the
    file imports) into nameof(Enum.Member). `nameof` always evaluates to
    the identifier text, so the runtime value is unchanged; the denylist
    keeps common-word members out. Only whole arguments convert (the
    literal is preceded by '(' or ',' and followed by ')' or ',')."""
    out = []
    for raw in lines:
        i = 0
        n = len(raw)
        res = []
        while i < n:
            ch = raw[i]
            if ch in ('"', "'"):
                j = i + 1
                while j < n and raw[j] != ch:
                    j += 2 if raw[j] == '\\' else 1
                lit = raw[i:min(j + 1, n)]
                if ch == '"' and i > 0 and raw[i - 1] in '(,' \
                        and min(j + 1, n) < n and raw[j + 1] in '),':
                    m = _NAMEOF_LIT_RX.match(lit)
                    if m and m.group(1) in members and m.group(1) not in _NAMEOF_DENY:
                        # the enum member declaration escapes keywords
                        # (safe_ident), so the nameof text must match it.
                        res.append('nameof(%s.%s)' % (members[m.group(1)], safe_ident(m.group(1))))
                        i = j + 1
                        continue
                res.append(lit)
                i = j + 1
                continue
            if ch == '/' and i + 1 < n and raw[i + 1] == '/':
                res.append(raw[i:])
                i = n
                break
            j = i
            while j < n and raw[j] not in '"\'':
                if raw[j] == '/' and j + 1 < n and raw[j + 1] == '/':
                    break
                j += 1
            res.append(raw[i:j])
            i = j
        out.append(''.join(res))
    return out

