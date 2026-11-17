"""Round 8 — the nine funclet-region lock bodies and their RSP coordinate.

A `__CxxFrameHandler4` *continuation* pad runs in the PARENT's frame but is
reached only by the exception dispatcher, so the structured lift reaches it
in the unreachable tail and `rsp_delta` arrives as whatever the previous
block left.  Every `[rsp+K]` in the pad then keys the wrong home, and a
`lock` body recovered from such a pad named the lock-taken FLAG (or an
unrelated local, or the raw receiver pointer) as the monitor.

`_eh_pad_frame_seed` proves the pad's coordinate (TIP: twin-identical pad)
from native evidence — an SP-preserving protected span, the all-paths delta
at its start, and the pad's prefix being a relocation-identical copy of a run
in the same method at that delta.  These tests feed it the production shape
and pin the decline-by-default attribute set.
"""
import pytest

import il2cpp.lifter.state as S
from il2cpp.prelude import FlowControl, OpKind

# ---------------------------------------------------------------- doubles
#
# The proof only reads iced's public instruction fields, so a double with the
# same attributes exercises the production code path without a binary.  The
# one iced-internal input (the SP delta of an instruction) enters through the
# documented choke point `_eh_sp_effect`, which a test overrides with the
# facts `iced_x86.InstructionInfoFactory` would report.


class Ins:
    __slots__ = ('ip', 'next_ip', 'code', 'mnemonic', 'flow_control',
                 'memory_base', 'memory_index', 'memory_index_scale',
                 'memory_displacement', 'ip_rel_memory_address',
                 'near_branch_target', 'far_branch_selector', 'far_branch32',
                 'immediate8', 'immediate16', 'immediate32', 'immediate64',
                 'op_count', '_ops')

    def __init__(self, ip, code, mnemonic, ops=(), flow_control=None, size=4):
        self.ip = ip
        self.code = code
        self.mnemonic = mnemonic
        self._ops = [o for o in ops if o[0] != 'ret']
        self.op_count = len(self._ops)
        self.flow_control = (FlowControl.NEXT if flow_control is None
                             else flow_control)
        self.memory_base = S.IReg.NONE
        self.memory_index = S.IReg.NONE
        self.memory_index_scale = 1
        self.memory_displacement = 0
        self.ip_rel_memory_address = 0
        self.near_branch_target = 0
        self.far_branch_selector = 0
        self.far_branch32 = 0
        self.immediate8 = 0
        self.immediate16 = 0
        self.immediate32 = 0
        self.immediate64 = 0
        for tag, *rest in self._ops:
            if tag == 'm':
                self.memory_base = rest[0]
                self.memory_displacement = rest[1]
            elif tag == 'mrip':
                self.memory_base = S.IReg.RIP
                self.ip_rel_memory_address = rest[0]
                self.memory_displacement = rest[1]
            elif tag == 'br':
                self.near_branch_target = rest[0]
                self.flow_control = FlowControl.CONDITIONAL_BRANCH \
                    if flow_control is None else flow_control
            elif tag == 'call':
                self.near_branch_target = rest[0]
                self.flow_control = FlowControl.CALL
            elif tag == 'jmp':
                self.near_branch_target = rest[0]
                self.flow_control = FlowControl.UNCONDITIONAL_BRANCH
            elif tag == 'ret':
                self.flow_control = FlowControl.RETURN
            elif tag == 'i32':
                self.immediate32 = rest[0]
        self.next_ip = ip + size

    def op_kind(self, i):
        return {'r': OpKind.REGISTER, 'm': OpKind.MEMORY,
                'mrip': OpKind.MEMORY, 'br': OpKind.NEAR_BRANCH64,
                'call': OpKind.NEAR_BRANCH64, 'jmp': OpKind.NEAR_BRANCH64,
                'i32': OpKind.IMMEDIATE32}[self._ops[i][0]]

    def op_register(self, i):
        return self._ops[i][1]

    @property
    def op0_kind(self):
        return self.op_kind(0) if self._ops else OpKind.REGISTER


class Block:
    def __init__(self, insns):
        self.insns = insns


class FakeIL:
    def __init__(self, eh):
        self._eh = eh

    def eh_regions(self, va):
        return self._eh


