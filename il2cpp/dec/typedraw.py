"""r11-t1: typed-base raw-address -> unique metadata field (decline by default).

A lifted body can contain IL2CPP's machine-level byte addressing::

    ((byte*)this + 0x48)[0] = value;
    ((long*)((byte*)&local + 0x10))[0] = 0;
    ((float*)((byte*)array + 0x38))[0] = item.field;

The raw spelling is honest, but it hides a field the metadata knows.  This
module respells ONE such access as ``base.Field`` only when all six proofs
hold; everything else keeps its current bytes.  It is a late text pass (the
body is already structured), so every proof is re-derived from emitted lines
and from the binary-local metadata, never from source text or sample names.

  1. Base type: ``this`` takes the lifted method's declaring TypeDef; ``&name``
     takes a single emitted declaration of ``name`` (never the hidden ``__ret``
     sret buffer); a bare ``name`` is accepted only as a typed array local
     (``T[] name``).  A type name that resolves to zero or several typedefs,
     or to a primitive keyword alias, declines.  Untyped ``objN`` locals have
     no typed declaration and decline by construction.
  2. Offset: the same normalization as r10-a1
     (``lifter/aggregates.py::_aggregate_load``) -- a value type's field rows
     carry the extra 0x10 boxed header, so a native displacement ``d`` claims
     metadata row ``d + 0x10``.  For a typed array element the 0x20 array
     header and the exact element stride (metadata value_type_size) come off
     first; only a constant index is accepted.
  3. Unique owner: the normalized offset must be the START of exactly one
     instance field declared by the resolved type itself (base-chain-only
     fields are deliberately declined: a derived body cannot prove that a
     private base field is accessible).  A second field whose byte range
     overlaps the access declines.
  4. Width: the pointer cast's byte width must equal the field's exact size
     from the metadata type layout.  Byte-splitting a reference, a struct or
     a 4-byte field into 1-byte stores is never a field assignment.
  5. No overlap/alias write: two raw accesses to the same base/displacement
     in one body decline (the home may have been written twice through the
     same address), as does any field range overlapping the access.  A
     whole-struct store elsewhere in the body is not a byte alias of a field
     access.
  6. No CFG/EH crossing: methods with EH regions decline wholesale.  For a
     declared local/array the declaration and each use must sit in the same
     straight-line region (no branch head, label, or block boundary between
     them), the name must have exactly one declaration, and no later write or
     address escape of the name (``&name``, ``out/ref/in name``, or a whole
     local write) may exist.  ``this`` has no declaration to
     cross, so only the EH guard applies.

The pass is a second, independent proof from the Lifter's aggregate loader:
it can only fire at sites the Lifter already chose to leave raw, and it never
feeds back into lifting.
"""
from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.dec.textpass import _mask_line_spans
from il2cpp.names import ident_name

# Cast widths observed in emitted bodies.  Unknown casts decline.
_POINTER_WIDTH = {
    'byte': 1, 'sbyte': 1, 'bool': 1,
    'short': 2, 'ushort': 2, 'char': 2,
    'int': 4, 'uint': 4, 'float': 4,
    'long': 8, 'ulong': 8, 'double': 8,
}
_PTR_RX = '|'.join(sorted(_POINTER_WIDTH, key=len, reverse=True))
# Both spellings emitted by fix 124 (wide cast outside, byte base inside,
# and the plain byte-pointer form).  A base is one token or `this`; indexed,
# computed or untyped-expression bases cannot match and are left alone.
_RAW_ACCESS_RX = re.compile(
    r'\(\((?P<ptr>' + _PTR_RX + r')\*\)'
    r'(?:\(\(byte\*\)(?P<addr>this|&[A-Za-z_]\w*|[A-Za-z_]\w*)'
    r' \+ (?P<off1>0x[0-9a-fA-F]+)\)|'
    r'(?P<plain>this|[A-Za-z_]\w*) \+ (?P<off2>0x[0-9a-fA-F]+))\)\[0\]')
_DECL_RX = re.compile(
    r'^\s*(?P<ty>[A-Za-z_][\w.]*)(?P<arr>\[\])?'
    r'\s+(?P<nm>[A-Za-z_]\w*)\s*(?:=|;)')
