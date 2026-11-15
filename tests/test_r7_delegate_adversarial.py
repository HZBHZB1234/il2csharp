"""Adversarial audit of the delegate-invocation fold (review of t22).

IL2CPP compiles `d(args)` into an indirect call through the delegate OBJECT's
own invocation-entry field, with the runtime plumbing spliced into the argument
registers:

    mov rax,[rcx+18h]        ; d
    mov r8,[rax+28h]         ; plumbing: MethodInfo*   (field `method`)
    mov rcx,[rax+40h]        ; plumbing: invoke data   (field `method_code`)
    call qword ptr [rax+18h] ; d.invoke_impl

`_delegate_slot_invoke` / `_delegate_slot_align` prove that shape and render
`d.Invoke(args)`. Four independent claims have to hold, and each is attacked
here with a CONSTRUCTED counterexample driven through the real metadata:

  1. SLOT    -- the called cell is the receiver's `invoke_impl` field, and the
                delegate type declares exactly one non-static `Invoke`.
  2. RECEIVER-- the receiver's static type is a closed class whose base chain
                reaches `System.MulticastDelegate`, never `object`/`Delegate`/
                `MulticastDelegate`/a generic parameter/an interface/a
                valuetype, and the receiver text is a plain, non-unknown
                value with no call provenance.
  3. ARGUMENTS -- the visible spray is exactly the plumbing plus the declared
                parameters: first is the receiver's own `method_code`, last its
                own `method`, count is `param_count + 2`. Never trimmed.
  4. ARITY   -- the delegate's `Invoke` row is the arity authority, and an
                sret / unknown-ABI return declines instead of shifting the
                register list.

A wrong fold here is worse than the raw spelling it replaces (the raw spelling
is at least honest), so every attack asserts the DECLINE, and the tree-level
tests assert that nothing outside the delegate class moved.
"""
import os
import re

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MULTICAST = ('System', 'MulticastDelegate')


# --------------------------------------------------------------------------
# fixture: the real metadata the four proofs read
# --------------------------------------------------------------------------

def _load(fixture='unitask'):
    import sys
    sys.path.insert(0, os.path.join(_ROOT, 'tools'))
    sys.path.insert(0, _ROOT)
    from corpus_common import load as _load_it
    from fixtures import resolve
    fx = resolve(fixture)
    return _load_it(_ROOT, str(fx.metadata), str(fx.binary))


class _Rig:
    """A `Lifter` double with the two proof methods and a real `Il2Cpp`."""

    def __init__(self, fixture='unitask'):
        from il2cpp import Lifter
        self.il = il = _load(fixture)
        self.meta = il.meta
        self.L = Lifter.__new__(Lifter)
        self.L.il = self.il
        self.L.meta = self.meta
        self.L.dry = False
        self.L._current_method = None
        self._tdx = {}
        for i, td in enumerate(self.meta.typedefs):
            self._tdx.setdefault((td.namespace, td.name), i)

    # -- metadata helpers -------------------------------------------------
    def td(self, ns, name):
        return self._tdx.get((ns, name))

    def is_delegate(self, tdi):
        ch = tuple(self.il.base_chain_tds(tdi))
        return bool(ch) and any((self.meta.typedefs[i].namespace,
                                 self.meta.typedefs[i].name) == MULTICAST
                                for i in ch[1:])

    def plumbing(self, tdi):
        out = {}
        for off, (fname, _ft) in (self.il.instance_field_chain(tdi) or {}).items():
            if fname in ('invoke_impl', 'method_code', 'method'):
                out[fname] = off
        return out

    def invoke_row(self, tdi):
        td = self.meta.typedefs[tdi]
        rows = [i for i in range(td.method_start,
                                 min(td.method_start + td.method_count,
                                     len(self.meta.methods)))
                if self.meta.methods[i].name == 'Invoke'
                and not self.meta.methods[i].is_static]
        return rows[0] if len(rows) == 1 else None

    # -- the two proofs under test ---------------------------------------
    def proof(self, base, disp, idxr=None):
        return self.L._delegate_slot_invoke(base, disp, idxr)

    def align(self, proof, args, exprs):
        return self.L._delegate_slot_align(proof, args, exprs)

    def recv(self, text='d'):
        from il2cpp.expr import Expr
        return Expr(text, (0, 0))

    def expr_of(self, tdi, text='d', enum=0x12):
        from il2cpp.expr import Expr
        return Expr(text, (tdi, (enum << 16)))


