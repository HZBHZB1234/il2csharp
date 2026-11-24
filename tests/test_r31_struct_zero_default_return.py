"""r31-t1 pins: zeroed return register of a >=1-field struct -> `return default;`.

A MethodDef whose OWN metadata return type is a closed, non-byref, non-generic,
non-enum, register-returned value type with AT LEAST ONE instance field, whose
OWN decoded extent is exactly `zero a return-register lane ; 1-byte RET`, and
whose OWN lifted body is one bare `return 0;` prints that literal today (hard
CS0029: C# has no int -> struct conversion).  Win64 returns a <=8-byte struct
in RAX, so the zero is the all-zero struct: `return default;` is exact.

The product rule lives in `il2cpp/lifter/leafreturns.py` beside r20's
`recover_zero_field_return`, wired additively into `_AnalyzeMixin.
_return_literal_text` (`il2cpp/dec/analyze.py`).  Its decision mirror
`_zrs_decision` has exactly the scout's 18 ALLOWED_KEYS (validation_reports/
r31_scout/rule.py).

REVERT DETECTOR: the module-level import below names the new product symbols.
On unmodified HEAD 192b536 it raises ImportError at collection time, so no
test in this file can pass on a revert.  Two monkeypatch tests additionally
prove the emitter wiring and the decision call are load bearing.

Portable pins cover the full decision truth table, every gate (one key at a
time), the sharp five-way same-site `33c0c3` split, the 13 fact-level one-key
controls, and real iced decoding of the zero shapes.  Real-fixture pins pin the
three fire bodies, the four byte-identical controls, and prior-round fire rows
(r20/r21/r22/r26) that must not move.
"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder

from il2cpp.lifter.leafreturns import (  # revert detector
    _ZRS_ALLOWED_KEYS, _ZRS_FORBIDDEN, _ZRS_SHAPE, _ZRS_REG_RETURN_SIZES,
    _ZRS_VALUETYPE_TE, _zrs_decision, _zrs_zeroes_return_reg,
    _zrs_strict_zero_sites, _zrs_instance_fields, _zrs_int_conversion,
    recover_struct_zero_default_return,
)
from il2cpp.dec.analyze import _AnalyzeMixin
from il2cpp.expr import Expr

ROOT = Path(__file__).resolve().parents[1]
MAIN = Path(r"E:\desktop\work\LimbusDecompile\il2csharp")
PINS = json.loads((ROOT / 'validation_reports/r31_scout/pins.json').read_text(encoding='utf-8'))
ROWS = PINS['rows']

CORRECTED = 'return default;'
FIRE = {'W1': 3713, 'W2': 4448, 'W3': 23685}
CONTROL = {'C1': 4518, 'C2': 12120, 'C3': 34480, 'C4': 55248}
# SHA of the pinned base body with its single bare `return 0;` respelled.
FIRE_NEW_SHA = '3b17ac6b65e54dad6798fc257707c7da1d5d73ab30d1e7b9f280dccaa9c479d7'
# r20/r21/r22/r26 fire rows the new rule must leave byte-identical.
PRIOR_FIRE_SHA = {
    20213: 'edd268afda36e6b12d5734afaafcb761c88d16694470c62dc416f99740e09d70',
    20214: 'f9073f597fec8fc4d809af94b5c97d56626e6b9df9eea080b5e68868bc05757b',
    20137: '5b28241ab3e7fce06ff3309b8982cc2296c2b547e377756f2f904414b9866c0f',
    25294: '4ad2292cb6c5c2d31325739acfa4452421493ab7819e55fbaef0c55ac99bab33',
    7209: '4ad2292cb6c5c2d31325739acfa4452421493ab7819e55fbaef0c55ac99bab33',
    4522: '19de2d2f1bdf25f0366623fe0fa5827f51f39825013b23517496bcacca97455e',
    4598: '19de2d2f1bdf25f0366623fe0fa5827f51f39825013b23517496bcacca97455e',
}
EXPECT_HASH = {
    'unitask': ('447bfa59d619e6737225dcc30a0e7d742aeaa09d4ca313976ec4caa625a9a4de',
                 'b072436c43500dac794c8a138cd0beb6a76240aaa8a22b4fa953b69f7e952836'),
    'survivors-roguelike-kit': ('10b2e9ef1fe0783e4a0bac6ebf8ebd1c94a194917e307d67ed78fd7c25094dc0',
                                 '2a5cf4a8681497d9bd64aebc0bb0343268a212438a3a44344ea2305d7389482a'),
}
FIXTURE_REL = {
    'unitask': ('fixtures/unitask/build/UniTask_Data/il2cpp_data/Metadata/global-metadata.dat',
                 'fixtures/unitask/build/GameAssembly.dll'),
    'survivors-roguelike-kit': ('fixtures/survivors-roguelike-kit/build/RoguelikeKit_Data/il2cpp_data/Metadata/global-metadata.dat',
                                 'fixtures/survivors-roguelike-kit/build/GameAssembly.dll'),
}


def _sha(t):
    return hashlib.sha256(t.encode('utf-8')).hexdigest()


def _facts(rid):
    return dict(ROWS[rid]['facts'])


# ---------------------------------------------------------------------------
# 1. decision-key discipline and full truth table (portable)
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    assert _ZRS_ALLOWED_KEYS == frozenset((
        'ret_te', 'ret_byref', 'ret_closed', 'ret_vt', 'ret_enum',
        'ret_generic', 'ret_sret', 'ret_sf_size', 'ret_field_count',
        'ret_int_conversion', 'native_shape', 'site_count', 'extent_len',
        'byte_exact', 'no_prefix', 'one_byte_ret',
        'body_zero_returns', 'body_other_returns',
    ))
    for token in ('va', 'owner', 'name', 'source', 'sample_constant',
                  'majority', 'candidate_order', 'owner_identity', 'fixture', 'mi'):
        assert token in _ZRS_FORBIDDEN
    assert not (_ZRS_ALLOWED_KEYS & _ZRS_FORBIDDEN)
    assert _ZRS_SHAPE == 'zero_return_reg_ret'
    assert _ZRS_VALUETYPE_TE == 0x11
    assert _ZRS_REG_RETURN_SIZES == frozenset((1, 2, 4, 8))


def test_decide_rejects_extra_or_missing_keys():
    f = _facts('W1')
    with pytest.raises(ValueError):
        _zrs_decision(dict(f, mi=3713))
    with pytest.raises(ValueError):
        _zrs_decision({k: v for k, v in f.items() if k != 'one_byte_ret'})


@pytest.mark.parametrize('rid', sorted(ROWS))
def test_pin_truth_table(rid):
    fires, expr = _zrs_decision(_facts(rid))
    assert fires == (ROWS[rid]['role'] == 'fire')
    assert expr == (CORRECTED if fires else None)
    assert set(_facts(rid)) == _ZRS_ALLOWED_KEYS


# ---------------------------------------------------------------------------
# 2. per-gate declines and fact-level one-key controls (portable)
# ---------------------------------------------------------------------------

_GATE_MUTATIONS = [
    # G1 -- own return metadata
    ('G1_ret_te_int', dict(ret_te=0x08)),
    ('G1_ret_vt', dict(ret_vt=False)),
    ('G1_ret_enum', dict(ret_enum=True)),
    ('G1_ret_closed', dict(ret_closed=False)),
    ('G1_ret_byref', dict(ret_byref=True)),
    ('G1_ret_generic', dict(ret_generic=True)),
    ('G1_ret_sret', dict(ret_sret=True)),
    ('G1_ret_sf_size_16', dict(ret_sf_size=16)),
    ('G1_field_count_0', dict(ret_field_count=0)),
    ('G1_int_conversion', dict(ret_int_conversion=True)),
    # G2 -- one strict two-instruction zero leaf
    ('G2_native_shape', dict(native_shape='other')),
    ('G2_site_count', dict(site_count=2)),
    ('G2_extent_len', dict(extent_len=3)),
    ('G2_byte_exact', dict(byte_exact=False)),
    ('G2_no_prefix', dict(no_prefix=False)),
    ('G2_one_byte_ret', dict(one_byte_ret=False)),
    # G3 -- exactly one bare zero return, no other return
    ('G3_no_zero', dict(body_zero_returns=[])),
    ('G3_two_zeros', dict(body_zero_returns=['return 0;', 'return 0;'])),
    ('G3_other_return', dict(body_other_returns=['return 1;'])),
]


@pytest.mark.parametrize('name,mut', _GATE_MUTATIONS)
def test_each_gate_declines(name, mut):
    base = _facts('W1')
    f = dict(base)
    f.update(mut)
    assert _zrs_decision(f) == (False, None), name
    # restore the single flipped key and the fire comes back (genuine one-key gate)
    for k in mut:
        f[k] = base[k]
    assert _zrs_decision(f) == (True, CORRECTED), name


def test_fact_controls_exact_scout_mutations():
    """The 13 one-key fact controls from verify.py, all decline W1."""
    w1 = _facts('W1')
    assert _zrs_decision(w1) == (True, CORRECTED)
    for key, value in (('ret_te', 8), ('ret_enum', True), ('ret_sret', True),
                       ('ret_sf_size', 16), ('ret_field_count', 0),
                       ('ret_int_conversion', True), ('native_shape', 'other'),
                       ('site_count', 2), ('extent_len', 3), ('byte_exact', False),
                       ('one_byte_ret', False), ('body_zero_returns', []),
                       ('body_other_returns', ['return 1;'])):
        f = dict(w1)
        f[key] = value
        assert set(f) == set(w1)
        assert _zrs_decision(f) == (False, None), key


# ---------------------------------------------------------------------------
# 3. five-way same-site `33c0c3` split (portable)
# ---------------------------------------------------------------------------

def test_shared_site_33c0c3_five_way_split():
    """W1/C1 at one VA; W2/W3/C2/C3/C4 at another; all bytes `33c0c3`.

    Only each method's OWN return metadata separates fire from decline.
    """
    # pinned raw slice is the 2-instruction extent `33 c0 c3` plus one 0xCC pad
    assert {ROWS[r]['raw'] for r in FIRE} == {'33c0c3cc'}
    assert {ROWS[r]['raw'] for r in CONTROL} == {'33c0c3cc'}
    assert {tuple(ROWS[r]['native']) for r in FIRE} == {('xor eax,eax', 'ret')}
    assert ROWS['W1']['va'] == ROWS['C1']['va']
    assert (ROWS['W2']['va'] == ROWS['W3']['va'] == ROWS['C2']['va']
            == ROWS['C3']['va'] == ROWS['C4']['va'])
    assert ROWS['W1']['va'] != ROWS['W2']['va']
    decisions = {r: _zrs_decision(_facts(r))[0] for r in list(FIRE) + list(CONTROL)}
    assert decisions == {
        'W1': True, 'W2': True, 'W3': True,
        'C1': False, 'C2': False, 'C3': False, 'C4': False,
    }
    # the four decline reasons are distinct and each is load bearing
    assert _facts('C1')['ret_te'] == 0x08     # int
    assert _facts('C2')['ret_te'] == 0x0a     # long
    assert _facts('C3')['ret_enum'] is True   # enum: literal 0 already binds
    assert (_facts('C4')['ret_vt'] and _facts('C4')['ret_int_conversion'])


# ---------------------------------------------------------------------------
# 4. real iced decoding of the zero shapes (portable)
# ---------------------------------------------------------------------------

_VA = 0x180000000


def _dec(hexs):
    return list(Decoder(64, bytes.fromhex(hexs), ip=_VA))


def test_zero_return_reg_shapes():
    assert _zrs_zeroes_return_reg(_dec('33c0c3')[0])          # xor eax,eax
    assert _zrs_zeroes_return_reg(_dec('29c0c3')[0])          # sub eax,eax
    assert _zrs_zeroes_return_reg(_dec('b800000000c3')[0])    # mov eax,0
    assert _zrs_zeroes_return_reg(_dec('30c0c3')[0])          # xor al,al
    assert not _zrs_zeroes_return_reg(_dec('33c9c3')[0])      # xor ecx,ecx
    assert not _zrs_zeroes_return_reg(_dec('b801000000c3')[0])  # mov eax,1


def test_strict_zero_sites_shape_and_tail():
    insns = _dec('33c0c3')
    sites = _zrs_strict_zero_sites(insns)
    assert len(sites) == 1 and sites[0]['index'] == 0 and sites[0]['ret_index'] == 1
    # RSP-safe epilogue between zero and RET still one site, but extent != 2.
    tail = _zrs_strict_zero_sites(_dec('33c04883c4505bc3'))
    assert len(tail) == 1 and tail[0]['ret_index'] == 3
    # a non-epilogue instruction between zero and RET declines
    assert _zrs_strict_zero_sites(_dec('33c090c3')) == []


# ---------------------------------------------------------------------------
# 5. synthetic method: metadata + native + provenance + emitter wiring
# ---------------------------------------------------------------------------

XOR_EAX = '33c0c3'


def _ty(row, te, attrs=0):
    return (row, (attrs & 0xffff) | ((te & 0xff) << 16))


def _case(*, code=XOR_EAX, raw=None, text='0', sf_size=8, field_count=2,
          is_vt=True, is_enum=False, generic=-1, method_generic=-1,
          sret=False, conversions=(), byref=False, blocks=1, preds=(),
          eh=None, rv_same=True, return_reg='RAX', unk=False, no_bind=False,
          kind='int', closed=True, ret_override=None, method_te=0x11):
    """Build one synthetic method + tracked state, returning (lift, rv, rty)."""
    TD_R = 0
    TY_RET, TY_I4 = 0, 1
    attrs = (1 << 29) if byref else 0
    ret_ty = _ty(TD_R, method_te, attrs)
    types = [ret_ty, _ty(0, 0x08)]
    td = NS(name='Ns.R', is_valuetype=is_vt, is_enum=is_enum,
            generic_container=generic, field_start=0, field_count=field_count,
            declaring=-1, byval=-1)
    fields = [NS(name='f%d' % i, type=TY_I4) for i in range(field_count)]
    method = NS(name='get_Default', return_type=TY_RET, is_static=True,
                param_count=0, generic_container=method_generic, declaring=TD_R,
                addr=_VA, index=0, flags=0, iflags=0)
    methods = [method]
    tmethods = []
    for pk in conversions:  # each is the TE of a conversion's parameter
        cm = NS(name='op_Implicit', is_static=True, param_count=1,
                parameter_start=0, index=len(methods))
        cm._pk = (_ty(0, pk),)
        types.append(cm._pk[0])
        cm._pki = len(types) - 1
        methods.append(cm)
        tmethods.append(len(methods) - 1)
    il = NS(types=types)
    il.meta = NS(
        typedefs=[td], fields=fields, methods=methods,
        type_fields=lambda t: list(range(field_count)),
        type_methods=lambda t: list(tmethods),
        method_params=lambda m: [NS(type=p, name='p%d' % i)
                                 for i, p in enumerate(getattr(m, '_pk', ()))],
    )
    il._type_enum = lambda t: (t[1] >> 16) & 0xFF if t else 0
    il._closed_type_key = (lambda t: None if not closed else
                           (None if (t is None or (t[1] >> 29) & 1)
                            else ((t[1] >> 16) & 0xff, t[0], 0)))
    il.returns_sret = lambda t: sret
    il._sf_field_size = lambda t, d: sf_size if t == ret_ty else 4
    il.type_name = lambda t, depth=0: 'Ns.R'
    il.enum_members = lambda td: None
    il.eh_regions = lambda va: eh
    raw_code = raw if raw is not None else bytes.fromhex(code)
    data = bytearray(96)
    data[0:len(raw_code)] = raw_code
    il.bin = NS(d=data, va2off=lambda va: 0 if va == _VA else None)

    insns = list(Decoder(64, bytes(raw_code), ip=_VA))
    block = NS(insns=insns, bid=0, preds=list(preds))
    value = Expr(text, None, kind)
    value._unk, value._no_bind = unk, no_bind
    rv = value if rv_same else Expr(text, None, kind)
    lift = NS(il=il, _current_method=method, out=NS(block=block),
              _blocks=[block] * blocks, _cur_ip=insns[-1].ip,
              regs={'RAX': value}, _return_reg=return_reg,
              _td_of=lambda t: (t[0] if t and ((t[1] >> 16) & 0xFF) in (0x11, 0x12)
                                else None), meta=il.meta)
    rty = ret_override if ret_override is not None else ret_ty
    return lift, rv, rty


def test_synthetic_fire_and_controls():
    lift, rv, rty = _case()
    assert recover_struct_zero_default_return(lift, '0', rty, rv) == 'default'
    # sub reg,reg and mov reg,imm0 zero shapes also fire
    for code in ('29c0c3', 'b800000000c3', '30c0c3'):
        lift, rv, rty = _case(code=code)
        assert recover_struct_zero_default_return(lift, '0', rty, rv) == 'default'
    # nonzero immediate / no instance field / int conversion all decline
    for kwargs in (dict(code='b801000000c3'), dict(field_count=0),
                   dict(conversions=(0x08,)), dict(sf_size=16),
                   dict(is_enum=True), dict(sret=True)):
        lift, rv, rty = _case(**kwargs)
        assert recover_struct_zero_default_return(lift, '0', rty, rv) is None


def test_synthetic_declines_wrong_text_or_provenance():
    for kwargs in (dict(text='1'), dict(return_reg='XMM0'), dict(rv_same=False),
                   dict(unk=True), dict(no_bind=False, kind='ptr'),
                   dict(blocks=2), dict(preds=(object(),)), dict(eh=(0, 1, 2))):
        lift, rv, rty = _case(**kwargs)
        text = kwargs.get('text', '0')
        assert recover_struct_zero_default_return(lift, text, rty, rv) is None


def test_wiring_at_return_emission():
    lift, rv, rty = _case()
    assert _AnalyzeMixin._return_literal_text(None, lift, '0', rty, rv) == 'default'
    # the sharp int control with the SAME bytes keeps its literal through the choke
    lift, rv, rty = _case(method_te=0x08, is_vt=False)
    assert _AnalyzeMixin._return_literal_text(None, lift, '0', rty, rv) == '0'


def test_wiring_is_load_bearing(monkeypatch):
    """Genuine revert detector: neutralise the new call, the fire reverts."""
    lift, rv, rty = _case()
    assert _AnalyzeMixin._return_literal_text(None, lift, '0', rty, rv) == 'default'
    import il2cpp.dec.analyze as az
    monkeypatch.setattr(az, 'recover_struct_zero_default_return',
                        lambda *a, **k: None)
    assert _AnalyzeMixin._return_literal_text(None, lift, '0', rty, rv) == '0'


def test_decision_call_is_load_bearing(monkeypatch):
    """Genuine revert detector: neutralise the decision, the fire reverts."""
    lift, rv, rty = _case()
    assert recover_struct_zero_default_return(lift, '0', rty, rv) == 'default'
    import il2cpp.lifter.leafreturns as lr
    monkeypatch.setattr(lr, '_zrs_decision', lambda f: (False, None))
    assert recover_struct_zero_default_return(lift, '0', rty, rv) is None


# ---------------------------------------------------------------------------
# 6. real-fixture pins (hash-verified local fixtures)
# ---------------------------------------------------------------------------

def _locate(fid):
    mp_rel, bp_rel = FIXTURE_REL[fid]
    mp, bp = ROOT / mp_rel, ROOT / bp_rel
    if not (mp.is_file() and bp.is_file()):
        mp, bp = MAIN / mp_rel, MAIN / bp_rel
    env = ('IL2CSHARP_METADATA', 'IL2CSHARP_BINARY') if fid == 'unitask' else (
        'R30_SURVIVORS_METADATA', 'R30_SURVIVORS_BINARY')
    em, eb = os.environ.get(env[0]), os.environ.get(env[1])
    if em and eb and Path(em).is_file() and Path(eb).is_file():
        mp, bp = Path(em), Path(eb)
    if not (mp.is_file() and bp.is_file()):
        pytest.skip('%s fixture is local-only and absent' % fid)
    shaf = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    if (shaf(mp), shaf(bp)) != EXPECT_HASH[fid]:
        pytest.skip('%s fixture drift: MethodDef rows are binary-local' % fid)
    return str(mp), str(bp)


def _relift(fid, mis):
    for k in [k for k in list(sys.modules)
              if k == 'il2cpp' or k.startswith('il2cpp.') or k == 'corpus_common']:
        del sys.modules[k]
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'tools'))
    from corpus_common import load
    from il2cpp import Lifter, Decompiler
    mp, bp = _locate(fid)
    il = load(str(ROOT), mp, bp)
    dec = Decompiler(Lifter(il))
    out = {}
    for mi in mis:
        m = il.meta.methods[mi]
        out[mi] = '\n'.join(dec.lift_method(m, il.meta.typedefs[m.declaring]))
    return out


@pytest.mark.game
def test_fixture_fire_witness_bodies():
    got_u = _relift('unitask', [3713])
    got_s = _relift('survivors-roguelike-kit', [4448, 23685])
    got = {**got_u, **got_s}
    for rid, mi in FIRE.items():
        body = got[mi]
        assert _sha(body) == FIRE_NEW_SHA, rid
        assert body.count('return default;') == 1 and 'return 0;' not in body
        base = '\n'.join(ROWS[rid]['body'])
        assert base.count('return 0;') == 1
        assert body == base.replace('return 0;', 'return default;')
        assert len(body.splitlines()) == len(ROWS[rid]['body'])


@pytest.mark.game
def test_fixture_controls_byte_identical():
    u = [mi for rid, mi in CONTROL.items() if ROWS[rid]['fixture'] == 'unitask']
    s = [mi for rid, mi in CONTROL.items() if ROWS[rid]['fixture'] != 'unitask']
    got = {}
    if u:
        got.update(_relift('unitask', sorted(u)))
    if s:
        got.update(_relift('survivors-roguelike-kit', sorted(s)))
    for rid, mi in CONTROL.items():
        assert _sha(got[mi]) == ROWS[rid]['body_sha256'], rid
        assert got[mi] == '\n'.join(ROWS[rid]['body'])
        assert got[mi] == 'return 0;'


@pytest.mark.game
def test_prior_round_fire_rows_byte_identical():
    got = _relift('unitask', sorted(PRIOR_FIRE_SHA))
    for mi, sha in PRIOR_FIRE_SHA.items():
        assert _sha(got[mi]) == sha, mi
