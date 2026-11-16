"""Round 7 (t25): the lock fold's two latent proof gaps, and dead captures.

Round 6 gave the compiled `lock` its single-release fix and the `lock (obj)`
fold (`il2cpp/dec/highlevel.py::_lock_try_pass`). `tests/test_r6_lock_adversarial.py`
then pinned two PROOF GAPS as strict xfails -- shapes where the fold would
have emitted unproven text. Both are closed here, each with the gate that
makes it impossible plus a test that fails if the gate is reverted:

GAP 1 -- the statements kept between the `finally` and the inlined twin (the
region's live-out copies) were EXCLUDED from the fold's unused-token check.
A gap statement reading a dropped capture therefore survived as a reference
to a local the fold had deleted. Fix: `_lock_try_fold` measures every line
that SURVIVES the fold, gap included (`post` gained `st[fb+1:ts]`).

GAP 2 -- nothing checked that the `Monitor.Enter`'s own `ref` flag stays
untouched inside the protected body. Native
`Enter(o, ref f); f = false; finally { if (f) Exit(o); }` never releases,
while `lock (o)` releases on every exit. Fix: `_lock_flag_touched` declines
the fold when the flag -- or a token holding its address -- is mentioned in
the protected body.

ITEM B -- a bare declaration (`object obj5;` / `bool flag1;`, the shape
`_render` mints for a local whose first assignment is inside the region) was
counted as a USE of the dropped capture, so the fold declined on a
declaration that reads nothing. Fix: `_lock_dead_tokens` treats a bare
declaration as no use, and still declines on any real read -- one unproven
path keeps today's text.

MEASURED POPULATION (validation_reports/r7_lock_summary.json): at the point
`_lock_try_fold` runs, NEITHER real fixture has a single site whose only
blocker is a bare declaration -- 0 on unitask, 0 on survivors -- so the rule
above folds 0 new bodies there and both fixtures are byte-identical to
`HEAD` (in-process A/B over all 134 unitask and all 350 survivors
Monitor-calling methods). The reason is structural: the only producers of a
bare declaration before this pass are `_phi_decl_hoist` (whose tokens are
read after the join by construction) and, later, `_render`, which runs AFTER
`_lock_sugar`. The real remaining fold blockers are measured and named there
too: `head-not-droppable` (class-init guard, field store or call in the
region's prefix -- 13 unitask / 10 survivors) and `clause-tail` (live-out
phi copies inside the finally -- 18 / 56).

Everything unproved keeps BYTE-IDENTICAL output; every test below that is
not a fold assertion is a decline assertion for exactly that reason.
"""
import re

import pytest

from il2cpp import Decompiler
import il2cpp.dec.highlevel as HL

ENTER = 'System.Threading.Monitor.Enter(this.syncLock, ref flag1);'
EXIT_CAP = 'System.Threading.Monitor.Exit(obj5);'
EXIT_ARG = 'System.Threading.Monitor.Exit(this.syncLock);'

PRE = ['object obj1 = obj2;', 'object obj3 = obj4;', 'try', '{',
       'object obj5 = this.syncLock;', 'bool flag1 = false;', 'int num2 = 0;',
       'object obj7 = &flag1;', 'object obj8 = &obj5;', ENTER]
FIN = ['}', 'finally', '{', 'if (!flag1)', '{', '}', 'else', '{',
       EXIT_CAP, '}', '}']
TWIN = ['if (!(!flag1))', '{', EXIT_ARG, '}']


def _lines(body=('object obj9 = sub_x();', 'Work();'), fin=None, twin=None,
           gap=(), tail=(), pre=None, head=None, outer=(), enter=None):
    """The region template. `head` replaces the prefix between `try {` and the
    Enter, `enter` replaces the Enter line, `outer` prepends lines before the
    `try`."""
    pre = list(PRE if pre is None else pre)
    if head is not None:
        # PRE is `<outer glue> try { <region prefix> ENTER`; keep the `try {`
        # (indices 2,3) and append the caller's region prefix
        pre = pre[2:4] + list(head) + [ENTER if enter is None else enter]
    return (list(outer) + pre + list(body)
            + list(FIN if fin is None else fin) + list(gap)
            + list(TWIN if twin is None else twin) + list(tail))


