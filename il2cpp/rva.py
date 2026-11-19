"""Static-array initializer data for ``RuntimeHelpers.InitializeArray``.

IL2CPP materializes a static array literal as::

    newarr int[7]
    dup
    ldtoken <PrivateImplementationDetails>.__StaticArrayInitTypeSize=28 <hash>
    call RuntimeHelpers.InitializeArray(Array, RuntimeFieldHandle)

``ldtoken`` reaches the binary as a metadata-usage cell naming the FieldInfo
(kind 4), so the lifter can attach the field index to the handle value.  The
field's bytes are in ``global-metadata.dat``'s ``fieldDefaultValues`` blob: for
a ``__StaticArrayInitTypeSize=N`` field the record is ``(type index, data
index)`` and the payload is exactly N bytes.

This module is the single place that knows that layout.  Decline-by-default:
a missing row, an unnameable size or a byte-count mismatch returns ``None`` and
the caller keeps the honest marker instead of inventing values.
"""
import struct

from il2cpp.names import repr_f32

__all__ = ['field_default_bytes', 'array_literal', 'PRIMS']


def _field_type_size(il, type_index):
    """``N`` from the field type's ``__StaticArrayInitTypeSize=N`` typedef."""
    meta = getattr(il, 'meta', None)
    try:
        t = il.types[type_index]
        td = il.td_of_ty(t)
        name = meta.typedefs[td].name if td is not None else ''
    except Exception:
        return None
    if not name.startswith('__StaticArrayInitTypeSize='):
        return None
    try:
        return int(name.split('=', 1)[1])
    except (IndexError, ValueError):
        return None


def field_default_bytes(il, field_index):
    """The RVA field's payload from ``fieldDefaultValues``, or ``None``."""
    meta = getattr(il, 'meta', None)
    if meta is None or not (0 <= field_index < len(meta.fields)):
        return None
    dv = meta.field_default_values.get(field_index)
    if not dv:
        return None
    type_index, data_index = dv
    size = _field_type_size(il, type_index)
    if not size:
        return None
    off = meta.dv_off + data_index
    data = meta.d[off:off + size]
    return data if len(data) == size else None


#: C# element spelling -> (struct code, formatter).  Both the primitive alias
#: and the metadata spelling are accepted; ``il2cpp`` renders primitive arrays
#: with the alias, but a metadata-named array must not lose its values.
PRIMS = {
    'bool': ('<?', lambda v: 'true' if v else 'false'),
    'System.Boolean': ('<?', lambda v: 'true' if v else 'false'),
    'byte': ('<B', str), 'System.Byte': ('<B', str),
    'sbyte': ('<b', str), 'System.SByte': ('<b', str),
    'short': ('<h', str), 'System.Int16': ('<h', str),
    'ushort': ('<H', str), 'System.UInt16': ('<H', str),
    'int': ('<i', str), 'System.Int32': ('<i', str),
    'uint': ('<I', str), 'System.UInt32': ('<I', str),
    'long': ('<q', str), 'System.Int64': ('<q', str),
    'ulong': ('<Q', str), 'System.UInt64': ('<Q', str),
    'float': ('<f', repr_f32), 'System.Single': ('<f', repr_f32),
    'double': ('<d', lambda v: repr(v) + 'd'), 'System.Double': ('<d', lambda v: repr(v) + 'd'),
}


def array_literal(il, field_index, element_text, length):
    """``new T[n] { ... }`` for one InitializeArray site, or ``None``.

    ``element_text``/``length`` come from the allocation the call initializes
    (``new int[7]`` -> ``('int', 7)``); the payload must match them exactly.
    """
    if not element_text or not isinstance(length, int) or length <= 0:
        return None
    prim = PRIMS.get(element_text)
    if prim is None:
        return None
    code, fmt = prim
    width = struct.calcsize(code)
    data = field_default_bytes(il, field_index)
    if data is None or len(data) != width * length:
        return None
    try:
        vals = struct.unpack('<%d%s' % (length, code[1:]), data)
    except struct.error:
        return None
    return 'new %s[%d] { %s }' % (element_text, length,
                                  ', '.join(fmt(v) for v in vals))
