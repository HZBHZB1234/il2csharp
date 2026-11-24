"""Decline-by-default recovery of exact leaf returns through copy constructors.

A scalar-looking field load is not a value of a different struct type. Nor
may an object initializer write private/readonly fields or invent constructor
side effects. Only a native-proved, accessible, single-field copy ctor can
supply the missing managed wrapper here. A separate, strictly reference-typed
leaf rule names an RAX zero as `null`; it never touches the struct recoveries.
"""
from il2cpp.prelude import *  # noqa: F401,F403

from il2cpp.csharp import FA_LITERAL, FA_STATIC, field_attrs
from il2cpp.common import csharp_type_name
from il2cpp.lifter.abi import is_win64_pe
from il2cpp.names import safe_ident
from il2cpp.text import reg_name
from il2cpp.x64 import _reg_size


def _closed_owner(il, index):
    seen = set()
    while 0 <= index < len(il.meta.typedefs) and index not in seen and len(seen) < 16:
        seen.add(index)
        td = il.meta.typedefs[index]
        if td.generic_container != -1:
            return False
        if td.declaring == -1:
            return True
        if not 0 <= td.declaring < len(il.types):
            return False
        outer = il.types[td.declaring]
        if il._type_enum(outer) not in (0x11, 0x12) or outer[1] & (1 << 29):
            return False
        index = outer[0]
    return False


# CLI element types whose managed value is always a reference.  OBJECT (0x1c)
# is included as the CLI's reference root; GENERICINST is still gated on its
# own definition below, so a closed struct instantiation does not sneak in.
_REF_RETURN_TE = frozenset((0x0e, 0x12, 0x14, 0x15, 0x1c, 0x1d))
_REF_CLOSED_LEAF_TE = frozenset((0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
                                 0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d,
                                 0x0e, 0x18, 0x19, 0x1c))


def _closed_null_parts(il, ty, seen=None, depth=0):
    """Structural proof that `ty` can legally receive `null`.

    Byref, pointer, generic-parameter, void, typed-byref and unreadable
    components decline at ANY nesting depth: an array or generic instantiation
    is a reference only when its payload is itself closed and nameable.
    """
    if not isinstance(ty, tuple) or len(ty) != 2 or depth > 12:
        return False
    data, bits = ty
    te = (bits >> 16) & 0xFF
    if (bits >> 29) & 1 or te in (0x00, 0x01, 0x0f, 0x10, 0x13, 0x16, 0x1e):
        return False
    seen = set() if seen is None else seen
    marker = (data, bits)
    if marker in seen:
        return False
    seen = seen | {marker}
    if te in (0x11, 0x12):
        return 0 <= data < len(il.meta.typedefs)
    if te in _REF_CLOSED_LEAF_TE:
        return True
    reader = getattr(il, 'type_from_ptr', None)
    if te == 0x1d:                                   # SZARRAY
        inner = reader(data) if callable(reader) and data else None
        return inner is not None and _closed_null_parts(il, inner, seen, depth + 1)
    if te == 0x14:                                   # ARRAY (Il2CppArrayType)
        off = il.bin.va2off(data)
        if off is None or off + 8 > len(il.bin.d):
            return False
        ep = int.from_bytes(il.bin.d[off:off + 8], 'little')
        inner = reader(ep) if callable(reader) and ep else None
        return inner is not None and _closed_null_parts(il, inner, seen, depth + 1)
    if te == 0x15:                                   # GENERICINST
        args_fn = getattr(il, '_generic_inst_args', None)
        args = args_fn(ty) if callable(args_fn) else None
        if not args:
            return False
        synth = getattr(il, '__dict__', {}).get('_synthetic_insts', {}).get(data)
        if synth is not None:
            base = synth[0]
        else:
            off = il.bin.va2off(data)
            if off is None or off + 8 > len(il.bin.d):
                return False
            bp = int.from_bytes(il.bin.d[off:off + 8], 'little')
            base = reader(bp) if callable(reader) and bp else None
        if not _closed_null_parts(il, base, seen, depth + 1):
            return False
        return all(_closed_null_parts(il, a, seen, depth + 1) for a in args)
    return False


def _generic_def_owners_closed(il, td):
    """A closed instantiation may sit in a generic definition, but not under
    an open generic owner: every ENCLOSING TypeDef must itself be closed."""
    index, seen = td.declaring, set()
    while index != -1:
        if index in seen or not 0 <= index < len(il.types):
            return False
        seen.add(index)
        outer = il.types[index]
        if il._type_enum(outer) not in (0x11, 0x12) or (outer[1] >> 29) & 1:
            return False
        if not 0 <= outer[0] < len(il.meta.typedefs):
            return False
        owner = il.meta.typedefs[outer[0]]
        if owner.generic_container != -1:
            return False
        index = owner.declaring
    return True


def _reference_return_type(il, ty):
    """G1/G4: this type tuple is a closed, readable managed reference."""
    if not isinstance(ty, tuple) or len(ty) != 2 or (ty[1] >> 29) & 1:
        return False
    te = il._type_enum(ty)
    if te not in _REF_RETURN_TE or il._closed_type_key(ty) is None:
        return False
    if not _closed_null_parts(il, ty):
        return False
    if te == 0x12:                                   # CLASS (incl. interface)
        if not 0 <= ty[0] < len(il.meta.typedefs):
            return False
        td = il.meta.typedefs[ty[0]]
        return not td.is_valuetype and not td.is_enum and _closed_owner(il, ty[0])
    if te == 0x15:                                   # GENERICINST
        td_of = getattr(il, 'td_of_ty', None)
        tdi = td_of(ty) if callable(td_of) else None
        if tdi is None or not 0 <= tdi < len(il.meta.typedefs):
            return False
        td = il.meta.typedefs[tdi]
        if td.is_valuetype or td.is_enum:
            return False
        return _generic_def_owners_closed(il, td)
    return True


def _methods(il, td):
    start, count = td.method_start, td.method_count
    if start < 0 or count < 0 or start + count > len(il.meta.methods):
        return None
    return il.meta.methods[start:start + count]


def _copy_constructor(il, td_index, field_ty, width):
    td = il.meta.typedefs[td_index]
    methods = _methods(il, td)
    if methods is None or td.has_cctor or any(m.name == '.cctor' for m in methods):
        return None
    matches = []
    for method in methods:
        if method.name != '.ctor' or method.is_static or method.param_count != 1:
            continue
        if method.generic_container != -1 or method.declaring != td_index \
                or not 0 <= method.index < len(il.meta.methods) \
                or il.meta.methods[method.index] is not method \
                or not 0 <= method.parameter_start < len(il.meta.params):
            return None
        pi = il.meta.params[method.parameter_start].type
        if not 0 <= pi < len(il.types):
            return None
        if il._closed_type_key(il.types[pi]) == il._closed_type_key(field_ty):
            matches.append(method)
    if len(matches) != 1:
        return None
    method = matches[0]
    if method.flags & 7 != 6 or method.flags & 0x1800 != 0x1800 \
            or method.flags & (0x40 | 0x400 | 0x2000 | 0xc000) \
            or method.iflags & 0x1037 or not method.addr \
            or not 0 <= method.return_type < len(il.types):
        return None
    ret_ty = il.types[method.return_type]
    if il._type_enum(ret_ty) != 0x01 or ret_ty[1] & (1 << 29) \
            or ('method', method.index) not in il.addr_candidates.get(method.addr, ()):
        return None
    offset = il.bin.va2off(method.addr)
    if offset is None or not 0 <= offset < len(il.bin.d):
        return None
    instructions = iter(Decoder(64, il.bin.d[offset:offset + 16], ip=method.addr))
    store, ret = next(instructions), next(instructions)
    if store.mnemonic != Mnemonic.MOV or store.op_count != 2 \
            or store.op0_kind != OpKind.MEMORY or store.op1_kind != OpKind.REGISTER \
            or store.memory_base != IReg.RCX or store.memory_index != IReg.NONE \
            or store.memory_displacement != 0 or store.segment_prefix != IReg.NONE \
            or store.has_rep_prefix or store.has_repne_prefix \
            or MemorySizeExt.size(store.memory_size) != width \
            or store.op1_register != (IReg.EDX if width == 4 else IReg.RDX):
        return None
    if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 \
            or ret.segment_prefix != IReg.NONE or ret.has_rep_prefix or ret.has_repne_prefix:
        return None
    # The target is the exact owned MethodDef, not a guessed callee picked
    # from its possibly shared address. Its two native instructions prove
    # the semantics independently of every other sharer.
    return method


def recover_leaf_struct_return(lift, text, return_ty):
    """Name a 4/8-byte wrapper only at an exact two-instruction return.

    No register use is counted and no Expr, hint, statement or type is changed.
    All decline paths leave the existing return rendering intact.
    """
    if not HAVE_ICED:
        return None
    try:
        # Most return sites are scalars, references or larger method bodies.
        # Reject those before ABI, metadata traversal or native decoding.
        if not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or (return_ty[1] >> 16) & 0xff != 0x11 \
                or return_ty[1] & (1 << 29):
            return None
        il = lift.il
        block = lift.out.block
        if len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        method = lift._current_method
        if not is_win64_pe(il.bin) or method.is_static or method.param_count != 0 \
                or method.generic_container != -1 or not method.addr \
                or not 0 <= method.index < len(il.meta.methods) \
                or il.meta.methods[method.index] is not method \
                or not 0 <= method.return_type < len(il.types) \
                or not _closed_owner(il, method.declaring):
            return None
        owner = il.meta.typedefs[method.declaring]
        if not owner.is_valuetype or owner.is_enum or not 0 <= owner.byval < len(il.types):
            return None
        owner_ty = il.types[owner.byval]
        if il._type_enum(owner_ty) != 0x11 or owner_ty[0] != method.declaring \
                or not lift._piece_layout_proven(owner_ty):
            return None
        if return_ty is None or il._type_enum(return_ty) != 0x11 \
                or return_ty[1] & (1 << 29) \
                or not 0 <= return_ty[0] < len(il.meta.typedefs) \
                or il._closed_type_key(return_ty) is None \
                or il._closed_type_key(return_ty) != il._closed_type_key(il.types[method.return_type]) \
                or not _closed_owner(il, return_ty[0]):
            return None
        td = il.meta.typedefs[return_ty[0]]
        if not td.is_valuetype or td.is_enum or not lift._piece_layout_proven(return_ty):
            return None
        if td.field_start < 0 or td.field_count < 0 \
                or td.field_start + td.field_count > len(il.meta.fields):
            return None
        fields = [f for f in il.meta.fields[td.field_start:td.field_start + td.field_count]
                  if not field_attrs(il, f) & (FA_STATIC | FA_LITERAL)]
        chain = il.instance_field_chain(return_ty[0]) or {}
        if len(fields) != 1 or len(chain) != 1 or 0x10 not in chain \
                or chain[0x10][1] != fields[0].type \
                or not 0 <= fields[0].type < len(il.types):
            return None
        field_ty = il.types[fields[0].type]
        width = il._sf_field_size(return_ty, 0)
        # A scalar float ctor argument is in XMM1, not RDX. Struct arguments
        # of the same width use a GPR, even if their fields include floats.
        if width not in (4, 8) or il._sf_field_size(field_ty, 0) != width \
                or il._type_enum(field_ty) not in (0x08, 0x09, 0x0a, 0x0b, 0x11) \
                or field_ty[1] & (1 << 29) or il._closed_type_key(field_ty) is None \
                or not lift._piece_layout_proven(field_ty):
            return None
        load, ret = block.insns
        if load.ip != method.addr or load.next_ip != ret.ip or ret.ip != lift._cur_ip \
                or ret.mnemonic != Mnemonic.RET or ret.op_count != 0 \
                or ret.segment_prefix != IReg.NONE or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        if load.mnemonic != Mnemonic.MOV or load.op_count != 2 \
                or load.op0_kind != OpKind.REGISTER or load.op1_kind != OpKind.MEMORY \
                or load.op0_register != (IReg.EAX if width == 4 else IReg.RAX) \
                or load.memory_base != IReg.RCX or load.memory_index != IReg.NONE \
                or load.segment_prefix != IReg.NONE or load.has_rep_prefix or load.has_repne_prefix \
                or MemorySizeExt.size(load.memory_size) != width:
            return None
        source = (il.instance_field_chain(method.declaring) or {}).get(
            0x10 + load.memory_displacement)
        if source is None or not 0 <= source[1] < len(il.types) \
                or il.types[source[1]] != field_ty or text != 'this.' + source[0]:
            return None
        value = dict.get(lift.regs, 'RAX')
        if value is None or value._unk or value.ty != field_ty or value.text != text:
            return None
        constructor = _copy_constructor(il, return_ty[0], field_ty, width)
        if constructor is None or constructor.image != method.image:
            return None
        return 'new ' + il.type_name(return_ty) + '(' + text + ')'
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


