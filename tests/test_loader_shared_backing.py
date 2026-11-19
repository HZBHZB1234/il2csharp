"""Loader-owned shared backing: the recovery arena must share it, not decline.

`dec/entrycapture.py` clones the whole decompiler model once per candidate
method and may only share state that cannot change underneath the attempt.
Three kinds of loader state now qualify, and every one of them was silently
*declined* the first time the loader changed shape -- which turned entry-int32
capture off corpus-wide with no test, crash or gate able to see it:

  * the read-only `mmap` that replaced `open().read()` for large inputs
    (P2a-T1a) -- `ArenaDeclined: unsupported object in attempt state`,
    and `type(backing) is not bytes` in the name-table proof;
  * the packed `array` tables that replaced boxed lists (P2a-T2) --
    `ArenaDeclined: unsupported object in attempt state: array.array`;
  * and now `FrozenArray`, which is how those tables stay safely shareable.

The regression these tests pin is behavioural, not just structural: a mapping
must be as acceptable as `bytes` everywhere a proof assumed "immutable bytes".
"""
import mmap
import os

import pytest

from il2cpp import mmapfile
from il2cpp.common import FrozenArray, frozen_array
from il2cpp.dec.entrycapture import ArenaDeclined, _marker_reservations, _mutable_graph


def test_frozen_array_blocks_every_mutator():
    data = frozen_array('I', [1, 2, 3])
    assert isinstance(data, FrozenArray) and list(data) == [1, 2, 3]
    for mutate in (lambda: data.__setitem__(0, 9),
                   lambda: data.__delitem__(0),
                   lambda: data.append(4),
                   lambda: data.extend([4]),
                   lambda: data.insert(0, 4),
                   lambda: data.pop(),
                   lambda: data.remove(1),
                   lambda: data.reverse(),
                   lambda: data.sort(),
                   lambda: data.__iadd__([4]),
                   lambda: data.__imul__(2),
                   lambda: data.frombytes(b'\0\0\0\0'),
                   lambda: data.fromlist([4]),
                   lambda: data.fromunicode('x')):
        with pytest.raises(TypeError):
            mutate()
    assert list(data) == [1, 2, 3]


def test_frozen_array_builds_from_array_and_numpy_without_changing_bytes():
    import array as _array

    plain = _array.array('Q', [7, 8, 9])
    assert list(frozen_array('Q', plain)) == [7, 8, 9]
    np = pytest.importorskip('numpy')
    view = np.arange(5, dtype='<u4')
    assert list(frozen_array('I', view)) == [0, 1, 2, 3, 4]
    # the buffer path is a byte copy, so the values survive a strided source
    strided = np.arange(10, dtype='<u4')[::2]
    assert list(frozen_array('I', strided)) == [0, 2, 4, 6, 8]


def test_is_read_only_accepts_bytes_and_our_mapping_only(tmp_path):
    path = tmp_path / 'blob.dat'
    path.write_bytes(b'abcdef')
    mapped = mmapfile.map_readonly(path)
    try:
        assert mmapfile.is_read_only(b'abcdef')
        assert mmapfile.is_read_only(mapped)
        assert not mmapfile.is_read_only(bytearray(b'abcdef'))
        assert not mmapfile.is_read_only(memoryview(b'abcdef'))
        foreign = mmap.mmap(os.open(str(path), os.O_RDONLY), 0,
                            access=mmap.ACCESS_READ)
        try:
            # a mapping this module did not create is not provably read-only
            assert not mmapfile.is_read_only(foreign)
        finally:
            foreign.close()
    finally:
        mapped.close()


def test_marker_reservations_accept_a_mapped_name_table(tmp_path):
    names = b'Alpha\0Beta\0Gamma\0'
    path = tmp_path / 'metadata.dat'
    path.write_bytes(names)
    mapped = mmapfile.map_readonly(path)
    try:
        meta = type('Meta', (), {'d': mapped, 'string_off': 0,
                                 'string_size': len(names)})()
        reserved = _marker_reservations(meta, ['int v1 = 0;'])
        assert {'Alpha', 'Beta', 'Gamma'} <= reserved
    finally:
        mapped.close()


def test_marker_reservations_still_reject_mutable_backing(tmp_path):
    names = bytearray(b'Alpha\0Beta\0')
    meta = type('Meta', (), {'d': names, 'string_off': 0,
                             'string_size': len(names)})()
    with pytest.raises(ArenaDeclined):
        _marker_reservations(meta, [])


def test_arena_shares_a_mapping_and_a_frozen_table(tmp_path):
    path = tmp_path / 'blob.dat'
    path.write_bytes(b'x' * 64)
    mapped = mmapfile.map_readonly(path)
    table = frozen_array('I', [1, 2, 3])
    try:
        memo = {}
        mutable = _mutable_graph((mapped, table), immutable_memo=memo)
        assert mutable == {}
        assert memo[id(mapped)] is mapped
        assert memo[id(table)] is table
    finally:
        mapped.close()


def test_arena_copies_a_plain_mutable_array_instead_of_declining():
    import array as _array

    # A mutable array is model state the arena must COPY; it must never be
    # shared (that is what disabled entry capture when the loader tables became
    # plain arrays) and must never abort the attempt either.
    memo = {}
    plain = _array.array('I', [1, 2])
    mutable = _mutable_graph((plain,), immutable_memo=memo)
    assert mutable.get(id(plain)) is plain
    assert id(plain) not in memo
