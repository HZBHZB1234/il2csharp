from il2cpp.prelude import *  # noqa: F401,F403
from array import array
from il2cpp import native_scan
from il2cpp.common import i32, u32
from il2cpp.mmapfile import read_input

# Row objects are ~950 k of them, and a plain dataclass instance carries a
# `__dict__` (176-288 bytes each): measured, that is 300+ MB of the loader's
# ~860 MB private commit. `slots=True` is a 3.10+ keyword, so 3.9 keeps the
# dict form -- this is a footprint optimisation, never a semantic one.
_ROW_KW = {'slots': True} if sys.version_info >= (3, 10) else {}

HEADER_TABLES = [
    # (name, struct_size or None)
    ('stringLiteral', 8), ('stringLiteralData', 1), ('string', 1),
    ('events', 24), ('properties', 20), ('methods', 32),
    ('parameterDefaultValues', 12), ('fieldDefaultValues', 12),
    ('fieldAndParameterDefaultValueData', 1), ('fieldMarshaledSizes', 8),
    ('parameters', 12), ('fields', 12), ('genericParameters', 12),
    ('genericParameterConstraints', 4),
    ('genericContainers', 16), ('nestedTypes', 4), ('interfaces', 4),
    ('vtableMethods', 4), ('interfaceOffsets', 8),
    ('typeDefinitions', None),  # version dependent
    ('images', 40), ('assemblies', None),
    ('fieldRefs', 8), ('referencedAssemblies', 4),
    ('attributeData', 1), ('attributeDataRange', 8),
    ('unresolvedVirtualCallParameterTypes', 4),
    ('unresolvedVirtualCallParameterRanges', 8),
    ('windowsRuntimeTypeNames', 8), ('windowsRuntimeStrings', 1),
    ('exportedTypeDefinitions', 4),
]
# tables present per metadata version (all >= 27.2 for our targets)
V_TABLES_MIN = {
    'genericParameterConstraints': 0,
    'fieldRefs': 19, 'referencedAssemblies': 20,
    'unresolvedVirtualCallParameterTypes': 22,
    'unresolvedVirtualCallParameterRanges': 22,
    'windowsRuntimeTypeNames': 23, 'windowsRuntimeStrings': 27,
    'exportedTypeDefinitions': 24,
    'attributeData': 29, 'attributeDataRange': 29,
}


@dataclass
class TypeDef:
    index: int
    name: str
    namespace: str
    byval: int
    declaring: int
    parent: int
    element: int
    generic_container: int
    flags: int
    field_start: int
    method_start: int
    event_start: int
    property_start: int
    nested_start: int
    interfaces_start: int
    vtable_start: int
    iface_offsets_start: int
    method_count: int
    property_count: int
    field_count: int
    event_count: int
    nested_count: int
    vtable_count: int
    interfaces_count: int
    iface_offsets_count: int
    bitfield: int
    token: int

    @property
    def is_valuetype(self): return bool(self.bitfield & 1)
    @property
    def is_enum(self): return bool(self.bitfield & 2)
    @property
    def has_cctor(self): return bool(self.bitfield & 8)


@dataclass
class MethodDef:
    index: int
    name: str
    declaring: int
    return_type: int
    parameter_start: int
    generic_container: int
    token: int
    flags: int
    iflags: int
    slot: int
    param_count: int
    image: int = -1
    addr: int = 0

    @property
    def is_static(self): return bool(self.flags & 0x10)
    @property
    def rid(self): return self.token & 0xFFFFFF


@dataclass
class FieldDef:
    name: str
    type: int
    token: int


@dataclass
class ParamDef:
    name: str
    token: int
    type: int


@dataclass
class ImageDef:
    name: str
    assembly_index: int
    type_start: int
    type_count: int
    entry_point: int
    token: int