def recover_leaf_struct_zero_return(lift, text, return_ty):
    """Name native zero as default(T), only for a closed Win64 leaf value.

    This is independent of the copy-ctor proof: default(T) invokes no ctor.
    The native block, original binary, canonical signature and uncounted RAX
    value must agree. Do not infer a zero struct from a literal alone.
    """
    if text != '0' or not HAVE_ICED:
        return None
    try:
        if not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or (return_ty[1] >> 16) & 0xff != 0x11 \
                or return_ty[1] & (1 << 29):
            return None
        il = lift.il
        block = lift.out.block
        if len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        method = lift._current_method
        if not is_win64_pe(il.bin) or method.param_count != 0 \
                or method.generic_container != -1 or not method.addr \
                or method.flags & (0x400 | 0x2000) or method.iflags & 0x1037 \
                or not 0 <= method.index < len(il.meta.methods) \
                or il.meta.methods[method.index] is not method \
                or not 0 <= method.return_type < len(il.types) \
                or not _closed_owner(il, method.declaring) \
                or ('method', method.index) not in il.addr_candidates.get(method.addr, ()):
            return None
        if not 0 <= return_ty[0] < len(il.meta.typedefs) \
                or il._closed_type_key(return_ty) is None \
                or il._closed_type_key(return_ty) != il._closed_type_key(il.types[method.return_type]) \
                or not _closed_owner(il, return_ty[0]):
            return None
        td = il.meta.typedefs[return_ty[0]]
        methods = _methods(il, td)
        if not td.is_valuetype or td.is_enum or td.has_cctor or methods is None \
                or any(m.name == '.cctor' for m in methods) \
                or il._sf_field_size(return_ty, 0) not in (1, 2, 4, 8) \
                or il.returns_sret(return_ty) or not lift._piece_layout_proven(return_ty):
            return None
        # Keep this slice to one exact full-width scalar/reference payload.
        # No open generic, nested aggregate, padding or guessed field range may
        # turn a machine integer zero into an invented managed value.
        if td.field_start < 0 or td.field_count < 0 \
                or td.field_start + td.field_count > len(il.meta.fields):
            return None
        fields = [f for f in il.meta.fields[td.field_start:td.field_start + td.field_count]
                  if not field_attrs(il, f) & (FA_STATIC | FA_LITERAL)]
        chain = il.instance_field_chain(return_ty[0]) or {}
        if len(fields) != 1 or len(chain) != 1 or 0x10 not in chain \
                or chain[0x10][1] != fields[0].type \
                or not 0 <= fields[0].type < len(il.types):
            return None
        field_ty = il.types[fields[0].type]
        if il._type_enum(field_ty) not in (2, 3, 4, 5, 6, 7, 8, 9, 0x0a, 0x0b,
                                          0x0c, 0x0d, 0x0e, 0x12, 0x18, 0x19, 0x1c) \
                or field_ty[1] & (1 << 29) or il._closed_type_key(field_ty) is None \
                or il._sf_field_size(field_ty, 0) != il._sf_field_size(return_ty, 0) \
                or (il._type_enum(field_ty) == 0x12 and (
                    not _closed_owner(il, field_ty[0])
                    or il.meta.typedefs[field_ty[0]].is_valuetype)):
            return None
        value = dict.get(lift.regs, 'RAX')
        if value is None or value._unk or value.text != text:
            return None
        offset = il.bin.va2off(method.addr)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        native = iter(Decoder(64, il.bin.d[offset:offset + 16], ip=method.addr))
        decoded = (next(native), next(native))
        for zero, ret in (block.insns, decoded):
            if zero.ip != method.addr or zero.next_ip != ret.ip \
                    or ret.ip != lift._cur_ip \
                    or ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                    or zero.mnemonic != Mnemonic.XOR or zero.op_count != 2 \
                    or zero.op0_kind != OpKind.REGISTER or zero.op1_kind != OpKind.REGISTER \
                    or zero.op0_register != zero.op1_register \
                    or zero.op0_register not in (IReg.EAX, IReg.RAX) \
                    or any(i.segment_prefix != IReg.NONE or i.has_rep_prefix \
                           or i.has_repne_prefix for i in (zero, ret)):
                return None
        if any(a != b for a, b in zip(block.insns, decoded)):
            return None
        return 'default(' + il.type_name(return_ty) + ')'
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


def recover_forwarding_struct_return(lift, text, return_ty):
    """Name `return param;` as `return new R(param);` for an exact leaf stub.

    Six decline-by-default gates, all decided from the CURRENT method's own
    metadata and its own decoded native extent:

      1. its return type is this method's own closed, non-enum value-type
         TypeDef (never a primitive, generic instantiation or byref);
      2. R has exactly one instance field E (statics/literals skipped);
      3. R has exactly one instance, public, closed, void .ctor whose single
         parameter is exactly E;
      4. this method declares exactly one parameter, of type E;
      5. the decoded extent of this MethodDef is exactly
         `mov <GPR return>,<GPR arg0>; ret` -- two instructions, register to
         register, no memory operand, call, prefix, EH pad or second exit;
      6. the lifted return value IS the tracked entry value of param0 (object
         identity through the one register move), not a same-spelling copy.

    No VA, source text, sample constant, majority, candidate order or owner
    identity is consulted. Every decline path leaves today's spelling intact.
    """
    if not HAVE_ICED or not text:
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        # gate 1 -- this method's own return signature, structurally closed.
        rty = il.types[m.return_type]
        if il._type_enum(rty) != 0x11 or rty[1] & (1 << 29) \
                or not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or il._closed_type_key(rty) is None \
                or il._closed_type_key(rty) != il._closed_type_key(return_ty) \
                or not 0 <= rty[0] < len(il.meta.typedefs):
            return None
        td = il.meta.typedefs[rty[0]]
        if not td.is_valuetype or td.is_enum or il.returns_sret(rty) \
                or not _closed_owner(il, rty[0]):
            return None
        # gate 2 -- one non-static field; its exact closed type is E.
        fields = [f for f in (il.meta.fields[i] for i in il.meta.type_fields(td))
                  if not field_attrs(il, f) & (FA_STATIC | FA_LITERAL)]
        if len(fields) != 1 or not 0 <= fields[0].type < len(il.types):
            return None
        ety = il.types[fields[0].type]
        ekey = il._closed_type_key(ety)
        if ekey is None or ety[1] & (1 << 29):
            return None
        # gate 3 -- exactly one accessible, closed, single-E-parameter ctor.
        ctors = []
        for cmi in il.meta.type_methods(td):
            if not 0 <= cmi < len(il.meta.methods):
                return None
            cm = il.meta.methods[cmi]
            if cm.name != '.ctor':
                continue
            if cm.is_static or cm.declaring != rty[0] \
                    or cm.generic_container != -1 or cm.param_count != 1:
                return None
            cps = il.meta.method_params(cm)
            if len(cps) != 1 or not 0 <= cps[0].type < len(il.types) \
                    or il._closed_type_key(il.types[cps[0].type]) != ekey:
                return None
            if cm.flags & 7 != 6 or cm.flags & 0x1800 != 0x1800 \
                    or cm.flags & (0x40 | 0x400 | 0x2000 | 0xc000) \
                    or cm.iflags & 0x1037:
                return None
            crt = il.types[cm.return_type] \
                if 0 <= cm.return_type < len(il.types) else None
            if crt is None or il._type_enum(crt) != 0x01:
                return None
            ctors.append(cm)
        if len(ctors) != 1:
            return None
        # gate 4 -- this method's own declared parameter list is exactly [E].
        if not m.is_static or m.generic_container != -1 or m.param_count != 1:
            return None
        args = il.meta.method_params(m)
        if len(args) != 1 or not 0 <= args[0].type < len(il.types) \
                or il._closed_type_key(il.types[args[0].type]) != ekey:
            return None
        # gate 5 -- the exact two-instruction decoded extent of THIS MethodDef.
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or len(getattr(lift, '_blocks', ())) != 1 \
                or len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        load, ret = block.insns
        if load.ip != m.addr or load.next_ip != ret.ip or ret.ip != lift._cur_ip:
            return None
        if load.mnemonic != Mnemonic.MOV or load.op_count != 2 \
                or load.op0_kind != OpKind.REGISTER \
                or load.op1_kind != OpKind.REGISTER \
                or reg_name(load.op0_register) != 'RAX' \
                or reg_name(load.op1_register) != 'RCX' \
                or _reg_size(load.op0_register) not in (4, 8) \
                or _reg_size(load.op0_register) != _reg_size(load.op1_register) \
                or load.segment_prefix != IReg.NONE \
                or load.has_rep_prefix or load.has_repne_prefix:
            return None
        if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                or ret.segment_prefix != IReg.NONE \
                or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        offset = il.bin.va2off(m.addr)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        native = Decoder(64, il.bin.d[offset:offset + 16], ip=m.addr)
        decoded = (next(native), next(native))
        if any(a != b for a, b in zip(block.insns, decoded)):
            return None
        # gate 6 -- provenance: RAX and RCX still hold the ONE Expr seeded
        # for param0 at entry; a same-spelling copy or a later write declines.
        value = dict.get(lift.regs, 'RAX')
        source = dict.get(lift.regs, 'RCX')
        if value is None or source is None or value is not source \
                or getattr(value, '_unk', False) \
                or getattr(value, '_no_bind', False) \
                or not value.text or value.text != text \
                or value.text != safe_ident(args[0].name) \
                or il._closed_type_key(value.ty) != ekey:
            return None
        return 'new ' + il.type_name(rty) + '(' + text + ')'
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