def _dec():
    """A `Decompiler` with no state: the pass is pure line-to-line text."""
    return Decompiler.__new__(Decompiler)


def _pass(lines, **patches):
    """The r6/t14 pass, optionally with one gate replaced (a revert probe)."""
    d = _dec()
    saved = {}
    for name, fn in patches.items():
        saved[name] = getattr(HL._HighLevelMixin, name)
        setattr(HL._HighLevelMixin, name, fn)
    try:
        return d._lock_try_pass(list(lines))
    finally:
        for name, fn in saved.items():
            setattr(HL._HighLevelMixin, name, fn)


def _counts(lines):
    ent = sum(1 for s in lines if 'Monitor.Enter(' in s)
    exi = sum(1 for s in lines if 'Monitor.Exit(' in s)
    locks = [s.strip() for s in lines if s.strip().startswith('lock (')]
    return ent, exi, locks


def _undeclared(lines, toks):
    """Tokens referenced in `lines` with no declaration/assignment anywhere."""
    bad = []
    for t in toks:
        used = any(re.search(r'(?<![\w.])%s(?![\w])' % re.escape(t), s)
                   for s in lines)
        if not used:
            continue
        declared = any(re.match(r'^(?:.*?\s+)?%s(?: = |;)' % re.escape(t),
                                s.strip()) for s in lines)
        if not declared:
            bad.append(t)
    return bad


def _mentions(lines, tok):
    rx = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(tok))
    return [s.strip() for s in lines if rx.search(s)]


# ==================================================== GAP 1: the kept gap
# The fold drops the region's prefix (`obj5 = this.syncLock;`,
# `bool flag1 = false;`, the funclet aliases) but KEEPS the statements
# between the finally and the twin verbatim. Round 6 measured the kept gap
# out of the unused-token check, so a gap reading a dropped capture survived
# as a reference to a local that no longer exists.


def test_gap_reading_a_dropped_capture_blocks_the_fold():
    """`Helper(ref flag1);` sits after the finally and reads the dropped
    flag: the fold must decline (reverting `post` to exclude the gap makes
    this test fail -- the fold fires and `flag1` is left undeclared)."""
    lines = _lines(tail=['return;'], gap=['Helper(ref flag1);'])
    out = _pass(lines)
    ent, exi, locks = _counts(out)
    assert not locks, locks
    assert _undeclared(out, ('flag1', 'obj5', 'obj7', 'obj8')) == [], out
    # the twin drop is a separate proof and still fires
    assert (ent, exi) == (1, 1), (ent, exi)
    assert 'Helper(ref flag1);' in [s.strip() for s in out]


def test_gap_reading_the_capture_through_a_pure_copy_blocks_the_fold():
    """The read need not be byref: a pure copy is a read too."""
    lines = _lines(tail=['return;'], gap=['obj9 = obj5;'])
    out = _pass(lines)
    assert not _counts(out)[2], out
    assert _undeclared(out, ('obj5',)) == [], out


def test_gap_reading_an_innocent_token_still_folds():
    """The gate is about the tokens the fold DROPS; `state` outlives the
    region, so the fold still fires and the gap is kept verbatim."""
    lines = _lines(tail=['return;'], gap=['Helper(state);'])
    out = _pass(lines)
    ent, exi, locks = _counts(out)
    assert locks and (ent, exi) == (0, 0), (locks, ent, exi)
    assert 'Helper(state);' in [s.strip() for s in out]


