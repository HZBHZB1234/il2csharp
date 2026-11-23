"""r18-t2 portable pin: native raise-helper proof + exception provenance.

The callee bytes are the exact 46-byte frozen window decoded from the unitask
fixture (`validation_reports/r18_raise/probe.json`), but the predicate under
test is address-free: it reads only the bounded extent, the unregistered
status, the three-call skeleton, the two distinct field clears on the saved
first argument, the reloaded RCX/RDX pair, and the trapping sink. Every
mutation below is a byte flip inside that same window.

On a source revert `_CallsMixin._is_clr_raise_helper` and
`_clr_raise_arg` do not exist, so all four tests fail at attribute lookup --
there is no way for these pins to pass on the old product source.  The last
pin also fails on the first unguarded `b.exports` implementation when the
binary stub has no exports attribute (portable tests use SimpleNamespace).
"""
import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from iced_x86 import Mnemonic  # noqa: E402

from il2cpp.expr import Expr  # noqa: E402
from il2cpp.lifter.calls import _CallsMixin  # noqa: E402

HELPER_VA = 0x1801C15F0
HELPER_BYTES = bytes.fromhex(
    "48895c2408574883ec20488bf9488bda4883c138e827f0ffff"
    "488d4f40e81ef0ffff488bd3488bcfe893bd0400cc")
SINK_VA = 0x18020D3B0
CLEAR_VA = 0x1801C0630

SYSTEM_EXCEPTION_TD = 0
EXCEPTION_TD = 1
OTHER_TD = 2


class _Bin:
    exports = {}

    def is_exec_va(self, va):
        return va in (HELPER_VA, SINK_VA, CLEAR_VA)

    def read(self, va, n):
        if va == HELPER_VA:
            return HELPER_BYTES[:n]
        if va == SINK_VA:
            return b"\xcc"[:n]
        if va == CLEAR_VA:
            return b"\xc7\x01\x00\x00\x00\x00\xc3"[:n]
        return b""


class _Il:
    def __init__(self):
        self.addr_candidates = {}
        self.meta = NS(typedefs=[
            NS(namespace='System', name='Exception', is_valuetype=False),
            NS(namespace='System', name='ObjectDisposedException',
               is_valuetype=False),
        ])

    def function_extent(self, va):
        if va == HELPER_VA:
            return (HELPER_VA, HELPER_VA + len(HELPER_BYTES))
        if va == SINK_VA:
            return (SINK_VA, SINK_VA + 1)
        if va == CLEAR_VA:
            return (CLEAR_VA, CLEAR_VA + 8)
        return (None, None)

    def base_chain_tds(self, td):
        return (EXCEPTION_TD, SYSTEM_EXCEPTION_TD) if td == EXCEPTION_TD \
            else (OTHER_TD,)


def _lif(bytes_override=None, candidates=None):
    blk = bytes_override if bytes_override is not None else HELPER_BYTES
    l = _CallsMixin.__new__(_CallsMixin)
    l.bin = _Bin()
    l.il = _Il()
    l.meta = l.il.meta
    if candidates:
        l.il.addr_candidates.update(candidates)
    if bytes_override is not None:
        l.bin.read = lambda va, n: blk[:n] if va == HELPER_VA else _Bin.read(l.bin, va, n)
    l._td_of = lambda ty: ty[0] if isinstance(ty, tuple) else None
    return l


def test_helper_structure_is_proved_and_byte_mutations_decline():
    l = _lif()
    assert l._is_clr_raise_helper(HELPER_VA) is True
    # a RET instead of the trapping INT3 is not a noreturn forwarder
    trap_ret = bytearray(HELPER_BYTES)
    trap_ret[-1] = 0xC3
    assert _lif(bytes(trap_ret))._is_clr_raise_helper(HELPER_VA) is False
    # a zero field offset is not the two-field clear of the raise forwarder
    zero_clear = bytearray(HELPER_BYTES)
    assert zero_clear[19] == 0x38
    zero_clear[19] = 0x00
    assert _lif(bytes(zero_clear))._is_clr_raise_helper(HELPER_VA) is False
    # two preliminary calls to different targets lose the shared clear proof
    split_clear = bytearray(HELPER_BYTES)
    split_clear[31] = 0x1F
    assert _lif(bytes(split_clear))._is_clr_raise_helper(HELPER_VA) is False
    # a registered method at the helper address must keep its honest name
    assert _lif(candidates={HELPER_VA: [('method', 12)]})._is_clr_raise_helper(
        HELPER_VA) is False


def test_helper_proof_tolerates_a_binary_without_exports_attribute():
    l = _lif()
    l.bin = NS(is_exec_va=l.bin.is_exec_va, read=l.bin.read)
    assert l._is_clr_raise_helper(HELPER_VA) is True


def test_stamp_needs_metadata_chain_not_a_printed_type_name():
    l = _lif()
    assert l._system_exception_td() == SYSTEM_EXCEPTION_TD
    e = Expr('new System.ObjectDisposedException()', None, 'obj')
    l._stamp_exception_allocation(e, (EXCEPTION_TD, 0x120000))
    assert e._exc_alloc == EXCEPTION_TD
    # a value whose Il2CppType has no Exception ancestor stays unproven
    other = Expr('new System.Random()', None, 'obj')
    l._stamp_exception_allocation(other, (OTHER_TD, 0x120000))
    assert other._exc_alloc is None


def test_raise_argument_requires_the_stamp():
    l = _lif()
    stamped = Expr('t1002', None, 'obj')
    stamped._exc_alloc = EXCEPTION_TD
    assert l._clr_raise_arg(stamped) == 't1002'
    assert l._clr_raise_arg(Expr('t1002', None, 'obj')) is None
    unknown = Expr('?', None, 'obj')
    unknown._exc_alloc = EXCEPTION_TD
    assert l._clr_raise_arg(unknown) is None
