"""The post-render chain is a single ordered contract, not three copies.

Regression guard for the de-maintenance work that collapsed the triplicated
``lift_method`` chain into ``_apply_post_render_body_passes``.  The order is
load-bearing: every pass promises that a decline returns its input
byte-for-byte and that it is disjoint from the ones before it.  A missed
insertion on one recovery path used to change that path's output silently.
"""

import inspect

from il2cpp.dec.build import _BuildMixin

# Inner-to-outer, exactly the historical nesting order.  Renaming or
# reordering any entry requires proving output equivalence against the pins.
EXPECTED_ORDER = (
    '_r30_zero_rax_body_pass',
    '_r40_char_body_pass',
    '_r41_int_body_pass',
    '_r42_uint_body_pass',
    '_r42_enum_body_pass',
    '_r42B_bool_int_body_pass',
    '_r43_refzero_body_pass',
    '_r43_bool01_body_pass',
    '_r45_objbool_body_pass',
    '_r45_B_objboolcall_body_pass',
    '_r46_A_floatbits_body_pass',
    '_r46_B_bool_int_body_pass',
    '_r48_U_narrowuint_body_pass',
    '_r49_D1_zerofloat_body_pass',
    '_r49_A1_intwide_body_pass',
    '_r50_B2_wideshift_body_pass',
    '_r51_C5_varshift_body_pass',
)


def _recording_decompiler():
    """A Dec shell whose only live methods are the 17 recorded passes."""
    dec = _BuildMixin.__new__(_BuildMixin)
    seen = []

    def record(name):
        def wrapper(self, m, lines):
            seen.append(name)
            return list(lines)
        return wrapper

    for name in EXPECTED_ORDER:
        setattr(dec, name, record(name).__get__(dec, type(dec)))
    return dec, seen


def test_single_chain_runs_every_pass_exactly_once_in_historical_order():
    dec, seen = _recording_decompiler()
    out = dec._apply_post_render_body_passes(object(), ['seed'])
    assert out == ['seed']
    assert tuple(seen) == EXPECTED_ORDER


def test_lift_method_has_one_chain_entry_and_no_inline_pass_calls():
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('_apply_post_render_body_passes(') == 3
    for name in EXPECTED_ORDER:
        assert name not in src, name


def test_expected_order_has_no_duplicates():
    assert len(EXPECTED_ORDER) == len(set(EXPECTED_ORDER)) == 17
