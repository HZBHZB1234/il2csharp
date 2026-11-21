"""Round 10 / t2 pins: foreach enumerator Current is read after MoveNext.

Evidence: survivors fixture, MethodDef 70754 (mi) / VA 0x1803f0f70.
Native order is `call MoveNext; test al; je exit; mov rdi,[rsp+50h]`
(the Current home is read AFTER the successful MoveNext).

Counterexample the pin must reject: the r9 baseline tree
(`_qg_head` @ main c7b78b7, out/survivors-roguelike-kit/head_qg)
emitted, for mi 70754::UpdateSkillEndTime,

    SkillDataSO skillDataSo1 = dictionary3._currentValue;   // before loop
    while (dictionary1.MoveNext())
    {
        if (skillDataSo1.SkillType == AttributeSkill)
        {
            object obj21 = dictionary1.MoveNext();          // extra call
        }
        ...

which skips elements and reads a stale object. The same extra
`X.MoveNext()` statement appeared in >=10 further sites (atlas r9 §2E).

The pin also pins DropBox's faithful duplicate phi accumulation, so a
future "cleanup" that removes the second accumulator fails here.
"""
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

SURVIVORS = "survivors-roguelike-kit"
# mi -> descriptive site in validation_reports/defect-atlas-r9.md §2E
WITNESSES = {
    70056: "StateTransition.cs:208 CheckAndTransition",
    70057: "StateTransition.cs:244 ExitAllTransition",
    69972: "ActionStateNode.cs:117 OnUpdate",
    69977: "ActionStateNode.cs:172 RemoveTransitionsToState",
    69985: "ActionStateNode.cs:293 Clone",
    70449: "RotationAnimationSO.cs:40 OnDisable",
    70754: "SkillManager.cs:243 UpdateSkillEndTime",
    70757: "SkillManager.cs:423 OnCharacterUpgrade",
    70758: "SkillManager.cs:483 OpenTreasurePanel",
    70779: "StageManager.cs:515 PickRandom",
}
DROPBOX_MI = 70119  # DropBox.CreateDropOutGoes (duplicate phi accumulation)
# Non-foreach regression guard (rev-b, survivors c7b78b7 first-500 sweep):
# an earlier phi-liveness draft dropped live back-edge copies in these
# methods and produced unbound obj/num names. The final fix never rewrites
# phi copies, so these declarations must be present again.
UNBOUND_GUARD = {
    17: 'span2;',
    133: 'int num3 = 0;',
    140: 'int num9 = 0;',
}
UNBOUND_FORBIDDEN = {205: 'obj24', 366: 'obj10'}

_MOVE_ASSIGN = re.compile(
    r'^\s*(?:[\w.<>\[\]]+\s+)?[\w.<>\[\]]+\s*=\s*[\w.<>]+\.MoveNext\(\);\s*$')
_CURRENT = re.compile(r'\.(?:_current|_currentValue|Current)\b')
_WHILE_MOVE = re.compile(r'^\s*while\s*\(.*\.MoveNext\(\)')


def _source():
    return Path(os.environ.get('IL2CS_FOREACH_SOURCE', str(ROOT)))


@pytest.fixture(scope='module')
def lifted():
    reg = json.loads((ROOT / 'fixtures' / 'registry.json').read_text(encoding='utf-8'))
    f = reg['fixtures'][SURVIVORS]
    gd = ROOT / f['game_dir']   # fixture data is source-independent
    meta, binary = gd / f['metadata'], gd / f['binary']
    if not meta.exists() or not binary.exists():
        pytest.skip('survivors fixture not installed')
    from corpus_common import load
    src = _source()
    if src.resolve() != ROOT.resolve():
        # pytest's conftest may already have imported the live tree; force a
        # fresh import from the requested source for revert checks.
        for name in list(sys.modules):
            if name == 'il2cpp' or name.startswith('il2cpp.'):
                del sys.modules[name]
        sys.path[:] = [p for p in sys.path
                       if Path(p or '.').resolve() != ROOT.resolve()]
        sys.path.insert(0, str(src))
    il = load(str(src), meta, binary)
    from il2cpp import Decompiler, Lifter
    dec = Decompiler(Lifter(il))
    out = {}
    for mi in tuple(WITNESSES) + (DROPBOX_MI,) + tuple(UNBOUND_GUARD) \
            + tuple(UNBOUND_FORBIDDEN):
        m = next(x for x in il.meta.methods if x.index == mi)
        td = il.meta.typedefs[m.declaring]
        out[mi] = dec.lift_method(m, td)
    return out


@pytest.mark.game
def test_no_extra_move_next_in_foreach_witnesses(lifted):
    for mi, site in WITNESSES.items():
        bad = [(i, s.strip()) for i, s in enumerate(lifted[mi])
               if _MOVE_ASSIGN.match(s)]
        assert not bad, 'mi %d (%s): extra MoveNext assignment %r' % (mi, site, bad[:3])


@pytest.mark.game
def test_current_read_is_inside_the_enumerator_loop(lifted):
    for mi, site in WITNESSES.items():
        body = lifted[mi]
        heads = [i for i, s in enumerate(body) if _WHILE_MOVE.match(s)]
        assert heads, 'mi %d (%s): no MoveNext loop' % (mi, site)
        first = heads[0]
        # Some atlas sites (e.g. mi 69977) only had the extra MoveNext and
        # never read Current; they are covered by the no-extra-call pin.
        if not any(_CURRENT.search(s) for s in body):
            continue
        before = [(i, s.strip()) for i, s in enumerate(body[:first])
                  if _CURRENT.search(s)]
        assert not before, ('mi %d (%s): Current read hoisted before MoveNext: %r'
                            % (mi, site, before[:3]))
        inside = [s for s in body[first:] if _CURRENT.search(s)]
        assert inside, 'mi %d (%s): no Current read in loop' % (mi, site)


@pytest.mark.game
def test_current_refresh_statement_shape(lifted):
    """The two sites whose Current was actually hoisted must now declare the
    element at the top of the loop body, from the loop receiver."""
    for mi, recv in ((70754, 'dictionary1'), (70758, 'dictionary3')):
        body = lifted[mi]
        head = next(i for i, s in enumerate(body) if _WHILE_MOVE.match(s))
        top = body[head + 2] if head + 2 < len(body) else ''
        assert '._currentValue' in top, 'mi %d: first body line %r' % (mi, top)
        assert (recv + '._currentValue') in top, (
            'mi %d: Current must be read from the loop receiver %r, got %r'
            % (mi, recv, top))


@pytest.mark.game
def test_dropbox_duplicate_phi_accumulation_is_faithful(lifted):
    body = lifted[DROPBOX_MI]
    acc = [s.strip() for s in body
           if re.match(r'^\w+\s*=\s*\w+\s*\+\s*\w+\._current\.Percent;\s*$', s.strip())]
    assert len(acc) >= 2, ('mi 70119 DropBox.CreateDropOutGoes: duplicate phi '
                           'accumulation was lost: %r' % acc)
    assert acc[0].split('=', 1)[1] == acc[1].split('=', 1)[1], acc


@pytest.mark.game
def test_non_foreach_unbound_local_regression(lifted):
    """Non-foreach guard required by rev-b: t2 must not drop live phi copies."""
    bad = {}
    for mi, token in UNBOUND_GUARD.items():
        if not any(token in s for s in lifted[mi]):
            bad[mi] = ('missing required declaration', token)
    for mi, token in UNBOUND_FORBIDDEN.items():
        if any(token in s for s in lifted[mi]):
            bad[mi] = ('unexpected unbound local', token)
    assert not bad, 'live phi copies were lost: %r' % bad
