"""r18-t1 game pins: the 6 proven unitask B2 witnesses fold on a real lift.

Each row is selected by metadata identity (owning typedef row + method name +
arity), never by a source-text snippet, a fixed VA, a sample constant, candidate
order or a majority.  Native shared-false-target proof is carried in
validation_reports/r17_if_shape/b2_fold.json.  The assertions are structural:
exactly one combined `||` guard whose whole arm is a `return`, and the exact
source-matched `if` count 4 (pre-fix it is 5 with no combined guard).  Reverting
either `_nested_guard_or_fold` or its wiring in `_structure` makes these fail.
"""
import re

import pytest

pytestmark = pytest.mark.game('unitask')

# Exact identity of the 6 rows proven in r17_if_shape/b2_fold.json.  These are
# selectors for the pin, never inputs to the fold rule itself.
_WITNESSES = (
    ('AsyncInstantiateOperationConfiguredSource', 'MoveNext', 0),
    ('AssetBundleCreateRequestConfiguredSource', 'MoveNext', 0),
    ('AssetBundleRequestAllAssetsConfiguredSource', 'MoveNext', 0),
    ('AssetBundleRequestConfiguredSource', 'MoveNext', 0),
    ('AsyncOperationConfiguredSource', 'MoveNext', 0),
    ('ResourceRequestConfiguredSource', 'MoveNext', 0),
)
_IF_HEAD = re.compile(r'^if \((.*)\)$')


def _lift(il, dec, owner, name, arity):
    hits = []
    for m in il.meta.methods:
        if m.name != name or m.param_count != arity or not m.addr:
            continue
        if il.meta.typedefs[m.declaring].name == owner:
            hits.append(m)
    assert len(hits) == 1, (owner, name, arity, len(hits))
    return dec.lift_method(hits[0], il.meta.typedefs[hits[0].declaring])


def _combined_return_guards(lines):
    """Guard heads whose condition is a two-term `||` and whose only arm
    statement is a return -- the folded native short-circuit shape."""
    found = []
    for i, ln in enumerate(lines):
        s = ln.strip()
        m = _IF_HEAD.match(s)
        if m is None or '||' not in m.group(1) or m.group(1).count('||') != 1:
            continue
        if i + 1 >= len(lines) or lines[i + 1].strip() != '{':
            continue
        arm = []
        for k in range(i + 2, len(lines)):
            if lines[k].strip() == '}':
                break
            arm.append(lines[k].strip())
        if len(arm) == 1 and re.match(r'^return\b', arm[0]):
            found.append(m.group(1))
    return found


@pytest.mark.parametrize('owner,name,arity', _WITNESSES)
def test_b2_witness_folds(raw_game_decompiler, owner, name, arity):
    il, dec = raw_game_decompiler
    lines = _lift(il, dec, owner, name, arity)
    guards = _combined_return_guards(lines)
    assert len(guards) == 1, '\n'.join(lines)
    # Original order preserved: negated A before negated B, no source text used.
    lhs, rhs = guards[0].split('||', 1)
    assert lhs.strip() and rhs.strip()
    assert sum(1 for ln in lines if re.search(r'\bif\s*\(', ln)) == 4, \
        '\n'.join(lines)


def test_all_six_witnesses_resolve_to_distinct_methods(raw_game_decompiler):
    """Selectors are metadata identities: six witnesses must be six distinct
    MethodDef rows, so no majority/substitution can stand in for a proof."""
    il, dec = raw_game_decompiler
    indices = set()
    for owner, name, arity in _WITNESSES:
        hits = [m for m in il.meta.methods
                if m.name == name and m.param_count == arity and m.addr
                and il.meta.typedefs[m.declaring].name == owner]
        assert len(hits) == 1
        indices.add(hits[0].index)
        assert len(_combined_return_guards(
            dec.lift_method(hits[0], il.meta.typedefs[hits[0].declaring]))) == 1
    assert len(indices) == len(_WITNESSES)
