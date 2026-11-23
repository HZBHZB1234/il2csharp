"""r17-new throw-guard pin.

Positive witness shape mirrors the two native-proven VAs from
validation_reports/r17_throw_guard/monkeypatch_probe.json:

  W1 0x180f46f90 PlayerLoopTimer.Restart       -> derived System.ObjectDisposedException..ctor
  W2 0x180f997e0 SingleAssignmentDisposable..  -> derived System.InvalidOperationException..ctor

The abort block has >=2 CALLs (ctor + unregistered raise), a metadata-unique
System.Exception typedef, and the derived exception sits on its base chain. The
candidate widening of `_abort_carries_managed_throw` keeps that arm; the
pre-patch narrow rule (System.Exception..ctor only) drops it. Each positive
test also monkeypatches the exact pre-patch predicate and asserts the flip, so
the test FAILS on a source revert without needing to edit product source.

Negative control: a BCL `System.ThrowHelper.<method>` call is a METHOD, never
`.ctor`, on a type that is not an Exception -- it must stay pruned.
"""
import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from iced_x86 import Mnemonic  # noqa: E402

from il2cpp.dec.analyze import _AnalyzeMixin  # noqa: E402


# -- synthetic metadata shaped like the real unitask metadata at 019c267 ------
# typedef 0: System.Exception (unique), 1/2: the two derived exceptions,
# 3: System.ThrowHelper (a METHOD-only BCL guard type), 4: a user type.
TD_EXCEPTION = 0
TD_OBJECT_DISPOSED = 1
TD_INVALID_OPERATION = 2
TD_THROW_HELPER = 3
TD_USER = 4

TYPEDEFS = [
    NS(namespace='System', name='Exception', is_valuetype=False),
    NS(namespace='System', name='ObjectDisposedException', is_valuetype=False),
    NS(namespace='System', name='InvalidOperationException', is_valuetype=False),
    NS(namespace='System', name='ThrowHelper', is_valuetype=False),
    NS(namespace='Cysharp.Threading.Tasks', name='PlayerLoopTimer',
       is_valuetype=False),
]

# mi -> (declaring typedef, method name)
METHODS = [
    (TD_EXCEPTION, '.ctor'),            # 0: System.Exception..ctor (narrow rule)
    (TD_OBJECT_DISPOSED, '.ctor'),      # 1: W1 derived ctor
    (TD_INVALID_OPERATION, '.ctor'),    # 2: W2 derived ctor
    (TD_THROW_HELPER, 'ThrowArgumentOutOfRange_IndexException'),  # 3: BCL noise
    (TD_USER, 'Restart'),               # 4: source-level helper
]


class _Call:
    def __init__(self, target):
        self.mnemonic = Mnemonic.CALL
        self.near_branch_target = target


class _Block:
    def __init__(self, targets, bid=0, preds=()):
        self.insns = [_Call(t) for t in targets]
        self.bid = bid
        self.preds = list(preds)


def _dec():
    meta = NS(typedefs=TYPEDEFS,
              methods=[NS(declaring=d, name=n) for d, n in METHODS])
    il = NS(meta=meta, addr_candidates={
        0x100: [('method', 0)],   # System.Exception..ctor
        0x110: [('method', 1)],   # W1 ObjectDisposedException..ctor
        0x120: [('method', 2)],   # W2 InvalidOperationException..ctor
        0x130: [('method', 3)],   # System.ThrowHelper.<method>  (NOT .ctor)
        0x140: [('method', 4)],   # user helper
        # 0x900: unregistered raise -- deliberately absent
    })
    il.base_chain_tds = lambda td: [TD_OBJECT_DISPOSED, TD_EXCEPTION] \
        if td == TD_OBJECT_DISPOSED else (
            [TD_INVALID_OPERATION, TD_EXCEPTION] if td == TD_INVALID_OPERATION
            else [TD_THROW_HELPER, TD_EXCEPTION])
    return NS(il=il, L=NS(il=il), _pad_bids=())


def _pre_patch(self, b):
    """The exact pre-candidate narrow predicate (base System.Exception only)."""
    try:
        from iced_x86 import Mnemonic as M
    except Exception:
        return False
    calls = [i for i in (b.insns or ()) if i.mnemonic == M.CALL]
    if not calls:
        return False
    il = getattr(self, 'il', None) or getattr(getattr(self, 'L', None), 'il', None)
    if len(calls) >= 2:
        for ci in calls:
            cc = (getattr(il, 'addr_candidates', None) or {}).get(
                ci.near_branch_target) or []
            if len(cc) != 1 or cc[0][0] != 'method':
                continue
            cm = il.meta.methods[cc[0][1]]
            ctd = il.meta.typedefs[cm.declaring]
            if (cm.name == '.ctor' and ctd.name == 'Exception'
                    and (getattr(ctd, 'namespace', '') or '') == 'System'):
                return True
    cands = (getattr(il, 'addr_candidates', None) or {}).get(
        calls[-1].near_branch_target) or []
    if len(cands) != 1 or cands[0][0] != 'method':
        return False
    m = il.meta.methods[cands[0][1]]
    td = il.meta.typedefs[m.declaring]
    ns = getattr(td, 'namespace', '') or ''
    return bool(ns) and not ns.startswith('System')


def _derived_guard_witness(ctor_target):
    # ctor then an unregistered raise: the exact W1/W2 abort-block shape.
    return _Block([ctor_target, 0x900])


def test_w1_object_disposed_exception_guard_is_kept():
    dec = _dec()
    block = _derived_guard_witness(0x110)
    assert _AnalyzeMixin._abort_carries_managed_throw(dec, block) is True
    # revert detector: the pre-patch rule drops the very same block
    assert _pre_patch(dec, block) is False


def test_w2_invalid_operation_exception_guard_is_kept():
    dec = _dec()
    block = _derived_guard_witness(0x120)
    assert _AnalyzeMixin._abort_carries_managed_throw(dec, block) is True
    assert _pre_patch(dec, block) is False


def test_bcl_throwhelper_method_call_is_still_pruned():
    # Two calls (so the >=2 widening path actually runs), but the first is a
    # METHOD on System.ThrowHelper, never a .ctor, and the last call's declaring
    # type is System.* -- the candidate must NOT keep it.
    dec = _dec()
    block = _Block([0x130, 0x900])
    assert _AnalyzeMixin._abort_carries_managed_throw(dec, block) is False


def test_patch_does_not_keep_bcl_throwhelper_when_later_call_is_user():
    # Same ThrowHelper METHOD, but last call is a user method (which the OLD
    # narrow rule would keep). The derived-ctor widening must not touch it:
    # the outcome must equal the pre-patch rule exactly.
    dec = _dec()
    block = _Block([0x130, 0x140])
    got = _AnalyzeMixin._abort_carries_managed_throw(dec, block)
    assert got is _pre_patch(dec, block)
    assert got is True  # unchanged by the patch: user-namespace last call
