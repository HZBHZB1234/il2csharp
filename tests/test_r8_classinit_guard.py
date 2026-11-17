"""Round 8: the degenerate class-init guard (docs/audit-klass-member-r8.md §4.2).

`_class_init_strip` already drops the guard whose body IS the class-init call.
Two degenerate shapes survive it, and they are the whole of the round-8 census'
recoverable subclass:

  * ARMS IDENTICAL -- `if (K) { A } else { B }` with `A` and `B` the same
    statements (the CFG duplicating the block after the init call). All three
    `FileManager.cs` witnesses are this shape (lines 28, 63, 106);
  * REDUNDANT BODY -- `if (K) { x = V; }` where the preceding statement already
    produced `x = V`. All five `TMP_TextEventHandler.cs` witnesses are this
    shape (lines 153, 162, 196, 219, 270).

Both are gated on the IDENTITY clause: the compared token must be a
klass-structure read -- `*(k + 0xe4)`, or `typeof(X).initialized` where no
metadata type that spelling could name declares a STATIC field called
`initialized`. Round 8's census counted 2/6/17 INSTANCE fields of that name and
0 static ones, so the spelling alone proves nothing; this file pins both
directions.
"""
from types import SimpleNamespace as NS

import pytest

from il2cpp import Decompiler

FA_STATIC = 0x10
INT = (0, 0x08 << 16)
STATIC_INT = (0, (0x08 << 16) | FA_STATIC | 6)


def _td(name, namespace='', index=0):
    return NS(name=name, namespace=namespace, index=index, field_start=0,
              field_count=0)


def _host(types=(), *, meta_ok=True):
    """A Decompiler carrying only what `_class_init_strip` proves with.

    `types` is a sequence of `(name, namespace, static_field_names)`; a type
    with `initialized` in its static names is the collision the identity clause
    has to refuse.
    """
    tdefs = []
    static = {}
    for i, (name, namespace, statics) in enumerate(types):
        tdefs.append(_td(name, namespace, index=i))
        if statics:
            static[i] = {0x10 + 8 * k: (nm, STATIC_INT)
                         for k, nm in enumerate(statics)}

    class _Meta:
        def __init__(self):
            self.typedefs = tdefs
            self.fields = []
            self.properties = []
            self.events = []
            self.methods = []

        def getstr(self, c):
            if isinstance(c, str):
                raise TypeError('getstr takes a string-table index')
            return ''

        def type_fields(self, td):
            return []

        def type_methods(self, td):
            return []

    class _Il:
        types = [INT, STATIC_INT]

        def __init__(self):
            self.meta = _Meta()

        def static_off_names(self, t):
            return static.get(t, {}) if meta_ok else None

        def _type_enum(self, t):
            return (t[1] >> 16) & 0xFF if t else 0

    from il2cpp.dec.textpass import _TextPassMixin  # noqa: F401  (mixin order)
    dec = Decompiler.__new__(Decompiler)
    dec.L = NS(meta=_Il().meta, il=_Il())
    dec.L.meta = dec.L.il.meta
    return dec


def _strip(lines, **kw):
    return _host(**kw)._class_init_strip(list(lines))


DEBUG_ONLY = [('Debug', 'UnityEngine', ())]
WIDGET_COLLIDES = [('Debug', 'UnityEngine', ()),
                   ('Widget', 'MyGame', ('initialized',))]


# --- ARMS IDENTICAL ----------------------------------------------------

FILEMANAGER = """\
            if (typeof(Debug).initialized != 0)
            {
                Debug.LogError(text4);
                flag1 = false;
            }
            else
            {
                Debug.LogError(text4);
                flag1 = false;
            }"""


def test_the_identical_arms_witness_collapses_to_one_arm():
    """FileManager.cs:28/63/106 -- the emitted arms are the same statements, so
    the condition cannot matter and the construct is one arm. Predicate: the
    two bodies are equal line for line after indentation is removed."""
    out = _strip(FILEMANAGER.split('\n'), types=DEBUG_ONLY)
    assert out == ['            Debug.LogError(text4);',
                   '            flag1 = false;']


