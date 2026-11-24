"""r30-t1 pins: non-leaf zero-RAX epilogue return in a reference method.

The product mechanism is a BODY-TEXT pass on the final rendered body
(`il2cpp/dec/refzero.py`), wired at the `Decompiler.lift_method` choke.  It is
deliberately NOT the r19--r29 return-literal emitter: `leafreturns.py`,
`dec/analyze.py` and `dec/emit.py` stay AST-identical and their pins
byte-identical.  The decision mirror has exactly the scout's 13 enumerated
ALLOWED_KEYS (the task brief says "14" but lists 13; `rule.py` and pins.json
use those 13 names).

REVERT DETECTOR: the module-level import below names the new product module.
On unmodified HEAD 2468b0b it raises ImportError at collection time, so no
test in this file can pass on a revert.

Portable pins cover the full rule truth table, every gate, the sharp four-way
same-site split and the five one-key fact controls.  Real-fixture pins pin the
three fire bodies, the five byte-identical controls, and four r20/r21 fire
rows that must not move.
"""
import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from iced_x86 import Decoder

from il2cpp.dec.refzero import (  # revert detector
    ALLOWED_KEYS, FORBIDDEN, REFERENCE_TE, R21_STUB_LEN, SHAPE,
    decide, make_facts, native_facts, body_facts, strict_zero_sites,
    rewrite_zero_rax_reference_return,
)

ROOT = Path(__file__).resolve().parents[1]
PINS = json.loads((ROOT / 'validation_reports/r30_scout/pins.json').read_text(encoding='utf-8'))