class FakeLifter(S._StateMixin):
    """Just enough of a lifter for the proof: blocks, entry VA, SP facts."""

    def __init__(self, blocks, eh, entry, effects):
        self._blocks = [Block(b) for b in blocks]
        self.il = FakeIL(eh)
        self.cur_va = entry
        self._effects = dict(effects)

    def _eh_sp_effect(self, ins, factory):
        return self._effects.get(ins.ip, 0)


def _mov(ip, disp):
    return Ins(ip, 0x8B, 40, [('r', S.IReg.RCX), ('m', S.IReg.RSP, disp)])


def _prologue():
    # push rbx (1 byte) ; sub rsp,0x40 (3 used)  ->  delta -0x48 at the span
    return [Ins(0x1000, 0x50, 20, [('r', S.IReg.RBX)], size=1),
            Ins(0x1001, 0x81, 44, [('r', S.IReg.RSP), ('i32', 0x40)], size=3)]


def _finally_copy(base, je_target, jmp_target, size=4):
    """mov rcx,[rsp+0x20]; cmp [rsp+0x28],0; je; mov rcx,[rsp+0x20]; call; jmp"""
    seq = [
        _mov(base, 0x20),
        Ins(base + size, 0x83, 55, [('m', S.IReg.RSP, 0x28), ('i32', 0)], size=size),
        Ins(base + 2 * size, 0x0F84, 41, [('br', je_target)], size=size),
        _mov(base + 3 * size, 0x20),
        Ins(base + 4 * size, 0xE8, 56, [('call', 0x9000)], size=size),
        Ins(base + 5 * size, 0xE9, 57, [('jmp', jmp_target)], size=size),
    ]
    return seq


ENTRY = 0x1000
SPAN_LO, SPAN_HI = 0x1004, 0x1030
TWIN = SPAN_LO
PAD = 0x1040


def _shape():
    """Entry + prologue, an SP-preserving protected span, the pad copy.

    Same shape the real bodies have: each copy ends at the `call` (the
    Monitor.Exit helper), so the compared run stops there and the branch
    inside it jumps to the address one past that call.
    """
    span = _finally_copy(SPAN_LO, SPAN_LO + 0x14, 0x1034)
    for a, b in zip(span, span[1:]):
        a.next_ip = b.ip
    span[-1].next_ip = SPAN_HI
    pad = _finally_copy(PAD, PAD + 0x14, 0x1060)
    for a, b in zip(pad, pad[1:]):
        a.next_ip = b.ip
    pad[-1].next_ip = 0x1058
    after = [Ins(SPAN_HI, 0xC3, 63, (), FlowControl.RETURN),
             Ins(0x1058, 0xC3, 63, (), FlowControl.RETURN)]
    eh = {'pads': [PAD],
          'regions': [{'pads': [PAD], 'spans': [(SPAN_LO, SPAN_HI)]}]}
    effects = {0x1000: -8, 0x1001: -0x40}
    pro = _prologue()
    pro[0].next_ip = pro[1].ip
    pro[1].next_ip = SPAN_LO
    blocks = [pro + span + after, pad]
    return FakeLifter(blocks, eh, ENTRY, effects), eh


def _method(addr=ENTRY):
    class M:
        pass
    m = M()
    m.addr = addr
    return m


# ------------------------------------------------------- the proof itself


def test_the_proof_recovers_the_pad_coordinate(monkeypatch):
    monkeypatch.setattr(S, 'PAD_FRAME_ARMS', frozenset(('tip',)))
    L, _ = _shape()
    seeds, ev = L._eh_pad_frame_seed(_method())
    assert seeds == {PAD: -0x48}
    assert ev[PAD]['delta'] == -0x48
    assert ev[PAD]['twin' if 'twin' in ev[PAD] else 'twins'] == (TWIN,)
    assert ev[PAD]['span'] == (SPAN_LO, SPAN_HI)


def test_the_attribute_set_is_the_only_switch(monkeypatch):
    """The whole attribute set off => the proof yields nothing (byte-identical
    output for every pad, since the lifter then applies no seed)."""
    monkeypatch.setattr(S, 'PAD_FRAME_ARMS', frozenset(('tip',)))
    L, _ = _shape()
    live, _ = L._eh_pad_frame_seed(_method())
    assert live, 'the production shape must be recovered by the live arm'
    monkeypatch.setattr(S, 'PAD_FRAME_ARMS', frozenset())
    L2, _ = _shape()
    assert L2._eh_pad_frame_seed(_method()) == ({}, {})


