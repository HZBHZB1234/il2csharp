"""Round 9 (t24) adversarial review of the nested-visibility owner rule.

Reviewer-written, independent of t15's pins. The predicate under test is
`_sf_type_visible(td_idx, body)` in `il2cpp/dec/textpass.py`: for a nested
type, its visibility is a MEMBER attribute of its OWNER TypeDef, so the check
must run `_sf_accessible(owner, bits, body)` and not against the nested row.

The pins below use real unitask metadata and record the actual decl_td passed
to `_sf_accessible`, so a stub that hard-codes the True/False answer fails.
"""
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


def _dec(il):
    return Decompiler(Lifter(il))


# --------------------------------------- 1. the two real witnesses, by source


def test_two_witnesses_owner_true_unrelated_false_and_the_owner_is_checked(
        unitask_il):
    """td51 NestedPrivate/owner52 and td1701 NestedFamily/owner1702: True from
    the owner, False from an unrelated body; and the recorded accessibility
    call names the OWNER as decl_td, never the nested row (anti-stub)."""
    meta = unitask_il.meta
    for nested, owner, bits in ((51, 52, 3), (1701, 1702, 4)):
        assert meta.typedefs[nested].flags & 7 == bits
        d = _dec(unitask_il)
        assert d._sf_td_owner(nested) == owner
        calls = []
        original = d._sf_accessible

        def recording(decl_td, member_bits, body, _orig=original,
                      _calls=calls):
            _calls.append((decl_td, member_bits, body))
            return _orig(decl_td, member_bits, body)

        d._sf_accessible = recording
        assert d._sf_type_visible(nested, owner) is True, nested
        assert calls, nested
        assert any(c[0] == owner for c in calls), (nested, calls)
        assert not any(c[0] == nested for c in calls), (nested, calls)
        assert d._sf_type_visible(nested, 20) is False, nested


def test_owner_rule_is_not_reachable_by_the_old_predicate(unitask_il):
    """The pre-t15 predicate answered False for BOTH witnesses from the owner.
    This is the source-level revert direction: the old function is defined
    here verbatim and evaluated on the same real metadata."""
    meta = unitask_il.meta

    def old(self, td_idx, body, depth=0):
        if td_idx is None or body is None or depth > 32:
            return False
        try:
            bits = meta.typedefs[td_idx].flags & 7
        except Exception:
            return False
        m = {0: 3, 1: 6, 2: 6, 3: 1, 4: 4, 5: 3, 6: 2, 7: 5}.get(bits)
        if m is None or not self._sf_accessible(td_idx, m, body):
            return False
        if bits >= 2:
            owner = self._sf_td_owner(td_idx)
            return owner is not None and old(self, owner, body, depth + 1)
        return True

    d = _dec(unitask_il)
    for nested, owner in ((51, 52), (1701, 1702)):
        assert old(d, nested, owner) is False, nested
        assert d._sf_type_visible(nested, owner) is True, nested


# --------------------------- 2. dangerous direction and C# compiler evidence


def test_roslyn_6_0_428_confirms_the_two_shapes_and_the_control():
    """SDK 6.0.428 / C# 10: nested-private/family from owner compiles (exit
    0); the same private nested type from an unrelated body is CS0122."""
    import os
    import subprocess
    import tempfile

    csc = Path(r'C:\Program Files\dotnet\sdk\6.0.428\Roslyn\bincore\csc.dll')
    refs = Path(r'C:\Program Files\dotnet\packs\Microsoft.NETCore.App.Ref'
                r'\6.0.36\ref\net6.0')
    if not csc.is_file() or not refs.is_dir():
        pytest.skip('SDK 6.0.428 Roslyn / net6.0 refs not installed')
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
    with tempfile.TemporaryDirectory(prefix='t24_nested_') as tmp:
        for name, src in (('good', good), ('bad', bad)):
            cs = Path(tmp) / (name + '.cs')
            cs.write_text(src, encoding='utf-8')
            cmd = ['dotnet', str(csc), '/nologo', '/target:library',
                   '/langversion:10', '/utf8output',
                   '/out:' + str(Path(tmp) / (name + '.dll'))] \
                + ['/r:' + str(p) for p in sorted(refs.glob('*.dll'))] \
                + [str(cs)]
            pr = subprocess.run(cmd, capture_output=True, env=env, timeout=120)
            out = (pr.stdout + pr.stderr).decode('utf-8', 'replace')
            if name == 'good':
                assert pr.returncode == 0, out[:400]
            else:
                assert pr.returncode == 1 and 'CS0122' in out, out[:400]