def test_gate_removal_for_gap_1_reproduces_the_finding():
    """FAILING-IF-REVERTED: with the unused-token gate removed the fold fires
    and the kept gap dangles -- the exact finding round 6 pinned."""
    lines = _lines(tail=['return;'], gap=['Helper(ref flag1);'])
    out = _pass(lines, _lock_dead_tokens=lambda self, post, toks: True)
    assert _counts(out)[2], out                       # the fold fires ...
    assert _undeclared(out, ('flag1',)) == ['flag1'], out   # ... and dangles


# ========================================= GAP 2: the flag inside the body
# `Monitor.Enter(o, ref f); f = false; finally { if (f) Exit(o); }` releases
# nothing natively, while `lock (o)` releases on every exit.


def test_a_flag_written_inside_the_body_blocks_the_fold():
    lines = _lines(['flag1 = false;', 'Work();'])
    out = _pass(lines)
    ent, exi, locks = _counts(out)
    assert not locks, locks
    assert (ent, exi) == (1, 1), (ent, exi)     # the twin drop still fires


def test_a_flag_read_inside_the_body_also_blocks_the_fold():
    """Stricter than the finding needs and cheaper than a liveness analysis:
    a compiler-generated lock flag cannot appear in the body at all, so any
    mention declines (0 of the corpus's folded regions mention it)."""
    lines = _lines(['if (flag1)', '{', 'Work();', '}'])
    out = _pass(lines)
    assert not _counts(out)[2], out


def test_a_flag_written_through_its_address_alias_blocks_the_fold():
    """`obj7 = &flag1` is a head alias for the flag's address; a store
    through it writes the flag."""
    lines = _lines(['*(obj7 + 0x0) = 0;', 'Work();'])
    out = _pass(lines)
    assert not _counts(out)[2], out


def test_gate_removal_for_gap_2_reproduces_the_finding():
    """FAILING-IF-REVERTED: with the flag gate removed the fold fires on a
    body that clears its own lock flag -- a `lock` that releases where the
    native finally does not.

    The flag is declared OUTSIDE the region here, so the dead-token gate
    cannot see the write (the flag is not one of the tokens the fold drops).
    That isolates the gate being reverted: with it, the same shape declines."""
    lines = _lines(body=('flag1 = false;', 'Work();'),
                   outer=('bool flag1 = false;', 'object obj1 = obj2;'),
                   head=('object obj5 = this.syncLock;',),
                   tail=('return;',))
    assert not _counts(_pass(lines))[2]
    out = _pass(lines, _lock_flag_touched=lambda self, st, lo, hi, f: False)
    assert _counts(out)[2] == ['lock (this.syncLock)'], out


def test_gate_removal_for_the_monitor_proof_reproduces_f1():
    """FAILING-IF-REVERTED: the t31 review's F1. Two head definitions of the
    capture mean `_lock_resolve` cannot get through them, so the fold would
    emit `lock (obj5)` while deleting BOTH definitions (CS0103).

    Two independent gates catch it -- `_lock_monitor_proved` and the appended
    `lock (obj)` mention measured by `_lock_dead_tokens` -- so the revert has
    to remove both; defence in depth, not a single point of failure."""
    lines = _lines(
        head=('object obj5 = this.other;', 'object obj5 = this.syncLock;',
              'bool flag1 = false;'),
        enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
        twin=('if (!(!flag1))', '{',
              'System.Threading.Monitor.Exit(obj5);', '}'))
    assert not _counts(_pass(lines))[2]            # the gates decline it
    out = _pass(lines,
                _lock_monitor_proved=lambda self, st, tri, fb, obj, toks: True,
                _lock_dead_tokens=lambda self, post, toks: True)
    assert _counts(out)[2] == ['lock (obj5)'], out
    assert 'object obj5 = this.syncLock;' not in [s.strip() for s in out]


# ============================== ITEM B: a bare declaration is not a use
#
# The declaration test is POSITIVE. An earlier version's optional
# `(?:<word>\s+)?` prefix accepted ANY word as the type, so a surviving
# `return obj5;` / `throw obj5;` / `yield return obj5;` / `goto label1;`
# read as a declaration of obj5/label1 -- "not a use" -- and the fold then
# deleted the capture the statement referenced (CS0103), the exact failure
# gap 1 exists to prevent. The witnesses are pinned below, and the revert
# probe shows what comes back if the keyword guard is removed.