def test_a_span_that_adjusts_rsp_declines(monkeypatch):
    monkeypatch.setattr(S, 'PAD_FRAME_ARMS', frozenset(('tip',)))
    L, _ = _shape()
    L._effects[SPAN_LO + 4] = -8          # an alloca inside the protected span
    assert L._eh_pad_frame_seed(_method())[0] == {}


def test_a_pad_that_is_not_a_copy_of_in_span_code_declines(monkeypatch):
    monkeypatch.setattr(S, 'PAD_FRAME_ARMS', frozenset(('tip',)))
    L, _ = _shape()
    pad = L._blocks[1].insns
    pad[3].memory_displacement = 0x30     # a different home than the twin's
    assert L._eh_pad_frame_seed(_method())[0] == {}


def test_a_pad_starting_on_a_branch_declines(monkeypatch):
    """A pad whose first instruction is not `_insn`-dispatched can never be
    seeded (the seed is applied there), so the proof must not claim it."""
    monkeypatch.setattr(S, 'PAD_FRAME_ARMS', frozenset(('tip',)))
    L, _ = _shape()
    L._blocks[1].insns[0].flow_control = FlowControl.CONDITIONAL_BRANCH
    assert L._eh_pad_frame_seed(_method())[0] == {}


def test_a_copy_at_a_different_coordinate_declines(monkeypatch):
    """An ambiguous coordinate is not a proof: the only full copy of the pad's
    body sits after an extra allocation, so the span's delta is not the pad's.
    """
    monkeypatch.setattr(S, 'PAD_FRAME_ARMS', frozenset(('tip',)))
    L, _ = _shape()
    other = _finally_copy(0x1080, 0x1094, 0x10A4)
    for a, b in zip(other, other[1:]):
        a.next_ip = b.ip
    other[-1].next_ip = 0x10A0
    push = Ins(0x1070, 0x50, 20, [('r', S.IReg.RBX)])
    push.next_ip = 0x1080
    hop = Ins(0x1034, 0xE9, 57, [('jmp', 0x1070)],
              FlowControl.UNCONDITIONAL_BRANCH)
    hop.next_ip = 0x1038
    L._blocks[0].insns.append(hop)
    L._blocks.append(Block([push] + other))
    L._effects[0x1070] = -8
    seeds, ev = L._eh_pad_frame_seed(_method())
    assert seeds == {}, 'a copy at another coordinate must not be a proof'
    assert ev == {}


def test_an_entry_delta_the_paths_disagree_on_declines(monkeypatch):
    """All paths must agree on the span's delta, or there is no proof."""
    monkeypatch.setattr(S, 'PAD_FRAME_ARMS', frozenset(('tip',)))
    L, _ = _shape()
    span = L._blocks[0].insns[2:8]
    pad = L._blocks[1].insns
    alloc = Ins(ENTRY, 0x81, 44, [('r', S.IReg.RSP), ('i32', 0x10)])
    alloc.next_ip = 0x1004
    test = Ins(0x1004, 0x0F84, 41, [('br', SPAN_LO)])
    test.next_ip = 0x1008
    free = Ins(0x1008, 0x81, 44, [('r', S.IReg.RSP), ('i32', 0x10)])
    free.next_ip = SPAN_LO
    L._blocks = [Block([alloc, test, free] + span + [Ins(SPAN_HI, 0xC3, 63, (),
                                                        FlowControl.RETURN)]),
                 Block(list(pad))]
    L._effects = {ENTRY: -0x10, 0x1008: 0x10}
    seeds, ev = L._eh_pad_frame_seed(_method())
    assert seeds == {}
    assert ev == {}


# ------------------------------------------------- the copy proof, alone


