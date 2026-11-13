"""Fix 200: class-init / GC-flag guard shells left as `data_NNN` placeholders.

Two families share one rendered spelling and one certainty level:

  * the runtime class-init guard whose body every earlier pass emptied —
    `if (data_X != 0) { }` — a pure flag read guarding nothing, so it is a
    no-op and drops.  The same guard already drops for the
    `typeof(X).initialized == 0` and `((byte*)typeof(X)+0xe0)[0]` spellings
    (`drop_empty_init_guards`, 24k sites); the `data_NNN` spelling was the
    one gap.

  * anything else — a guard with a real statement in its body, or the
    `do { ... } while (data_X == 0);` GC-store-barrier retry — is NOT
    touched.  The retry loop's condition is the GC-enabled flag and its
    body carries real stores, so it needs a lifter-side recognition of the
    `lock cmpxchg` card-mark sequence; a text pass cannot prove it and
    must decline (see docs/artifact-fix-report-2026-11-13.md).

Every test below pins one of those two outcomes.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from il2cpp.dec.build import (  # noqa: E402
    drop_empty_init_guards, drop_gc_cardmark_barriers,
    drop_dead_cardmark_fragments,
)


def _run(lines):
    return drop_empty_init_guards(list(lines))


def test_empty_data_guard_is_dropped():
    src = [
        'int x = 1;',
        'if (data_1895718c8 != 0)',
        '{',
        '}',
        'return x;',
    ]
    assert _run(src) == ['int x = 1;', 'return x;']


def test_empty_data_guard_other_comparison_spelling():
    for cond in ('if (data_1895718c8 == 0)',
                 'if (data_18956fe60 != 0)'):
        src = [cond, '{', '}', 'int y = 2;']
        assert _run(src) == ['int y = 2;'], cond


def test_existing_typeof_spelling_still_drops():
    """The pre-existing families must keep working — no regression."""
    src = [
        'if (typeof(Util).initialized == 0)',
        '{',
        '}',
        'Util.DebugLogError(t);',
    ]
    assert _run(src) == ['Util.DebugLogError(t);']


def test_guard_with_a_real_statement_is_kept():
    src = [
        'if (data_1895718c8 != 0)',
        '{',
        '    list2 = list1;',
        '}',
        'int n = 3;',
    ]
    assert _run(src) == src


def test_guard_with_else_is_kept():
    src = [
        'if (data_1895718c8 != 0)',
        '{',
        '}',
        'else',
        '{',
        '    f();',
        '}',
    ]
    assert _run(src) == src


def test_do_while_gc_barrier_retry_is_NOT_touched():
    """The 8 surviving spin sites. A `do { ... } while (data_X == 0);` carries
    real stores and its condition is the GC-enabled flag; the retry is a
    `lock cmpxchg` loop. A text pass must leave it alone."""
    src = [
        'do',
        '{',
        '    ((byte*)num1 + 0x10)[0] = model;',
        '    if (data_1895718c8 != 0)',
        '    {',
        '        while (true)',
        '        {',
        '            goto L_1814ec1a0;',
        '        }',
        '        break;',
        '    }',
        '}',
        'while (data_1895718c8 == 0);',
    ]
    assert _run(src) == src


def test_unrelated_data_guard_with_body_is_kept():
    src = [
        'if (data_188922050 != 0)',
        '{',
        '    this.f = value;',
        '}',
    ]
    assert _run(src) == src


def test_idempotent():
    src = [
        'if (data_1895718c8 != 0)',
        '{',
        '}',
        'if (data_1895718c8 != 0)',
        '{',
        '    a = b;',
        '}',
        'x = 1;',
    ]
    once = drop_empty_init_guards(list(src))
    twice = drop_empty_init_guards(list(once))
    assert once == twice
    assert once == ['if (data_1895718c8 != 0)', '{', '    a = b;', '}', 'x = 1;']


def test_brace_balance_after_drop():
    src = [
        'void F()',
        '{',
        '    if (data_1895718c8 != 0)',
        '    {',
        '    }',
        '    return;',
        '}',
    ]
    out = drop_empty_init_guards(list(src))
    assert out.count('{') + sum(l.count('{') for l in out) - \
        (out.count('}') + sum(l.count('}') for l in out)) == 0
    assert ''.join(out).count('{') == ''.join(out).count('}')


def test_guard_emptied_by_cardmark_passes_closes_on_second_call():
    """fix 200b: the real pipeline order is
         drop_empty_init_guards -> drop_duplicate_raw_stores
         -> drop_gc_cardmark_barriers -> drop_dead_cardmark_fragments,
    so a class-init guard whose body is ONLY Boehm write-barrier residue is
    still non-empty when the guard pass runs, and only becomes empty after
    the card-marker passes. A SECOND guard call must therefore close it.

    Ground truth: AbilityBase..cctor (VA 0x180A9F890) carries exactly this
    body -- a `while ((typeof(X)._f & 8589930496) >> 12 & 63 != 0) { }` plus
    two card-index fragment lines."""
    src = [
        'AbilityBase._AVAILABLE_ATK_TYPES = Util._availableAtkTypes;',
        'if (data_1895718c8 != 0)',
        '{',
        '    while ((typeof(AbilityBase)._AVAILABLE_ATK_TYPES & 8589930496) >> 12 & 63 != 0)',
        '    {',
        '    }',
        '    AbilityBase abilityBase1 = (typeof(AbilityBase)._AVAILABLE_ATK_TYPES & 8589930496) >> 12 & 63;',
        '    AbilityBase abilityBase2 = (typeof(AbilityBase)._AVAILABLE_ATK_TYPES & 8589930496) >> 18;',
        '}',
        'AbilityBase._AVAILABLE_ATTRIBUTE_TYPES = list1;',
        'if (data_1895718c8 != 0)',
        '{',
        '    while (&AbilityBase._AVAILABLE_ATTRIBUTE_TYPES >> 12 & 63 != 0)',
        '    {',
        '    }',
        '}',
        'return;',
    ]
    # pipeline order
    cur = drop_empty_init_guards(list(src))
    assert any('data_1895718c8' in l for l in cur), 'guard still open after pass 1'
    cur = drop_gc_cardmark_barriers(cur)
    cur = drop_dead_cardmark_fragments(cur)
    cur = drop_empty_init_guards(cur)          # fix 200b: the closing call
    assert not any('data_1895718c8' in l for l in cur)
    assert not any('8589930496' in l for l in cur)
    assert any('_AVAILABLE_ATTRIBUTE_TYPES' in l for l in cur), 'real code kept'
    assert ''.join(cur).count('{') == ''.join(cur).count('}')