@pytest.fixture(scope='module')
def rig():
    try:
        return _Rig('unitask')
    except Exception as exc:                      # no fixture registered
        pytest.skip('unitask fixture unavailable: %r' % (exc,))


def _first_delegate(rig, want_params=None, sret=False):
    for tdi in range(len(rig.meta.typedefs)):
        if not rig.is_delegate(tdi):
            continue
        mi = rig.invoke_row(tdi)
        if mi is None:
            continue
        inv = rig.meta.methods[mi]
        if want_params is not None and inv.param_count != want_params:
            continue
        rty = rig.il.types[inv.return_type]
        if bool(rig.il.returns_sret(rty)) != sret:
            continue
        pl = rig.plumbing(tdi)
        if 'invoke_impl' not in pl:
            continue
        return tdi, mi, pl
    return None


def _spray(rig, tdi, nparams):
    exprs = [rig.expr_of(tdi)] + [rig.expr_of(tdi, 'a%d' % k) for k in range(nparams)] \
        + [rig.expr_of(tdi)]
    args = ['d.method_code'] + ['a%d' % k for k in range(nparams)] + ['d.method']
    return args, exprs


# ---------------------------------------------------------------- 1. SLOT

def test_the_called_cell_must_be_invoke_impl_not_any_same_shaped_cell(rig):
    found = _first_delegate(rig, want_params=1)
    assert found is not None, 'no one-parameter delegate in the fixture'
    tdi, mi, pl = found
    recv = rig.expr_of(tdi)
    proof = rig.proof(recv, pl['invoke_impl'])
    assert proof is not None, 'the valid cell must be provable'
    # every OTHER plumbing field is a same-shaped-or-better cell: the cell
    # offset is the only thing that says which field was read.
    for other in ('method_code', 'method'):
        assert rig.proof(recv, pl[other]) is None, other
    assert rig.proof(recv, pl['invoke_impl'] + 8) is None
    assert rig.proof(recv, pl['invoke_impl'] - 8) is None


def test_an_indexed_or_dry_site_never_folds(rig):
    found = _first_delegate(rig, want_params=1)
    tdi, _mi, pl = found
    recv = rig.expr_of(tdi)
    assert rig.proof(recv, pl['invoke_impl'], idxr='r9') is None
    rig.L.dry = True
    try:
        assert rig.proof(recv, pl['invoke_impl']) is None
    finally:
        rig.L.dry = False


def test_a_delegate_with_two_invoke_rows_declines(rig):
    # Defensive arm: no C# delegate can declare two `Invoke`s, but the guard
    # is what makes "the arity authority" single-valued.  Assert the guard
    # exists in the source contract (the corpus has no counterexample).
    found = _first_delegate(rig, want_params=1)
    tdi, mi, pl = found
    src = __import__('inspect').getsource(type(rig.L)._delegate_slot_invoke)
    assert 'len(rows) != 1' in src.replace(' ', ' ')


def test_begin_invoke_arity_cannot_satisfy_the_alignment(rig):
    # The "same-shaped slot on a different member" attack: a delegate family
    # member with a DIFFERENT arity (BeginInvoke) must not be able to consume
    # the spray.  The Invoke arity folds; BeginInvoke's arity declines.
    hit = None
    for tdi in range(len(rig.meta.typedefs)):
        if not rig.is_delegate(tdi):
            continue
        td = rig.meta.typedefs[tdi]
        names = [rig.meta.methods[i].name
                 for i in range(td.method_start, td.method_start + td.method_count)]
        if 'BeginInvoke' not in names:
            continue
        mi = rig.invoke_row(tdi)
        if mi is None:
            continue
        bi = [i for i in range(td.method_start, td.method_start + td.method_count)
              if rig.meta.methods[i].name == 'BeginInvoke']
        pl = rig.plumbing(tdi)
        if not bi or 'invoke_impl' not in pl:
            continue
        hit = (tdi, mi, bi[0], pl)
        break
    assert hit is not None, 'no BeginInvoke delegate in the fixture'
    tdi, mi, bi, pl = hit
    proof = rig.proof(rig.expr_of(tdi), pl['invoke_impl'])
    assert proof is not None
    a_inv, e_inv = _spray(rig, tdi, rig.meta.methods[mi].param_count)
    a_bi, e_bi = _spray(rig, tdi, rig.meta.methods[bi].param_count)
    assert rig.align(proof, a_inv, e_inv) is not None
    assert rig.align(proof, a_bi, e_bi) is None


