
def test_fingerprint_note_warns_on_a_stale_pin():
    """A pin from another source tree must be called out, not silently diffed.

    With several agents editing one working tree, a stale pin reports every
    teammate's edit as a change in the caller's change-set: round 6 read 266
    phantom changes at the start of a session and 395 by the end.
    """
    from tools.probe_slice import fingerprint_note

    note = fingerprint_note({'source_sha256': 'aaaa'}, {'source_sha256': 'bbbb'})
    assert note and 'DIFFERENT source tree' in note
    assert 'aaaa' in note and 'bbbb' in note
    # matching fingerprints say nothing
    assert fingerprint_note({'source_sha256': 'same'}, {'source_sha256': 'same'}) is None
    # a pin that predates the field, or a report that could not fingerprint, stays quiet
    assert fingerprint_note({}, {'source_sha256': 'bbbb'}) is None
    assert fingerprint_note({'source_sha256': 'aaaa'}, {}) is None
    assert fingerprint_note({}, {}) is None
    # malformed inputs must not raise
    assert fingerprint_note(None, None) is None
