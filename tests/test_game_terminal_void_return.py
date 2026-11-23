"""r16-t2 game pins: real IL2CPP void exits drop the redundant final return.

Two native-anchored shapes on the unitask IL2CPP fixture:
  * `UniTask.Post` ends in a tail `jmp` (no native `ret`); `_emit_tail`
    rendered `<call>; return;`, and only the call remains.
  * `CancellationTokenSourceExtensions.RegisterRaiseCancelOnDestroy` ends in
    one native `ret`; the standalone final `return;` is removed.
Both are void methods with no code after the final return, so observable
control flow is unchanged. Reverting the pass makes these pins fail.
"""
import re

import pytest

pytestmark = pytest.mark.game('unitask')


def _lift(il, dec, type_name, method_name):
    for m in il.meta.methods:
        if m.name != method_name or not m.addr:
            continue
        td = il.meta.typedefs[m.declaring]
        if td.name == type_name:
            return '\n'.join(dec.lift_method(m, td))
    raise AssertionError('method not found: %s.%s' % (type_name, method_name))


def _assert_no_final_return(text):
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    while lines and lines[-1] == '}':
        lines.pop()
    assert lines, text
    assert not re.search(r'\breturn\s*;\s*$', lines[-1]), lines[-1]
    assert lines[-1].endswith(';'), lines[-1]


def test_tail_jmp_witness_has_no_redundant_return(raw_game_decompiler):
    il, dec = raw_game_decompiler
    text = _lift(il, dec, 'UniTask', 'Post')
    assert 'PlayerLoopHelper.AddContinuation(' in text
    _assert_no_final_return(text)


def test_native_ret_witness_has_no_redundant_return(raw_game_decompiler):
    il, dec = raw_game_decompiler
    text = _lift(il, dec, 'CancellationTokenSourceExtensions',
                 'RegisterRaiseCancelOnDestroy')
    _assert_no_final_return(text)