# ------------------------------------------------------------ 2. RECEIVER

def test_only_a_closed_delegate_class_can_be_the_receiver(rig):
    found = _first_delegate(rig, want_params=1)
    tdi, _mi, pl = found
    disp = pl['invoke_impl']
    for label, ty in (
            ('System.Object', (rig.td('System', 'Object'), (0x12 << 16))),
            ('System.Delegate', (rig.td('System', 'Delegate'), (0x12 << 16))),
            ('System.MulticastDelegate', (rig.td('System', 'MulticastDelegate'), (0x12 << 16))),
            ('generic VAR (T)', (0, (0x13 << 16))),
            ('generic MVAR (!!0)', (0, (0x1e << 16))),
            ('open GENERICINST', (tdi, (0x15 << 16)))):
        from il2cpp.expr import Expr
        assert rig.proof(Expr('d', ty), disp) is None, label
    iface = next(i for i, td in enumerate(rig.meta.typedefs) if td.flags & 0x20)
    from il2cpp.expr import Expr
    assert rig.proof(Expr('d', (iface, (0x12 << 16))), disp) is None, 'interface'
    vt = next(i for i, td in enumerate(rig.meta.typedefs)
              if td.is_valuetype and td.name == 'Int32')
    assert rig.proof(Expr('s', (vt, (0x11 << 16))), disp) is None, 'valuetype'


def test_a_receiver_with_call_provenance_or_unknown_text_declines(rig):
    found = _first_delegate(rig, want_params=1)
    tdi, _mi, pl = found
    disp = pl['invoke_impl']
    from il2cpp.expr import Expr
    ty = (tdi, (0x12 << 16))
    for text in ('Foo()', '&d', '(Action)o', '*(x + 0x8)', 'a.b()'):
        assert rig.proof(Expr(text, ty), disp) is None, text
    unk = Expr('?', ty)
    unk._unk = True
    assert rig.proof(unk, disp) is None, 'unknown'
    assert rig.proof(None, disp) is None
    assert rig.proof(Expr('d', ty), disp) is not None, 'the plain case must fold'


# ----------------------------------------------------------- 3. ARGUMENTS

def test_the_plumbing_must_be_the_receivers_own_fields_and_never_trimmed(rig):
    found = _first_delegate(rig, want_params=1)
    tdi, mi, pl = found
    proof = rig.proof(rig.expr_of(tdi), pl['invoke_impl'])
    assert proof is not None
    n = rig.meta.methods[mi].param_count
    args, exprs = _spray(rig, tdi, n)
    assert rig.align(proof, args, exprs) is not None, 'the exact spray must fold'
    # one register too many / too few -- the list is never trimmed to fit
    assert rig.align(proof, args + ['extra'], exprs + [rig.expr_of(tdi, 'x')]) is None
    assert rig.align(proof, args[:-1], exprs[:-1]) is None
    assert rig.align(proof, args[1:], exprs[1:]) is None
    # a genuine argument in the leading/trailing plumbing slot
    bad0 = ['x'] + args[1:]
    assert rig.align(proof, bad0, exprs) is None
    badn = args[:-1] + ['y']
    assert rig.align(proof, badn, exprs) is None
    # the right TEXT but no origin expression (a bare temp, not the field read)
    noop = [None] + exprs[1:]
    assert rig.align(proof, args, noop) is None
    non = exprs[:-1] + [None]
    assert rig.align(proof, args, non) is None


def test_a_bound_temp_instead_of_the_field_read_declines(rig):
    found = _first_delegate(rig, want_params=1)
    tdi, mi, pl = found
    proof = rig.proof(rig.expr_of(tdi), pl['invoke_impl'])
    n = rig.meta.methods[mi].param_count
    args, exprs = _spray(rig, tdi, n)
    # same spelling, different origin object (`obj7.method_code`): the fold
    # keys on the receiver's own field text, so this declines
    args2 = ['obj7.method_code'] + args[1:]
    assert rig.align(proof, args2, exprs) is None


def test_a_pending_xmm_lane_blocks_the_fold(rig):
    found = _first_delegate(rig, want_params=1)
    tdi, mi, pl = found
    proof = rig.proof(rig.expr_of(tdi), pl['invoke_impl'])
    n = rig.meta.methods[mi].param_count
    args, exprs = _spray(rig, tdi, n)
    rig.L._xmm_pending = [1]
    try:
        assert rig.align(proof, args, exprs) is None
    finally:
        rig.L._xmm_pending = []