def recover_zero_field_return(lift, text, return_ty, rv=None):
    """Name a native zero returned from an empty-struct stub as `new R()`.

    r19's three recoveries all require exactly ONE instance field; this one
    is deliberately orthogonal: it fires on a ZERO-field, zero-instance-ctor
    value type returned by a two-instruction `xor al,al; ret` (or
    `xor eax,eax; ret`) stub.  Six decline-by-default gates, all decided from
    THIS MethodDef's own metadata and its own decoded native extent:

      1. the method's own return signature is a closed, non-enum value-type
         TypeDef (never a primitive, generic instantiation, array, pointer,
         byref or open type);
      2. that TypeDef declares exactly zero instance fields and zero instance
         .ctors (static fields / .cctor are ignored);
      3. the decoded extent of this MethodDef is exactly two instructions,
         `xor al,al` / `xor eax,eax` then `ret` -- byte-for-byte identical to
         the raw binary bytes, no call, memory operand, prefix, extra insn,
         second exit or EH boundary;
      4. the method declares no parameters and has no hidden sret buffer;
      5. the returned expression IS the tracked literal zero that instruction
         wrote into RAX (object identity in the register file, not the printed
         text), and the body has exactly one return;
      6. R's name is closed and spellable, so `new R()` is legal C#.

    No VA, source text, sample constant, majority, candidate order or owner
    identity is consulted.  Every decline path leaves today's spelling intact.
    """
    if not HAVE_ICED or text != '0':
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        # gate 1 -- this method's own return signature, structurally closed.
        rty = il.types[m.return_type]
        if il._type_enum(rty) != 0x11 or rty[1] & (1 << 29) \
                or not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or il._closed_type_key(rty) is None \
                or il._closed_type_key(rty) != il._closed_type_key(return_ty) \
                or not 0 <= rty[0] < len(il.meta.typedefs) \
                or m.generic_container != -1:
            return None
        td = il.meta.typedefs[rty[0]]
        if not td.is_valuetype or td.is_enum or il.returns_sret(rty) \
                or not _closed_owner(il, rty[0]):
            return None
        # gate 2 -- no instance fields and no instance ctors (statics ignored).
        fields = []
        for fi in il.meta.type_fields(td):
            if not 0 <= fi < len(il.meta.fields):
                return None
            f = il.meta.fields[fi]
            if not field_attrs(il, f) & (FA_STATIC | FA_LITERAL):
                fields.append(f)
        if fields:
            return None
        ctors = []
        for cmi in il.meta.type_methods(td):
            if not 0 <= cmi < len(il.meta.methods):
                return None
            cm = il.meta.methods[cmi]
            if cm.name == '.ctor' and not cm.is_static:
                ctors.append(cm)
        if ctors:
            return None
        # gate 4 -- no declared params and no hidden sret (sret gated above).
        if m.param_count != 0 or il.meta.method_params(m):
            return None
        # gate 6 -- a closed, spellable C# type name.
        name = il.type_name(rty)
        if not name or any(c in name for c in '<>?*&[]'):
            return None
        # gate 3 -- the exact two-instruction decoded extent of THIS MethodDef.
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or len(getattr(lift, '_blocks', ())) != 1 \
                or len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        zero, ret = block.insns
        if zero.ip != m.addr or zero.next_ip != ret.ip or ret.ip != lift._cur_ip:
            return None
        if zero.mnemonic != Mnemonic.XOR or zero.op_count != 2 \
                or zero.op0_kind != OpKind.REGISTER or zero.op1_kind != OpKind.REGISTER \
                or zero.op0_register != zero.op1_register \
                or zero.op0_register not in (IReg.AL, IReg.EAX) \
                or zero.segment_prefix != IReg.NONE \
                or zero.has_rep_prefix or zero.has_repne_prefix:
            return None
        if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                or ret.segment_prefix != IReg.NONE \
                or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        offset = il.bin.va2off(m.addr)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        native = Decoder(64, il.bin.d[offset:offset + 16], ip=m.addr)
        decoded = (next(native), next(native))
        if any(a != b for a, b in zip(block.insns, decoded)):
            return None
        eh = getattr(il, 'eh_regions', None)
        if eh is not None and eh(m.addr):
            return None
        # gate 5 -- provenance: RAX still holds the ONE Expr the xor wrote;
        # a same-spelling copy, a different return register or a second exit
        # declines.  The single two-instruction block is the proof that this
        # zero came from that xor and nowhere else.
        if getattr(lift, '_return_reg', 'RAX') != 'RAX':
            return None
        value = rv if rv is not None else dict.get(lift.regs, 'RAX')
        if value is None or value is not dict.get(lift.regs, 'RAX') \
                or getattr(value, '_unk', False) or getattr(value, '_no_bind', False) \
                or value.text != text or value.text != '0' or value.kind != 'int':
            return None
        return 'new ' + name + '()'
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


# ---------------------------------------------------------------------------
# r31: zeroed return register of a >=1-field register-returned struct -> default
#
# The field-count complement of r20 (zero-field -> `new R()`), the native-shape
# complement of r26 (single-field nonzero `mov EAX,imm ; ret` -> `new R(imm)`),
# and the value-type complement of r21/r30 (a zero in RAX emitted as `null` for
# a *reference* return).  A method whose OWN metadata return type is a closed,
# non-byref, non-generic, non-enum, register-returned value type with AT LEAST
# ONE instance field, whose OWN decoded extent is exactly the two instructions
# `zero a return-register lane ; 1-byte RET`, and whose OWN lifted body is one
# bare `return 0;` prints that integer literal -- a hard CS0029 (C# has no
# int -> struct conversion).  Win64 returns a <=8-byte struct in RAX, so the
# decoded zero is the all-zero (default) struct: `return default;` is exact.
#
# The decision boundary is the scout's ALLOWED_KEYS (validation_reports/
# r31_scout/rule.py): ONLY this MethodDef's own return metadata (plus closed
# metadata reachable from it), its own decoded bytes and its own lifted body.
# `_zrs_decision` below is a verbatim mirror of that rule; every decline path
# returns None here, i.e. today's byte-identical spelling.  No VA, owner,
# fixture, method name, source text, sample constant, majority, candidate order
# or MethodDef index is consulted.
_ZRS_SHAPE = "zero_return_reg_ret"
_ZRS_ALLOWED_KEYS = frozenset((
    # THIS method's own return metadata (and closed metadata reachable from it)
    "ret_te", "ret_byref", "ret_closed", "ret_vt", "ret_enum",
    "ret_generic", "ret_sret", "ret_sf_size", "ret_field_count",
    "ret_int_conversion",
    # THIS method's own decoded native extent / raw bytes
    "native_shape", "site_count", "extent_len", "byte_exact",
    "no_prefix", "one_byte_ret",
    # THIS method's own lifted body
    "body_zero_returns", "body_other_returns",
))
_ZRS_FORBIDDEN = frozenset((
    "va", "owner", "name", "method_name", "source", "sample_constant",
    "majority", "candidate_order", "owner_identity", "game_text",
    "fixture", "mi", "addr", "ip", "raw", "body", "site_ip",
))
_ZRS_REG_RETURN_SIZES = frozenset((1, 2, 4, 8))
_ZRS_VALUETYPE_TE = 0x11
_ZRS_INT_TE = frozenset((0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09,
                         0x0a, 0x0b, 0x0c, 0x0d))
_ZRS_RAX_LANES = (IReg.AL, IReg.AX, IReg.EAX, IReg.RAX) if HAVE_ICED else ()
_ZRS_IMM_KINDS = (OpKind.IMMEDIATE8, OpKind.IMMEDIATE16, OpKind.IMMEDIATE32,
                  OpKind.IMMEDIATE32TO64, OpKind.IMMEDIATE8TO64,
                  OpKind.IMMEDIATE64) if HAVE_ICED else ()
_ZRS_RET0 = re.compile(r'^\s*return\s+0(?:u|U)?\s*;\s*$')
_ZRS_RETANY = re.compile(r'^\s*return\s+(.+?)\s*;\s*$')


def _zrs_decision(facts):
    """Verbatim mirror of the proven scout rule: (fires, return line)/decline."""
    if set(facts) != _ZRS_ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ _ZRS_ALLOWED_KEYS,))

    # G1 -- own return metadata: closed, non-byref, non-generic, non-enum,
    # register-returned value type with >=1 instance field, native size in
    # {1,2,4,8}, and NO user-defined conversion from int (else `return 0;`
    # already compiles and carries a different, value-faithful meaning).
    g1 = (facts["ret_te"] == _ZRS_VALUETYPE_TE
          and facts["ret_vt"] and not facts["ret_enum"]
          and facts["ret_closed"] and not facts["ret_byref"]
          and not facts["ret_generic"] and not facts["ret_sret"]
          and facts["ret_sf_size"] in _ZRS_REG_RETURN_SIZES
          and facts["ret_field_count"] >= 1
          and not facts["ret_int_conversion"])
    if not g1:
        return False, None

    # G2 -- one strict two-instruction zero-to-return-register leaf in THIS
    # method's own decoded extent, byte-exact with a one-byte RET and no
    # segment/REP prefix.  extent_len == 2 is the r30 complement.
    g2 = (facts["native_shape"] == _ZRS_SHAPE and facts["site_count"] == 1
          and facts["extent_len"] == 2 and facts["byte_exact"]
          and facts["no_prefix"] and facts["one_byte_ret"])
    if not g2:
        return False, None

    # G3 -- the body has exactly one bare zero return and no other return.
    g3 = (len(facts["body_zero_returns"]) == 1
          and not facts["body_other_returns"])
    if not g3:
        return False, None

    return True, "return default;"


def _zrs_zeroes_return_reg(ins):
    """An instruction that writes a literal zero into an RAX return lane."""
    if ins.mnemonic in (Mnemonic.XOR, Mnemonic.SUB) and ins.op_count == 2 \
            and ins.op0_kind == OpKind.REGISTER and ins.op1_kind == OpKind.REGISTER \
            and ins.op0_register == ins.op1_register \
            and ins.op0_register in _ZRS_RAX_LANES:
        return True
    if ins.mnemonic == Mnemonic.MOV and ins.op_count == 2 \
            and ins.op0_kind == OpKind.REGISTER and ins.op0_register in _ZRS_RAX_LANES \
            and ins.op1_kind in _ZRS_IMM_KINDS and int(ins.immediate(1)) == 0:
        return True
    return False


def _zrs_strict_zero_sites(insns):
    """Zero-to-RAX instruction followed only by RAX-safe epilogue + 1-byte RET."""
    out = []
    for i, ins in enumerate(insns):
        if not _zrs_zeroes_return_reg(ins):
            continue
        if ins.segment_prefix != IReg.NONE or ins.has_rep_prefix or ins.has_repne_prefix:
            continue
        j = i + 1
        while j < len(insns) and j <= i + 6:
            nxt = insns[j]
            if (nxt.mnemonic == Mnemonic.RET and nxt.op_count == 0 and nxt.len == 1
                    and nxt.segment_prefix == IReg.NONE
                    and not nxt.has_rep_prefix and not nxt.has_repne_prefix):
                out.append(dict(index=i, ret_index=j, ip=ins.ip,
                                rawlen=nxt.next_ip - ins.ip))
                break
            # Only RSP-safe epilogue may sit between the zero and the RET;
            # anything else makes the site non-strict.
            if not (nxt.mnemonic in (Mnemonic.ADD, Mnemonic.SUB) and nxt.op_count == 2
                    and nxt.op0_kind == OpKind.REGISTER and nxt.op0_register == IReg.RSP
                    and nxt.op1_kind in _ZRS_IMM_KINDS):
                if not (nxt.mnemonic == Mnemonic.POP and nxt.op_count == 1
                        and nxt.op0_kind == OpKind.REGISTER
                        and nxt.op0_register not in _ZRS_RAX_LANES):
                    if not (nxt.mnemonic == Mnemonic.LEA and nxt.op_count == 2
                            and nxt.op0_kind == OpKind.REGISTER
                            and nxt.op0_register == IReg.RSP
                            and nxt.op1_kind == OpKind.MEMORY
                            and nxt.memory_base == IReg.RSP):
                        break
            j += 1
    return out


def _zrs_instance_fields(il, td):
    if td is None:
        return []
    out = []
    for fi in il.meta.type_fields(td):
        if not 0 <= fi < len(il.meta.fields):
            return []
        f = il.meta.fields[fi]
        if field_attrs(il, f) & (FA_STATIC | FA_LITERAL):
            continue
        out.append(f)
    return out


def _zrs_int_conversion(il, td):
    """True iff the return TypeDef declares a unary implicit/explicit conversion
    whose parameter is an integer primitive (so a bare `0` may already bind)."""
    if td is None:
        return False
    for cmi in il.meta.type_methods(td):
        if not 0 <= cmi < len(il.meta.methods):
            continue
        cm = il.meta.methods[cmi]
        if cm.name not in ("op_Implicit", "op_Explicit") or not cm.param_count:
            continue
        ps = il.meta.method_params(cm)
        if not ps or not 0 <= ps[0].type < len(il.types):
            continue
        if il._type_enum(il.types[ps[0].type]) in _ZRS_INT_TE:
            return True
    return False