class Metadata:
    def __init__(self, path: str):
        self.path = path
        # Large inputs are mapped read-only instead of copied into the heap;
        # `self.d` stays a bytes-like sequence for every reader below.
        self.d = read_input(path)
        self.version = i32(self.d, 4)
        if u32(self.d, 0) != 0xFAB11BAF:
            raise ValueError('not a global-metadata.dat file: %s' % path)
        if not (24 <= self.version <= 39):
            raise ValueError('unsupported metadata version %d' % self.version)
        self.v31 = self.version >= 31
        self.v35 = self.version >= 35
        self.v38 = self.version >= 38
        self._parse_header()
        self._parse_tables()

    # -- header -------------------------------------------------------------
    def _parse_header(self):
        d = self.d
        self.hdr = {}
        self.hdr['sanity'] = u32(d, 0)
        self.hdr['version'] = i32(d, 4)
        off = 8
        for name, _ in HEADER_TABLES:
            lo = V_TABLES_MIN.get(name, 0)
            if self.version < lo:
                continue
            self.hdr[name + 'Offset'] = i32(d, off)
            self.hdr[name + 'Size'] = i32(d, off + 4)
            if self.v38:
                self.hdr[name + 'Count'] = i32(d, off + 8)
                off += 12
            else:
                off += 8
        self.header_ints = off // 4

    def toff(self, table): return self.hdr[table + 'Offset']
    def tsize(self, table): return self.hdr[table + 'Size']

    @staticmethod
    def _vw(count: int) -> int:
        if count <= 0xFF:
            return 1
        if count <= 0xFFFF:
            return 2
        return 4

    def _read_vw(self, off: int, width: int) -> int:
        if width == 1:
            v = self.d[off]
            return -1 if v == 0xFF else v
        if width == 2:
            v = struct.unpack_from('<H', self.d, off)[0]
            return -1 if v == 0xFFFF else v
        return i32(self.d, off)

    # -- tables ---------------------------------------------------------------
    def _parse_tables(self):
        d, h = self.d, self.hdr
        self.string_off = h['stringOffset']
        self.string_size = h['stringSize']
        # A private bytes copy of just the string table. `self.d` may be an
        # mmap, and `mmap.find` is ~30x slower than `bytes.find` here: 355 k
        # lookups cost 11.1 s of the load against a few MB of copy, which the
        # profiler showed plainly (tools/perf/load_profile.py --profile).
        self._strings = bytes(d[self.string_off:self.string_off + self.string_size])
        self._str_cache: Dict[int, str] = {}

        # v38+ variable-width index sizes. The widths are derived from the
        # table counts, exactly like the runtime's metadata reader.
        if self.v38:
            self.td_w = self._vw(h['typeDefinitionsCount'])
            self.gc_w = self._vw(h['genericContainersCount'])
            self.param_w = self._vw(h['parametersCount'])
            pc = h['parametersCount']
            self.type_w = (h['parametersSize'] // pc - 8) if pc else 4
            if self.type_w not in (1, 2, 4):
                self.type_w = 4

        # string literals: v35+ drops the per-row length and stores the
        # sorted string pool as a boundary array (count = strings + 1).
        so, sc = h['stringLiteralOffset'], h['stringLiteralSize']
        if self.v35:
            n = h.get('stringLiteralCount', sc // 4)
            bounds = [u32(d, so + i * 4) for i in range(n)]
            self.string_literals: List[Tuple[int, int]] = [
                (bounds[i + 1] - bounds[i], bounds[i])
                for i in range(max(0, n - 1))]
        else:
            self.string_literals: List[Tuple[int, int]] = [
                (u32(d, so + i * 8), u32(d, so + i * 8 + 4)) for i in range(sc // 8)]

        # images
        io, ic = h['imagesOffset'], h['imagesSize']
        self.images: List[ImageDef] = []
        if self.v38:
            for i in range(h['imagesCount']):
                b = io + i * 36
                p = b + 8
                type_start = self._read_vw(p, self.td_w); p += self.td_w
                type_count = u32(d, p); p += 4
                p += self.td_w + 4          # exportedTypeStart/Count
                entry_point = i32(d, p); p += 4
                token = u32(d, p)
                self.images.append(ImageDef(
                    self.getstr(u32(d, b)), i32(d, b + 4), type_start,
                    type_count, entry_point, token))
        else:
            for i in range(ic // 40):
                b = io + i * 40
                self.images.append(ImageDef(
                    self.getstr(u32(d, b)), i32(d, b + 4), i32(d, b + 8),
                    u32(d, b + 12), i32(d, b + 24), u32(d, b + 28)))

        # type definitions: v38+ uses variable-width indices and drops
        # byref/element; v31 row is 88 bytes (84 before 24.2).
        tdo = h['typeDefinitionsOffset']
        self.typedefs: List[TypeDef] = []
        if self.v38:
            n = h['typeDefinitionsCount']
            # The row is packed, so its stride follows the variable
            # widths: 4 name + 4 namespace + 3*type_w (byval, declaring,
            # parent) + gc_w (generic container) + 4 flags + 32 starts +
            # 16 counts + 4 bitfield + 4 token.  Limbus is 82
            # (type_w 4, gc_w 2); a <=255-container file is 81.
            td_stride = 4 + 4 + 3 * self.type_w + self.gc_w + 4 + 32 + 16 + 4 + 4
            for i in range(n):
                b = tdo + i * td_stride
                p = b + 8
                byval = self._read_vw(p, self.type_w); p += self.type_w
                decl = self._read_vw(p, self.type_w); p += self.type_w
                parent = self._read_vw(p, self.type_w); p += self.type_w
                generic = self._read_vw(p, self.gc_w); p += self.gc_w
                flags = u32(d, p); p += 4
                starts = struct.unpack_from('<8i', d, p); p += 32
                counts = struct.unpack_from('<8H', d, p); p += 16
                self.typedefs.append(TypeDef(
                    i, self.getstr(u32(d, b)), self.getstr(u32(d, b + 4)),
                    byval, decl, parent, -1, generic, flags,
                    starts[0], starts[1], starts[2], starts[3], starts[4],
                    starts[5], starts[6], starts[7],
                    counts[0], counts[1], counts[2], counts[3],
                    counts[4], counts[5], counts[6], counts[7],
                    u32(d, p), u32(d, p + 4)))
        else:
            stride = 88 if self.version >= 24.2 else 84
            n = h['typeDefinitionsSize'] // stride
            for i in range(n):
                b = tdo + i * stride
                f = struct.unpack_from('<16i', d, b)
                counts = struct.unpack_from('<8H', d, b + 64)
                self.typedefs.append(TypeDef(
                    i, self.getstr(f[0]), self.getstr(f[1]), f[2], f[3], f[4], f[5],
                    f[6], u32(d, b + 28), f[8], f[9], f[10], f[11], f[12], f[13],
                    f[14], f[15], counts[0], counts[1], counts[2], counts[3],
                    counts[4], counts[5], counts[6], counts[7],
                    u32(d, b + 80), u32(d, b + 84)))

        # methods: v31 adds returnParameterToken; v38+ uses variable-width
        # declaring/return/parameter indices, so the row is PACKED and its
        # stride follows the widths -- never a fixed 32. Limbus (type_w 4,
        # gc_w 2) happens to land on 32; a file with narrower indices (a
        # 6000.x build whose parametersSize/parametersCount implies type_w 2)
        # is 30, and a hard 32 then shifts every row by 2 bytes: names
        # fragment ('arSpacing', 'cted') and rid becomes garbage, which
        # silently starves the method-address map (survivors-roguelike-kit
        # resolved 11,427/94,205 = 12% before this fix).
        mo, mc = h['methodsOffset'], h['methodsSize']
        self.methods: List[MethodDef] = []
        if self.v38:
            nm = h['methodsCount']
            m_stride = 4 + self.td_w + self.type_w + 4 + self.param_w + self.gc_w + 4 + 8
            for i in range(nm):
                b = mo + i * m_stride
                p = b + 4
                decl = self._read_vw(p, self.td_w); p += self.td_w
                rtok = self._read_vw(p, self.type_w); p += self.type_w
                rptok = i32(d, p); p += 4
                pstart = self._read_vw(p, self.param_w); p += self.param_w
                gci = self._read_vw(p, self.gc_w); p += self.gc_w
                token = u32(d, p); p += 4
                tail = struct.unpack_from('<4H', d, p)
                self.methods.append(MethodDef(
                    i, self.getstr(u32(d, b)), decl, rtok, pstart, gci,
                    token, tail[0], tail[1], tail[2], tail[3]))
        else:
            mstride = 36 if self.v31 else 32
            nm = mc // mstride
            for i in range(nm):
                b = mo + i * mstride
                if self.v31:
                    nameI, decl, rtok, _rp, pstart, gci, token = struct.unpack_from('<7i', d, b)
                    tail = struct.unpack_from('<4H', d, b + 28)
                else:
                    nameI, decl, rtok, pstart, gci, token = struct.unpack_from('<6i', d, b)
                    tail = struct.unpack_from('<4H', d, b + 24)
                self.methods.append(MethodDef(
                    i, self.getstr(nameI), decl, rtok, pstart, gci,
                    u32(d, b + 24 if self.v31 else b + 20), tail[0], tail[1], tail[2], tail[3]))

        # parameters / fields / properties / events
        #
        # Every v38+ row that carries a type index packs it at `type_w`, so
        # the stride is NOT a constant: Limbus (type_w 4) has 12-byte
        # parameter/field/default rows and 24-byte event rows, while a
        # narrower v39 file (type_w 2) has 10 and 22. Reading the fixed
        # width on the narrow file truncates each table AND shifts every
        # row after the first, which surfaced as an IndexError deep in a
        # lift (survivors-roguelike-kit). The same rule applies to
        # parameterDefaultValues, fieldDefaultValues and fieldMarshaledSizes.
        po, pc = h['parametersOffset'], h['parametersSize']
        if self.v38:
            p_stride = 4 + 4 + self.type_w
            self.params: List[ParamDef] = [
                ParamDef(self.getstr(u32(d, po + i * p_stride)),
                         u32(d, po + i * p_stride + 4),
                         self._read_vw(po + i * p_stride + 8, self.type_w))
                for i in range(h['parametersCount'])]
        else:
            self.params: List[ParamDef] = [
                ParamDef(self.getstr(u32(d, po + i * 12)), u32(d, po + i * 12 + 4), i32(d, po + i * 12 + 8))
                for i in range(pc // 12)]
        fo, fc = h['fieldsOffset'], h['fieldsSize']
        # v38+ packs the field row as 4 (name) + type_w (type index) + 4
        # (token), so it is 10 with 2-byte type indices and 12 with 4-byte
        # ones. Limbus (type_w 4) is 12; a narrower v39 file is 10, and a
        # hard 12 read then truncates the table (survivors-roguelike-kit
        # parsed 38,765 of 46,518 fields, and the missing tail raised
        # IndexError in source_field_name during a lift).
        if self.v38:
            f_stride = 4 + self.type_w + 4
            self.fields: List[FieldDef] = [
                FieldDef(self.getstr(u32(d, fo + i * f_stride)),
                         self._read_vw(fo + i * f_stride + 4, self.type_w),
                         u32(d, fo + i * f_stride + 4 + self.type_w))
                for i in range(h['fieldsCount'])]
        else:
            self.fields: List[FieldDef] = [
                FieldDef(self.getstr(u32(d, fo + i * 12)), i32(d, fo + i * 12 + 4), u32(d, fo + i * 12 + 8))
                for i in range(fc // 12)]
        pro, prc = h['propertiesOffset'], h['propertiesSize']
        self.properties = [struct.unpack_from('<5i', d, pro + i * 20) for i in range(prc // 20)]
        eo, ec = h['eventsOffset'], h['eventsSize']
        if self.v38:
            # 4 name + type_w type + 4 add + 4 remove + 4 raise + 4 token
            e_stride = 4 + self.type_w + 16
            self.events = [(u32(d, eo + i * e_stride),
                            self._read_vw(eo + i * e_stride + 4, self.type_w),
                            i32(d, eo + i * e_stride + 4 + self.type_w),
                            i32(d, eo + i * e_stride + 8 + self.type_w),
                            i32(d, eo + i * e_stride + 12 + self.type_w),
                            u32(d, eo + i * e_stride + 16 + self.type_w))
                           for i in range(h['eventsCount'])]
        else:
            self.events = [struct.unpack_from('<6i', d, eo + i * 24) for i in range(ec // 24)]

        # generic containers / parameters
        gco, gcc = h['genericContainersOffset'], h['genericContainersSize']
        self.generic_containers = [struct.unpack_from('<4i', d, gco + i * 16) for i in range(gcc // 16)]
        gpo, gpc = h['genericParametersOffset'], h['genericParametersSize']
        self.generic_parameters = []
        if self.v38:
            for i in range(h['genericParametersCount']):
                b = gpo + i * 14
                owner = self._read_vw(b, self.gc_w)
                name = self.getstr(u32(d, b + self.gc_w))
                cs, cc, num, flags = struct.unpack_from('<hhHH', d, b + self.gc_w + 4)
                self.generic_parameters.append((owner, name, cs, cc, num, flags))
        else:
            gp_stride = 16 if self.version >= 24.2 else 12
            for i in range(gpc // gp_stride):
                b = gpo + i * gp_stride
                owner = i32(d, b)
                name = self.getstr(u32(d, b + 4))
                if gp_stride == 16:
                    cs, cc, num, flags = struct.unpack_from('<hhHH', d, b + 8)
                else:
                    cs, cc, num, flags = struct.unpack_from('<iiHH', d, b + 8)
                self.generic_parameters.append((owner, name, cs, cc, num, flags))

        # misc index tables
        nto, ntc = h['nestedTypesOffset'], h['nestedTypesSize']
        self.nested_types = [i32(d, nto + i * 4) for i in range(ntc // 4)]
        # v38+ packs the interface table's TypeDef index at `type_w`, like
        # every other type-index row. Limbus (type_w 4) is 4 bytes/row;
        # survivors-roguelike-kit (type_w 2) is 2. The fixed 4-byte read
        # halved the table (3,909 -> 1,954), so every type whose interface
        # range sat in the lost tail raised IndexError while emitting its
        # header (54 type-emit failures).
        ifo, ifc = h['interfacesOffset'], h['interfacesSize']
        if self.v38:
            iw = self.type_w
            self.interfaces = [self._read_vw(ifo + i * iw, iw)
                               for i in range(h.get('interfacesCount',
                                                   ifc // iw))]
        else:
            self.interfaces = [i32(d, ifo + i * 4) for i in range(ifc // 4)]
        # FieldRef rows: the index space of a `ldtoken <field>` metadata
        # usage cell (kind 4). A row names a field RELATIVE to a type:
        # {typeIndex, fieldIndex}; the runtime resolves
        # `fieldDefs[typedef(typeIndex).fieldStart + fieldIndex]`. Treating
        # the usage index as a global field row mis-decoded every RVA
        # handle: Limbus idx 19 read as a URP field instead of
        # <PrivateImplementationDetails>'s 8th slot, so
        # `RuntimeHelpers.InitializeArray` pointers never resolved and the
        # array literals stayed `default`.
        fro, frs = h['fieldRefsOffset'], h['fieldRefsSize']
        fr_stride = (self.type_w + 4) if self.v38 else 8
        self.field_refs = []
        if fro and frs // fr_stride:
            for i in range(frs // fr_stride):
                b = fro + i * fr_stride
                ty = (self._read_vw(b, fr_stride - 4) if self.v38
                      else i32(d, b))
                self.field_refs.append((ty, i32(d, b + fr_stride - 4)))
        vto, vtc = h['vtableMethodsOffset'], h['vtableMethodsSize']
        # 3.26 M u32 slots: a list of boxed ints cost ~117 MB here (26 MB of
        # list pointers + 91 MB of int objects); `array('I')` is 13 MB and
        # indexes identically. One `frombuffer` read beats 3.26 M scalar
        # `unpack_from` calls (measured 4.5 s of `_parse_tables`).
        _vt = native_scan.u32_array(d, vto, vtc // 4)
        if _vt is not None:
            self.vtable_methods = _vt
        else:
            self.vtable_methods = array('I', (
                u32(d, vto + i * 4) for i in range(vtc // 4)))

        # Generic parameter constraints: ONE flat TypeIndex array, ranged by
        # each generic parameter row's (constraintsStart, constraintsCount).
        # A row is a TypeIndex like every other type index, so v38+ packs it
        # at the metadata's own width (Limbus type_w 4 -- byte-identical to
        # the old fixed read; the narrow survivors file 2, where a fixed
        # 4-byte read would consume two rows per entry and misrange every
        # parameter). The header's own v38+ Count field decides the width
        # first, `type_w` second; anything else declines to the v31 layout.
        gco, gcs = (h['genericParameterConstraintsOffset'],
                    h['genericParameterConstraintsSize'])
        _gcc = h.get('genericParameterConstraintsCount')
        _gcw = 4
        if _gcc and gcs // _gcc in (1, 2, 4):
            _gcw = gcs // _gcc
        elif self.v38 and getattr(self, 'type_w', None) in (1, 2, 4):
            _gcw = self.type_w
        if self.v38 and _gcw != 4:
            _n = _gcc if _gcc else gcs // _gcw
            self.gp_constraints = [self._read_vw(gco + i * _gcw, _gcw)
                                   for i in range(_n)]
        else:
            self.gp_constraints = [i32(d, gco + i * 4) for i in range(gcs // 4)]

        # default values
        #
        # Same packed-row rule as parameters/fields: the default row is
        # 4 (field/parameter index) + type_w (type index) + 4 (data index),
        # so 10 on a narrow v39 file and 12 on Limbus. The old fixed 12
        # dropped a fifth of survivors' rows (8,450 of 12,629).
        fdvo, fdvc = h['fieldDefaultValuesOffset'], h['fieldDefaultValuesSize']
        pdvo, pdvc = h['parameterDefaultValuesOffset'], h['parameterDefaultValuesSize']
        if self.v38:
            d_stride = 4 + self.type_w + 4
            self.field_default_values = {
                i32(d, fdvo + i * d_stride):
                    (self._read_vw(fdvo + i * d_stride + 4, self.type_w),
                     i32(d, fdvo + i * d_stride + 4 + self.type_w))
                for i in range(h['fieldDefaultValuesCount'])}
            self.param_default_values = {
                i32(d, pdvo + i * d_stride):
                    (self._read_vw(pdvo + i * d_stride + 4, self.type_w),
                     i32(d, pdvo + i * d_stride + 4 + self.type_w))
                for i in range(h['parameterDefaultValuesCount'])}
        else:
            self.field_default_values = {
                i32(d, fdvo + i * 12): (i32(d, fdvo + i * 12 + 4), i32(d, fdvo + i * 12 + 8))
                for i in range(fdvc // 12)}
            self.param_default_values = {
                i32(d, pdvo + i * 12): (i32(d, pdvo + i * 12 + 4), i32(d, pdvo + i * 12 + 8))
                for i in range(pdvc // 12)}
        self.dv_off = h['fieldAndParameterDefaultValueDataOffset']

        # per-type method/field lookup accelerators
        self.methods_by_type: Dict[int, List[int]] = {}
        for i, m in enumerate(self.methods):
            if m.declaring >= 0:
                self.methods_by_type.setdefault(m.declaring, []).append(i)

    def getstr(self, idx: int) -> str:
        if idx in self._str_cache:
            return self._str_cache[idx]
        if not (0 <= idx < self.string_size):
            return ''
        # the string table's own bytes copy (`self._strings`): a mapping's
        # find() is far slower, and this is the hottest read in the loader
        e = self._strings.find(b'\x00', idx)
        if e < 0:
            raise ValueError('unterminated metadata string at 0x%x' % idx)
        s = self._strings[idx:e].decode('utf-8', 'replace')
        self._str_cache[idx] = s
        return s

    def string_literal(self, idx: int) -> str:
        if not (0 <= idx < len(self.string_literals)):
            return ''
        ln, do = self.string_literals[idx]
        return self.d[self.hdr['stringLiteralDataOffset'] + do:
                      self.hdr['stringLiteralDataOffset'] + do + ln].decode('utf-8', 'replace')

    def method_params(self, m: MethodDef) -> List[ParamDef]:
        return self.params[m.parameter_start:m.parameter_start + m.param_count]

    def type_fields(self, t: TypeDef) -> List[int]:
        return list(range(t.field_start, t.field_start + t.field_count))

    def type_methods(self, t: TypeDef) -> List[int]:
        return list(range(t.method_start, t.method_start + t.method_count))

    def generic_param(self, gi: int):
        """One generic parameter row `(owner, name, cs, cc, num, flags)`.

        `flags` is the CLI GenericParameterAttributes word, so the emitter
        reads variance (1/2) and the special constraints (4 reference
        type, 8 not-nullable value type, 16 default constructor) straight
        from it instead of inferring them from a `System.Object` /
        `System.ValueType` row.
        """
        if not (0 <= gi < len(self.generic_parameters)):
            return None
        return self.generic_parameters[gi]

    def generic_param_constraints(self, gi: int) -> List[int]:
        """Metadata TypeIndex values constrained by generic parameter `gi`."""
        gp = self.generic_param(gi)
        if gp is None:
            return []
        start, count = gp[2], gp[3]
        if count <= 0 or start < 0:
            return []
        return self.gp_constraints[start:start + count]

    def generic_container_params(self, gc: int) -> List[int]:
        """The generic parameter rows a container declares, in order."""
        rows = self.generic_containers
        if not (0 <= gc < len(rows)):
            return []
        row = rows[gc]
        return list(range(row[3], row[3] + row[1]))


# ----------------------------------------------------------------------------
# executable binaries
# ----------------------------------------------------------------------------
