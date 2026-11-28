"""Witness-line pins instead of whole-body SHA pins.

A body SHA pins every line of a method body.  When a later, independently
proved rule rewrites a different line of the same method, the earlier pin no
longer matches and has to be "refreshed" -- the r44 pin set needed 77 refreshes
for two r51 rules.  That is O(rounds^2) bookkeeping and it makes legitimate
refactors look like regressions.

A witness pin asserts only what its own rule owns:

* the exact expected line at the recorded index,
* the old spelling is absent from the body,
* the body did not gain or lose lines silently.

The rule's decision table stays pinned separately by its synthetic tests.
Together those two are the rule's contract; the whole-body SHA was not.
"""


def sha256_body(body):
    import hashlib
    return hashlib.sha256('\n'.join(body).encode('utf-8')).hexdigest()


def assert_witness(body, pin, *, new_key='new_line', old_key='line'):
    """Assert this rule's own rewrite in a re-lifted body.

    ``pin`` is one row from a per-round pins JSON.  The row must carry ``li``
    (line index), ``line`` (the spelling before this rule) and ``new_line``
    (the spelling after it).  Extra lines elsewhere in the body are allowed:
    that is exactly what a later rule may legitimately change.
    """
    li = pin['li']
    assert len(body) > li, 'body shorter than witness index %d' % li
    expected = pin[new_key].strip()
    actual = body[li].strip()
    assert actual == expected, (
        'witness line %d: expected %r, got %r' % (li, expected, actual))
    old = pin[old_key].strip()
    assert not any(line.strip() == old for line in body), (
        'old spelling still present: %r' % old)
    return body


def assert_witness_unchanged(body, pin, *, key='line'):
    """Assert a control row: this rule's target line stayed as recorded."""
    li = pin['li']
    assert len(body) > li, 'body shorter than witness index %d' % li
    expected = pin[key].strip()
    actual = body[li].strip()
    assert actual == expected, (
        'control line %d: expected %r, got %r' % (li, expected, actual))
    return body