def recover_struct_zero_default_return(lift, text, return_ty, rv=None):
    """Spell a native zero returned from a >=1-field register struct as `default`.

    All decision inputs are THIS MethodDef's own return metadata (plus closed
    metadata reachable from it), its own decoded two-instruction extent and its
    own single bare zero return:  no VA, owner, name, source text, sample
    constant, majority, candidate order, fixture or MethodDef index.  Disjoint
    from r20 (zero fields), r21/r30 (reference returns, emitted as `null`), r22
    (char), r19/r26 (field-load / nonzero mov-imm leaf structs).  Every decline
    path leaves today's byte-identical spelling intact.
    """
    if not HAVE_ICED or text != '0':
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        # THIS method's own return metadata, structured exactly as the scout.
        rty = il.types[m.return_type]
        te = il._type_enum(rty)
        byref = bool((rty[1] >> 29) & 1)
        closed = il._closed_type_key(rty) is not None
        tdi = lift._td_of(rty)
        td = (il.meta.typedefs[tdi] if tdi is not None
              and 0 <= tdi < len(il.meta.typedefs) else None)
        fields = _zrs_instance_fields(il, td)
        # THIS method's own decoded extent: one strict two-instruction zero leaf.
        blocks = getattr(lift, '_blocks', None)
        if blocks is None or len(blocks) != 1:
            return None
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or block is not blocks[0] \
                or len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        insns = list(block.insns)
        sites = _zrs_strict_zero_sites(insns)
        is_two_leaf = (len(sites) == 1 and len(insns) == 2
                       and sites[0]['index'] == 0 and sites[0]['ret_index'] == 1)
        byte_exact, no_prefix, one_byte_ret = False, False, False
        if len(sites) == 1:
            z = insns[sites[0]['index']]
            r = insns[sites[0]['ret_index']]
            no_prefix = (z.segment_prefix == IReg.NONE and not z.has_rep_prefix
                         and not z.has_repne_prefix)
            one_byte_ret = (r.mnemonic == Mnemonic.RET and r.op_count == 0
                            and r.len == 1)
            offset = il.bin.va2off(z.ip)
            raw = (bytes(il.bin.d[offset:offset + (r.next_ip - z.ip)])
                   if offset is not None else b'')
            fresh = list(Decoder(64, raw, ip=z.ip))
            orig = insns[sites[0]['index']:sites[0]['ret_index'] + 1]
            byte_exact = (len(fresh) == len(orig)
                          and all(a.mnemonic == b.mnemonic and a.len == b.len
                                  and a.op_count == b.op_count
                                  and [a.op_kind(k) for k in range(a.op_count)]
                                  == [b.op_kind(k) for k in range(b.op_count)]
                                  for a, b in zip(fresh, orig)))
        # provenance: the printed literal IS the tracked zero the leaf wrote.
        if getattr(lift, '_return_reg', 'RAX') != 'RAX':
            return None
        value = rv if rv is not None else dict.get(lift.regs, 'RAX')
        if value is None or value is not dict.get(lift.regs, 'RAX') \
                or getattr(value, '_unk', False) or getattr(value, '_no_bind', False) \
                or value.text != text or value.text != '0' or value.kind != 'int':
            return None
        eh = getattr(il, 'eh_regions', None)
        if eh is not None and eh(m.addr):
            return None
        # THIS method's own lifted body: the single-block single-RET leaf above
        # with text == '0' is exactly one bare `return 0;` and no other return.
        facts = dict(
            ret_te=te, ret_byref=byref, ret_closed=closed,
            ret_vt=bool(td.is_valuetype) if td is not None else False,
            ret_enum=bool(td.is_enum) if td is not None else False,
            ret_generic=bool(td.generic_container != -1) if td is not None else True,
            ret_sret=bool(il.returns_sret(rty)),
            ret_sf_size=il._sf_field_size(rty, 0),
            ret_field_count=len(fields),
            ret_int_conversion=bool(_zrs_int_conversion(il, td)),
            native_shape=_ZRS_SHAPE if is_two_leaf else "other",
            site_count=len(sites), extent_len=len(insns),
            byte_exact=bool(byte_exact), no_prefix=bool(no_prefix),
            one_byte_ret=bool(one_byte_ret),
            body_zero_returns=['return 0;'], body_other_returns=[],
        )
        fired, corrected = _zrs_decision(facts)
        # `_return_literal_text` returns an EXPRESSION; its caller supplies the
        # `return ` and `;`.  The scout rule spells the whole C# line.
        return corrected[7:-1] if fired else None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


def recover_reference_zero_return(lift, text, return_ty, rv=None):
    """Name an exact native RAX zero from a reference-return leaf as `null`.

    Four decline-by-default gates, all decided from THIS MethodDef's own
    metadata and its own decoded native extent:

      1. its own return signature is a closed, readable reference type --
         CLASS/STRING/SZARRAY/ARRAY/OBJECT or a GENERICINST of a reference
         definition; primitives, structs, enums, byref, pointer, generic
         parameters and unreadable rows all decline;
      2. the decoded extent of this MethodDef is exactly two instructions,
         `xor al,al` / `xor ax,ax` / `xor eax,eax` then `ret` -- byte-for-byte
         identical to the raw binary bytes, with no call, memory operand,
         prefix, extra instruction, second exit or EH boundary;
      3. the returned expression IS the literal zero that instruction wrote
         into RAX (object identity in the register file, not the printed
         text), and the body has exactly one return;
      4. the return tuple is closed and legal as a `null` expression -- no
         byref, pointer, open generic or unreadable nested component.

    No VA, source text, sample constant, majority, candidate order or owner
    identity is consulted. This is disjoint from the struct recoveries above:
    they reject every reference return at their first gate. Every decline path
    leaves today's spelling intact.
    """
    if not HAVE_ICED or text != '0':
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        # gates 1 and 4 -- THIS method's own signature, structurally closed.
        rty = il.types[m.return_type]
        if not _reference_return_type(il, rty):
            return None
        if not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or il._closed_type_key(return_ty) is None \
                or il._closed_type_key(return_ty) != il._closed_type_key(rty) \
                or not _closed_null_parts(il, return_ty):
            return None
        # gate 2 -- one exact two-instruction decoded extent, no second exit.
        blocks = getattr(lift, '_blocks', None)
        if blocks is None or len(blocks) != 1:
            return None
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or block is not blocks[0] \
                or len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        n_returns = sum(1 for b in blocks for ins in b.insns
                        if getattr(ins, 'flow_control', None) == FlowControl.RETURN)
        if n_returns != 1:
            return None
        zero, ret = block.insns
        if zero.ip != m.addr or zero.next_ip != ret.ip or ret.ip != lift._cur_ip:
            return None
        if zero.mnemonic != Mnemonic.XOR or zero.op_count != 2 \
                or zero.op0_kind != OpKind.REGISTER or zero.op1_kind != OpKind.REGISTER \
                or zero.op0_register != zero.op1_register \
                or zero.op0_register not in (IReg.AL, IReg.AX, IReg.EAX) \
                or zero.segment_prefix != IReg.NONE \
                or zero.has_rep_prefix or zero.has_repne_prefix:
            return None
        if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                or ret.segment_prefix != IReg.NONE \
                or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        offset = il.bin.va2off(m.addr)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        native = Decoder(64, il.bin.d[offset:offset + 16], ip=m.addr)
        decoded = (next(native), next(native))
        if any(a != b for a, b in zip(block.insns, decoded)):
            return None
        eh = getattr(il, 'eh_regions', None)
        if eh is not None and eh(m.addr):
            return None
        # gate 3 -- provenance: RAX still holds the Expr the xor wrote.  A
        # same-spelling copy, a different return register, an unknown seed or
        # any other return path declines.
        if getattr(lift, '_return_reg', 'RAX') != 'RAX':
            return None
        value = rv if rv is not None else dict.get(lift.regs, 'RAX')
        if value is None or value is not dict.get(lift.regs, 'RAX') \
                or getattr(value, '_unk', False) or getattr(value, '_no_bind', False) \
                or value.text != text or value.text != '0' or value.kind != 'int':
            return None
        return 'null'
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


def _char_return_type(il, ty):
    """G1/G4: ELEMENT_TYPE_CHAR (0x03), closed and register-returned.

    Char is a CLI primitive returned in AX/EAX on Win64, never through a
    hidden sret buffer. Byref (bit 29), pointer, generic-parameter, void and
    every other element type decline here, as do unreadable tuples.
    """
    if not isinstance(ty, tuple) or len(ty) != 2:
        return False
    if (ty[1] >> 29) & 1 or il._type_enum(ty) != 0x03:
        return False
    if il._closed_type_key(ty) is None:
        return False
    if il.returns_sret(ty):
        return False
    return True


def recover_char_zero_return(lift, text, return_ty, rv=None):
    """Name an exact native RAX zero from a char-return leaf as `'\\0'`.

    Four decline-by-default gates, all decided from THIS MethodDef's own
    metadata and its own decoded native extent:

      1. its own return signature is ELEMENT_TYPE_CHAR (0x03) primitive --
         int, bool, enum, valuetype, reference, byref, pointer, generic and
         unreadable rows all decline;
      2. the decoded extent of this MethodDef is exactly two instructions,
         `xor al,al` / `xor ax,ax` / `xor eax,eax` then `ret` -- byte-for-byte
         identical to the raw binary bytes, with no call, memory operand,
         prefix, extra instruction, second exit or EH boundary;
      3. the returned expression IS the literal zero that instruction wrote
         into RAX (object identity in the register file, not the printed
         text), and the body has exactly one return;
      4. the return tuple is closed and legal as a C# char expression -- no
         byref, pointer, open generic, sret or unreadable type.

    No VA, source text, sample constant, majority, candidate order or owner
    identity is consulted. This is disjoint from the struct and reference
    recoveries above: they reject every char return at their first gate, so
    their pins stay byte-identical. Every decline path leaves today's
    spelling intact. IL2CPP returns a 16-bit char in AX/EAX, so RAX=0 is
    U+0000 and `return '\\0';` is both the exact value and compile-safe.
    """
    if not HAVE_ICED or text != '0':
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        # gates 1 and 4 -- THIS method's own signature, structurally closed.
        rty = il.types[m.return_type]
        if not _char_return_type(il, rty):
            return None
        if not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or il._closed_type_key(return_ty) is None \
                or il._closed_type_key(return_ty) != il._closed_type_key(rty):
            return None
        # gate 2 -- one exact two-instruction decoded extent, no second exit.
        blocks = getattr(lift, '_blocks', None)
        if blocks is None or len(blocks) != 1:
            return None
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or block is not blocks[0] \
                or len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        n_returns = sum(1 for b in blocks for ins in b.insns
                        if getattr(ins, 'flow_control', None) == FlowControl.RETURN)
        if n_returns != 1:
            return None
        zero, ret = block.insns
        if zero.ip != m.addr or zero.next_ip != ret.ip or ret.ip != lift._cur_ip:
            return None
        if zero.mnemonic != Mnemonic.XOR or zero.op_count != 2 \
                or zero.op0_kind != OpKind.REGISTER or zero.op1_kind != OpKind.REGISTER \
                or zero.op0_register != zero.op1_register \
                or zero.op0_register not in (IReg.AL, IReg.AX, IReg.EAX) \
                or zero.segment_prefix != IReg.NONE \
                or zero.has_rep_prefix or zero.has_repne_prefix:
            return None
        if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                or ret.segment_prefix != IReg.NONE \
                or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        offset = il.bin.va2off(m.addr)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        native = Decoder(64, il.bin.d[offset:offset + 16], ip=m.addr)
        decoded = (next(native), next(native))
        if any(a != b for a, b in zip(block.insns, decoded)):
            return None
        eh = getattr(il, 'eh_regions', None)
        if eh is not None and eh(m.addr):
            return None
        # gate 3 -- provenance: RAX still holds the Expr the xor wrote. A
        # same-spelling copy, a different return register, an unknown seed or
        # any other return path declines; the printed text is never the proof.
        if getattr(lift, '_return_reg', 'RAX') != 'RAX':
            return None
        value = rv if rv is not None else dict.get(lift.regs, 'RAX')
        if value is None or value is not dict.get(lift.regs, 'RAX') \
                or getattr(value, '_unk', False) or getattr(value, '_no_bind', False) \
                or value.text != text or value.text != '0' or value.kind != 'int':
            return None
        return "'\\0'"
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


