"""t15: nested-type visibility belongs to the OWNER, not the nested row.

ECMA-335 II.23.1.15's nested visibility (NestedPrivate / NestedFamily / ...)
is a member attribute of the enclosing TypeDef. `_sf_type_visible` used to
run `_sf_accessible(td_idx, bits, body)` with the NESTED row as decl_td, which
answers "may this body read a member OF the nested type" and over-declined a
nested type named from its own enclosing body. This file re-lifts the two
real unitask witnesses the review named and checks the fact against the
fixture metadata, then shows the recovered spelling compiles with the real
Roslyn (SDK 6.0.428 / C# 10).

No stub rows and no fabricated nested types: every fact is read from the
fixture's own TypeDef table.
"""
import os
import sys
from pathlib import Path

import pytest

from il2cpp import Decompiler, Lifter
from il2cpp.dec import textpass as tp

_ROOT = Path(__file__).resolve().parents[1]
_IL_CACHE = {}


@pytest.fixture
def unitask_il(game_paths):
    key = tuple(game_paths)
    if key not in _IL_CACHE:
        sys.path.insert(0, str(_ROOT / 'tools'))
        from corpus_common import load
        _IL_CACHE[key] = load('.', *game_paths)
    return _IL_CACHE[key]


def _old_visible(self, td_idx, body, depth=0):
    """The pre-t15 predicate, on the SAME real metadata (fail-if-reverted)."""
    if td_idx is None or body is None or depth > 32:
        return False
    try:
        bits = self.L.meta.typedefs[td_idx].flags & 7
    except Exception:
        return False
    as_member = {0: 3, 1: 6, 2: 6, 3: 1, 4: 4, 5: 3, 6: 2, 7: 5}.get(bits)
    if as_member is None or not self._sf_accessible(td_idx, as_member, body):
        return False
    if bits >= 2:
        owner = self._sf_td_owner(td_idx)
        return owner is not None and _old_visible(self, owner, body, depth + 1)
    return True


@pytest.mark.game('unitask')
def test_real_nested_private_and_family_types_are_visible_from_the_owner(
        unitask_il, monkeypatch):
    """unitask td 51 `.AttrListImpl` is NestedPrivate (bits 3) owned by
    td 52 `Mono.Xml.SmallXmlParser`; td 1701 `.TextValueInput` is
    NestedFamily (bits 4) owned by td 1702 `TextValueField<T>`. Both are
    legal from the enclosing body and the fix must admit them.
    """
    meta = unitask_il.meta
    dec = Decompiler(Lifter(unitask_il))
    for nested, owner, bits in ((51, 52, 3), (1701, 1702, 4)):
        row = meta.typedefs[nested]
        assert row.flags & 7 == bits, (nested, row.flags)
        assert dec._sf_td_owner(nested) == owner, (nested, owner)
        assert dec._sf_type_visible(nested, owner) is True, nested
    # ... and not from an unrelated body: the fix ADMITS, it does not widen
    assert dec._sf_type_visible(51, 20) is False
    assert dec._sf_type_visible(1701, 20) is False
    monkeypatch.setattr(tp._TextPassMixin, '_sf_type_visible', _old_visible)
    for nested, owner in ((51, 52), (1701, 1702)):
        assert Decompiler(Lifter(unitask_il))._sf_type_visible(
            nested, owner) is False, nested      # fail-if-reverted reason


@pytest.mark.game('unitask')
def test_roslyn_6_0_428_proves_both_nested_shapes_legal():
    """The reviewer's compiler, not a shape argument: csc.dll from SDK
    6.0.428 with /langversion:10 compiles the two nested-from-owner spellings
    with exit 0, and a private nested type from an UNRELATED body fails
    CS0122. Skips only when that exact SDK is absent.
    """
    import subprocess
    import tempfile

    csc = Path(r'C:\Program Files\dotnet\sdk\6.0.428\Roslyn\bincore\csc.dll')
    refroot = Path(r'C:\Program Files\dotnet\packs\Microsoft.NETCore.App.Ref'
                   r'\6.0.36\ref\net6.0')
    if not csc.is_file() or not refroot.is_dir():
        pytest.skip('SDK 6.0.428 Roslyn / net6.0 refs not installed')
    assert csc.is_file()                    # find_csc(explicit=...) identity
    refs = ['/r:' + str(p) for p in sorted(refroot.glob('*.dll'))]
    good = '''
namespace N {
  public class SmallXmlParser {
    private class AttrListImpl { }
    public object Read() { return new AttrListImpl(); }
  }
  public class TextValueField<T> {
    protected class TextValueInput { }
    public object Read() { return new TextValueInput(); }
  }
}
'''
    bad = '''
namespace N {
  public class Holder { private class AttrListImpl { } }
  public class Unrelated {
    public object Read() { return new Holder.AttrListImpl(); }
  }
}
'''
    env = dict(os.environ, VSLANG='1033', DOTNET_CLI_UI_LANGUAGE='en')
    with tempfile.TemporaryDirectory(prefix='t15_nested_') as d:
        for name, src in (('good', good), ('bad', bad)):
            cs = Path(d) / (name + '.cs')
            cs.write_text(src, encoding='utf-8')
            cmd = ['dotnet', str(csc), '/nologo', '/target:library',
                   '/langversion:10', '/utf8output',
                   '/out:' + str(Path(d) / (name + '.dll'))] + refs + [str(cs)]
            pr = subprocess.run(cmd, capture_output=True, env=env, timeout=120)
            text = (pr.stdout + pr.stderr).decode('utf-8', 'replace')
            if name == 'good':
                assert pr.returncode == 0, text[:500]
            else:
                assert pr.returncode == 1 and 'CS0122' in text, text[:500]


@pytest.mark.game('unitask')
def test_no_newly_admitted_site_on_either_fixture(unitask_il, monkeypatch):
    """Direction-of-risk census: every method whose declaring type can name
    System.Type's own private static field (the only row that reaches the
    visibility clause) is lifted with both predicates. No line changes:
    newly admitted sites = 0 on unitask, LOST = 0.
    """
    meta = unitask_il.meta
    dec = Decompiler(Lifter(unitask_il))
    tdx = dec._td_idx_unique_by_name('System.Type')
    cands = [m for m in meta.methods
             if m.addr and (m.declaring == tdx or
                            dec._sf_nested_inside(m.declaring, tdx))]
    assert len(cands) > 100
    new_bodies = {m.index: [l.strip() for l in
                            dec.lift_method(m, meta.typedefs[m.declaring])]
                  for m in cands}                 # BEFORE the patch
    monkeypatch.setattr(tp._TextPassMixin, '_sf_type_visible', _old_visible)
    changed = []
    for m in cands:
        old = [l.strip() for l in Decompiler(Lifter(unitask_il)).lift_method(
            m, meta.typedefs[m.declaring])]
        if old != new_bodies[m.index]:
            changed.append((m.index, meta.typedefs[m.declaring].name,
                            hex(m.addr)))
    assert changed == [], changed