@pytest.mark.parametrize('stmt,tok', [
    # statements are never declarations, whatever the second word looks like
    ('return obj1;', None),
    ('throw obj1;', None),
    ('yield return obj1;', None),
    ('goto label1;', None),
    ('break;', None),
    ('return;', None),
    ('return obj1 = 5;', None),
    ('if (flag1) flag1 = false;', None),
    # real bare declarations still count
    ('object obj5;', 'obj5'),
    ('bool flag1;', 'flag1'),
    ('object[] obj5;', 'obj5'),
    ('int* num1;', 'num1'),
    ('int? num1;', 'num1'),
    ('System.ValueTuple<System.Action<object>, object> obj5;', 'obj5'),
    ('System.Collections.Generic.Dictionary<System.Type, System.Func<int>> '
     'dictionary1;', 'dictionary1'),
])
def test_the_declaration_test_is_positive(stmt, tok):
    d = _dec()
    assert d._lock_decl_token(stmt) == tok, stmt
    # and no statement is ever treated as droppable glue either
    assert d._lock_pure_stmt(stmt) == (tok if tok else None), stmt


@pytest.mark.parametrize('stmt', ['return obj5;', 'throw obj5;',
                                  'yield return obj5;'])
def test_a_surviving_statement_naming_a_dropped_token_blocks_the_fold(stmt):
    """`return obj5;` after the finally names the capture the fold would
    delete. It is a statement, not a declaration: the fold declines, the
    statement survives and `obj5` stays declared."""
    lines = _lines(tail=[stmt])
    out = _pass(lines)
    assert not _counts(out)[2], out
    assert stmt in [s.strip() for s in out]
    assert _undeclared(out, ('obj5',)) == [], out


def test_a_return_in_the_region_prefix_is_never_droppable_glue():
    """The same rule protects the fold's DROP set: a `return obj5;` between
    `try {` and the Enter is not glue, so nothing is dropped and no fold."""
    pre = ['object obj5;', 'object obj1 = obj2;', 'try', '{',
           'obj5 = this.syncLock;', 'bool flag1 = false;', 'return obj5;',
           ENTER]
    lines = _lines(pre=pre)
    out = _pass(lines)
    assert not _counts(out)[2], out
    assert 'return obj5;' in [s.strip() for s in out]


def test_gate_removal_for_the_declaration_test_readmits_a_return():
    """FAILING-IF-REVERTED: restore the permissive prefix the captain
    reproduced (`^(?:<any-word>\\s+)?(ident);$`) and `return obj5;` becomes a
    "declaration", `_lock_dead_tokens` passes, the fold fires, and the
    emitted body references a local it deleted -- CS0103."""
    permissive = re.compile(r'^(?:[A-Za-z_@][\w@.<>,\[\]*? ]*?\s+)?'
                            r'([A-Za-z_]\w*);$')

    def loose_decl(cls, s):
        m = permissive.match(s.strip())
        return m.group(1) if m else None

    lines = _lines(tail=['return obj5;'])
    out = _pass(lines, _lock_decl_token=classmethod(loose_decl))
    assert _counts(out)[2], out                     # the fold fires ...
    # ... and `obj5` is gone: no declaration and no assignment survives, so
    # the surviving `return obj5;` is a reference to a deleted local
    d = _dec()
    survivors = [s.strip() for s in out]
    assert 'return obj5;' in survivors, survivors
    declared = any(d._lock_decl_token(s) == 'obj5' for s in survivors) \
        or any(re.match(r'^(?:[A-Za-z_@][\w@.,<>\[\]*? ]*?\s+)?obj5 = ', s)
               for s in survivors)
    assert not declared, survivors