# ---------------------------------------------------------------------------
# r28: nonzero char return from an adjacent `mov ACC,imm ; ret` BLOCK.
#
# The OWN metadata return type is ELEMENT_TYPE_CHAR (0x03, closed, not byref,
# not from a generic method) and the method's OWN decoded native extent holds
# an adjacent, byte-exact `mov EAX|AX|AL, imm ; ret` pair in ONE block (RET one
# byte, no segment/REP prefix).  Win64 returns a 16-bit char in the low lanes
# of RAX, so `imm` is the exact UTF-16 code unit returned.  Today's renderer
# prints the bare decimal (`return 34;`, `return 65535;`), a hard CS0266 in C#
# (no implicit int -> char conversion).  The only spelling emitted is the C#
# char literal of chr(imm) -- readable ASCII kept, others `\uXXXX` -- with no
# type name, source text, owner, VA, sample constant or majority.
#
# This is the NONZERO twin of r22 (which needs `xor reg,reg ; ret` and
# `return 0;` and declines here) and is deliberately BLOCK-LOCAL: the site may
# be one 2-instruction block of a much larger method (mi 29187 is a 48-insn
# method whose return block is bid 9 with predecessors), so no entry-leaf /
# one-block / one-exit gate is used.  Its decision boundary is the scout's
# ALLOWED_KEYS (validation_reports/r28_scout/rule.py): ONLY this MethodDef's
# own return signature, its own decoded bytes and its own lifted body.  The
# `_char_mov_imm_decision` below is a verbatim mirror of that rule; every
# decline path returns None, i.e. today's byte-identical spelling.
_CHAR_MOV_IMM_SHAPE = "mov_acc_imm_ret_adjacent"
_CHAR_MOV_IMM_ALLOWED_KEYS = frozenset((
    # --- this MethodDef's OWN return signature (metadata) ---
    "ret_te", "ret_closed", "ret_is_byref", "ret_generic",
    # --- this MethodDef's OWN decoded native extent ---
    "native_shape", "imm", "byte_exact", "no_prefix", "one_byte_ret",
    # --- this MethodDef's OWN lifted body ---
    "body_literals",
))
_CHAR_MOV_REGS = (IReg.EAX, IReg.AX, IReg.AL) if HAVE_ICED else ()
_CHAR_IMM_KINDS = (OpKind.IMMEDIATE8, OpKind.IMMEDIATE16, OpKind.IMMEDIATE32,
                   OpKind.IMMEDIATE32TO64, OpKind.IMMEDIATE8TO64,
                   OpKind.IMMEDIATE64) if HAVE_ICED else ()


def _char_mov_imm_literal(imm):
    """C# char literal for a nonzero UTF-16 code unit (readable ASCII kept)."""
    if not isinstance(imm, int) or isinstance(imm, bool) or not (1 <= imm <= 0xFFFF):
        raise ValueError("bad code unit")
    ch = chr(imm)
    if 0x20 <= imm <= 0x7E and ch not in ("'", "\\"):
        return "'%s'" % ch
    if ch == "'":
        return "'\\''"
    if ch == "\\":
        return "'\\\\'"
    return "'\\u%04X'" % imm


def _char_mov_imm_decision(facts):
    """Exact mirror of the proven scout rule: (fires, return line) or decline."""
    if set(facts) != _CHAR_MOV_IMM_ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ _CHAR_MOV_IMM_ALLOWED_KEYS,))

    # G1 -- own return signature: closed register-returned CHAR (0x03) from a
    # non-generic method.  This one gate separates the shared-byte enum twin
    # (same VA and same bytes as a char witness) from the char witness.
    if not (facts["ret_te"] == 0x03 and facts["ret_closed"]
            and not facts["ret_is_byref"] and not facts["ret_generic"]):
        return False, None

    # G2 -- one byte-exact adjacent `mov ACC,imm ; ret` pair in THIS extent,
    # with a one-byte RET and no segment/REP prefix.  ACC is EAX/AX/AL, the
    # Win64 return lanes for a 16-bit char.  Not a whole-method-leaf test.
    if not (facts["native_shape"] == _CHAR_MOV_IMM_SHAPE and facts["byte_exact"]
            and facts["no_prefix"] and facts["one_byte_ret"]):
        return False, None

    # G3 -- a nonzero UTF-16 code unit.  Zero is r22's already-closed zero-leaf
    # char family (which emits '\0'); declining keeps its pins byte-identical.
    imm = facts["imm"]
    if (not isinstance(imm, int) or isinstance(imm, bool)
            or not (1 <= imm <= 0xFFFF)):
        return False, None

    # G4 -- the body's ONLY bare integer return literal is that immediate's
    # exact unsigned spelling.  No source text, sample constant or owner is
    # consulted; the provenance is the decoded immediate itself.
    if tuple(facts["body_literals"]) != (imm,):
        return False, None

    return True, "return %s;" % _char_mov_imm_literal(imm)


def recover_char_mov_imm_return(lift, text, return_ty, rv=None):
    """Spell a nonzero char-return immediate as its exact C# char literal.

    Four decline-by-default gates, all decided from THIS MethodDef's own
    metadata, its own decoded native extent and its own lifted body:

      1. own return signature is ELEMENT_TYPE_CHAR (0x03), closed, not byref,
         not sret, not from a generic method, agreeing with the emitter's type;
      2. the CURRENT BLOCK ends in a byte-exact adjacent `mov ACC,imm ; ret`
         pair (RET one byte, no segment/REP prefix) whose RET is this return's
         instruction -- BLOCK-LOCAL, so a non-entry block of a larger method
         fires while a whole-method-leaf restriction would decline;
      3. imm is a nonzero UTF-16 code unit and the printed literal IS that
         immediate, with RAX still holding the very Expr the mov wrote;
      4. the method's OWN decoded extent has exactly ONE such mov-ret site and
         its immediate is this literal, so the body's only bare integer return
         is the code unit we are respelling.

    Disjoint from r22 (zero char leaf), r23/r24/r25/r26/r27 (different return
    TE or native shape).  No VA, owner, method name, source text, sample
    constant, majority, candidate order or fixture identity is consulted.
    Every decline path leaves today's spelling byte-identical.
    """
    if not HAVE_ICED or not text or not re.fullmatch(r'\d+', str(text)):
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        # G1 -- THIS method's own return signature, structurally closed char.
        rty = il.types[m.return_type]
        if not _char_return_type(il, rty):
            return None
        if not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or il._closed_type_key(return_ty) is None \
                or il._closed_type_key(return_ty) != il._closed_type_key(rty):
            return None
        if m.generic_container != -1:
            return None
        # G2 -- BLOCK-LOCAL adjacent mov-imm ; ret ending at this RET.  No
        # entry-block / one-block / no-predecessor gate: the site may be one
        # block of a much larger method.
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or len(block.insns) < 2:
            return None
        mov, ret = block.insns[-2], block.insns[-1]
        if ret.ip != getattr(lift, '_cur_ip', None) or mov.next_ip != ret.ip:
            return None
        if mov.mnemonic != Mnemonic.MOV or mov.op_count != 2 \
                or mov.op0_kind != OpKind.REGISTER \
                or mov.op0_register not in _CHAR_MOV_REGS \
                or mov.op1_kind not in _CHAR_IMM_KINDS \
                or mov.segment_prefix != IReg.NONE \
                or mov.has_rep_prefix or mov.has_repne_prefix:
            return None
        if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                or ret.segment_prefix != IReg.NONE \
                or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        # byte-exact re-decode of THIS site's raw bytes (mov + one-byte ret).
        offset = il.bin.va2off(mov.ip)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        raw = bytes(il.bin.d[offset:offset + mov.len + ret.len])
        fresh = list(Decoder(64, raw, ip=mov.ip))
        byte_exact = (len(fresh) == 2
                      and fresh[0].mnemonic == Mnemonic.MOV
                      and fresh[1].mnemonic == Mnemonic.RET
                      and fresh[0].op0_register == mov.op0_register
                      and int(fresh[0].immediate(1)) == int(mov.immediate(1)))
        no_prefix = all(i.segment_prefix == IReg.NONE and not i.has_rep_prefix
                        and not i.has_repne_prefix for i in (mov, ret))
        imm = int(mov.immediate(1)) & ((1 << 64) - 1)
        # G4 -- enumerate adjacent mov-ret sites in THIS method's OWN decoded
        # extent: each yields exactly one bare integer return.  The body's
        # only such literal must be this site's immediate.
        body_literals = []
        for b in (getattr(lift, '_blocks', None) or ()):
            bi = getattr(b, 'insns', ())
            for j in range(len(bi) - 1):
                a, z = bi[j], bi[j + 1]
                if (a.mnemonic == Mnemonic.MOV and a.op_count == 2
                        and a.op0_kind == OpKind.REGISTER
                        and a.op0_register in _CHAR_MOV_REGS
                        and a.op1_kind in _CHAR_IMM_KINDS
                        and z.mnemonic == Mnemonic.RET and z.op_count == 0
                        and z.len == 1):
                    body_literals.append(int(a.immediate(1)) & ((1 << 64) - 1))
        # G3 provenance -- the printed literal IS the decoded immediate and
        # RAX still holds the very Expr the mov wrote (identity, not spelling).
        if int(text) != imm:
            return None
        if getattr(lift, '_return_reg', 'RAX') != 'RAX':
            return None
        value = rv if rv is not None else dict.get(lift.regs, 'RAX')
        if value is None or value is not dict.get(lift.regs, 'RAX') \
                or getattr(value, '_unk', False) or getattr(value, '_no_bind', False) \
                or value.text != text or value.kind != 'int':
            return None
        eh = getattr(il, 'eh_regions', None)
        if eh is not None and eh(m.addr):
            return None
        facts = dict(
            ret_te=il._type_enum(rty), ret_closed=(il._closed_type_key(rty) is not None),
            ret_is_byref=bool((rty[1] >> 29) & 1),
            ret_generic=(m.generic_container != -1),
            native_shape=_CHAR_MOV_IMM_SHAPE, imm=imm, byte_exact=byte_exact,
            no_prefix=no_prefix, one_byte_ret=(ret.len == 1),
            body_literals=tuple(body_literals),
        )
        fired, corrected = _char_mov_imm_decision(facts)
        # `_return_literal_text` returns an EXPRESSION; its caller supplies the
        # `return ` and `;`.  The scout rule spells the whole C# line.
        return corrected[7:-1] if fired else None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


# r23: ELEMENT_TYPE_I1/I2/I4 -> the ABI width of the returned low lane on
# Win64.  Unsigned narrow types, bool, char, enum, valuetype, reference, I8
# and open/generic returns are deliberately absent: their raw spelling is
# already the correct C# value, so they must decline (decline-by-default).
_SIGNED_NARROW_W = {0x04: 8, 0x06: 16, 0x08: 32}


def recover_mov_imm_signed_return(lift, text, return_ty, rv=None):
    """Name a signed-narrow return from an exact `mov <AL/AX/EAX>, imm ; ret`
    leaf with the immediate's two's-complement value at the declared width.

    Four decline-by-default gates, all decided from THIS MethodDef's own
    metadata, its own decoded native extent and its own lifted body:

      1. its own return signature is ELEMENT_TYPE_I1/I2/I4 (0x04/0x06/0x08),
         closed and not byref; unsigned narrow, bool, char, enum, valuetype,
         reference, 64-bit, generic and unreadable rows all decline;
      2. the decoded extent of this MethodDef is exactly two instructions,
         `mov AL/AX/EAX, imm ; ret` -- byte-for-byte identical to the raw
         binary bytes, with no call, memory/register operand, prefix, extra
         instruction, second exit or EH boundary.  The destination lane must
         carry the declared width (AL->8, AX->16, EAX->8/16/32);
      3. provenance: the printed literal IS the raw zero-extended immediate
         decoded from THAT mov, and RAX still holds the very Expr the mov
         wrote (object identity in the register file, not the printed text);
      4. the low `width` bits have their sign bit set, so the declared signed
         value is negative -- a genuine wrap that needs the signed spelling.

    This is the return-side twin of the store-side `_fimm` signed-width proof
    (fix 89): it never touches a store, a call, a branch or any other return
    shape.  No VA, owner identity, method name, source text, sample constant,
    majority or candidate order is consulted.  Disjoint from the r19-r22
    recoveries, which reject every primitive signed-integer return at their
    first gate.  Every decline path leaves today's spelling intact.
    """
    if not HAVE_ICED or not text or not text.isdigit():
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        # gate 1 -- THIS method's own return signature, structurally closed.
        rty = il.types[m.return_type]
        if not isinstance(rty, tuple) or len(rty) != 2 \
                or not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or (rty[1] >> 29) & 1 or (return_ty[1] >> 29) & 1 \
                or il._type_enum(rty) != il._type_enum(return_ty) \
                or il._closed_type_key(rty) is None \
                or il._closed_type_key(rty) != il._closed_type_key(return_ty):
            return None
        te = il._type_enum(rty)
        if te not in _SIGNED_NARROW_W:
            return None
        width = _SIGNED_NARROW_W[te]
        # gate 2 -- one exact two-instruction decoded extent, no second exit.
        blocks = getattr(lift, '_blocks', None)
        if blocks is None or len(blocks) != 1:
            return None
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or block is not blocks[0] \
                or len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        n_returns = sum(1 for b in blocks for ins in b.insns
                        if getattr(ins, 'flow_control', None) == FlowControl.RETURN)
        if n_returns != 1:
            return None
        mov, ret = block.insns
        if mov.ip != m.addr or mov.next_ip != ret.ip or ret.ip != lift._cur_ip:
            return None
        if mov.mnemonic != Mnemonic.MOV or mov.op_count != 2 \
                or mov.op0_kind != OpKind.REGISTER \
                or mov.op1_kind not in (OpKind.IMMEDIATE8, OpKind.IMMEDIATE16,
                                        OpKind.IMMEDIATE32) \
                or mov.segment_prefix != IReg.NONE \
                or mov.has_rep_prefix or mov.has_repne_prefix:
            return None
        if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                or ret.segment_prefix != IReg.NONE \
                or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        dest = mov.op0_register
        if dest == IReg.AL:
            if width != 8:
                return None
        elif dest == IReg.AX:
            if width != 16:
                return None
        elif dest == IReg.EAX:
            pass  # the low AL/AX lanes carry 8/16-bit returns on Win64
        else:
            return None
        offset = il.bin.va2off(m.addr)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        native = Decoder(64, il.bin.d[offset:offset + 16], ip=m.addr)
        decoded = (next(native), next(native))
        if any(a != b for a, b in zip(block.insns, decoded)):
            return None
        eh = getattr(il, 'eh_regions', None)
        if eh is not None and eh(m.addr):
            return None
        # gate 3 -- provenance: the returned literal IS the raw immediate the
        # mov wrote, and RAX still holds that one tracked integer Expr.
        imm = int(mov.immediate(1))
        if imm < 0 or int(text) != imm:
            return None
        if getattr(lift, '_return_reg', 'RAX') != 'RAX':
            return None
        value = rv if rv is not None else dict.get(lift.regs, 'RAX')
        if value is None or value is not dict.get(lift.regs, 'RAX') \
                or getattr(value, '_unk', False) or getattr(value, '_no_bind', False) \
                or value.text != text or value.kind != 'int':
            return None
        # gate 4 -- low-width sign bit set => genuine two's-complement wrap.
        half = 1 << (width - 1)
        signed = ((imm + half) & ((1 << width) - 1)) - half
        if signed >= 0:
            return None
        return '%d' % signed
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