def test_a_two_statement_arm_is_the_same_predicate():
    body = """\
    if (typeof(Other).initialized == 0)
    {
        obj1.gate.Enter(ref flag1);
        num1++;
    }
    else
    {
        obj1.gate.Enter(ref flag1);
        num1++;
    }"""
    out = _strip(body.split('\n'), types=[('Other', 'MyGame', ())])
    assert out == ['    obj1.gate.Enter(ref flag1);', '    num1++;']


# the arms as the PASS sees them: the CFG deposits the guard's own bookkeeping
# on either side of the init call (a klass load on the taken arm, the runtime
# call on the other), so the arms are identical only after those lines go
FILEMANAGER_PASS_TIME = """\
                if (typeof(UnityEngine.Debug).initialized != 0)
                {
                    System.Type obj11 = typeof(UnityEngine.Debug);
                    UnityEngine.Debug.LogError(obj9);
                    bool flag1 = false;
                }
                else
                {
                    object obj12 = il2cpp_runtime_class_init(typeof(UnityEngine.Debug));
                    UnityEngine.Debug.LogError(obj9);
                    bool flag1 = false;
                }"""


def test_the_witness_as_the_pass_sees_it_folds_after_bookkeeping():
    """`System.Type obj11 = typeof(X);` on the taken arm and the class-init call
    on the other are the GUARD's own lines -- `_CLSINIT_BOOK_RX`, the same
    vocabulary the class-init fold already removes. What the two arms agree on
    after that removal is the source statement."""
    out = _strip(FILEMANAGER_PASS_TIME.split('\n'), types=DEBUG_ONLY)
    assert [ln.strip() for ln in out] == ['UnityEngine.Debug.LogError(obj9);',
                                          'bool flag1 = false;']


def test_an_init_call_for_a_different_klass_is_not_bookkeeping():
    """The init call must name the guard's OWN receiver, exactly as the
    class-init fold requires; another klass's call is somebody's real code."""
    src = ['    if (typeof(MyGame.Plain).initialized != 0)',
           '    {',
           '        System.Type obj11 = typeof(MyGame.Plain);',
           '        A();',
           '    }',
           '    else',
           '    {',
           '        object obj12 = il2cpp_runtime_class_init(typeof(MyGame.Other));',
           '        A();',
           '    }']
    assert _strip(src, types=[('Plain', 'MyGame', ()),
                              ('Other', 'MyGame', ())]) == src


def test_an_effect_that_reads_the_removed_temp_declines():
    """Removing `obj11` is only safe while nothing kept mentions it."""
    src = ['    if (typeof(MyGame.Plain).initialized != 0)',
           '    {',
           '        System.Type obj11 = typeof(MyGame.Plain);',
           '        A(obj11);',
           '    }',
           '    else',
           '    {',
           '        object obj12 = il2cpp_runtime_class_init(typeof(MyGame.Plain));',
           '        A(obj11);',
           '    }']
    assert _strip(src, types=[('Plain', 'MyGame', ())]) == src


@pytest.mark.parametrize('else_line', ('    flag1 = true;', '    flag2 = false;'))
def test_arms_that_differ_keep_their_text_byte_identically(else_line):
    """Decline-by-default: one differing statement in the else arm and the
    construct is somebody's real branch."""
    src = ['    if (typeof(Debug).initialized != 0)',
           '    {',
           '        Debug.LogError(text4);',
           '        flag1 = false;',
           '    }',
           '    else',
           '    {',
           else_line,
           '        flag1 = false;',
           '    }']
    assert _strip(src, types=DEBUG_ONLY) == src


def test_an_else_arm_with_a_different_LENGTH_declines():
    src = ['    if (typeof(Debug).initialized != 0)',
           '    {',
           '        Debug.LogError(text4);',
           '    }',
           '    else',
           '    {',
           '        Debug.LogError(text4);',
           '        flag1 = false;',
           '    }']
    assert _strip(src, types=DEBUG_ONLY) == src


