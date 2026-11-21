"""The optional Rust image-name scan must find exactly Python's byte hits.

`runtime/registration.py` keeps its `mmap.find` loop as the fallback; the
kernel is used only for the first, cheap step of `find_registrations`. These
tests pin the byte-level contract and compare the resulting candidate VAs on
a real fixture.
"""
import pytest

from il2cpp import native_ext

kernel = native_ext.load('namescan')
pytestmark = pytest.mark.skipif(kernel is None,
                                reason='native/namescan is not built')


def python_hits(data, names):
    out = []
    for k, nm in enumerate(names):
        pos = 0
        while True:
            i = data.find(nm, pos)
            if i < 0:
                break
            out.append((i, k))
            pos = i + 1          # overlapping hits are kept by both sides
    return out


def test_scan_all_matches_python_find():
    data = b'abc\0xxabc\0abcabc\0\0z'
    names = [b'abc\0', b'abcabc\0', b'zz\0', b'\0', b'z']
    assert sorted(kernel.scan_all(data, names)) == sorted(python_hits(data, names))


def test_empty_and_absent_patterns():
    data = b'some binary bytes\0'
    assert kernel.scan_all(data, [b'absent\0', b'']) == python_hits(data, [b'absent\0', b''])


@pytest.mark.game('limbus')
def test_candidate_name_vas_match_python(raw_game_decompiler):
    il, _ = raw_game_decompiler
    names = [(img.name + '\0').encode() for img in il.meta.images]
    data = il.bin.d

    def vas(hits):
        out = set()
        for off, _k in hits:
            va = il._off2va(off)
            if va is not None:
                out.add(va)
        return out

    assert vas(kernel.scan_all(data, names)) == vas(python_hits(data, names))
