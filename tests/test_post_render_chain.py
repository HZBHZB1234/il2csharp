"""The post-render rules are one ordered table, not three hand-pasted chains.

Regression guard for de-maintenance items 1 and 2.  The order is a contract:
each rule promises a byte-for-byte decline and disjointness from the rules
before it.  A missed insertion on one recovery path used to change that path's
output silently, and adding a rule required touching 51 call sites.
"""

import inspect

import il2cpp.dec.literal_rules as LR
from il2cpp.dec.build import _BuildMixin

# Frozen copies: if the table is reordered, this test must fail and the change
# must be justified by a full output-equivalence gate, not by a silent edit.
EXPECTED_NAMES = (
    'r30', 'r40', 'r41', 'r42-A', 'r42-E', 'r42-B', 'r43-A', 'r43-B',
    'r45-A', 'r45-B', 'r46-A', 'r46-B', 'r48-U', 'r49-D1', 'r49-A1',
    'r50-B2', 'r51-C5',
)
EXPECTED_WRAPPERS = (
    '_r30_zero_rax_body_pass', '_r40_char_body_pass', '_r41_int_body_pass',
    '_r42_uint_body_pass', '_r42_enum_body_pass', '_r42B_bool_int_body_pass',
    '_r43_refzero_body_pass', '_r43_bool01_body_pass', '_r45_objbool_body_pass',
    '_r45_B_objboolcall_body_pass', '_r46_A_floatbits_body_pass',
    '_r46_B_bool_int_body_pass', '_r48_U_narrowuint_body_pass',
    '_r49_D1_zerofloat_body_pass', '_r49_A1_intwide_body_pass',
    '_r50_B2_wideshift_body_pass', '_r51_C5_varshift_body_pass',
)


def test_registry_order_is_the_historical_chain():
    assert LR.RULE_NAMES == EXPECTED_NAMES
    assert tuple(r.wrapper for r in LR.POST_RENDER_RULES) == EXPECTED_WRAPPERS
    assert len(set(LR.RULE_NAMES)) == len(EXPECTED_NAMES)


def test_every_rule_resolves_to_a_callable():
    for rule in LR.POST_RENDER_RULES:
        assert callable(LR.rule_callable(rule)), rule.name
        assert LR.rule_named(rule.name) is rule
        assert LR.rule_for_wrapper(rule.wrapper) is rule


def test_dispatch_runs_each_rule_once_in_table_order(monkeypatch):
    seen = []

    def fake_callable(rule):
        def apply(self, m, lines):
            seen.append(rule.name)
            return list(lines)
        return apply

    monkeypatch.setattr(LR, 'rule_callable', fake_callable)
    dec = _BuildMixin.__new__(_BuildMixin)
    assert dec._apply_post_render_body_passes(object(), ['seed']) == ['seed']
    assert tuple(seen) == EXPECTED_NAMES


def test_lift_method_has_one_chain_entry_and_no_inline_pass_calls():
    src = inspect.getsource(_BuildMixin.lift_method)
    assert src.count('_apply_post_render_body_passes(') == 3
    for name in EXPECTED_WRAPPERS:
        assert name not in src, name


def test_legacy_wrapper_names_still_exist():
    for name in EXPECTED_WRAPPERS:
        assert hasattr(_BuildMixin, name), name


def test_every_rule_declares_a_sunset_condition():
    for rule in LR.POST_RENDER_RULES:
        assert rule.sunset.strip(), rule.name
        assert rule.purpose.strip(), rule.name


def test_rule_ledger_in_sync():
    """docs/post-render-rules.md is the sunset ledger for this table."""
    from pathlib import Path
    doc = (Path(__file__).resolve().parents[1] / 'docs'
           / 'post-render-rules.md').read_text(encoding='utf-8')
    for index, rule in enumerate(LR.POST_RENDER_RULES, 1):
        assert '| %d | %s |' % (index, rule.name) in doc, rule.name
        assert rule.module.replace('.', '/') + '.py' in doc, rule.name
        assert rule.sunset in doc, rule.name
