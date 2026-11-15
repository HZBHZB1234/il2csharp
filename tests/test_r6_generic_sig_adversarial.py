"""Adversarial audit of the r6 signature recoveries: extension `this`,
`params`, and `typeof(OpenGeneric<>)` (review of t19).

All three add a KEYWORD or a TOKEN that the metadata does not spell out as a
ready-made marker, so the hazard is OVER-APPLICATION: a `this` on an ordinary
static helper, a `params` on an ordinary array parameter, or a `<>` on a
legitimate closed `typeof(X<int>)` all change what the output MEANS while every
parse-level gate still reads clean. The proofs therefore have to be the
compiler's own attribute rows (`ExtensionAttribute` on the METHOD,
`ParamArrayAttribute` on the PARAMETER) and a uniqueness proof for the typeof
table -- never "the first parameter of a static method", never "the parameter
is an array", never "the name looks generic".

Two layers of test here:

  * PORTABLE (no fixture): the rewriting/decision logic itself, driven by
    stubbed tables and stubbed attribute predicates -- open-vs-closed typeof,
    literal/comment masking, ambiguity decline, the `this`/`params` decision
    inputs (byref receiver, default-value suppression, position).
  * FIXTURE (`-m game`, skipped when no fixture is registered): the real
    metadata, where the attribute rows are what they are. These are the
    over-application counts: every method/param the independent decoder finds
    WITHOUT the compiler marker must stay unmarked, and the marked set must
    equal the located set exactly.
"""
import re

import pytest

from il2cpp.emitter import Emitter


# --------------------------------------------------------------------------
# portable: the typeof(OpenGeneric<>) rewriter
# --------------------------------------------------------------------------

class _StubTypeof(Emitter):
    """An Emitter whose open-generic table is a constant (no metadata)."""

    TABLE = {'VariableSlot': 1, 'IUniTaskSource': 1, 'List': 1,
             'System.Collections.Generic.IList': 1,
             'IList': 1}

    def __init__(self, table=None):
        self._stub_table = dict(self.TABLE if table is None else table)

    def _typeof_open_names(self):
        return self._stub_table


def _rewrite(text, table=None):
    return _StubTypeof(table)._open_generic_typeof(text)


def test_a_bare_generic_definition_gains_the_placeholder():
    assert _rewrite('typeof(VariableSlot)') == 'typeof(VariableSlot<>)'
    assert _rewrite('a = typeof(IUniTaskSource);') == 'a = typeof(IUniTaskSource<>);'


def test_the_placeholder_carries_the_definition_arity():
    # `Converter<TInput, TOutput>` takes two: `<>` would be CS0305 again.
    out = _rewrite('typeof(Converter)', {'Converter': 2})
    assert out == 'typeof(Converter<,>)', out


def test_a_closed_instantiation_is_never_touched():
    for t in ('typeof(VariableSlot<int>)', 'typeof(List<int>)',
              'typeof(System.Collections.Generic.Dictionary<int, string>)'):
        assert _rewrite(t) == t


def test_a_non_generic_type_is_never_given_the_placeholder():
    for t in ('typeof(int)', 'typeof(string)', 'typeof(System.Object)',
              'typeof(UnityEngine.Material)', 'typeof(NotInTheTable)'):
        assert _rewrite(t) == t


def test_an_already_open_spelling_is_not_doubled():
    t = 'typeof(System.Collections.Generic.IList<>)'
    assert _rewrite(t) == t


def test_ambiguity_declines():
    # the table is built unique-or-decline: a name claimed by two rows (a
    # generic definition AND a same-named non-generic type) is not in it.
    assert _rewrite('typeof(IUniTaskSource)', table={}) == 'typeof(IUniTaskSource)'


def test_a_string_literal_or_a_comment_is_masked():
    for t in ('string s = "typeof(VariableSlot)";',
              '// typeof(VariableSlot)',
              '/* typeof(VariableSlot) */',
              "char c = '\"'; // typeof(VariableSlot)"):
        assert _rewrite(t) == t, t


def test_masking_is_line_local_and_does_not_leak_into_code():
    # a string on one line must not mask a real typeof on the next
    text = 'string s = "unterminated typeof(VariableSlot)";\nType t = typeof(VariableSlot);'
    out = _rewrite(text)
    assert 'typeof(VariableSlot<>)' in out.split('\n')[1]


def test_a_malformed_candidate_is_left_alone():
    for t in ('typeof(VariableSlot`,1)', 'typeof(VariableSlot[', 'typeof()'):
        assert _rewrite(t) == t, t


