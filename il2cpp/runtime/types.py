from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.common import compressed_int, csharp_type_name, i32, read_compressed_uint, u32, u64
from il2cpp.csharp import FA_LITERAL, FA_STATIC, field_attrs
from il2cpp.names import sanitize_qualifier

# Inline `re.<fn>("literal", ...)` calls hoisted to compiled patterns:
# `re` caches 512 patterns, and a lift feeds it 300+ distinct literals,
# so the cache thrashed (re._compile: 17.2 s / 433 k calls / 21 k real
# compilations over 250 lifted methods). `re.sub(p, r, s, c, f)` IS
# `_compile(p, f).sub(r, s, c)`, so these are the same calls.
_RX_1 = re.compile(r'^(.*)`(\d+)$')
_RX_2 = re.compile(r'_(\d+)$')
_RX_3 = re.compile(r'__StaticArrayInitTypeSize=(\d+)')
_RX_4 = re.compile(r'\$ArrayType=(\d+)')

_SYNTH_NEXT_VA = [0x70000000]


class _TypesMixin:
    def _nested_owner(self, ti: int):
        """Owner typedef index for a nested type, or None. The typedef
        `declaring` field is -1 for top-level rows and out of range for
        nested ones, so owners resolve only through the forward
        `nested_types` table (inverted once per instance)."""
        rev = self.__dict__.get('_nested_owner_cache')
        if rev is None:
            rev = {}
            for oi, ot in enumerate(self.meta.typedefs):
                ns, nc = getattr(ot, 'nested_start', -1), getattr(ot, 'nested_count', 0)
                if nc > 0:
                    try:
                        for ni in self.meta.nested_types[ns:ns + nc]:
                            rev.setdefault(ni, oi)
                    except Exception:
                        pass
            self.__dict__['_nested_owner_cache'] = rev
        return rev.get(ti)

    def typedef_full(self, ti: int) -> str:
        if not (0 <= ti < len(self.meta.typedefs)):
            return '?'
        td = self.meta.typedefs[ti]
        parts = [td.name]
        seen = 0
        # the namespace lives on the outermost owner; nested rows carry
        # none of their own (emitting the inner one's yields an unrooted
        # path no using can import).
        ns = td.namespace
        d = self._nested_owner(ti)
        while d is not None and seen < 8:
            dt = self.meta.typedefs[d]
            parts.append(dt.name)
            seen += 1
            if getattr(dt, 'namespace', ''):
                ns = dt.namespace
            d = self._nested_owner(d)
        base = '.'.join(reversed(parts))
        return (ns + '.' + base) if ns else base

    def type_from_ptr(self, ptr) -> Optional[Tuple[int, int]]:
        """Parse an Il2CppType struct at a native VA."""
        t = self._type_by_ptr.get(ptr)
        if t is not None:
            return t
        o = self.bin.va2off(ptr)
        if o is None:
            return None
        t = (u64(self.bin.d, o), u32(self.bin.d, o + 8))
        self._type_by_ptr[ptr] = t
        return t

    def type_name(self, type_tuple, depth=0) -> str:
        """C# name for an Il2CppType tuple (data, bits)."""
        if type_tuple is None or depth > 6:
            return 'object'
        data, bits = type_tuple
        te = (bits >> 16) & 0xFF
        byref = (bits >> 29) & 1
        cache = self.__dict__.setdefault('_tn_cache', {})
        name = cache.get((data, bits, depth))
        if name:
            return name
        if te in self.PRIM and te != 0x12:
            nm = self.PRIM[te]
        elif te in (0x11, 0x12):  # valuetype / class
            if te == 0x12 and data == 0 and not byref:
                nm = 'object'
            else:
                td = self.meta.typedefs[data] if 0 <= data < len(self.meta.typedefs) else None
                if td is None:
                    nm = 'object'
                else:
                    # sanitize each path segment exactly like declarations
                    # do: a nested owner such as
                    # `<PrivateImplementationDetails>{guid}` must spell the
                    # same identifier its declaration does, or references
                    # never bind to it.
                    nm = sanitize_qualifier(csharp_type_name(self.typedef_full(data), strip_arity=True))
                # IL2CPP spells these compiler-generated size types with
                # `=N` (and Mono `$ArrayType=N`); the decls are emitted
                # sanitized as `_N`, so match. Blob structs nest under
                # <PrivateImplementationDetails>, so the terminal segment
                # matches — never the string start, which an owner prefix
                # would defeat (leaving an unparseable `=`).
                nm = _RX_3.sub(r'__StaticArrayInitTypeSize_\1', nm)
                nm = _RX_4.sub(r'_ArrayType_\1', nm)
        elif te == 0x0f:  # ptr
            inner = self.type_from_ptr(data)
            nm = self.type_name(inner, depth + 1) + '*'
        elif te == 0x10:  # byref (enum)
            inner = self.type_from_ptr(data)
            nm = 'ref ' + self.type_name(inner, depth + 1)
        elif te == 0x1d:  # szarray
            inner = self.type_from_ptr(data)
            nm = self.type_name(inner, depth + 1) + '[]'
        elif te == 0x15:  # genericinst
            nm = self._generic_inst_name(data, depth)
        elif te in (0x13, 0x1e):  # var / mvar
            gp = self.meta.generic_parameters[data] if 0 <= data < len(self.meta.generic_parameters) else None
            nm = gp[1] if gp else ('T' if te == 0x13 else 'TArg')
        elif te == 0x14:  # multidim array
            inner = self.type_from_ptr(data)
            nm = self.type_name(inner, depth + 1) + '[,]'
        else:
            nm = 'object'
        nm = nm.replace('@', '_')
        cache[(data, bits, depth)] = nm
        return nm

    @staticmethod
    def _type_enum(t):
        return (t[1] >> 16) & 0xFF if t else 0

    def _nullable_arg_tuples(self, gc_ptr):
        """Closed type tuples of one generic instantiation, or None.

        Same rows `_inst_args` renders, kept as TUPLES so a positional rule can
        ask what an argument IS rather than what it prints.
        """
        try:
            o = self.bin.va2off(gc_ptr)
            if o is None:
                return None
            return self._argv_type_tuples(u64(self.bin.d, o),
                                         u64(self.bin.d, o + 8))
        except Exception:
            return None

    def _is_value_type_ty(self, ty) -> bool:
        """True only for a CLOSED value-type Il2CppType tuple.

        `Nullable<T>`'s argument must be a non-nullable value type, so this is
        the gate that decides whether the `X?` spelling is legal C#: VAR/MVAR
        (`T?` would mean a nullable REFERENCE type under C# 8), classes,
        strings, arrays, pointers, byrefs and unreadable rows all decline.
        """
        if not isinstance(ty, tuple) or len(ty) != 2:
            return False
        if (ty[1] >> 29) & 1:
            return False                       # byref is never a `?` operand
        te = self._type_enum(ty)
        if te == 0x11:                         # VALUETYPE row (struct / enum)
            return True
        if te in (0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09,
                  0x0a, 0x0b, 0x0c, 0x0d, 0x18, 0x19):
            return True                        # I1..R8, I, U
        if te == 0x15:                         # closed inst of a struct def
            td = self.td_of_ty(ty)
            return td is not None and bool(
                getattr(self.meta.typedefs[td], 'is_valuetype', False))
        return False

    def _is_nullable_def(self, td_idx) -> bool:
        """True when `td_idx` is metadata's `System.Nullable`1`."""
        try:
            if not (0 <= td_idx < len(self.meta.typedefs)):
                return False
            td = self.meta.typedefs[td_idx]
            return (getattr(td, 'name', '') == 'Nullable`1'
                    and getattr(td, 'namespace', '') == 'System')
        except Exception:
            return False

    def _nullable_inst_name(self, base_td, arg_tups, depth):
        """`Nullable<X>` spelled `X?`, or None to keep today's text.

        ONE rule for every position: this runs inside `_generic_inst_name`, so
        a Nullable rendered at top level (a declaration) and the same row
        rendered as a generic ARGUMENT (through `_argv_names` -> `type_name`)
        take the identical branch and cannot disagree.  The source spells
        `int?`/`double?`; `Nullable<int>` is only a different SPELLING of the
        same type, never a different type -- but a wrong nullability inside a
        generic argument (`Func<TSource, int?>` vs `Func<TSource, int>`) is a
        silent contract error, so the spelling is worth keeping faithful.

        Declines (byte-identical today's `Nullable<X>`): an argument that is
        not a closed value type (open `T`, a class, an array, a pointer, a
        byref), an unreadable row, an arity other than one, and a rendered
        argument that already carries a suffix `?`/`*`/`]`.
        """
        try:
            if not self._is_nullable_def(base_td):
                return None
            if not arg_tups or len(arg_tups) != 1:
                return None
            x = arg_tups[0]
            if not self._is_value_type_ty(x):
                return None
            nm = self.type_name(x, depth + 1)
            if not nm or nm in ('object', 'void') or nm.endswith(('*', '?', ']')):
                return None
            return nm + '?'
        except Exception:
            return None

    def _generic_inst_name(self, gc_ptr, depth) -> str:
        b = self.bin
        synth = self.__dict__.get('_synthetic_insts', {}).get(gc_ptr)
        if synth is not None:
            base_tup, arg_tups = synth
            te = self._type_enum(base_tup)
            dd = base_tup[0] if base_tup else 0
            full = None
            if te in (0x11, 0x12) and 0 <= dd < len(self.meta.typedefs):
                full = sanitize_qualifier(csharp_type_name(self.typedef_full(dd), strip_arity=True))
                if full.startswith('__StaticArrayInitTypeSize='):
                    full = '__StaticArrayInitTypeSize_' + full[len('__StaticArrayInitTypeSize='):]
                base = full
            else:
                base = 'object'
            nn = self._nullable_inst_name(dd if te in (0x11, 0x12) else -1,
                                          arg_tups, depth)
            if nn is not None:
                return nn
            sargs = [self.type_name(a, depth + 1) for a in arg_tups]
            if full is not None:
                dist = self._distribute_nested_args(dd, full, sargs)
                if dist is not None:
                    return dist
            return '%s<%s>' % (base, ', '.join(sargs))
        o = b.va2off(gc_ptr)
        if o is None:
            return 'object'
        type_ptr = u64(b.d, o)
        class_inst = u64(b.d, o + 8)
        t = self.type_from_ptr(type_ptr)
        te = self._type_enum(t)
        d = t[0] if t else 0
        full = None
        if te in (0x11, 0x12) and 0 <= d < len(self.meta.typedefs):
            full = sanitize_qualifier(csharp_type_name(self.typedef_full(d), strip_arity=True))
            if full.startswith('__StaticArrayInitTypeSize='):
                full = '__StaticArrayInitTypeSize_' + full[len('__StaticArrayInitTypeSize='):]
            # Full paths at every depth: a last-segment-only generic
            # argument (`ErrorEventArgs` for
            # `Newtonsoft.Json.Serialization.ErrorEventArgs`) is
            # unresolvable outside its namespace. The file boundary
            # shortens whatever its usings make unambiguous.
            base = full
        else:
            base = 'object'
        nn = self._nullable_inst_name(
            d if te in (0x11, 0x12) else -1,
            self._nullable_arg_tuples(class_inst), depth)
        if nn is not None:
            return nn
        args = self._inst_args(class_inst, depth)
        if args is None:
            return base
        # distribute over the FULL owner path at every depth: the legacy
        # last-segment form leaves nested arguments on the wrong segment
        # (`Entry<TKey, TValue>` for non-generic `Entry`), which depth>0
        # hits through array elements and generic arguments alike.
        if full is not None:
            dist = self._distribute_nested_args(d, full, args)
            if dist is not None:
                return dist
        return '%s<%s>' % (base, ', '.join(args))

    def _type_param_names(self, td) -> list:
        try:
            if getattr(td, 'generic_container', -1) == -1:
                return []
            gc = self.meta.generic_containers[td.generic_container]
            out = []
            for k in range(gc[1]):
                gi = gc[3] + k
                if gi < len(self.meta.generic_parameters):
                    out.append(self.meta.generic_parameters[gi][1])
            return out
        except Exception:
            return []

    def _nested_own_params(self, td):
        """A nested type's OWN generic parameter names: its container holds
        the owner's mirrored leading parameters followed by exactly
        `backtick` own ones (`ConstraintComparer`1` carries `(T, K)` for
        owner `(T)`). A container without backtick that mirrors is fully
        shared (`DispatchDelegate`), contributing none. Returns None when
        the split is unprovable (including non-nested rows)."""
        try:
            oi = self._nested_owner(td.index)
            if oi is None:
                return None
            own_all = self._type_param_names(td)
            if not own_all:
                # No container to split: backtick (if any) decides below.
                return None
            m = _RX_1.match(td.name or '')
            if not m:
                outer = self._type_param_names(self.meta.typedefs[oi])
                if len(own_all) <= len(outer) and list(own_all) == list(outer[:len(own_all)]):
                    return []
                return None
            b = int(m.group(2))
            if len(own_all) < b:
                return None
            prefix, own = own_all[:len(own_all) - b], own_all[len(own_all) - b:]
            outer = self._type_param_names(self.meta.typedefs[oi])
            if list(prefix) == list(outer[:len(prefix)]):
                return own
            return None
        except Exception:
            return None

    def _typedef_arity(self, td) -> int:
        # Nested arity is the OWN parameter count (mirror prefix excluded).
        try:
            oi = self._nested_owner(td.index)
            if oi is not None:
                own = self._nested_own_params(td)
                if own is not None:
                    return len(own)
        except Exception:
            pass
        try:
            m = _RX_1.match(td.name or '')
        except Exception:
            return 0
        return int(m.group(2)) if m else 0

    def _distribute_nested_args(self, d, base, args):
        """Render `Owner_N<..>.Inner_M<..>` for a generic instantiation of a
        nested type: instantiation arguments fill outer parameters first,
        then the inner's own. Returns None unless the segment arities sum
        exactly to the argument count, in which case every segment spells
        the declared `_N` identifier. Non-nested and mismatched shapes keep
        the legacy single-argument-list rendering."""
        try:
            if not (0 <= d < len(self.meta.typedefs)):
                return None
            chain = [d]
            seen = 0
            dd = self._nested_owner(d)
            while dd is not None and seen < 8:
                chain.append(dd)
                seen += 1
                dd = self._nested_owner(dd)
            if len(chain) < 2:
                return None
            arities = [self._typedef_arity(self.meta.typedefs[ti]) for ti in reversed(chain)]
            if sum(arities) != len(args):
                return None
            # base segments in source order; the last dotted component of
            # each rendered segment carries that segment's own suffix.
            segs = base.split('.')
            if len(segs) < len(chain):
                return None
            out = []
            pos = 0
            for seg, ar in zip(segs[-len(chain):], arities):
                short = seg.split('.')[-1]
                if ar:
                    out.append('%s<%s>' % (short, ', '.join(args[pos:pos + ar])))
                    pos += ar
                else:
                    out.append(short)
            if segs[:-len(chain)]:
                out = ['.'.join(segs[:-len(chain)])] + out
            return '.'.join(out)
        except Exception:
            return None

    def _inst_args(self, inst_ptr, depth):
        if not inst_ptr:
            return None
        b = self.bin
        o = b.va2off(inst_ptr)
        if o is None:
            return None
        argc = u64(b.d, o)
        argv = u64(b.d, o + 8)
        return self._argv_names(argv, argc, depth)

    def _argv_names(self, argv, argc, depth):
        """Rendered names of one Il2CppGenericInst's closed arguments.

        The list is a metadata argument list, not a register file: the
        8-entry cap here was Win64 ABI vocabulary applied to the wrong
        thing, and it silently truncated every arity above 8. A truncated
        list then failed `_distribute_nested_args`'s "arities sum exactly"
        proof and fell back to the legacy single-list rendering, which put
        every argument on the INNER segment of a nested type --
        `UniTask.WhenAllPromise.<>c<T1..T8>` (CS0308: the non-generic
        `WhenAllPromise` cannot take type arguments) instead of
        `UniTask.WhenAllPromise<T1..T8>.__c`, and the same shape broke
        `CombineLatest`12..16` (CS0305). Real arities reach 16 (a
        15-source closure plus TResult); the guard below matches
        `_argv_type_tuples`' 64-entry bound and declines beyond it rather
        than inventing a partial list.
        """
        if not isinstance(argc, int) or argc < 0 or argc > 64:
            return None
        if argc == 0:
            return []
        if not argv:
            return None
        b = self.bin
        out = []
        for k in range(argc):
            tp = b.qword(argv + k * 8)
            t = self.type_from_ptr(tp) if tp else None
            out.append(self.type_name(t, depth + 1) if t else 'object')
        return out

    _str_slots = None

    def string_slots(self):
        """[(slot VA, literal text)] for every StringLiteral usage slot in the binary."""
        if self._str_slots is not None:
            return self._str_slots
        out = []
        nlit = len(self.meta.string_literals)
        b = self.bin
        for sec in b.sections:
            if not sec.is_data or not sec.rawsize:
                continue
            o, n = sec.offset, sec.rawsize // 8
            for j in range(n):
                q = u64(b.d, o + j * 8)
                if (q & 1) and 0 < q < 0x20000000 and ((q >> 29) & 7) == 5:
                    idx = (q & 0x1FFFFFFE) >> 1
                    if 0 <= idx < nlit:
                        out.append((sec.addr + j * 8, self.meta.string_literal(idx)))
        self._str_slots = out
        return out

    def vtable_method(self, td_index, slot) -> Optional[int]:
        """global method index for virtual slot of typedef, or None.

        Fix 129: a vtable row is an encoded metadata usage, not a bare
        MethodDef index. Usage 6 (MethodRef) rows index the binary's
        methodSpec table -- a base method seen through a generic
        instantiation (`Task`1.InnerInvoke` in every Task-derived
        vtable) -- and decoding them as MethodDef rows named unrelated
        methods (TaskNode slot 13 read `DebugLogResizeListener..ctor`;
        only 64 of the fixture's 8,846 such rows agreed with their
        slot). An empty row (raw 0x0/0x1) is an abstract slot with no
        implementation in this type's chain; the declaring abstract
        method is the unique instance method of the type or an
        ancestor whose metadata `slot` equals it (1,523 fixture rows:
        1,020 own-type, 503 ancestor, 0 ambiguous)."""
        td = self.meta.typedefs[td_index]
        if 0 <= slot < td.vtable_count:
            v = self.meta.vtable_methods[td.vtable_start + slot]
            idx = (v & 0x1FFFFFFE) >> 1
            if (v >> 29) == 6:
                return self._vt_method_ref(idx)
            if idx == 0:
                ab = self._abstract_slot_method(td_index, slot)
                if ab is not None:
                    return ab
                # rows carrying no method bits (raw 0x0/0x1) are empty
                # entries, not a reference to method row 0: XmlNameTable
                # slots 4-6 read 0x1 while its abstract Add/Get live
                # elsewhere, and a static method can never occupy a
                # virtual slot. Decline so callers keep the honest
                # indirect render instead of naming mi 0.
                m0 = self.meta.methods[0] if self.meta.methods else None
                if m0 is None or m0.is_static:
                    return None
            if idx < len(self.meta.methods):
                return idx
        return None

    def _vt_method_ref(self, spec_idx) -> Optional[int]:
        """MethodDef behind a usage-6 (MethodRef) vtable row, or None."""
        specs = getattr(self, 'method_specs', None) or ()
        if 0 <= spec_idx < len(specs):
            md = specs[spec_idx][0]
            if 0 <= md < len(self.meta.methods):
                return md
        return None

    def _abstract_slot_method(self, td_index, slot) -> Optional[int]:
        """The abstract method owning an empty vtable row: the unique
        instance method of the type or its nearest ancestor whose
        metadata `slot` is `slot`; None when absent or ambiguous."""
        try:
            ti, depth = td_index, 0
            methods = self.meta.methods
            while ti is not None and 0 <= ti < len(self.meta.typedefs) and depth < 64:
                td = self.meta.typedefs[ti]
                hit = [j for j in range(td.method_start, td.method_start + td.method_count)
                       if 0 <= j < len(methods) and getattr(methods[j], 'slot', None) == slot
                       and not methods[j].is_static]
                if len(hit) == 1:
                    return hit[0]
                if hit:
                    return None
                p = td.parent
                ti = self.td_of_ty(self.types[p]) if 0 <= p < len(self.types) else None
                depth += 1
        except (AttributeError, IndexError, TypeError):
            return None
        return None

    def enum_members(self, td_idx):
        """value -> 'Member' name map for an enum typedef, or None when
        td_idx is not an enum. Detection is structural: an enum is a
        valuetype whose field list carries the `value__` instance slot;
        members are its static-literal fields, whose constants live in
        the fieldDefaultValues table and its shared data blob. The blob
        entry is decoded through the enum's OWN underlying type
        (`td.element`), exactly as `parse_default` does, because v29+
        metadata stores i4/u4 constants WriteCompressedUInt32-encoded."""
        cache = getattr(self, '_enum_members_cache', None)
        if cache is None:
            cache = self._enum_members_cache = {}
        if td_idx in cache:
            return cache[td_idx]
        cache[td_idx] = None   # pessimistic; survives malformed rows
        td = self.meta.typedefs[td_idx]
        if not td.is_valuetype:
            return None
        fidx = self.meta.type_fields(td)
        rows = [self.meta.fields[i] for i in fidx]
        if not any(r.name == 'value__' for r in rows):
            return None
        out = {}
        d = self.meta.d
        v29 = self.meta.version >= 29
        te_u = None
        if 0 <= td.element < len(self.types):
            te_u = self._type_enum(self.types[td.element])
        else:
            # fix 168: this metadata records NO `td.element` for any enum
            # (all 3,227 rows are -1 on the v39 fixture), so the branch
            # above never fired and every member `continue`d -- the whole
            # table returned None and no enum cast or member name ever
            # rendered. The enum's OWN `value__` instance field carries
            # the underlying type and is the authoritative source: it is
            # the first instance slot, declared `System.Int32` for an int
            # enum. Read it only when `element` is absent, so a metadata
            # that does record `element` keeps using it unchanged.
            for r in rows:
                if r.name != 'value__':
                    continue
                vt = self.types[r.type] if 0 <= r.type < len(self.types) else None
                if vt is not None:
                    te_u = self._type_enum(vt)
                break
        for i2, r in zip(fidx, rows):
            a = field_attrs(self, r)
            if not (a & FA_STATIC and a & FA_LITERAL):
                continue
            dv = self.meta.field_default_values.get(i2)
            if dv is None:
                continue
            off = self.meta.dv_off + dv[1]
            if off < 0 or off + 8 > len(self.meta.d):
                continue
            # fix 86: decode with the SAME authority `parse_default` uses.
            # The old code read the blob raw at four widths and kept every
            # result. That is wrong twice over on v29+ metadata: i4/u4
            # constants are WriteCompressedUInt32-encoded, so a raw read
            # returns the zigzag image (FileMode.Open=3 read as 6,
            # DateTimeKind.Utc=1 read as 2), and the extra widths invent
            # keys no member ever had. Non-zero members therefore never
            # matched, and worse, a literal could collide with another
            # member's zigzag image and fold to the WRONG name -- a bare
            # 2 naming FileMode.CreateNew when 2 means Create. Only 0 was
            # ever safe, because zigzag(0) == 0. An underlying type this
            # decoder does not know declines instead of guessing.
            try:
                if te_u == 0x08:
                    v = compressed_int(d, off)[0] if v29 else i32(d, off)
                elif te_u == 0x09:
                    v = read_compressed_uint(d, off)[0] if v29 else u32(d, off)
                elif te_u in (0x04, 0x06, 0x0a):
                    w = {0x04: 1, 0x06: 2, 0x0a: 8}[te_u]
                    v = int.from_bytes(d[off:off + w], 'little', signed=True)
                elif te_u in (0x05, 0x07, 0x0b):
                    w = {0x05: 1, 0x07: 2, 0x0b: 8}[te_u]
                    v = int.from_bytes(d[off:off + w], 'little', signed=False)
                else:
                    continue
            except Exception:
                continue
            out.setdefault(v, r.name.replace('@', '_'))
        if out:
            cache[td_idx] = out
        return cache[td_idx]

    def slot_max_arity(self, slot):
        """Largest declared arity (receiver included) of any
        instance method occupying this vtable slot across ALL
        typedefs -- a provable upper bound for trimming an
        unresolved VIRT_CALL's argument list (batch 21j's proof,
        applied to slot-indexed candidates). Lazy one-time scan."""
        cache = self.__dict__.setdefault('_slot_arity_cache', {})
        if not cache:
            mx = {}
            vt = self.meta.vtable_methods
            nm = len(self.meta.methods)
            for td in self.meta.typedefs:
                for s in range(td.vtable_count):
                    raw = vt[td.vtable_start + s]
                    idx = (raw & 0x1FFFFFFE) >> 1
                    if (raw >> 29) == 6:
                        # fix 129: MethodRef rows index methodSpecs
                        idx = self._vt_method_ref(idx) or 0
                    # raw 0x0/0x1 entries carry no method bits (the
                    # same gate `vtable_method` applies): decoding them
                    # as row 0 would inflate a slot's arity cap
                    # whenever row 0 is an instance method.
                    if idx == 0:
                        continue
                    if idx < nm:
                        m = self.meta.methods[idx]
                        a = m.param_count + (0 if m.is_static else 1)
                        if a > mx.get(s, -1):
                            mx[s] = a
            cache.update(mx)
        return cache.get(slot)

    def interface_method_by_offset(self, type_text, rel_slot):
        """Resolve an interface-offset-search dispatch (todo lead
        #3): `type_text` is the interface's rendered typeof() display
        text (may be a closed generic, e.g. 'System.Collections.
        Generic.IEnumerator<Fusion.PlayerRef>'); `rel_slot` is the
        0-based index into THAT interface's own metadata method
        table. Ground truth (GameManager.CheckAllReady VA
        0x1806DF770): the runtime's linear scan of
        klass->interfaceOffsets[] lands on `offset` -- an ABSOLUTE
        slot in the receiver's class vtable where the interface's
        OWN method block begins -- and a call's further `+ K` bytes
        into that address reads the K/16'th method of the block.
        Interface typedefs carry no runtime vtable of their own
        (vtable_start is -1 -- interfaces are never instantiated), so
        metadata's method_start/method_count IS the authority for
        block order, not any BCL declaration-order assumption --
        verified against ground truth that IEnumerator's method[0]
        is MoveNext, not get_Current. Returns a global method index,
        or None when the type text or slot don't resolve."""
        idx = self.__dict__.setdefault('_td_by_full_name', None)
        if idx is None:
            idx = {}
            for i, td in enumerate(self.meta.typedefs):
                key = ('%s.%s' % (td.namespace, td.name)) if td.namespace else td.name
                idx[key] = i
            self._td_by_full_name = idx
        base, _, rest = type_text.partition('<')
        if rest:
            inner = rest[:-1] if rest.endswith('>') else rest
            depth = 0
            arity = 1
            for ch in inner:
                if ch == '<':
                    depth += 1
                elif ch == '>':
                    depth -= 1
                elif ch == ',' and depth == 0:
                    arity += 1
            key = '%s`%d' % (base, arity)
        else:
            key = base
        td_idx = idx.get(key)
        if td_idx is None and rest:
            # declaration spellings carry the arity as _N (fix
            # 113/117: EqualityComparer_1<T>) while metadata names
            # use `N -- try the exact key first so genuinely-named
            # Foo_2 rows still resolve, then the normalized one.
            norm = _RX_2.sub(r'`\1', base)
            td_idx = idx.get(norm) if norm != base else None
        if td_idx is None:
            return None
        td = self.meta.typedefs[td_idx]
        if not (0 <= rel_slot < td.method_count):
            return None
        return td.method_start + rel_slot

    def method_simple_name(self, method_index) -> str:
        m = self.meta.methods[method_index]
        td = self.meta.typedefs[m.declaring] if 0 <= m.declaring < len(self.meta.typedefs) else None
        return '%s.%s' % (td.name if td else '?', m.name.lstrip('.'))

    def generic_method_name(self, spec_index, short=True) -> str:
        """methodSpecs[i] = (methodDefinitionIndex, classIndexIndex, methodIndexIndex).
        Memoized: the address-collision disambiguation in `_call` calls this
        once per candidate at every ambiguous shared-generic-body call site,
        and some addresses carry thousands of candidates (MSVC/IL2CPP body
        sharing) -- unmemoized this made a subset build hang for 10+ minutes
        on mscorlib."""
        cache = self.__dict__.setdefault('_gmn_cache', {})
        ck = (spec_index, short)
        if ck in cache:
            return cache[ck]
        if not (0 <= spec_index < len(self.method_specs)):
            r = 'GenericMethod#%d' % spec_index
            cache[ck] = r
            return r
        md, ci, mi = self.method_specs[spec_index]
        m = self.meta.methods[md] if 0 <= md < len(self.meta.methods) else None
        if not m:
            r = 'GenericMethod#%d' % spec_index
            cache[ck] = r
            return r
        td = self.meta.typedefs[m.declaring]
        ns = (td.namespace + '.') if td.namespace else ''
        # `_info_name` sanitizes the non-generic branch; this one renders the
        # method name straight from metadata, so local-function (`|`),
        # marshalling (`@`) and leading-dot (`.cctor`) names reached the tree
        # unmangled -- the def side is covered by `sanitize()`, only the
        # CALL-TARGET render came through here. Do it before `<margs>` is
        # appended: generic args legitimately contain `<`, `>`, `.` and `,`.
        name = m.name.lstrip('.').replace('|', '_').replace('@', '_')
        # method instantiation.  MethodSpec stores ZERO-based GenericInst
        # indices and spells "no instantiation" as -1, never as 0: across
        # all 175736 specs the zero-based read matches the declared generic
        # arity 100% of the time (32671 method rows, 144977 class rows, no
        # exceptions), while the former one-based read left 2749 rows whose
        # argument count contradicted the declaration it belongs to -- see
        # work/review89_spec_arity_census.py.  A row is None when its
        # registration data was unreadable; unpacking that would raise.
        margs = None
        mrow = self.generic_insts_list[mi] \
            if 0 <= mi < len(self.generic_insts_list) else None
        if mrow is not None:
            argc, argv = mrow
            margs = self._argv_names(argv, argc, 0)
        # class instantiation (only if declaring type is generic)
        cargs = None
        crow = self.generic_insts_list[ci] \
            if 0 <= ci < len(self.generic_insts_list) else None
        if crow is not None:
            argc, argv = crow
            cargs = self._argv_names(argv, argc, 0)
        if cargs:
            base = '%s%s<%s>' % (ns, td.name, ', '.join(cargs))
        else:
            base = ns + td.name
        if margs:
            name += '<%s>' % ', '.join(margs)
        r = '%s.%s' % (csharp_type_name(base, strip_arity=True), name)
        cache[ck] = r
        return r

    def _argv_type_tuples(self, argc, argv):
        """Closed type arguments stored in one Il2CppGenericInst.

        Return ``None`` rather than a partial tuple when registration data is
        unreadable.  Return-type consensus is an all-candidates proof; one
        missing argument must therefore make it decline.
        """
        cache = self.__dict__.setdefault('_argv_type_tuple_cache', {})
        ck = (argc, argv)
        if ck in cache:
            return cache[ck]
        result = None
        if isinstance(argc, int) and 0 <= argc <= 64 and (argv or argc == 0):
            values = []
            for k in range(argc):
                tp = self.bin.qword(argv + k * 8)
                ty = self.type_from_ptr(tp) if tp else None
                if ty is None:
                    break
                values.append(ty)
            else:
                result = tuple(values)
        cache[ck] = result
        return result

    def _method_spec_type_args(self, inst_index):
        """Type tuples for a method-spec class/method instantiation.

        MethodSpec stores zero-based GenericInst indices; -1 means that the
        corresponding class or method has no instantiation.  The base is not
        an assumption: it is the only one of the two that agrees with every
        declared generic arity in the corpus (work/review89_spec_arity_census.py).
        """
        if not (0 <= inst_index < len(self.generic_insts_list)):
            return None
        row = self.generic_insts_list[inst_index]
        return self._argv_type_tuples(*row) if row is not None else None

    def _inst_is_placeholder(self, ty):
        """True for IL2CPP's canonical sharing placeholder (`System.Object`).

        A generic method that the runtime SHARES across reference-type
        instantiations gets one canonical `MethodSpec` whose argument rows
        are `System.Object` (IL2CPP_TYPE_OBJECT, 0x1C, or a CLASS row for
        the `System.Object` TypeDef); the real instantiation travels at run
        time in the hidden `RuntimeMethod*` argument.  The row is honest
        metadata but it is NOT the source's type argument, and printing it
        where a constraint rejects `object` is CS0311.

        A byref argument is never a type ARGUMENT (the byref bit belongs to
        a signature), so it declines rather than joining the placeholder
        population. -- round 8
        """
        if not isinstance(ty, tuple) or len(ty) != 2:
            return False
        if (ty[1] >> 29) & 1:
            return False
        te = (ty[1] >> 16) & 0xFF
        if te == 0x1c:                     # IL2CPP_TYPE_OBJECT
            return True
        if te == 0x12:                     # CLASS row naming System.Object
            return not ty[0] or self._system_object_td() == ty[0]
        return False

    def method_spec_siblings(self, md):
        """MethodSpec indices whose MethodDef is `md` (memoized per image).

        One generic definition owns one spec per emitted instantiation --
        the `GetOrAddComponent` witness owns 78 with 78 distinct arguments,
        one of which is the source's own type (docs/audit-object-
        instantiation-r7.md §0.6).  The map is single-def so the first call
        pays one pass over `method_specs`; indices are binary-local, so it
        lives on the instance, never on the class.
        """
        cache = self.__dict__.get('_mspec_sibling_cache')
        if cache is None:
            cache = {}
            specs = getattr(self, 'method_specs', None) or ()
            for si in range(len(specs)):
                try:
                    md_i = specs[si][0]
                except Exception:
                    continue
                cache.setdefault(md_i, []).append(si)
            self.__dict__['_mspec_sibling_cache'] = cache
        return cache.get(md, ())

    def placeholder_ordinals(self, spec_index):
        """Ordinals of one spec's METHOD instantiation that are placeholders.

        Empty when the instantiation is absent, unreadable, or carries no
        canonical `System.Object` row -- i.e. exactly the sites where
        today's text is already the metadata's own answer.  Only the METHOD
        list is inspected: a class-argument position (`List<object>.Add`) is
        a type SPELLING, not an omissible call argument list, and the audit
        explicitly keeps it out of this rule's reach.
        """
        if not (0 <= spec_index < len(self.method_specs)):
            return ()
        row = self.method_specs[spec_index][2]
        args = self._method_spec_type_args(row)
        if not args:
            return ()
        return tuple(k for k, a in enumerate(args) if self._inst_is_placeholder(a))

    def spec_inst_proved(self, spec_index):
        """True when a spec's METHOD instantiation is closed and placeholder-free.

        The acceptance gate for a candidate: a sibling spec that still names
        a placeholder, or whose rows are unreadable, proves nothing. -- round 8
        """
        if not (0 <= spec_index < len(self.method_specs)):
            return False
        args = self._method_spec_type_args(self.method_specs[spec_index][2])
        if not args:
            return False
        for a in args:
            if self._inst_is_placeholder(a) or self._closed_type_key(a) is None:
                return False
        return True

    def spec_class_args_match(self, spec_a, spec_b):
        """Structural agreement of two specs' CLASS instantiations.

        A substitution may only rewrite the printed method argument list, so
        the class rows (which choose the receiver's ABI classification) must
        be the same rows -- both absent, or structurally identical.
        """
        try:
            ka = self._method_spec_type_args(self.method_specs[spec_a][1])
            kb = self._method_spec_type_args(self.method_specs[spec_b][1])
        except Exception:
            return False
        if not ka and not kb:
            return True
        if not ka or not kb or len(ka) != len(kb):
            return False
        return all(self._closed_type_key(x) is not None
                   and self._closed_type_key(x) == self._closed_type_key(y)
                   for x, y in zip(ka, kb))

    def type_assignable_to(self, ty, target):
        """True when closed `ty` is `target` or derives from it.

        C# accepts a value of static type `ty` where `target` is expected in
        exactly this case (reference conversion), so it is the relation a
        consumer-typed proof needs.  Interfaces are not walked: a TypeDef's
        `interfaces` table is a separate proof and not needed for the
        measured population, so an interface `target` declines.
        """
        if ty is None or target is None:
            return False
        kt = self._closed_type_key(ty)
        km = self._closed_type_key(target)
        if kt is None or km is None:
            return False
        if kt == km:
            return True
        td_t = self.td_of_ty(ty)
        td_m = self.td_of_ty(target)
        if td_t is None or td_m is None:
            return False
        try:
            return td_m in self.base_chain_tds(td_t)
        except Exception:
            return False

    def unique_inst_sibling(self, spec_index, ordinal, want_ty, exact=False):
        """The single sibling spec whose `ordinal` argument fits `want_ty`.

        The base-chain uniqueness gate of the audit's channel C3: every
        sibling argument that `want_ty` would also have accepted must be the
        same one, otherwise the consumer type cannot pick the instantiation
        (`GetOrAddComponent`'s 78 trigger rows are all siblings, so a
        consumer typed `Component` -- or `TMP_Text`, the common base of the
        two TMP text components -- declines).  `exact` requires structural
        identity instead of a reference conversion.  A placeholder, an open
        row, an unreadable row or a byref argument never qualifies, and a
        duplicate argument (two specs naming the same type) is not unique.
        """
        if not (0 <= spec_index < len(self.method_specs)):
            return None
        md = self.method_specs[spec_index][0]
        hits = []
        for sib in self.method_spec_siblings(md):
            if sib == spec_index or not self.spec_inst_proved(sib):
                continue
            args = self._method_spec_type_args(self.method_specs[sib][2])
            if args is None or not (0 <= ordinal < len(args)):
                continue
            a = args[ordinal]
            if exact:
                same = (self._closed_type_key(a) is not None
                        and self._closed_type_key(a)
                        == self._closed_type_key(want_ty))
            else:
                same = self.type_assignable_to(a, want_ty)
            if same:
                hits.append(sib)
        if len(hits) != 1:
            return None
        return hits[0]

    def _closed_type_key(self, ty):
        """Structural identity for a fully closed managed type.

        Parameter/field attributes in the low bits do not change type
        identity, but byref does change both meaning and ABI.  VAR/MVAR at
        any depth makes the key unavailable: printing an open ``T`` as a
        concrete call result would only replace one unknown with another.
        """
        cache = self.__dict__.setdefault('_closed_type_key_cache', {})
        if ty in cache:
            return cache[ty]

        def walk(cur, depth, seen):
            if cur is None or depth > 16:
                return None
            data, bits = cur
            te = (bits >> 16) & 0xFF
            byref = (bits >> 29) & 1
            marker = (data, te)
            if marker in seen:
                return None
            if te in (0x13, 0x1e):       # VAR / MVAR
                return None
            if 0x01 <= te <= 0x0e or te in (0x16, 0x18, 0x19, 0x1c):
                return (te, byref)
            if te in (0x11, 0x12, 0x55):
                return (te, data, byref)
            if te in (0x0f, 0x10, 0x1d):  # pointer / byref / szarray
                inner = self.type_from_ptr(data)
                ik = walk(inner, depth + 1, seen | {marker})
                return (te, ik, byref) if ik is not None else None
            if te == 0x14:               # Il2CppArrayType (multidim)
                o = self.bin.va2off(data)
                if o is None:
                    return None
                ep = u64(self.bin.d, o)
                ik = walk(self.type_from_ptr(ep) if ep else None,
                          depth + 1, seen | {marker})
                return (te, ik, self.bin.d[o + 8], byref) \
                    if ik is not None and o + 8 < len(self.bin.d) else None
            if te == 0x15:               # GENERICINST
                synth = self.__dict__.get('_synthetic_insts', {}).get(data)
                if synth is not None:
                    base_tup, arg_tups = synth
                    bk = walk(base_tup, depth + 1, seen | {marker})
                    if bk is None:
                        return None
                    keys = tuple(walk(a, depth + 1, seen | {marker}) for a in arg_tups)
                    return (te, bk, keys, byref) \
                        if all(k is not None for k in keys) else None
                o = self.bin.va2off(data)
                if o is None:
                    return None
                basep, instp = u64(self.bin.d, o), u64(self.bin.d, o + 8)
                bk = walk(self.type_from_ptr(basep) if basep else None,
                          depth + 1, seen | {marker})
                io = self.bin.va2off(instp) if instp else None
                if bk is None or io is None:
                    return None
                args = self._argv_type_tuples(u64(self.bin.d, io),
                                              u64(self.bin.d, io + 8))
                if args is None:
                    return None
                keys = tuple(walk(a, depth + 1, seen | {marker}) for a in args)
                return (te, bk, keys, byref) \
                    if all(k is not None for k in keys) else None
            # Unsupported/rare compound classes may hide type parameters;
            # declining is safer than treating an opaque pointer as closed.
            return None

        result = walk(ty, 0, set())
        cache[ty] = result
        return result

    _SYNTH_BASE = 0x70000000

    def _synthetic_inst(self, base_tup, arg_tups, bits=(0x15 << 16)):
        """Closed GENERICINST tuple for `base_tup` applied to `arg_tups`.

        Some closed nested types (e.g. `Dictionary<K,V>.Enumerator` for a
        concrete `K,V`) have no row in `il.types`; without a tuple no
        consumer (names, keys, receiver proofs) can see them. The tuple's
        data is a fake VA keying a side table on this instance -- every
        binary-reading consumer consults the table first and keeps
        today's behavior otherwise. Fake VAs live far below any image
        section, are allocated monotonically process-wide (class-level
        name caches are shared across Il2Cpp instances), and are cached
        by (base, args, bits) so dry/real passes and repeated calls agree.
        `type_from_ptr` stays table-ignorant on purpose (its identity
        cache must keep meaning real addresses). Returns None unless the
        base is a CLASS/VALUETYPE tuple and every argument is closed."""
        if not isinstance(base_tup, tuple) or len(base_tup) != 2:
            return None
        if self._type_enum(base_tup) not in (0x11, 0x12):
            return None
        if not (0 <= base_tup[0] < len(self.meta.typedefs)):
            return None
        args = tuple(arg_tups) if arg_tups is not None else None
        if args is None or not args:
            return None
        for a in args:
            if not isinstance(a, tuple) or len(a) != 2:
                return None
            if self._closed_type_key(a) is None:
                return None
        cache = self.__dict__.setdefault('_synthetic_cache', {})
        key = (base_tup, args, bits)
        va = cache.get(key)
        if va is None:
            # A speculative arena owns a private allocator as well as private
            # runtime tables. Normal lifting keeps the historical allocator.
            allocator = self.__dict__.get('_synthetic_allocator', _SYNTH_NEXT_VA)
            va = allocator[0]
            allocator[0] = va + 1
            cache[key] = va
            self.__dict__.setdefault('_synthetic_insts', {})[va] = (base_tup, args)
        return (va, bits)

    def _synthetic_lookup(self, va):
        return self.__dict__.get('_synthetic_insts', {}).get(va)

    def _szarray_row_for(self, elem):
        """Binary non-byref SZARRAY row whose element is structurally `elem`.

        This is the exact index rule the lifter already applies to a closed
        szarray (`_closed_szarray_row`, `il2cpp/lifter/values.py`): every
        `0x1d` row in `types` is keyed by its element's `_closed_type_key`.
        The index is per Il2Cpp instance (`_szarray_by_elem`, lazily built;
        type rows and element tuples are binary-local) and is the *same*
        attribute the lifter shares, so both spellings agree.

        Returns None when `elem` is open/unreadable or no binary row carries
        it. A caller that gets None must keep today's text: fabricating
        `object[]` here would change a `T[]` return into `object[]`, which is
        not assignable back to the closed element type.
        """
        ek = self._closed_type_key(elem)
        if ek is None:
            return None
        idx = self.__dict__.get('_szarray_by_elem')
        if idx is None:
            idx = {}
            for t in self.types:
                if not t or ((t[1] >> 16) & 0xFF) != 0x1d or (t[1] >> 29) & 1:
                    continue
                try:
                    k = self._closed_type_key(self.type_from_ptr(t[0]))
                except Exception:
                    k = None
                if k is not None:
                    idx.setdefault(k, t)
            self.__dict__['_szarray_by_elem'] = idx
        return idx.get(ek)

    @staticmethod
    def _type_is_ref_elem(ty):
        """A closed non-byref REFERENCE element (fix 133b's covariance test).

        A `T[]` whose element is a proved reference type converts covariantly
        to `object[]`, so the binary's `object[]` row is a truthful spelling
        when no row carries the exact element. Value types, byref, pointers
        and unknowns do not convert: they keep today's text. The lifter's
        `_is_ref_elem` (`il2cpp/lifter/values.py`) owns the same rule for
        receiver member types; this mirror exists because `_subst_closed` is
        reached from consumers the lifter does not route through it.
        """
        if ty is None or not isinstance(ty, tuple) or len(ty) != 2:
            return False
        if (ty[1] >> 29) & 1:
            return False
        te = (ty[1] >> 16) & 0xFF
        if te in (0x0e, 0x12, 0x1c, 0x1d, 0x14):
            return True
        if te == 0x15:
            try:
                td = self.td_of_ty(ty)
            except Exception:
                return False
            return td is not None and not self.meta.typedefs[td].is_valuetype
        return False

    def _subst_closed(self, ty, class_args, method_args, depth=0):
        """Closed tuple for `ty` with VAR/MVAR substituted, even nested.

        Single-level VAR/MVAR uses the spec's class (0x13) or method
        (0x1e) instantiation, preserving the return signature's byref bit
        (the old `candidate_return_type` rule, unchanged). A GENERICINST
        whose every argument closes rebuilds through `_synthetic_inst`
        (no binary row need exist). A SZARRAY (`T[]`) whose element closes is
        rebuilt through the binary row that carries that exact closed element
        (`_szarray_row_for`, the lifter's own index rule), so a proved
        instantiation prints `SkillCast[]`/`double[]` instead of the leaked
        parameter; when no row carries the exact element but the closed
        element is a proved REFERENCE type, the binary's `object[]` row is
        used (fix 133b's covariance rule -- the value converts, and a closed
        signature cannot name the missing array type). An element still open
        after substitution, a value-type element with no exact row, or a
        binary without the fallback row declines with None and keeps today's
        text. ARRAY (0x14, multidim) and PTR (0x0f) stay declined on purpose:
        neither has a closed-row index here, and a pointer to a type parameter
        is not expressible in C# source, so no measured construct needs them.
        Already-closed non-generic shapes pass through untouched."""
        if depth > 8:
            return None
        if ty is None or not isinstance(ty, tuple) or len(ty) != 2:
            return None
        data, bits = ty
        te = (bits >> 16) & 0xFF
        if te in (0x13, 0x1e):
            args = class_args if te == 0x13 else method_args
            if not args:
                return None
            if not (0 <= data < len(self.meta.generic_parameters)):
                return None
            ordinal = self.meta.generic_parameters[data][4]
            actual = args[ordinal] if 0 <= ordinal < len(args) else None
            if actual is None or not isinstance(actual, tuple) or len(actual) != 2:
                return None
            if self._closed_type_key(actual) is None:
                return None
            # Type arguments cannot themselves be byref.  The return
            # signature owns that bit; the argument owns enum/data.
            return (actual[0], (actual[1] & ~(1 << 29)) | (bits & (1 << 29)))
        if te == 0x1d:
            inner = self.type_from_ptr(data) if data else None
            if inner is None:
                return None
            # Already closed: today's pass-through, byte-identical.
            if self._closed_type_key(inner) is not None:
                return ty
            closed = self._subst_closed(inner, class_args, method_args,
                                        depth + 1)
            if closed is None:
                return None
            row = self._szarray_row_for(closed)
            if row is None and self._type_is_ref_elem(closed):
                row = self._szarray_row_for((0, 0x1c << 16))
            if row is None:
                return None
            # The row owns the array spelling; the signature owns byref.
            return (row[0], (row[1] & ~(1 << 29)) | (bits & (1 << 29)))
        if te == 0x15:
            o = self.bin.va2off(data)
            if o is None:
                return None
            base_tup = self.type_from_ptr(u64(self.bin.d, o))
            instp = u64(self.bin.d, o + 8)
            io = self.bin.va2off(instp) if instp else None
            if io is None:
                return None
            open_args = self._argv_type_tuples(u64(self.bin.d, io), u64(self.bin.d, io + 8))
            if open_args is None:
                return None
            closed = []
            for a in open_args:
                sa = self._subst_closed(a, class_args, method_args, depth + 1)
                if sa is None:
                    return None
                closed.append(sa)
            return self._synthetic_inst(base_tup, tuple(closed), bits)
        if self._closed_type_key(ty) is None:
            return None
        return ty

    def candidate_return_type(self, candidate):
        """Closed return type for one address candidate, if provable."""
        cache = self.__dict__.setdefault('_candidate_return_type_cache', {})
        if candidate in cache:
            return cache[candidate]
        result = None
        kind, index = candidate
        spec = None
        if kind == 'method':
            mi = index
        elif kind == 'generic' and 0 <= index < len(self.method_specs):
            spec = self.method_specs[index]
            mi = spec[0]
        else:
            mi = -1
        if 0 <= mi < len(self.meta.methods):
            ri = self.meta.methods[mi].return_type
            ty = self.types[ri] if 0 <= ri < len(self.types) else None
            if spec is not None:
                result = self._subst_closed(
                    ty, self._method_spec_type_args(spec[1]),
                    self._method_spec_type_args(spec[2]))
            elif self._closed_type_key(ty) is not None:
                result = ty
        cache[candidate] = result
        return result

    def _return_abi_is_known(self, ty):
        """Whether ``ty`` has an exact Win64 managed return ABI."""
        if ty is None:
            return False
        bits = ty[1]
        if (bits >> 29) & 1:
            return False                # ref-return syntax is not modelled
        te = (bits >> 16) & 0xFF
        if te == 0x11:
            size = self.value_type_size(ty[0])
            return size is not None and size > 0
        if te == 0x15:
            td = self.td_of_ty(ty)
            return td is not None and not self.meta.typedefs[td].is_valuetype
        # TypedReference and opaque runtime/modifier classes need their own
        # ABI model.  Everything below is scalar, pointer, or managed ref.
        return te in set(range(0x01, 0x10)) | {
            0x0f, 0x12, 0x14, 0x18, 0x19, 0x1c, 0x1d}

    def shared_return_type(self, target):
        """Return type agreed by every metadata owner of ``target``.

        Identity may remain ambiguous after receiver/rgctx argument proofs,
        yet its result ABI and managed type need not be.  Consensus reveals
        only what every possible owner states; a missing, open-generic, or
        disagreeing candidate keeps the old unknown result.
        """
        cache = self.__dict__.setdefault('_shared_return_type_cache', {})
        if target in cache:
            return cache[target]
        cands = self.addr_candidates.get(target)
        result = None
        if cands and len(cands) > 1:
            first_key = None
            first_type = None
            for candidate in cands:
                ty = self.candidate_return_type(candidate)
                key = self._closed_type_key(ty)
                if key is None or not self._return_abi_is_known(ty):
                    break
                if first_key is None:
                    first_key, first_type = key, ty
                elif key != first_key:
                    break
            else:
                result = first_type
        cache[target] = result
        return result

    # ==================================================================
    # usage slots (v27.1+ lazy handles)
    # ==================================================================

    USG_KINDS = {1: 'TypeInfo', 2: 'Il2CppType', 3: 'MethodDef',
                 4: 'FieldInfo', 5: 'StringLiteral', 6: 'MethodRef'}

    # ==================================================================
    # custom attributes (v29+ blob) -- the source's own signature facts
    # ==================================================================
    #
    # Two C# signature modifiers are CUSTOM ATTRIBUTES, not ParamDef bits:
    # `ExtensionAttribute` on a METHOD makes its first parameter a `this`
    # receiver, and `ParamArrayAttribute` on a PARAMETER makes it `params`.
    # Nothing in a ParamDef row encodes either, so the emitter can only
    # recover them from the metadata's attribute blob:
    #
    #   attributeDataRange: (uint32 token, int32 blobStart) rows, 8 bytes
    #     each, grouped ONE SORTED WINDOW PER IMAGE in images-table order.
    #     A token is IMAGE-LOCAL: `MethodDef.token`/`ParamDef.token` are
    #     per-image rids, so the same 32-bit value names one row in every
    #     image. Reading every row that carries a token value therefore
    #     unions DIFFERENT types' attributes -- measured on unitask,
    #     `Mono.RuntimeMarshal.FreeAssemblyName` (0x0600004A) would collect
    #     UnityEngine's `FreeFunctionAttribute`, an
    #     `AsyncStateMachineAttribute` and two `NativeMethodAttribute`s
    #     from other images' rid 74. The window bounds live in each image
    #     row's own trailing (customAttributeStart, customAttributeCount)
    #     pair and are accepted only when they are CONTIGUOUS in image
    #     order, end inside the table, and each window's tokens are
    #     non-decreasing -- a whole-table structural proof, not a
    #     heuristic: unitask's 49 windows are 0+1220, 1220+1820,
    #     3040+1536, ... covering 9,759 of 9,760 rows, and survivors' 75
    #     cover 31,997 of 31,998.
    #   attributeData at blobStart: a `compressed uint` attribute count,
    #     then that many FIXED 4-byte MethodDef rows naming each
    #     attribute's CONSTRUCTOR, then per attribute the argument payload
    #     (argumentCount / fieldCount / propertyCount, compressed uint,
    #     then the self-describing values). Only the header is read here:
    #     the constructor list is the whole answer, sits BEFORE any
    #     argument bytes, and therefore needs no value-encoding
    #     assumption. Attribute TYPE identity follows from the
    #     constructor's declaring TypeDef.
    #
    # Every failure path returns None ("undecidable"), never a guess, and
    # the signature layer declines on None. Callers only ever ADD a
    # modifier on a positive hit, so an empty set cannot change output either.

    def _attr_range_windows(self):
        """(start, count) window into attributeDataRange for every image,
        or None when this metadata cannot supply them. Per instance: every
        index here is binary-local (a shared map would hand a second
        fixture the first binary's rows)."""
        key = '_attr_window_cache'
        if key in self.__dict__:
            return self.__dict__[key]
        res = None
        try:
            h = self.meta.hdr
            md = self.meta
            if md.version >= 29 and 'attributeDataRangeOffset' in h \
                    and 'imagesOffset' in h:
                d = md.d
                rs = h['attributeDataRangeSize']
                n = h.get('attributeDataRangeCount') or rs // 8
                io = h['imagesOffset']
                cnt = h.get('imagesCount') or h['imagesSize'] // 40
                stride = h['imagesSize'] // cnt if cnt else 0
                if cnt <= 0 or stride < 8:
                    raise ValueError('unreadable image table')
                ro = h['attributeDataRangeOffset']
                toks = [u32(d, ro + i * 8) for i in range(n)]
                dstarts = [i32(d, ro + i * 8 + 4) for i in range(n)]
                windows = []
                prev_end = 0
                for i in range(cnt):
                    b = io + i * stride
                    st = i32(d, b + stride - 8)
                    ct = u32(d, b + stride - 4)
                    if st != prev_end or ct < 0 or st + ct > n:
                        raise ValueError('image attribute windows not contiguous')
                    mine = toks[st:st + ct]
                    if any(b2 < a2 for a2, b2 in zip(mine, mine[1:])):
                        raise ValueError('image attribute window not token-ordered')
                    for k in range(ct):
                        if not 0 <= dstarts[st + k] < h['attributeDataSize']:
                            raise ValueError('attribute row out of the blob')
                    windows.append((st, ct))
                    prev_end = st + ct
                res = tuple(windows)
        except Exception:
            res = None
        self.__dict__[key] = res
        return res

    def _attr_token_rows(self, image):
        """token -> tuple of blob starts for ONE image's own window."""
        cache = self.__dict__.setdefault('_attr_rows_cache', {})
        if image in cache:
            return cache[image]
        rows = None
        windows = self._attr_range_windows()
        if windows is not None and 0 <= image < len(windows):
            start, count = windows[image]
            d = self.meta.d
            ro = self.meta.hdr['attributeDataRangeOffset']
            acc = {}
            for k in range(count):
                tok = u32(d, ro + (start + k) * 8)
                st = i32(d, ro + (start + k) * 8 + 4)
                acc.setdefault(tok, []).append(st)
            rows = {k: tuple(v) for k, v in acc.items()}
        cache[image] = rows
        return rows

    def custom_attr_ctors(self, token, image=-1):
        """Constructor MethodDef indices of one token's custom attributes
        inside one image's window.

        Returns a frozenset (possibly empty: that token owns no row there)
        or None when the image / token / rows cannot be decided.
        """
        if image is None or image < 0:
            return None
        cache = self.__dict__.setdefault('_attr_ctor_cache', {})
        key = (image, token)
        if key in cache:
            return cache[key]
        rows = self._attr_token_rows(image)
        out = None
        if rows is not None:
            h = self.meta.hdr
            d = self.meta.d
            dao = h['attributeDataOffset']
            dend = dao + h['attributeDataSize']
            acc = set()
            failed = False
            for st in rows.get(token, ()):
                try:
                    cnt, w = read_compressed_uint(d, dao + st)
                    # 28 is the largest real count on the fixtures; a value
                    # this large means the header is not where we think.
                    if cnt > 256:
                        raise ValueError('implausible attribute count')
                    for k in range(cnt):
                        o = dao + st + w + 4 * k
                        if o + 4 > dend:
                            raise ValueError('constructor row past the blob')
                        c = i32(d, o)
                        if not 0 <= c < len(self.meta.methods):
                            raise ValueError('constructor row out of range')
                        acc.add(c)
                except Exception:
                    failed = True
                    break
            if not failed:
                out = frozenset(acc)
        cache[key] = out
        return out

    def _attr_full_name(self, ctor_index):
        """`Namespace.Name` of the TypeDef that declares an attribute
        constructor, or '' when that row is unreadable."""
        cache = self.__dict__.setdefault('_attr_name_cache', {})
        nm = cache.get(ctor_index)
        if nm is None:
            nm = ''
            try:
                m = self.meta.methods[ctor_index]
                if m.name == '.ctor' and 0 <= m.declaring < len(self.meta.typedefs):
                    td = self.meta.typedefs[m.declaring]
                    nm = ('%s.%s' % (td.namespace, td.name)) if td.namespace else td.name
            except Exception:
                nm = ''
            cache[ctor_index] = nm
        return nm

    def has_custom_attr(self, token, full_name, image=-1):
        """True / False / None (undecidable) for one attribute type name.

        False means "the window was readable and this attribute is not
        among the token's rows there"; None means "do not decide". Callers
        must treat None exactly like False (no output change).
        """
        ctors = self.custom_attr_ctors(token, image)
        if ctors is None:
            return None
        for c in ctors:
            if self._attr_full_name(c) == full_name:
                return True
        return False