def test_copy_match_maps_branch_roles_not_offsets():
    """Two outlined copies have different fallthrough layouts, so the same
    `je` carries a different relative offset in each; the TARGET
    correspondence is the fact, and it is what makes the copy an identity
    proof rather than a similarity score (the real 5423 pair is +9 vs +12).
    """
    L, _ = _shape()
    # twin at 0x2000: cmp(3) je(6) xor(2) mov(4) call(5)  -> je rel 0x0B
    t = [Ins(0x2000, 0x83, 55, [('m', S.IReg.RSP, 0x20), ('i32', 0)], size=3),
         Ins(0x2003, 0x0F84, 41, [('br', 0x2014)], size=6),
         Ins(0x2009, 0x31, 100, [('r', S.IReg.RDX)], size=2),
         _mov(0x200B, 0x20),
         Ins(0x200F, 0xE8, 56, [('call', 0x9000)], size=5)]
    # pad at 0x3000: cmp(3) je(2) xor(4) mov(4) call(5)  -> je rel 0x0D
    p = [Ins(0x3000, 0x83, 55, [('m', S.IReg.RSP, 0x20), ('i32', 0)], size=3),
         Ins(0x3003, 0x0F84, 41, [('br', 0x3012)], size=2),
         Ins(0x3005, 0x31, 100, [('r', S.IReg.RDX)], size=4),
         _mov(0x3009, 0x20),
         Ins(0x300D, 0xE8, 56, [('call', 0x9000)], size=5)]
    for seq in (t, p):
        for a, b in zip(seq, seq[1:]):
            a.next_ip = b.ip
    assert t[1].near_branch_target - t[1].next_ip == 0x0B
    assert p[1].near_branch_target - p[1].next_ip == 0x0D
    assert L._eh_copy_match(p, t)
    # the roles disagree once a branch stops landing on its counterpart
    p2 = [x for x in p]
    p2[1] = Ins(0x3003, 0x0F84, 41, [('br', 0x300D)], size=2)
    for a, b in zip(p2, p2[1:]):
        a.next_ip = b.ip
    assert not L._eh_copy_match(p2, t)


def test_copy_match_rejects_a_different_callee():
    L, _ = _shape()
    a = L._blocks[0].insns[2:8]
    b = L._blocks[1].insns[:6]
    b[4].near_branch_target = 0x9999       # a different helper at the call
    assert not L._eh_copy_match(a, b)


def test_op_sig_is_relocation_independent():
    L, _ = _shape()
    a = L._blocks[0].insns[2]
    b = L._blocks[1].insns[0]
    assert a.ip != b.ip
    assert L._eh_op_sig(a, 1) == L._eh_op_sig(b, 1)
    assert L._eh_op_sig(a, 1)[0] == 'm'
    assert L._eh_op_sig(a, 1)[1] == S.IReg.RSP
    assert L._eh_op_sig(a, 1)[-1] == 0x20


# ---------------------------------------------------- the nine real bodies
#
# Re-established census (round 8, unitask): every one of the nine round-7
# `funclet_blocked_nine` entries is a __CxxFrameHandler4 continuation pad.

NINE = {
    2760: ('System.LocalDataStoreMgr.CreateLocalDataStore', 0x180e701b0, 0x180e70321),
    2766: ('System.LocalDataStoreMgr.FreeDataSlot', 0x180e70440, 0x180e7056f),
    5219: ('System.Runtime.Remoting.RemotingServices.NewUri', 0x180d80cd0, 0x180d80e83),
    5423: ('System.Runtime.Remoting.Contexts.Context.DoCallBack', 0x180d6fab0, 0x180d6fb8e),
    6264: ('System.Runtime.Serialization.Formatters.Binary.BinaryFormatter.GetTypeInformation', 0x180da4830, 0x180da4a2a),
    6837: ('System.Resources.RuntimeResourceSet.ResolveResourceLocator', 0x180dd1bb0, 0x180dd1cdf),
    9692: ('System.IO.FileStream.InitBuffer', 0x180e239d0, 0x180e23b6f),
    24734: ('UnityEngine.UnitySynchronizationContext.Post', 0x1810444b0, 0x1810445df),
    29341: ('System.Text.RegularExpressions.Regex.GetCachedCodeEntryInternal', 0x180f1db10, 0x180f1e086),
}


@pytest.mark.game('unitask')
def test_the_census_is_the_nine_documented_bodies(raw_game_decompiler):
    il, dec = raw_game_decompiler
    for mi, (name, va, pad) in NINE.items():
        m = il.meta.methods[mi]
        td = il.meta.typedefs[m.declaring]
        got = ((td.namespace + '.') if td.namespace else '') + td.name + '.' + m.name
        assert got == name
        assert m.addr == va
        eh = il.eh_regions(m.addr)
        assert pad in (eh.get('pads') or ()), 'mi %d lost its pad' % mi