def recover_unnamed_enum_return(lift, text, return_ty, rv=None):
    """Cast an unnamed non-zero enum-return literal as `(E)N`.

    A method whose OWN metadata return type is an enum and whose decoded
    native extent is exactly `mov <AL/AX/EAX>, imm ; ret` prints `return N;`
    today. C# implicitly converts only the literal 0 to an enum; every other
    integer literal needs an explicit enumeration conversion, so an unnamed
    [Flags] combination is a hard CS0266. Four decline-by-default gates, all
    decided from THIS MethodDef's own metadata, its own decoded native bytes
    and its own lifted body:

      1. its own return signature is ELEMENT_TYPE_VALUETYPE (0x11), closed and
         not byref, resolving to a TypeDef with `is_enum` whose short name is
         a spellable C# identifier; primitives, non-enum structs, classes,
         generic instantiations, byrefs, pointers and open rows decline;
      2. the decoded extent of this MethodDef is exactly two instructions,
         `mov AL/AX/EAX, imm ; ret` -- byte-for-byte identical to the raw
         binary bytes, with no call, memory operand, prefix, extra instruction,
         second exit or EH boundary;
      3. the printed literal IS the raw zero-extended immediate decoded from
         THAT mov, and RAX still holds the very Expr the mov wrote (object
         identity in the register file, not the printed text);
      4. N != 0 (C# implicit zero-to-enum rule) and N is NOT a key of this
         enum's OWN metadata member table (a named member already renders as
         `E.Member` in `_return_literal_text`).

    This is value-preserving for any enum underlying type, so the underlying
    width is deliberately not an input (it is absent in one fixture for the
    same enum). It is disjoint from the signed-narrow recovery above: that
    gate requires ELEMENT_TYPE_I1/I2/I4 and rejects every enum. No VA, owner
    identity, method name, game source text, sample constant, majority,
    candidate order or owner identity is consulted. Every decline path leaves
    today's spelling byte-identical.
    """
    if not HAVE_ICED or not text or not text.isdigit():
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        # gate 1 -- THIS method's own return signature, structurally closed.
        rty = il.types[m.return_type]
        if not isinstance(rty, tuple) or len(rty) != 2 \
                or not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or (rty[1] >> 29) & 1 or (return_ty[1] >> 29) & 1 \
                or il._type_enum(rty) != il._type_enum(return_ty) \
                or il._type_enum(rty) != 0x11 \
                or m.generic_container != -1 \
                or il._closed_type_key(rty) is None \
                or il._closed_type_key(rty) != il._closed_type_key(return_ty) \
                or not 0 <= rty[0] < len(il.meta.typedefs):
            return None
        td = il.meta.typedefs[rty[0]]
        if not td.is_enum or not td.is_valuetype:
            return None
        name = csharp_type_name(td.name, strip_arity=True)
        if not name or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name) \
                or name != safe_ident(name):
            return None
        # gate 2 -- one exact two-instruction decoded extent, no second exit.
        blocks = getattr(lift, '_blocks', None)
        if blocks is None or len(blocks) != 1:
            return None
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or block is not blocks[0] \
                or len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        n_returns = sum(1 for b in blocks for ins in b.insns
                        if getattr(ins, 'flow_control', None) == FlowControl.RETURN)
        if n_returns != 1:
            return None
        mov, ret = block.insns
        if mov.ip != m.addr or mov.next_ip != ret.ip or ret.ip != lift._cur_ip:
            return None
        if mov.mnemonic != Mnemonic.MOV or mov.op_count != 2 \
                or mov.op0_kind != OpKind.REGISTER \
                or mov.op1_kind not in (OpKind.IMMEDIATE8, OpKind.IMMEDIATE16,
                                        OpKind.IMMEDIATE32) \
                or mov.segment_prefix != IReg.NONE \
                or mov.has_rep_prefix or mov.has_repne_prefix:
            return None
        if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                or ret.segment_prefix != IReg.NONE \
                or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        if mov.op0_register not in (IReg.AL, IReg.AX, IReg.EAX):
            return None
        offset = il.bin.va2off(m.addr)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        native = Decoder(64, il.bin.d[offset:offset + 16], ip=m.addr)
        decoded = (next(native), next(native))
        if any(a != b for a, b in zip(block.insns, decoded)):
            return None
        eh = getattr(il, 'eh_regions', None)
        if eh is not None and eh(m.addr):
            return None
        # gate 3 -- provenance: the printed literal IS the raw immediate the
        # mov wrote, and RAX still holds that one tracked integer Expr.
        imm = int(mov.immediate(1))
        if imm < 0 or int(text) != imm:
            return None
        if getattr(lift, '_return_reg', 'RAX') != 'RAX':
            return None
        value = rv if rv is not None else dict.get(lift.regs, 'RAX')
        if value is None or value is not dict.get(lift.regs, 'RAX') \
                or getattr(value, '_unk', False) or getattr(value, '_no_bind', False) \
                or value.text != text or value.kind != 'int':
            return None
        # gate 4 -- nonzero and unnamed in this enum's OWN member table.
        if imm == 0:
            return None
        em = il.enum_members(rty[0])
        members = tuple(em) if em else ()
        if imm in members:
            return None
        return '(%s)%d' % (name, imm)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


# r25: an R4/R8 all-bits-set bit-pattern return.  This is an ADDITIVE family,
# placed before r23's signed-narrow recovery at the call site even though the
# two native shapes are disjoint (r23 needs a bare two-instruction mov-imm-ret
# into AL/AX/EAX; this one needs a three-instruction stack store + XMM0 load).
# Keeping the order explicit guards against a future widening of r23's shape.
#
# The decision below is the executable twin of validation_reports/r25_scout/
# rule.py.  Its ONLY inputs are this MethodDef's own return metadata, its own
# decoded three-instruction extent and its own printed return literal:
#
#     {ret_te, is_byref, ret_closed, native_shape, imm_bits, body_literal}
#
# No VA, owner identity, method name, source text, sample constant, majority,
# candidate order or owner/fixture identity is consulted.  Every decline path
# returns None, i.e. today's byte-identical spelling.
_NAN_F32_TE, _NAN_F64_TE = 0x0C, 0x0D
_NAN_SHAPE_F32 = 'r4_stack_imm_xmm0_ret'
_NAN_SHAPE_F64 = 'r8_stack_imm_xmm0_ret'
_NAN_ALLOWED_KEYS = frozenset(("ret_te", "is_byref", "ret_closed",
                               "native_shape", "imm_bits", "body_literal"))
_NAN_IMM_KINDS = (OpKind.IMMEDIATE8, OpKind.IMMEDIATE16, OpKind.IMMEDIATE32,
                  OpKind.IMMEDIATE64, OpKind.IMMEDIATE32TO64, OpKind.IMMEDIATE8TO64) \
    if HAVE_ICED else ()


def _nan_signed(bits, width):
    half = 1 << (width - 1)
    return ((bits + half) & ((1 << width) - 1)) - half


def _nan_payload_decision(facts):
    """Mirror of the scout rule: (fires, corrected return line) or decline."""
    if set(facts) != _NAN_ALLOWED_KEYS:
        raise ValueError("rule input dict has forbidden/missing keys")
    te = facts["ret_te"]
    g1 = (te in (_NAN_F32_TE, _NAN_F64_TE)
          and not facts["is_byref"] and facts["ret_closed"])
    want = (_NAN_SHAPE_F32 if te == _NAN_F32_TE else
            _NAN_SHAPE_F64 if te == _NAN_F64_TE else None)
    g2 = facts["native_shape"] == want
    width = 32 if te == _NAN_F32_TE else 64 if te == _NAN_F64_TE else None
    imm = facts["imm_bits"]
    g3 = (width is not None and imm is not None and imm == (1 << width) - 1)
    # The lifter prints a 32-bit immediate as unsigned (4294967295) and a
    # 64-bit one as signed (-1).  Require exactly that literal: no text
    # heuristic, no sample constant and no source spelling.
    expected = None
    if width == 32 and imm is not None and 0 <= imm < (1 << 32):
        expected = imm
    elif width == 64 and imm is not None and 0 <= imm < (1 << 64):
        expected = _nan_signed(imm, 64)
    g4 = expected is not None and facts["body_literal"] == expected
    if not (g1 and g2 and g3 and g4):
        return False, None
    v = _nan_signed(imm, width)
    literal = str(v) + ('L' if width == 64 else '')
    conv = 'Int32BitsToSingle' if width == 32 else 'Int64BitsToDouble'
    return True, 'return System.BitConverter.%s(%s);' % (conv, literal)


