"""The optional Rust mask kernel must be byte-identical to the Python one.

`il2cpp/text.py` swaps `mask_spans` for `native/maskkernel` when that crate is
built (cargo, see its README). A fresh clone has no kernel, so the Python path
is the default and CI mostly exercises that; these tests are the parity gate for
the machine where the kernel *is* built, and they skip cleanly otherwise.

The cases are the decision table of `_MASK_RE`: a line comment, a terminated and
an unterminated block comment, the block-continuation flag, verbatim strings
with `""`, escaped quotes in strings and char literals, unterminated forms, a
`/*/` that is not a terminator, an empty line, and a multi-byte literal whose
masking must stay the same *character* count (a byte-based mask would shift
every later token span).
"""
import random

import pytest

from il2cpp import text
from il2cpp.native_ext import load

kernel = load('maskkernel')
pytestmark = pytest.mark.skipif(kernel is None,
                                reason='native/maskkernel is not built')

CASES = [
    ('if (a == "x") { }', False),
    ('// a comment "unterminated', False),
    ('/* open block', False),
    ('end */ code', True),
    ('s = @"a""b";', False),
    ('c = \'x\'; d = \'\\\'\';', False),
    ('t = "a\\"b";', False),
    ('/*a*/ x /*b', False),
    ('plain = 1;', False),
    ('x = "héllo"; y = 2;', False),
    ('a = "unterminated string', False),
    ("b = 'unterminated char", False),
    ('c = @"unterminated verbatim', False),
    ('"//" then // real comment', False),
    ('/*/ not a comment end', False),
    ('/**/', False),
    ('"""', False),
    ("'\\''", False),
    ('', False),
    ('\\', False),
    ('x = 1; /* a */ y = 2; //', False),
    ('s = "a\\nb"; t = \'\\n\';', False),
]


def _python_mask(line, in_block):
    saved = text._MASK_KERNEL
    text._MASK_KERNEL = None
    try:
        return text.mask_spans(line, in_block)
    finally:
        text._MASK_KERNEL = saved


@pytest.mark.parametrize('line,in_block', CASES)
def test_kernel_matches_python_on_decision_table(line, in_block):
    assert kernel.mask_spans(line, in_block) == _python_mask(line, in_block)


def test_kernel_matches_python_on_random_lines():
    rnd = random.Random(20_111_16)
    alphabet = list('ab;{}()"\'@/*\\ \n<>') + ['é', '\x00', 'x1']
    for _ in range(400):
        line = ''.join(rnd.choice(alphabet) for _ in range(rnd.randrange(0, 40)))
        for in_block in (False, True):
            assert kernel.mask_spans(line, in_block) == _python_mask(line, in_block), (
                'mask mismatch on %r in_block=%s' % (line, in_block))


def test_masking_is_idempotent_and_length_preserving():
    for line, in_block in CASES:
        masked, _ = _python_mask(line, in_block)
        assert len(masked) == len(line)
        again, _ = _python_mask(masked, False)
        assert again == masked