@pytest.mark.game('unitask')
def test_two_pads_fold_to_lock_statements(raw_game_decompiler):
    """The recovered coordinate lets the existing lock fold name the monitor,
    so these two bodies render their source shape."""
    il, dec = raw_game_decompiler
    for mi, want in ((5423, 'lock (this)'),
                     (24734, 'lock (this.m_AsyncWorkQueue)')):
        m = il.meta.methods[mi]
        td = il.meta.typedefs[m.declaring]
        text = '\n'.join(dec.lift_method(m, td))
        assert want in text, 'mi %d did not fold: %s' % (mi, text)
        assert 'Monitor.Exit' not in text
        assert 'Monitor.Enter' not in text


@pytest.mark.game('unitask')
def test_every_seeded_pad_names_the_monitor_the_enter_took(raw_game_decompiler):
    """A pad that names a value assigned from the SAME expression the Enter
    used is naming the monitor, not a flag or a raw pointer."""
    il, dec = raw_game_decompiler
    seen = []
    for mi in (2760, 5219, 6264, 6837, 9692):
        m = il.meta.methods[mi]
        td = il.meta.typedefs[m.declaring]
        lines = dec.lift_method(m, td)
        ev = getattr(dec.L, '_eh_pad_seed_evidence', None) or {}
        assert ev, 'mi %d: no pad seed proved' % mi
        text = '\n'.join(lines)
        exits = [ln.strip() for ln in lines if 'Monitor.Exit(' in ln]
        assert exits, 'mi %d: no Exit' % mi
        arg = exits[0][len('System.Threading.Monitor.Exit('):-2]
        enter = [ln for ln in lines if 'Monitor.Enter(' in ln]
        assert enter, 'mi %d: no Enter' % mi
        mon = enter[0].split('Monitor.Enter(')[1].split(', ref ')[0]
        if arg != mon:
            # the pad reads the frame home, which the lifter bound to a
            # local; its definition must be the Enter's own monitor text
            assert ('%s = %s;' % (arg, mon)) in text, (
                'mi %d: Exit(%s) is not the Enter monitor %s' % (mi, arg, mon))
        assert 'Monitor.Exit(flag' not in text
        seen.append(mi)
    assert seen == [2760, 5219, 6264, 6837, 9692]


@pytest.mark.game('unitask')
def test_the_unproved_pads_keep_today_s_behaviour(raw_game_decompiler):
    """mi 2766/29341 have no twin copy in their span; the proof declines and
    the body keeps the pre-round-8 text."""
    il, dec = raw_game_decompiler
    import re
    for mi in (2766, 29341):
        m = il.meta.methods[mi]
        td = il.meta.typedefs[m.declaring]
        lines = dec.lift_method(m, td)
        ev = getattr(dec.L, '_eh_pad_seed_evidence', None) or {}
        assert ev == {}, 'mi %d: the proof must not claim this pad' % mi
        text = '\n'.join(lines)
        assert re.search(r'Monitor\.Exit\(\(\(byte\*\)obj\d+ \+ 0x0\)\[0\]\)', text), \
            'mi %d: the declined pad must keep its raw spelling' % mi


@pytest.mark.game('unitask')
def test_emptying_the_attribute_set_reverts_the_two_folding_bodies(raw_game_decompiler):
    """Fail-if-reverted, for the intended reason: with the whole attribute
    set off, the two folds disappear and the pads name the flag again."""
    il, dec = raw_game_decompiler
    for mi, monitor in ((5423, 'flag1'), (24734, 'obj5')):
        m = il.meta.methods[mi]
        td = il.meta.typedefs[m.declaring]
        S.PAD_FRAME_ARMS = frozenset()
        try:
            dec.L._eh_pad_seed_cache = {}
            text = '\n'.join(dec.lift_method(m, td))
        finally:
            S.PAD_FRAME_ARMS = frozenset(('tip',))
            dec.L._eh_pad_seed_cache = {}
        assert 'lock (' not in text
        assert 'Monitor.Exit(%s)' % monitor in text, text
