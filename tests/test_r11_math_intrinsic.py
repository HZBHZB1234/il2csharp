"""Round 11 (t3): unmanaged math intrinsics are named by body structure.

Portable pins for `il2cpp/dec/native_math.py`.  The bytes below are small
synthetic bodies with the same proof facts as the real CRT helpers (their
shape comes from disassembly, never from a target address or a method name):

  * `cvtss2sd`, the 0x7F800000 exponent guard, the pi/2 reduction constant,
    a `btr _,3Fh` sign extraction, a reduction branch, a single/double
    small-angle polynomial, two direct unregistered helper calls, and either
    the odd-quadrant (sin) or even-quadrant (cos) sign fold;
  * two `cvtss2sd` inputs, the 0x7FF0000000000000 / 0x7FF exponent pair,
    sign branches, a `divsd` ratio and a packed narrowing for atan2.

The real witnesses are covered by the fixture-side re-lift report; these
pins fail when the recognizer, the call-site emit or its arity/type gates are
reverted.  A near-miss (one constant changed, one call removed) must decline
rather than produce a confident Math call.
"""
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder, Mnemonic, OpKind

from il2cpp import Lifter
from il2cpp.dec.native_math import classify, handle_call, name_for_target

ROOT = Path(__file__).resolve().parents[1]

# movapd xmm3,xmm0 (sin only); mov eax,7F800000; cvtss2sd; btr r10,3Fh;
# movabs rax,3FE921FB54442D18; cmp r10,rax; jg; mulss/addss x2 (sin);
# mulsd x4; call helper x2; quadrant fold; cvtsd2ss; ret.
SIN = ('660f28d8b80000807ff30f5ac049ba0000000000000000490fbaf23f'
       '48b8182d4454fb21e93f4939c20f8fd10f0000'
       'f30f59c9f30f58c9f30f59c9f30f58c9'
       'f20f59d0f20f59d0f20f59d0f20f59d0'
       'e8ac4f0000e8b74f0000'
       'd1e8f7d141f7d309c883e0010f85950f0000'
       'f20f5ac0c3')
# cvtss2sd; movapd xmm1,xmm0 (cos only); same exponent/pi guard;
# mulsd x4; call helper x2; `add eax,1; and eax,2; je`; cvtsd2ss; ret.
COS = ('f30f5ac0660f28c8b80000807f49ba0000000000000000490fbaf23f'
       '48b8182d4454fb21e93f4939c20f8fd10f0000'
       'f20f59d0f20f59d0f20f59d0f20f59d0'
       'e8bc4f0000e8c74f0000'
       '83c00183e0020f84ab0f0000'
       'f20f5ac0c3')
# Two float widenings; double exponent sentinel + 0x7FF exponent mask;
# two TEST/JS sign branches; divsd x2; mulsd x4; call helper x2; cvtpd2ps.
ATAN2 = ('f30f5ad0f30f5ad949ba000000000000f07fb9ff070000'
         '4d85d20f88e00f00004885c90f88d70f0000'
         'f20f5ec1f20f5ec1'
         'f20f59d3f20f59d3f20f59d3f20f59d3'
         'e8ba4f0000e8c54f0000'
         '660f5ac0c3')
# `jmp helper`: the runtime type-check trampoline shape, no FP evidence.
TYPECHECK = 'e9fb4f0000'
CALLS = {0x9000, 0x9010}


def insns(hexbody, ip=0x4000):
    return list(Decoder(64, bytes.fromhex(hexbody), ip=ip))


def proof(hexbody, ip=0x4000):
    seq = insns(hexbody, ip)
    calls = {i.near_branch_target for i in seq
             if i.mnemonic == Mnemonic.CALL and i.op0_kind == OpKind.NEAR_BRANCH64}
    return seq, calls


@pytest.mark.parametrize('body,expected', [
    (SIN, 'Math.Sin'), (COS, 'Math.Cos'), (ATAN2, 'Math.Atan2'),
])
def test_shape_names_the_three_intrinsics_without_an_address(body, expected):
    # The same instruction stream at two different IPs is classified from
    # its shape and constant facts alone; no VA is passed to `classify`.
    for ip in (0x4000, 0x8000):
        seq, calls = proof(body, ip)
        assert len(calls) == 2
        assert classify(seq, calls) == expected


def test_runtime_type_trampoline_is_not_math():
    seq, calls = proof(TYPECHECK)
    assert classify(seq, calls) is None


def test_near_misses_decline():
    for bad in (SIN.replace('182d4454fb21e93f', '192d4454fb21e93f'),
                COS.replace('0000807f', '0100807f'),
                COS.replace('e8c74f0000', '9090909090'),
                SIN.replace('d1e8', '9090', 1),
                '0fae1c24' + ATAN2):  # fmod-like: stmxcsr is banned
        seq, calls = proof(bad)
        assert classify(seq, calls) is None, bad[:32]