FIRE = {'W1': 3170, 'W2': 3860, 'W3': 6597}
CONTROL = {'C1': 765, 'C2': 32837, 'C3': 83410, 'C4': 40, 'C5': 7209}
# SHA of the pinned base body with its single bare `return 0;` respelled.
FIRE_NEW_SHA = {
    'W1': 'be826abecc8c3070c39b8ca8c2419c919dedae014cbd9970e5e554b815b55f00',
    'W2': 'f0e3bb3e39749f98d5dc55994b1a9e8f027e1b544f41e3853b0ea8603c3e2a96',
    'W3': 'e98ba49164896b2bdb292d1065b82a69adee22db757134c7cfe5764e3936351b',
}
# r20/r21 fire rows that the new mechanism must leave byte-identical.
PRIOR_FIRE_SHA = {
    20213: 'edd268afda36e6b12d5734afaafcb761c88d16694470c62dc416f99740e09d70',
    20214: 'f9073f597fec8fc4d809af94b5c97d56626e6b9df9eea080b5e68868bc05757b',
    25294: '4ad2292cb6c5c2d31325739acfa4452421493ab7819e55fbaef0c55ac99bab33',
    7209: '4ad2292cb6c5c2d31325739acfa4452421493ab7819e55fbaef0c55ac99bab33',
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
    return dict(PINS[rid]['facts'])


# ---------------------------------------------------------------------------
# decision-key discipline (portable)
# ---------------------------------------------------------------------------

def test_allowed_keys_exact_and_forbidden_disjoint():
    assert ALLOWED_KEYS == frozenset((
        'ret_te', 'ret_closed', 'ret_is_byref', 'ret_reference',
        'native_shape', 'site_count', 'extent_len', 'byte_exact',
        'no_prefix', 'one_byte_ret', 'site_n_tail',
        'body_zero_returns', 'body_other_int_returns',
    ))
    for token in ('va', 'owner', 'name', 'source', 'sample_constant',
                  'majority', 'candidate_order', 'owner_identity', 'fixture', 'mi'):
        assert token in FORBIDDEN
    assert not (ALLOWED_KEYS & FORBIDDEN)
    assert REFERENCE_TE == frozenset((0x0e, 0x12, 0x13, 0x14, 0x15, 0x1c, 0x1d))
    assert R21_STUB_LEN == 2 and SHAPE == 'zero_rax_epilogue_ret'


def test_decide_rejects_extra_or_missing_keys():
    f = _facts('W1')
    with pytest.raises(ValueError):
        decide(dict(f, mi=3170))
    with pytest.raises(ValueError):
        decide({k: v for k, v in f.items() if k != 'site_n_tail'})


@pytest.mark.parametrize('rid', sorted(PINS))
def test_pin_truth_table(rid):
    fires, expr = decide(_facts(rid))
    assert fires == (PINS[rid]['role'] == 'fire')
    assert expr == ('return null;' if fires else None)


# ---------------------------------------------------------------------------
# per-gate declines, one key at a time (portable)
# ---------------------------------------------------------------------------

_GATE_MUTATIONS = [
    # G1 -- own return metadata
    ('G1_ret_reference', dict(ret_reference=False)),
    ('G1_ret_te_int', dict(ret_te=0x08)),
    ('G1_ret_te_pointer', dict(ret_te=0x0f)),
    ('G1_ret_closed', dict(ret_closed=False)),
    ('G1_ret_byref', dict(ret_is_byref=True)),
    # G2 -- one strict native site
    ('G2_site_count', dict(site_count=2)),
    ('G2_byte_exact', dict(byte_exact=False)),
    ('G2_no_prefix', dict(no_prefix=False)),
    ('G2_one_byte_ret', dict(one_byte_ret=False)),
    ('G2_site_n_tail', dict(site_n_tail=1)),
    ('G2_native_shape', dict(native_shape='other')),
    # G3 -- r21 complement (extent longer than the 2-insn stub)
    ('G3_extent_len_2', dict(extent_len=2)),
    ('G3_extent_len_1', dict(extent_len=1)),
    # G4 -- one bare zero return, no other bare integer return
    ('G4_no_zero', dict(body_zero_returns=[])),
    ('G4_two_zeros', dict(body_zero_returns=['    return 0;', '    return 0;'])),
    ('G4_other_int', dict(body_other_int_returns=['return 1;'])),
]


@pytest.mark.parametrize('name,mut', _GATE_MUTATIONS)
def test_each_gate_declines(name, mut):
    f = _facts('W1')
    f.update(mut)
    assert decide(f) == (False, None), name
    # flip every mutation back and the fire is restored (genuine one-key gate)
    base = _facts('W1')
    f = dict(base)
    f.update(mut)
    for k in mut:
        f[k] = base[k]
    assert decide(f) == (True, 'return null;'), name


def test_fact_controls_exact_scout_mutations():
    w1 = _facts('W1')
    assert decide(w1) == (True, 'return null;')
    for key, value in (('ret_reference', False), ('extent_len', 2),
                       ('body_zero_returns', []), ('site_count', 2),
                       ('byte_exact', False)):
        f = dict(w1)
        f[key] = value
        assert set(f) == set(w1)
        assert decide(f) == (False, None), key


def test_shared_site_33c0c3_four_way_split():
    """W3 fires; the int, pointer and r21-stub controls share its exact bytes."""
    grp = {rid: PINS[rid] for rid in ('W3', 'C1', 'C4', 'C5')}
    assert {p['site_raw'] for p in grp.values()} == {'33c0c3'}
    assert {rid: decide(_facts(rid))[0] for rid in grp} == {
        'W3': True, 'C1': False, 'C4': False, 'C5': False}


def test_census_controls_decline_for_their_recorded_reasons():
    # C2/C3: multiple bare zeros; C1/C4: wrong return TE; C5: r21 stub.
    assert len(PINS['C2']['facts']['body_zero_returns']) == 2
    assert len(PINS['C3']['facts']['body_zero_returns']) == 5
    assert PINS['C1']['facts']['ret_te'] == 0x08
    assert PINS['C4']['facts']['ret_te'] == 0x0f
    assert PINS['C5']['facts']['extent_len'] == 2
    assert PINS['C5']['body'] == ['return null;']
    for rid in CONTROL:
        assert decide(_facts(rid)) == (False, None)


# ---------------------------------------------------------------------------
# body-text rewrite (portable, synthetic but real iced decoding)
# ---------------------------------------------------------------------------

_SITE = bytes.fromhex('33c04883c4505bc3')   # xor eax,eax; add rsp,0x50; pop rbx; ret
_VA = 0x180000000


def _synthetic(return_te=0x0e, site=_SITE):
    insns = [x for x in Decoder(64, site, ip=_VA)]
    data = bytearray(site + b'\x00' * 32)
    ty = (0, (return_te << 16))
    il = NS(types=[ty],
            _type_enum=lambda t: (t[1] >> 16) & 0xFF,
            _closed_type_key=lambda t: (t[0], t[1]),
            bin=NS(d=data, va2off=lambda va: 0 if va == _VA else None))
    m = NS(return_type=0, addr=_VA)
    dec = NS(L=NS(il=il), _r30_extent=(m, insns))
    body = ['if (x == null)', '{', '    return 0;', '}', 'return x;']
    return dec, m, insns, body


def test_portable_native_and_body_facts_match_witness():
    dec, m, insns, body = _synthetic()
    nf = native_facts(dec.L.il, insns)
    assert nf == dict(native_shape=SHAPE, site_count=1, extent_len=4,
                      byte_exact=True, no_prefix=True, one_byte_ret=True,
                      site_n_tail=4)
    assert body_facts(body) == dict(body_zero_returns=['    return 0;'],
                                    body_other_int_returns=[])
    f = make_facts(dec.L.il, m, insns, body)
    assert set(f) == ALLOWED_KEYS
    assert decide(f) == (True, 'return null;')


def test_rewrite_changes_exactly_one_return_line():
    dec, m, insns, body = _synthetic()
    out = rewrite_zero_rax_reference_return(dec, m, body)
    assert out is not body
    assert out == ['if (x == null)', '{', '    return null;', '}', 'return x;']
    assert sum(a != b for a, b in zip(body, out)) == 1
    assert body[2] == '    return 0;'       # input not mutated


@pytest.mark.parametrize('te', [0x08, 0x0f, 0x02, 0x11])
def test_rewrite_declines_wrong_return_te(te):
    dec, m, insns, body = _synthetic(return_te=te)
    assert rewrite_zero_rax_reference_return(dec, m, body) is body


def test_rewrite_declines_when_extent_not_in_scope():
    dec, m, insns, body = _synthetic()
    dec._r30_extent = (object(), insns)      # stale extent for another method
    assert rewrite_zero_rax_reference_return(dec, m, body) is body


def test_rewrite_declines_two_zero_returns():
    dec, m, insns, body = _synthetic()
    body = ['return 0;', 'return 0;']
    assert rewrite_zero_rax_reference_return(dec, m, body) is body


# ---------------------------------------------------------------------------
# real-fixture pins (hash-verified local fixtures)
# ---------------------------------------------------------------------------

def _locate(fid):
    mp_rel, bp_rel = FIXTURE_REL[fid]
    mp, bp = ROOT / mp_rel, ROOT / bp_rel
    # A worktree checkout has no local fixtures; allow an explicit pair so the
    # pin can run against the same hash-verified fixtures from any tree.
    env_prefix = ('IL2CSHARP_METADATA', 'IL2CSHARP_BINARY') if fid == 'unitask' else (
        'R30_SURVIVORS_METADATA', 'R30_SURVIVORS_BINARY')
    env_m = os.environ.get(env_prefix[0])
    env_b = os.environ.get(env_prefix[1])
    if env_m and env_b and Path(env_m).is_file() and Path(env_b).is_file():
        mp, bp = Path(env_m), Path(env_b)
    if not (mp.is_file() and bp.is_file()):
        pytest.skip('%s fixture is local-only and absent' % fid)
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    if (sha(mp), sha(bp)) != EXPECT_HASH[fid]:
        pytest.skip('%s fixture drift: MethodDef rows are binary-local' % fid)
    return str(mp), str(bp)


def _relift(fid, mis):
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
    got_u = _relift('unitask', [3170])
    got_s = _relift('survivors-roguelike-kit', [3860, 6597])
    got = {**got_u, **got_s}
    for rid, mi in FIRE.items():
        body = got[mi]
        assert _sha(body) == FIRE_NEW_SHA[rid], rid
        assert body.count('return null;') == 1 and 'return 0;' not in body
        base = '\n'.join(PINS[rid]['body'])
        assert base.count('return 0;') == 1
        assert body == base.replace('return 0;', 'return null;')
        assert len(body.splitlines()) == len(PINS[rid]['body'])


@pytest.mark.game
def test_fixture_controls_byte_identical():
    u = {mi: rid for rid, mi in CONTROL.items() if PINS[rid]['fixture'] == 'unitask'}
    s = {mi: rid for rid, mi in CONTROL.items() if PINS[rid]['fixture'] != 'unitask'}
    got = {}
    if u:
        got.update(_relift('unitask', sorted(u)))
    if s:
        got.update(_relift('survivors-roguelike-kit', sorted(s)))
    for mi, rid in {**u, **s}.items():
        assert _sha(got[mi]) == PINS[rid]['body_sha256'], rid
        assert got[mi] == '\n'.join(PINS[rid]['body'])


@pytest.mark.game
def test_prior_round_fire_rows_byte_identical():
    """r20/r21 fire rows (mi20213/20214/25294/7209) must not move."""
    got = _relift('unitask', sorted(PRIOR_FIRE_SHA))
    for mi, sha in PRIOR_FIRE_SHA.items():
        assert _sha(got[mi]) == sha, mi