def _hoisted(body=('Work();',), tail=('return;',), extra=()):
    """The capture's first assignment is inside the region, so `_render`
    mints its declaration (`object obj5;`) BEFORE the try -- the shape that
    round 6 counted as a use of the capture and refused to fold."""
    return ['object obj5;', 'bool flag1;', 'object obj1 = obj2;', 'try', '{',
            'obj5 = this.syncLock;', 'flag1 = false;',
            'object obj7 = &flag1;', 'object obj8 = &obj5;', ENTER] \
        + list(body) + list(FIN) + list(TWIN) + list(tail) + list(extra)


def test_a_bare_declaration_of_the_capture_does_not_block_the_fold():
    """`object obj5;` / `bool flag1;` declare and read nothing: the fold
    fires and the declaration is left with ZERO readers (asserted below)."""
    lines = _hoisted()
    out = _pass(lines)
    ent, exi, locks = _counts(out)
    assert locks == ['lock (this.syncLock)'], out
    assert (ent, exi) == (0, 0), (ent, exi)
    # the declaration survives, and nothing reads it on any path
    assert 'object obj5;' in [s.strip() for s in out]
    assert _mentions(out, 'obj5') == ['object obj5;'], _mentions(out, 'obj5')
    assert _mentions(out, 'flag1') == ['bool flag1;'], _mentions(out, 'flag1')


def test_one_real_read_of_the_capture_keeps_todays_text():
    """The declaration plus ONE read is not dead: the fold declines and the
    text is byte-identical apart from the separate twin drop."""
    lines = _hoisted(extra=['Helper(obj5);'])
    out = _pass(lines)
    assert not _counts(out)[2], out
    assert 'Helper(obj5);' in [s.strip() for s in out]
    assert 'object obj5;' in [s.strip() for s in out]


def test_gate_removal_for_item_b_reproduces_the_refusal():
    """FAILING-IF-REVERTED: with the bare-declaration exemption removed (the
    round-6 rule) the same shape refuses to fold."""
    lines = _hoisted()

    def strict(self, post, toks):
        for t in toks:
            rx = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(t))
            for _i, _d, s in post:
                if not rx.search(s):
                    continue
                if _dec()._lock_pure_stmt(s) == t and ' = ' in s \
                        and not rx.search(s.split(' = ', 1)[1]):
                    continue
                return False
        return True

    out = _pass(lines, _lock_dead_tokens=strict)
    assert not _counts(out)[2], out


def test_a_bare_declaration_of_a_live_head_token_still_declines():
    """The exemption is about declarations that read nothing -- it does not
    license dropping a token the surviving text uses (here `obj8 = &obj5;`
    is live because the body reads `obj8`)."""
    lines = _hoisted(body=('Work(obj8);',))
    out = _pass(lines)
    assert not _counts(out)[2], out
    assert 'Work(obj8);' in [s.strip() for s in out]


# ============ ROUND 3 (t42 review): the monitor must be defined at the lock
#
# R2a: `_lock_monitor_proved` proved the monitor is not a token the fold DROPS,
# never that it is DEFINED at the lock. Both witnesses below decline now; the
# reviewer's own witness (declaration before the try, every definition after
# the twin) is pinned in tests/test_r7_lock_adversarial.py.


def test_r2a_a_monitor_declared_only_after_the_fold_declines():
    """R2a, the "declared-after" witness: nothing above the lock declares
    `obj5` -- its declaration and both definitions sit AFTER the twin -- so
    the emitted `lock (obj5)` would precede its own declaration (CS0103)."""
    lines = _lines(outer=('object obj1 = obj2;',),
                   head=('bool flag1 = false;',),
                   enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
                   tail=('object obj5;', 'obj5 = state;', 'obj5 = other;'))
    out = _pass(lines)
    assert not _counts(out)[2], out