def recover_nan_payload_return(lift, text, return_ty, rv=None):
    """Reinterpret an all-ones R4/R8 return as its exact IEEE-754 bits.

    Four gates, all decided from THIS MethodDef's own metadata return type,
    its own decoded three-instruction native extent and its own lifted body:

      1. the return signature is closed R4/R8, not byref, and agrees with the
         return tuple handed to the return emitter;
      2. the decoded extent of THIS MethodDef is exactly
         `mov dword|qword ptr [rsp+disp], imm ; movss|movsd xmm0,[rsp+disp] ;
         ret` -- same slot and width, byte-for-byte identical to the raw binary
         bytes, one block, one exit, no index/segment/REP prefix, no EH pad;
      3. imm is all-ones at the declared width (2^32-1 or 2^64-1);
      4. the body is exactly one `return N;` and N is that immediate's
         width-correct integer spelling.

    Provenance: XMM0 and the stack tile still hold the very `bits` Expr the
    immediate store wrote, not a same-spelling integer or an unknown seed.

    `float.NaN` / `double.NaN` compile but carry DIFFERENT payload bits and are
    explicitly rejected.  The only spelling emitted is a fully qualified
    `System.BitConverter` bit reinterpretation (no `using System;` is assumed),
    proved bit-exact by Roslyn in the scout report.  Disjoint from r19-r24:
    those recoveries either need a different return signature or a different
    native shape.  Every decline path leaves today's spelling byte-identical.
    """
    if not HAVE_ICED or not text or not re.fullmatch(r'-?\d+', str(text)):
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        # gate 1 -- THIS method's own return signature, structurally closed.
        rty = il.types[m.return_type]
        if not isinstance(rty, tuple) or len(rty) != 2 \
                or not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or (rty[1] >> 29) & 1 or (return_ty[1] >> 29) & 1 \
                or m.generic_container != -1:
            return None
        te = il._type_enum(rty)
        if te not in (_NAN_F32_TE, _NAN_F64_TE) \
                or il._type_enum(return_ty) != te:
            return None
        key = il._closed_type_key(rty)
        if key is None or key != il._closed_type_key(return_ty):
            return None
        width = 4 if te == _NAN_F32_TE else 8
        bits = width * 8
        # gate 2 -- one exact three-instruction decoded extent, no second exit.
        blocks = getattr(lift, '_blocks', None)
        if blocks is None or len(blocks) != 1:
            return None
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or block is not blocks[0] \
                or len(block.insns) != 3 or block.bid != 0 or block.preds:
            return None
        n_returns = sum(1 for b in blocks for ins in b.insns
                        if getattr(ins, 'flow_control', None) == FlowControl.RETURN)
        if n_returns != 1:
            return None
        store, load, ret = block.insns
        if store.ip != m.addr or store.next_ip != load.ip \
                or load.next_ip != ret.ip or ret.ip != lift._cur_ip:
            return None
        if store.mnemonic != Mnemonic.MOV or store.op_count != 2 \
                or store.op0_kind != OpKind.MEMORY \
                or store.op1_kind not in _NAN_IMM_KINDS \
                or store.memory_base != IReg.RSP or store.memory_index != IReg.NONE \
                or store.segment_prefix != IReg.NONE \
                or store.has_rep_prefix or store.has_repne_prefix \
                or MemorySizeExt.size(store.memory_size) != width:
            return None
        if load.mnemonic != (Mnemonic.MOVSS if width == 4 else Mnemonic.MOVSD) \
                or load.op_count != 2 \
                or load.op0_kind != OpKind.REGISTER or load.op0_register != IReg.XMM0 \
                or load.op1_kind != OpKind.MEMORY or load.memory_base != IReg.RSP \
                or load.memory_index != IReg.NONE \
                or MemorySizeExt.size(load.memory_size) != width \
                or load.memory_displacement != store.memory_displacement \
                or load.segment_prefix != IReg.NONE \
                or load.has_rep_prefix or load.has_repne_prefix:
            return None
        if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                or ret.segment_prefix != IReg.NONE \
                or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        offset = il.bin.va2off(m.addr)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        span = store.len + load.len + ret.len
        raw = bytes(il.bin.d[offset:offset + span])
        fresh = list(Decoder(64, raw, ip=m.addr))
        if len(fresh) != 3 or any(a != b for a, b in zip(block.insns, fresh)):
            return None
        eh = getattr(il, 'eh_regions', None)
        if eh is not None and eh(m.addr):
            return None
        # gate 3 -- all-ones immediate at the declared width.
        imm = int(store.immediate(1)) & ((1 << bits) - 1)
        if imm != (1 << bits) - 1:
            return None
        # gate 4 -- the printed body literal IS that immediate's spelling.
        literal = imm if width == 4 else _nan_signed(imm, bits)
        if int(text) != literal:
            return None
        # provenance -- the returned value is the stored bit pattern itself.
        if getattr(lift, '_return_reg', 'RAX') != 'XMM0':
            return None
        value = rv if rv is not None else dict.get(lift.regs, 'XMM0')
        if value is None or value is not dict.get(lift.regs, 'XMM0') \
                or getattr(value, '_unk', False) or getattr(value, '_no_bind', False) \
                or value.text != text or value.kind != 'bits':
            return None
        tile = dict.get(lift.regs, '!mem:%d:%d' % (store.memory_displacement, width))
        if tile is None or getattr(tile, '_unk', False) \
                or tile.text != text or tile.kind != 'bits':
            return None
        shape = _NAN_SHAPE_F32 if width == 4 else _NAN_SHAPE_F64
        facts = dict(ret_te=te, is_byref=bool((rty[1] >> 29) & 1),
                     ret_closed=bool(key is not None), native_shape=shape,
                     imm_bits=imm, body_literal=int(text))
        fired, corrected = _nan_payload_decision(facts)
        # `_return_literal_text` returns an EXPRESSION; its caller supplies the
        # `return ` and `;`.  The scout rule spells the whole C# line.
        return corrected[7:-1] if fired else None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


# ---------------------------------------------------------------------------
# r26: one-field value type returned from an exact `mov EAX, imm32 ; ret`.
#
# The decision boundary is the scout's ALLOWED_KEYS (validation_reports/
# r26_scout/rule.py): ONLY this MethodDef's own return metadata, the closed
# metadata reachable from it, its own decoded bytes and its own printed
# literal are inputs.  No VA, owner, fixture, method name, sample constant,
# majority, candidate order or owner identity is consulted.  `_decision`
# below is a verbatim mirror of the scout rule; every decline path returns
# None here, i.e. today's byte-identical spelling.
_MOV_IMM_STRUCT_SHAPE = "mov_eax_imm_ret"
_MOV_IMM_STRUCT_ALLOWED_KEYS = frozenset((
    "ret_te", "ret_closed", "ret_is_vt", "ret_is_enum",
    "ret_generic", "ret_sret", "ret_sf_size", "ret_name",
    "field_count", "field_te", "field_size", "field_closed",
    "field_is_enum", "field_name",
    "ctor_count", "ctor_public_single", "ctor_param_matches_field",
    "implicit_from_imm",
    "native_shape", "imm", "imm_width", "byte_exact",
    "one_block", "one_exit", "no_prefix", "no_eh",
    "body_literal",
))
# CLI scalar element types whose numeric immediate is the field value.  An
# enum field is admitted by the closed+nameable+size gates instead.
_MOV_IMM_STRUCT_SCALAR_TE = frozenset((0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
                                       0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d,
                                       0x12, 0x1c))


def _mov_imm_struct_decision(facts):
    """Exact mirror of the proven scout rule: (fires, expression) or decline."""
    if set(facts) != _MOV_IMM_STRUCT_ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden or missing keys: %r" %
                         (set(facts) ^ _MOV_IMM_STRUCT_ALLOWED_KEYS,))

    # G1 -- own return: closed non-enum VALUETYPE, 4 bytes, not sret/generic.
    g1 = (facts["ret_te"] == 0x11
          and facts["ret_is_vt"] and not facts["ret_is_enum"]
          and facts["ret_closed"] and not facts["ret_generic"]
          and not facts["ret_sret"] and facts["ret_sf_size"] == 4)
    if not g1:
        return False, None

    # G2 -- one byte-exact `mov EAX,imm32 ; ret`, one block/exit, no prefix/EH.
    g2 = (facts["native_shape"] == _MOV_IMM_STRUCT_SHAPE
          and facts["imm_width"] == 4 and facts["byte_exact"]
          and facts["one_block"] and facts["one_exit"]
          and facts["no_prefix"] and facts["no_eh"])
    if not g2:
        return False, None

    # G3 -- exactly one 4-byte closed field, a primitive scalar or enum.
    g3 = (facts["field_count"] == 1 and facts["field_size"] == 4
          and facts["field_closed"]
          and (facts["field_te"] in _MOV_IMM_STRUCT_SCALAR_TE
               or facts["field_is_enum"]))
    if not g3:
        return False, None

    # G4 -- exactly one public closed 1-arg ctor whose parameter is that field.
    g4 = (facts["ctor_count"] == 1 and facts["ctor_public_single"]
          and facts["ctor_param_matches_field"])
    if not g4:
        return False, None

    # G5 -- no user implicit conversion from the immediate's type: otherwise
    # `return N;` already compiles and is value-correct (e.g. FourCC).
    if facts["implicit_from_imm"]:
        return False, None

    # G6 -- the printed literal IS the immediate's 32-bit unsigned spelling.
    imm = facts["imm"]
    if not isinstance(imm, int) or isinstance(imm, bool):
        return False, None
    if not (0 <= imm < (1 << 32)) or facts["body_literal"] != imm:
        return False, None

    arg = ("(%s)%d" % (facts["field_name"], imm)) if facts["field_is_enum"] \
          else ("%d" % imm)
    return True, "new %s(%s)" % (facts["ret_name"], arg)


def recover_mov_imm_struct_return(lift, text, return_ty, rv=None):
    """Wrap a mov-immediate scalar as its one-field struct: `new R(imm)`.

    Today a closed single-field value type returned from an exact
    `mov EAX,imm32 ; ret` leaf prints the bare integer (`return 8;`), a hard
    CS0029/CS0266 because no implicit int -> R conversion exists.  The exact
    same metadata/native proof as the scout family permits the fully qualified
    `new R((Enum)imm)` for an enum field and `new R(imm)` for an integer field.

    All gates are decided from THIS MethodDef's own return metadata (plus the
    closed metadata reachable from it), its own decoded native extent and its
    own printed literal.  Disjoint from r19-r25: r19 needs a memory operand,
    r20-r22 need a zero leaf, r23 needs a signed-integer return, r24 needs an
    enum return and r25 needs the stack/store + XMM0 shape.  Every decline path
    leaves today's spelling byte-identical.
    """
    if not HAVE_ICED or not text or not re.fullmatch(r'-?\d+', str(text)):
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        rty = il.types[m.return_type]
        if not isinstance(rty, tuple) or len(rty) != 2 \
                or not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or (rty[1] >> 29) & 1 or (return_ty[1] >> 29) & 1 \
                or il._type_enum(rty) != 0x11 \
                or il._type_enum(return_ty) != 0x11:
            return None
        key = il._closed_type_key(rty)
        if key is None or key != il._closed_type_key(return_ty) \
                or not 0 <= rty[0] < len(il.meta.typedefs):
            return None
        td = il.meta.typedefs[rty[0]]
        if m.generic_container != -1 or td.generic_container != -1 \
                or not _closed_owner(il, rty[0]) or il.returns_sret(rty):
            return None
        # The spelled return name must be fully qualified and free of generic
        # / array / pointer / byref markers, so no `using` is assumed.
        name = il.type_name(rty)
        if not name or any(c in name for c in '<>?*&[]'):
            return None
        # one instance field; its closed type is the ctor parameter type.
        fields = []
        for fi in il.meta.type_fields(td):
            if not 0 <= fi < len(il.meta.fields):
                return None
            f = il.meta.fields[fi]
            if not field_attrs(il, f) & (FA_STATIC | FA_LITERAL):
                fields.append(f)
        if len(fields) != 1 or not 0 <= fields[0].type < len(il.types):
            return None
        fty = il.types[fields[0].type]
        fkey = il._closed_type_key(fty)
        if fkey is None or fty[1] & (1 << 29):
            return None
        ftdi = lift._td_of(fty)
        ftd = (il.meta.typedefs[ftdi] if ftdi is not None
               and 0 <= ftdi < len(il.meta.typedefs) else None)
        field_is_enum = bool(ftd is not None and ftd.is_enum and ftd.is_valuetype)
        fname = il.type_name(fty)
        if not fname or any(c in fname for c in '<>?*&[]'):
            return None
        # one public closed 1-arg ctor, param exactly the field type; no
        # implicit conversion from that field type to the struct.
        ctors, implicits = [], []
        for cmi in il.meta.type_methods(td):
            if not 0 <= cmi < len(il.meta.methods):
                return None
            cm = il.meta.methods[cmi]
            if cm.name == ".ctor" and not cm.is_static:
                ctors.append(cm)
            if cm.name == "op_Implicit" and cm.is_static:
                implicits.append(cm)
        ctor_public_single = False
        ctor_param_matches = False
        if len(ctors) == 1:
            c = ctors[0]
            cps = il.meta.method_params(c)
            if (c.flags & 7 == 6 and c.generic_container == -1
                    and not c.is_static and len(cps) == 1
                    and 0 <= cps[0].type < len(il.types)
                    and il._closed_type_key(il.types[cps[0].type]) is not None):
                ctor_public_single = True
                ctor_param_matches = (
                    il._closed_type_key(il.types[cps[0].type]) == fkey)
        implicit_from_imm = False
        for c in implicits:
            cps = il.meta.method_params(c)
            if (len(cps) == 1 and 0 <= cps[0].type < len(il.types)
                    and il._closed_type_key(il.types[cps[0].type]) == fkey):
                implicit_from_imm = True
                break
        # exact two-instruction native extent of THIS MethodDef.
        blocks = getattr(lift, '_blocks', None)
        if blocks is None or len(blocks) != 1:
            return None
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or block is not blocks[0] \
                or len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        n_returns = sum(1 for b in blocks for ins in b.insns
                        if getattr(ins, 'flow_control', None) == FlowControl.RETURN)
        if n_returns != 1:
            return None
        mov, ret = block.insns
        if mov.ip != m.addr or mov.next_ip != ret.ip or ret.ip != lift._cur_ip:
            return None
        if mov.mnemonic != Mnemonic.MOV or mov.op_count != 2 \
                or mov.op0_kind != OpKind.REGISTER \
                or mov.op1_kind != OpKind.IMMEDIATE32 \
                or mov.op0_register != IReg.EAX \
                or mov.segment_prefix != IReg.NONE \
                or mov.has_rep_prefix or mov.has_repne_prefix:
            return None
        if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                or ret.segment_prefix != IReg.NONE \
                or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        offset = il.bin.va2off(m.addr)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        raw = bytes(il.bin.d[offset:offset + mov.len + ret.len])
        fresh = list(Decoder(64, raw, ip=m.addr))
        byte_exact = (len(fresh) == 2
                      and all(a == b for a, b in zip(block.insns, fresh)))
        eh = getattr(il, 'eh_regions', None)
        no_prefix = all(i.segment_prefix == IReg.NONE and not i.has_rep_prefix
                        and not i.has_repne_prefix for i in (mov, ret))
        # provenance -- the printed literal IS the decoded immediate and RAX
        # still holds the very Expr the mov wrote (identity, not same spelling).
        imm = int(mov.immediate(1)) & ((1 << 32) - 1)
        if int(text) != imm:
            return None
        if getattr(lift, '_return_reg', 'RAX') != 'RAX':
            return None
        value = rv if rv is not None else dict.get(lift.regs, 'RAX')
        if value is None or value is not dict.get(lift.regs, 'RAX') \
                or getattr(value, '_unk', False) or getattr(value, '_no_bind', False) \
                or value.text != text or value.kind != 'int':
            return None
        facts = dict(
            ret_te=il._type_enum(rty), ret_closed=key is not None,
            ret_is_vt=bool(td.is_valuetype), ret_is_enum=bool(td.is_enum),
            ret_generic=(m.generic_container != -1 or td.generic_container != -1),
            ret_sret=bool(il.returns_sret(rty)),
            ret_sf_size=il._sf_field_size(rty, 0), ret_name=name,
            field_count=len(fields), field_te=il._type_enum(fty),
            field_size=il._sf_field_size(fty, 0), field_closed=fkey is not None,
            field_is_enum=field_is_enum, field_name=fname,
            ctor_count=len(ctors), ctor_public_single=ctor_public_single,
            ctor_param_matches_field=ctor_param_matches,
            implicit_from_imm=implicit_from_imm,
            native_shape=_MOV_IMM_STRUCT_SHAPE, imm=imm, imm_width=4,
            byte_exact=byte_exact, one_block=True, one_exit=(n_returns == 1),
            no_prefix=no_prefix, no_eh=not (eh is not None and eh(m.addr)),
            body_literal=int(text),
        )
        fired, expr = _mov_imm_struct_decision(facts)
        return expr if fired else None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None