# ----------------------------- 3. population arithmetic, checked as metadata


def test_six_auto_property_backing_rows_exist_and_hide_their_raw_names(
        unitask_il):
    """The 13-vs-7 unitask gap is exactly the six auto-property backing rows
    on Unity.Properties.TypeTraits<T> (td 5044): storage spelling is a plain
    name in the swallowed metric, raw `<X>k__BackingField` is invisible to the
    raw-name census."""
    from il2cpp.csharp import FA_LITERAL, FA_STATIC, field_attrs
    from il2cpp.runtime.fields import _storage_name

    il = unitask_il
    d = _dec(il)
    meta = il.meta
    surf = d._sf_type_surface()
    owner = d._td_idx_unique_by_name('System.Type')
    delimiter = d._td_idx_unique_by_name('Unity.Properties.TypeTraits`1')
    assert delimiter == 5044, delimiter
    swallowed, raw_rows = set(), set()
    for i, td in enumerate(meta.typedefs):
        for k in range(td.field_count):
            fi = td.field_start + k
            if not (0 <= fi < len(meta.fields)):
                continue
            f = meta.fields[fi]
            raw = d._nm(meta, f.name)
            spelled = d._nm(meta, _storage_name(il, fi))
            attrs = field_attrs(il, f)
            if not (attrs & FA_STATIC) or (attrs & FA_LITERAL):
                continue
            if spelled in surf:
                swallowed.add((spelled, i, fi))
            if i == owner and raw in surf:
                raw_rows.add((raw, fi))
    six = sorted((s, i, fi) for s, i, fi in swallowed
                 if i == delimiter and '<' in d._nm(meta, meta.fields[fi].name))
    assert len(six) == 6, six
    assert {s for s, _, _ in six} == {
        'IsAbstract', 'IsArray', 'IsEnum', 'IsInterface', 'IsPrimitive',
        'IsValueType'}, six
    for spelled, td_i, fi in six:
        raw = d._nm(meta, meta.fields[fi].name)
        assert 'k__BackingField' in raw and raw not in surf, (spelled, raw)
        assert spelled in surf and (spelled, td_i, fi) not in \
            [(r, owner, f) for r, f in raw_rows]
    swallowed_names = {s for s, _, _ in swallowed}
    raw_names = {r for r, _ in raw_rows}
    assert len(swallowed_names) == 13
    assert len(swallowed_names & raw_names) == 7
    assert len(swallowed_names - raw_names) == 6
    assert swallowed_names - raw_names == {
        'IsAbstract', 'IsArray', 'IsEnum', 'IsInterface', 'IsPrimitive',
        'IsValueType'}


@pytest.mark.game('survivors-roguelike-kit')
def test_carried_correction_mi2814_gains_the_static_field_spelling(
        game_paths):
    """The carried t4 correction: survivors mi 2814 (td 323 = System.Type)
    emits three static-field spellings in-process; the --only Assembly-CSharp
    tree is nevertheless unchanged because mscorlib is not emitted there."""
    import sys
    sys.path.insert(0, str(_ROOT / 'tools'))
    from corpus_common import load
    il = load('.', *game_paths)
    m = il.meta.methods[2814]
    assert m.declaring == 323
    lines = Decompiler(Lifter(il)).lift_method(
        m, il.meta.typedefs[m.declaring])
    hits = [s.strip() for s in lines if 'System.Type.s_defaultBinder' in s]
    assert len(hits) == 3, hits
    # the tree half of the correction is measured separately: the
    # --only Assembly-CSharp build has no mscorlib/System/Type.cs at all.