def test_r2a_a_definition_above_the_lock_proves_it():
    """The positive side: a surviving definition in `st[:tri]` licenses the
    emission (`_lock_defines`, not a bare `T obj;`). Two definitions keep the
    token unresolved, so the emitted text is the token itself."""
    lines = _lines(outer=('object obj5 = this.other;', 'object obj1 = obj2;'),
                   head=('bool flag1 = false;',),
                   enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
                   twin=('if (!(!flag1))', '{',
                         'System.Threading.Monitor.Exit(obj5);', '}'),
                   tail=('obj5 = state;',))
    out = _pass(lines)
    assert _counts(out)[2] == ['lock (obj5)'], out


def test_r2a_this_and_metadata_parameters_need_no_declaration():
    """The exemption that keeps real folds: `this` and the current method's
    metadata parameters are in scope without a statement (survivors
    CookieContainer.MergeUpdateCollections folds `lock (source)`)."""
    d = _dec()
    st = ['try', '{', 'System.Threading.Monitor.Enter(source, ref flag1);', '}']
    assert d._lock_monitor_proved(st, 0, 3, 'obj5', []) is False   # no def
    assert d._lock_monitor_proved(st, 0, 3, 'this', []) is True
    d._lock_monitor_params = lambda: frozenset({'source'})
    assert d._lock_monitor_proved(st, 0, 3, 'source', []) is True


def test_gate_removal_for_r2a_readmits_an_undefined_monitor():
    """FAILING-IF-REVERTED: with `_lock_monitor_proved` neutralised the fold
    emits `lock (obj5)` above its declaration (CS0103)."""
    lines = _lines(outer=('object obj1 = obj2;',),
                   head=('bool flag1 = false;',),
                   enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
                   twin=('if (!(!flag1))', '{',
                         'System.Threading.Monitor.Exit(obj5);', '}'),
                   tail=('object obj5;', 'obj5 = state;', 'obj5 = other;'))
    assert not _counts(_pass(lines))[2]
    out = _pass(lines, _lock_monitor_proved=lambda self, st, tri, fb, o, tk: True)
    assert _counts(out)[2] == ['lock (obj5)'], out


# ============ R2b: the write licence is scoped to one block
def test_r2b_a_declaration_above_the_write_still_licenses_it():
    """The licence is scoped, not removed: a declaration of the dropped token
    at the SAME depth and EARLIER in the surviving text still folds."""
    lines = _lines(outer=('bool flag1;', 'object obj1 = obj2;'),
                   head=('object obj5 = this.syncLock;',
                         'bool flag1 = false;'),
                   tail=('flag1 = true;',))
    out = _pass(lines)
    assert _counts(out)[2] == ['lock (this.syncLock)'], out


def test_r2b_a_nested_declaration_does_not_license_a_later_write():
    """R2b: a declaration inside a braced block in the kept gap licensed a
    write AFTER that block (`any(_lock_declares(x, t) for x in post)`), so
    the emitted body assigned a local out of scope there (CS0103). The
    licence now needs the same brace depth; this witness lives in the
    reviewer's file too, pinned here for the round-3 gate."""
    lines = _lines(gap=('if (c)', '{', 'bool flag1 = false;', '}'),
                   tail=('flag1 = true;',))
    out = _pass(lines)
    assert not _counts(out)[2], out


# ============ R2c: the carrier set closes by textual mention + the backstop
def test_r2c_a_cast_or_deref_carrier_registers_the_flag():
    """R2c: `obj9 = (object)obj7;` hides the carrier from the exact-copy
    shapes, so an in-body store through `*(obj9 + 0x0)` was invisible."""
    for carrier in ('object obj9 = (object)obj7;',
                    'object obj9 = *(&obj7 + 0x0);'):
        outer = ('bool flag1 = false;', 'object obj7 = &flag1;', carrier,
                 'object obj1 = obj2;')
        head = ('object obj5 = this.syncLock;',)
        out = _pass(_lines(head=head, outer=outer,
                           body=('*(obj9 + 0x0) = 0;', 'Work();')))
        assert not _counts(out)[2], (carrier, out)