_STR_RX = re.compile(r'@"(?:[^"]|"")*"|"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
# A statement head means control flow may have crossed between a declaration
# and a use; a label is a CFG join, and braces change lexical scope.
_HEAD_RX = re.compile(
    r'^(?:if\b|else\b|while\b|for\b|foreach\b|switch\b|case\b|default\b|'
    r'goto\b|try\b|catch\b|finally\b|return\b|throw\b|break\b|continue\b|'
    r'L_[0-9a-fA-F]+:|\{|\})')
_ID_RX = re.compile(r'^[A-Za-z_]\w*$')
# The emitter spells IL2CPP's hidden structured-return buffer `__ret`.  It is
# a compiler home for a by-value return, never a source local the writer chose:
# zeroing/overwriting its bytes as ``__ret.Field`` would invent a field
# assignment the source never made.  Decline it outright, even when every
# other proof (unique declaration, unique field, width, straight line) holds.
_SRET_RX = re.compile(r'^__ret\d*$')
# `out name` / `ref name` / `in name` hand the home's address to a callee: that
# is an escape even without a literal `&name`, so the local can be written
# behind the pass's back.
_BYREF_ESCAPE_RX = re.compile(r'\b(?:out|ref|in)\s+([A-Za-z_]\w*)\b')
_ARRAY_HEADER = 0x20
_BOX_HEADER = 0x10
_MAX_INDEX = 0x10000
# `il.type_name` spells System.Int32 as `int`, System.Single as `float`, etc.
# Those are language aliases, not type names in an emitted declaration: an
# `int[]` element has no C#-accessible `m_value`.  A typedef that prints as a
# primitive keyword is never usable base-type evidence.
_NON_TYPE_NAMES = frozenset((
    'object', 'var', 'dynamic', 'string', 'void', 'bool', 'byte', 'sbyte',
    'char', 'short', 'ushort', 'int', 'uint', 'long', 'ulong', 'float',
    'double', 'decimal', 'nint', 'nuint',
))


def _name_index(il):
    """Display name -> unique TypeDef index; cached per Il2Cpp instance.

    TypeDef indices are binary-local (CLAUDE.md invariant), so the cache
    lives on the instance, never on the class.  A name shared by two rows
    is absent: ambiguity is a decline, never a first-row guess.
    """
    cache = getattr(il, '_typedraw_name_index', None)
    if cache is not None:
        return cache
    uniq = {}
    seen = {}
    for td in il.meta.typedefs:
        names = set()
        raw = getattr(td, 'name', None)
        if raw:
            names.add(raw)
            names.add(re.sub(r'`\d+$', '', raw))
        ns = getattr(td, 'namespace', '')
        if ns and raw:
            names.add(ns + '.' + raw)
        for te in (0x11, 0x12):
            try:
                nm = il.type_name((td.index, te << 16))
            except Exception:
                continue
            if nm:
                names.add(nm)
                if '.' in nm:
                    names.add(nm.rsplit('.', 1)[-1])
        for nm in names:
            if nm in _NON_TYPE_NAMES:
                continue
            seen.setdefault(nm, set()).add(td.index)
    for nm, ids in seen.items():
        if len(ids) == 1:
            uniq[nm] = next(iter(ids))
    il._typedraw_name_index = uniq
    return uniq


def _field_size(il, type_idx):
    try:
        ty = il.types[type_idx]
        n = il._sf_field_size(ty, 0)
    except Exception:
        return None
    return n if isinstance(n, int) and n > 0 else None


def _chain(il, td, is_value):
    """Native offset -> (access name, exact size) for one type's own fields.

    Returns None when any row is unusable: an unnamed row or an unknown size
    cannot prove that a neighbouring field is not aliased.  Base-chain-only
    rows are kept for that overlap veto but carry ``is_own=False`` and can
    never be the claim (their accessibility is unproved).
    """
    try:
        merged = il.instance_field_chain(td) or {}
        own = il.field_offset_map(td) or {}
    except Exception:
        return None
    auto_props = set()
    try:
        from il2cpp.csharp import auto_property_maps
        auto_props = set(auto_property_maps(il)[0].values())
    except Exception:
        pass                      # a metadata-less fake declines by omission
    out = {}
    for meta_off, (name, ti) in merged.items():
        if not isinstance(meta_off, int) or not name or meta_off not in own:
            continue
        if name in auto_props:
            # An auto-property's backing field is a compiler artifact: the
            # declaration keeps `__field_X` and the address-take sites own
            # its respelling.  A late raw store is not that proof.
            continue
        size = _field_size(il, ti)
        if size is None:
            return None
        nat = meta_off - _BOX_HEADER if is_value else meta_off
        if nat < 0 or nat in out:
            # two metadata rows normalizing to one native displacement is an
            # ambiguous offset, not a unique field claim
            return None
        ident = ident_name(name)
        if not _ID_RX.match(ident):
            return None
        # Keep base-chain rows too: they cannot be the CLAIM (accessibility
        # is unproved), but they must still veto an overlapping own row.
        out[nat] = (ident, size, meta_off in own)
    return out or None


def _sole_claim(chain, off, width):
    """The unique field starting at ``off`` with the access's exact width.

    Any other row whose byte range overlaps ``[off, off + width)`` is a
    decline: an overlapping field is either an explicit union or an
    over-approximated layout, and neither can name a field assignment.
    """
    if not chain:
        return None
    if len([k for k in chain if k == off]) != 1:
        return None
    row = chain[off]
    name, size, is_own = row
    if not is_own or size != width:
        return None
    for other, (_, osz, _) in chain.items():
        if other != off and other < off + width and off < other + osz:
            return None
    return name


def _code(line):
    return _STR_RX.sub('""', line).split('//', 1)[0]


def _straight_line(lines, decl_at, use_at):
    """True when no CFG/EH boundary lies between one declaration and a use."""
    if not (0 <= decl_at < use_at < len(lines)):
        return False
    for j in range(decl_at + 1, use_at):
        if _HEAD_RX.match(_code(lines[j]).strip()):
            return False
    return True


def _brace_depths(lines):
    depths = []
    d = 0
    for ln in lines:
        s = _code(ln)
        depths.append(d)
        d += s.count('{') - s.count('}')
    return depths


def respell_typed_raw_fields(lines, il, owner_td, eh=None, is_static=False):
    """Return ``lines`` with only fully proved typed-base accesses respelled.

    ``il`` is the binary's Il2Cpp instance, ``owner_td`` the lifted method's
    declaring TypeDef index, ``eh`` the method's EH table (truthy -> decline
    the whole method), ``is_static`` the lifted method's own flag (a static
    body has no `this`).  The function declines on any malformed metadata
    shape rather than raising.
    """
    if eh or not lines or il is None:
        return list(lines)
    try:
        names = _name_index(il)
        tds = il.meta.typedefs
        if not (0 <= owner_td < len(tds)):
            return list(lines)
    except Exception:
        return list(lines)

    # Review r11-t5 F4: scan CODE only.  `_mask_line_spans` NUL-blanks every
    # string/char literal and both line and block comments while preserving
    # offsets, so a raw-access-shaped spelling inside a literal or comment can
    # neither create a false site nor be rewritten in the output.
    masked = []
    in_block = False
    for ln in lines:
        mk, in_block = _mask_line_spans(ln, in_block)
        masked.append(mk)

    decls = {}
    decl_counts = {}
    for i, ln in enumerate(masked):
        m = _DECL_RX.match(ln)
        if m is not None:
            nm = m.group('nm')
            decl_counts[nm] = decl_counts.get(nm, 0) + 1
            decls.setdefault(nm, (i, m.group('ty'), bool(m.group('arr'))))
    depths = _brace_depths(masked)

    # (base spelling, offset) written more than once -> alias write; decline
    # every access in that group rather than picking one of the stores.
    sites = []
    groups = {}
    for i, ln in enumerate(masked):
        for m in _RAW_ACCESS_RX.finditer(ln):
            addr = m.group('addr')
            base = addr if addr is not None else m.group('plain')
            off = int(m.group('off1') if addr is not None else m.group('off2'), 16)
            # The first alternative also matches the INNER byte base of a
            # wide cast ((T*)((byte*)X + N))[0]; only `&` means address-take.
            sites.append((i, m, base, base.startswith('&'), off))
            groups.setdefault((base, off), []).append(i)
    if not sites:
        return list(lines)

    changes = {}
    for i, m, base, addressed, off in sites:
        if len(groups[(base, off)]) > 1:
            continue                      # (5) duplicate/alias raw store
        if addressed:
            if not base.startswith('&'):
                continue                  # `this` is never spelled `&this`
            nm = base[1:]
            if _SRET_RX.match(nm):
                continue                  # hidden sret buffer, never a field home
            d = decls.get(nm)
            if d is None or d[2]:
                continue                  # &array local is not a struct home
            if decl_counts.get(nm, 0) != 1:
                continue                  # (1) exactly one emitted declaration
            decl_i, ty_txt, _ = d
            td = names.get(ty_txt)
            if td is None:
                continue                  # (1) unknown/ambiguous/primitive-alias type
            arity = False
        else:
            if base == 'this':
                if is_static:
                    continue              # a static body has no `this`
                td = owner_td
                decl_i, arity = None, False
            else:
                if _SRET_RX.match(base):
                    continue              # a hidden sret buffer is never a home
                d = decls.get(base)
                if d is None or not d[2]:
                    continue              # untyped objN / scalar local
                decl_i, ty_txt, _ = d
                td = names.get(ty_txt)
                if td is None:
                    continue
                arity = True
        if not (0 <= td < len(tds)):
            continue
        is_value = bool(getattr(tds[td], 'is_valuetype', False))
        chain = _chain(il, td, is_value)
        if not chain:
            continue
        width = _POINTER_WIDTH[m.group('ptr')]

        if arity:
            stride = il.value_type_size(td)
            if not isinstance(stride, int) or stride <= 0 or not is_value:
                continue
            rel = off - _ARRAY_HEADER
            if rel < 0:
                continue
            index, within = divmod(rel, stride)
            if index >= _MAX_INDEX:
                continue                  # the element home must be bounded
            meta_off = within + _BOX_HEADER
        else:
            index = None
            meta_off = off + _BOX_HEADER if is_value else off

        # `_chain` keys are native displacements; reconstruct the same
        # displacement from the metadata offset (no second interpretation).
        nat = meta_off - _BOX_HEADER if is_value else meta_off
        field = _sole_claim(chain, nat, width)
        if field is None:
            continue                      # (2)(3)(4): no unique sized owner

        if decl_i is not None:
            if not _straight_line(masked, decl_i, i):
                continue                  # (6) branch/label/block crossed
            if depths[i] < depths[decl_i]:
                continue
            nm = base[1:] if addressed else base
            lit = re.compile(r'\b' + re.escape(nm) + r'\b\s*'
                             r'(?:=(?!=)|\+\+|--|\+=|-=|\*=|/=)')
            escaped = False
            for j, ln in enumerate(lines):
                if j == decl_i or (j == i and not addressed):
                    continue
                # Raw accesses are the uses being proved, on this or any
                # other line; strip them all so only an INDEPENDENT address
                # take or a later write of the name is an escape.
                c = _RAW_ACCESS_RX.sub('', _code(masked[j]))
                byref = any(hit == nm for hit in _BYREF_ESCAPE_RX.findall(c))
                if lit.search(c) or byref or ('&' + nm) in c:
                    escaped = True
                    break
            if escaped:
                continue                  # (6) later write / address escape
            prefix = '%s[%d].' % (nm, index) if arity else (nm + '.')
        else:
            prefix = 'this.'

        # Both a store and a load carry the same type/width/uniqueness proof;
        # there is no source-text test here, only the metadata claim above.
        changes.setdefault(i, []).append((m.start(), m.end(), prefix + field))

    if not changes:
        return list(lines)
    out = list(lines)
    for i, edits in changes.items():
        ln = out[i]
        for a, b, new in sorted(edits, key=lambda x: x[0], reverse=True):
            ln = ln[:a] + new + ln[b:]
        out[i] = ln
    return out
