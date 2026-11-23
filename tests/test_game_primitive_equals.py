"""r16-t3/t65 game pins: seven real callers of the folded primitive Equals.

Witness VAs, expected Equals counts and the unchanged control are adapted from
`validation_reports/r16_call_recall/rev_b_pin.json` (r16-rev-b's independent
A/B pin). All eight callers live on the `unitask` fixture. A body assertion is
structural -- the number of `.Equals(` calls and the absence of the shared
`sub_180e4c380` marker -- not a hash or a full body snapshot. Disabling
`_shared_primitive_equals_target` (pre-ec79afb behaviour) makes the seven
positive pins fail with zero Equals calls and the raw marker restored.
"""
import pytest

pytestmark = pytest.mark.game('unitask')

# (caller VA, owner name, expected Equals calls, upper bound on the remaining
# honest shared-equality markers). The bound is rev-b's active-site count from
# the pin file: scalar-int comparisons are named, a struct comparison at the
# same address stays `sub_`, and unrelated recent passes may name a few more.
WITNESSES = [
    (0x180f949d0, 'BoundsIntEqualityComparer.Equals', 2, 4),
    (0x180f983d0, 'RangeIntEqualityComparer.Equals', 1, 1),
    (0x180f98590, 'RectIntEqualityComparer.Equals', 4, 0),
    (0x180fa4480, 'Vector2IntEqualityComparer.Equals', 1, 1),
    (0x180fa45e0, 'Vector3IntEqualityComparer.Equals', 3, 0),
    (0x1811bd330, 'ListViewDraggerExtension.GetRecycledItemFromId', 2, 1),
    (0x1811bd4c0, 'ListViewDraggerExtension.GetRecycledItemFromIndex', 1, 1),
]
CONTROL = (0x180f94d10, 'Color32EqualityComparer.Equals')


def _lift(raw_game_decompiler, va):
    il, dec = raw_game_decompiler
    for m in il.meta.methods:
        if m.addr == va:
            td = il.meta.typedefs[m.declaring]
            assert m.name in ('Equals', 'GetRecycledItemFromId',
                              'GetRecycledItemFromIndex')
            return '\n'.join(dec.lift_method(m, td))
    raise AssertionError('caller VA not in fixture: %s' % hex(va))


@pytest.mark.parametrize('va,name,expected,sub_bound', WITNESSES,
                         ids=['%s' % hex(v) for v, _, _, _ in WITNESSES])
def test_folded_equals_named(raw_game_decompiler, va, name, expected, sub_bound):
    body = _lift(raw_game_decompiler, va)
    assert body.count('.Equals(') == expected, (name, body)
    assert body.count('sub_180e4c380') <= sub_bound, (name, body)


def test_no_equals_on_non_int_control(raw_game_decompiler):
    va, name = CONTROL
    body = _lift(raw_game_decompiler, va)
    assert '.Equals(' not in body, (name, body)
