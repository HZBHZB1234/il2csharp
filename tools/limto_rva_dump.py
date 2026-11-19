#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""limto_rva_dump.py -- dump static-array initializer data (RuntimeHelpers.InitializeArray).

Why
---
il2csharp lifts ``RuntimeHelpers.InitializeArray(new int[7], ldtoken <RVA field>)``
as ``... /*unknown*/ default``: the array *length* survives but the RVA field's
bytes do not reach the output.  Those bytes are not lost -- they live in
``global-metadata.dat``'s fieldDefaultValues table -- but mapping an array to its
blob needs the ``ldtoken`` association, which only exists in the cctor's native
code (``mov rdx,[rip+usage-slot]`` -> FieldInfo usage).

This tool decodes a cctor, resolves the metadata usage slots, and prints the
associations + decoded values as JSON.  It is the independent cross-check for the
in-decompiler pass (``il2cpp/rva.py`` + the ``InitializeArray`` fold in
``dec/build.py``).

Usage
-----
    python tools/limto_rva_dump.py --metadata <decrypted global-metadata.dat> \
        --binary <GameAssembly.dll> [--types LimtoBuildPowerDials,LimtoCatalog] \
        [--out dials.json]

Requires iced-x86 (same pin as the decompiler) and the repo's ``il2cpp`` package.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SRC = _HERE.parent
sys.path.insert(0, str(_SRC))
sys.path.insert(0, str(_HERE))

from corpus_common import load  # noqa: E402
from iced_x86 import Decoder, Mnemonic, OpKind, Register  # noqa: E402

from il2cpp.names import repr_f32  # noqa: E402

#: Primitive -> (struct code, formatter). Only types an InitializeArray blob can
#: hold appear here; anything else keeps the field association and a null value.
_PRIMS = {
    "System.Boolean": ("<?", lambda v: "true" if v else "false"),
    "System.Byte": ("<B", str),
    "System.SByte": ("<b", str),
    "System.Char": ("<H", lambda v: "'\\u%04x'" % v),
    "System.Int16": ("<h", str),
    "System.UInt16": ("<H", str),
    "System.Int32": ("<i", str),
    "System.UInt32": ("<I", str),
    "System.Int64": ("<q", str),
    "System.UInt64": ("<Q", str),
    "System.Single": ("<f", repr_f32),
    "System.Double": ("<d", lambda v: repr(v) + "d"),
}

#: C# aliases, so a `typeof(System.Int32[])` element decodes the same way.
_PRIMS.update({
    "bool": _PRIMS["System.Boolean"], "byte": _PRIMS["System.Byte"],
    "sbyte": _PRIMS["System.SByte"], "char": _PRIMS["System.Char"],
    "short": _PRIMS["System.Int16"], "ushort": _PRIMS["System.UInt16"],
    "int": _PRIMS["System.Int32"], "uint": _PRIMS["System.UInt32"],
    "long": _PRIMS["System.Int64"], "ulong": _PRIMS["System.UInt64"],
    "float": _PRIMS["System.Single"], "double": _PRIMS["System.Double"],
})


def _type_size(il, type_index):
    """Byte size of a field's declared type, from the typedef's own name.

    IL2CPP stores ``RuntimeHelpers.InitializeArray`` payloads in a
    ``<PrivateImplementationDetails>.__StaticArrayInitTypeSize=N`` field, so the
    size is in the type name; anything else declines.
    """
    try:
        t = il.types[type_index]
        td = il.td_of_ty(t)
        name = il.meta.typedefs[td].name if td is not None else ""
    except Exception:
        return None
    if not name.startswith("__StaticArrayInitTypeSize="):
        return None
    try:
        return int(name.split("=", 1)[1])
    except ValueError:
        return None


def field_default_bytes(il, field_index):
    """The RVA field's bytes from metadata's fieldDefaultValues blob, or None."""
    meta = il.meta
    dv = meta.field_default_values.get(field_index)
    if not dv:
        return None
    type_index, data_index = dv
    size = _type_size(il, type_index)
    if not size:
        return None
    off = meta.dv_off + data_index
    data = meta.d[off:off + size]
    return data if len(data) == size else None