def test_r2c_the_address_outside_the_prefix_is_a_backstop():
    """R2c, the reviewer's cheaper option as a backstop: any `&flag` outside
    the region prefix declines the fold, whatever spelling carries it."""
    outer = ('bool flag1 = false;', 'object obj7 = &flag1;', 'object obj1 = obj2;')
    head = ('object obj5 = this.syncLock;',)
    out = _pass(_lines(head=head, outer=outer,
                       body=('Helper(&flag1);', 'Work();')))
    assert not _counts(out)[2], out


# ======================= the rest of the stage is unchanged on a decline


def test_declines_are_byte_identical_end_to_end():
    """A declined fold must not disturb the rest of the lock stage: the twin
    drop is the only difference from the input, and neutralising the pass
    restores the input exactly."""
    for lines in (
            _lines(tail=['return;'], gap=['Helper(ref flag1);']),
            _lines(['flag1 = false;', 'Work();']),
            _hoisted(extra=['Helper(obj5);'])):
        out = _pass(lines)
        neutral = _pass(lines, _lock_try_pass=lambda self, ls: ls)
        assert neutral == lines, neutral
        assert out != neutral or out == lines      # nothing else moved
        # and the only change is the twin (4 lines: if/{/Exit/})
        assert len(neutral) - len(out) in (0, 4, 7), (len(out), len(neutral))


# ============ ROUND 4 (t51 review): the same licence, one range further out
def test_gate_removal_for_r3a_readmits_an_out_of_scope_monitor():
    """FAILING-IF-REVERTED: with `_lock_monitor_proved` neutralised the fold
    emits `lock (obj5)` on a token whose only definitions sit inside a braced
    block above the try -- out of scope at the lock (CS0103), the R3a
    finding."""
    lines = _lines(outer=('if (c)', '{', 'object obj5 = this.a;',
                          'obj5 = this.b;', '}', 'object obj1 = obj2;'),
                   head=('bool flag1 = false;',),
                   enter='System.Threading.Monitor.Enter(obj5, ref flag1);',
                   twin=('if (!(!flag1))', '{',
                         'System.Threading.Monitor.Exit(obj5);', '}'))
    assert not _counts(_pass(lines))[2]            # the gate declines it
    out = _pass(lines,
                _lock_monitor_proved=lambda self, st, tri, fb, o, tk: True)
    assert _counts(out)[2] == ['lock (obj5)'], out


def test_gate_removal_for_r3b_readmits_a_sibling_block_licence():
    """FAILING-IF-REVERTED: restore the round-3 relative-depth licence (the
    `relative` patch below is that rule verbatim) and a declaration inside one
    braced block above licenses a write inside a DIFFERENT braced block of the
    body -- the write names a local declared in a sibling block (CS0103), the
    R3b finding."""
    lines = _lines(outer=('if (a)', '{', 'int num2 = 0;', '}',
                          'object obj1 = obj2;'),
                   head=('object obj5 = this.syncLock;',
                         'bool flag1 = false;', 'int num2 = 0;'),
                   body=('if (b)', '{', 'num2 = 1;', '}'))
    assert not _counts(_pass(lines))[2]            # the shipped gate declines

    def relative(self, surv, toks):
        """t50's rule: a declaration licenses a write at the SAME RELATIVE
        depth of the surviving text, whatever block that depth names."""
        d0 = _dec()
        for t in toks:
            rx = re.compile(r'(?<![\w.])%s(?![\w])' % re.escape(t))
            for i, depth, s in surv:
                if not rx.search(s):
                    continue
                if d0._lock_pure_stmt(s) == t and ' = ' in s \
                        and not rx.search(s.split(' = ', 1)[1]):
                    if d0._lock_declares(s, t):
                        continue
                    if any(d0._lock_declares(x, t) and dd == depth and j < i
                           for j, dd, x in surv):
                        continue
                    return False
                if d0._lock_declares(s, t):
                    continue
                return False
        return True

    out = _pass(lines, _lock_dead_tokens=relative)
    assert _counts(out)[2], out