def _lifter(body, target=0x4000):
    lift = Lifter.__new__(Lifter)
    lift.bin = NS(read=lambda va, n, b=bytes.fromhex(body): b if va == target else None,
                  is_exec_va=lambda va: va in (target, 0x9000, 0x9010),
                  exports={})
    lift.il = NS(addr_candidates={},
                 function_extent=lambda va: (va, va + len(bytes.fromhex(body))))
    lift.rt_names = {}
    return lift


def test_lazy_name_is_cached_and_declines_registered_targets():
    lift = _lifter(SIN)
    assert name_for_target(lift, 0x4000) == 'Math.Sin'
    assert name_for_target(lift, 0x4000) == 'Math.Sin'
    lift.rt_names[0x4000] = 'something_else'
    lift.__dict__['_native_math_cache'].clear()
    assert name_for_target(lift, 0x4000) is None        # registered name wins
    lift2 = _lifter(TYPECHECK)
    assert name_for_target(lift2, 0x4000) is None


def test_named_call_uses_one_xmm_argument_and_no_gpr_spray():
    """Pin the regression a `_call_name`-only hook introduced.

    Handing `Math.Sin` to the ordinary dotted-name path prints the stale
    GPRs as extra arguments and puts an `object` in RAX.  The call-site emit
    instead declares exactly one float argument from XMM0 and leaves every
    unrelated register untouched, including a second math call's argument.
    """
    lift = _lifter(SIN)
    lift.regs = {
        'RCX': NS(text='stale_rcx', ty=None, kind='?', _unk=False),
        'RAX': NS(text='stale_rax', ty=None, kind='?', _unk=False),
        'XMM0': NS(text='angle', ty=None, kind='float', _unk=False),
    }
    lift.var_n = 0
    lift.out = NS(block=NS(stmts=[], cond='', ret='', switch_idx=''),
                  insert=lambda *a: None)
    lift._gp_blocked = set()
    lift._cur_ip = 0x4000
    lift.asm_comments = False
    lift.dry = False
    assert handle_call(lift, NS(ip=0x4000), None, 0x4000, 'sub_4000')
    decl = lift.out.block.stmts[0]
    assert decl == 'var t0 = (float)global::System.Math.Sin(angle);', decl
    assert decl.count(',') == 0 and 'stale_' not in decl
    assert lift.regs['RCX'].text == 'stale_rcx'
    assert lift.regs['RAX'].text == 'stale_rax'

    bad = _lifter(TYPECHECK)
    bad.regs = {'XMM0': NS(text='angle', ty=None, kind='float', _unk=False)}
    assert not handle_call(bad, NS(ip=0x4000), None, 0x4000, 'sub_4000')


def test_non_numeric_slot_or_declined_arg_declines():
    """Review r11-t6 F1: a slot later bound to object/Vector2 is not evidence."""
    lift = _lifter(ATAN2)
    lift.regs = {
        'XMM0': NS(text='s_14', ty=None, kind='float', _unk=False),
        'XMM1': NS(text='s_10', ty=None, kind='float', _unk=False),
    }
    lift.var_n = 0
    lift.out = NS(block=NS(stmts=[], cond='', ret='', switch_idx=''),
                  insert=lambda *a: None)
    lift._gp_blocked = set()
    lift._cur_ip = 0x4000
    lift.asm_comments = False
    lift.dry = False
    assert not handle_call(lift, NS(ip=0x4000), None, 0x4000, 'sub_4000')

    decl = _lifter(ATAN2)
    decl.il._type_enum = lambda ty: 18           # IL2CPP_TYPE_CLASS
    decl._var_types = {'obj9': (1, 0)}
    decl.regs = {
        'XMM0': NS(text='obj9', ty=None, kind='float', _unk=False),
        'XMM1': NS(text='vector22', ty=None, kind='float', _unk=False),
    }
    decl.out = lift.out
    decl.var_n = 0
    decl._gp_blocked = set()
    decl._cur_ip = 0x4000
    decl.asm_comments = False
    decl.dry = False
    assert not handle_call(decl, NS(ip=0x4000), None, 0x4000, 'sub_4000')


@pytest.mark.game('survivors-roguelike-kit')
def test_blocker_witness_keeps_honest_atan2_marker(raw_game_decompiler):
    """REVERT DETECTOR for r11-t6 F1 (mi 70195, MeleeEnemy.TeleportToPlayer)."""
    _, dec = raw_game_decompiler
    m = dec.L.il.meta.methods[70195]
    body = '\n'.join(dec.lift_method(m, dec.L.il.meta.typedefs[m.declaring]))
    assert 'Math.Atan2(obj9' not in body
    assert 'Math.Atan2(vector22' not in body
    assert 'sub_180378624' in body


def test_hook_lives_at_the_call_site_not_in_call_name():
    src = (ROOT / 'il2cpp' / 'lifter' / 'calls.py').read_text(encoding='utf-8')
    assert src.count('.handle_call(self,') == 1
    seam = 'name = self._call_name(target)\n'
    hook = "if __import__('il2cpp.dec.native_math', fromlist=['handle_call']).handle_call"
    assert seam + '            ' + hook in src
    head = src[:src.index('    def _call(self, ins, asm):')]
    assert 'dec.native_math' not in head and '.handle_call(self,' not in head
