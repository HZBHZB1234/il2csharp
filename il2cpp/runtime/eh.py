from il2cpp.prelude import *  # noqa: F401,F403
from il2cpp.common import frozen_array
from il2cpp import native_scan


class _RangeTable:
    """`(start, end)` pairs over two packed arrays.

    `.pdata` holds 2.8 M records on limbus; a list of tuples is 67 MB of
    containers for 45 MB of data. This keeps the sequence shape every caller
    uses (`len`, iteration, `table[i] -> (start, end)`) over two `array('Q')`s
    (or the numpy arrays the vectorised parse produces), and nothing else.
    """

    __slots__ = ('starts', 'ends')

    def __init__(self, starts, ends):
        self.starts = starts
        self.ends = ends

    def __len__(self):
        return len(self.starts)

    def __getitem__(self, i):
        return (self.starts[i], self.ends[i])

    def __iter__(self):
        return zip(self.starts, self.ends)


class _EhMixin:
    def load_function_bounds(self):
        self.func_starts = set()
        self.func_next = {}
        b = self.bin
        pd = next((s for s in b.sections if s.name == '.pdata'), None)
        if pd:
            o, n = pd.offset, pd.size // 12
            packed = native_scan.pdata_ranges(b.d, o, n, b.image_base)
            if packed is not None:
                # `FrozenArray('Q')`, not the raw numpy arrays: `function_extent`
                # is on the hot path (every call target) and bisect/indexing then
                # hands back plain ints instead of numpy scalars, while the
                # footprint stays 2 x 8 bytes per record. Frozen because the
                # entry-recovery arena shares immutable loader tables instead of
                # copying 22 MB of records per attempt.
                starts = frozen_array('Q', packed[0])
                ends = frozen_array('Q', packed[1])
                self.func_ranges = _RangeTable(starts, ends)
                self._starts = starts
                import bisect
                self._bisect = bisect
                return
            ranges = []
            for i in range(n):
                s_rva, e_rva, _ = struct.unpack_from('<IIH', b.d, o + i * 12)
                if s_rva and e_rva > s_rva:
                    ranges.append((b.image_base + s_rva, b.image_base + e_rva))
            ranges.sort()
            self.func_ranges = _RangeTable(
                frozen_array('Q', (r[0] for r in ranges)),
                frozen_array('Q', (r[1] for r in ranges)))
            import bisect
            self._starts = self.func_ranges.starts
            self._bisect = bisect
        else:
            self.func_ranges = _RangeTable(frozen_array('Q'), frozen_array('Q'))
            self._starts = self.func_ranges.starts

    def function_extent(self, va) -> Tuple[int, int]:
        """best-effort (start,end) of the function containing va."""
        if not self._starts:
            return va, va + 0x1000
        bi = self._bisect.bisect_right(self._starts, va) - 1
        if bi >= 0:
            s, e = self.func_ranges[bi]
            if s <= va < e:
                return s, e
        return va, va + 0x1000

    def next_function_start(self, va) -> Optional[int]:
        if not self._starts:
            return None
        bi = self._bisect.bisect_right(self._starts, va)
        return self._starts[bi] if bi < len(self._starts) else None

    # ---------------- Windows x64 __CxxFrameHandler4 region recovery -----
    # The compressed FuncInfo4 blob uses a "back-shift" primitive everywhere:
    # a nibble at the cursor says how far back the value's bits live, and the
    # value is the preceding u32 right-shifted. The two 16-entry tables
    # (back-distance / shift) sit adjacent in .rdata and are located by
    # signature so other CRT builds can shift them.
    EH_TBL1 = (-1, -2, -1, -3, -1, -2, -1, -4, -1, -2, -1, -3, -1, -2, -1, -5)
    EH_TBL2 = (25, 18, 25, 11, 25, 18, 25, 4, 25, 18, 25, 11, 25, 18, 25, 0)

    def _eh4_init(self):
        if getattr(self, '_eh4_state', None) is not None:
            return self._eh4_state
        self._eh4_state = False
        b = self.bin
        pd = next((s for s in b.sections if s.name == '.pdata'), None)
        if pd is None:
            return False
        sig = bytes(self.EH_TBL2)
        best = None
        for sec in b.sections:
            if sec.is_bss or sec.rawsize < 64:
                continue
            data = b.read(sec.addr, sec.rawsize)
            i = data.find(sig)
            if i >= 0:
                j = data.find(sig, i + 1)
                best = (sec, i, j)
                if j >= 0:
                    break
        if best is None:
            return False
        sec, i, j = best
        if j >= 0:
            for k in (i, j):
                if b.read(sec.addr + k - 16, 16) == bytes(x & 0xFF for x in self.EH_TBL1):
                    i = k
                    break
        elif b.read(sec.addr + i - 16, 16) != bytes(x & 0xFF for x in self.EH_TBL1):
            return False
        self._eh4_t2 = sec.addr + i
        raw = b.read(pd.addr, pd.size)
        entries = []
        from collections import Counter
        hcnt = Counter()
        for k in range(pd.size // 12):
            bg, en, un = struct.unpack_from('<III', raw, k * 12)
            entries.append((bg, en, un))
        self._eh4_entries = entries
        self._eh4_begins = [e[0] for e in entries]
        for bg, en, un in entries:
            uo = b.va2off(b.image_base + un)
            if uo is None:
                continue
            flags = (b.d[uo] >> 3) & 7
            if flags & 3:
                cnt = b.d[uo + 2]
                hoff = uo + 4 + ((2 * cnt + 3) // 4) * 4
                hva = struct.unpack_from('<I', b.d, hoff)[0]
                hcnt[hva] += 1
        self._eh4_handler = hcnt.most_common(1)[0][0] if hcnt else None
        self._eh4_cache = {}
        self._eh4_state = True
        return True

    def _eh4_nib(self, rva):
        """Back-shift decode at rva -> (value, cursor_after)."""
        b = self.bin
        o = b.va2off(b.image_base + rva)
        n = b.d[o] & 0xF
        back = -self.EH_TBL1[n]
        v = struct.unpack_from('<I', b.d, b.va2off(b.image_base + rva + back - 4))[0] \
            >> self.EH_TBL2[n]
        return v, rva + back

    def eh_regions(self, va):
        """Try/catch structure for the function containing va (PE x64,
        __CxxFrameHandler4 compressed tables). None when absent:
        {'pads': [in-parent continuation VAs], 'ntry': n, 'nhandlers': n,
        'handlers': [decoded catch entries], 'try_handlers': [[entries], ...]}.
        A pad is NOT the catch funclet entry. Handler metadata alone does not
        establish the exception type or the funclet's parent-frame writes."""
        if not self._eh4_init() or self._eh4_handler is None:
            return None
        b = self.bin
        ib = b.image_base
        rva = va - ib
        cached = self._eh4_cache.get(rva, 0)
        if cached != 0:
            return cached
        try:
            out = self._eh4_parse(rva)
        except Exception:
            out = None
        self._eh4_cache[rva] = out
        return out

    def _eh4_handlers(self, harr, function_rva):
        """Decode HandlerMap4, keeping catch entry and continuations distinct.

        Layout follows MSVC ehdata4_export.h / HandlerMap4::DecompHandler:
        optional compressed adjectives, signed type RVA, compressed catch
        object displacement; then an unconditional signed handler RVA.
        Each continuation is independently function-relative, unless bit 3
        selects signed fixed-width RVAs. Nothing here models handler effects.
        Unsupported layouts decline through eh_regions, never shift the next
        entry by guessing a field width.
        """
        b = self.bin
        ib = b.image_base
        nh, hc = self._eh4_nib(harr)
        if nh > 32:
            raise ValueError('EH4 handler map exceeds supported bound')
        handlers = []
        for _ in range(nh):
            flags = b.d[b.va2off(ib + hc)]
            hc += 1
            count = (flags >> 4) & 3
            if flags & 0xC0 or count == 3:
                raise ValueError('unsupported EH4 handler header')
            adjectives = 0
            type_rva = 0
            catch_object_offset = None
            if flags & 1:
                adjectives, hc = self._eh4_nib(hc)
            if flags & 2:
                type_rva = struct.unpack_from('<i', b.d, b.va2off(ib + hc))[0]
                hc += 4
            if flags & 4:
                catch_object_offset, hc = self._eh4_nib(hc)
            handler_rva = struct.unpack_from('<i', b.d, b.va2off(ib + hc))[0]
            hc += 4
            continuations = []
            for _ in range(count):
                if flags & 8:
                    target = struct.unpack_from('<i', b.d, b.va2off(ib + hc))[0]
                    hc += 4
                else:
                    delta, hc = self._eh4_nib(hc)
                    target = function_rva + delta
                continuations.append(ib + target)
            handlers.append({
                'flags': flags, 'adjectives': adjectives,
                'type_descriptor': ib + type_rva if type_rva else None,
                'catch_object_offset': catch_object_offset,
                'handler': ib + handler_rva, 'continuations': continuations,
            })
        return handlers

    def _eh4_parse(self, rva):
        b = self.bin
        ib = b.image_base
        bi = self._bisect.bisect_right(self._eh4_begins, rva) - 1
        if bi < 0:
            return None
        bg, en, un = self._eh4_entries[bi]
        if not (bg <= rva < en):
            return None
        uo = b.va2off(ib + un)
        flags = (b.d[uo] >> 3) & 7
        if not flags & 3:
            return None
        cnt = b.d[uo + 2]
        hoff = uo + 4 + ((2 * cnt + 3) // 4) * 4
        hva = struct.unpack_from('<I', b.d, hoff)[0]
        if hva != self._eh4_handler:
            return None
        fi = struct.unpack_from('<I', b.d, hoff + 4)[0]
        fo = b.va2off(ib + fi)
        hdr = b.d[fo]
        # FuncInfoHeader bits (ehdata4_export.h, read straight from the local
        # MSVC install -- VC/Tools/MSVC/*/include/ehdata4_export.h): 0x1
        # isCatch, 0x2 isSeparated, 0x4 BBT, 0x8 UnwindMap, 0x10 TryBlockMap,
        # 0x20 EHs, 0x40 NoExcept. Fields present, in order: bbtFlags (nibble,
        # BBT), dispUnwindMap (u32, UnwindMap), dispTryBlockMap (u32,
        # TryBlockMap), dispIPtoStateMap (u32, UNCONDITIONAL -- no header bit
        # gates it -- unless isSeparated, the PGO/BBT segment-table case,
        # which this build never sets and we don't decode), dispFrame
        # (nibble, isCatch). The old code folded UnwindMap and TryBlockMap
        # into one "trymap" slot by re-reading the same variable, which
        # happened to land correctly whenever TryBlockMap was set but
        # returned a function with UnwindMap-but-no-TryBlockMap as if it had
        # a try (reading dispUnwindMap's RVA as a try-block-map) -- 0
        # occurrences on this binary (validated: work/eh4_ipstate_probe.py),
        # but the explicit header check below closes that case for good.
        c2 = fi + 1
        if hdr & 4:
            _, c2 = self._eh4_nib(c2)          # bbtFlags
        if hdr & 8:
            c2 += 4                            # dispUnwindMap (unused)
        if not (hdr & 0x10):
            return None                        # no TryBlockMap -> no try here
        trymap = struct.unpack_from('<I', b.d, b.va2off(ib + c2))[0]
        c2 += 4
        if not trymap:
            return None
        ipmap = None
        if not (hdr & 2):                      # non-separated: field follows directly
            ipdisp = struct.unpack_from('<I', b.d, b.va2off(ib + c2))[0]
            if ipdisp:
                ipmap = ipdisp
        tc = trymap
        ntry, tc = self._eh4_nib(tc)
        pads = []
        nhandlers = 0
        handlers = []
        try_handlers = []
        trys = []
        try_pads = []                          # pads[i] belongs to trys[i]
        for _ in range(min(ntry, 32)):
            tlow, tc = self._eh4_nib(tc)       # tryLow  (EH state)
            thigh, tc = self._eh4_nib(tc)      # tryHigh (EH state)
            chigh, tc = self._eh4_nib(tc)      # catchHigh
            trys.append((tlow, thigh, chigh))
            tpads = []
            try_pads.append(tpads)
            thandlers = []
            try_handlers.append(thandlers)
            harr = struct.unpack_from('<I', b.d, b.va2off(ib + tc))[0]
            tc += 4
            if not harr:
                continue
            thandlers.extend(self._eh4_handlers(harr, bg))
            handlers.extend(thandlers)
            for handler in thandlers:
                continuations = handler['continuations']
                # Preserve the existing single-continuation wiring boundary.
                # TWO requires proving which return index the funclet selects;
                # NONE requires lifting its returned address. Neither is a pad
                # merely because it occurs in a handler map.
                if len(continuations) == 1:
                    pad = continuations[0]
                    if ib + bg <= pad < ib + en:
                        pads.append(pad)
                        tpads.append(pad)
                        nhandlers += 1
        if not pads:
            return None
        states = self._eh4_ipstates(ib, bg, ipmap) if ipmap else None
        try_ranges = self._eh4_try_ranges(states, trys) if states else None
        regions = self._eh4_regions(trys, try_pads, try_ranges) if try_ranges else None
        return {'pads': pads, 'ntry': ntry, 'nhandlers': nhandlers,
                'trys': trys, 'states': states, 'try_ranges': try_ranges,
                'regions': regions, 'try_pads': try_pads,
                'handlers': handlers, 'try_handlers': try_handlers}

    @staticmethod
    def _eh4_regions(trys, try_pads, try_ranges):
        """One dict per TryBlockMapEntry4, nesting-ordered outermost-first
        (a wider [tryLow,tryHigh] state range is never nested inside a
        narrower one, so sorting by range width descending is exactly
        outer-to-inner).

        Exact-region wiring needs a try resolved to a contiguous protected
        range. A single contiguous span is ideal; a multi-span try (the
        state re-enters its own range at disjoint IPs -- see try_ranges
        docstring) is bridged [first-span.start, last-span.end) ONLY when
        no SIBLING try's span overlaps the bridged range -- bridging an
        interleaved pair is unsound (one open/close pair wide enough to
        swallow the sibling's entire span, rendering it twice; that was
        tried and reverted in batch 11). The gap itself (the spans' own
        unprotected stretch -- e.g. the compiler leaving a call out of the
        protected range) over-renders inside the try braces, which is
        valid C# and honest enough; a try that can't be bridged safely is
        dropped here and `_seh_prepare` falls back to the structural scan
        for it.

        `start`/`end` are the bridged range (used verbatim in the common
        case); `end1` is the FIRST span's exclusive end, which a `finally`
        region uses instead: the extra spans of a finally-shaped try are
        the funclet-dedup tail (the compiled finally re-protects its own
        exit path, which usually sits far from the try inside foreign
        code), and pulling the close across to the last span lands the
        `} finally` after unrelated statements -- the try-follower scan's
        multi-span finally sites."""
        out = []
        n = len(trys)
        for i in range(n):
            (tlow, thigh, chigh), pads = trys[i], try_pads[i]
            if not pads:
                continue
            spans = try_ranges[i][3]
            if not spans:
                continue
            start, end1 = spans[0]
            end = end1
            if len(spans) > 1:
                start, end = spans[0][0], spans[-1][1]
                interleaved = False
                for j in range(n):
                    if j == i:
                        continue
                    for s2, e2 in try_ranges[j][3]:
                        if s2 < end and e2 > start:
                            interleaved = True
                            break
                    if interleaved:
                        break
                if interleaved:
                    continue
            out.append({'tlow': tlow, 'thigh': thigh, 'chigh': chigh,
                         'pads': pads, 'start': start, 'end': end,
                         'end1': end1, 'spans': spans})
        out.sort(key=lambda r: (r['thigh'] - r['tlow']), reverse=True)
        return out

    def _eh4_ipstates(self, ib, bg, ipmap_rva):
        """Decode IPtoStateMap4 at dispIPtoStateMap (image-relative) into a
        sorted list of (va, state) transition points, VA to match `pads`
        (block lookups key on absolute VA) -- ehdata4_export.h: NumEntries
        (nibble), then NumEntries * (Ip delta (nibble, cumulative and
        function-relative), State (nibble, encoded as State+1))."""
        c = ipmap_rva
        n, c = self._eh4_nib(c)
        out = []
        prev = 0
        for _ in range(min(n, 20000)):
            d, c = self._eh4_nib(c)
            prev += d
            st1, c = self._eh4_nib(c)
            out.append((ib + bg + prev, st1 - 1))
        return out

    @staticmethod
    def _eh4_try_ranges(states, trys):
        """[(tryLow, tryHigh, catchHigh, [(start_va, end_va), ...]), ...]
        -- the exact instruction ranges where the current EH state falls in
        [tryLow, tryHigh], derived from the IP-to-state transition points.
        Usually one contiguous range per try; more than one only if the
        compiler re-enters the try's state range at a later IP. A span still
        open at the last transition point closes there (untaken in
        practice: every sampled function's last transition is state -1)."""
        out = []
        for tlow, thigh, chigh in trys:
            spans = []
            span_start = None
            for ip, st in states:
                active = tlow <= st <= thigh
                if active and span_start is None:
                    span_start = ip
                elif not active and span_start is not None:
                    spans.append((span_start, ip))
                    span_start = None
            if span_start is not None:
                spans.append((span_start, states[-1][0]))
            out.append((tlow, thigh, chigh, spans))
        return out