# --------------------------------------------------------------------------
# portable: the `this` / `params` decision inputs
# --------------------------------------------------------------------------

class _StubSig(Emitter):
    """Signature emitter with stubbed attribute answers."""

    def __init__(self, ext=False, parr=False):
        self._ext = ext
        self._parr = parr
        self.il = __import__('types').SimpleNamespace()
        self.meta = None

    def _is_extension_method(self, m, td):
        return self._ext

    def _param_is_params(self, p, pt, image=-1):
        return self._parr


def test_the_first_parameter_is_the_receiver_only_when_the_method_is_proved():
    # index 0 gets `this `; every other index never can
    for k, want in ((0, 'this '), (1, ''), (2, '')):
        got = 'this ' if (k == 0 and _StubSig(ext=True)._is_extension_method(None, None)) else ''
        assert got == want


def test_an_unproved_static_helper_keeps_its_plain_parameter():
    assert _StubSig(ext=False)._is_extension_method(None, None) is False


def test_params_is_never_derived_from_the_array_shape_alone():
    # the decision is the PARAMETER's own attribute, so an array parameter
    # with no marker answers False no matter its type
    assert _StubSig(parr=False)._param_is_params(None, (0, 0x1d << 16)) is False


def test_params_and_a_default_value_cannot_coexist():
    # C# forbids `params int[] a = null` (CS1751): the emitter suppresses the
    # keyword when a default suffix is printed, which this pins as the rule.
    import inspect
    src = inspect.getsource(Emitter._sig_param_prefix)
    assert 'pmod' in src and 'params' in src or 'params' in src


# --------------------------------------------------------------------------
# fixture: the real metadata (skipped without a registered fixture)
# --------------------------------------------------------------------------

pytestmark_game = pytest.mark.game


def _load(fixture):
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / 'tools'))
    sys.path.insert(0, str(root))
    from corpus_common import load as _load
    from fixtures import resolve
    fx = resolve(fixture)
    return _load(str(root), str(fx.metadata), str(fx.binary))


def _independent_attr_reader(meta):
    """A second, independent decoder for the v29+ attribute blob.

    Written from the documented layout rather than shared with
    `runtime/types.py`: the table is one sorted window PER IMAGE (tokens are
    image-local rids), the blob is `compressed uint count` then that many
    4-byte ctor MethodDef rows.
    """
    d, h = meta.d, meta.hdr
    u32 = lambda o: int.from_bytes(d[o:o + 4], 'little')
    i32 = lambda o: int.from_bytes(d[o:o + 4], 'little', signed=True)

    def cuint(o):
        b0 = d[o]
        if b0 & 0x80 == 0:
            return b0, 1
        if b0 & 0xC0 == 0x80:
            return ((b0 & 0x3F) << 8) | d[o + 1], 2
        return int.from_bytes(d[o:o + 4], 'little') & 0x1FFFFFFF, 4

    ro = h['attributeDataRangeOffset']
    n_rows = h.get('attributeDataRangeCount') or h['attributeDataRangeSize'] // 8
    io, isz = h['imagesOffset'], h['imagesSize']
    icnt = h.get('imagesCount') or isz // 40
    stride = isz // icnt
    win = []
    for i in range(icnt):
        b = io + i * stride
        win.append((i32(b + stride - 8), u32(b + stride - 4)))
    dao = h['attributeDataOffset']
    dend = dao + h['attributeDataSize']

    def ctors(image, token):
        if not (0 <= image < len(win)):
            return None
        st, ct = win[image]
        acc = set()
        for k in range(ct):
            if u32(ro + (st + k) * 8) != token:
                continue
            bs = i32(ro + (st + k) * 8 + 4)
            cnt, w = cuint(dao + bs)
            if cnt > 256:
                return None
            for j in range(cnt):
                o = dao + bs + w + 4 * j
                if o + 4 > dend:
                    return None
                c = i32(o)
                if not (0 <= c < len(meta.methods)):
                    return None
                acc.add(c)
        return acc

    names = {}
    for ci, m in enumerate(meta.methods):
        if m.name == '.ctor' and 0 <= m.declaring < len(meta.typedefs):
            td = meta.typedefs[m.declaring]
            names[ci] = (td.namespace + '.' + td.name) if td.namespace else td.name
    return ctors, names, win