# ---------------------------------------------------------------------------
# r27: ELEMENT_TYPE_U8 returned from an exact `mov RAX, imm64 ; ret` leaf.
#
# A method whose OWN metadata return type is closed ELEMENT_TYPE_U8 (0x0b),
# register-returned (not byref, not sret, not generic), and whose decoded extent
# is exactly `mov RAX, imm64 ; ret` with bit 63 of the immediate set, prints
# that value TODAY with its signed-64 spelling (e.g. `return -1;`).  C# has no
# implicit conversion from a negative literal to ulong (hard CS0031), and the
# sign is wrong for the declared unsigned type.  The fix is the exact unsigned
# decimal of THIS instruction's immediate with the `UL` suffix.
#
# The decision below is the executable twin of validation_reports/r27_scout/
# rule.py.  Its ONLY inputs are this MethodDef's own return signature, its own
# decoded native extent and its own printed literal -- the exact ALLOWED_KEYS
# set.  No VA, owner, method name, source text, sample constant, majority,
# candidate order, fixture or owner identity is consulted.  Its TE set
# {U8=0x0b} is disjoint from r23's signed-narrow {I1/I2/I4=0x04/0x06/0x08};
# every earlier recovery declines this signature, and this one declines theirs.
# Every decline path returns None, i.e. today's byte-identical spelling.
_U8_TE = 0x0B
_U8_SHAPE = "mov_rax_imm64_ret"
_U8_ALLOWED_KEYS = frozenset((
    # --- this MethodDef's OWN return signature ---
    "ret_te", "ret_closed", "ret_is_byref", "ret_sret", "ret_generic",
    # --- this MethodDef's OWN decoded native extent ---
    "native_shape", "imm_width", "imm64", "byte_exact", "one_block",
    "one_exit", "no_prefix", "no_eh",
    # --- this MethodDef's OWN lifted body ---
    "body_literal",
))
_U8_IMM_KINDS = (OpKind.IMMEDIATE32TO64, OpKind.IMMEDIATE64) if HAVE_ICED else ()


def _u8_allbits_decision(facts):
    """Verbatim mirror of the proven scout rule: (fires, return line) or decline."""
    if set(facts) != _U8_ALLOWED_KEYS:
        raise ValueError("rule facts have forbidden/missing keys: %r" %
                         (set(facts) ^ _U8_ALLOWED_KEYS,))

    # G1 -- own return signature: closed ELEMENT_TYPE_U8, register-returned,
    # not byref, not sret, not from a generic method.  This is the ONLY gate
    # that separates the witness from its byte-identical long (I8) twin.
    g1 = (facts["ret_te"] == _U8_TE and facts["ret_closed"]
          and not facts["ret_is_byref"] and not facts["ret_sret"]
          and not facts["ret_generic"])
    if not g1:
        return False, None

    # G2 -- one byte-exact `mov RAX, imm64 ; ret`, one block, one exit, no
    # segment/REP prefix, no EH boundary.  imm64 is decoded from THIS method's
    # bytes (iced normalizes a sign-extended imm32 to its full 64-bit value).
    g2 = (facts["native_shape"] == _U8_SHAPE and facts["imm_width"] == 8
          and facts["byte_exact"] and facts["one_block"] and facts["one_exit"]
          and facts["no_prefix"] and facts["no_eh"])
    if not g2:
        return False, None

    # G3 -- bit 63 set: the immediate's signed-64 spelling is negative, hence
    # wrong for an unsigned return.  A positive imm64 already prints its exact
    # unsigned value and needs no change.
    imm = facts["imm64"]
    if (not isinstance(imm, int) or isinstance(imm, bool)
            or not (0 <= imm < (1 << 64)) or imm < (1 << 63)):
        return False, None

    # G4 -- the printed literal IS that immediate's signed-64 spelling (value
    # identity, not a sample constant or source-text lookup).
    signed = imm - (1 << 64)
    if facts["body_literal"] != signed:
        return False, None

    return True, "return %dUL;" % imm


def recover_u8_allbits_return(lift, text, return_ty, rv=None):
    """Spell a high-bit U8 leaf return as its exact unsigned `UL` literal.

    Four decline-by-default gates, all decided from THIS MethodDef's own
    metadata, its own decoded native extent and its own printed return
    literal:

      1. the return signature is closed ELEMENT_TYPE_U8, register-returned,
         not byref, not sret, not generic, and agrees with the emitter's type;
      2. the decoded extent is exactly `mov RAX, imm64 ; ret` -- two
         instructions, byte-for-byte identical to the raw binary, one block,
         one exit, no memory/register operand, prefix or EH boundary;
      3. bit 63 of the decoded immediate is set, so today's signed spelling is
         negative and cannot convert to ulong;
      4. the printed literal IS that immediate's signed-64 spelling and RAX
         still holds the very Expr the mov wrote (identity, not same spelling).

    Disjoint from r19-r26: those need a field load, a zero/reference/char
    return, a signed narrow / enum / float return or a one-field struct.  The
    long twin with the SAME bytes and VA declines at G1 (I8, not U8).  Every
    decline path leaves today's spelling byte-identical.
    """
    if not HAVE_ICED or not text or not re.fullmatch(r'-?\d+', str(text)):
        return None
    try:
        il = lift.il
        m = getattr(lift, '_current_method', None)
        if m is None or not 0 <= m.return_type < len(il.types):
            return None
        rty = il.types[m.return_type]
        if not isinstance(rty, tuple) or len(rty) != 2 \
                or not isinstance(return_ty, tuple) or len(return_ty) != 2 \
                or (rty[1] >> 29) & 1 or (return_ty[1] >> 29) & 1 \
                or m.generic_container != -1:
            return None
        if il._type_enum(rty) != _U8_TE or il._type_enum(return_ty) != _U8_TE:
            return None
        key = il._closed_type_key(rty)
        if key is None or key != il._closed_type_key(return_ty):
            return None
        # gate 2 -- one exact two-instruction decoded extent, one block/exit.
        blocks = getattr(lift, '_blocks', None)
        if blocks is None or len(blocks) != 1:
            return None
        block = getattr(getattr(lift, 'out', None), 'block', None)
        if block is None or block is not blocks[0] \
                or len(block.insns) != 2 or block.bid != 0 or block.preds:
            return None
        n_returns = sum(1 for b in blocks for ins in b.insns
                        if getattr(ins, 'flow_control', None) == FlowControl.RETURN)
        if n_returns != 1:
            return None
        mov, ret = block.insns
        if mov.ip != m.addr or mov.next_ip != ret.ip or ret.ip != lift._cur_ip:
            return None
        if mov.mnemonic != Mnemonic.MOV or mov.op_count != 2 \
                or mov.op0_kind != OpKind.REGISTER \
                or mov.op0_register != IReg.RAX \
                or mov.op1_kind not in _U8_IMM_KINDS \
                or mov.segment_prefix != IReg.NONE \
                or mov.has_rep_prefix or mov.has_repne_prefix:
            return None
        if ret.mnemonic != Mnemonic.RET or ret.op_count != 0 or ret.len != 1 \
                or ret.segment_prefix != IReg.NONE \
                or ret.has_rep_prefix or ret.has_repne_prefix:
            return None
        offset = il.bin.va2off(m.addr)
        if offset is None or not 0 <= offset < len(il.bin.d):
            return None
        span = mov.len + ret.len
        raw = bytes(il.bin.d[offset:offset + span])
        fresh = list(Decoder(64, raw, ip=m.addr))
        byte_exact = (len(fresh) == 2
                      and all(a == b for a, b in zip(block.insns, fresh)))
        eh = getattr(il, 'eh_regions', None)
        no_prefix = all(i.segment_prefix == IReg.NONE and not i.has_rep_prefix
                        and not i.has_repne_prefix for i in (mov, ret))
        # gates 3/4 -- the immediate is read from THIS instruction; the body
        # literal and the tracked RAX value must be that immediate's spelling.
        imm = int(mov.immediate(1)) & ((1 << 64) - 1)
        if getattr(lift, '_return_reg', 'RAX') != 'RAX':
            return None
        value = rv if rv is not None else dict.get(lift.regs, 'RAX')
        if value is None or value is not dict.get(lift.regs, 'RAX') \
                or getattr(value, '_unk', False) or getattr(value, '_no_bind', False) \
                or value.text != text or value.kind != 'int':
            return None
        facts = dict(
            ret_te=il._type_enum(rty), ret_closed=bool(key is not None),
            ret_is_byref=bool((rty[1] >> 29) & 1),
            ret_sret=bool(il.returns_sret(rty)),
            ret_generic=(m.generic_container != -1),
            native_shape=_U8_SHAPE, imm_width=8, imm64=imm,
            byte_exact=byte_exact, one_block=True, one_exit=(n_returns == 1),
            no_prefix=no_prefix, no_eh=not (eh is not None and eh(m.addr)),
            body_literal=int(text),
        )
        fired, corrected = _u8_allbits_decision(facts)
        # `_return_literal_text` returns an EXPRESSION; its caller supplies the
        # `return ` and `;`.  The scout rule spells the whole C# line.
        return corrected[7:-1] if fired else None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, StopIteration):
        return None