# --- REDUNDANT BODY ----------------------------------------------------

TMP = """\
        float real1 = vector31.x;
        if (typeof(TMP_TextUtilities).initialized == 0)
        {
            real1 = vector31.x;
        }"""


def test_the_redundant_body_witness_drops_the_guard():
    """TMP_TextEventHandler.cs:153/162/196/219/270 -- the declaration above the
    guard already assigned `real1 = vector31.x`, and the arm re-assigns that
    same value. Predicate: one assignment in the body, the same variable and a
    byte-identical PURE value in the preceding statement."""
    out = _strip(TMP.split('\n'), types=[('TMP_TextUtilities', 'TMPro', ())])
    assert out == ['        float real1 = vector31.x;']


TMP_PASS_TIME = """\
        float real1 = obj15.x;
        if (!(typeof(TMPro.TMP_TextUtilities).initialized != 0))
        {
            object obj18 = il2cpp_runtime_class_init(typeof(TMPro.TMP_TextUtilities));
            real1 = obj15.x;
        }"""


def test_the_redundant_body_witness_as_the_pass_sees_it():
    """The real pass input carries the class-init call INSIDE the arm; it is
    bookkeeping for this guard, so the arm reduces to the redundant assignment
    and the guard goes."""
    out = _strip(TMP_PASS_TIME.split('\n'),
                 types=[('TMP_TextUtilities', 'TMPro', ())])
    assert out == ['        float real1 = obj15.x;']


def test_a_redundant_body_without_its_init_call_declines():
    """... and without that call the arm is not this guard's bookkeeping, so
    the shape is somebody's real branch."""
    src = ['        float real1 = obj15.x;',
           '        if (typeof(TMP_TextUtilities).initialized == 0)',
           '        {',
           '            object obj18 = il2cpp_runtime_class_init(typeof(Other.Thing));',
           '            real1 = obj15.x;',
           '        }']
    assert _strip(src, types=[('TMP_TextUtilities', 'TMPro', ()),
                              ('Thing', 'Other', ())]) == src


def test_a_redundant_body_with_a_call_value_declines():
    """`V` must be pure: a call could observe the difference on a second run."""
    src = ['        int num1 = Foo();',
           '        if (typeof(Debug).initialized == 0)',
           '        {',
           '            num1 = Foo();',
           '        }']
    assert _strip(src, types=DEBUG_ONLY) == src


def test_a_redundant_body_with_a_different_value_declines():
    src = ['        float real1 = vector31.x;',
           '        if (typeof(Debug).initialized == 0)',
           '        {',
           '            real1 = vector31.y;',
           '        }']
    assert _strip(src, types=DEBUG_ONLY) == src


def test_a_redundant_body_with_a_different_variable_declines():
    src = ['        float real1 = vector31.x;',
           '        if (typeof(Debug).initialized == 0)',
           '        {',
           '            real2 = vector31.x;',
           '        }']
    assert _strip(src, types=DEBUG_ONLY) == src


def test_a_redundant_body_with_no_preceding_assignment_declines():
    src = ['        if (typeof(Debug).initialized == 0)',
           '        {',
           '            real1 = vector31.x;',
           '        }']
    assert _strip(src, types=DEBUG_ONLY) == src


def test_a_two_statement_body_declines():
    src = ['        float real1 = vector31.x;',
           '        if (typeof(Debug).initialized == 0)',
           '        {',
           '            real1 = vector31.x;',
           '            num1++;',
           '        }']
    assert _strip(src, types=DEBUG_ONLY) == src


# --- IDENTITY ----------------------------------------------------------

def test_a_real_static_field_named_initialized_is_not_a_guard():
    """The direction round 8's census established: a type that really declares
    `static int initialized;` is ordinary source vocabulary, so its test is a
    REAL branch and neither degenerate shape may touch it."""
    identical = ['    if (typeof(MyGame.Widget).initialized != 0)',
                 '    {',
                 '        A();',
                 '    }',
                 '    else',
                 '    {',
                 '        A();',
                 '    }']
    out = _strip(identical, types=WIDGET_COLLIDES)
    assert out == identical
    redundant = ['    float v = vector31.x;',
                 '    if (typeof(MyGame.Widget).initialized == 0)',
                 '    {',
                 '        v = vector31.x;',
                 '    }']
    assert _strip(redundant, types=WIDGET_COLLIDES) == redundant


