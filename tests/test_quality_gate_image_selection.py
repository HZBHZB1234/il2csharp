"""Portable pins for r14-t1: compile the WHOLE emitted image, not a slice.

No Roslyn, no game fixture, no built tree: synthetic .cs file sets reproduce
the section-vs-image distinction that produced the misleading r13 215/336
binding numbers.  `compile_gate.run_gate` is stubbed where a compile would be
invoked, so these pins only measure the gate's selection and reference logic.
"""
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

import compile_gate  # noqa: E402
import fixtures  # noqa: E402
import quality_gate  # noqa: E402


def _write(path, text='class X {}\n'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


def _synthetic_tree(tmp_path):
    """AlphaImage: 5-file deep slice, 2 root files, 1 sibling = 8 image files."""
    tree = tmp_path / 'tree'
    for i in range(5):
        _write(tree / 'AlphaImage' / 'Deep' / ('S%d.cs' % i))
    _write(tree / 'AlphaImage' / '__SharedBodyStubs.cs')
    _write(tree / 'AlphaImage' / 'RootType.cs')
    _write(tree / 'AlphaImage' / 'Sibling' / 'SiblingType.cs')
    _write(tree / 'BetaImage' / 'Tiny.cs')
    return tree


def _fake_build(tmp_path, image='AlphaImage'):
    build = tmp_path / 'build'
    managed = build / 'Fake_BackUpThisFolder_ButDontShipItWithYourGame' / 'Managed'
    for name in (image + '.dll', 'UnityEngine.CoreModule.dll', 'mscorlib.dll'):
        p = managed / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'MZ')
    return build


def test_select_compile_target_picks_image_root_not_deepest_slice(tmp_path):
    tree = _synthetic_tree(tmp_path)
    target = quality_gate.select_compile_target(str(tree))
    assert target is not None
    # The old gate compiled this deepest directory (5 sources) and therefore
    # excluded every root helper and sibling namespace.
    assert target['selected_dir'] == 'AlphaImage/Deep'
    assert target['selected_files'] == 5
    assert target['image'] == 'AlphaImage'
    assert target['image_files'] == 8
    assert os.path.normcase(os.path.abspath(target['compile_root'])) == \
        os.path.normcase(os.path.abspath(str(tree / 'AlphaImage')))
    compiled = {os.path.basename(p) for p in compile_gate.iter_sources(
        target['compile_root'])}
    assert '__SharedBodyStubs.cs' in compiled
    assert 'SiblingType.cs' in compiled
    assert 'Tiny.cs' not in compiled  # a different image is never pulled in


def test_select_compile_target_tie_break_is_deterministic(tmp_path):
    tree = tmp_path / 'tree'
    _write(tree / 'ZImage' / 'Deep' / 'A.cs')
    _write(tree / 'AImage' / 'Deep' / 'A.cs')
    target = quality_gate.select_compile_target(str(tree))
    assert target['image'] == 'AImage'
    assert target['selected_dir'] == 'AImage/Deep'


def test_select_compile_target_no_sources(tmp_path):
    assert quality_gate.select_compile_target(str(tmp_path)) is None
    empty = tmp_path / 'empty'
    empty.mkdir()
    assert quality_gate.select_compile_target(str(empty)) is None


def test_image_refs_exclude_own_dll_for_honest_floor(tmp_path, monkeypatch):
    build = _fake_build(tmp_path)
    monkeypatch.setattr(fixtures, 'resolve',
                        lambda fid: types.SimpleNamespace(game_dir=str(build)))
    refs = quality_gate.image_refs('synthetic', 'AlphaImage')
    names = {os.path.basename(p).casefold() for p in refs}
    assert len(refs) == 2
    assert 'alphaimage.dll' not in names  # never resolve a name we failed to emit
    assert 'unityengine.coremodule.dll' in names


def test_compile_section_compiles_image_root_with_honest_refs(tmp_path, monkeypatch):
    tree = _synthetic_tree(tmp_path)
    build = _fake_build(tmp_path)
    monkeypatch.setattr(fixtures, 'resolve',
                        lambda fid: types.SimpleNamespace(game_dir=str(build)))
    seen = {}

    def fake_run_gate(root, **kwargs):
        seen['root'] = root
        seen['kwargs'] = kwargs
        return {'syntax': 0, 'binding': 7, 'top': [], 'files': 8}

    monkeypatch.setattr(compile_gate, 'run_gate', fake_run_gate)
    rep = quality_gate.compile_section(str(tree), 'synthetic')

    assert os.path.normcase(os.path.abspath(seen['root'])) == \
        os.path.normcase(os.path.abspath(str(tree / 'AlphaImage')))
    assert seen['kwargs']['assembly_name'] == 'AlphaImage'
    own = [p for p in seen['kwargs']['refs']
           if os.path.basename(p).casefold() == 'alphaimage.dll']
    assert own == []
    assert rep['image'] == 'AlphaImage'
    assert rep['compiled_files'] == 8
    assert rep['selected_files'] == 5
    assert rep['selected_dir'] == 'AlphaImage/Deep'
    assert rep['original_dll_in_refs'] is False
    assert rep['syntax'] == 0 and rep['binding'] == 7
    assert 'whole emitted image' in rep['note']
    assert 'original AlphaImage.dll EXCLUDED from refs' in rep['note']


def test_compile_section_without_fixture_records_no_syntax(tmp_path, monkeypatch):
    tree = _synthetic_tree(tmp_path)
    calls = []
    monkeypatch.setattr(compile_gate, 'run_gate',
                        lambda root, **kw: calls.append(root) or {'syntax': 0})
    rep = quality_gate.compile_section(str(tree))
    assert rep['syntax'] is None
    assert 'no managed reference closure' in rep['note']
    assert calls == []  # never compile an unreferenced tree


def test_compile_section_no_sources_and_artifact_subtraction(tmp_path, monkeypatch):
    tree = tmp_path / 'tree'
    tree.mkdir()
    assert quality_gate.compile_section(str(tree))['note'] == 'no .cs files'
    _write(tree / 'AlphaImage' / 'A.cs')
    build = _fake_build(tmp_path)
    monkeypatch.setattr(fixtures, 'resolve',
                        lambda fid: types.SimpleNamespace(game_dir=str(build)))
    monkeypatch.setattr(
        compile_gate, 'run_gate',
        lambda root, **kw: {'syntax': 5, 'binding': 2,
                            'top': [('CS1069', 3), ('CS8701', 2)]})
    rep = quality_gate.compile_section(str(tree), 'synthetic')
    assert rep['syntax'] == 2
    assert '3 CS1069' in rep['note']
