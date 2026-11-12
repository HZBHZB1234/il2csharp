"""Real-fixture gates for tools/il2cs_warm.py.

The daemon's whole value proposition is "same answer, without paying the cold
load again".  These tests pin the parts of that claim that only a real binary
can prove:

1. **Reuse is deterministic.**  A long-lived ``Decompiler`` produces the same
   body for a method whether it is lifted first or four hundred lifts later,
   and in either order.  Without this, a warm process is not a cache, it is a
   source of order-dependent output.
2. **The cached throw-helper proof is equivalent.**  Injecting
   ``Lifter.eh_helper_set`` from ``.warm/<fixture>/eh-cache.json`` skips a
   35-48s scan; the bodies must be byte-identical to a fresh scan.
3. **The session reset is cheap and clean.**  ``restart`` builds a new
   Lifter/Decompiler in seconds and yields the same bodies.

Everything here is skipped when no fixture is registered.
"""
import os
import sys

import pytest

from game_support import lift_text

pytestmark = pytest.mark.game('limbus')


def _sample(il, dec, count=8):
    """A deterministic spread of methods: smallest, middle, largest bodies.

    Sorted by native extent, so the sample covers trivial getters through
    multi-hundred-line bodies rather than whatever happens to sit at row 0.
    """
    methods = [m for m in il.meta.methods if m.addr]

    def extent(m):
        nxt = il.next_method_start(m.addr)
        return (nxt - m.addr) if nxt else 0

    ordered = sorted(methods, key=lambda m: (extent(m), m.index))
    step = max(1, len(ordered) // count)
    return ordered[::step][:count]


def _bodies(il, dec, picks):
    return {m.index: lift_text(il, dec, m.index) for m in picks}


# --------------------------------------------------------------- 1. reuse

def test_long_lived_decompiler_is_order_independent(baseline_game_decompiler):
    """Forward order and reverse order must agree, method by method."""
    il, dec = baseline_game_decompiler
    picks = _sample(il, dec)
    forward = _bodies(il, dec, picks)
    backward = _bodies(il, dec, list(reversed(picks)))

    for mi in forward:
        assert forward[mi] == backward[mi], (
            'method %d renders differently depending on lift order; a warm '
            'process would hand out order-dependent output' % mi)


def test_long_lived_decompiler_matches_a_fresh_one(baseline_game_decompiler):
    """Session reuse must not accumulate state into later bodies."""
    from il2cpp import Decompiler, Lifter

    il, dec = baseline_game_decompiler
    picks = _sample(il, dec)
    reused = _bodies(il, dec, picks)

    for m in picks:
        fresh = Decompiler(Lifter(il))
        assert reused[m.index] == lift_text(il, fresh, m.index), (
            'method %d differs between a reused and a fresh Decompiler'
            % m.index)


# ----------------------------------------------------- 2. cached EH proof

def test_injected_eh_proof_matches_a_fresh_scan(baseline_game_decompiler):
    """The disk cache must be equivalent to recomputing the proof."""
    from il2cpp import Decompiler, Lifter

    il, dec = baseline_game_decompiler
    dec._ensure_eh_helper_set()
    proven = dict(getattr(dec.L, 'eh_helper_set', None) or {})
    assert proven, 'this fixture is expected to prove at least one throw helper'

    picks = _sample(il, dec)
    scanned = _bodies(il, dec, picks)

    injected_lifter = Lifter(il)
    injected_lifter.eh_helper_set = dict(proven)
    injected = _bodies(il, Decompiler(injected_lifter), picks)

    for mi in scanned:
        assert scanned[mi] == injected[mi], (
            'method %d differs when the throw-helper proof comes from cache '
            'instead of a fresh scan' % mi)


def test_eh_cache_round_trips_the_real_fixture(game_fixture, baseline_game_decompiler):
    """The daemon's own cache reader accepts what it writes."""
    sys.path.insert(0, os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
    import il2cs_warm as W

    il, dec = baseline_game_decompiler
    dec._ensure_eh_helper_set()
    proven = dict(getattr(dec.L, 'eh_helper_set', None) or {})

    log = W._Log(os.path.join(str(game_fixture.game_dir), 'warm-test.log'))
    session = W.WarmSession(os.path.dirname(str(game_fixture.game_dir)),
                            game_fixture, log)
    session.source_digest = 'test-digest'
    payload = session._eh_identity()
    payload['helpers'] = {str(va): role for va, role in proven.items()}
    W._write_json_atomic(session.paths['eh'], payload)
    try:
        assert session._eh_cache_get() == proven
    finally:
        try:
            os.unlink(session.paths['eh'])
        except OSError:
            pass


# --------------------------------------------------------- 3. session reset

def test_session_reset_preserves_bodies(baseline_game_decompiler):
    """`restart` rebuilds the session; the bodies must not move."""
    from il2cpp import Decompiler, Lifter

    il, dec = baseline_game_decompiler
    picks = _sample(il, dec)
    before = _bodies(il, dec, picks)

    dec._ensure_eh_helper_set()
    proven = dict(getattr(dec.L, 'eh_helper_set', None) or {})
    lifter = Lifter(il)
    lifter.eh_helper_set = dict(proven)          # what `restart` does
    after = _bodies(il, Decompiler(lifter), picks)

    for mi in before:
        assert before[mi] == after[mi], (
            'method %d changed across a session reset' % mi)


# ------------------------------------------- 4. body text is the real thing

def test_warm_lift_text_is_non_empty_for_real_methods(baseline_game_decompiler):
    """A warm lift must return actual lifted C#, not a marker or a stub."""
    il, dec = baseline_game_decompiler
    picks = _sample(il, dec)
    bodies = _bodies(il, dec, picks)
    assert len(bodies) == len(picks)
    assert any(len(body.splitlines()) > 1 for body in bodies.values())
    assert not all(body.startswith('/*') for body in bodies.values())