def test_the_same_guard_folds_when_no_type_declares_that_field():
    """... and the converse: the identical text on a type with no such static
    field IS the klass read."""
    src = ['    if (typeof(MyGame.Plain).initialized != 0)',
           '    {',
           '        A();',
           '    }',
           '    else',
           '    {',
           '        A();',
           '    }']
    assert _strip(src, types=[('Plain', 'MyGame', ())]) == ['    A();']


def test_an_instance_shaped_receiver_is_never_a_guard():
    src = ['    if (obj3.initialized != 0)',
           '    {',
           '        A();',
           '    }',
           '    else',
           '    {',
           '        A();',
           '    }']
    assert _strip(src, types=DEBUG_ONLY) == src


def test_the_klass_offset_deref_is_a_guard_by_offset():
    src = ['    num1 = 0;',
           '    if (*(obj3 + 0xe4) == 0)',
           '    {',
           '        num1 = 0;',
           '    }']
    assert _strip(src, types=DEBUG_ONLY) == ['    num1 = 0;']


def test_a_short_receiver_is_resolved_by_name():
    """The guard spells `typeof(Debug)`, not `typeof(UnityEngine.Debug)`; the
    identity check resolves the SHORT name (conservatively: every row)."""
    src = ['    if (typeof(Debug).initialized == 0)',
           '    {',
           '        A();',
           '    }',
           '    else',
           '    {',
           '        A();',
           '    }']
    assert _strip(src, types=DEBUG_ONLY) == ['    A();']


def test_a_type_parameter_receiver_is_a_guard():
    src = ['    if (typeof(T).initialized == 0)',
           '    {',
           '        A();',
           '    }',
           '    else',
           '    {',
           '        A();',
           '    }']
    assert _strip(src, types=DEBUG_ONLY) == ['    A();']


def test_an_unresolvable_dotted_receiver_declines():
    src = ['    if (typeof(MyGame.Missing).initialized == 0)',
           '    {',
           '        A();',
           '    }',
           '    else',
           '    {',
           '        A();',
           '    }']
    assert _strip(src, types=DEBUG_ONLY) == src


def test_no_metadata_declines_everything():
    """A Decompiler double without `L` (the ~80 in-tree stubs) has no proof."""
    src = ['    if (typeof(Debug).initialized == 0)',
           '    {',
           '        A();',
           '    }',
           '    else',
           '    {',
           '        A();',
           '    }']
    dec = Decompiler.__new__(Decompiler)
    assert dec._class_init_strip(list(src)) == src


# --- the fold that was already there -----------------------------------

def test_the_class_init_call_fold_still_drops_the_guard():
    """No regression: the shape `_class_init_strip` already recognized (body is
    the runtime call) is untouched by the two new branches."""
    src = ['    if (typeof(Debug).initialized == 0)',
           '    {',
           '        il2cpp_runtime_class_init(typeof(Debug));',
           '    }',
           '    Debug.LogError(text1);']
    assert _strip(src, types=DEBUG_ONLY) == ['    Debug.LogError(text1);']


# --- the witness list, on the fixture ----------------------------------

# The five survivors `initialized` sites and the two carrier methods they live
# in (docs/audit-klass-member-r8.md §4.2). The hashes are the bodies this
# change produces; the base arm below proves they are what MOVED.
WITNESSES = {
    0x1803E7F10: ('RGame.RoguelikeKit.FileManager.WriteToFile', 1,
                  '7560cf7da38414a8b814be354fe70e237a41ad35ebeea4cd08103741ea8c2650',
                  18),
    0x1803E7C80: ('RGame.RoguelikeKit.FileManager.LoadFromFile', 1,
                  '37ce2d5ac36da3b326f4cd3056056bb267f6d0ab2bc800d6b9372ec7d13918b2',
                  23),
    0x1803E7DD0: ('RGame.RoguelikeKit.FileManager.MoveFile', 1,
                  '8ba5e596d78ad49ba52acae6c970c0bd99addf905fc9682d3d6928ab63212666',
                  25),
    0x1803BAA00: ('TMPro.TMP_TextEventHandler.LateUpdate', 5,
                  '9f7e8b64d32054b2fcf45af23cec6060a97604f2475c2a4f83825ef5dd087dd0',
                  127),
}