def decode_values(elem_type, data):
    prim = _PRIMS.get(elem_type)
    if prim is None or data is None:
        return None
    code, fmt = prim
    width = struct.calcsize(code)
    if width == 0 or len(data) % width:
        return None
    vals = struct.unpack("<%d%s" % (len(data) // width, code[1:]), data)
    return [fmt(v) for v in vals]


def _element_of(klass):
    """``typeof(int[])`` -> ``int`` (C# spelling used by the array literal)."""
    if not klass:
        return None
    s = klass
    if s.startswith("typeof(") and s.endswith(")"):
        s = s[7:-1]
    if s.endswith("[]"):
        s = s[:-2]
    return {
        "System.Int32": "int", "System.Single": "float", "System.Boolean": "bool",
        "System.Byte": "byte", "System.SByte": "sbyte", "System.Char": "char",
        "System.Int16": "short", "System.UInt16": "ushort", "System.UInt32": "uint",
        "System.Int64": "long", "System.UInt64": "ulong", "System.Double": "double",
    }.get(s, s)


def _call_name(il, target):
    cands = [c for c in (il.addr_candidates.get(target) or ()) if c[0] == "method"]
    if len(cands) == 1:
        mi = cands[0][1]
        m = il.meta.methods[mi]
        td = il.meta.typedefs[m.declaring]
        return ((td.namespace + ".") if td.namespace else "") + td.name + "." + m.name
    return None


def dump_cctor(il, m):
    """Decode one .cctor and return its InitializeArray records."""
    td = il.meta.typedefs[m.declaring]
    base = m.addr
    code = bytes(il.bin.read(base, 0x4000))
    dec = Decoder(64, code, 0, 0)
    klass = None          # last `mov rcx,[usage]` naming an array type
    length = None         # last `mov edx,imm`
    handle = None         # last `mov rdx,[usage]` naming a FieldInfo
    out = []
    for ins in dec:
        if ins.mnemonic == Mnemonic.MOV and ins.op0_kind == OpKind.REGISTER:
            dst = ins.op0_register
            if ins.op1_kind == OpKind.MEMORY and ins.memory_base == Register.RIP:
                slot = base + ins.ip_rel_memory_address
                usg = il.decode_slot(slot)
                if not usg:
                    continue
                if dst == Register.RDX and usg.get("kind") == 4:
                    handle = usg.get("field")
                elif dst == Register.RCX and usg.get("kind") in (1, 2):
                    klass = usg.get("text")
            elif ins.op1_kind == OpKind.IMMEDIATE32 and dst in (
                    Register.RDX, Register.EDX):
                length = ins.immediate32
        elif ins.mnemonic == Mnemonic.CALL and ins.op0_kind == OpKind.NEAR_BRANCH64:
            # iced reports a branch target relative to the decoder IP; this
            # probe decodes at ip=0, so the method base goes back on.
            name = _call_name(il, base + ins.near_branch_target)
            if name and name.endswith(".InitializeArray") and handle is not None:
                data = field_default_bytes(il, handle)
                fld = il.meta.fields[handle]
                elem = _element_of(klass)
                if data is None:
                    print("   [debug] field=%d token=%#x type=%r dv=%r"
                          % (handle, fld.token, fld.type,
                             il.meta.field_default_values.get(handle)),
                          file=sys.stderr)
                out.append({
                    "field_index": handle,
                    "field_token": hex(fld.token),
                    "array_type": klass,
                    "element_type": elem,
                    "length": length,
                    "data_bytes": data.hex() if data is not None else None,
                    "values": decode_values(elem, data) if (elem and data) else None,
                })
                handle = None
    return td.name, out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", default=str(_SRC))
    ap.add_argument("--metadata", required=True)
    ap.add_argument("--binary", required=True)
    ap.add_argument("--types", default="LimtoBuildPowerDials,LimtoCatalog,"
                                       "LimtoScenarioDials,LimtoEnemyLevelDials,"
                                       "LimtoPackLogic,LimtoRewardLogic")
    ap.add_argument("--out")
    args = ap.parse_args(argv)

    wanted = {t.strip() for t in args.types.split(",") if t.strip()}
    il = load(args.source, args.metadata, args.binary)
    records = {}
    for m in il.meta.methods:
        if m.name != ".cctor" or not m.addr:
            continue
        td = il.meta.typedefs[m.declaring]
        if td.name not in wanted:
            continue
        name, recs = dump_cctor(il, m)
        records[name] = recs
        print("== %s: %d InitializeArray array(s)" % (name, len(recs)), file=sys.stderr)
        for r in recs:
            print("   %-40s %s[%s] %s" % (
                r["field_token"], r["element_type"], r["length"],
                r["values"] if r["values"] is not None else r["data_bytes"]),
                file=sys.stderr)
    text = json.dumps(records, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
