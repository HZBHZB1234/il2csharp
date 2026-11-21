"""r10-a1 pin: native-proven async hoist-field binding (main c7b78b7).

Source identity: main @ c7b78b723db5f8b3534e1a6f8214c7b5e9afe7a1;
witnesses are in the local, git-ignored `unitask` fixture (metadata v31,
Unity 2022.3.39f1).  The three native windows were re-read from that
fixture's GameAssembly.dll (head_qg tree, same commit):

  * mi 30471, `SandboxMain.<FooAsync>d__6.MoveNext`, VA 0x18029fcf0:
      0x18029fecf  mov esi,[rdi+20h]     ; <loop>5__2
      0x18029fefa  mov edx,esi
      0x18029ffxx  call DelayFrame
    metadata rows: `<>t__builder` @ 0x18 (native 0x8, size 0x18),
    `<loop>5__2` @ 0x30 (native 0x20, size 4).  Native 0x20 is the SECOND
    row, not the builder's tail.  Pre-fix: `DelayFrame(this.<>t__builder,
    ...)`; post-fix: `DelayFrame(this.<loop>5__2, ...)`.

  * mi 30314, `ExceptionExamples.<SleepAndReturnTrue>d__3.MoveNext`, VA
    0x1802a4600: 0x1802a4673 `mov edx,[rdi+20h]` (= `taskIndex`, row 0x30),
    then `call SetResult`.  Pre-fix: `SetResult(this.<>t__builder)`;
    post-fix: `SetResult(this.taskIndex)`.

  * mi 19858, `CancellationTokenExtensions.<ToCancellationTokenCore>d__6.
    MoveNext`, VA 0x180f4cbb0: 0x180f4cc5a `mov rcx,[rbx+20h]`
    (= `cts`, row 0x30); `task` is row 0x20 (native 0x10).  Pre-fix:
    `obj23.task.source.Cancel()`; post-fix: `obj23.cts.Cancel()`.

The field-offset <-> metadata-field-name proof is the row's own
`field_offsets` entry minus the 0x10 boxed header for a value type.  A row
may claim a load only when the normalized displacement starts at that row
and fits in that row's own size.

HYPOTHETICAL COUNTEREXAMPLE this pin family also pins: a 4-byte load at
native 0x24 -- padding after the hoist row (native 0x20 / metadata 0x30)
and before `<>u__1` (native 0x28).  Normalized 0x34 lies in NO row's byte
range, so `_aggregate_load` must DECLINE (raw deref survives); it must not
invent a field name.  The pre-fix code named the builder's tail there,
because its un-normalized 0x24 still fell inside the builder's metadata
range 0x18..0x30.  `test_padding_load_declines` exercises that exact shape.

Four of the five tests here are revert detectors: they FAIL when the
`_nat` normalization in `il2cpp/lifter/aggregates.py::_aggregate_load`
is reverted (verified by loading an otherwise-identical source copy with
only that change undone).  `test_field_offset_metadata_name_proof` is the
fifth: it pins the source-independent metadata prerequisite (the field
rows and their offsets), so it passes on both sides by design.
"""
import pytest
from types import SimpleNamespace
from iced_x86 import MemorySize, Register as IReg

from il2cpp.expr import Expr

pytestmark = pytest.mark.game("unitask")

_FOOASYNC_MI = 30471
_SLEEP_MI = 30314
_CTCORE_MI = 19858


def _lift(raw_game_decompiler, mi, expected_va, expected_td):
    il, dec = raw_game_decompiler
    m = il.meta.methods[mi]
    td = il.meta.typedefs[m.declaring]
    assert m.addr == expected_va, (mi, hex(m.addr))
    assert td.name == expected_td, (mi, td.name)
    return '\n'.join(dec.lift_method(m, td))


def test_field_offset_metadata_name_proof(raw_game_decompiler):
    """The three witness rows are distinct metadata rows; 0x20 native is
    the hoist row (0x30 metadata), never the builder (0x18 metadata)."""
    il, _ = raw_game_decompiler
    want = {
        '<FooAsync>d__6': {0x18: '<>t__builder', 0x30: '<loop>5__2'},
        '<SleepAndReturnTrue>d__3': {0x18: '<>t__builder', 0x30: 'taskIndex'},
        '<ToCancellationTokenCore>d__6': {
            0x18: '<>t__builder', 0x20: 'task', 0x30: 'cts'},
    }
    for td in il.meta.typedefs:
        if td.name not in want:
            continue
        chain = il.instance_field_chain(td.index) or {}
        for meta_off, name in want[td.name].items():
            assert chain.get(meta_off, (None,))[0] == name, (
                td.name, meta_off, chain.get(meta_off))


def test_sandbox_delayframe_binds_hoist_field_not_builder(raw_game_decompiler):
    body = _lift(raw_game_decompiler, _FOOASYNC_MI, 0x18029fcf0, '<FooAsync>d__6')
    assert 'UniTask.DelayFrame(this.<loop>5__2, ' in body
    assert 'UniTask.DelayFrame(this.<>t__builder, ' not in body


def test_setresult_argument_binds_task_index(raw_game_decompiler):
    body = _lift(raw_game_decompiler, _SLEEP_MI, 0x1802a4600,
                 '<SleepAndReturnTrue>d__3')
    assert '(this.<>t__builder).SetResult(this.taskIndex);' in body
    assert 'SetResult(this.<>t__builder)' not in body


def test_cancel_receiver_binds_cts_not_task(raw_game_decompiler):
    body = _lift(raw_game_decompiler, _CTCORE_MI, 0x180f4cbb0,
                 '<ToCancellationTokenCore>d__6')
    assert '.cts.Cancel();' in body
    assert '.cts.Dispose();' in body
    assert '.task.source.Cancel();' not in body
    assert '.task.source.Dispose();' not in body


def test_padding_load_declines(raw_game_decompiler):
    """The hypothetical counterexample: native 0x24 is padding, so the
    metadata-backed aggregate loader must return None (no field claim).
    The pre-fix code returned `this.<>t__builder` here."""
    il, _ = raw_game_decompiler
    td = next(td for td in il.meta.typedefs if td.name == '<FooAsync>d__6')
    # A lifter with just the typed `this` receiver in RDI is enough for this
    # pure metadata decision; the instruction is a synthetic dword load.
    from il2cpp import Lifter
    L = Lifter(il)
    L._current_method = None
    L.dry = False
    L.regs = {'RDI': Expr('this', (td.index, 0x12 << 16), 'obj')}
    ins = SimpleNamespace(memory_base=IReg.RDI, memory_index=IReg.NONE,
                          memory_displacement=0x24,
                          memory_size=MemorySize.UINT32, ip=0)
    assert L._aggregate_load(ins) is None
    # control: the native 0x20 load also declines to _field_expr, which then
    # names the real hoist row (the builder must not answer here either).
    ins.memory_displacement = 0x20
    assert L._aggregate_load(ins) is None