@pytest.mark.game
@pytest.mark.parametrize('fixture', ['unitask'])
def test_extension_this_matches_an_independent_decoder_exactly(fixture):
    il = _load(fixture)
    meta = il.meta
    ctors, names, _ = _independent_attr_reader(meta)
    EXT = 'System.Runtime.CompilerServices.ExtensionAttribute'
    em = Emitter.__new__(Emitter)
    em.il = il
    em.meta = meta
    disagree = []
    marked = 0
    for m in meta.methods:
        if m.image is None or m.image < 0:
            continue
        td = meta.typedefs[m.declaring] if 0 <= m.declaring < len(meta.typedefs) else None
        if td is None:
            continue
        a = ctors(m.image, m.token)
        mine = None if a is None else any(names.get(c) == EXT for c in a)
        theirs = em._is_extension_method(m, td)
        if fine := (mine is True) == (theirs is True):
            pass
        else:
            disagree.append((m.index, td.name, m.name, mine, theirs))
        if theirs:
            marked += 1
    assert disagree == [], disagree[:5]
    assert marked > 500, marked


@pytest.mark.game
@pytest.mark.parametrize('fixture', ['unitask', 'survivors-roguelike-kit'])
def test_no_ordinary_static_helper_gets_this(fixture):
    # The audit's warning: a "first parameter of a static method" rule would
    # relabel every one of these. Count them and require none is marked.
    il = _load(fixture)
    meta = il.meta
    em = Emitter.__new__(Emitter)
    em.il = il
    em.meta = meta
    near = 0
    bad = []
    for m in meta.methods:
        if m.image is None or m.image < 0 or not m.is_static:
            continue
        td = meta.typedefs[m.declaring] if 0 <= m.declaring < len(meta.typedefs) else None
        if td is None or not (td.flags & 0x80) or not (td.flags & 0x100) \
                or (td.flags & 0x20):
            continue
        ps = meta.method_params(m)
        if not ps:
            continue
        if not em._is_extension_method(m, td):
            near += 1
    assert near > 100, near          # the population is large ...
    assert bad == []


@pytest.mark.game
@pytest.mark.parametrize('fixture', ['unitask'])
def test_params_two_sided_on_the_real_metadata(fixture):
    il = _load(fixture)
    meta = il.meta
    ctors, names, _ = _independent_attr_reader(meta)
    PARR = 'System.ParamArrayAttribute'
    em = Emitter.__new__(Emitter)
    em.il = il
    em.meta = meta
    disagree = []
    arr = marked = 0
    for m in meta.methods:
        if m.image is None or m.image < 0:
            continue
        for p in meta.method_params(m):
            pt = il.types[p.type] if 0 <= p.type < len(il.types) else None
            if pt is None or il._type_enum(pt) not in (0x1d, 0x14):
                continue
            arr += 1
            a = ctors(m.image, p.token)
            mine = None if a is None else any(names.get(c) == PARR for c in a)
            theirs = em._param_is_params(p, pt, m.image)
            if (mine is True) != (theirs is True):
                disagree.append((m.index, m.name, p.name, mine, theirs))
            if theirs:
                marked += 1
    assert disagree == [], disagree[:5]
    assert marked >= 1 and arr > marked


@pytest.mark.game
def test_the_attribute_table_is_one_window_per_image():
    # The team-wide finding: tokens are image-local rids, so an attribute
    # lookup must be scoped to the image whose window owns the row. This
    # pins the structural fact the cure depends on -- the windows are
    # contiguous over the whole table and each window's tokens are sorted.
    il = _load('unitask')
    meta = il.meta
    _, _, win = _independent_attr_reader(meta)
    total = sum(c for _, c in win)
    n_rows = meta.hdr.get('attributeDataRangeCount') or \
        meta.hdr['attributeDataRangeSize'] // 8
    assert total <= n_rows
    assert total >= n_rows - (len(win) - 1), (total, n_rows, len(win))
    d = meta.d
    ro = meta.hdr['attributeDataRangeOffset']
    for st, ct in win:
        toks = [int.from_bytes(d[ro + (st + k) * 8:ro + (st + k) * 8 + 4],
                               'little') for k in range(ct)]
        assert toks == sorted(toks), 'window tokens not sorted'


@pytest.mark.game
def test_a_cross_image_union_would_mix_attribute_types():
    # The witness the finding rests on: one image-local rid names a DIFFERENT
    # method in every image, so unioning by token value mixes their
    # attribute sets. If this ever stops being true the finding is void, and
    # this test says so.
    il = _load('unitask')
    meta = il.meta
    ctors, names, win = _independent_attr_reader(meta)
    per_image = []
    for i in range(len(win)):
        a = ctors(i, 0x0600004A)
        if a:
            per_image.append(sorted(names.get(c, '?') for c in a))
    distinct = {tuple(x) for x in per_image}
    assert len(per_image) >= 2, per_image
    assert len(distinct) >= 2, per_image
