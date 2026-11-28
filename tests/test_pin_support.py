"""Unit checks for the witness-line pin helper (no fixtures needed)."""

import pytest

from _pin_support import assert_witness, assert_witness_unchanged, sha256_body


PIN = {'li': 2, 'line': 'X = 0;', 'new_line': 'X = null;'}


def test_witness_accepts_the_rule_own_rewrite():
    body = ['class C {', 'void M() {', '    X = null;', '}']
    assert assert_witness(body, PIN) is body


def test_witness_tolerates_other_lines_changing():
    body = ['class C {', 'void LATER() {', '    X = null;', '}']
    assert assert_witness(body, PIN) is body


def test_witness_rejects_old_spelling_anywhere():
    body = ['class C {', 'X = 0;', 'X = null;']
    with pytest.raises(AssertionError, match='old spelling'):
        assert_witness(body, PIN)


def test_witness_rejects_wrong_line():
    with pytest.raises(AssertionError, match='witness line'):
        assert_witness(['a', 'b', 'X = 0;'], PIN)


def test_witness_unchanged_control():
    body = ['a', 'b', 'X = 0;']
    assert assert_witness_unchanged(body, PIN) is body
    with pytest.raises(AssertionError, match='control line'):
        assert_witness_unchanged(['a', 'b', 'X = null;'], PIN)


def test_sha_helper_is_still_available_for_revert_detectors():
    assert sha256_body(['a', 'b']) == sha256_body(['a', 'b'])
    assert sha256_body(['a', 'b']) != sha256_body(['a', 'c'])