@pytest.mark.game('survivors-roguelike-kit')
def test_both_carrier_witnesses_are_recovered(raw_game_decompiler):
    """`FileManager.WriteToFile` (1 guard) and `TMP_TextEventHandler.LateUpdate`
    (5 guards) lose every class-init guard, keep their effects, and produce the
    pinned bodies."""
    import hashlib

    il, dec = raw_game_decompiler
    md = il.meta
    for va, (name, sites, digest, nlines) in WITNESSES.items():
        m = [x for x in md.methods if x.addr == va][0]
        td = md.typedefs[m.declaring]
        assert '%s.%s.%s' % (td.namespace, td.name, m.name) == name
        body = dec.lift_method(m, td)
        text = '\n'.join(body)
        assert '.initialized' not in text, '%s still carries a class-init ' \
            'guard' % name
        assert len(body) == nlines, '%s: %d lines' % (name, len(body))
        assert hashlib.sha256((text + '\n').encode()).hexdigest() == digest, \
            '%s moved: %s' % (name, digest)


@pytest.mark.game('survivors-roguelike-kit')
def test_the_recovered_filemanager_catch_is_the_source_shape(raw_game_decompiler):
    """The before/after the audit asked for, asserted:

    BEFORE (pre-patch, 26 lines) -- the guard's arms are the same statement,
    so the source's one `Debug.LogError` is printed twice::

        if (typeof(UnityEngine.Debug).initialized != 0)
        {
            UnityEngine.Debug.LogError(text4);
            flag1 = false;
        }
        else
        {
            UnityEngine.Debug.LogError(text4);
            flag1 = false;
        }

    AFTER (18 lines) -- one statement, which is what the source wrote::

        UnityEngine.Debug.LogError(text4);
        flag1 = false;

    Predicate that makes it sound: the guard's compared token is a klass read
    (`typeof(Debug).initialized`, no type of that spelling declares a static
    field of that name), its condition has no effects, and the two arms are the
    same statements once the guard's own bookkeeping (`System.Type obj11 =
    typeof(Debug)` / the runtime class-init call) is removed.
    """
    il, dec = raw_game_decompiler
    md = il.meta
    m = [x for x in md.methods if x.addr == 0x1803E7F10][0]
    body = dec.lift_method(m, md.typedefs[m.declaring])
    text = '\n'.join(body)
    assert text.count('Debug.LogError(text4);') == 1
    assert 'flag1 = false;' in text
    assert 'initialized' not in text


@pytest.mark.game('survivors-roguelike-kit')
def test_the_base_arm_still_shows_every_witness_guard(raw_game_decompiler,
                                                      monkeypatch):
    """The gate experiment: neutralise the new branch and the same eight sites
    come back (5 in `LateUpdate`, 1 in each `FileManager` method). Without this
    the pins above would only prove that the fixture still lifts."""
    il, dec = raw_game_decompiler
    md = il.meta
    monkeypatch.setattr(Decompiler, '_clsinit_degenerate',
                        lambda self, *a, **k: None)
    seen = {}
    for va, (name, sites, _digest, _n) in WITNESSES.items():
        m = [x for x in md.methods if x.addr == va][0]
        body = dec.lift_method(m, md.typedefs[m.declaring])
        n = sum(1 for ln in body if '.initialized' in ln)
        seen[va] = n
        assert n == sites, '%s: %d guard lines in the base arm, expected %d' \
            % (name, n, sites)
    assert sum(seen.values()) == 8