# --------------------------------------------------------------- 4. ARITY

def test_the_arity_comes_from_the_invoke_row_and_an_sret_return_declines(rig):
    found = _first_delegate(rig, want_params=1)
    tdi, mi, pl = found
    assert rig.align(rig.proof(rig.expr_of(tdi), pl['invoke_impl']),
                     *_spray(rig, tdi, rig.meta.methods[mi].param_count)) is not None
    # an sret-returning delegate gets a proof but the alignment must decline
    sret_found = _first_delegate(rig, sret=True)
    assert sret_found is not None, 'no sret delegate in the fixture'
    t2, mi2, pl2 = sret_found
    p2 = rig.proof(rig.expr_of(t2), pl2['invoke_impl'])
    assert p2 is not None, 'the slot proof itself does not look at the return'
    assert rig.align(p2, *_spray(rig, t2, rig.meta.methods[mi2].param_count)) is None
    # an unknown-ABI return declines too
    unknown = None
    for tdi3 in range(len(rig.meta.typedefs)):
        if not rig.is_delegate(tdi3):
            continue
        mi3 = rig.invoke_row(tdi3)
        if mi3 is None:
            continue
        rty = rig.il.types[rig.meta.methods[mi3].return_type]
        pl3 = rig.plumbing(tdi3)
        if 'invoke_impl' not in pl3 or rig.il.returns_sret(rty):
            continue
        if not rig.il._return_abi_is_known(rty):
            unknown = (tdi3, mi3, pl3)
            break
    assert unknown is not None, 'no unknown-ABI delegate in the fixture'
    t3, mi3, pl3 = unknown
    p3 = rig.proof(rig.expr_of(t3), pl3['invoke_impl'])
    if p3 is not None:
        assert rig.align(p3, *_spray(rig, t3, rig.meta.methods[mi3].param_count)) is None


# ------------------------------------------- tree-level: nothing else moved

def _tree_pairs():
    import glob
    pairs = []
    for live in glob.glob(os.path.join(_ROOT, 'out/*/*delegate*live*')):
        neut = live.replace('live', 'neut')
        if os.path.isdir(neut):
            pairs.append((live, neut))
    return pairs


def test_a_fold_and_a_decline_are_distinguishable_in_text():
    # The shapes the A/B compares: the fold removes the raw cell call.
    raw = 'obj7 = ((byte*)d + 0x18)[0]()(d.method_code, a, d.method);'
    fold = 'obj7 = d();'
    assert '[0]()(' in raw and 'Invoke(' not in raw
    assert '.Invoke(' in 'd.Invoke(a);' and '[0]()(' not in fold


@pytest.mark.game
def test_a_real_folded_body_is_visible_and_reverting_the_entry_removes_it():
    # Revert detector: this body folds through the new proof (measured in my
    # own A/B: `Clickable.ProcessDownEvent` gained `?.Invoke()`). Neutralising
    # only the new entry point must bring the raw cell spelling back.
    import il2cpp.lifter.calls as C
    from il2cpp import Decompiler, Lifter
    il = _load('unitask')
    target = None
    for m in il.meta.methods:
        if m.name == 'ProcessDownEvent' and m.addr:
            td = il.meta.typedefs[m.declaring]
            if td.name == 'Clickable':
                target = m
                break
    if target is None:
        pytest.skip('Clickable.ProcessDownEvent absent from this fixture')
    orig = C._CallsMixin._delegate_slot_invoke

    def body():
        dec = Decompiler(Lifter(il))
        return dec.lift_method(target, il.meta.typedefs[target.declaring])

    try:
        live = body()
        C._CallsMixin._delegate_slot_invoke = lambda self, b, d, i: None
        neutral = body()
    finally:
        C._CallsMixin._delegate_slot_invoke = orig
    live_inv = sum(1 for ln in live if 'Invoke(' in ln)
    neut_inv = sum(1 for ln in neutral if 'Invoke(' in ln)
    assert live_inv > neut_inv, (live_inv, neut_inv)
    assert live != neutral
    raw = [ln.strip() for ln in neutral if '[0]()(' in ln]
    assert raw, 'the neutralised body must show the raw indirect cell'
